from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from nat.runtime.loader import load_workflow
from pydantic import BaseModel, Field

import agent.plugins  # noqa: F401  (registers the Ollama LLM and OpenShell tool with NAT)
from agent.cache import Cache, make_cache
from agent.chats.router import router as chats_router
from agent.chats.service import ChatNotFound, PanelOwnedElsewhere
from agent.config import Settings, settings
from agent.crusoe import model_pricing
from agent.events import Event
from agent.harness import HarnessId, HarnessRunner, RunParams, Turn, build_runner
from agent.policies import KubeAPI, in_cluster_kube, supervisor_network_policies
from agent.sandboxes import SandboxManager, get_manager
from agent.storage import storage_status

WorkflowLoader = Callable[[Path], AbstractAsyncContextManager[Any]]
# Builds the harness runner: (sessions, llm config, sandbox manager, settings) -> runner.
RunnerFactory = Callable[[Any, Any, Callable[[], SandboxManager], Settings], HarnessRunner]

# OpenShell caps sandbox names at 19 characters, and a chat's sandbox is chat-<id>.
CHAT_ID = r"^[A-Za-z0-9][A-Za-z0-9-]{0,13}$"


class Message(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class ChatIn(BaseModel):
    chat_id: str = Field(pattern=CHAT_ID, description="Names the chat's sandbox.")
    messages: list[Message] = Field(min_length=1)
    harness: HarnessId = Field(default="nat", description="The agent harness to run.")
    params: RunParams = Field(default_factory=RunParams)


def _sse(event: Event) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


def _llm(sessions: Any) -> Any:
    """The LLM config the workflow's agent uses (workflow.llm_name)."""
    llms = getattr(sessions.config, "llms", {}) or {}
    name = getattr(getattr(sessions.config, "workflow", None), "llm_name", None)
    return llms.get(str(name)) if name is not None and str(name) in llms else next(
        iter(llms.values()), None)


def _llm_config(sessions: Any) -> dict[str, Any]:
    llm = _llm(sessions)
    return {"model": getattr(llm, "model_name", None), "provider": getattr(llm, "type", None),
            "base_url": getattr(llm, "base_url", None)}


# Crusoe's /models is polled by every open browser tab; prices change rarely.
_PRICING_TTL = 600.0
_pricing_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}


async def _llm_status(sessions: Any) -> dict[str, Any]:
    """Whether the model's endpoint answers, and for Crusoe, the model's prices."""
    llm = _llm(sessions)
    cfg = _llm_config(sessions)
    status: dict[str, Any] = {"provider": cfg["provider"], "url": cfg["base_url"]}
    try:
        if cfg["provider"] == "crusoe":
            key = llm.api_key.get_secret_value() if llm.api_key else ""
            if not key:
                return status | {"ok": False, "detail": "CRUSOE_API_KEY is not set"}
            cached = _pricing_cache.get(cfg["model"])
            if cached and time.monotonic() - cached[0] < _PRICING_TTL:
                pricing = cached[1]
            else:
                pricing = await model_pricing(cfg["base_url"], key, cfg["model"])
                _pricing_cache[cfg["model"]] = (time.monotonic(), pricing)
            # Crusoe lists prices in USD per million tokens.
            return status | {"ok": True, "pricing": pricing, "pricing_unit": "USD per 1M tokens"}
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{cfg['base_url']}/api/version")
        return status | {"ok": r.is_success, "version": r.json().get("version")}
    except (httpx.HTTPError, ValueError) as error:
        detail = type(error).__name__
        if isinstance(error, httpx.HTTPStatusError):
            detail = f"HTTP {error.response.status_code}"
        return status | {"ok": False, "detail": detail}


def create_app(
    load: WorkflowLoader = load_workflow,
    manager: Callable[[], SandboxManager] = get_manager,
    build: RunnerFactory = build_runner,
    config: Settings = settings,
    kube: Callable[[], KubeAPI | None] = in_cluster_kube,
) -> FastAPI:
    """Builds the API. Every dependency is a parameter, so tests pass fakes."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        from sqlalchemy.ext.asyncio import async_sessionmaker

        from agent.db import make_engine

        url = config.database_url.get_secret_value() if config.database_url else None
        engine = make_engine(url) if url else None
        app.state.engine = engine
        app.state.sessionmaker = (async_sessionmaker(engine, expire_on_commit=False)
                                  if engine else None)
        app.state.cache = cache = make_cache(config.redis_url, config.cache_ttl_seconds)
        try:
            async with load(config.workflow_file) as sessions:
                app.state.sessions = sessions
                app.state.runner = build(sessions, _llm(sessions), manager, config)
                yield
        finally:
            if engine is not None:
                await engine.dispose()
            if hasattr(cache, "close"):
                await cache.close()

    app = FastAPI(title="chat-agent", lifespan=lifespan)
    app.include_router(chats_router, prefix="/v1/chats", tags=["chats"])

    @app.exception_handler(ChatNotFound)
    async def chat_not_found(_request: Request, error: ChatNotFound) -> JSONResponse:
        return JSONResponse({"detail": f"No chat {error.chat_id}."}, status_code=404)

    @app.exception_handler(PanelOwnedElsewhere)
    async def panel_clash(_request: Request, _error: PanelOwnedElsewhere) -> JSONResponse:
        return JSONResponse({"detail": "A panel ID belongs to another chat."}, status_code=409)

    def _storage(request: Request) -> tuple[Any, Cache]:
        return request.app.state.engine, request.app.state.cache

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready")
    async def ready(request: Request) -> JSONResponse:
        """Whether the chat history stores answer. 503 when Postgres is configured but
        unreachable. Redis is only a cache, so it doesn't fail readiness."""
        storage = await storage_status(*_storage(request))
        ok = storage["postgres"]["ok"] is not False
        return JSONResponse({"ready": ok, "storage": storage}, status_code=200 if ok else 503)

    @app.get("/v1/info")
    async def info(request: Request) -> dict[str, Any]:
        sessions = request.app.state.sessions
        llm = await _llm_status(sessions)
        gateway: dict[str, Any] = {"endpoint": config.openshell_endpoint,
                                   "workspace": config.openshell_workspace}
        try:
            version = await asyncio.to_thread(lambda: manager().gateway_version())
            gateway |= {"ok": True, "version": version}
        except Exception as error:
            gateway |= {"ok": False, "detail": type(error).__name__}
        return {"model": _llm_config(sessions)["model"], "framework": "NeMo Agent Toolkit",
                "llm": llm, "openshell": gateway,
                "harnesses": request.app.state.runner.describe(),
                "storage": await storage_status(*_storage(request)),
                "params": RunParams().model_dump()}

    @app.post("/v1/chat")
    async def chat(body: ChatIn, request: Request) -> StreamingResponse:
        runner: HarnessRunner = request.app.state.runner
        if body.harness not in runner:
            raise HTTPException(422, f"The {body.harness} harness needs a Crusoe model.")
        turn = Turn(chat_id=body.chat_id, messages=[m.model_dump() for m in body.messages],
                    params=body.params)
        events = runner.stream(body.harness, turn, _llm_config(request.app.state.sessions))
        return StreamingResponse(_sse_stream(events), media_type="text/event-stream",
                                 headers={"cache-control": "no-cache", "x-accel-buffering": "no"})

    @app.get("/v1/chats/{chat_id}/sandbox")
    async def sandbox_status(chat_id: str) -> dict[str, Any]:
        status = await asyncio.to_thread(manager().status, chat_id)
        if status is None:
            raise HTTPException(404, "This chat has no sandbox yet.")
        return status

    @app.get("/v1/policies")
    async def policies() -> dict[str, Any]:
        """What each supervisor enforces: its sandbox's OpenShell policy, and the
        Kubernetes NetworkPolicies on the supervisor pod."""
        async def sandboxes() -> dict[str, Any]:
            try:
                return {"ok": True, "items": await asyncio.to_thread(manager().policies)}
            except Exception as error:
                return {"ok": False, "detail": f"The OpenShell gateway is unreachable: {error}",
                        "items": []}

        async def network() -> dict[str, Any]:
            try:
                client = kube()
            except Exception as error:
                return {"available": False,
                        "detail": f"Couldn't set up the Kubernetes client: {error}"}
            return await supervisor_network_policies(client)

        found, netpols = await asyncio.gather(sandboxes(), network())
        return {"workspace": config.openshell_workspace, "sandboxes": found,
                "networkPolicies": netpols}

    @app.delete("/v1/chats/{chat_id}/sandbox", status_code=204)
    async def delete_sandbox(chat_id: str) -> None:
        await asyncio.to_thread(manager().delete, chat_id)

    return app


async def _sse_stream(events: AsyncIterator[Event]) -> AsyncIterator[str]:
    async for event in events:
        yield _sse(event)


app = create_app()
