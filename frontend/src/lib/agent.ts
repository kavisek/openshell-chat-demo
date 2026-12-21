// Server-only: where the chat agent runs. In the cluster, the agent's Service; on the
// host, `uv run fastapi dev src/agent/main.py --port 8010` in agent/.
export function agentUrl(): string {
  return process.env.AGENT_URL ?? "http://127.0.0.1:8010";
}

// OpenShell caps sandbox names at 19 characters, and a chat's sandbox is chat-<id>.
export const CHAT_ID = /^[A-Za-z0-9][A-Za-z0-9-]{0,13}$/;
