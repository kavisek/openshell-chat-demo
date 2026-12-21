from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agent.main import create_app
from agent.policies import owner, selects, supervisor_network_policies
from agent.sandboxes import SandboxManager
from tests.conftest import FakeSandboxClient

SUPERVISOR_LABELS = {"openshell.ai/boundary-role": "supervisor",
                     "openshell.ai/boundary-pair": "uuid-1", "openshell.ai/sandbox-id": "uuid-1",
                     "openshell.ai/managed-by": "openshell"}
LOADED = {"revision": {"version": 1, "status": "POLICY_STATUS_LOADED",
                       "policy": {"filesystem": {"readWrite": ["/tmp"]}}},
          "activeVersion": 1}


def a_policy(name: str, selector: dict[str, Any], *, labels: dict[str, str] | None = None,
             egress: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"podSelector": selector, "policyTypes": ["Egress"]}
    if egress is not None:
        spec["egress"] = egress
    return {"metadata": {"name": name, "labels": labels or {}}, "spec": spec}


class FakeKube:
    namespace = "openshell"

    def __init__(self, policies: list[dict[str, Any]], fail: bool = False) -> None:
        self.policies = policies
        self.fail = fail
        self.selectors: list[str | None] = []

    async def list(self, resource: str, label_selector: str | None = None) -> list[dict[str, Any]]:
        if self.fail:
            raise RuntimeError("forbidden")
        self.selectors.append(label_selector)
        if resource == "pods":
            return [{"metadata": {"name": "os-supervisor-uuid-1", "labels": SUPERVISOR_LABELS}}]
        return self.policies


@pytest.mark.parametrize(("selector", "matches"), [
    ({}, True),
    ({"matchLabels": {"openshell.ai/boundary-role": "supervisor"}}, True),
    ({"matchLabels": {"openshell.ai/boundary-role": "workload"}}, False),
    ({"matchExpressions": [{"key": "openshell.ai/boundary-role", "operator": "In",
                            "values": ["supervisor", "workload"]}]}, True),
    ({"matchExpressions": [{"key": "app", "operator": "Exists"}]}, False),
    ({"matchExpressions": [{"key": "app", "operator": "DoesNotExist"}]}, True),
    ({"matchExpressions": [{"key": "openshell.ai/boundary-pair", "operator": "NotIn",
                            "values": ["uuid-1"]}]}, False),
])
def test_selects_matches_labels_and_expressions(selector: dict[str, Any], matches: bool) -> None:
    assert selects(selector, SUPERVISOR_LABELS) is matches


def test_owner_names_who_manages_the_policy() -> None:
    gateway = a_policy("a", {}, labels={"openshell.ai/managed-by": "openshell"})
    chart = a_policy("b", {}, labels={"app.kubernetes.io/managed-by": "Helm"})
    argo = a_policy("c", {})
    argo["metadata"]["annotations"] = {"argocd.argoproj.io/tracking-id": "x"}
    assert [owner(p) for p in (gateway, chart, argo, a_policy("d", {}))] == [
        "OpenShell gateway", "OpenShell Helm chart", "Argo CD (this repository)", "Unknown"]


def test_reports_only_policies_that_select_a_supervisor() -> None:
    kube = FakeKube([
        a_policy("supervisors", {"matchLabels": {"openshell.ai/boundary-role": "supervisor"}},
                 labels={"openshell.ai/managed-by": "openshell"}, egress=[{}]),
        a_policy("workloads", {"matchLabels": {"openshell.ai/boundary-role": "workload"}}),
    ])
    report = asyncio.run(supervisor_network_policies(kube))
    assert report["available"] is True
    assert [p["name"] for p in report["items"]] == ["supervisors"]
    assert report["items"][0]["egress"] == [{}]
    assert report["items"][0]["supervisors"] == ["os-supervisor-uuid-1"]
    assert report["items"][0]["allSupervisors"] is True
    assert report["supervisors"] == [{"name": "os-supervisor-uuid-1", "sandboxId": "uuid-1"}]
    assert kube.selectors[0] == "openshell.ai/boundary-role=supervisor"


def test_network_policies_unavailable_outside_a_cluster_or_on_error() -> None:
    assert asyncio.run(supervisor_network_policies(None))["available"] is False
    failed = asyncio.run(supervisor_network_policies(FakeKube([], fail=True)))
    assert failed["available"] is False
    assert "forbidden" in failed["detail"]


def test_manager_lists_each_sandbox_with_its_policy(fake_client: FakeSandboxClient) -> None:
    fake_client.sandboxes = {"chat-a": [], "chat-b": []}

    def read(name: str) -> dict[str, Any]:
        if name == "chat-b":
            raise RuntimeError("timeout")
        return LOADED

    items = SandboxManager(fake_client, "default", read).policies()
    assert items[0] == {"name": "chat-a", "id": "id-chat-a", "phase": "ready",
                        "revision": LOADED["revision"], "activeVersion": 1}
    assert "timeout" in items[1]["error"]


def test_policies_endpoint_combines_both_sources(fake_client: FakeSandboxClient) -> None:
    fake_client.sandboxes = {"chat-a": []}
    manager = SandboxManager(fake_client, "default", lambda _name: LOADED)

    from tests.test_api import FakeSessions

    @asynccontextmanager
    async def load(_path: Path) -> AsyncIterator[Any]:
        yield FakeSessions()

    def build(*_args: Any) -> Any:
        return object()

    kube = FakeKube([a_policy("supervisors",
                              {"matchLabels": {"openshell.ai/boundary-role": "supervisor"}})])
    app = create_app(load=load, manager=lambda: manager, build=build, kube=lambda: kube)
    with TestClient(app) as client:
        body = client.get("/v1/policies").json()
    assert body["sandboxes"]["ok"] is True
    assert body["sandboxes"]["items"][0]["revision"]["version"] == 1
    assert body["networkPolicies"]["items"][0]["name"] == "supervisors"


def test_policies_for_every_supervisor_show_before_any_exists() -> None:
    kube = FakeKube([
        a_policy("supervisors", {"matchLabels": {"openshell.ai/boundary-role": "supervisor"}}),
        a_policy("pair", {"matchLabels": {"openshell.ai/boundary-pair": "uuid-9"}}),
    ])

    async def no_pods(resource: str, label_selector: str | None = None) -> list[dict[str, Any]]:
        return [] if resource == "pods" else kube.policies

    kube.list = no_pods  # type: ignore[method-assign]
    report = asyncio.run(supervisor_network_policies(kube))
    assert [(p["name"], p["supervisors"]) for p in report["items"]] == [("supervisors", [])]


def test_policies_endpoint_reports_a_broken_kube_client(fake_client: FakeSandboxClient) -> None:
    from tests.test_api import FakeSessions

    @asynccontextmanager
    async def load(_path: Path) -> AsyncIterator[Any]:
        yield FakeSessions()

    def broken() -> Any:
        raise FileNotFoundError("namespace")

    manager = SandboxManager(fake_client, "default", lambda _name: LOADED)
    app = create_app(load=load, manager=lambda: manager, build=lambda *_a: object(), kube=broken)
    with TestClient(app) as client:
        response = client.get("/v1/policies")
    assert response.status_code == 200
    assert response.json()["networkPolicies"]["available"] is False
