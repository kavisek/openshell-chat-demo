"""The Kubernetes NetworkPolicies that apply to OpenShell's supervisor pods.

The agent reads them with its in-cluster service account, which a Role allows to list
pods and NetworkPolicies in its own namespace. Outside a cluster there's no service
account, so the report says the NetworkPolicies are unavailable.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Protocol

import httpx

SERVICE_ACCOUNT = Path("/var/run/secrets/kubernetes.io/serviceaccount")
SUPERVISOR = "openshell.ai/boundary-role=supervisor"
# The labels the gateway gives every supervisor pod, apart from the per-sandbox ones
# (boundary-pair and sandbox-id). A policy that selects these applies to every supervisor,
# including ones not created yet.
EVERY_SUPERVISOR = {
    "openshell.ai/boundary-role": "supervisor",
    "openshell.ai/component": "supervisor",
    "openshell.ai/managed-by": "openshell",
}


class KubeAPI(Protocol):
    namespace: str

    async def list(self, resource: str, label_selector: str | None = None) -> list[dict[str, Any]]:
        """Lists a namespaced resource: "pods" or "networkpolicies"."""
        ...


class InClusterKube:
    """A minimal client for the Kubernetes API, with the pod's service account."""

    _PATHS = {"pods": "/api/v1", "networkpolicies": "/apis/networking.k8s.io/v1"}

    def __init__(self, root: Path = SERVICE_ACCOUNT) -> None:
        self._root = root
        self.namespace = (root / "namespace").read_text().strip()
        host = os.environ["KUBERNETES_SERVICE_HOST"]
        port = os.environ.get("KUBERNETES_SERVICE_PORT", "443")
        self._base = f"https://{host}:{port}"

    async def list(self, resource: str, label_selector: str | None = None) -> list[dict[str, Any]]:
        # The token is rotated on disk, so read it on every call.
        token = (self._root / "token").read_text().strip()
        url = f"{self._base}{self._PATHS[resource]}/namespaces/{self.namespace}/{resource}"
        params = {"labelSelector": label_selector} if label_selector else None
        async with httpx.AsyncClient(verify=str(self._root / "ca.crt"), timeout=5) as client:
            response = await client.get(url, params=params,
                                        headers={"authorization": f"Bearer {token}"})
            response.raise_for_status()
            items: list[dict[str, Any]] = response.json().get("items", [])
            return items


def in_cluster_kube() -> KubeAPI | None:
    """The in-cluster client, or None when the agent isn't running in a pod."""
    if not (SERVICE_ACCOUNT / "token").exists() or "KUBERNETES_SERVICE_HOST" not in os.environ:
        return None
    return InClusterKube(SERVICE_ACCOUNT)


def selects(selector: dict[str, Any], labels: dict[str, str]) -> bool:
    """Whether a label selector matches a pod's labels. An empty selector matches all."""
    for key, value in (selector.get("matchLabels") or {}).items():
        if labels.get(key) != value:
            return False
    for expr in selector.get("matchExpressions") or []:
        key, op, values = expr["key"], expr["operator"], expr.get("values") or []
        present = key in labels
        if op == "In" and labels.get(key) not in values:
            return False
        if op == "NotIn" and present and labels[key] in values:
            return False
        if op == "Exists" and not present:
            return False
        if op == "DoesNotExist" and present:
            return False
    return True


def owner(policy: dict[str, Any]) -> str:
    """Who creates and manages the NetworkPolicy."""
    meta = policy.get("metadata", {})
    labels = meta.get("labels") or {}
    if labels.get("openshell.ai/managed-by") == "openshell":
        return "OpenShell gateway"
    if labels.get("app.kubernetes.io/managed-by") == "Helm":
        return "OpenShell Helm chart"
    if "argocd.argoproj.io/tracking-id" in (meta.get("annotations") or {}):
        return "Argo CD (this repository)"
    return "Unknown"


async def supervisor_network_policies(kube: KubeAPI | None) -> dict[str, Any]:
    """The NetworkPolicies that select at least one supervisor pod, and which they select."""
    if kube is None:
        return {"available": False, "detail": "The agent isn't running in a cluster."}
    try:
        pods = await kube.list("pods", SUPERVISOR)
        policies = await kube.list("networkpolicies")
    except Exception as error:
        return {"available": False, "detail": f"Couldn't read the Kubernetes API: {error}"}

    supervisors = [
        {"name": p["metadata"]["name"],
         "sandboxId": p["metadata"].get("labels", {}).get("openshell.ai/sandbox-id", ""),
         "labels": p["metadata"].get("labels", {})}
        for p in pods
    ]
    items = []
    for policy in sorted(policies, key=lambda p: p["metadata"]["name"]):
        spec = policy.get("spec", {})
        selector = spec.get("podSelector", {})
        selected = [s["name"] for s in supervisors if selects(selector, s["labels"])]
        every = selects(selector, EVERY_SUPERVISOR)
        if not selected and not every:
            continue
        items.append({
            "name": policy["metadata"]["name"],
            "owner": owner(policy),
            "podSelector": spec.get("podSelector", {}),
            "policyTypes": spec.get("policyTypes", ["Ingress"]),
            "ingress": spec.get("ingress", []),
            "egress": spec.get("egress", []),
            "supervisors": selected,
            "allSupervisors": every,
        })
    return {
        "available": True,
        "namespace": kube.namespace,
        "supervisors": [{k: v for k, v in s.items() if k != "labels"} for s in supervisors],
        "items": items,
    }
