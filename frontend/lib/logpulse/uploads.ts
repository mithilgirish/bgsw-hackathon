/** Uploaded logs, as the browser sees them. The server half is upload-store.ts and upload-engine.ts. */

export const MAX_FILES = 200;
export const MAX_BYTES = 50 * 1024 * 1024;

export interface Upload {
  /** Used as the run's `application_id`. */
  id: string;
  name: string;
  createdAt: string;
  files: number;
  events: number;
  bytes: number;
  /** Files left out because they hold no Hadoop log lines. */
  skipped: string[];
}

export interface Uploads {
  available: boolean;
  /** Why uploading cannot work here, when it cannot. */
  reason: string | null;
  uploads: Upload[];
}

export const isUpload = (applicationId: string | null) => applicationId?.startsWith("upload_") ?? false;

async function answer<T>(request: Promise<Response>): Promise<T> {
  let response: Response;
  try {
    response = await request;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new Error("The frontend server did not respond.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok || body === null) {
    throw new Error(body?.detail ?? `The upload failed (${response.status}).`);
  }
  return body as T;
}

export const listUploads = (signal?: AbortSignal) =>
  answer<Uploads>(fetch("/upload-api/uploads", { signal, cache: "no-store" }));

/** Store the files and start the analysis engine. Analysing them is an ordinary run afterwards. */
export function sendUpload(files: File[], name: string, signal?: AbortSignal) {
  const form = new FormData();
  form.set("name", name);
  for (const file of files) form.append("files", file, file.name);
  return answer<Upload>(fetch("/upload-api/uploads", { method: "POST", body: form, signal }));
}
