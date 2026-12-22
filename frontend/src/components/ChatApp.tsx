"use client";

import { Fragment, type KeyboardEvent, type PointerEvent, useCallback, useEffect, useRef, useState } from "react";

import { type AgentInfo, DebugPanel, type SandboxStatus, type Tab } from "@/components/DebugPanel";
import { Markdown } from "@/components/Markdown";
import {
  type AgentEvent,
  applyEvent,
  type Chat,
  chatDocument,
  chatFromSummary,
  type ChatSummary,
  chatTurns,
  costUsd,
  emptyTrace,
  formatUsd,
  hasMessages,
  type Harness,
  HARNESS_NAMES,
  type Message,
  migrateChat,
  newChat,
  newId,
  type Panel,
  type RunParams,
  titleFrom,
} from "@/lib/chat";
import { browsesHistory, promptHistory, stepHistory } from "@/lib/history";

const STORAGE_KEY = "chat-manager:v1";
// Set once this browser's chats have been copied to the server.
const IMPORTED_KEY = "chat-manager:imported";
const SAVE_DELAY_MS = 800;
// Typed in the message box, lists each targeted panel's tools instead of sending.
const TOOL_COMMAND = /^\/tools?$/i;
// How long the Clear history button waits for its confirming second click.
const CONFIRM_MS = 4000;
const LAYOUT_KEY = "chat-manager:layout";
const SIZES_KEY = "chat-manager:sizes";
const SIDEBAR = { min: 180, max: 480, initial: 264 };
const SPLIT = { min: 0.2, max: 0.8, initial: 0.5 };

type Sizes = { sidebar: number; split: number };

function loadSizes(): Sizes {
  try {
    const raw = JSON.parse(localStorage.getItem(SIZES_KEY) ?? "{}") as Partial<Sizes>;
    return {
      sidebar: clamp(raw.sidebar ?? SIDEBAR.initial, SIDEBAR.min, SIDEBAR.max),
      split: clamp(raw.split ?? SPLIT.initial, SPLIT.min, SPLIT.max),
    };
  } catch {
    return { sidebar: SIDEBAR.initial, split: SPLIT.initial };
  }
}
const SUGGESTIONS = [
  "Is 221 prime? Check it in the sandbox with factor.",
  "What OS and kernel is the sandbox running?",
  "Create notes.txt with three facts about Kubernetes, then count its words.",
];
const SIDES = ["Left", "Right"] as const;
const MAX_TOKENS = [null, 256, 1024, 4096, 16384];

type Layout = "split" | "single";
// Where chats live: Postgres through the agent, or this browser when the agent has no
// database. "loading" until the first GET /api/chats answers.
type Storage = "loading" | "server" | "browser";
type Target = "both" | 0 | 1;

function loadChats(): Chat[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    const chats = raw ? (JSON.parse(raw) as Chat[]).map(migrateChat) : [];
    // A turn that was streaming when the page closed can't resume.
    return chats.map((c) => ({
      ...c,
      panels: c.panels.map((p) => ({
        ...p,
        messages: p.messages.map((m) =>
          m.trace?.status === "running" ? { ...m, trace: { ...m.trace, status: "stopped" } } : m,
        ),
      })),
    }));
  } catch {
    return [];
  }
}

function relativeTime(ms: number): string {
  const s = Math.round((Date.now() - ms) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(ms).toLocaleDateString();
}

export default function ChatApp() {
  const [chats, setChats] = useState<Chat[]>(() => {
    const stored = loadChats();
    return stored.length ? stored : [newChat()];
  });
  const [activeId, setActiveId] = useState<string>(() => chats[0].id);
  const [layout, setLayout] = useState<Layout>(() =>
    localStorage.getItem(LAYOUT_KEY) === "single" ? "single" : "split",
  );
  const [focus, setFocus] = useState<0 | 1>(0);
  const [target, setTarget] = useState<Target>("both");
  // Panel ID -> chat ID, for every panel with a turn in flight.
  const [running, setRunning] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<Record<string, string>>({});
  const [sandboxes, setSandboxes] = useState<Record<string, SandboxStatus>>({});
  const [draft, setDraft] = useState("");
  // Where Up and Down are in the sent-message history: -1 is the draft being typed,
  // which is kept in historyDraft while you browse.
  const [historyIndex, setHistoryIndex] = useState(-1);
  const historyDraft = useRef("");
  const [tab, setTab] = useState<Tab>("debug");
  const [debugHeight, setDebugHeight] = useState(260);
  // The sidebar's width in pixels, and the left panel's share of the split screen.
  const [sizes, setSizes] = useState<Sizes>(loadSizes);
  const panelsRef = useRef<HTMLDivElement>(null);
  const [info, setInfo] = useState<AgentInfo | null>(null);

  const [storage, setStorage] = useState<Storage>("loading");
  // Panels showing their tool list after /tool. Not saved, and not sent to the model.
  const [toolLists, setToolLists] = useState<Record<string, boolean>>({});
  // Set while Clear history waits for its confirming click.
  const [confirmClear, setConfirmClear] = useState(false);
  // The JSON last saved for each chat, so only changed chats are sent.
  const saved = useRef(new Map<string, string>());

  const aborts = useRef(new Map<string, AbortController>());

  const active = chats.find((c) => c.id === activeId) ?? chats[0];
  const visible = layout === "split" ? [0, 1] : [focus];
  const targets = layout === "single" ? [focus] : target === "both" ? [0, 1] : [target];
  const busy = targets.some((i) => active.panels[i] && running[active.panels[i].id]);
  const activeRunning = active.panels.some((p) => running[p.id]);

  // Load the chat list from the server. On the first load, copy this browser's chats
  // to the server, so history from before the database isn't lost.
  useEffect(() => {
    let cancelled = false;
    async function load() {
      let summaries: ChatSummary[];
      try {
        const res = await fetch("/api/chats", { cache: "no-store" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        summaries = ((await res.json()) as { items: ChatSummary[] }).items;
      } catch {
        if (!cancelled) setStorage("browser");
        return;
      }
      const onServer = new Set(summaries.map((s) => s.id));
      const local = localStorage.getItem(IMPORTED_KEY) ? [] : loadChats().filter((c) => hasMessages(c));
      const imported: Chat[] = [];
      for (const chat of local.filter((c) => !onServer.has(c.id))) {
        const body = JSON.stringify(chatDocument(chat));
        const res = await fetch(`/api/chats/${chat.id}`, { method: "PUT", body }).catch(() => null);
        if (res?.ok) {
          saved.current.set(chat.id, body);
          imported.push(chat);
        }
      }
      localStorage.setItem(IMPORTED_KEY, new Date().toISOString());
      if (cancelled) return;
      const list = [...imported, ...summaries.map(chatFromSummary)].sort((a, b) => b.updatedAt - a.updatedAt);
      const fresh = newChat();
      setChats(list.length ? list : [fresh]);
      setActiveId(list.length ? list[0].id : fresh.id);
      setStorage("server");
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, []);

  // Load a listed chat's panels and messages when it's opened.
  const activeSummary = active.summary ? active.id : null;
  useEffect(() => {
    if (!activeSummary) return;
    let cancelled = false;
    fetch(`/api/chats/${activeSummary}`, { cache: "no-store" })
      .then((r) => (r.ok ? (r.json() as Promise<Chat>) : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((doc) => {
        if (cancelled) return;
        saved.current.set(doc.id, JSON.stringify(chatDocument(doc)));
        setChats((all) => all.map((c) => (c.id === doc.id ? migrateChat(doc) : c)));
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [activeSummary]);

  // Save changed chats a moment after they settle: to Postgres through the agent, or to
  // this browser. A chat with a turn in flight waits until the turn ends.
  const runningKey = Object.keys(running).join(",");
  useEffect(() => {
    if (storage === "loading") return;
    const id = setTimeout(() => {
      if (storage === "browser") {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(chats));
        return;
      }
      const busyChats = new Set(Object.values(running));
      for (const chat of chats) {
        if (chat.summary || !hasMessages(chat) || busyChats.has(chat.id)) continue;
        const body = JSON.stringify(chatDocument(chat));
        if (saved.current.get(chat.id) === body) continue;
        saved.current.set(chat.id, body);
        void fetch(`/api/chats/${chat.id}`, { method: "PUT", body })
          .then((r) => {
            if (!r.ok) saved.current.delete(chat.id);
          })
          .catch(() => saved.current.delete(chat.id));
      }
    }, SAVE_DELAY_MS);
    return () => clearTimeout(id);
    // runningKey stands in for running, so a finished turn triggers a save.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chats, storage, runningKey]);

  useEffect(() => localStorage.setItem(LAYOUT_KEY, layout), [layout]);
  useEffect(() => localStorage.setItem(SIZES_KEY, JSON.stringify(sizes)), [sizes]);

  const setSidebar = (width: number) =>
    setSizes((s) => ({ ...s, sidebar: Math.round(clamp(width, SIDEBAR.min, SIDEBAR.max)) }));
  const setSplit = (share: number) => setSizes((s) => ({ ...s, split: clamp(share, SPLIT.min, SPLIT.max) }));
  const splitAt = (clientX: number) => {
    const box = panelsRef.current?.getBoundingClientRect();
    if (box && box.width > 0) setSplit((clientX - box.left) / box.width);
  };
  const shares = visible.length === 2 ? [sizes.split, 1 - sizes.split] : [1];
  const panelColumns = shares.map((f) => `minmax(0, ${f}fr)`).join(" 6px ");
  const paramColumns = shares.map((f) => `minmax(0, ${f}fr)`).join(" ");

  useEffect(() => {
    const load = () =>
      fetch("/api/agent/info", { cache: "no-store" })
        .then((r) => r.json())
        .then(setInfo)
        .catch(() => setInfo({ detail: "unreachable" }));
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, []);

  const refreshSandbox = useCallback(async (panelId: string) => {
    let status: SandboxStatus;
    try {
      const res = await fetch(`/api/chats/${panelId}/sandbox`, { cache: "no-store" });
      status = res.status === 404 ? null : res.ok ? await res.json() : undefined;
    } catch {
      status = undefined;
    }
    setSandboxes((all) => ({ ...all, [panelId]: status }));
  }, []);

  const panelIds = active.panels.map((p) => p.id).join(",");
  useEffect(() => {
    // Ask the agent for each panel's sandbox phase whenever the chat changes.
    const id = setTimeout(() => panelIds.split(",").forEach((p) => void refreshSandbox(p)), 0);
    return () => clearTimeout(id);
  }, [panelIds, refreshSandbox]);

  const updatePanel = (chatId: string, panelId: string, fn: (p: Panel) => Panel) =>
    setChats((all) =>
      all.map((c) => (c.id === chatId ? { ...c, panels: c.panels.map((p) => (p.id === panelId ? fn(p) : p)) } : c)),
    );

  function startChat() {
    const empty = chats.find((c) => !c.summary && !hasMessages(c));
    if (empty) {
      setActiveId(empty.id);
      return;
    }
    const chat = newChat();
    setChats((all) => [chat, ...all]);
    setActiveId(chat.id);
  }

  // Stops a chat's turns, and deletes its sandboxes and its saved copy on the server.
  async function discardChat(id: string) {
    let chat = chats.find((c) => c.id === id);
    if (chat?.summary) {
      // A listed chat hasn't loaded its panels: fetch them to find the sandboxes.
      chat = await fetch(`/api/chats/${id}`, { cache: "no-store" })
        .then((r) => (r.ok ? (r.json() as Promise<Chat>) : chat))
        .catch(() => chat);
    }
    for (const p of chat?.panels ?? []) {
      aborts.current.get(p.id)?.abort();
      // Deleting a chat deletes each panel's OpenShell sandbox too.
      void fetch(`/api/chats/${p.id}/sandbox`, { method: "DELETE" }).catch(() => undefined);
    }
    if (storage === "server") {
      saved.current.delete(id);
      void fetch(`/api/chats/${id}`, { method: "DELETE" }).catch(() => undefined);
    }
  }

  async function deleteChat(id: string) {
    await discardChat(id);
    const rest = chats.filter((c) => c.id !== id);
    const next = rest.length ? rest : [newChat()];
    setChats(next);
    if (id === activeId) setActiveId(next[0].id);
  }

  // Deletes every chat, with its sandboxes, and starts a new one. The first click asks
  // for a second one within a few seconds.
  async function clearHistory() {
    if (!confirmClear) {
      setConfirmClear(true);
      setTimeout(() => setConfirmClear(false), CONFIRM_MS);
      return;
    }
    setConfirmClear(false);
    const ids = chats.map((c) => c.id);
    await Promise.all(ids.map((id) => discardChat(id)));
    const fresh = newChat();
    setChats([fresh]);
    setActiveId(fresh.id);
    setToolLists({});
  }

  function setPanelConfig(panelId: string, change: { harness?: Harness; params?: Partial<RunParams> }) {
    updatePanel(active.id, panelId, (p) => ({
      ...p,
      harness: change.harness ?? p.harness,
      params: { ...p.params, ...change.params },
    }));
  }

  function send(text: string) {
    const content = text.trim();
    if (!content) return;
    setHistoryIndex(-1);
    const chat = active;
    const ids = targets.map((i) => chat.panels[i]?.id).filter((id): id is string => Boolean(id));
    if (TOOL_COMMAND.test(content)) {
      setToolLists((all) => ({ ...all, ...Object.fromEntries(ids.map((id) => [id, true])) }));
      setDraft("");
      return;
    }
    if (busy) return;
    setToolLists((all) => Object.fromEntries(Object.entries(all).filter(([id]) => !ids.includes(id))));
    const now = Date.now();
    setChats((all) =>
      all.map((c) => (c.id === chat.id ? { ...c, title: chatTurns(c) ? c.title : titleFrom(content), updatedAt: now } : c)),
    );
    setDraft("");
    for (const i of targets) {
      const panel = chat.panels[i];
      if (panel) void runPanel(chat.id, panel, content, now);
    }
  }

  async function runPanel(chatId: string, panel: Panel, content: string, now: number) {
    const user: Message = { id: newId(), role: "user", content, createdAt: now };
    const reply: Message = {
      id: newId(),
      role: "assistant",
      content: "",
      createdAt: now,
      trace: emptyTrace(info?.llm?.pricing ?? undefined, panel.harness, panel.params),
    };
    const history = [...panel.messages, user]
      .filter((m) => m.content.trim())
      .map((m) => ({ role: m.role, content: m.content }));

    updatePanel(chatId, panel.id, (p) => ({ ...p, messages: [...p.messages, user, reply] }));
    setSelected((all) => ({ ...all, [panel.id]: reply.id }));
    setRunning((all) => ({ ...all, [panel.id]: chatId }));

    const controller = new AbortController();
    aborts.current.set(panel.id, controller);
    const patch = (fn: (m: Message) => Message) =>
      updatePanel(chatId, panel.id, (p) => ({ ...p, messages: p.messages.map((m) => (m.id === reply.id ? fn(m) : m)) }));
    const fail = (detail: string, status: "error" | "stopped" = "error") =>
      patch((m) => ({ ...m, trace: { ...(m.trace ?? emptyTrace()), status, error: detail } }));

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ chat_id: panel.id, messages: history, harness: panel.harness, params: panel.params }),
        signal: controller.signal,
      });
      if (!res.ok || !res.body) {
        const body = await res.json().catch(() => ({}));
        fail(typeof body.detail === "string" ? body.detail : `The agent returned HTTP ${res.status}.`);
        return;
      }
      const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer = "";
      let finished = false;
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value;
        let end: number;
        while ((end = buffer.indexOf("\n\n")) >= 0) {
          const block = buffer.slice(0, end);
          buffer = buffer.slice(end + 2);
          for (const line of block.split("\n")) {
            if (!line.startsWith("data: ")) continue;
            const event = JSON.parse(line.slice(6)) as AgentEvent;
            if (event.type === "final" || event.type === "error") finished = true;
            patch((m) => applyEvent(m, event));
          }
        }
      }
      if (!finished) fail("The stream ended before the agent finished.");
    } catch (error) {
      if (controller.signal.aborted) fail("Stopped.", "stopped");
      else fail(error instanceof Error ? error.message : String(error));
    } finally {
      aborts.current.delete(panel.id);
      setRunning((all) => {
        const rest = { ...all };
        delete rest[panel.id];
        return rest;
      });
      setChats((all) => all.map((c) => (c.id === chatId ? { ...c, updatedAt: Date.now() } : c)));
      void refreshSandbox(panel.id);
    }
  }

  function clearPanel(panelId: string) {
    // Clears the conversation only. The panel keeps its harness, parameters, and sandbox.
    updatePanel(active.id, panelId, (p) => ({ ...p, messages: [] }));
    setSelected((all) => {
      const rest = { ...all };
      delete rest[panelId];
      return rest;
    });
  }

  function stopAll() {
    for (const p of active.panels) aborts.current.get(p.id)?.abort();
  }

  /** Up and Down recall the messages you sent before, newest first, as in a shell. */
  function browseHistory(e: KeyboardEvent<HTMLTextAreaElement>, direction: "older" | "newer") {
    const box = e.currentTarget;
    if (!browsesHistory(box.value, box.selectionStart, box.selectionEnd, direction)) return;
    const history = promptHistory(chats);
    const next = stepHistory(historyIndex, direction, history.length);
    if (next === historyIndex) return;
    e.preventDefault();
    if (historyIndex === -1) historyDraft.current = draft;
    const text = next === -1 ? historyDraft.current : history[next];
    setHistoryIndex(next);
    setDraft(text);
    // Put the cursor at the end, so the next Up or Down keeps browsing.
    requestAnimationFrame(() => box.setSelectionRange(text.length, text.length));
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.nativeEvent.isComposing) return;
    const plain = !e.shiftKey && !e.altKey && !e.metaKey && !e.ctrlKey;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send(draft);
    } else if ((e.key === "ArrowUp" || e.key === "ArrowDown") && plain) {
      browseHistory(e, e.key === "ArrowUp" ? "older" : "newer");
    }
  }

  const sorted = [...chats].sort((a, b) => b.updatedAt - a.updatedAt);
  const runningChats = new Set(Object.values(running));
  const available = new Set(info?.harnesses?.map((h) => h.id) ?? Object.keys(HARNESS_NAMES));

  return (
    <div className="app" style={{ gridTemplateColumns: `${sizes.sidebar}px 6px minmax(0, 1fr)` }}>
      <aside className="sidebar">
        <button className="new-chat" onClick={startChat}>
          + New chat
        </button>
        <nav className="chat-list" aria-label="Chats">
          {sorted.map((c) => (
            <div key={c.id} className={c.id === active.id ? "chat-item active" : "chat-item"}>
              <button className="chat-open" onClick={() => setActiveId(c.id)} title={c.title}>
                <span className="chat-title">
                  {runningChats.has(c.id) && <span className="spinner" aria-label="running" />}
                  {c.title}
                </span>
                <span className="chat-meta">
                  {chatTurns(c)} turns ·{" "}
                  {(c.summary?.harnesses ?? c.panels.map((p) => p.harness)).map((h) => HARNESS_NAMES[h]).join(" vs ")} ·{" "}
                  {relativeTime(c.updatedAt)}
                </span>
              </button>
              <button
                className="chat-delete"
                onClick={() => void deleteChat(c.id)}
                aria-label={`Delete ${c.title} and its sandboxes`}
                title="Delete chat and its sandboxes"
              >
                ×
              </button>
            </div>
          ))}
        </nav>
        <button
          type="button"
          className={confirmClear ? "clear-history confirm" : "clear-history"}
          onClick={() => void clearHistory()}
          disabled={!chats.some((c) => c.summary || hasMessages(c))}
          title="Delete every chat and its sandboxes"
        >
          {confirmClear
            ? `Click again to delete ${chats.length} chat${chats.length === 1 ? "" : "s"}`
            : "Clear history"}
        </button>
        <div className="sidebar-foot small muted">
          {storage === "browser"
            ? "Chats are stored in this browser, because the agent has no database."
            : "Chats are stored in Postgres, with reads cached in Redis."}{" "}
          Each panel runs its tool calls in its own OpenShell sandbox.
        </div>
      </aside>
      <VSplitter
        label="Resize chat list"
        value={sizes.sidebar}
        min={SIDEBAR.min}
        max={SIDEBAR.max}
        onDrag={setSidebar}
        onStep={(d) => setSidebar(sizes.sidebar + d * 16)}
        onReset={() => setSidebar(SIDEBAR.initial)}
      />

      <div className="main">
        <header className="topbar">
          <h1>{active.title}</h1>
          <div className="chips">
            <span
              className="chip"
              title={
                storage === "server"
                  ? "Chats are saved in Postgres, with reads cached in Redis"
                  : storage === "browser"
                    ? "The agent has no database, so chats are saved in this browser"
                    : "Loading chats"
              }
            >
              <span
                className={
                  storage === "browser"
                    ? "dot idle"
                    : storage === "server" && info?.storage?.postgres?.ok
                      ? "dot ok"
                      : storage === "loading"
                        ? "dot idle"
                        : "dot down"
                }
              />
              {storage === "browser" ? "Browser storage" : "Postgres"}
            </span>
            <span className="chip">
              <span className={info?.llm?.ok ? "dot ok" : "dot down"} />
              {info?.model ?? "model"}
            </span>
            <span className="chip">
              <span className={info?.openshell?.ok ? "dot ok" : "dot down"} />
              OpenShell
            </span>
            <Segmented
              label="Layout"
              value={layout}
              options={[
                ["split", "Split"],
                ["single", "Single"],
              ]}
              onChange={setLayout}
            />
          </div>
        </header>

        <div className="panels" ref={panelsRef} style={{ gridTemplateColumns: panelColumns }}>
          {active.summary && <div className="empty muted">Loading chat...</div>}
          {visible.map((i, n) => {
            const panel = active.panels[i];
            if (!panel) return null;
            return (
              <Fragment key={panel.id}>
                {n > 0 && (
                  <VSplitter
                    label="Resize panels"
                    value={Math.round(sizes.split * 100)}
                    min={SPLIT.min * 100}
                    max={SPLIT.max * 100}
                    onDrag={splitAt}
                    onStep={(d) => setSplit(sizes.split + d * 0.02)}
                    onReset={() => setSplit(SPLIT.initial)}
                  />
                )}
                <PanelView
                side={SIDES[i]}
                panel={panel}
                info={info}
                sandbox={sandboxes[panel.id]}
                selectedId={selected[panel.id]}
                onSelect={(id) => setSelected((all) => ({ ...all, [panel.id]: id }))}
                running={Boolean(running[panel.id])}
                targeted={targets.includes(i)}
                tab={tab}
                onTab={setTab}
                debugHeight={debugHeight}
                onDebugHeight={setDebugHeight}
                onSuggestion={send}
                onClear={() => clearPanel(panel.id)}
                busy={busy}
                showTools={Boolean(toolLists[panel.id])}
                onCloseTools={() => setToolLists((all) => ({ ...all, [panel.id]: false }))}
              />
              </Fragment>
            );
          })}
        </div>

        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault();
            send(draft);
          }}
        >
          <div className="params-row" style={{ gridTemplateColumns: paramColumns }}>
            {visible.map((i) => {
              const panel = active.panels[i];
              if (!panel) return null;
              return (
                <ParamsBar
                  key={panel.id}
                  side={SIDES[i]}
                  panel={panel}
                  available={available}
                  disabled={Boolean(running[panel.id])}
                  onChange={(change) => setPanelConfig(panel.id, change)}
                />
              );
            })}
          </div>
          <div className="composer-row">
            {layout === "split" ? (
              <Segmented
                label="Send to"
                value={target}
                options={[
                  ["both", "Both"],
                  [0, "Left"],
                  [1, "Right"],
                ]}
                onChange={setTarget}
              />
            ) : (
              <Segmented
                label="Panel"
                value={focus}
                options={[
                  [0, "Left"],
                  [1, "Right"],
                ]}
                onChange={setFocus}
              />
            )}
            <textarea
              value={draft}
              onChange={(e) => {
                // Editing a recalled message makes it the new draft.
                setDraft(e.target.value);
                setHistoryIndex(-1);
              }}
              onKeyDown={onKeyDown}
              placeholder={
                targets.length > 1
                  ? "Message both panels (Enter to send, Shift+Enter for a new line, Up for earlier messages, /tool lists the tools)"
                  : `Message the ${SIDES[targets[0]].toLowerCase()} panel (Enter to send, Up for earlier messages, /tool lists the tools)`
              }
              rows={2}
              aria-label="Message"
            />
            {activeRunning ? (
              <button type="button" className="stop" onClick={stopAll}>
                Stop
              </button>
            ) : (
              <button type="submit" disabled={busy || !draft.trim()}>
                Send
              </button>
            )}
          </div>
        </form>
      </div>
    </div>
  );
}

/**
 * A vertical divider you drag to resize the columns on either side of it. Arrow keys
 * step it, and a double-click resets it.
 */
function VSplitter(props: {
  label: string;
  value: number;
  min: number;
  max: number;
  onDrag: (clientX: number) => void;
  onStep: (direction: number) => void;
  onReset: () => void;
}) {
  return (
    <div
      className="vsplit"
      role="separator"
      aria-orientation="vertical"
      aria-label={props.label}
      aria-valuenow={props.value}
      aria-valuemin={props.min}
      aria-valuemax={props.max}
      tabIndex={0}
      title="Drag to resize. Double-click to reset."
      onPointerDown={(e) => {
        e.preventDefault();
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (e.currentTarget.hasPointerCapture(e.pointerId)) props.onDrag(e.clientX);
      }}
      onDoubleClick={props.onReset}
      onKeyDown={(e) => {
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          props.onStep(e.key === "ArrowLeft" ? -1 : 1);
        }
      }}
    />
  );
}

function Segmented<T extends string | number>(props: {
  label: string;
  value: T;
  options: [T, string][];
  onChange: (value: T) => void;
}) {
  return (
    <div className="segmented" role="radiogroup" aria-label={props.label}>
      {props.options.map(([value, text]) => (
        <button
          key={String(value)}
          type="button"
          role="radio"
          aria-checked={props.value === value}
          className={props.value === value ? "seg active" : "seg"}
          onClick={() => props.onChange(value)}
        >
          {text}
        </button>
      ))}
    </div>
  );
}

function ParamsBar(props: {
  side: string;
  panel: Panel;
  available: Set<string>;
  disabled: boolean;
  onChange: (change: { harness?: Harness; params?: Partial<RunParams> }) => void;
}) {
  const { side, panel, available, disabled, onChange } = props;
  const p = panel.params;
  const nat = panel.harness === "nat";
  return (
    <fieldset className="params" disabled={disabled} aria-label={`${side} panel parameters`}>
      <span className="params-side">{side}</span>
      <label title="The agent harness that runs this panel's turns">
        <select value={panel.harness} onChange={(e) => onChange({ harness: e.target.value as Harness })}>
          {(Object.keys(HARNESS_NAMES) as Harness[]).map((h) => (
            <option key={h} value={h} disabled={!available.has(h)}>
              {HARNESS_NAMES[h]}
            </option>
          ))}
        </select>
      </label>
      <label title="Sampling temperature, 0 to 2">
        Temp
        <input
          type="number"
          min={0}
          max={2}
          step={0.1}
          value={p.temperature}
          onChange={(e) => onChange({ params: { temperature: clamp(Number(e.target.value), 0, 2) } })}
        />
      </label>
      <label title="Cap on output tokens per LLM call, thinking included">
        Max out
        <select
          value={p.max_tokens ?? ""}
          onChange={(e) => onChange({ params: { max_tokens: e.target.value ? Number(e.target.value) : null } })}
        >
          {MAX_TOKENS.map((n) => (
            <option key={n ?? "auto"} value={n ?? ""}>
              {n ? n.toLocaleString() : "Auto"}
            </option>
          ))}
        </select>
      </label>
      <label title="Ask the model to think before it answers">
        <input type="checkbox" checked={p.thinking} onChange={(e) => onChange({ params: { thinking: e.target.checked } })} />
        Thinking
      </label>
      <label title={nat ? "NeMo Agent Toolkit takes its step limit from workflow.yml" : "Cap on LLM calls in one turn"}>
        Steps
        <input
          type="number"
          min={1}
          max={25}
          value={p.max_steps}
          disabled={nat}
          onChange={(e) => onChange({ params: { max_steps: Math.round(clamp(Number(e.target.value), 1, 25)) } })}
        />
      </label>
    </fieldset>
  );
}

function clamp(n: number, min: number, max: number): number {
  return Number.isFinite(n) ? Math.min(Math.max(n, min), max) : min;
}

function PanelView(props: {
  side: string;
  panel: Panel;
  info: AgentInfo | null;
  sandbox: SandboxStatus;
  selectedId?: string;
  onSelect: (id: string) => void;
  running: boolean;
  targeted: boolean;
  tab: Tab;
  onTab: (tab: Tab) => void;
  debugHeight: number;
  onDebugHeight: (height: number) => void;
  onSuggestion: (text: string) => void;
  onClear: () => void;
  busy: boolean;
  showTools: boolean;
  onCloseTools: () => void;
}) {
  const { side, panel, info, sandbox, selectedId, onSelect, running, targeted, busy } = props;
  const endRef = useRef<HTMLDivElement>(null);
  const replies = panel.messages.filter((m) => m.role === "assistant");
  const selected = replies.find((m) => m.id === selectedId) ?? replies[replies.length - 1];
  const harness = info?.harnesses?.find((h) => h.id === panel.harness);

  const lastContent = panel.messages[panel.messages.length - 1]?.content.length ?? 0;
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [panel.messages.length, lastContent, props.showTools]);

  // Drag the divider between the conversation and the debug panel.
  function onSplitterDown(e: PointerEvent<HTMLDivElement>) {
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  function onSplitterMove(e: PointerEvent<HTMLDivElement>) {
    const box = e.currentTarget.parentElement?.getBoundingClientRect();
    if (!e.currentTarget.hasPointerCapture(e.pointerId) || !box) return;
    props.onDebugHeight(Math.min(Math.max(box.bottom - e.clientY, 120), box.height * 0.75));
  }

  return (
    <section className={targeted ? "panel targeted" : "panel"} aria-label={`${side} panel`}>
      <div className="panel-head">
        <span className="panel-side">{side}</span>
        <strong>{HARNESS_NAMES[panel.harness]}</strong>
        {harness?.version && <span className="muted small">{harness.version}</span>}
        {running && <span className="spinner" aria-label="running" />}
        <button
          type="button"
          className="panel-clear"
          onClick={props.onClear}
          disabled={running || panel.messages.length === 0}
          title="Clear this panel's conversation. The sandbox and its files stay."
        >
          Clear
        </button>
        <span className="chip panel-sandbox">
          <span className={sandbox ? "dot ok" : "dot idle"} />
          {sandbox ? sandbox.name : "no sandbox yet"}
        </span>
      </div>

      <div className="messages">
        {panel.messages.length === 0 ? (
          <div className="empty">
            <h2>{HARNESS_NAMES[panel.harness]}</h2>
            <p className="muted">
              Runs {info?.model?.split("/").pop() ?? "the model"} on Crusoe. Tool calls run in this panel&apos;s
              OpenShell sandbox.
            </p>
            <div className="suggestions">
              {SUGGESTIONS.map((s) => (
                <button key={s} type="button" className="suggestion" onClick={() => props.onSuggestion(s)} disabled={busy}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        ) : (
          panel.messages.map((m) =>
            m.role === "user" ? (
              <div key={m.id} className="msg user">
                <div className="bubble">{m.content}</div>
              </div>
            ) : (
              <div
                key={m.id}
                className={m.id === selected?.id ? "msg assistant selected" : "msg assistant"}
                onClick={() => onSelect(m.id)}
              >
                <div className="bubble">
                  {m.content ? (
                    <Markdown text={m.content} />
                  ) : m.trace?.status === "running" ? (
                    <RunningHint message={m} />
                  ) : null}
                  {m.trace?.error && <div className="msg-error">{m.trace.error}</div>}
                  {m.trace && m.trace.status !== "running" && (
                    <div className="msg-foot">
                      {m.trace.tools.length > 0 &&
                        `${m.trace.tools.length} tool call${m.trace.tools.length > 1 ? "s" : ""} · `}
                      {m.trace.usage ? `${m.trace.usage.total_tokens.toLocaleString()} tokens` : ""}
                      {m.trace.usage && m.trace.pricing && (
                        <span title="Estimated from Crusoe's per-token prices for this model">
                          {" "}
                          · ~{formatUsd(costUsd(m.trace.usage, m.trace.pricing))}
                        </span>
                      )}
                      {m.trace.durationMs !== undefined && ` · ${(m.trace.durationMs / 1000).toFixed(1)} s`}
                    </div>
                  )}
                </div>
              </div>
            ),
          )
        )}
        {props.showTools && (
          <div className="tool-list">
            <div className="tool-list-head">
              <strong>Tools in {HARNESS_NAMES[panel.harness]}</strong>
              <button type="button" className="panel-clear" onClick={props.onCloseTools} aria-label="Close tool list">
                ×
              </button>
            </div>
            {harness?.tools?.length ? (
              <ul>
                {harness.tools.map((t) => (
                  <li key={t.name}>
                    <code>{t.name}</code> <span className="muted">{t.description}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted small">The agent didn&apos;t report this harness&apos;s tools.</p>
            )}
          </div>
        )}
        <div ref={endRef} />
      </div>

      <div
        className="splitter"
        role="separator"
        aria-orientation="horizontal"
        aria-label="Resize debug panel"
        onPointerDown={onSplitterDown}
        onPointerMove={onSplitterMove}
      />
      <div style={{ height: props.debugHeight }} className="debug-wrap">
        <DebugPanel
          tab={props.tab}
          onTab={props.onTab}
          chat={panel}
          message={selected}
          info={info}
          sandbox={sandbox}
        />
      </div>
    </section>
  );
}

function RunningHint({ message }: { message: Message }) {
  const trace = message.trace!;
  const tool = trace.tools.find((t) => t.output === undefined);
  const thinking = trace.calls.length > 0 && trace.calls[trace.calls.length - 1].durationMs === undefined;
  return (
    <span className="muted running">
      <span className="spinner" />
      {tool
        ? tool.name === "web_search"
          ? "Searching Wikipedia from the OpenShell sandbox..."
          : "Running a command in the OpenShell sandbox..."
        : thinking
          ? "Thinking..."
          : "Starting..."}
    </span>
  );
}
