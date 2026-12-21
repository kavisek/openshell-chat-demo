import { agentUrl } from "@/lib/agent";

// GET /api/policies: what each OpenShell supervisor enforces. Each sandbox's policy,
// from the gateway, and the Kubernetes NetworkPolicies on the supervisor pods.
export async function GET() {
  try {
    const res = await fetch(`${agentUrl()}/v1/policies`, { cache: "no-store" });
    return Response.json(await res.json(), { status: res.status });
  } catch {
    return Response.json({ detail: "The chat agent is unreachable." }, { status: 502 });
  }
}
