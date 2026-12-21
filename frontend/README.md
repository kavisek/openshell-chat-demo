# Frontend

A Next.js chat manager for the chat agent in `agent/`:

- A navigation bar with two tabs: **Chat**, and **Policies**, which shows each
  sandbox's OpenShell policy and the NetworkPolicies on its supervisor pod.
- A chat list on the left. The agent stores chats in Postgres, with reads cached
  in Redis. If the database is unavailable, the app keeps chats in the browser's
  local storage.
- The conversation, with replies that stream in as the model writes them.
- A resizable debug panel with three tabs: **Debug** (the run's LLM calls and
  OpenShell tool calls), **Thinking** (the model's thinking trace), and
  **Tokens** (token usage per call, per turn, and per chat).

The API routes in `src/app/api/` call the agent from the server:

| Route | Agent endpoint |
|---|---|
| `POST /api/chat` | `POST /v1/chat`, streamed through as server-sent events |
| `GET /api/agent/info` | `GET /v1/info` |
| `GET /api/chats` | `GET /v1/chats` |
| `GET`, `PUT`, `DELETE /api/chats/{id}` | `GET`, `PUT`, `DELETE /v1/chats/{id}` |
| `GET`, `DELETE /api/chats/{id}/sandbox` | `GET`, `DELETE /v1/chats/{id}/sandbox` |
| `GET /api/policies` | `GET /v1/policies` |

Set the agent's URL with `AGENT_URL`. The default, `http://127.0.0.1:8010`, is
the agent running on your host. In the cluster, it's
`http://chat-agent.openshell.svc.cluster.local`.

## Run Locally

1. Start the agent on port 8010. See [agent/README.md](../agent/README.md).
1. Start the frontend:

   ```sh
   npm install
   npm run dev
   ```

## Run the Checks

To lint, type-check, and test the frontend, run:

```sh
npm run lint
npx tsc --noEmit
npm test
```

The tests in `tests/` run on Node's built-in test runner, so they need no test
framework.

### TypeScript Versions

The frontend installs two TypeScript packages:

- `@typescript/native` is TypeScript 7, the `tsc` command that type-checks the
  code.
- `typescript` is an npm alias for `@typescript/typescript6`, the TypeScript 6
  compiler API. ESLint's TypeScript rules (`typescript-eslint`) and `next build`
  load TypeScript through this name, and TypeScript 7 doesn't have a compiler
  API yet.

When `typescript-eslint` supports TypeScript 7, replace both with a single
`typescript` dependency on TypeScript 7.
