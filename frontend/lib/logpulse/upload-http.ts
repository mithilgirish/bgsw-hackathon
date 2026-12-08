/** Shared by the /upload-api route handlers. Server only. */
import "server-only";
import { UploadError } from "./upload-store";

export const refuse = (detail: string, status: number) => Response.json({ detail }, { status });

/** Another website must not be able to post files to, or read through, this local server. */
export function sameOrigin(request: Request) {
  const site = request.headers.get("sec-fetch-site");
  if (site) return site === "same-origin" || site === "none";
  const origin = request.headers.get("origin");
  return !origin || URL.parse(origin)?.host === request.headers.get("host");
}

export function failure(error: unknown) {
  if (error instanceof UploadError) return refuse(error.message, error.status);
  console.error(error);
  return refuse("The upload server hit an error. Its log has the details.", 500);
}
