// Chat data model and the reducer that folds the agent's server-sent events into a
// per-turn trace. Pure functions only, so the UI and any test share one source of truth.

export type Usage = {
  prompt_tokens: number;
  completion_tokens: number;
  cached_tokens: number;
  reasoning_tokens: number;
  total_tokens: number;
};

export const ZERO_USAGE: Usage = {
  prompt_tokens: 0,
  completion_tokens: 0,
  cached_tokens: 0,
  reasoning_tokens: 0,
  total_tokens: 0,
};

/** Crusoe's per-model prices, in USD per 1M tokens, as strings (from its /v1/models). */
export type Pricing = { prompt?: string; completion?: string; input_cache_reads?: string };

export type ToolCallRequest = { name: string; args: unknown };

export type LlmCall = {
  call: number;
  model: string;
  startedMs: number;
  durationMs?: number;
  usage?: Usage;
  thinking: string;
  toolCalls: ToolCallRequest[];
};

export type ToolRun = {
  id: string;
  name: string;
  input: unknown;
  startedMs: number;
  output?: string;
  durationMs?: number;
};

export type Trace = {
  runId?: string;
  model?: string;
  // The harness and parameters the turn ran with.
  harness?: Harness;
  params?: RunParams;
  status: "running" | "done" | "error" | "stopped";
  calls: LlmCall[];
  tools: ToolRun[];
  usage?: Usage;
  durationMs?: number;
  error?: string;
  // The model's prices when the turn ran, so a later price change doesn't rewrite history.
  pricing?: Pricing;
};

export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  createdAt: number;
  trace?: Trace;
};

/** The agent harnesses the agent service can run. See agent/src/agent/harnesses.py. */
export type Harness = "nat" | "deepagents" | "adk" | "strands";

export const HARNESS_NAMES: Record<Harness, string> = {
  nat: "NeMo Agent Toolkit",
  deepagents: "Deep Agents",
  adk: "Google ADK",
  strands: "Strands Agents",
};

/** The parameters one panel runs with. Matches the agent's RunParams. */
export type RunParams = {
  temperature: number;
  max_tokens: number | null;
  thinking: boolean;
  max_steps: number;
};

export const DEFAULT_PARAMS: RunParams = { temperature: 0.2, max_tokens: null, thinking: true, max_steps: 8 };

/** One side of the split screen: its own harness, parameters, messages, and sandbox. */
export type Panel = {
  // Also names the panel's OpenShell sandbox, chat-<id>.
  id: string;
  harness: Harness;
  params: RunParams;
  messages: Message[];
};

export type Chat = {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  panels: Panel[];
  // Set on a chat listed from the server whose panels haven't loaded yet.
  summary?: ChatSummary;
};

/** A saved chat as GET /api/chats lists it: no panels or messages. */
export type ChatSummary = {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  turns: number;
  harnesses: Harness[];
};

export function chatFromSummary(s: ChatSummary): Chat {
  return { id: s.id, title: s.title, createdAt: s.createdAt, updatedAt: s.updatedAt, panels: [], summary: s };
}

/** The chat as the server stores it: everything but the client-only summary. */
export function chatDocument(chat: Chat): Omit<Chat, "summary"> {
  return { id: chat.id, title: chat.title, createdAt: chat.createdAt, updatedAt: chat.updatedAt, panels: chat.panels };
}

export function hasMessages(chat: Chat): boolean {
  return chat.panels.some((p) => p.messages.length > 0);
}

/** Anything with messages: a panel, for the per-panel totals. */
export type Thread = { id: string; messages: Message[] };

// Events from the agent's POST /v1/chat stream. See agent/README.md.
export type AgentEvent =
  | { type: "run_start"; run_id: string; chat_id: string; model: string; harness?: Harness }
  | { type: "llm_start"; call: number; model: string; t_ms: number }
  | { type: "thinking"; call: number; delta: string }
  | { type: "token"; call: number; delta: string }
  | {
      type: "llm_end";
      call: number;
      model: string;
      usage: Usage;
      duration_ms: number;
      tool_calls: ToolCallRequest[];
      t_ms: number;
    }
  | { type: "tool_start"; id: string; name: string; input: unknown; t_ms: number }
  | { type: "tool_end"; id: string; name: string; output: string; duration_ms: number; t_ms: number }
  | { type: "final"; content: string; usage: Usage; duration_ms: number }
  | { type: "error"; detail: string; usage: Usage; duration_ms: number };

export function newId(): string {
  // 12 hex characters: short, and valid in the sandbox name chat-<id>.
  return crypto.randomUUID().replace(/-/g, "").slice(0, 12);
}

export function newPanel(harness: Harness, id: string = newId()): Panel {
  return { id, harness, params: { ...DEFAULT_PARAMS }, messages: [] };
}

/** A new chat opens in split screen: Deep Agents on the left, Google ADK on the right. */
export function newChat(): Chat {
  const now = Date.now();
  const id = newId();
  return {
    id,
    title: "New chat",
    createdAt: now,
    updatedAt: now,
    panels: [newPanel("deepagents", id), newPanel("adk")],
  };
}

/**
 * Upgrades a chat saved before split screen, which had one list of messages. Those
 * messages ran on NAT, so they become the left panel, which keeps the chat's ID and
 * so its sandbox.
 */
export function migrateChat(raw: Chat & { messages?: Message[] }): Chat {
  if (Array.isArray(raw.panels) && (raw.panels.length || raw.summary)) return raw;
  const { messages = [], ...rest } = raw;
  const left = { ...newPanel("nat", raw.id), messages };
  return { ...rest, panels: [left, newPanel("deepagents")] };
}

export function chatTurns(chat: Chat): number {
  if (chat.summary) return chat.summary.turns;
  return Math.max(0, ...chat.panels.map((p) => p.messages.filter((m) => m.role === "user").length));
}

export function titleFrom(text: string): string {
  const line = text.trim().split("\n")[0];
  return line.length > 48 ? `${line.slice(0, 47)}...` : line || "New chat";
}

export function emptyTrace(pricing?: Pricing, harness?: Harness, params?: RunParams): Trace {
  return { status: "running", calls: [], tools: [], pricing, harness, params };
}

/**
 * Estimated cost in USD. Cached input tokens bill at the cache-read rate, the rest of
 * the input at the prompt rate, and output tokens (thinking included) at the
 * completion rate. Returns null when the prices are unknown.
 */
export function costUsd(usage: Usage | undefined, pricing: Pricing | undefined): number | null {
  if (!usage || !pricing?.prompt || !pricing.completion) return null;
  const prompt = Number(pricing.prompt);
  const completion = Number(pricing.completion);
  const cacheRead = Number(pricing.input_cache_reads ?? pricing.prompt);
  if (![prompt, completion, cacheRead].every(Number.isFinite)) return null;
  const cached = Math.min(usage.cached_tokens, usage.prompt_tokens);
  return ((usage.prompt_tokens - cached) * prompt + cached * cacheRead + usage.completion_tokens * completion) / 1e6;
}

export function formatUsd(cost: number | null): string {
  if (cost === null) return "-";
  if (cost === 0) return "$0";
  if (cost < 0.01) return `$${cost.toPrecision(2)}`;
  return `$${cost.toFixed(4)}`;
}

/** A panel's estimated cost: each turn priced at the rates it ran with. */
export function chatCost(chat: Thread): number | null {
  let total = 0;
  let priced = false;
  for (const m of chat.messages) {
    const cost = costUsd(m.trace?.usage, m.trace?.pricing);
    if (cost !== null) {
      total += cost;
      priced = true;
    }
  }
  return priced ? total : null;
}

export function addUsage(a: Usage, b: Usage | undefined): Usage {
  if (!b) return a;
  return {
    prompt_tokens: a.prompt_tokens + b.prompt_tokens,
    completion_tokens: a.completion_tokens + b.completion_tokens,
    cached_tokens: a.cached_tokens + b.cached_tokens,
    reasoning_tokens: a.reasoning_tokens + b.reasoning_tokens,
    total_tokens: a.total_tokens + b.total_tokens,
  };
}

export function chatUsage(chat: Thread): Usage {
  return chat.messages.reduce((sum, m) => addUsage(sum, m.trace?.usage), ZERO_USAGE);
}

function updateCall(trace: Trace, call: number, fn: (c: LlmCall) => LlmCall): Trace {
  return { ...trace, calls: trace.calls.map((c) => (c.call === call ? fn(c) : c)) };
}

/** Folds one agent event into an assistant message (its content and trace). */
export function applyEvent(message: Message, event: AgentEvent): Message {
  const trace = message.trace ?? emptyTrace();
  switch (event.type) {
    case "run_start":
      return { ...message, trace: { ...trace, runId: event.run_id, model: event.model } };
    case "llm_start":
      return {
        ...message,
        trace: {
          ...trace,
          calls: [
            ...trace.calls,
            { call: event.call, model: event.model, startedMs: event.t_ms, thinking: "", toolCalls: [] },
          ],
        },
      };
    case "thinking":
      return {
        ...message,
        trace: updateCall(trace, event.call, (c) => ({ ...c, thinking: c.thinking + event.delta })),
      };
    case "token":
      // A later LLM call starts a fresh answer: text before a tool call is superseded.
      return {
        ...message,
        content: isLatestCall(trace, event.call) ? message.content + event.delta : message.content,
      };
    case "llm_end":
      return {
        ...message,
        // The model asked for tools, so any text so far was preamble, not the answer.
        content: event.tool_calls.length > 0 ? "" : message.content,
        trace: updateCall(trace, event.call, (c) => ({
          ...c,
          durationMs: event.duration_ms,
          usage: event.usage,
          toolCalls: event.tool_calls,
        })),
      };
    case "tool_start":
      return {
        ...message,
        trace: {
          ...trace,
          tools: [...trace.tools, { id: event.id, name: event.name, input: event.input, startedMs: event.t_ms }],
        },
      };
    case "tool_end":
      return {
        ...message,
        trace: {
          ...trace,
          tools: trace.tools.map((t) =>
            t.id === event.id ? { ...t, output: event.output, durationMs: event.duration_ms } : t,
          ),
        },
      };
    case "final":
      return {
        ...message,
        content: event.content,
        trace: { ...trace, status: "done", usage: event.usage, durationMs: event.duration_ms },
      };
    case "error":
      return {
        ...message,
        trace: {
          ...trace,
          status: "error",
          error: event.detail,
          usage: event.usage,
          durationMs: event.duration_ms,
        },
      };
  }
}

function isLatestCall(trace: Trace, call: number): boolean {
  return trace.calls.length === 0 || trace.calls[trace.calls.length - 1].call === call;
}

/** Output tokens per second over the time the model spent generating. */
export function tokensPerSecond(usage: Usage | undefined, durationMs: number | undefined): number | null {
  if (!usage || !durationMs) return null;
  return usage.completion_tokens / (durationMs / 1000);
}

/** The sandbox exit code and stdout/stderr, parsed from the shell tool's output. */
export function parseToolOutput(output: string): {
  sandbox?: string;
  created: boolean;
  exitCode?: number;
  stdout: string;
  stderr: string;
} {
  const sandbox = output.match(/^sandbox: (\S+)/m)?.[1];
  const exit = output.match(/^exit_code: (-?\d+)/m)?.[1];
  const stdout = output.match(/^stdout:\n([\s\S]*?)\nstderr:/m)?.[1] ?? "";
  const stderr = output.match(/^stderr:\n([\s\S]*)$/m)?.[1] ?? "";
  return {
    sandbox,
    created: /\(created\)/.test(output.split("\n")[0] ?? ""),
    exitCode: exit === undefined ? undefined : Number(exit),
    stdout: sandbox ? stdout : output,
    stderr,
  };
}
