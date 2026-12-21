// Tests for the chat data model and the reducer that folds the agent's events into a
// turn. Run with `npm test`, which uses Node's built-in test runner.
import assert from "node:assert/strict";
import { describe, test } from "node:test";

import {
  type AgentEvent,
  type Chat,
  type Message,
  type Usage,
  DEFAULT_PARAMS,
  HARNESS_NAMES,
  ZERO_USAGE,
  addUsage,
  applyEvent,
  chatCost,
  chatDocument,
  chatFromSummary,
  chatTurns,
  chatUsage,
  costUsd,
  emptyTrace,
  formatUsd,
  hasMessages,
  migrateChat,
  newChat,
  newId,
  newPanel,
  parseToolOutput,
  titleFrom,
  tokensPerSecond,
} from "../src/lib/chat.ts";
import { CHAT_ID } from "../src/lib/agent.ts";

const usage = (prompt: number, completion: number, cached = 0): Usage => ({
  prompt_tokens: prompt,
  completion_tokens: completion,
  cached_tokens: cached,
  reasoning_tokens: 0,
  total_tokens: prompt + completion,
});

const PRICING = { prompt: "0.10", completion: "0.40", input_cache_reads: "0.02" };

function assistant(): Message {
  return { id: "m1", role: "assistant", content: "", createdAt: 0, trace: emptyTrace() };
}

function fold(events: AgentEvent[]): Message {
  return events.reduce(applyEvent, assistant());
}

describe("IDs and new chats", () => {
  test("newId is 12 hex characters", () => {
    for (let i = 0; i < 50; i++) assert.match(newId(), /^[0-9a-f]{12}$/);
  });

  test("every new ID is a valid chat ID, and its sandbox name fits OpenShell's 19-character limit", () => {
    const id = newId();
    assert.match(id, CHAT_ID);
    assert.ok(`chat-${id}`.length <= 19);
  });

  test("CHAT_ID rejects IDs that would make an invalid or too-long sandbox name", () => {
    for (const bad of ["", "-abc", "has space", "a/b", "x".repeat(15), "chat;rm"]) {
      assert.doesNotMatch(bad, CHAT_ID, bad);
    }
  });

  test("a new chat opens in split screen, Deep Agents left and Google ADK right", () => {
    const chat = newChat();
    assert.equal(chat.title, "New chat");
    assert.deepEqual(
      chat.panels.map((p) => p.harness),
      ["deepagents", "adk"],
    );
    // The left panel shares the chat's ID, and so its sandbox.
    assert.equal(chat.panels[0].id, chat.id);
    assert.notEqual(chat.panels[1].id, chat.id);
    assert.equal(hasMessages(chat), false);
  });

  test("a new panel gets its own copy of the default parameters", () => {
    const panel = newPanel("strands");
    assert.deepEqual(panel.params, DEFAULT_PARAMS);
    panel.params.temperature = 1;
    assert.equal(DEFAULT_PARAMS.temperature, 0.2);
  });

  test("every harness has a display name", () => {
    assert.deepEqual(Object.keys(HARNESS_NAMES).sort(), ["adk", "deepagents", "nat", "strands"]);
  });
});

describe("titleFrom", () => {
  test("uses the first line of the message", () => {
    assert.equal(titleFrom("  Is 221 prime?\nCheck it.  "), "Is 221 prime?");
  });

  test("cuts long titles to 47 characters and an ellipsis", () => {
    const title = titleFrom("a".repeat(60));
    assert.equal(title.length, 50);
    assert.ok(title.endsWith("..."));
  });

  test("falls back to New chat for an empty message", () => {
    assert.equal(titleFrom("   "), "New chat");
  });
});

describe("saved chats", () => {
  const summary = {
    id: "abc123",
    title: "Saved",
    createdAt: 1,
    updatedAt: 2,
    turns: 3,
    harnesses: ["nat" as const, "adk" as const],
  };

  test("a chat listed from the server reports its turns before its panels load", () => {
    const chat = chatFromSummary(summary);
    assert.deepEqual(chat.panels, []);
    assert.equal(chatTurns(chat), 3);
  });

  test("the stored document drops the client-only summary", () => {
    assert.equal("summary" in chatDocument(chatFromSummary(summary)), false);
  });

  test("migrateChat moves a pre-split-screen chat's messages to a NAT panel that keeps the chat's ID", () => {
    const messages: Message[] = [{ id: "u1", role: "user", content: "hi", createdAt: 0 }];
    const legacy = { id: "old1", title: "Old", createdAt: 0, updatedAt: 0, messages } as unknown as Chat;
    const chat = migrateChat(legacy);
    assert.equal(chat.panels.length, 2);
    assert.equal(chat.panels[0].harness, "nat");
    assert.equal(chat.panels[0].id, "old1");
    assert.deepEqual(chat.panels[0].messages, messages);
    assert.equal("messages" in chat, false);
  });

  test("migrateChat leaves a current chat as it is", () => {
    const chat = newChat();
    assert.equal(migrateChat(chat), chat);
  });

  test("chatTurns counts the user messages of the busiest panel", () => {
    const chat = newChat();
    const user = (id: string): Message => ({ id, role: "user", content: "q", createdAt: 0 });
    chat.panels[0].messages = [user("1"), assistant(), user("2"), assistant()];
    chat.panels[1].messages = [user("3")];
    assert.equal(chatTurns(chat), 2);
    assert.equal(hasMessages(chat), true);
  });
});

describe("cost and usage", () => {
  test("bills cached input at the cache-read rate, the rest at the prompt and completion rates", () => {
    // 1,000 uncached input at $0.10/M, 1,000 cached at $0.02/M, 500 output at $0.40/M.
    const cost = costUsd(usage(2000, 500, 1000), PRICING);
    assert.ok(cost !== null);
    assert.ok(Math.abs(cost - (1000 * 0.1 + 1000 * 0.02 + 500 * 0.4) / 1e6) < 1e-15);
  });

  test("bills cached input at the prompt rate when there's no cache-read price", () => {
    assert.equal(costUsd(usage(1000, 0, 400), { prompt: "1", completion: "2" }), 1000 / 1e6);
  });

  test("never counts more cached tokens than input tokens", () => {
    assert.equal(costUsd(usage(100, 0, 500), PRICING), (100 * 0.02) / 1e6);
  });

  test("returns null when the usage or prices are unknown or invalid", () => {
    assert.equal(costUsd(undefined, PRICING), null);
    assert.equal(costUsd(usage(1, 1), undefined), null);
    assert.equal(costUsd(usage(1, 1), { prompt: "0.1" }), null);
    assert.equal(costUsd(usage(1, 1), { prompt: "free", completion: "0.4" }), null);
  });

  test("formatUsd", () => {
    assert.equal(formatUsd(null), "-");
    assert.equal(formatUsd(0), "$0");
    assert.equal(formatUsd(0.00013), "$0.00013");
    assert.equal(formatUsd(0.0011), "$0.0011");
    assert.equal(formatUsd(1.5), "$1.5000");
  });

  test("a panel's cost and usage add up every priced turn", () => {
    const priced = { ...assistant(), trace: { ...emptyTrace(PRICING), usage: usage(1000, 100) } };
    const unpriced = { ...assistant(), trace: { ...emptyTrace(), usage: usage(10, 10) } };
    const thread = { id: "p", messages: [priced, unpriced, priced] };
    assert.equal(chatCost(thread), 2 * ((1000 * 0.1 + 100 * 0.4) / 1e6));
    assert.deepEqual(chatUsage(thread), addUsage(addUsage(usage(1000, 100), usage(10, 10)), usage(1000, 100)));
    assert.equal(chatCost({ id: "p", messages: [unpriced] }), null);
    assert.deepEqual(chatUsage({ id: "p", messages: [] }), ZERO_USAGE);
  });

  test("tokensPerSecond", () => {
    assert.equal(tokensPerSecond(usage(0, 500), 2000), 250);
    assert.equal(tokensPerSecond(usage(0, 500), 0), null);
    assert.equal(tokensPerSecond(undefined, 1000), null);
  });
});

describe("applyEvent", () => {
  const toolCall = [{ name: "shell", args: { command: "factor 221" } }];

  test("folds a turn with a tool call into the answer and its trace", () => {
    const message = fold([
      { type: "run_start", run_id: "r1", chat_id: "c1", model: "m", harness: "nat" },
      { type: "llm_start", call: 1, model: "m", t_ms: 0 },
      { type: "thinking", call: 1, delta: "Let me " },
      { type: "thinking", call: 1, delta: "check." },
      { type: "token", call: 1, delta: "Checking..." },
      { type: "llm_end", call: 1, model: "m", usage: usage(100, 10), duration_ms: 50, tool_calls: toolCall, t_ms: 50 },
      { type: "tool_start", id: "t1", name: "shell", input: { command: "factor 221" }, t_ms: 60 },
      { type: "tool_end", id: "t1", name: "shell", output: "221: 13 17", duration_ms: 30, t_ms: 90 },
      { type: "llm_start", call: 2, model: "m", t_ms: 100 },
      { type: "token", call: 2, delta: "221 = " },
      { type: "token", call: 2, delta: "13 x 17" },
      { type: "llm_end", call: 2, model: "m", usage: usage(200, 20), duration_ms: 40, tool_calls: [], t_ms: 140 },
      { type: "final", content: "221 = 13 x 17", usage: usage(300, 30), duration_ms: 150 },
    ]);
    const trace = message.trace!;
    assert.equal(message.content, "221 = 13 x 17");
    assert.equal(trace.status, "done");
    assert.equal(trace.runId, "r1");
    assert.equal(trace.calls.length, 2);
    assert.equal(trace.calls[0].thinking, "Let me check.");
    assert.deepEqual(trace.calls[0].toolCalls, toolCall);
    assert.equal(trace.calls[1].durationMs, 40);
    assert.deepEqual(trace.tools, [
      { id: "t1", name: "shell", input: { command: "factor 221" }, startedMs: 60, output: "221: 13 17", durationMs: 30 },
    ]);
    assert.deepEqual(trace.usage, usage(300, 30));
    assert.equal(trace.durationMs, 150);
  });

  test("drops the preamble when the model asks for a tool", () => {
    const message = fold([
      { type: "llm_start", call: 1, model: "m", t_ms: 0 },
      { type: "token", call: 1, delta: "I'll run a command." },
      { type: "llm_end", call: 1, model: "m", usage: usage(1, 1), duration_ms: 1, tool_calls: toolCall, t_ms: 1 },
    ]);
    assert.equal(message.content, "");
  });

  test("ignores late tokens from an earlier LLM call", () => {
    const message = fold([
      { type: "llm_start", call: 1, model: "m", t_ms: 0 },
      { type: "llm_start", call: 2, model: "m", t_ms: 1 },
      { type: "token", call: 1, delta: "stale" },
      { type: "token", call: 2, delta: "fresh" },
    ]);
    assert.equal(message.content, "fresh");
  });

  test("records an error with the usage so far", () => {
    const message = fold([
      { type: "llm_start", call: 1, model: "m", t_ms: 0 },
      { type: "error", detail: "Crusoe returned 429", usage: usage(5, 0), duration_ms: 12 },
    ]);
    assert.equal(message.trace!.status, "error");
    assert.equal(message.trace!.error, "Crusoe returned 429");
    assert.deepEqual(message.trace!.usage, usage(5, 0));
  });

  test("never changes the message it's given", () => {
    const before = assistant();
    const snapshot = structuredClone(before);
    applyEvent(before, { type: "llm_start", call: 1, model: "m", t_ms: 0 });
    assert.deepEqual(before, snapshot);
  });
});

describe("parseToolOutput", () => {
  test("parses the shell tool's sandbox, exit code, stdout, and stderr", () => {
    const output = "sandbox: chat-abc123 (created)\nexit_code: 0\nstdout:\n221: 13 17\nstderr:\n";
    assert.deepEqual(parseToolOutput(output), {
      sandbox: "chat-abc123",
      created: true,
      exitCode: 0,
      stdout: "221: 13 17",
      stderr: "",
    });
  });

  test("keeps a negative exit code and multi-line stderr", () => {
    const output = "sandbox: chat-x\nexit_code: -1\nstdout:\n\nstderr:\nline 1\nline 2";
    const parsed = parseToolOutput(output);
    assert.equal(parsed.created, false);
    assert.equal(parsed.exitCode, -1);
    assert.equal(parsed.stderr, "line 1\nline 2");
  });

  test("treats output without a sandbox header as plain stdout", () => {
    assert.deepEqual(parseToolOutput("No results."), {
      sandbox: undefined,
      created: false,
      exitCode: undefined,
      stdout: "No results.",
      stderr: "",
    });
  });
});
