import { agentUrl, CHAT_ID } from "@/lib/agent";

// One saved chat: GET it with its messages, PUT the whole chat to save it, or DELETE it.
async function proxy(method: "GET" | "PUT" | "DELETE", id: string, body?: string): Promise<Response> {
  if (!CHAT_ID.test(id)) {
    return Response.json({ detail: "Invalid chat ID." }, { status: 400 });
  }
  try {
    const res = await fetch(`${agentUrl()}/v1/chats/${id}`, {
      method,
      body,
      headers: body ? { "content-type": "application/json" } : undefined,
      cache: "no-store",
    });
    if (res.status === 204) return new Response(null, { status: 204 });
    return Response.json(await res.json(), { status: res.status });
  } catch {
    return Response.json({ detail: "The chat agent is unreachable." }, { status: 502 });
  }
}

export async function GET(_request: Request, ctx: RouteContext<"/api/chats/[id]">) {
  return proxy("GET", (await ctx.params).id);
}

export async function PUT(request: Request, ctx: RouteContext<"/api/chats/[id]">) {
  return proxy("PUT", (await ctx.params).id, await request.text());
}

export async function DELETE(_request: Request, ctx: RouteContext<"/api/chats/[id]">) {
  return proxy("DELETE", (await ctx.params).id);
}
