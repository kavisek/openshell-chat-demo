# Chat Agent

## Overview

A FastAPI service that runs one chat turn with the agent harness the caller picks:
[NeMo Agent Toolkit](https://docs.nvidia.com/nemo/agent-toolkit/latest/) (NAT),
[Deep Agents](https://github.com/langchain-ai/deepagents),
[Google ADK](https://github.com/google/adk-python), or
[Strands Agents](https://strandsagents.com/). Every harness uses
`deepseek-ai/DeepSeek-V4.1-Flash` on
[Crusoe Managed Inference](https://www.crusoe.ai/cloud/managed-inference), and
runs its tool calls in
[NVIDIA OpenShell](https://docs.nvidia.com/openshell/latest/) sandboxes on the
kind cluster.

## How It Works

The harness code in `src/agent/harness/` is split by role, and built by
composition:

| Module | Role |
|---|---|
| `base.py` | The `Harness` interface, the `Turn` a harness runs, and `RunParams` (temperature, output cap, thinking, and step limit). |
| `drivers.py` | The only harness code that talks to outside systems. `SandboxShell` runs a command in a chat's OpenShell sandbox, and searches Wikipedia from it with `curl`. `CrusoeModel` builds a LangChain, LiteLLM, or Strands client for Crusoe with a turn's parameters. |
| `nat.py`, `deep_agents.py`, `adk.py`, `strands.py` | One adapter per harness. Each takes its drivers in its constructor, runs a turn, and turns its framework's events into `RunTracker` events. |
| `orchestrator.py` | `HarnessRunner` picks the adapter, streams the turn's events, and cancels the run if the client disconnects. `build_runner` is the composition root, which wires the real drivers from `Settings`. |
| `prompts.py` | The system prompt, the tool descriptions, and the tool list (for `/tool`) that every harness shares. Every harness has two tools: `shell` and `web_search`. |

`create_app` in `src/agent/main.py` takes the workflow loader, the sandbox
manager, the runner factory, and the settings as parameters, so tests can pass
fakes for any of them. Deep Agents and Google ADK are available only when the
workflow's LLM is the `crusoe` one.

The NAT harness has two exceptions to dependency injection, because NAT builds its
LLM and tools from a global registry at startup:

- The `openshell_shell` tool looks up the process-wide sandbox manager.
- The `crusoe` LLM reads each turn's temperature, output cap, and thinking
  setting from the request-scoped `REQUEST_PARAMS` context variable. Its step
  limit stays `max_iterations` in `workflow.yml`.

Chat history is a feature module, `src/agent/chats/`, with the router (HTTP
only), the schemas (camelCase on the wire, to match the frontend), the SQLAlchemy
models, and the service (the logic, which takes a session). `src/agent/db.py`
holds the engine and the `SessionDep` dependency, and `src/agent/cache.py` holds
the Redis cache, which treats any Redis error as a cache miss. Alembic owns the
schema, in `migrations/`.

The rest of the service:

- `workflow.yml` defines the NAT workflow: a `crusoe` LLM, an `openshell_shell`
  tool, and NAT's `tool_calling_agent`. It also defines a `local` Ollama LLM;
  to use it instead, set the workflow's `llm_name` to `local`.
- `src/agent/plugins.py` registers three custom NAT components:
  - `crusoe`: a `ChatOpenAI` subclass (`src/agent/crusoe.py`) for Crusoe's
    OpenAI-compatible API. It sends `thinking: {"type": "enabled"}`, and keeps
    the model's thinking, which Crusoe streams as `delta.reasoning` or
    `delta.reasoning_content` and `ChatOpenAI` would otherwise drop.
  - `ollama`: a LangChain `ChatOllama` client, which keeps Ollama's thinking.
  - `openshell_shell`: runs a bash command in the current chat's sandbox
    through the OpenShell Python SDK, over mTLS.
- `src/agent/sandboxes.py` maps each chat ID to one sandbox, named `chat-<chat ID>`.
  OpenShell caps sandbox names at 19 characters, so a chat ID has at most 14.
  The first tool call in a chat creates the sandbox, and later calls reuse it,
  so files persist for the whole chat. A sandbox created from another image than
  `SANDBOX_IMAGE` is out of date: the next tool call deletes it and creates it
  again from `SANDBOX_IMAGE`, and its files are lost.
- `src/agent/events.py` holds `RunTracker`, which builds every harness's events
  and keeps the run's totals, and `StepTranslator`, which feeds it from NAT's
  intermediate steps. It also maps LangChain and ADK token usage to the same
  fields.

## Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Liveness check. Checks nothing else. |
| `GET` | `/ready` | Whether Postgres and Redis answer. `503` if Postgres is configured but unreachable. Redis is only a cache, so it doesn't fail readiness. |
| `GET` | `/v1/chats` | The saved chats, newest first, without messages: `?limit=` (1 to 200, default 50) and `?offset=`. The first page is cached in Redis. |
| `GET` | `/v1/chats/{chat_id}` | One chat, with its panels and messages. Cached in Redis. |
| `PUT` | `/v1/chats/{chat_id}` | Saves the whole chat, replacing what's stored. `201` if it's new, `200` if not. Clears the chat's cache entries. |
| `DELETE` | `/v1/chats/{chat_id}` | Deletes the chat, its panels, and its messages. It doesn't delete sandboxes. |
| `GET` | `/v1/info` | The model, whether its API, the OpenShell gateway, Postgres, and Redis are reachable, for Crusoe the model's per-token prices, the available harnesses with their tools, and the default parameters. |
| `GET` | `/v1/policies` | Each sandbox's current OpenShell policy, read from the gateway, and the Kubernetes NetworkPolicies that select supervisor pods. In a cluster, the NetworkPolicies need the Role in `manifests/rbac.yaml`; elsewhere, the response says they're unavailable. |
| `POST` | `/v1/chat` | Runs one turn. Takes `{"chat_id": "...", "messages": [...], "harness": "...", "params": {...}}` and streams events. |
| `GET` | `/v1/chats/{chat_id}/sandbox` | The chat's sandbox and its phase, or `404` if it has none. |
| `DELETE` | `/v1/chats/{chat_id}/sandbox` | Deletes the chat's sandbox. |

In the `POST /v1/chat` body, `harness` is `nat` (the default), `deepagents`, or
`adk`. `params` is optional:

| Field | Default | Description |
|---|---|---|
| `temperature` | `0.2` | From 0 to 2. |
| `max_tokens` | `null` | The cap on output tokens per LLM call, from 64 to 32768. `null` means no cap. |
| `thinking` | `true` | Sends `thinking: {"type": "enabled"}` to Crusoe. |
| `max_steps` | `8` | The cap on LLM calls in one turn, from 1 to 25. NAT ignores it. |

`POST /v1/chat` streams `text/event-stream`. Each `data:` line is a JSON object
with a `type`:

| Type | Fields |
|---|---|
| `run_start` | `run_id`, `chat_id`, `harness`, `params`, `model`, `base_url` |
| `llm_start` | `call`, `model`, `t_ms` |
| `thinking` | `call`, `delta` |
| `token` | `call`, `delta` |
| `llm_end` | `call`, `usage`, `duration_ms`, `tool_calls`, `t_ms` |
| `tool_start` | `id`, `name`, `input`, `t_ms` |
| `tool_end` | `id`, `name`, `output`, `duration_ms`, `t_ms` |
| `final` or `error` | `content` or `detail`, plus `usage`, `llm_calls`, `tool_calls`, `duration_ms` |

`usage` has `prompt_tokens`, `completion_tokens`, `cached_tokens`,
`reasoning_tokens`, and `total_tokens`, as reported by the model's API.

## Configuration

| Variable | Default | Description |
|---|---|---|
| `CRUSOE_API_KEY` | None (required) | The Crusoe API key. On the host, from `../.env`. In the cluster, from the `crusoe-api-key` Secret. |
| `CRUSOE_MODEL` | `deepseek-ai/DeepSeek-V4.1-Flash` | The Crusoe model ID. Any model in `GET /v1/models` that supports tool calling works. |
| `CRUSOE_BASE_URL` | `https://api.inference.crusoecloud.com/v1` | The Crusoe API base URL. |
| `OLLAMA_MODEL` | `gemma4:e4b-mlx` | The `local` LLM's Ollama model tag. |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | The `local` LLM's Ollama server. |
| `OPENSHELL_ENDPOINT` | `127.0.0.1:9004` | The gateway's gRPC address. |
| `OPENSHELL_MTLS_DIR` | `~/.config/openshell/gateways/demo-openshell/mtls` | Holds `ca.crt`, `tls.crt`, and `tls.key`. |
| `OPENSHELL_WORKSPACE` | `default` | The OpenShell workspace for sandboxes. |
| `DATABASE_URL` | None | The chat history database, such as `postgresql+asyncpg://chat:PASSWORD@HOST:5432/chat`. In the cluster, from the `chat-db` Secret. Without it, the `/v1/chats` endpoints return `503`. |
| `REDIS_URL` | None | The cache, such as `redis://redis.data.svc.cluster.local:6379/0`. Without it, reads go straight to Postgres. |
| `CACHE_TTL_SECONDS` | `300` | How long Redis keeps a cached chat or chat list. |
| `SANDBOX_IMAGE` | `openshell-sandbox:0.1.2` | The image of each new chat sandbox, built from `../sandbox/`, with `curl`, `wget`, `jq`, Python 3, and the policy that allows only Wikipedia and kavisekhon.com. Empty uses the gateway's default image. |
| `SHELL_TIMEOUT_SECONDS` | `60` | The time limit for one `shell` command, for Deep Agents, Google ADK, and Strands Agents. NAT's is `timeout_seconds` in `workflow.yml`. |
| `SHELL_MAX_OUTPUT_CHARS` | `8000` | Truncates a command's stdout and stderr to this length. |

## Run Locally

The defaults reach the kind cluster's gateway on its NodePort. Register the CLI
first, so the client certificates exist:

```sh
make -C .. openshell_connect
uv sync
uv run --env-file ../.env fastapi dev src/agent/main.py --port 8010
```

To use chat history locally, run Postgres and Redis in Docker, apply the
migrations, and point the agent at them:

```sh
docker run -d --name chat-pg -e POSTGRES_USER=chat -e POSTGRES_PASSWORD=local \
  -e POSTGRES_DB=chat -p 127.0.0.1:55432:5432 postgres:17-alpine
docker run -d --name chat-redis -p 127.0.0.1:56379:6379 redis:8-alpine --save ""
export DATABASE_URL=postgresql+asyncpg://chat:local@127.0.0.1:55432/chat
export REDIS_URL=redis://127.0.0.1:56379/0
uv run alembic upgrade head
uv run --env-file ../.env fastapi dev src/agent/main.py --port 8010
```

To change the schema, edit `src/agent/chats/models.py`, generate a migration,
and review it before you commit it:

```sh
uv run alembic revision --autogenerate -m "describe the change"
```

To run one turn without the HTTP service:

```sh
uv run --env-file ../.env nat run --config_file workflow.yml \
  --input "How many CPUs does the sandbox have?"
```

## Run the Checks

The tests in `tests/test_chats_integration.py` are marked `integration`. They
start Postgres in a container with testcontainers, apply the Alembic migrations,
check that the models match them, and then test the service and the API. They
need Docker, and are skipped without it. To run only them:

```sh
uv run pytest -m integration
```

The harness tests in `tests/test_harness.py` run each adapter against fakes: an
in-memory sandbox client, and a scripted stand-in for the framework's event
stream. `tests/conftest.py` has the builders (`a_turn`, `a_model`) and the
`Recorder` that collects emitted events.

```sh
uv run ruff check . && uv run mypy src && uv run pytest
```
