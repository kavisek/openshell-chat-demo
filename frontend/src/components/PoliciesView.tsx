"use client";

import { useCallback, useEffect, useState } from "react";

// The shapes GET /api/policies returns. Sandbox policies come from the OpenShell
// gateway (protobuf as JSON, in camelCase); NetworkPolicies come from Kubernetes.

type Endpoint = { host?: string; port?: number; ports?: number[]; access?: string; protocol?: string };
type NetworkRule = { name?: string; endpoints?: Endpoint[]; binaries?: { path?: string }[] };

type SandboxPolicy = {
  version?: number;
  filesystem?: { includeWorkdir?: boolean; readOnly?: string[]; readWrite?: string[] };
  landlock?: { compatibility?: string };
  process?: { runAsUser?: string; runAsGroup?: string };
  networkPolicies?: Record<string, NetworkRule>;
};

type SandboxItem = {
  name: string;
  id: string;
  phase: string;
  activeVersion?: number;
  error?: string;
  revision?: {
    version?: number;
    policyHash?: string;
    status?: string;
    loadError?: string;
    loadedTime?: string;
    policy?: SandboxPolicy;
  };
};

type Selector = {
  matchLabels?: Record<string, string>;
  matchExpressions?: { key: string; operator: string; values?: string[] }[];
};
type Peer = { podSelector?: Selector; namespaceSelector?: Selector; ipBlock?: { cidr: string; except?: string[] } };
type Port = { port?: number | string; protocol?: string; endPort?: number };
type K8sRule = { to?: Peer[]; from?: Peer[]; ports?: Port[] };

type NetworkPolicyItem = {
  name: string;
  owner: string;
  podSelector: Selector;
  policyTypes: string[];
  ingress: K8sRule[];
  egress: K8sRule[];
  supervisors: string[];
  allSupervisors: boolean;
};

type Report = {
  workspace?: string;
  sandboxes?: { ok: boolean; detail?: string; items: SandboxItem[] };
  networkPolicies?: {
    available: boolean;
    detail?: string;
    namespace?: string;
    supervisors?: { name: string; sandboxId: string }[];
    items?: NetworkPolicyItem[];
  };
  detail?: string;
};

const REFRESH_MS = 15000;

export function PoliciesView() {
  const [report, setReport] = useState<Report | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  // Sets state only after the request settles, so calling it from an effect is safe.
  const load = useCallback(async () => {
    try {
      const res = await fetch("/api/policies", { cache: "no-store" });
      const body = (await res.json()) as Report;
      if (!res.ok) throw new Error(body.detail ?? `HTTP ${res.status}`);
      setReport(body);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    const id = setInterval(() => void load(), REFRESH_MS);
    return () => {
      clearTimeout(first);
      clearInterval(id);
    };
  }, [load]);

  function refresh() {
    setLoading(true);
    void load().finally(() => setLoading(false));
  }

  const sandboxes = report?.sandboxes;
  const network = report?.networkPolicies;
  const supervisorFor = new Map((network?.supervisors ?? []).map((s) => [s.sandboxId, s.name]));

  return (
    <div className="policies">
      <header className="policies-head">
        <div>
          <h1>Supervisor policies</h1>
          <p className="muted">
            Each sandbox is paired with an OpenShell supervisor. The supervisor enforces the sandbox&apos;s policy: the
            files it can use, the user it runs as, and the hosts it can reach. Kubernetes NetworkPolicies limit the
            supervisor pod itself.
          </p>
        </div>
        <button className="btn" onClick={refresh} disabled={loading}>
          {loading ? "Refreshing..." : "Refresh"}
        </button>
      </header>

      {error && <div className="notice bad">Couldn&apos;t load policies: {error}</div>}

      <section>
        <h2>
          Sandbox policies{" "}
          <span className="muted small">
            {report?.workspace ? `workspace ${report.workspace}` : ""}
            {sandboxes ? ` · ${sandboxes.items.length} sandboxes` : ""}
          </span>
        </h2>
        {sandboxes && !sandboxes.ok && <div className="notice bad">{sandboxes.detail}</div>}
        {sandboxes?.ok && sandboxes.items.length === 0 && (
          <p className="muted">No sandboxes. A chat panel creates one on its first tool call.</p>
        )}
        <div className="policy-grid">
          {sandboxes?.items.map((s) => (
            <SandboxCard key={s.id} item={s} supervisor={supervisorFor.get(s.id)} />
          ))}
        </div>
      </section>

      <section>
        <h2>
          NetworkPolicies on supervisor pods{" "}
          <span className="muted small">{network?.namespace ? `namespace ${network.namespace}` : ""}</span>
        </h2>
        {network && !network.available && <div className="notice">{network.detail}</div>}
        {network?.available && (
          <div className="np-list">
            {(network.items ?? []).map((np) => (
              <NetworkPolicyCard key={np.name} item={np} total={network.supervisors?.length ?? 0} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

function SandboxCard({ item, supervisor }: { item: SandboxItem; supervisor?: string }) {
  const rev = item.revision;
  const policy = rev?.policy;
  const rules = Object.entries(policy?.networkPolicies ?? {});
  const loaded = rev?.status === "POLICY_STATUS_LOADED";
  return (
    <article className="policy-card">
      <header>
        <div>
          <h3>{item.name}</h3>
          <div className="muted small mono">{supervisor ?? `os-supervisor-${item.id}`}</div>
        </div>
        <span className="chip">
          <span className={item.phase === "ready" ? "dot ok" : "dot idle"} />
          {item.phase}
        </span>
      </header>
      {item.error && <div className="notice bad">{item.error}</div>}
      {rev && (
        <dl className="facts">
          <dt>Revision</dt>
          <dd>
            v{rev.version ?? "?"}{" "}
            <span className={loaded ? "health ok" : "health down"}>
              {(rev.status ?? "unknown").replace("POLICY_STATUS_", "").toLowerCase()}
            </span>
            {rev.policyHash && <span className="muted small mono"> {rev.policyHash.slice(0, 12)}</span>}
          </dd>
          {rev.loadError && (
            <>
              <dt>Load error</dt>
              <dd className="bad">{rev.loadError}</dd>
            </>
          )}
          <dt>Network</dt>
          <dd>
            {rules.length === 0 ? (
              <span className="health down">No network access</span>
            ) : (
              <ul className="rules">
                {rules.map(([key, rule]) => (
                  <li key={key}>
                    <span className="mono">{rule.name ?? key}</span>:{" "}
                    {(rule.endpoints ?? []).map((e) => `${e.host ?? "*"}:${e.port ?? e.ports?.join(",") ?? "*"}`).join(", ")}
                    {rule.binaries?.length ? (
                      <span className="muted"> by {rule.binaries.map((b) => b.path).join(", ")}</span>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </dd>
          <dt>Read-write</dt>
          <dd className="paths">{list(policy?.filesystem?.readWrite)}</dd>
          <dt>Read-only</dt>
          <dd className="paths">{list(policy?.filesystem?.readOnly)}</dd>
          <dt>Workdir</dt>
          <dd>{policy?.filesystem?.includeWorkdir ? "Included" : "Not included"}</dd>
          <dt>Landlock</dt>
          <dd>{policy?.landlock?.compatibility ?? "-"}</dd>
          <dt>Runs as</dt>
          <dd>
            {policy?.process?.runAsUser || policy?.process?.runAsGroup
              ? `${policy.process.runAsUser || "-"}:${policy.process.runAsGroup || "-"}`
              : "The image's default user"}
          </dd>
        </dl>
      )}
    </article>
  );
}

function NetworkPolicyCard({ item, total }: { item: NetworkPolicyItem; total: number }) {
  const types = item.policyTypes;
  const scope = item.allSupervisors
    ? `every supervisor (${total} now)`
    : item.supervisors.join(", ") || "no running supervisor";
  return (
    <article className="policy-card">
      <header>
        <div>
          <h3 className="mono">{item.name}</h3>
          <div className="muted small">
            {item.owner} · applies to {scope}
          </div>
        </div>
        <span className="muted small mono">{selectorText(item.podSelector)}</span>
      </header>
      <dl className="facts">
        {types.includes("Ingress") && (
          <>
            <dt>Ingress</dt>
            <dd>{rulesText(item.ingress, "from")}</dd>
          </>
        )}
        {types.includes("Egress") && (
          <>
            <dt>Egress</dt>
            <dd>{rulesText(item.egress, "to")}</dd>
          </>
        )}
      </dl>
    </article>
  );
}

function list(items?: string[]) {
  return items?.length ? items.map((p) => <code key={p}>{p}</code>) : <span className="muted">None</span>;
}

function selectorText(s?: Selector): string {
  const labels = Object.entries(s?.matchLabels ?? {}).map(([k, v]) => `${k}=${v}`);
  const exprs = (s?.matchExpressions ?? []).map((e) => `${e.key} ${e.operator} ${(e.values ?? []).join(",")}`.trim());
  const all = [...labels, ...exprs];
  return all.length ? all.join(", ") : "all pods";
}

function peerText(p: Peer): string {
  if (p.ipBlock) {
    const except = p.ipBlock.except?.length ? ` except ${p.ipBlock.except.join(", ")}` : "";
    return `${p.ipBlock.cidr}${except}`;
  }
  const parts = [];
  if (p.namespaceSelector) parts.push(`namespaces ${selectorText(p.namespaceSelector)}`);
  if (p.podSelector) parts.push(`pods ${selectorText(p.podSelector)}`);
  return parts.join(", ") || "anywhere";
}

function portsText(ports?: Port[]): string {
  if (!ports?.length) return "all ports";
  return ports.map((p) => `${p.port ?? "any"}${p.endPort ? `-${p.endPort}` : ""}/${p.protocol ?? "TCP"}`).join(", ");
}

function rulesText(rules: K8sRule[], dir: "to" | "from") {
  // A policy type with no rules denies all traffic in that direction.
  if (!rules.length) return <span className="health down">Denied</span>;
  return (
    <ul className="rules">
      {rules.map((r, i) => {
        const peers = r[dir];
        const who = peers?.length
          ? peers.map(peerText).join("; ")
          : dir === "to"
            ? "All destinations"
            : "All sources";
        const allowAll = !peers?.length && !r.ports?.length;
        return (
          <li key={i} className={allowAll ? "warn" : undefined}>
            {allowAll ? `Allowed: ${who.toLowerCase()}, all ports` : `${who} on ${portsText(r.ports)}`}
          </li>
        );
      })}
    </ul>
  );
}
