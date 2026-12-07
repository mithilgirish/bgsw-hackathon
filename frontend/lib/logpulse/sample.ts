/** Bundled sample payloads, so the page works while the backend is unavailable. */
import type { ResultPayload, Scenario } from "@/types/contracts";
import type { LogPulseApi } from "./api";

const SAMPLES = {
  disk_full: () => import("./samples/disk_full.json"),
  normal: () => import("./samples/normal.json"),
};

const SCENARIOS: Scenario[] = [
  {
    id: "disk_full",
    label: "Disk full",
    default_application_id: "application_1445182159119_0004",
    application_ids: ["application_1445182159119_0004"],
  },
  {
    id: "normal",
    label: "Normal operation",
    default_application_id: "application_1445182159119_0012",
    application_ids: ["application_1445182159119_0012"],
  },
];

let current: ResultPayload | null = null;

export const sampleApi: LogPulseApi = {
  mode: "sample",
  scenarios: async () => SCENARIOS,
  async run(request, onStatus, signal) {
    const load = SAMPLES[request.scenario_id as keyof typeof SAMPLES];
    if (!load) throw new Error("There is no sample for this scenario. Connect the backend to run it.");
    const result = structuredClone((await load()).default) as unknown as ResultPayload;
    signal.throwIfAborted();
    for (const timing of result.timings.agents) {
      onStatus({ ...timing, state: timing.status, message: null, at: result.created_at });
    }
    current = result;
    return result;
  },
  async chat() {
    const result = current;
    const evidence = result?.root_cause.evidence ?? [];
    return {
      answer: `Sample data cannot answer new questions. The stored summary for this run: ${result?.advisor_summary.text ?? "none"}`,
      citations: evidence.flatMap((id) => {
        const line = result?.evidence_events[id];
        return line ? [line] : [];
      }),
      provider_used: "sample",
      fallback_used: true,
      latency_ms: 0,
    };
  },
  async decide(recommendationId, request) {
    return {
      recommendation_id: recommendationId,
      decision: request.decision,
      note: "Sample data: the decision is not stored.",
    };
  },
};
