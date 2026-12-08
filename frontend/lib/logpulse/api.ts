/**
 * The only place the UI talks to the backend.
 *
 * default                      -> live backend, through this server's /api proxy (see next.config.ts)
 * NEXT_PUBLIC_API_URL=<url>    -> live backend, called directly (the backend must allow this origin in CORS)
 * NEXT_PUBLIC_USE_MOCKS=true   -> bundled sample data, no backend needed
 *
 * Uploaded logs are analysed by a second backend behind /upload-api (see upload-engine.ts), so ask
 * `apiFor(application_id)` for anything about one run.
 */
import type {
  ChatRequest,
  ChatResponse,
  DecisionRequest,
  DecisionResponse,
  Health,
  LiveStatus,
  ResultPayload,
  RunRequest,
  RunResponse,
  Scenario,
  StatusEvent,
  StatusResponse,
} from "@/types/contracts";
import type { EvaluationReport } from "@/types/evaluation";
import { sampleApi } from "./sample";
import { keep, keepDecision, keepScenarios, lastFor, savedResult, savedScenarios } from "./saved";
import { isUpload } from "./uploads";

export type BackendStatus = "ready" | "no_data" | "offline";

export interface Analysis {
  result: ResultPayload;
  /** Set when the backend could not be reached and this is the browser's saved copy, from then. */
  savedAt: number | null;
}

export interface LogPulseApi {
  mode: "live" | "sample";
  status(signal?: AbortSignal): Promise<BackendStatus>;
  scenarios(signal?: AbortSignal): Promise<Scenario[]>;
  run(
    request: RunRequest,
    onStatus: (event: StatusEvent) => void,
    signal: AbortSignal,
  ): Promise<Analysis>;
  /** An analysis that already exists, such as one a live alert started: its progress, then its result. */
  open(
    runId: string,
    request: RunRequest,
    onStatus: (event: StatusEvent) => void,
    signal: AbortSignal,
  ): Promise<Analysis>;
  /** Live jobs from Hadoop nodes and their alerts, whenever they change, until `signal` aborts. */
  live(onStatus: (status: LiveStatus) => void, signal: AbortSignal): Promise<void>;
  /** Pause or resume the live check. Nodes keep sending while it is paused. */
  detectLive(enabled: boolean): Promise<LiveStatus>;
  chat(request: ChatRequest, signal?: AbortSignal): Promise<ChatResponse>;
  decide(recommendationId: string, request: DecisionRequest): Promise<DecisionResponse>;
  evaluation(signal?: AbortSignal): Promise<EvaluationReport>;
}

const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/$/, "");
const USE_SAMPLE = process.env.NEXT_PUBLIC_USE_MOCKS === "true";
const UNREACHABLE =
  "The backend did not respond. Start it with `uv run uvicorn app.main:app --port 8000`, then try again.";

const REQUEST_TIMEOUT_MS = 20_000;
const CHAT_TIMEOUT_MS = 60_000;
const RUN_TIMEOUT_MS = 180_000;
const POLL_MS = 700;
const LIVE_POLL_MS = 5_000;

export class ApiError extends Error {}
/** Nothing answered, so a saved copy may stand in. */
class Unreachable extends ApiError {}

/** One backend: where it is, how long it may take to answer, and what to say when it does not. */
interface Backend {
  root: string;
  timeout: number;
  unreachable: string;
}

const MAIN: Backend = { root: `${API_URL}/api`, timeout: REQUEST_TIMEOUT_MS, unreachable: UNREACHABLE };
const UPLOADS: Backend = {
  root: "/upload-api/api",
  timeout: 130_000, // the first request after a restart waits for the engine to load its models
  unreachable: "The frontend server did not respond, so the uploaded logs cannot be analysed.",
};

async function read<T>(response: Response, unreachable: string) {
  const body = await response.json().catch(() => null);
  // The proxy answers with a plain-text 5xx when nothing is listening behind it.
  if (!response.ok && response.status >= 500 && body === null) throw new Unreachable(unreachable);
  if (!response.ok) {
    // FastAPI sends `detail` as a string, or a list for validation errors.
    const detail = Array.isArray(body?.detail) ? body.detail[0]?.msg : body?.detail;
    throw new ApiError(detail ?? body?.error?.message ?? `Request failed (${response.status})`);
  }
  if (body === null) {
    throw new ApiError("The server did not return JSON. Check that NEXT_PUBLIC_API_URL points at the backend.");
  }
  return body as T;
}

const post = (body: unknown, signal?: AbortSignal): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
  signal,
});

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** `send` and `call` bound to one backend. */
function client(backend: Backend) {
  const send = async (path: string, init: RequestInit = {}, timeout = backend.timeout) => {
    const signals = [AbortSignal.timeout(timeout)];
    if (init.signal) signals.push(init.signal);
    try {
      return await fetch(`${backend.root}${path}`, { ...init, signal: AbortSignal.any(signals) });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      throw new Unreachable(backend.unreachable);
    }
  };
  const call = async <T>(path: string, init?: RequestInit, timeout?: number) =>
    read<T>(await send(path, init, timeout), backend.unreachable);
  return { ...backend, send, call };
}

type Client = ReturnType<typeof client>;

async function poll({ call }: Client, runId: string, onStatus: (e: StatusEvent) => void, signal: AbortSignal) {
  const deadline = performance.now() + RUN_TIMEOUT_MS;
  while (performance.now() < deadline) {
    const status = await call<StatusResponse>(`/status/${runId}`, { signal });
    status.events.forEach(onStatus);
    if (status.state !== "running") return;
    await sleep(POLL_MS);
  }
  throw new ApiError("The analysis took too long. Try running it again.");
}

/** Live agent progress over SSE, falling back to polling if the stream drops. */
function follow(server: Client, runId: string, onStatus: (e: StatusEvent) => void, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    if (signal.aborted) return reject(signal.reason);
    const source = new EventSource(`${server.root}/status/${runId}?stream=true`);
    const finish = (next: () => void) => {
      clearTimeout(timer);
      signal.removeEventListener("abort", abort);
      source.close();
      next();
    };
    const abort = () => finish(() => reject(signal.reason));
    const fallBack = () => finish(() => poll(server, runId, onStatus, signal).then(resolve, reject));
    const timer = setTimeout(fallBack, RUN_TIMEOUT_MS);
    signal.addEventListener("abort", abort);
    source.addEventListener("agent", (event) => onStatus(JSON.parse(event.data)));
    source.addEventListener("done", () => finish(resolve));
    source.onerror = fallBack;
  });
}

/** Live status over SSE; if the stream drops, poll until it can be opened again. */
async function watchLive(server: Client, onStatus: (status: LiveStatus) => void, signal: AbortSignal) {
  while (!signal.aborted) {
    await new Promise<void>((resolve) => {
      const source = new EventSource(`${server.root}/live/stream`);
      const close = () => {
        source.close();
        signal.removeEventListener("abort", close);
        resolve();
      };
      signal.addEventListener("abort", close);
      source.addEventListener("status", (event) => onStatus(JSON.parse(event.data)));
      source.onerror = close;
    });
    if (signal.aborted) return;
    try {
      onStatus(await server.call<LiveStatus>("/live/status", { signal }));
    } catch {
      // backend away: keep trying
    }
    await sleep(LIVE_POLL_MS);
  }
}

/** The result of a run. The server answers "unchanged" for one this browser already holds. */
async function fetchResult(server: Client, request: RunRequest, runId: string, signal: AbortSignal) {
  const saved = await savedResult(runId);
  const response = await server.send(`/results/${runId}`, {
    signal,
    cache: "no-store", // this module does the caching
    headers: saved?.etag ? { "If-None-Match": saved.etag } : undefined,
  });
  const unchanged = response.status === 304 && saved;
  const result = assertResult(unchanged ? saved.result : await read<ResultPayload>(response, server.unreachable));
  void keep(request, result, unchanged ? saved.etag : (response.headers.get("ETag") ?? ""));
  return result;
}

/** Fail loudly if the backend drifts from the contract, instead of crashing mid-render. */
function assertResult(value: ResultPayload): ResultPayload {
  const lists = [
    value?.summary?.nodes,
    value?.summary?.services,
    value?.timings?.agents,
    value?.metrics_series?.points,
    value?.metrics_series?.top_components,
    value?.metrics_series?.node_health,
    value?.metrics_series?.service_health,
    value?.evidence_graph?.nodes,
    value?.evidence_graph?.edges,
    value?.root_cause?.evidence,
    value?.anomalies,
    value?.timeline,
    value?.predictions,
    value?.recommendations,
    value?.errors,
  ];
  const objects = [value?.classifier, value?.advisor_summary, value?.evidence_events];
  if (!lists.every(Array.isArray) || !objects.every((o) => o && typeof o === "object")) {
    throw new ApiError(
      "The backend response does not match contracts/api.ts. Run `npm run sync:contracts` and check the backend version.",
    );
  }
  return value;
}

function assertReport(value: EvaluationReport): EvaluationReport {
  const ok =
    value?.dataset &&
    value.classifier &&
    value.ttf &&
    value.runtime &&
    value.early_warning?.fpr_normal_runs &&
    Array.isArray(value.early_warning.by_scenario) &&
    Array.isArray(value.early_warning.runs) &&
    Array.isArray(value.caveats);
  if (!ok) {
    throw new ApiError(
      "The evaluation report does not match contracts/evaluation_report.ts. Regenerate it with `python -m app.ml.evaluate_all`.",
    );
  }
  return value;
}

function liveApi(backend: Backend): LogPulseApi {
  const server = client(backend);
  const { call } = server;
  return {
    mode: "live",
    async status(signal) {
      try {
        const health = await call<Health>("/health", { signal }, 5_000);
        return health.data_available ? "ready" : "no_data";
      } catch {
        return "offline";
      }
    },
    async scenarios(signal) {
      try {
        const list = await call<Scenario[]>("/scenarios", { signal });
        if (!Array.isArray(list)) throw new ApiError("The backend did not return a list of scenarios.");
        void keepScenarios(list);
        return list;
      } catch (error) {
        const saved = error instanceof Unreachable ? await savedScenarios() : null;
        if (saved?.length) return saved;
        throw error;
      }
    },
    async run(request, onStatus, signal) {
      try {
        const started = await call<RunResponse>("/run", post(request, signal));
        if (started.state === "running") await follow(server, started.run_id, onStatus, signal);
        // A reused run needs no status: its result says how long each agent took.
        else if (!started.cached) (await call<StatusResponse>(`/status/${started.run_id}`, { signal })).events.forEach(onStatus);
        return { result: await fetchResult(server, request, started.run_id, signal), savedAt: null };
      } catch (error) {
        // "Run analysis" asks for a new run, so a saved copy would be the wrong answer to it.
        if (!(error instanceof Unreachable) || !request.use_cache) throw error;
        const saved = await lastFor(request);
        if (!saved) throw error;
        return { result: assertResult(saved.result), savedAt: saved.savedAt };
      }
    },
    async open(runId, request, onStatus, signal) {
      const status = await call<StatusResponse>(`/status/${runId}`, { signal });
      if (status.state === "running") await follow(server, runId, onStatus, signal);
      else status.events.forEach(onStatus);
      return { result: await fetchResult(server, request, runId, signal), savedAt: null };
    },
    live: (onStatus, signal) => watchLive(server, onStatus, signal),
    detectLive: (enabled) => call<LiveStatus>("/live/detection", post({ enabled })),
    chat: (request, signal) => call<ChatResponse>("/chat", post(request, signal), CHAT_TIMEOUT_MS),
    decide: async (id, request) => {
      const answer = await call<DecisionResponse>(`/recommendations/${encodeURIComponent(id)}/decision`, post(request));
      void keepDecision(request.run_id, id, request.decision);
      return answer;
    },
    evaluation: async (signal) => assertReport(await call<EvaluationReport>("/evaluation", { signal })),
  };
}

export const api: LogPulseApi = USE_SAMPLE ? sampleApi : liveApi(MAIN);
const uploadApi: LogPulseApi = USE_SAMPLE ? sampleApi : liveApi(UPLOADS);

/** The backend that holds this application's runs. */
export const apiFor = (applicationId: string | null) => (isUpload(applicationId) ? uploadApi : api);
