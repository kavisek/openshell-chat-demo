import { agentUrl, CHAT_ID } from "@/lib/agent";

// The chat's OpenShell sandbox: GET its phase, DELETE it when the chat is deleted.
async function proxy(method: "GET" | "DELETE", id: string): Promise<Response> {
  if (!CHAT_ID.test(id)) {
    return Response.json({ detail: "Invalid chat ID." }, { status: 400 });
  }
  try {
    const res = await fetch(`${agentUrl()}/v1/chats/${id}/sandbox`, { method, cache: "no-store" });
    if (res.status === 204) return new Response(null, { status: 204 });
    return Response.json(await res.json(), { status: res.status });
  } catch {
    return Response.json({ detail: "The chat agent is unreachable." }, { status: 502 });
  }
}

export async function GET(_request: Request, ctx: RouteContext<"/api/chats/[id]/sandbox">) {
  return proxy("GET", (await ctx.params).id);
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/chats/[id]/sandbox">) {
  return proxy("DELETE", (await ctx.params).id);
}
