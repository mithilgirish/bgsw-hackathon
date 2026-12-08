/** Forwards the run, progress, result and chat requests of uploaded logs to their analysis engine. */
import { engine } from "@/lib/logpulse/upload-engine";
import { failure, refuse, sameOrigin } from "@/lib/logpulse/upload-http";

const ROUTES = new Set(["health", "run", "status", "results", "chat", "recommendations"]);
const SENT = ["accept", "content-type", "if-none-match"];
const RETURNED = ["cache-control", "content-type", "etag", "x-accel-buffering"];

function pick(from: Headers, names: string[]) {
  const headers = new Headers();
  for (const name of names) {
    const value = from.get(name);
    if (value !== null) headers.set(name, value);
  }
  return headers;
}

async function forward(request: Request, context: RouteContext<"/upload-api/api/[...path]">) {
  if (!sameOrigin(request)) return refuse("Cross-site requests are not allowed.", 403);
  const { path } = await context.params;
  if (!ROUTES.has(path[0]) || !path.every((part) => /^[\w-][\w.:-]*$/.test(part))) return refuse("Not found", 404);
  try {
    const target = `${await engine()}/api/${path.map(encodeURIComponent).join("/")}${new URL(request.url).search}`;
    const response = await fetch(target, {
      method: request.method,
      headers: pick(request.headers, SENT),
      body: request.method === "POST" ? await request.text() : undefined,
      signal: request.signal, // closing the page ends a progress stream
      cache: "no-store",
    });
    // The body is passed on as it arrives, which is what keeps progress live.
    return new Response(response.body, { status: response.status, headers: pick(response.headers, RETURNED) });
  } catch (error) {
    if (request.signal.aborted) return new Response(null, { status: 499 });
    return failure(error);
  }
}

export const GET = forward;
export const POST = forward;
