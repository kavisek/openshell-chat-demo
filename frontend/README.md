# Frontend

A Next.js chat manager for the chat agent in `agent/`:

- A chat list on the left. Chats are stored in the browser's local storage.
- The conversation, with replies that stream in as the model writes them.
- A resizable debug panel with three tabs: **Debug** (the run's LLM calls and
  OpenShell tool calls), **Thinking** (the model's thinking trace), and
  **Tokens** (token usage per call, per turn, and per chat).

The API routes in `src/app/api/` call the agent from the server:

| Route | Agent endpoint |
|---|---|
| `POST /api/chat` | `POST /v1/chat`, streamed through as server-sent events |
| `GET /api/agent/info` | `GET /v1/info` |
| `GET`, `DELETE /api/chats/{id}/sandbox` | `GET`, `DELETE /v1/chats/{id}/sandbox` |

Set the agent's URL with `AGENT_URL`. The default, `http://127.0.0.1:8010`, is
the agent running on your host. In the cluster, it's
`http://chat-agent.openshell.svc.cluster.local`.

## Run locally

1. Start the agent on port 8010. See [agent/README.md](../agent/README.md).
1. Start the frontend:

   ```sh
   npm install
   npm run dev
   ```
