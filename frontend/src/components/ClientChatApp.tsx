"use client";

import dynamic from "next/dynamic";
import { useEffect, useState } from "react";

import { PoliciesView } from "@/components/PoliciesView";

// Chats live in localStorage, so the app renders only in the browser. Rendering it on
// the server would produce an empty list that doesn't match the hydrated one.
const ChatApp = dynamic(() => import("@/components/ChatApp"), {
  ssr: false,
  loading: () => <div className="loading">Loading chats...</div>,
});

type View = "chat" | "policies";

const VIEWS: { id: View; label: string }[] = [
  { id: "chat", label: "Chat" },
  { id: "policies", label: "Policies" },
];

function viewFromHash(): View {
  return typeof window !== "undefined" && window.location.hash === "#policies" ? "policies" : "chat";
}

export default function ClientChatApp() {
  const [view, setView] = useState<View>("chat");

  // The URL hash keeps the tab across reloads and makes it linkable.
  useEffect(() => {
    const sync = () => setView(viewFromHash());
    sync();
    window.addEventListener("hashchange", sync);
    return () => window.removeEventListener("hashchange", sync);
  }, []);

  function open(next: View) {
    setView(next);
    history.replaceState(null, "", next === "chat" ? window.location.pathname : `#${next}`);
  }

  return (
    <div className="shell">
      <nav className="navbar" aria-label="Main">
        <span className="brand">
          <span className="brand-mark" aria-hidden />
          OpenShell Chat
        </span>
        <div className="nav-tabs" role="tablist">
          {VIEWS.map((v) => (
            <button
              key={v.id}
              role="tab"
              aria-selected={view === v.id}
              className={view === v.id ? "nav-tab active" : "nav-tab"}
              onClick={() => open(v.id)}
            >
              {v.label}
            </button>
          ))}
        </div>
      </nav>
      {/* The chat stays mounted while another tab is open, so running turns continue. */}
      <div className="view" hidden={view !== "chat"}>
        <ChatApp />
      </div>
      {view === "policies" && (
        <div className="view">
          <PoliciesView />
        </div>
      )}
    </div>
  );
}
