import { agentMediaUrl } from "@/lib/agent-api";

export async function GET(_request: Request, { params }: { params: Promise<{ name: string }> }) {
  const { name } = await params;
  if (!/^[a-f0-9]{32}\.(?:png|jpe?g|webp)$/i.test(name)) {
    return new Response(null, { status: 404 });
  }
  try {
    const upstream = await fetch(agentMediaUrl(name, process.env.API_BASE_URL),
      { cache: "no-store", redirect: "error" });
    if (!upstream.ok) return new Response(null, { status: upstream.status });
    return new Response(upstream.body, {
      headers: {
        "Content-Type": upstream.headers.get("Content-Type") ?? "application/octet-stream",
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
      },
    });
  } catch {
    return new Response(null, { status: 502 });
  }
}
