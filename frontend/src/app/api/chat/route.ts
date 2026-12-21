import { agentUrl } from "@/lib/agent";

// POST /api/chat  {"chat_id": "...", "messages": [...]}
// Proxies the agent's server-sent event stream to the browser as it arrives.
export async function POST(request: Request) {
  const body = await request.text();
  let upstream: Response;
  try {
    upstream = await fetch(`${agentUrl()}/v1/chat`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body,
      // Stopping the turn in the UI aborts this request, which ends the agent's stream.
      signal: request.signal,
    });
  } catch {
    return Response.json({ detail: "The chat agent is unreachable." }, { status: 502 });
  }
  return new Response(upstream.body, {
    status: upstream.status,
    headers: {
      "content-type": upstream.headers.get("content-type") ?? "application/json",
      // no-transform keeps the response uncompressed, so events aren't buffered.
      "cache-control": "no-cache, no-transform",
    },
  });
}
