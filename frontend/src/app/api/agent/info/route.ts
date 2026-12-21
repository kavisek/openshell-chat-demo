import { agentUrl } from "@/lib/agent";

// GET /api/agent/info -> the model, and whether Ollama and the OpenShell gateway are up.
export async function GET(request: Request) {
  void request.url; // read the request so the handler always runs at request time
  try {
    const res = await fetch(`${agentUrl()}/v1/info`, { cache: "no-store" });
    return Response.json(await res.json(), { status: res.status });
  } catch {
    return Response.json({ detail: "The chat agent is unreachable." }, { status: 502 });
  }
}
