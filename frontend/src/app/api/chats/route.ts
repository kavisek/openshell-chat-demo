import { agentUrl } from "@/lib/agent";

// GET /api/chats?limit=50&offset=0: the saved chats, newest first, without messages.
// Returns 503 when the agent has no database, and the app then keeps chats in the browser.
export async function GET(request: Request) {
  const params = new URL(request.url).searchParams;
  const query = new URLSearchParams();
  for (const key of ["limit", "offset"]) {
    const value = params.get(key);
    if (value && /^\d{1,4}$/.test(value)) query.set(key, value);
  }
  try {
    const res = await fetch(`${agentUrl()}/v1/chats?${query}`, { cache: "no-store" });
    return Response.json(await res.json(), { status: res.status });
  } catch {
    return Response.json({ detail: "The chat agent is unreachable." }, { status: 502 });
  }
}
