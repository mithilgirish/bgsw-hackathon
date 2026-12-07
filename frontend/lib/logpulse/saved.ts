/**
 * Analyses this browser already holds, in IndexedDB: an unchanged result is not downloaded again, and the
 * last one for each selection can still be read when the backend is off.
 *
 * Every function fails soft. Without storage (private window, full disk) the page just downloads each time.
 */
import type { ResultPayload, RunRequest, Scenario } from "@/types/contracts";

export interface Saved {
  runId: string;
  result: ResultPayload;
  /** The server's version tag for `result`; empty once the browser's copy was edited. */
  etag: string;
  savedAt: number;
}

const NAME = "logpulse";
const VERSION = 1;
const KEEP = 30; // a result can approach 1 MB

type StoreName = "results" | "selections" | "lists";

let opening: Promise<IDBDatabase> | null = null;

function database(): Promise<IDBDatabase> {
  opening ??= new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(NAME, VERSION);
    request.onupgradeneeded = () => {
      request.result.createObjectStore("results", { keyPath: "runId" }).createIndex("savedAt", "savedAt");
      request.result.createObjectStore("selections");
      request.result.createObjectStore("lists");
    };
    request.onsuccess = () => {
      // Another tab upgrading or clearing the database must not be blocked by this connection.
      request.result.onversionchange = () => {
        request.result.close();
        opening = null;
      };
      resolve(request.result);
    };
    request.onerror = () => reject(request.error);
  }).catch((error) => {
    opening = null;
    throw error;
  });
  return opening;
}

/** Run one transaction; `fallback` when storage cannot be used. */
async function transact<T>(
  names: StoreName[],
  mode: IDBTransactionMode,
  work: (transaction: IDBTransaction) => IDBRequest<T> | void,
  fallback: T,
): Promise<T> {
  try {
    const transaction = (await database()).transaction(names, mode);
    return await new Promise<T>((resolve, reject) => {
      const request = work(transaction);
      transaction.oncomplete = () => resolve(request?.result ?? fallback);
      transaction.onerror = transaction.onabort = () => reject(transaction.error);
    });
  } catch {
    return fallback;
  }
}

const selection = (request: RunRequest, application: string | null, mode = request.execution_mode) =>
  `${request.scenario_id}|${application ?? ""}|${mode}`;

export const savedResult = (runId: string) =>
  transact<Saved | null>(["results"], "readonly", (t) => t.objectStore("results").get(runId), null);

/** Keep a result, remember which selection it answered, and drop the oldest beyond the limit. */
export function keep(request: RunRequest, result: ResultPayload, etag: string) {
  const entry: Saved = { runId: result.run_id, result, etag, savedAt: Date.now() };
  return transact(
    ["results", "selections"],
    "readwrite",
    (t) => {
      const results = t.objectStore("results");
      results.put(entry);
      // Both ways of asking for it: by name, and as the scenario's default.
      for (const application of new Set([request.application_id, result.application_id])) {
        t.objectStore("selections").put(result.run_id, selection(request, application));
      }
      const count = results.count();
      count.onsuccess = () => {
        let excess = count.result - KEEP;
        if (excess <= 0) return;
        results.index("savedAt").openKeyCursor().onsuccess = (event) => {
          const cursor = (event.target as IDBRequest<IDBCursor | null>).result;
          if (!cursor || excess-- <= 0) return;
          results.delete(cursor.primaryKey);
          cursor.continue();
        };
      };
    },
    undefined,
  );
}

/** The last result seen for this selection, in this execution mode or else any other: the findings match. */
export async function lastFor(request: RunRequest): Promise<Saved | null> {
  for (const mode of [request.execution_mode, "parallel", "sequential", "benchmark"] as const) {
    const key = selection(request, request.application_id, mode);
    const runId = await transact<string | null>(["selections"], "readonly", (t) => t.objectStore("selections").get(key), null);
    const entry = runId ? await savedResult(runId) : null;
    if (entry) return entry;
  }
  return null;
}

/** Reflect a decision in the saved copy, and drop its tag so the next visit asks the server again. */
export async function keepDecision(runId: string, recommendationId: string, decision: "approved" | "dismissed") {
  const entry = await savedResult(runId);
  if (!entry) return;
  const recommendations = entry.result.recommendations.map((r) => (r.id === recommendationId ? { ...r, decision } : r));
  const next: Saved = { ...entry, etag: "", result: { ...entry.result, recommendations } };
  await transact(["results"], "readwrite", (t) => void t.objectStore("results").put(next), undefined);
}

export const keepScenarios = (list: Scenario[]) =>
  transact(["lists"], "readwrite", (t) => void t.objectStore("lists").put(list, "scenarios"), undefined);

export const savedScenarios = () =>
  transact<Scenario[] | null>(["lists"], "readonly", (t) => t.objectStore("lists").get("scenarios"), null);
