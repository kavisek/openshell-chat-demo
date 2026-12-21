"use client";

import { useEffect, useRef } from "react";

import {
  chatCost,
  chatUsage,
  costUsd,
  formatUsd,
  type LlmCall,
  type Message,
  parseToolOutput,
  HARNESS_NAMES,
  type Pricing,
  type RunParams,
  type Thread,
  type ToolRun,
  tokensPerSecond,
  type Usage,
} from "@/lib/chat";

export type Tab = "debug" | "thinking" | "tokens";

export type ToolInfo = { name: string; description: string };

export type HarnessInfo = {
  id: string;
  name: string;
  agent: string;
  version?: string | null;
  max_steps: string;
  tools?: ToolInfo[];
};

export type AgentInfo = {
  model?: string;
  harnesses?: HarnessInfo[];
  storage?: {
    postgres?: { ok?: boolean | null; version?: string; detail?: string };
    redis?: { ok?: boolean | null; detail?: string };
  };
  framework?: string;
  llm?: {
    provider?: string;
    url?: string;
    ok?: boolean;
    version?: string;
    detail?: string;
    pricing?: Pricing | null;
    pricing_unit?: string;
  };
  openshell?: { endpoint?: string; workspace?: string; ok?: boolean; version?: string };
  detail?: string;
};

export type SandboxStatus = { name: string; phase: string } | null | undefined;

const TABS: { id: Tab; label: string }[] = [
  { id: "debug", label: "Debug" },
  { id: "thinking", label: "Thinking" },
  { id: "tokens", label: "Tokens" },
];

const fmt = (n: number | undefined) => (n === undefined ? "-" : n.toLocaleString());
const secs = (ms: number | undefined) => (ms === undefined ? "-" : `${(ms / 1000).toFixed(1)} s`);

/** A run's parameters in one line, such as "temp 0.2 · max auto · thinking on · 8 steps". */
export function describeParams(p: RunParams, harness?: string): string {
  const steps = harness === "nat" ? "steps from workflow.yml" : `${p.max_steps} steps`;
  return `temp ${p.temperature} · max ${p.max_tokens ?? "auto"} · thinking ${p.thinking ? "on" : "off"} · ${steps}`;
}

function commandOf(input: unknown): string {
  if (input && typeof input === "object" && "command" in input) {
    return String((input as { command: unknown }).command);
  }
  if (input && typeof input === "object" && "query" in input) {
    return `web_search ${JSON.stringify((input as { query: unknown }).query)}`;
  }
  return typeof input === "string" ? input : JSON.stringify(input);
}

export function DebugPanel(props: {
  tab: Tab;
  onTab: (tab: Tab) => void;
  chat: Thread | undefined;
  message: Message | undefined;
  info: AgentInfo | null;
  sandbox: SandboxStatus;
}) {
  const { tab, onTab, chat, message, info, sandbox } = props;
  const trace = message?.trace;
  const turn = chat && message ? chat.messages.filter((m) => m.role === "assistant").indexOf(message) + 1 : 0;

  return (
    <section className="debug" aria-label="Debug panel">
      <div className="debug-tabs" role="tablist">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            aria-selected={tab === t.id}
            className={tab === t.id ? "tab active" : "tab"}
            onClick={() => onTab(t.id)}
          >
            {t.label}
          </button>
        ))}
        <span className="debug-scope">
          {trace ? (
            <>
              Turn {turn}
              <StatusDot status={trace.status} />
            </>
          ) : (
            "No turn selected"
          )}
        </span>
      </div>
      <div className="debug-body">
        {tab === "debug" && <DebugTab message={message} info={info} sandbox={sandbox} chatId={chat?.id} />}
        {tab === "thinking" && <ThinkingTab calls={trace?.calls ?? []} running={trace?.status === "running"} />}
        {tab === "tokens" && <TokensTab chat={chat} message={message} />}
      </div>
    </section>
  );
}

function StatusDot({ status }: { status: string }) {
  return <span className={`status status-${status}`}>{status}</span>;
}

function DebugTab(props: { message?: Message; info: AgentInfo | null; sandbox: SandboxStatus; chatId?: string }) {
  const { message, info, sandbox, chatId } = props;
  const trace = message?.trace;
  const timeline: ({ kind: "llm"; at: number; call: LlmCall } | { kind: "tool"; at: number; tool: ToolRun })[] = [
    ...(trace?.calls ?? []).map((call) => ({ kind: "llm" as const, at: call.startedMs, call })),
    ...(trace?.tools ?? []).map((tool) => ({ kind: "tool" as const, at: tool.startedMs, tool })),
  ].sort((a, b) => a.at - b.at);

  return (
    <div className="debug-grid">
      <div className="timeline">
        {!trace && <p className="muted">Send a message, or select a reply, to see its run.</p>}
        {timeline.map((item) =>
          item.kind === "llm" ? (
            <div key={`llm-${item.call.call}`} className="event">
              <span className="event-t">+{secs(item.at)}</span>
              <span className="badge llm">LLM</span>
              <div className="event-main">
                <div>
                  Call {item.call.call} <span className="muted">· {item.call.model}</span>
                  {item.call.durationMs !== undefined ? (
                    <span className="muted">
                      {" "}
                      · {secs(item.call.durationMs)} · {fmt(item.call.usage?.prompt_tokens)} in /{" "}
                      {fmt(item.call.usage?.completion_tokens)} out
                    </span>
                  ) : (
                    <span className="muted"> · generating...</span>
                  )}
                </div>
                {item.call.toolCalls.map((tc, i) => (
                  <div key={i} className="muted small">
                    Requested <code>{tc.name}</code>: <code>{commandOf(tc.args)}</code>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <ToolEvent key={item.tool.id} tool={item.tool} />
          ),
        )}
        {trace?.error && <div className="event error">{trace.error}</div>}
      </div>
      <dl className="facts">
        <dt>Run</dt>
        <dd><code>{trace?.runId?.slice(0, 12) ?? "-"}</code></dd>
        <dt>Harness</dt>
        <dd>{trace?.harness ? HARNESS_NAMES[trace.harness] : "-"}</dd>
        <dt>Params</dt>
        <dd>{trace?.params ? describeParams(trace.params, trace.harness) : "-"}</dd>
        <dt>Duration</dt>
        <dd>{secs(trace?.durationMs)}</dd>
        <dt>Panel</dt>
        <dd><code>{chatId ?? "-"}</code></dd>
        <dt>Sandbox</dt>
        <dd>
          {sandbox ? (
            <>
              <code>{sandbox.name}</code> <span className="muted">{sandbox.phase}</span>
            </>
          ) : (
            <span className="muted">{sandbox === null ? "none yet" : "-"}</span>
          )}
        </dd>
        <dt>Model</dt>
        <dd>
          {info?.model ?? "-"}{" "}
          <Health
            ok={info?.llm?.ok}
            label={info?.llm?.provider === "crusoe" ? "Crusoe" : info?.llm?.version && `Ollama ${info.llm.version}`}
          />
          {info?.llm?.ok === false && info.llm.detail && <span className="muted"> ({info.llm.detail})</span>}
        </dd>
        <dt>History</dt>
        <dd>
          <Health ok={info?.storage?.postgres?.ok ?? undefined} label={info?.storage?.postgres?.version && `Postgres ${info.storage.postgres.version}`} />{" "}
          <Health ok={info?.storage?.redis?.ok ?? undefined} label="Redis" />
        </dd>
        <dt>Gateway</dt>
        <dd>
          <Health ok={info?.openshell?.ok} label={info?.openshell?.version && `OpenShell ${info.openshell.version}`} />
        </dd>
      </dl>
    </div>
  );
}

function Health({ ok, label }: { ok?: boolean; label?: string | false }) {
  if (ok === undefined) return <span className="muted">-</span>;
  return <span className={ok ? "health ok" : "health down"}>{ok ? label || "up" : "unreachable"}</span>;
}

function ToolEvent({ tool }: { tool: ToolRun }) {
  const out = tool.output === undefined ? null : parseToolOutput(tool.output);
  return (
    <div className="event">
      <span className="event-t">+{secs(tool.startedMs)}</span>
      <span className="badge tool">TOOL</span>
      <div className="event-main">
        <div>
          <code>{tool.name}</code>
          {out?.sandbox && (
            <span className="muted">
              {" "}
              · {out.sandbox}
              {out.created && " (created)"}
            </span>
          )}
          {out ? (
            <span className={out.exitCode === 0 ? "muted" : "exit-bad"}>
              {" "}
              · exit {out.exitCode ?? "?"} · {secs(tool.durationMs)}
            </span>
          ) : (
            <span className="muted"> · running in OpenShell...</span>
          )}
        </div>
        <pre className="cmd">$ {commandOf(tool.input)}</pre>
        {out && (out.stdout || out.stderr) && (
          <details>
            <summary className="small muted">Output</summary>
            {out.stdout && <pre className="out">{out.stdout}</pre>}
            {out.stderr && <pre className="out err">{out.stderr}</pre>}
          </details>
        )}
      </div>
    </div>
  );
}

function ThinkingTab({ calls, running }: { calls: LlmCall[]; running: boolean }) {
  const end = useRef<HTMLDivElement>(null);
  const length = calls.reduce((n, c) => n + c.thinking.length, 0);
  useEffect(() => {
    if (running) end.current?.scrollIntoView({ block: "end" });
  }, [length, running]);

  if (calls.length === 0) {
    return <p className="muted">{running ? "Waiting for the model..." : "No thinking trace for this turn."}</p>;
  }
  return (
    <div className="thinking">
      {calls.map((call) => (
        <div key={call.call} className="thought">
          <div className="thought-head">
            Call {call.call}
            {call.toolCalls.length > 0 && (
              <span className="muted"> · then called {call.toolCalls.map((t) => t.name).join(", ")}</span>
            )}
          </div>
          <pre>{call.thinking || (call.durationMs === undefined ? "..." : "(no thinking)")}</pre>
        </div>
      ))}
      <div ref={end} />
    </div>
  );
}

function UsageCards(props: { usage?: Usage; speed: number | null; calls: number; cost: number | null }) {
  const { usage, speed, calls, cost } = props;
  const cards: [string, string][] = [
    ["Tokens in", fmt(usage?.prompt_tokens)],
    ["Tokens out", fmt(usage?.completion_tokens)],
    ["Cached in", fmt(usage?.cached_tokens)],
    ["Thinking", fmt(usage?.reasoning_tokens)],
    ["Total", fmt(usage?.total_tokens)],
    ["Est. cost", formatUsd(cost)],
    ["LLM calls", String(calls)],
    ["Output speed", speed === null ? "-" : `${speed.toFixed(1)} tok/s`],
  ];
  return (
    <div className="cards">
      {cards.map(([label, value]) => (
        <div key={label} className="stat">
          <div className="stat-label">{label}</div>
          <div className="stat-value">{value}</div>
        </div>
      ))}
    </div>
  );
}

function TokensTab({ chat, message }: { chat?: Thread; message?: Message }) {
  const trace = message?.trace;
  const calls = trace?.calls ?? [];
  const genMs = calls.reduce((n, c) => n + (c.durationMs ?? 0), 0);
  const turns = chat?.messages.filter((m) => m.role === "assistant" && m.trace?.usage) ?? [];
  const total = chat ? chatUsage(chat) : undefined;
  const peak = Math.max(1, ...turns.map((m) => m.trace!.usage!.total_tokens));

  return (
    <div className="tokens">
      <div>
        <h3>This turn</h3>
        <UsageCards
          usage={trace?.usage}
          speed={tokensPerSecond(trace?.usage, genMs)}
          calls={calls.length}
          cost={costUsd(trace?.usage, trace?.pricing)}
        />
        <table>
          <thead>
            <tr>
              <th>Call</th>
              <th className="num">In</th>
              <th className="num">Out</th>
              <th className="num">Cached</th>
              <th className="num">Total</th>
              <th className="num">Cost</th>
              <th className="num">Time</th>
              <th className="num">tok/s</th>
            </tr>
          </thead>
          <tbody>
            {calls.map((c) => {
              const speed = tokensPerSecond(c.usage, c.durationMs);
              return (
                <tr key={c.call}>
                  <td>
                    {c.call}
                    {c.toolCalls.length > 0 && <span className="muted"> → {c.toolCalls[0].name}</span>}
                  </td>
                  <td className="num">{fmt(c.usage?.prompt_tokens)}</td>
                  <td className="num">{fmt(c.usage?.completion_tokens)}</td>
                  <td className="num">{fmt(c.usage?.cached_tokens)}</td>
                  <td className="num">{fmt(c.usage?.total_tokens)}</td>
                  <td className="num">{formatUsd(costUsd(c.usage, trace?.pricing))}</td>
                  <td className="num">{secs(c.durationMs)}</td>
                  <td className="num">{speed === null ? "-" : speed.toFixed(1)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <div>
        <h3>This panel</h3>
        <UsageCards
          usage={total}
          speed={null}
          calls={turns.reduce((n, m) => n + (m.trace?.calls.length ?? 0), 0)}
          cost={chat ? chatCost(chat) : null}
        />
        <div className="bars" aria-label="Tokens per turn">
          {turns.map((m, i) => {
            const u = m.trace!.usage!;
            return (
              <div key={m.id} className={m.id === message?.id ? "bar-row selected" : "bar-row"}>
                <span className="bar-label">Turn {i + 1}</span>
                <span className="bar-track">
                  <span className="bar in" style={{ width: `${(u.prompt_tokens / peak) * 100}%` }} />
                  <span className="bar out" style={{ width: `${(u.completion_tokens / peak) * 100}%` }} />
                </span>
                <span className="bar-value">{formatUsd(costUsd(u, m.trace!.pricing))}</span>
              </div>
            );
          })}
          {turns.length > 0 && (
            <div className="legend small muted">
              <span className="swatch in" /> in <span className="swatch out" /> out
            </div>
          )}
        </div>
        <Rates pricing={trace?.pricing} />
        <p className="small muted">
          Counts come from Crusoe&apos;s API. NeMo Agent Toolkit records them on every <code>LLM_END</code> step,
          through its LangChain callback handler. Costs are estimates from Crusoe&apos;s published per-token
          prices for the model; your invoice is the source of truth.
        </p>
      </div>
    </div>
  );
}

function Rates({ pricing }: { pricing?: Pricing }) {
  if (!pricing?.prompt) return null;
  return (
    <p className="small muted">
      Rates, USD per 1M tokens: input ${pricing.prompt} · cached input ${pricing.input_cache_reads ?? pricing.prompt} ·
      output ${pricing.completion}
    </p>
  );
}
