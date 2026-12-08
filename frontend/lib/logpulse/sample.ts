/** Bundled sample payloads, so the page works while the backend is unavailable. */
import type { ResultPayload, Scenario } from "@/types/contracts";
import type { EvaluationReport } from "@/types/evaluation";
import type { LogPulseApi } from "./api";

type Loader = () => Promise<{ default: unknown }>;

/** Real backend outputs, one per case. The first application of a scenario is its default. */
const SAMPLES: { id: Scenario["id"]; label: string; applications: [string, Loader][] }[] = [
  {
    id: "disk_full",
    label: "Disk full",
    applications: [["application_1445182159119_0004", () => import("./samples/disk_full.json")]],
  },
  {
    id: "machine_down",
    label: "Machine down",
    applications: [
      ["application_1445087491445_0002", () => import("./samples/machine_down.json")],
      // A task goes silent: the watchdog warning and countdown to Hadoop's timeout.
      ["application_1445062781478_0013", () => import("./samples/silent_task.json")],
      // The backend could not classify this one: the "degraded" state.
      ["application_1445062781478_0020", () => import("./samples/unclassified.json")],
    ],
  },
  {
    id: "network_disconnection",
    label: "Network disconnection",
    applications: [
      ["application_1445175094696_0003", () => import("./samples/network_disconnection.json")],
    ],
  },
  {
    id: "normal",
    label: "Normal operation",
    applications: [["application_1445182159119_0012", () => import("./samples/normal.json")]],
  },
];

const SCENARIOS: Scenario[] = SAMPLES.map(({ id, label, applications }) => ({
  id,
  label,
  default_application_id: applications[0][0],
  application_ids: applications.map(([application]) => application),
}));

/** The stored run's own figures, so the loading screen shows them instead of blanks. */
function sampleFacts({ summary, predictions }: ResultPayload): Record<string, Record<string, number>> {
  return {
    ingestion: { "Log events": summary.total_events, Errors: summary.error_count, Warnings: summary.warn_count },
    anomaly: { "Anomalous windows": summary.anomaly_count },
    prediction: { "Targets at risk": predictions.length },
  };
}

let current: ResultPayload | null = null;

export const sampleApi: LogPulseApi = {
  mode: "sample",
  status: async () => "ready",
  scenarios: async () => SCENARIOS,
  async run(request, onStatus, signal) {
    const applications = SAMPLES.find((s) => s.id === request.scenario_id)?.applications;
    const wanted = request.application_id ?? applications?.[0][0];
    const load = applications?.find(([application]) => application === wanted)?.[1];
    if (!load) throw new Error("There is no sample for this case. Connect the backend to run it.");
    const result = structuredClone((await load()).default) as unknown as ResultPayload;
    signal.throwIfAborted();
    for (const timing of result.timings.agents) {
      const facts = sampleFacts(result)[timing.agent] ?? {};
      onStatus({ ...timing, state: timing.status, message: null, at: result.created_at, step: null, done: null, total: null, facts });
    }
    current = result;
    return { result, savedAt: null };
  },
  async open() {
    throw new Error("Live alerts need the live backend.");
  },
  async live() {}, // sample data has no live jobs
  async detectLive() {
    throw new Error("Live detection needs the live backend.");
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
  async evaluation() {
    return (await import("./samples/evaluation_report.json")).default as unknown as EvaluationReport;
  },
  async decide(recommendationId, request) {
    return {
      recommendation_id: recommendationId,
      decision: request.decision,
      note: "Sample data: the decision is not stored.",
    };
  },
};
