import { connection } from "next/server";
import { engine, unavailable } from "@/lib/logpulse/upload-engine";
import { failure, refuse, sameOrigin } from "@/lib/logpulse/upload-http";
import { listStored, store } from "@/lib/logpulse/upload-store";
import { MAX_BYTES, type Uploads } from "@/lib/logpulse/uploads";

const FORM_OVERHEAD = 1024 * 1024; // boundaries and part headers around the files

export async function GET(request: Request) {
  await connection();
  if (!sameOrigin(request)) return refuse("Cross-site requests are not allowed.", 403);
  const reason = unavailable();
  const body: Uploads = { available: reason === null, reason, uploads: await listStored() };
  return Response.json(body, { headers: { "Cache-Control": "no-store" } });
}

export async function POST(request: Request) {
  if (!sameOrigin(request)) return refuse("Cross-site requests are not allowed.", 403);
  const length = Number(request.headers.get("content-length"));
  if (!length) return refuse("The upload has no declared size.", 411);
  if (length > MAX_BYTES + FORM_OVERHEAD) {
    return refuse(`The files are larger than ${MAX_BYTES / 1024 / 1024} MB together.`, 413);
  }
  try {
    const reason = unavailable();
    if (reason) return refuse(reason, 503);
    const form = await request.formData().catch(() => null);
    if (!form) return refuse("The upload could not be read.", 400);
    const files = form.getAll("files").filter((part) => part instanceof File);
    const upload = await store(files, String(form.get("name") ?? ""));
    await engine(); // so a start problem is reported here, not halfway into a run
    return Response.json(upload);
  } catch (error) {
    return failure(error);
  }
}
