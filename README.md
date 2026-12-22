# Demo OpenShell

<p align="center">
  <img src="images/readme.png" width="900"
       alt="The chat app in split screen. The same question, Is 221 prime? Check it in the sandbox with factor, runs in a Deep Agents panel on the left and a Google ADK panel on the right. Each panel's reply shows the factor command's output, 221 equals 13 times 17, with its token count, estimated cost, and duration, and a debug panel below with the run's harness, parameters, sandbox, and model.">
</p>

## Overview

This repository runs a chat app whose model runs on
[Crusoe Managed Inference](https://www.crusoe.ai/cloud/managed-inference) and
whose tool calls execute in
[NVIDIA OpenShell](https://docs.nvidia.com/openshell/latest/) sandboxes, along
with an A/B test of two inference backends, on a local
[kind](https://kind.sigs.k8s.io/) cluster. Argo CD deploys every app from the
repository's committed files, served by an in-cluster git server.

- `backend/`: a FastAPI inference server. One image serves model A or model B,
  depending on the `MODEL_VARIANT` environment variable.
- `frontend/`: a Next.js chat manager: a chat list, the conversation, and a debug
  panel with the run's tool calls, the model's thinking, and its token usage.
- `data/`: Postgres, which stores the chat history, and Redis, which caches it.
- `agent/`: a FastAPI service that runs a
  [NeMo Agent Toolkit](https://docs.nvidia.com/nemo/agent-toolkit/latest/)
  tool-calling agent. It calls `deepseek-ai/DeepSeek-V4.1-Flash` on Crusoe, and
  runs each tool call in the chat's OpenShell sandbox.
- `openshell/`: the vendored Agent Sandbox release manifest that OpenShell needs,
  and the NetworkPolicies this repository adds. Argo CD installs the OpenShell
  gateway itself from NVIDIA's Helm chart.
- `sandbox/`: the image of each chat's sandbox, with `curl`, `wget`, `jq`, and
  Python 3, and the OpenShell policy that allows only Wikipedia and
  kavisekhon.com.
- `examples/`: example prompts for the chat app, and what the agent does with
  each one in its sandbox ([examples.md](examples/examples.md)).
- `argo/`: the Argo CD setup, an app-of-apps, and one `Application` per app.

## Contents

- [Overview](#overview)
- [Ports](#ports)
- [Concepts](#concepts)
  - [What GitOps Is](#what-gitops-is)
  - [How `kind` Works](#how-kind-works)
  - [How Argo CD Works](#how-argo-cd-works)
- [Before You Begin](#before-you-begin)
  - [Set Up Your Crusoe API Key](#set-up-your-crusoe-api-key)
- [Start the Cluster with the Makefile](#start-the-cluster-with-the-makefile)
  - [What `make start` Does](#what-make-start-does)
  - [Other Makefile Targets](#other-makefile-targets)
- [Use the Chat App](#use-the-chat-app)
  - [Compare Agent Harnesses](#compare-agent-harnesses)
  - [Search Wikipedia from the Sandbox](#search-wikipedia-from-the-sandbox)
  - [View the Supervisor Policies](#view-the-supervisor-policies)
  - [Example: A Tool Call](#example-a-tool-call)
  - [How Chat History Is Stored](#how-chat-history-is-stored)
  - [How the Cost Estimate Works](#how-the-cost-estimate-works)
  - [How the Agent and the OpenShell Gateway Work](#how-the-agent-and-the-openshell-gateway-work)
  - [What the Pods in the `openshell` Namespace Do](#what-the-pods-in-the-openshell-namespace-do)
  - [OpenShell Architecture](#openshell-architecture)
  - [How OpenShell Handles Network Traffic](#how-openshell-handles-network-traffic)
    - [Restrict Supervisor Egress](#restrict-supervisor-egress)
- [Setting Up Tools](#setting-up-tools)
  - [Add a Program to the Sandbox](#add-a-program-to-the-sandbox)
  - [Let a Program Reach a Site](#let-a-program-reach-a-site)
  - [Add an Agent Tool](#add-an-agent-tool)
- [How the A/B Router Works](#how-the-ab-router-works)
- [Compare the Arms](#compare-the-arms)
- [Deploy a Code Change](#deploy-a-code-change)
- [Use OpenShell](#use-openshell)
  - [Install the OpenShell CLI](#install-the-openshell-cli)
  - [Connect and Create a Sandbox](#connect-and-create-a-sandbox)
- [Run the Checks](#run-the-checks)
- [Clean Up](#clean-up)
- [Contribute](#contribute)
- [License](#license)

## Ports

| Host port | URL | NodePort | Service | Namespace |
|---|---|---|---|---|
| 9000 | http://localhost:9000 | 30000 | Frontend | `frontend` |
| 9001 | http://localhost:9001 | 30001 | Argo CD (`argo` / `argo`) | `argocd` |
| 9002 | http://localhost:9002/docs | 30002 | Inference backend A | `inference` |
| 9003 | http://localhost:9003/docs | 30003 | Inference backend B | `inference` |
| 9004 | https://localhost:9004 | 30004 | OpenShell gateway (gRPC, mTLS) | `openshell` |

The chat agent has no host port. The frontend calls it at
`http://chat-agent.openshell.svc.cluster.local`.

All ports bind to `127.0.0.1`. To add a port, add an `extraPortMappings` entry
in `kind-config.yaml`, set the same `nodePort` on the Service, and recreate the
cluster.

## Concepts

This section explains the three ideas the rest of this README builds on. If
you already know GitOps, kind, and Argo CD, skip to
[Before You Begin](#before-you-begin).

### What GitOps Is

GitOps is a way to run software in which a git repository is the single source
of truth for what's deployed. Instead of running `kubectl apply` or
`helm install` by hand, you describe the desired state of the cluster in files,
commit them, and let an agent inside the cluster make the cluster match.

GitOps gives you the following:

- **One place to look.** The repository says exactly what runs. To learn what's
  deployed, you read files, not the cluster.
- **Changes you can review and undo.** Every change is a commit, so it has an
  author, a message, and a diff. To roll back, you revert the commit.
- **No drift.** The agent keeps comparing the cluster with the repository. If
  someone changes the cluster by hand, the agent changes it back.

In this repository, Argo CD is that agent, and the manifests under `argo/`,
`backend/manifests/`, `frontend/manifests/`, `agent/manifests/`, and
`openshell/` are the desired state. That's why every procedure here starts
with a commit: Argo CD deploys only committed files.

> **Note:** A few things are deliberately kept out of git, because they're
> secrets: the Crusoe API key and the OpenShell key-encryption key. Make
> targets create them directly in the cluster, and the manifests refer to them
> by name.

### How `kind` Works

[kind](https://kind.sigs.k8s.io/) (Kubernetes in Docker) runs a Kubernetes
cluster on your machine, with each Kubernetes node running as a Docker
container. It's a real Kubernetes cluster, with the same API server, scheduler,
and kubelet as a cloud cluster, but you can create it in about a minute and
delete it without a trace.

`kind-config.yaml` defines this repository's cluster, `demo-openshell`:

- **Two nodes:** a control-plane node, which runs the Kubernetes control plane,
  and a worker node, which runs every app.
- **Port mappings:** Docker forwards host ports 9000 to 9004 to NodePorts
  30000 to 30004 on the control-plane container, so you reach the apps at
  `localhost`. The mappings bind to `127.0.0.1`, so nothing is exposed to your
  network. See [Ports](#ports).
- **A repository mount:** the worker node mounts this repository at `/repo`,
  read-only. The in-cluster git server serves it to Argo CD.

kind nodes can't pull images that exist only on your machine. `make images`
builds each image with Docker and copies it onto the nodes with
`kind load docker-image`. The manifests use fixed tags, never `:latest`, so
Kubernetes uses the loaded image instead of trying to pull one.

Port mappings and mounts are fixed when the cluster is created. To change
them, delete the cluster and create it again.

### How Argo CD Works

[Argo CD](https://argo-cd.readthedocs.io/) is a GitOps controller for
Kubernetes. You give it `Application` resources, each of which names a path in
a git repository and a namespace to deploy it to. For each one, Argo CD does
the following:

1. **Fetches** the manifests at that path, and renders them if they're a Helm
   chart.
1. **Compares** them with what's running in the cluster, and reports the
   result as a sync status: `Synced` when they match, `OutOfSync` when they
   don't.
1. **Syncs** the cluster to match the repository. Every app here has
   automated sync with `prune`, which deletes resources removed from git, and
   `selfHeal`, which reverts changes made outside git.
1. **Reports health** for each app, such as `Healthy` when its Deployments
   are ready, or `Progressing` while they roll out.

This repository uses the *app of apps* pattern. `make argo_start` creates one
`Application` by hand, `root` in `argo/root-app.yaml`, which points at
`argo/apps/`. Every file in that directory is another `Application`, one for
each app. To add an app, you add a file there and commit it.

Argo CD usually reads from a hosted repository, such as GitHub. Here, it reads
from an in-cluster git server (`argo/gitserver.yaml`) that serves a bare clone
of the mounted repository. That way, Argo CD deploys your local commits with
no remote and no push. `make argo_deploy` fetches your new commits into that
clone and tells Argo CD to re-read it right away, instead of waiting for its
three-minute poll.

The Argo CD UI is at http://localhost:9001 (user `argo`, password `argo`). It
shows every app, its sync and health status, and the resources it owns.

> **Caution:** Don't change an Argo CD-managed resource with `kubectl apply`,
> `kubectl edit`, or `helm upgrade`. Self-heal reverts the change. Commit it
> instead, and then run `make argo_deploy`.

## Before You Begin

Install the following tools:

| Tool | Used for | Install |
|---|---|---|
| Docker Desktop | Runs the kind nodes, and builds the images. | [Docker Desktop for Mac](https://docs.docker.com/desktop/setup/install/mac-install/) |
| kind | Creates the cluster. | `brew install kind` |
| kubectl | Talks to the cluster. | `brew install kubectl` |
| git, Python 3 | Deploys, and the health checks. | `xcode-select --install` |
| curl, nc, openssl | The health checks, and the OpenShell key. | Included with macOS |
| uv, Node.js | Runs the backend, agent, and frontend checks (`make test`). | `brew install uv node` |
| k9s | Optional: browses the cluster (`make view`). | `brew install k9s` |
| `openshell` CLI 0.1.13 | Optional: uses the gateway from your shell. | See [Install the OpenShell CLI](#install-the-openshell-cli) |

Start Docker Desktop before you run `make start`. The first thing `make start`
does is run `make check_tools`, which checks for every tool it needs and that
Docker is running. If anything is missing, it lists all of it and stops before
it creates anything. To run the check by itself:

```sh
make check_tools
```


### Set Up Your Crusoe API Key

The chat agent calls Crusoe Managed Inference's OpenAI-compatible endpoint,
`https://api.inference.crusoecloud.com/v1/chat/completions`, with your API
key. The repository reads the key from a `.env` file in the repository root.
Git ignores `.env`, so your key stays on your machine and never reaches the
in-cluster git server that Argo CD deploys from.

1. Create an API key in the Crusoe Cloud console.
1. Copy the example file:

   ```sh
   cp .env.example .env
   ```

1. Open `.env` and set `CRUSOE_API_KEY` to your key:

   ```sh
   CRUSOE_API_KEY=your-api-key
   ```

1. Check that git ignores the file. The command prints the matching
   `.gitignore` rule:

   ```sh
   git check-ignore -v .env
   ```

`make start` runs `make crusoe_secret`, which copies the key from `.env` into
the Kubernetes Secret `crusoe-api-key` in the `openshell` namespace. The chat
agent reads it from there as the `CRUSOE_API_KEY` environment variable. To
change the key, edit `.env` and run the target again. It updates the Secret
and replaces the agent's pod, so the new key takes effect:

```sh
make crusoe_secret
```

> **Caution:** Don't commit `.env` or paste the key into a manifest. Argo CD
> deploys only committed files, so a key in git would end up on the cluster
> and in the repository's history.

## Start the Cluster with the Makefile

The `Makefile` wraps every step, so you start the whole stack with one
command. Before you start, set up your Crusoe API key (see
[Set Up Your Crusoe API Key](#set-up-your-crusoe-api-key)).

1. Commit your changes. Argo CD deploys only committed files.
1. Start the stack:

   ```sh
   make start
   ```

   The first run takes several minutes, mostly to build the images. When it
   finishes, it prints the URLs from [Ports](#ports).

1. Open the chat app at http://localhost:9000.

`make start` is safe to run again. Each step skips what already exists: it
reuses the cluster, keeps the OpenShell key, and re-applies Argo CD.

### What `make start` Does

`make start` runs these targets in order, and stops at the first one that
fails:

| Step | Target | What it does |
|---|---|---|
| 1 | `check_tools` | Checks that the CLI tools are installed and Docker is running. |
| 2 | `kind_create` | Creates the `demo-openshell` kind cluster from `kind-config.yaml`, if it doesn't exist. |
| 3 | `images` | Builds the backend, frontend, chat agent, and chat sandbox images, and loads them onto the kind nodes. |
| 4 | `openshell_kek` | Creates the OpenShell gateway's key-encryption key Secret, once. It never replaces it. |
| 5 | `crusoe_secret` | Copies `CRUSOE_API_KEY` from `.env` into the `crusoe-api-key` Secret. |
| 6 | `chat_db_secret` | Generates the chat history database password once, and stores it in the `data/chat-db` and `openshell/chat-db` Secrets. |
| 7 | `argo_start` | Installs Argo CD and the in-cluster git server, and creates the `root` app, which deploys every other app. |
| 8 | `openshell_ready` | Waits for the Agent Sandbox CRD, re-renders the OpenShell app, and waits for the gateway. |
| 9 | `health` | Waits until every Argo CD app is `Synced` and `Healthy`, and then probes each endpoint from your host. |

Step 8 exists because of an ordering problem. The OpenShell chart refuses to
render until the Agent Sandbox CRD exists, and that CRD comes from another app
that Argo CD syncs at the same time. The target waits for the CRD, and then
asks Argo CD to render the chart again.

The `health` step fails if any check fails, so when `make start` finishes
without an error, the stack works end to end. It checks the frontend, Argo CD,
both backends, Postgres, Redis, the OpenShell gateway, and that the chat agent
reaches Postgres, Redis, and both the
gateway and Crusoe.

### Other Makefile Targets

| Command | What it does |
|---|---|
| `make health` | Reruns the health checks. |
| `make view` | Opens k9s on this cluster, in all namespaces. |
| `make argo_deploy` | Deploys your latest commits. |
| `make argo_status` | Shows the Argo CD pods and each app's sync and health status. |
| `make images` | Rebuilds and reloads the images. |
| `make crusoe_secret` | Updates the Crusoe API key Secret after you change `.env`. |
| `make db_shell` | Opens `psql` on the chat history database. |
| `make test` | Runs the backend, agent, and frontend checks. |
| `make test_sandbox` | Builds the chat sandbox image, and checks it has what the `web_search` tool and its policy need. |
| `make kind_delete` | Deletes the cluster and everything in it. |

`make view` pins the `kind-demo-openshell` context, so k9s can't open on
another cluster. It starts in all namespaces, because nothing in this demo
runs in `default`.

## Use the Chat App

Open http://localhost:9000. The bar at the top has two tabs: **Chat**, and
**Policies**, which shows what each sandbox's supervisor enforces (see
[View the Supervisor Policies](#view-the-supervisor-policies)).

- **Chats:** the left side lists your chats, newest first. Chats are saved in
  Postgres (see [How Chat History Is Stored](#how-chat-history-is-stored)).
  Deleting a chat also deletes its sandboxes. To delete every chat and its
  sandboxes, click **Clear history** under the list, and then click it again
  within four seconds to confirm.
- **Split screen:** each chat has two panels, left and right, side by side.
  Each panel has its own agent harness, parameters, conversation, debug panel,
  and OpenShell sandbox. A new chat starts with Deep Agents on the left and
  Google ADK on the right. To show one panel at a time, click **Single** in
  the top bar. To start a panel's conversation over, click **Clear** in its
  header. Clearing keeps the panel's harness, parameters, and sandbox, so files
  in the sandbox stay.
- **Resize:** drag the divider between the chat list and the chat, or between
  the two panels, to change their widths. With a divider focused, the Left and
  Right arrow keys move it, and a double-click resets it. The app remembers the
  sizes in your browser.
- **Parameters:** the bar above the message box holds each panel's settings:
  the harness, the temperature, the output token cap per LLM call (**Max
  out**), whether the model thinks first, and the cap on LLM calls in one turn
  (**Steps**). They apply from the panel's next turn. If a turn reaches the
  Steps limit before the model answers, the reply says so, rather than ending
  empty.
- **Message box:** **Both** sends your message to both panels at once, so you
  can compare them on the same prompt. **Left** or **Right** sends it to one
  panel. Press Enter to send, and Shift+Enter for a new line. To list the
  tools of each panel's harness, send `/tool`. The list isn't saved, and isn't
  sent to the model.
- **Message history:** to retry an earlier message, press Up in the message
  box. Each press recalls an older message you sent, newest first, from every
  chat in the list, and Down steps forward again. Past the newest message, Down
  brings back what you were typing. Edit a recalled message before you send it,
  or press Enter to send it as it is. In a message with several lines, Up and
  Down move the cursor between lines, and recall messages only from the first
  or last line.
- **Conversation:** replies stream in as the model writes them. Each reply
  shows its tool calls, tokens, estimated cost, and duration. Click a reply to
  show its run in the debug panel.
- **Debug panel:** drag the divider above it to resize it. It has three tabs:
  - **Debug:** a timeline of the turn's LLM calls and tool calls, with each
    command, its exit code, and its output. It also shows the chat's sandbox
    and whether Crusoe and the OpenShell gateway are reachable.
  - **Thinking:** the model's thinking trace for each LLM call, as it streams.
  - **Tokens:** tokens in, tokens out, cached tokens, thinking tokens,
    estimated cost, and output speed for each LLM call, for the turn, and for
    the whole panel. Crusoe reports the counts, and each harness passes them
    on.

### Compare Agent Harnesses

An agent harness is the code around the model: the loop that sends the
conversation to the model, runs the tools it asks for, and decides when the
turn is over. Every harness here calls the same model on Crusoe, has the same
tools (`shell` and `web_search`), and gets the same system prompt, so a
difference between the panels comes from the harness and its parameters.

| Harness | Agent | What it adds |
|---|---|---|
| NeMo Agent Toolkit | `tool_calling_agent`, from `agent/workflow.yml` | A YAML-configured workflow, and NAT's per-step telemetry. |
| Deep Agents | LangChain `create_deep_agent` | A planning tool (`write_todos`), a scratch filesystem, and subagents (`task`). Its built-in system prompt is long, so each call sends about 3,000 more input tokens, most of which Crusoe serves from its prompt cache. |
| Google ADK | `LlmAgent`, run by an ADK `Runner` | ADK's sessions and event model. It calls Crusoe through LiteLLM's OpenAI-compatible route. |
| Strands Agents | Strands `Agent`, with its `OpenAIModel` provider | AWS's model-driven agent loop, with tools defined by the `@tool` decorator. |

Keep the following differences in mind:

- **Steps:** NeMo Agent Toolkit builds its agent once, at startup, so it takes
  its step limit from `max_iterations` in `agent/workflow.yml`, and the panel's
  **Steps** setting is turned off.
- **Max out:** when a reply reaches the cap, NeMo Agent Toolkit reports an
  error (`LLM output truncated`), while Deep Agents and Google ADK return the
  text so far.
- **Thinking:** Strands' OpenAI provider doesn't pass on the model's
  `reasoning_content`, so Strands panels show no thinking, even with
  **Thinking** on. The model still thinks, and the thinking tokens still count.
- **Files:** Deep Agents' file tools (`ls`, `read_file`, `write_file`, and
  others) work on its in-memory filesystem for the turn, because its sandbox
  file tools need `python3`, which the sandbox image doesn't include. Files it
  creates with `shell` persist in the sandbox, as they do for every harness.

### Search Wikipedia from the Sandbox

Every harness has a `web_search` tool. It searches English Wikipedia and
returns the top five articles, each with its URL and the first sentences of
its introduction. For example, ask "Who designed the Golden Gate Bridge? Search
Wikipedia."

The search doesn't run in the agent. It runs as a `curl` command in the chat's
sandbox, so it goes through the sandbox's supervisor, like any command there.
The sandbox's OpenShell policy, `sandbox/policy.yaml`, allows the following
on the network:

| Allowed | Value |
|---|---|
| Hosts and port | `en.wikipedia.org:443`, and for kavisekhon.com, three hosts on port 443: `kavisekhon.com`, `kavi-ui-kavi-sekhon.vercel.app` (its redirect target), and `kavi-api-kavi-sekhon-276359988851.us-central1.run.app` (the API the page loads its content from). |
| Access | `read-only`: the supervisor terminates TLS and allows only read requests, such as `GET`. A `POST` gets `403`. |
| Programs | `/usr/bin/curl`, `/usr/bin/wget`, and `/usr/bin/python3.14` (what `python3` links to). Any other program, such as Bash's `/dev/tcp`, gets `Permission denied`. |

Every other host is refused: `curl` reports `Could not connect to server`, and
`wget` and Python report `Permission denied`.

The `shell` tool can use the same programs. For example, ask "What is
kavisekhon.com about? Fetch it in the sandbox." The model then runs a command
such as `curl -sL https://kavisekhon.com`. Python has only its standard
library, so it fetches pages with `urllib.request`. Wikipedia refuses Python's
default User-Agent with `403`, so a Python request to Wikipedia must set one.
`wget` uses GnuTLS, which ignores `SSL_CERT_FILE`, so the image's `/etc/wgetrc`
points it at the supervisor's CA bundle. The policy is baked into the
sandbox image (`sandbox/Dockerfile`) at `/etc/openshell/policy.yaml`. The agent
creates each sandbox from that image, and OpenShell reads the policy from the
file because the create request doesn't include one. To check the file after
you change it, run:

```sh
openshell policy lint sandbox/policy.yaml
```

> **Note:** A sandbox keeps the image it was created with. Sandboxes created
> before the Wikipedia policy have no `curl`, so their searches fail. To get a
> sandbox with the new image, start a new chat, or delete the chat and its
> sandboxes.

### View the Supervisor Policies

The **Policies** tab shows what each supervisor enforces. It refreshes every
15 seconds.

- **Sandbox policies:** one card per sandbox in the workspace, with the
  policy revision that its supervisor loaded: the network rules, the paths the
  sandbox can read and write, its Landlock mode, and the user it runs as. The
  agent reads them from the gateway with `GetSandboxPolicyStatus`.
- **NetworkPolicies on supervisor pods:** the Kubernetes NetworkPolicies that
  select supervisor pods, who manages each one, and its ingress and egress
  rules in words. The agent lists them with its own service account, which a
  Role (`agent/manifests/rbac.yaml`) allows to list pods and NetworkPolicies in
  the `openshell` namespace, and nothing else.

The tab reads `GET /api/policies`, which the frontend forwards to the agent's
`GET /v1/policies`.

### Example: A Tool Call

This example asks each panel to check a fact in its sandbox, and shows what the
agent streams back.

1. Open http://localhost:9000, and start a new chat.
1. Make sure **Both** is selected, and then send the following message:

   ```text
   Is 221 prime? Check it in the sandbox with factor.
   ```

   Both panels answer that 221 isn't prime, because 221 = 13 x 17. Each reply
   shows `1 tool call` in its footer.

1. Click a reply, and then click the **Debug** tab. The timeline shows three
   steps:

   | Step | What happens |
   |---|---|
   | LLM call 1 | The model asks for the `shell` tool with `{"command": "factor 221"}`. |
   | Tool | The agent runs `factor 221` in the panel's sandbox. The first command creates the sandbox, which takes a few seconds. The output is `221: 13 17`, with exit code `0`. |
   | LLM call 2 | The model reads the output and writes the answer. |

To make the same call without the UI, send a turn to the agent directly. The
agent has no host port, so forward one first:

```sh
kubectl --context kind-demo-openshell -n openshell port-forward svc/chat-agent 8010:80
```

In another terminal, run the following command. `harness` is `nat`,
`deepagents`, or `adk`:

```sh
curl -sN localhost:8010/v1/chat -H 'content-type: application/json' -d '{
  "chat_id": "example1",
  "harness": "deepagents",
  "params": {"temperature": 0.2, "thinking": true, "max_steps": 8},
  "messages": [{"role": "user", "content": "Is 221 prime? Check it in the sandbox with factor."}]
}'
```

The response is a stream of server-sent events. The tool call appears as a
`tool_start` and `tool_end` pair, shortened here:

```text
data: {"type": "run_start", "harness": "deepagents", "chat_id": "example1", ...}
data: {"type": "llm_start", "call": 1, ...}
data: {"type": "llm_end", "call": 1, "tool_calls": [{"name": "shell", "args": {"command": "factor 221"}}], ...}
data: {"type": "tool_start", "name": "shell", "input": {"command": "factor 221"}, ...}
data: {"type": "tool_end", "name": "shell", "output": "sandbox: chat-example1 (created)\nexit_code: 0\nstdout:\n221: 13 17\n...", ...}
data: {"type": "llm_start", "call": 2, ...}
data: {"type": "token", "call": 2, "delta": "No"}
...
data: {"type": "final", "content": "No, 221 is not prime: 221 = 13 x 17.", "usage": {...}, "llm_calls": 2, "tool_calls": 1}
```

When you're done, delete the example's sandbox:

```sh
curl -X DELETE localhost:8010/v1/chats/example1/sandbox
```

### How Chat History Is Stored

Chats are saved in Postgres, and Redis caches reads. Both run in the `data`
namespace, deployed by the `data` Argo CD app from `data/manifests/`.

- **Postgres** (`postgres:17-alpine`, a StatefulSet with a 1 GiB volume) holds
  three tables: `chats`, their `panels` (each with its harness and
  parameters), and the panels' `messages`. Each assistant message keeps its
  trace as JSONB: its LLM calls, tool runs, token usage, and the prices it was
  estimated with.
- **Redis** (`redis:8-alpine`) caches the chat list and each opened chat for
  five minutes. Saving or deleting a chat clears its entries. Redis keeps
  nothing on disk, and the agent treats a Redis outage as a cache miss, so
  losing Redis only makes reads slower.
- **The chat agent** owns the data. It serves `GET`, `PUT`, and `DELETE` on
  `/v1/chats`, and the frontend proxies them at `/api/chats`. The browser
  saves a chat a moment after it changes, and waits until a running turn ends.
- **Migrations:** Alembic owns the schema, in `agent/migrations/`. Before the
  agent starts, its pod waits for Postgres to accept connections, and then
  runs `alembic upgrade head`.
- **Access:** a NetworkPolicy lets only the chat agent reach Postgres and
  Redis. The database password is generated by `make chat_db_secret` and is
  never in git.

The first time the app loads with the database, it copies the chats already
saved in your browser to Postgres. If the agent has no database, the app keeps
chats in the browser instead, and the top bar shows **Browser storage**.

To look at the saved chats, open `psql` and run a query:

```sh
make db_shell
```

```sql
SELECT c.title, p.harness, count(m.*) AS messages
FROM chats c JOIN panels p ON p.chat_id = c.id
LEFT JOIN messages m ON m.panel_id = p.id
GROUP BY c.title, p.harness, c.updated_at ORDER BY c.updated_at DESC;
```

To see what Redis is caching:

```sh
kubectl --context kind-demo-openshell -n data exec deploy/redis -- redis-cli keys '*'
```

> **Caution:** The chat history lives on the cluster's persistent volume, so
> `make kind_delete` deletes it. Don't delete the `data/chat-db` Secret while
> the volume exists: Postgres keeps the password it was created with.

### How the Cost Estimate Works

The agent reads the model's prices from Crusoe's `GET /v1/models`, in USD per
1M tokens, and each turn keeps the prices it ran with. A turn's estimate is:

- Uncached input tokens at the `prompt` rate.
- Cached input tokens at the `input_cache_reads` rate.
- Output tokens, including thinking tokens, at the `completion` rate.

The estimate comes from Crusoe's published prices, not from your bill. For
what you're actually charged, see the Crusoe Cloud console.

### How the Agent and the OpenShell Gateway Work

The chat agent decides what to run, and the OpenShell gateway decides where and
how it runs. The agent never runs commands itself. It asks the gateway, which
runs each command in the chat's own sandbox pod.

```mermaid
%%{init: {"theme": "base", "fontFamily": "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, Helvetica, Arial, sans-serif", "themeVariables": {"fontFamily": "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, Helvetica, Arial, sans-serif", "fontSize": "15px", "primaryColor": "#F5F5F7", "primaryTextColor": "#1D1D1F", "primaryBorderColor": "#D2D2D7", "lineColor": "#86868B", "secondaryColor": "#FFFFFF", "tertiaryColor": "#FFFFFF", "clusterBkg": "#FBFBFD", "clusterBorder": "#D2D2D7", "edgeLabelBackground": "#FFFFFF", "titleColor": "#1D1D1F"}, "flowchart": {"curve": "basis", "nodeSpacing": 60, "rankSpacing": 80, "padding": 24, "diagramPadding": 24}, "themeCSS": ".node rect, .node .label-container { rx: 14px; ry: 14px; } .cluster rect { rx: 22px; ry: 22px; } .nodeLabel, .edgeLabel, .cluster-label, .label, text { font-family: -apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, Helvetica, Arial, sans-serif; font-weight: 500; letter-spacing: -0.01em; } .flowchart-link { stroke-width: 1.25px; }"}}%%
flowchart LR
    browser["Browser"]

    subgraph cluster["Kind Cluster"]
        subgraph frontendNs["Frontend Namespace"]
            frontend["Frontend"]
        end
        subgraph openshellNs["OpenShell Namespace"]
            agent["Chat Agent"]
            gateway["OpenShell Gateway"]
            sandboxes["Chat Sandboxes"]
            apiKey["API Key"]
            clientCert["Client Cert"]
        end
        subgraph controllerNs["Agent Sandbox System"]
            controller["Sandbox Controller"]
        end
        subgraph dataNs["Data Namespace"]
            postgres["Postgres"]
            redis["Redis"]
        end
    end

    subgraph crusoe["Crusoe Cloud"]
        model["DeepSeek V4.1"]
    end

    browser -- "Chat" --> frontend
    frontend -- "Event Stream" --> agent
    agent -- "Model Calls" --> model
    agent -- "gRPC mTLS" --> gateway
    gateway -- "Sandbox CR" --> controller
    controller -- "Creates Pods" --> sandboxes
    gateway -- "Exec" --> sandboxes
    agent -- "Chat History" --> postgres
    agent -- "Read Cache" --> redis
    apiKey -.-> agent
    clientCert -.-> agent

    classDef primary fill:#0071E3,stroke:#0071E3,color:#FFFFFF
    classDef muted fill:#FFFFFF,stroke:#D2D2D7,color:#86868B
    class gateway primary
    class apiKey,clientCert,controller,redis muted
```

> **Note:** GitHub's Markdown preview ignores the diagram's custom CSS, so its
> corners render square there. The colors still apply.

When you send a message, the following happens:

1. For each panel you send to, the frontend sends the panel's messages,
   harness, and parameters to the agent's `POST /v1/chat`, and streams the
   agent's events back to the browser.
1. The agent runs the panel's harness: NeMo Agent Toolkit, Deep Agents, or
   Google ADK. The harness sends the conversation to
   `deepseek-ai/DeepSeek-V4.1-Flash` on Crusoe, authenticated with the key from
   the `crusoe-api-key` Secret.
1. When the model calls the `shell` tool, the agent sends the command to the
   OpenShell gateway over gRPC. The connection uses mTLS, with the
   chart-generated client certificate from the `openshell-client-tls` Secret.
1. On a panel's first command, the gateway creates a `Sandbox` resource named
   `chat-<panel ID>`. The Agent Sandbox controller turns it into a pod in the
   `openshell` namespace. Later commands reuse that sandbox, so files persist
   for the whole conversation. The exception is a sandbox created from an
   older image than the agent's `SANDBOX_IMAGE`, such as one from before you
   deployed a new sandbox image. On its next command, the agent deletes it and
   creates it again from the current image, so the chat gets the current tools
   and policy, and its files are lost.
1. The gateway runs the command in the sandbox pod, and returns its exit code
   and output to the agent. The agent passes them to the model, which either
   calls the tool again or writes its answer.
1. When you delete a chat, the agent asks the gateway to delete both panels'
   sandboxes.

To list the chats' sandboxes:

```sh
kubectl --context kind-demo-openshell -n openshell get sandboxes.agents.x-k8s.io
```

For the agent's event stream and settings, see [agent/README.md](agent/README.md).

### What the Pods in the `openshell` Namespace Do

To see them, run `make view` and filter to the `openshell` namespace, or run:

```sh
kubectl --context kind-demo-openshell -n openshell get pods
```

| Pod | Created by | What it does |
|---|---|---|
| `openshell-0` | The `openshell` Argo CD app, as a StatefulSet | The OpenShell gateway (`quay.io/ai-openshell/gateway`). It serves the gRPC API on port 8080, which the CLI reaches through host port 9004 and the chat agent reaches in the cluster. It creates, runs commands in, and deletes sandboxes, and keeps its state in SQLite on a persistent volume. |
| `chat-agent-<hash>` | The `chat-agent` Argo CD app, as a Deployment | The chat agent. It runs each turn with the panel's harness, calls the model on Crusoe, and sends each `shell` command to the gateway. |
| `default--chat-<panel ID>` | The gateway, through a `Sandbox` resource | One sandbox: an Ubuntu 26.04 pod where a panel's commands run. The name is the OpenShell workspace (`default`), two hyphens, and the sandbox name. Init containers copy in the OpenShell sandbox runtime and set up `/sandbox`, and the runtime then runs as the pod's main process. |
| `os-supervisor-<sandbox UUID>` | The gateway, one per sandbox | The OpenShell supervisor (`quay.io/ai-openshell/supervisor`) paired with one sandbox pod. It runs separately from the sandbox, so the sandbox's commands can't reach or change it. |

Each sandbox and its supervisor share the label
`openshell.ai/boundary-pair=<sandbox UUID>`. The gateway also creates two
Services for each pair, `os-boundary-<UUID>` for the sandbox and
`os-supervisor-<UUID>` for the supervisor, both on port 5500. To find the
supervisor for a sandbox, run the following commands:

```sh
UUID=$(kubectl --context kind-demo-openshell -n openshell get pod default--chat-<panel ID> \
  -o jsonpath='{.metadata.labels.openshell\.ai/boundary-pair}')
kubectl --context kind-demo-openshell -n openshell get pods -l openshell.ai/boundary-pair=$UUID
```

Sandbox and supervisor pods come and go with chats. Deleting a chat in the app
deletes both pods and both Services for each of its panels. The other
namespaces hold the rest of the stack: `frontend`, `inference` (the A/B
backends), `data` (Postgres and Redis, for the chat history), `argocd`,
`agent-sandbox-system` (the Agent Sandbox controller that
turns each `Sandbox` resource into a pod), and `local-path-storage` (kind's
provisioner for persistent volumes, such as the gateway's).

### OpenShell Architecture

OpenShell splits the work between a gateway, the control plane, and one
sandbox per agent. In each sandbox, a trusted supervisor stands between the
untrusted agent process and the network.

<p align="center">
  <img src="docs/images/openshell-architecture.svg" width="760"
       alt="The CLI, SDK, and TUI call the gateway, the control plane. The gateway exchanges policy, credentials, logs, and exec with the sandbox. In the sandbox, the untrusted agent process sends all traffic through the trusted supervisor, which connects only to approved endpoints.">
</p>

| Component | What it does | In this repository |
|---|---|---|
| CLI, SDK, and TUI | The clients that call the gateway. | The `openshell` CLI and `openshell term` reach the gateway at `localhost:9004`. The chat agent uses the Python SDK. |
| Gateway | Authenticates clients, manages sandbox lifecycles, checks policies before it applies them, and stores provider credentials. | The `openshell-0` pod. Clients authenticate with mutual TLS. |
| Supervisor | Enforces the sandbox's policy: it proxies network traffic, injects credentials, and limits the filesystem and system calls. | One `os-supervisor-<UUID>` pod for each sandbox. |
| Agent process | Runs the agent and its tool calls. It's untrusted, and has no direct network access. | The `default--chat-<panel ID>` pod. The harnesses run in the chat agent, outside the sandbox, and only their `shell` and `web_search` tool calls run here. |
| Approved endpoints | The only hosts that the supervisor connects to for the sandbox. | `en.wikipedia.org:443` and `kavisekhon.com:443` (with its Vercel redirect target and its Cloud Run API), read-only, and only for `curl`, `wget`, and `python3` (`sandbox/policy.yaml`). |

> **Note:** In the upstream design, the agent harness, such as Claude Code or
> Codex, runs inside the sandbox. This demo runs its harnesses (NeMo Agent
> Toolkit, Deep Agents, Google ADK, and Strands Agents) in the `chat-agent` pod, and sends
> only tool calls to the sandbox. Model calls go from the chat agent to Crusoe
> directly, not through a supervisor.

### How OpenShell Handles Network Traffic

OpenShell enforces two layers of network control on each sandbox:

- **Kubernetes NetworkPolicies** fence the sandbox pod at the IP level. The
  gateway creates them, and kindnet enforces them.
- **The OpenShell sandbox policy** decides which hosts, ports, and programs a
  sandbox can reach. The supervisor enforces it with a proxy and a DNS
  resolver of its own.

A sandbox has no direct network path. Its only peer is its supervisor, and
every connection it makes goes through the supervisor's policy check.

```mermaid
%%{init: {"theme": "base", "fontFamily": "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, Helvetica, Arial, sans-serif", "themeVariables": {"fontFamily": "-apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, Helvetica, Arial, sans-serif", "fontSize": "15px", "primaryColor": "#F5F5F7", "primaryTextColor": "#1D1D1F", "primaryBorderColor": "#D2D2D7", "lineColor": "#86868B", "secondaryColor": "#FFFFFF", "tertiaryColor": "#FFFFFF", "clusterBkg": "#FBFBFD", "clusterBorder": "#D2D2D7", "edgeLabelBackground": "#FFFFFF", "titleColor": "#1D1D1F"}, "flowchart": {"curve": "basis", "nodeSpacing": 50, "rankSpacing": 70, "padding": 24, "diagramPadding": 24}, "themeCSS": ".node rect, .node .label-container { rx: 14px; ry: 14px; } .cluster rect { rx: 22px; ry: 22px; } .nodeLabel, .edgeLabel, .cluster-label, .label, text { font-family: -apple-system, BlinkMacSystemFont, SF Pro Text, Helvetica Neue, Helvetica, Arial, sans-serif; font-weight: 500; letter-spacing: -0.01em; } .flowchart-link { stroke-width: 1.25px; }"}}%%
flowchart LR
    cli["OpenShell CLI"]

    subgraph cluster["Kind Cluster"]
        subgraph openshellNs["OpenShell Namespace"]
            agent["Chat Agent"]
            gateway["Gateway :8080"]
            supervisor["Supervisor :5500"]
            sandbox["Sandbox Pod"]
        end
        k8sApi["Kubernetes API"]
    end

    subgraph internet["Outside the Cluster"]
        allowed["Allowed Hosts"]
        crusoe["Crusoe API"]
    end

    cli -- "mTLS, host port 9004" --> gateway
    agent -- "gRPC mTLS" --> gateway
    gateway -- "Sandbox CRs, Pods" --> k8sApi
    supervisor -- "gRPC mTLS" --> gateway
    gateway -- "SSH :2222" --> sandbox
    sandbox -- ":5500 only" --> supervisor
    supervisor -- "If the policy allows" --> allowed
    agent -- "HTTPS" --> crusoe

    classDef primary fill:#0071E3,stroke:#0071E3,color:#FFFFFF
    classDef muted fill:#FFFFFF,stroke:#D2D2D7,color:#86868B
    class gateway,supervisor primary
    class k8sApi,allowed muted
```

#### Traffic Inside the Cluster

| From | To | Port | Protocol | Why |
|---|---|---|---|---|
| Chat agent | Gateway (`openshell.openshell.svc.cluster.local`) | 8080 | gRPC, mutual TLS with the `openshell-client-tls` certificate | Creates sandboxes, runs each `shell` command, and deletes sandboxes. |
| Your host (CLI) | Gateway, through NodePort 30004 | 9004 on the host | gRPC, mutual TLS | `openshell` CLI commands, such as `sandbox list` and `policy get`. |
| Gateway | Kubernetes API server | 443 | HTTPS, with the `openshell` service account | Creates `Sandbox` resources, the supervisor pods, the `os-boundary` and `os-supervisor` Services, and the per-sandbox NetworkPolicies. |
| Gateway | Sandbox pods | 2222 | SSH | Runs commands and opens interactive sessions in a sandbox. |
| Supervisor | Gateway | 8080 | gRPC, mutual TLS | Registers the sandbox, fetches its policy, and reports its status. |
| Sandbox | Its own supervisor | 5500 | The OpenShell boundary protocol | The sandbox's only way out. DNS lookups and every outbound connection go through here. |
| Supervisor | Its own sandbox | 5500 | The OpenShell boundary protocol | Controls the sandbox runtime. |
| Prometheus, if you add one | Gateway | 9090 | HTTP | Gateway metrics. The gateway also serves health checks on port 8081. |

The gateway creates these NetworkPolicies in the `openshell` namespace:

| NetworkPolicy | Applies to | What it allows |
|---|---|---|
| `openshell-sandbox-ssh` | Every OpenShell-managed pod | Ingress on port 2222, only from the gateway pod. Installed by the Helm chart. |
| `openshell-sandbox-workloads` | Every sandbox pod (`boundary-role=workload`) | Ingress on port 5500, only from supervisors. It declares egress with no rules, so all other egress is denied. |
| `openshell-sandbox-supervisors` | Every supervisor pod (`boundary-role=supervisor`) | All egress, so the supervisor can reach the gateway and the hosts that the policy allows. |
| `os-control-<UUID>` | One sandbox and its supervisor | Traffic on port 5500, only between the two pods of the pair. Deleted with the sandbox. |
| `supervisor-egress` | Every supervisor pod | DNS, the gateway on port 8080, sandboxes on port 5500, and public IP addresses. Deployed from this repository, and has no effect today. See [Restrict Supervisor Egress](#restrict-supervisor-egress). |

The pair policy keeps sandboxes apart from each other: a sandbox can't reach
another chat's supervisor or sandbox.

#### Traffic to Applications Outside the Cluster

Chat sandboxes can reach two sites, `en.wikipedia.org` and `kavisekhon.com`
(with its Vercel redirect target and its Cloud Run API), read-only, and only with `curl`, `wget`, or
`python3` (see [Search Wikipedia from the Sandbox](#search-wikipedia-from-the-sandbox)).
The supervisor refuses every other connection, including to in-cluster
Services, such as the chat agent and Postgres. A sandbox created from
OpenShell's default image has no `network_policies` section at all, so it
reaches nothing. To see a sandbox's policy, run:

```sh
openshell policy get chat-<panel ID> --full
```

When a program in the sandbox connects to a host, the following happens:

1. The sandbox's resolver (`127.0.0.53`) asks the supervisor. The supervisor
   answers with a placeholder address in `198.18.0.0/15`, not the real one.
2. The program connects to that address, and the connection goes to the
   supervisor on port 5500.
3. The supervisor checks the host, the port, and the program that opened the
   connection against the policy. The gateway is set to
   `policy_validation_failure_mode = "fail_closed"`, so an invalid policy
   denies traffic rather than allowing it.
4. If a rule allows it, the supervisor opens the real connection from its own
   pod. For HTTPS it can inspect requests with its own CA, and match rules on
   the method and path. Otherwise, the program gets `Permission denied`.

For example, in a chat sandbox, `curl` reaches Wikipedia, but not another
site, and Bash can't reach Wikipedia either:

```console
$ openshell sandbox exec chat-<panel ID> -- bash -c \
    'curl -s -o /dev/null -w "%{http_code}\n" https://en.wikipedia.org/wiki/Kubernetes'
200
$ openshell sandbox exec chat-<panel ID> -- bash -c \
    'curl -sS -o /dev/null https://example.com'
curl: (7) Failed to connect to example.com port 443 after 3 ms: Could not connect to server
$ openshell sandbox exec chat-<panel ID> -- bash -c \
    'exec 3<>/dev/tcp/en.wikipedia.org/443'
bash: line 1: /dev/tcp/en.wikipedia.org/443: Permission denied
```

To let a sandbox reach a host, add an endpoint to its policy. A rule names the
host, the port, and the programs that may use it. Preview the change with
`--dry-run`, and then apply it:

```sh
openshell policy update chat-<panel ID> \
  --add-endpoint example.com:443 --binary /usr/bin/curl --dry-run
openshell policy update chat-<panel ID> \
  --add-endpoint example.com:443 --binary /usr/bin/curl --wait
```

To undo the change, and to see the policy's history, run the following commands:

```sh
openshell policy update chat-<panel ID> --remove-endpoint example.com:443
openshell policy list chat-<panel ID>
```

> **Note:** To change what every new chat sandbox can reach, edit
> `sandbox/policy.yaml` instead, and rebuild the image with `make images`.
> `openshell policy update` changes one running sandbox only.

Other components reach outside the cluster directly. OpenShell's policy
doesn't apply to them:

| Component | Destination | Why |
|---|---|---|
| Chat agent | `api.inference.crusoecloud.com:443` | Model calls. The agent runs outside any sandbox, so only its own code limits what it reaches. |
| Kubelet on each kind node | `quay.io` and `nvcr.io` | Pulls the gateway and supervisor images on first use. The chat sandbox image, `openshell-sandbox`, is built locally and loaded into kind. |
| Gateway | An OpenTelemetry collector, if you set one | Exports traces over OTLP. The chart's `server.otlp.endpoint` is empty here, so it exports none. |

> **Caution:** The supervisors' NetworkPolicy allows all egress. The supervisor's
> policy check is what keeps a sandbox in. If you widen a sandbox's policy, its
> commands can reach anything that its supervisor can reach, including
> in-cluster Services.

#### Restrict Supervisor Egress

The `supervisor-egress` NetworkPolicy, in `openshell/policies/`, lists the
egress that a supervisor needs, and nothing more:

| Destination | Port | Why |
|---|---|---|
| CoreDNS (`kube-system`, `k8s-app=kube-dns`) | 53, UDP and TCP | Resolves the gateway and the hosts that a sandbox's policy allows. |
| The gateway | 8080 | Registers the sandbox, fetches its policy, and reports its status and logs. |
| Sandbox pods | 5500 | Controls the sandbox runtime. `os-control-<UUID>` limits each supervisor to its own sandbox. |
| Public IP addresses | Any | Hosts that a sandbox's policy allows. Private ranges are excluded, which covers the cluster's pods, Services, nodes, and API server. |

The `openshell-policies` Argo CD app deploys it.

> **Note:** This policy documents the intended rules, but it doesn't enforce
> them. NetworkPolicies only add allowed traffic, and a pod can send whatever
> any of its policies allows. The gateway gives every supervisor the allow-all
> `openshell-sandbox-supervisors` policy, and recreates it within seconds if
> you delete or change it. The OpenShell 0.1.13 chart has no setting to turn
> it off.

To enforce these rules, you need a rule that overrides an allow. Standard
NetworkPolicies can't express one. Use one of the following:

- A CNI that supports `AdminNetworkPolicy`, whose `Deny` rules take precedence
  over NetworkPolicies. kindnet, this cluster's CNI, doesn't support it.
- A CNI with its own deny rules, such as a Calico `GlobalNetworkPolicy` with a
  lower `order` than the Kubernetes policies.
- A future OpenShell release that lets you configure or turn off the
  supervisors' egress policy.

To check which policies apply to a supervisor, run:

```sh
kubectl --context kind-demo-openshell -n openshell get networkpolicy \
  -o custom-columns=NAME:.metadata.name,PODS:.spec.podSelector.matchLabels
```

## Setting Up Tools

This section is for developers who want to change what the chat agents can do
in their sandboxes. A tool call depends on three things, and each lives in a
different place:

| Layer | What it controls | Where it lives |
|---|---|---|
| Programs | The commands a `shell` call can run, such as `curl` or `python3`. | `sandbox/Dockerfile`, the chat sandbox image. |
| Network access | Which hosts each program may reach, and with which HTTP methods. | `sandbox/policy.yaml`, which the image carries to `/etc/openshell/policy.yaml`. |
| Agent tools | The tools the model can call, such as `shell` and `web_search`. | `agent/src/agent/harness/`, and `agent/workflow.yml` for the NeMo Agent Toolkit. |

To see the tools of each panel's harness, send `/tool` in the chat app. For
examples of prompts that use the tools, see
[examples/examples.md](examples/examples.md).

### Add a Program to the Sandbox

The sandbox runs as a non-root user, and its policy blocks package indexes, so
`apt-get install` and `pip install` fail inside a running sandbox. Install
programs in the image instead:

1. Add the package to the `apt-get install` line in `sandbox/Dockerfile`.
1. Bump the image tag. Set the same new tag in each of these places:

   - `SANDBOX_TAG` in the `Makefile`.
   - `sandbox_image` in `agent/src/agent/config.py`, the image the agent
     creates sandboxes from.
   - The `SANDBOX_IMAGE` row in `agent/README.md`.

   The agent's code changed too, so also bump `AGENT_TAG` in the `Makefile`,
   the image in `agent/manifests/agent.yaml`, and `version` in
   `agent/pyproject.toml`.

1. If the model should know about the program, list it in `SHELL_DOC` in
   `agent/src/agent/harness/prompts.py`.
1. Build the image and check it:

   ```sh
   make test_sandbox
   make images
   ```

1. Commit the change, and deploy it with `make argo_deploy`.

New chats get sandboxes from the new image. An existing chat's sandbox was
created from the old image, so the agent replaces it on the chat's next
command, and the files in its `/sandbox` folder are lost.

### Let a Program Reach a Site

The sandbox's supervisor allows a connection only when the policy names both
the host and the program. To let every new sandbox reach a site, add a rule to
`network_policies` in `sandbox/policy.yaml`:

```yaml
  example:
    name: example
    endpoints:
      - host: api.example.com
        port: 443
        protocol: rest
        enforcement: enforce
        access: read-only
    binaries:
      - path: /usr/bin/curl
```

Keep the following in mind:

- **Program paths:** name the program's real file, not a symlink. For example,
  `python3` links to `/usr/bin/python3.14`, so the policy names
  `/usr/bin/python3.14`, and `make test_sandbox` checks that every path the
  policy names exists in the image. To find a program's real path, run
  `readlink -f "$(command -v PROGRAM)"` in the image.
- **Redirects and APIs:** list every host a request reaches. For example,
  kavisekhon.com redirects to `kavi-ui-kavi-sekhon.vercel.app`, and the page
  loads its content from a Cloud Run API, so the `kavisekhon` rule lists all
  three hosts.
- **Read-only access:** `access: read-only` allows only read requests, such
  as `GET`. A `POST` gets `403`.
- **TLS:** the supervisor terminates TLS with its own CA, and OpenShell points
  `SSL_CERT_FILE` and `CURL_CA_BUNDLE` at a bundle that includes it. `curl` and
  Python read those variables. A program that doesn't, such as `wget` (which
  uses GnuTLS), needs its own setting: the image sets `ca_certificate` in
  `/etc/wgetrc`.

After you change the policy, do the following:

1. Check the file:

   ```sh
   openshell policy lint sandbox/policy.yaml
   ```

1. Add the host to `test_policy_allows_only_wikipedia_and_kavisekhon` in
   `agent/tests/test_wikipedia.py`. The test fails until the list of allowed
   hosts matches the policy, so that no host is allowed by accident.
1. Tell the model about the site in `SYSTEM_PROMPT` and `SHELL_DOC` in
   `agent/src/agent/harness/prompts.py`, and in the system prompt in
   `agent/workflow.yml`. Otherwise, the model assumes it can reach only
   Wikipedia and kavisekhon.com.
1. Bump the tags, build, and deploy, as in
   [Add a Program to the Sandbox](#add-a-program-to-the-sandbox).

To try a policy change in a sandbox before you commit it, load the image into
kind under a test tag, create a sandbox from it, and run a request:

```sh
docker build -t openshell-sandbox:try sandbox
kind load docker-image openshell-sandbox:try --name demo-openshell
openshell sandbox create --name policy-try --from openshell-sandbox:try \
  --no-keep --no-tty -- curl -sS -o /dev/null -w "%{http_code}\n" https://api.example.com
```

To change the policy of one running sandbox without a new image, use
`openshell policy update`, as described in
[Traffic to Applications Outside the Cluster](#traffic-to-applications-outside-the-cluster).

### Add an Agent Tool

Every harness gets the same tools, and each tool runs a command in the chat's
sandbox through `SandboxShell` in `agent/src/agent/harness/drivers.py`. For
example, `web_search` builds a `curl` command and runs it with
`SandboxShell.run`. To add a tool, do the following:

1. Add a method to `SandboxShell` that builds the command and calls
   `self.run(chat_id, command)`. Quote every argument the model supplies with
   `shlex.quote`, so the model can't inject shell commands.
1. In `agent/src/agent/harness/prompts.py`, add the tool's description, which
   the model reads, and add an entry to `TOOLS`, which `/tool` lists.
1. Register the tool in each harness:

   | Harness | Where to register the tool |
   |---|---|
   | Deep Agents | `DeepAgentsHarness._tools` in `deep_agents.py`, as a `StructuredTool`. |
   | Google ADK | The `tools` list of the `LlmAgent` in `adk.py`. The function's docstring is its description. |
   | Strands Agents | A `@tool` function in `StrandsHarness._agent` in `strands.py`. |
   | NeMo Agent Toolkit | A function in `agent/src/agent/plugins.py`, plus an entry under `functions` and in `tool_names` in `agent/workflow.yml`. |

1. Add tests to `agent/tests/test_harness.py`, and run `make test`.
1. Bump the agent's image tag, build, and deploy, as in
   [Add a Program to the Sandbox](#add-a-program-to-the-sandbox).

## How the A/B Router Works

Backends A and B each run as their own Deployment with their own NodePort
Service. A third Service, `backend` in `backend/manifests/router.yaml`, is the
A/B router. Its selector picks which arm receives the "active"
traffic.

The router's selector lives in git, so a switch is a commit followed by an Argo
CD sync:

```sh
make ab_status          # the arm in git, the live selector, and its endpoints
make ab_toggle          # flip between A and B
make ab_set VARIANT=b   # point the router at one arm
```

`ab_toggle` and `ab_set` edit `router.yaml`, commit only that file, and run
`make argo_deploy`. Don't change the Service with `kubectl`, because Argo CD
self-heal reverts it.

## Compare the Arms

The harness sends `backend/harness/dataset.jsonl` to both arms and prints the
accuracy, median latency, and agreement for each:

```sh
make ab_compare
```

## Deploy a Code Change

1. Bump `BACKEND_TAG`, `FRONTEND_TAG`, or `AGENT_TAG` in the `Makefile` and the matching
   `image:` tag in the manifests. Never use `:latest` on kind.
1. Build and load the images:

   ```sh
   make images
   ```

1. Commit, and then sync Argo CD:

   ```sh
   make argo_deploy
   ```

## Use OpenShell

OpenShell runs AI agents in isolated sandboxes. In this cluster, the
`agent-sandbox` Argo CD app installs the Agent Sandbox controller and CRDs
(v1.0.15). The `openshell` app installs the gateway from the
`oci://quay.io/ai-openshell/charts/openshell` chart, version 0.1.13. Each sandbox
runs as a pod in the `openshell` namespace, and kindnet enforces its
NetworkPolicies.

The gateway keeps the chart's defaults: TLS with mTLS client certificates, which
the chart generates, and SQLite storage on a 1 GiB persistent volume.

### Install the OpenShell CLI

NVIDIA's `install.sh` installs the CLI with Homebrew on Apple Silicon, but it
also starts a local gateway that this setup doesn't use. To install only the
CLI, install the release formula:

```sh
curl -fLsS -o /tmp/openshell.rb \
  https://github.com/ai-openshell/openshell/releases/download/v0.1.13/openshell.rb
brew tap-new --no-git nvidia/openshell
cp /tmp/openshell.rb "$(brew --repository nvidia/openshell)/Formula/openshell.rb"
brew install --formula nvidia/openshell/openshell
brew developer off
```

Don't run `brew services start openshell`.

### Connect and Create a Sandbox

1. Register the gateway with the CLI:

   ```sh
   make openshell_connect
   ```

   This copies the chart-generated client certificate bundle to
   `~/.config/openshell/gateways/demo-openshell/mtls/`, and then checks that
   `openshell status` reports `Connected`.

1. Create a sandbox, run a command in it, and delete it:

   ```sh
   openshell sandbox create --name demo --detach -- sleep infinity
   openshell sandbox exec -n demo -- uname -a
   openshell sandbox delete demo
   ```

1. To see the gateway pods, the `Sandbox` resources, and the CLI status, run:

   ```sh
   make openshell_status
   ```

By default, a sandbox runs as a non-root user and has no network access, either
to the internet or to other services in the cluster. To allow access, attach a
policy with `--policy`.

> **Caution:** The gateway encrypts stored provider credentials with the key in
> the `openshell/openshell-kek` Secret. `make openshell_kek` creates this key once
> and never replaces it, and it isn't in git. If you delete the Secret, any
> credentials the gateway stored can't be decrypted.

## Run the Checks

To run the linters, type checkers, and tests of the backend, the agent, and the
frontend, run:

```sh
make test
```

The frontend's tests run on Node's built-in test runner (`npm test` in
`frontend/`). The agent's integration tests start Postgres in a container, so
they need Docker.

To build the chat sandbox image and check that it has what the `web_search` tool
and its OpenShell policy need, run:

```sh
make test_sandbox
```

The check builds the image from `sandbox/`, and runs it without a network. It
confirms the following:

- Every program the policy lets use the network (`curl`, `wget`, and
  `python3.14`) is at the path the policy names, and `wget` trusts the
  supervisor's CA.
- The image's `jq` prints the `web_search` results as the agent's tests expect.
- The image carries `sandbox/policy.yaml` unchanged, and has every path the
  policy names.

## Clean Up

To delete the cluster and everything in it, run:

```sh
make kind_delete
```

## Contribute

To set up a development environment, run the checks, and open a pull request,
see [CONTRIBUTING.md](CONTRIBUTING.md). To report a security problem
privately, see [SECURITY.md](SECURITY.md).

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).
