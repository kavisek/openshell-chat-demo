# demo-openshell: kind + Argo CD, an A/B-tested FastAPI inference backend, a Next.js
# chat frontend, a NeMo Agent Toolkit chat agent, and an NVIDIA OpenShell gateway.
#
#   make start             # cluster, images, Argo CD, and every app
#   make check_tools       # the CLI tools make start needs, and that Docker is running
#   make health           # wait for every Argo app, then probe each endpoint
#   make view              # browse the cluster in k9s (all namespaces)
#   make images            # build the backend, frontend, and agent images and load them into kind
#   make ab_status         # which arm the A/B router serves
#   make ab_toggle         # flip the router between A and B (commits and deploys)
#   make ab_set VARIANT=b  # point the router at one arm
#   make ab_compare        # run the harness dataset against A (:9002) and B (:9003)
#   make test              # backend, agent, and frontend checks
#   make crusoe_secret     # store CRUSOE_API_KEY from .env in a Secret (rerun to rotate)
#   make chat_db_secret    # generate the chat history database password, once
#   make db_shell          # open psql on the chat history database
#   make openshell_connect # register the CLI with the gateway on :9004 (mTLS)
#   make openshell_status  # gateway pods, Sandbox resources, and CLI status

BACKEND_IMAGE  := inference-server
BACKEND_TAG    ?= 0.1.1
FRONTEND_IMAGE := frontend
FRONTEND_TAG   ?= 0.4.1
AGENT_IMAGE    := chat-agent
AGENT_TAG      ?= 0.4.1
SANDBOX_IMAGE  := openshell-sandbox
SANDBOX_TAG    ?= 0.1.0
ROUTER         := backend/manifests/router.yaml
OPENSHELL_GW   := demo-openshell
OPENSHELL_DIR  := $(HOME)/.config/openshell/gateways/$(OPENSHELL_GW)
ACTIVE         = $$(sed -n 's/.*variant: "\([ab]\)".*ab-active-variant.*/\1/p' $(ROUTER))

include Makefile.kind Makefile.argo

.PHONY: start check_tools health view images ab_status ab_toggle ab_set ab_compare test test_sandbox \
  openshell_kek crusoe_secret chat_db_secret db_shell openshell_ready openshell_connect \
  openshell_status

# check_tools comes first: make runs prerequisites left to right, so a missing tool
# stops the run before it creates anything.
start: check_tools kind_create images openshell_kek crusoe_secret chat_db_secret argo_start \
  openshell_ready health
	@echo "Frontend:  http://localhost:9000"
	@echo "Argo CD:   http://localhost:9001 (argo / $(ARGO_PASSWORD))"
	@echo "Backend A: http://localhost:9002/docs"
	@echo "Backend B: http://localhost:9003/docs"
	@echo "OpenShell: https://localhost:9004 (run make openshell_connect)"

# The CLI tools that make start calls. Lists every missing one before failing, so a
# single run shows everything there is to install. README: "Before you begin".
REQUIRED_TOOLS := docker kind kubectl git curl nc openssl python3

check_tools:
	@missing=""; for tool in $(REQUIRED_TOOLS); do \
	  if command -v $$tool >/dev/null 2>&1; then echo "OK    $$tool"; \
	  else echo "MISS  $$tool"; missing="$$missing $$tool"; fi; done; \
	  if [ -n "$$missing" ]; then \
	    echo "Install:$$missing. See Before you begin in README.md, then rerun make start."; \
	    exit 1; fi
	@docker info >/dev/null 2>&1 || \
	  { echo "FAIL  Docker isn't running. Start Docker Desktop, then rerun make start."; exit 1; }
	@echo "OK    Docker is running"

# Waits for Argo CD to report every Application as Synced and Healthy, then probes
# each endpoint through its kind port mapping, so a pass means it works from the host.
health:
	@echo "Waiting for Argo CD Applications to be Synced and Healthy..."
	@$(ARGO) wait applications --all --for=jsonpath='{.status.sync.status}'=Synced --timeout=300s >/dev/null
	@$(ARGO) wait applications --all --for=jsonpath='{.status.health.status}'=Healthy --timeout=300s >/dev/null
	@$(ARGO) get applications
	@for check in "Frontend http://localhost:9000/" "Argo-CD http://localhost:9001/healthz" \
	  "Backend-A http://localhost:9002/health" "Backend-B http://localhost:9003/health"; do \
	  set -- $$check; \
	  curl -fsS -o /dev/null --retry 20 --retry-delay 3 --retry-all-errors --max-time 5 -k $$2 \
	    && echo "OK    $$1 $$2" || { echo "FAIL  $$1 $$2"; exit 1; }; done
	@nc -z -w 5 localhost 9004 >/dev/null 2>&1 && echo "OK    OpenShell localhost:9004 (TCP; the API needs mTLS)" \
	  || { echo "FAIL  OpenShell localhost:9004"; exit 1; }
	@# The agent has no NodePort; reach it through the frontend, which also proves that hop.
	@kubectl --context $(KCTX) -n data rollout status statefulset/postgres --timeout=180s >/dev/null \
	  && echo "OK    Postgres (data/postgres)" || { echo "FAIL  Postgres (data/postgres)"; exit 1; }
	@kubectl --context $(KCTX) -n data rollout status deploy/redis --timeout=180s >/dev/null \
	  && echo "OK    Redis (data/redis)" || { echo "FAIL  Redis (data/redis)"; exit 1; }
	@kubectl --context $(KCTX) -n openshell rollout status deploy/chat-agent --timeout=180s >/dev/null
	@curl -fsS --retry 20 --retry-delay 3 --retry-all-errors --max-time 10 localhost:9000/api/agent/info \
	  | python3 -c 'import json,sys; i=json.load(sys.stdin); m=i["llm"]; g=i["openshell"]; \
	    s=i.get("storage") or {}; p=s.get("postgres") or {}; r=s.get("redis") or {}; \
	    print(("OK   " if g["ok"] else "FAIL ")+" Chat agent -> OpenShell gateway", g["endpoint"]); \
	    print(("OK   " if m["ok"] else "FAIL ")+" Chat agent -> "+m["provider"], m["url"], i["model"], m.get("detail", "")); \
	    print(("OK   " if p.get("ok") else "FAIL ")+" Chat agent -> Postgres", p.get("version") or p.get("detail", "")); \
	    print(("OK   " if r.get("ok") else "FAIL ")+" Chat agent -> Redis", r.get("detail", "")); \
	    sys.exit(0 if g["ok"] and m["ok"] and p.get("ok") and r.get("ok") else 1)' \
	  || { echo "FAIL  Chat agent (via http://localhost:9000/api/agent/info)"; exit 1; }

# Pinned to this cluster's context, so k9s never opens on another cluster. Starts in
# all namespaces: nothing in this demo runs in default.
view:
	k9s --context $(KCTX) -A

images: kind_create
	$(MAKE) --no-print-directory kind_load IMAGE=$(BACKEND_IMAGE) TAG=$(BACKEND_TAG) CONTEXT=backend
	$(MAKE) --no-print-directory kind_load IMAGE=$(FRONTEND_IMAGE) TAG=$(FRONTEND_TAG) CONTEXT=frontend
	$(MAKE) --no-print-directory kind_load IMAGE=$(AGENT_IMAGE) TAG=$(AGENT_TAG) CONTEXT=agent
	$(MAKE) --no-print-directory kind_load IMAGE=$(SANDBOX_IMAGE) TAG=$(SANDBOX_TAG) CONTEXT=sandbox

ab_status:
	@echo "In git:    $(ACTIVE)"
	@echo "Live:      $$(kubectl --context $(KCTX) -n inference get svc backend -o jsonpath='{.spec.selector.variant}')"
	@kubectl --context $(KCTX) -n inference get endpointslices -l kubernetes.io/service-name=backend \
	  -o jsonpath='Endpoints: {range .items[*].endpoints[*]}{.targetRef.name} {end}{"\n"}'

ab_toggle:
	@NEXT=$$([ "$(ACTIVE)" = a ] && echo b || echo a); \
	  $(MAKE) --no-print-directory ab_set VARIANT=$$NEXT

# GitOps: the router's selector lives in git, so a switch is a commit plus a deploy.
ab_set:
	@test "$(VARIANT)" = a -o "$(VARIANT)" = b || (echo "VARIANT must be a or b" && exit 1)
	@perl -pi -e 's/variant: "[ab]"(.*ab-active-variant)/variant: "$(VARIANT)"$$1/' $(ROUTER)
	@if git diff --quiet -- $(ROUTER); then echo "Router already on $(VARIANT)."; else \
	  git commit -q -m "Route A/B traffic to variant $(VARIANT)" -- $(ROUTER) && echo "Committed: router -> $(VARIANT)"; fi
	@$(MAKE) --no-print-directory argo_deploy

ab_compare:
	cd backend && uv run python harness/compare.py

test:
	cd backend && uv run ruff check . && uv run mypy src && uv run pytest -q
	cd agent && uv run ruff check . && uv run mypy src && uv run pytest -q
	cd frontend && npm run lint && npx tsc --noEmit && npm test

# Builds the chat sandbox image and checks it has what web_search and its policy need.
test_sandbox:
	sandbox/test.sh

# The gateway's credential-storage key-encryption key. Created once and never
# replaced: a new key makes every stored provider credential unreadable. It stays
# out of git; the openshell app references it through existingSecret.
openshell_kek: kind_create
	@kubectl --context $(KCTX) get namespace openshell >/dev/null 2>&1 || \
	  kubectl --context $(KCTX) create namespace openshell
	@if kubectl --context $(KCTX) -n openshell get secret openshell-kek >/dev/null 2>&1; then \
	  echo "Secret openshell/openshell-kek already exists; leaving it unchanged."; else \
	  printf 'apiVersion: v1\nkind: Secret\nmetadata:\n  name: openshell-kek\n  namespace: openshell\ntype: Opaque\ndata:\n  key-encryption-key: %s\n' \
	    "$$(openssl rand -base64 32)" | kubectl --context $(KCTX) create -f -; fi

# The chat agent's Crusoe Managed Inference key, read from .env and stored as Secret
# openshell/crusoe-api-key. It stays out of git: Argo CD deploys only committed files.
# The key travels through a pipe, never a command-line argument, so it doesn't show
# up in the process list. Rerun after changing the key; it replaces the agent pod.
# The chat history database password. Generated once and never replaced, because
# Postgres keeps the password it was initialized with. Two Secrets hold it: data/chat-db
# for Postgres, and openshell/chat-db, with the full DATABASE_URL, for the chat agent.
chat_db_secret: kind_create
	@for ns in data openshell; do kubectl --context $(KCTX) get namespace $$ns >/dev/null 2>&1 || \
	  kubectl --context $(KCTX) create namespace $$ns >/dev/null; done
	@if kubectl --context $(KCTX) -n data get secret chat-db >/dev/null 2>&1; then \
	  echo "Secret data/chat-db already exists; leaving it unchanged."; else \
	  PW=$$(openssl rand -hex 24); \
	  printf 'POSTGRES_PASSWORD=%s\n' "$$PW" | kubectl --context $(KCTX) -n data create secret \
	    generic chat-db --from-env-file=/dev/stdin >/dev/null && \
	  printf 'DATABASE_URL=postgresql+asyncpg://chat:%s@postgres.data.svc.cluster.local:5432/chat\n' "$$PW" | \
	    kubectl --context $(KCTX) -n openshell create secret generic chat-db \
	    --from-env-file=/dev/stdin --dry-run=client -o yaml | kubectl --context $(KCTX) apply -f - >/dev/null && \
	  echo "Created Secrets data/chat-db and openshell/chat-db."; fi

db_shell:
	kubectl --context $(KCTX) -n data exec -it statefulset/postgres -- psql -U chat -d chat

crusoe_secret: kind_create
	@test -f .env || { echo "Missing .env. Run cp .env.example .env, then set CRUSOE_API_KEY."; exit 1; }
	@grep -Eq '^CRUSOE_API_KEY=.+' .env || { echo "Set CRUSOE_API_KEY in .env."; exit 1; }
	@kubectl --context $(KCTX) get namespace openshell >/dev/null 2>&1 || \
	  kubectl --context $(KCTX) create namespace openshell
	@printf 'CRUSOE_API_KEY=%s\n' "$$(sed -n 's/^CRUSOE_API_KEY=//p' .env | \
	    sed -e 's/^"\(.*\)"$$/\1/' -e "s/^'\(.*\)'$$/\1/")" | \
	  kubectl --context $(KCTX) -n openshell create secret generic crusoe-api-key \
	    --from-env-file=/dev/stdin --dry-run=client -o yaml | \
	  kubectl --context $(KCTX) apply -f - >/dev/null
	@echo "Secret openshell/crusoe-api-key is up to date."
	@# Env vars from a Secret load at container start. Deleting the pod (rather than a
	@# rollout restart) leaves the Argo-managed Deployment spec untouched.
	@kubectl --context $(KCTX) -n openshell delete pod -l app=chat-agent --ignore-not-found --wait=false | \
	  grep -q deleted && echo "Replaced the chat-agent pod to load the key." || true

# The OpenShell chart refuses to render until the Agent Sandbox CRD is served, so
# wait for the agent-sandbox app, re-render openshell, and wait for the gateway.
openshell_ready:
	@until kubectl --context $(KCTX) get crd sandboxes.agents.x-k8s.io >/dev/null 2>&1; do sleep 3; done
	@kubectl --context $(KCTX) -n agent-sandbox-system rollout status deploy/agent-sandbox-controller --timeout=300s
	@$(MAKE) --no-print-directory argo_refresh
	@until kubectl --context $(KCTX) -n openshell get statefulset openshell >/dev/null 2>&1; do sleep 3; done
	@kubectl --context $(KCTX) -n openshell rollout status statefulset/openshell --timeout=300s

# Registers the gateway, then copies the chart-generated client certificate bundle
# into the CLI's config dir. Order matters: `gateway add --local` fills mtls/ with the
# Homebrew install's local CA, which can't verify this gateway, so the cluster's
# bundle must be written after it. The server certificate covers 127.0.0.1.
openshell_connect:
	@openshell gateway list 2>/dev/null | grep -qw $(OPENSHELL_GW) || \
	  openshell gateway add https://127.0.0.1:9004 --local --name $(OPENSHELL_GW) || true
	@mkdir -p $(OPENSHELL_DIR)/mtls && chmod 700 $(OPENSHELL_DIR)/mtls
	@kubectl --context $(KCTX) -n openshell get secret openshell-client-tls \
	  -o jsonpath='{.data.ca\.crt}' | base64 -d > $(OPENSHELL_DIR)/mtls/ca.crt
	@kubectl --context $(KCTX) -n openshell get secret openshell-client-tls \
	  -o jsonpath='{.data.tls\.crt}' | base64 -d > $(OPENSHELL_DIR)/mtls/tls.crt
	@umask 077 && kubectl --context $(KCTX) -n openshell get secret openshell-client-tls \
	  -o jsonpath='{.data.tls\.key}' | base64 -d > $(OPENSHELL_DIR)/mtls/tls.key
	@openshell gateway select $(OPENSHELL_GW)
	@openshell status

openshell_status:
	kubectl --context $(KCTX) -n openshell get pods
	kubectl --context $(KCTX) -n openshell get sandboxes.agents.x-k8s.io
	openshell status
