"""One OpenShell sandbox per chat.

A chat's sandbox is created on its first tool call and reused for every later call,
so files and state persist across the conversation. Deleting the chat deletes it.
The OpenShell SDK is synchronous, so callers run these methods in a worker thread.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol

import grpc
from google.protobuf.json_format import MessageToDict  # type: ignore[import-untyped]
from openshell import SandboxClient, TlsConfig
from openshell._proto import openshell_pb2
from openshell.sandbox import _workspace_scope

from agent.config import settings

READY = openshell_pb2.SANDBOX_PHASE_READY

# Sandbox names are Kubernetes object names: lowercase alphanumerics and hyphens.
_UNSAFE = re.compile(r"[^a-z0-9-]+")


class SandboxAPI(Protocol):
    """The subset of `openshell.SandboxClient` that the manager uses."""

    def health(self) -> Any: ...
    def get(self, name: str, *, workspace: str) -> Any: ...
    def create(self, *, workspace: str, name: str | None = None,
               spec: Any = None) -> Any: ...
    def wait_ready(self, name: str, *, workspace: str, timeout_seconds: float = ...) -> Any: ...
    def exec(
        self, sandbox: str, command: list[str], *, workspace: str, timeout_seconds: int | None
    ) -> Any: ...
    def delete(self, name: str, *, workspace: str, allow_missing: bool = ...) -> Any: ...
    def wait_deleted(self, name: str, *, workspace: str, timeout_seconds: float = ...) -> Any: ...
    def list_all(self, *, workspace: str) -> list[Any]: ...


# Reads a sandbox's current policy revision: (sandbox name) -> the revision as a dict.
PolicyReader = Callable[[str], dict[str, Any]]
# Reads the image a sandbox was created from: (sandbox name) -> the image, or "".
ImageReader = Callable[[str], str]

log = logging.getLogger(__name__)


def grpc_policy_reader(client: SandboxClient, workspace: str) -> PolicyReader:
    """Reads policies with the gateway's GetSandboxPolicyStatus call.

    The SDK has no method for it, so this uses the client's gRPC stub, which shares
    its channel and mTLS credentials.
    """

    def read(name: str) -> dict[str, Any]:
        request = openshell_pb2.GetSandboxPolicyStatusRequest(
            workspace_scope=_workspace_scope(workspace), sandbox=name)
        response = client._stub.GetSandboxPolicyStatus(request, timeout=10)
        result: dict[str, Any] = MessageToDict(response)
        return result

    return read


def grpc_image_reader(client: SandboxClient, workspace: str) -> ImageReader:
    """Reads a sandbox's image with the gateway's GetSandbox call, which returns the spec
    the sandbox was created with. The SDK's SandboxRef leaves the spec out."""

    def read(name: str) -> str:
        request = openshell_pb2.GetSandboxRequest(
            workspace_scope=_workspace_scope(workspace), name=name)
        response = client._stub.GetSandbox(request, timeout=10)
        return str(response.sandbox.spec.template.image)

    return read


@dataclass(frozen=True)
class CommandResult:
    sandbox: str
    created: bool
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: int


def sandbox_name(chat_id: str) -> str:
    """Maps a chat ID to a stable, valid sandbox name."""
    slug = _UNSAFE.sub("-", chat_id.lower()).strip("-")[:14].rstrip("-")
    if not slug:
        raise ValueError(f"Chat ID {chat_id!r} has no usable characters.")
    return f"chat-{slug}"


def _is_not_found(error: Exception) -> bool:
    code = getattr(error, "code", None)
    return callable(code) and code() == grpc.StatusCode.NOT_FOUND


class SandboxManager:
    def __init__(self, client: SandboxAPI, workspace: str,
                 read_policy: PolicyReader | None = None, image: str = "",
                 read_image: ImageReader | None = None) -> None:
        self._client = client
        self._workspace = workspace
        self._image = image
        self._read_policy = read_policy
        self._read_image = read_image
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _lock(self, name: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(name, threading.Lock())

    def gateway_version(self) -> str:
        return str(self._client.health().version)

    def ensure(self, chat_id: str) -> tuple[str, bool]:
        """Returns the chat's sandbox name, and whether this call created it."""
        name = sandbox_name(chat_id)
        with self._lock(name):
            try:
                phase = self._client.get(name, workspace=self._workspace).phase
                if self._outdated(name):
                    self._replace(name)
                    created = True
                elif phase == READY:
                    return name, False
                else:
                    created = False
            except Exception as error:
                if not _is_not_found(error):
                    raise
                self._client.create(workspace=self._workspace, name=name, spec=self._spec())
                created = True
            self._client.wait_ready(name, workspace=self._workspace, timeout_seconds=180)
            return name, created

    def _outdated(self, name: str) -> bool:
        """Whether the sandbox was created from another image than the configured one,
        such as before a new sandbox image was deployed. Its tools and policy are then
        out of date. If the image can't be read, the sandbox is kept."""
        if not (self._image and self._read_image):
            return False
        try:
            image = self._read_image(name)
        except Exception:
            log.warning("Couldn't read the image of sandbox %s; keeping it.", name, exc_info=True)
            return False
        return bool(image) and image != self._image

    def _replace(self, name: str) -> None:
        """Recreates the sandbox from the configured image. Its files are lost."""
        log.info("Replacing sandbox %s with one from %s.", name, self._image)
        self._client.delete(name, workspace=self._workspace, allow_missing=True)
        self._client.wait_deleted(name, workspace=self._workspace, timeout_seconds=120)
        self._client.create(workspace=self._workspace, name=name, spec=self._spec())

    def _spec(self) -> Any:
        """The sandbox spec: the configured image, and no policy, so the sandbox uses
        the one baked into the image. None uses the gateway's defaults."""
        if not self._image:
            return None
        return openshell_pb2.SandboxSpec(
            template=openshell_pb2.SandboxTemplate(image=self._image))

    def run(self, chat_id: str, command: str, timeout_seconds: int) -> CommandResult:
        start = time.monotonic()
        name, created = self.ensure(chat_id)
        result = self._client.exec(
            name, ["bash", "-c", command], workspace=self._workspace,
            timeout_seconds=timeout_seconds,
        )
        return CommandResult(
            sandbox=name,
            created=created,
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
            duration_ms=round((time.monotonic() - start) * 1000),
        )

    def status(self, chat_id: str) -> dict[str, str] | None:
        name = sandbox_name(chat_id)
        try:
            ref = self._client.get(name, workspace=self._workspace)
        except Exception as error:
            if _is_not_found(error):
                return None
            raise
        phase = openshell_pb2.SandboxPhase.Name(ref.phase).removeprefix("SANDBOX_PHASE_")
        return {"name": name, "workspace": self._workspace, "phase": phase.lower()}

    def policies(self) -> list[dict[str, Any]]:
        """Every sandbox in the workspace, with the policy its supervisor enforces."""
        out = []
        for ref in self._client.list_all(workspace=self._workspace):
            phase = openshell_pb2.SandboxPhase.Name(ref.phase).removeprefix("SANDBOX_PHASE_")
            item: dict[str, Any] = {"name": ref.name, "id": ref.id, "phase": phase.lower()}
            if self._read_policy is None:
                item["error"] = "This client can't read policies."
            else:
                try:
                    status = self._read_policy(ref.name)
                    item["revision"] = status.get("revision", {})
                    item["activeVersion"] = status.get("activeVersion")
                except Exception as error:
                    item["error"] = f"Couldn't read the policy: {error}"
            out.append(item)
        return out

    def delete(self, chat_id: str) -> None:
        name = sandbox_name(chat_id)
        with self._lock(name):
            self._client.delete(name, workspace=self._workspace, allow_missing=True)


def _connect() -> SandboxClient:
    d = settings.openshell_mtls_dir
    tls = TlsConfig(ca_path=d / "ca.crt", cert_path=d / "tls.crt", key_path=d / "tls.key")
    return SandboxClient(settings.openshell_endpoint, tls=tls)


@lru_cache(maxsize=1)
def get_manager() -> SandboxManager:
    """The process-wide manager, shared by the NAT tool and the HTTP API."""
    client = _connect()
    workspace = settings.openshell_workspace
    return SandboxManager(client, workspace, grpc_policy_reader(client, workspace),
                          settings.sandbox_image, grpc_image_reader(client, workspace))
