"use client";

import { useState } from "react";
import type { AgentTiming, Recommendation, ResultPayload } from "@/types/contracts";
import { clock, count, day, humanize, milliseconds, percent, timeToFailure, warningLead } from "./format";
import type { AgentStates } from "./useRun";
import { Evidence, Icon, RiskBadge } from "./ui";

export type OpenEvidence = (ids: string[], title: string) => void;
export type Decide = (id: string, decision: "approved" | "dismissed") => Promise<void>;

/** What is wrong, how long is left, and what to do next. */
export function Verdict({
  result,
  onEvidence,
  onDecide,
}: {
  result: ResultPayload;
  onEvidence: OpenEvidence;
  onDecide: Decide;
}) {
  const { summary, root_cause, predictions, recommendations, advisor_summary } = result;
  const healthy = summary.health === "healthy";
  const incomplete = summary.health === "unknown"; // a step failed: neither healthy nor an incident
  const top = predictions[0];
  // The top-ranked prediction may lack a forecast while another target has one.
  const forecast = predictions.find((p) => p.ttf_seconds !== null && p.risk_level === "High") ?? top;
  // Highest risk and suspected origin can be different machines; name both.
  const atRisk = summary.highest_risk_node ?? root_cause.suspect_node;
  const origin = root_cause.suspect_node !== atRisk ? root_cause.suspect_node : null;
  const next = recommendations[0];

  return (
    <section className="ct-verdict" aria-label="Current assessment">
      <div className="ct-verdict-main">
        <p className="ct-verdict-state">
          <span className={`ct-dot ct-dot-${summary.health}`} />
          {humanize(summary.health)}
          {top && !healthy && <RiskBadge risk={top.risk_level} />}
        </p>
        <h1>
          {healthy
            ? "No incident detected"
            : incomplete
              ? "Analysis incomplete"
              : `${humanize(summary.predicted_failure_type)}${atRisk ? ` on node ${atRisk}` : ""}`}
        </h1>
        <p className="ct-verdict-text">{advisor_summary.text}</p>
        {top?.first_warning_at && (
          <p className="ct-verdict-meta">
            First warning at {clock(top.first_warning_at)}
            {top.lead_seconds !== null && ` (${warningLead(top.lead_seconds)})`}
            {" · "}
            <Evidence ids={top.warning_evidence} onOpen={onEvidence} label="Lines logged by the first warning" />
            {" · "}Failure type is diagnosed from the complete log
          </p>
        )}
        <p className="ct-verdict-meta">
          Written by {advisor_summary.provider_used}
          {advisor_summary.fallback_used && " (fallback)"}
          {!healthy && !incomplete && (
            <>
              {origin && ` · Suspected origin: node ${origin}`}
              {root_cause.confidence > 0 && ` · Root-cause confidence ${percent(root_cause.confidence)}`}
              {" · "}
              <Evidence ids={root_cause.evidence} onOpen={onEvidence} label="Root cause evidence" />
            </>
          )}
        </p>
      </div>

      <div className="ct-verdict-side">
        {!healthy && forecast && (
          <div className="ct-ttf">
            <h2>Time to failure</h2>
            <p className="ct-ttf-value">{timeToFailure(forecast.ttf_seconds, forecast.ttf_status).value}</p>
            <p>
              {timeToFailure(forecast.ttf_seconds, forecast.ttf_status).reason} · for {forecast.target}
              {forecast.ttf_status === "task_timeout" &&
                forecast.first_warning_at &&
                `, counted from ${clock(forecast.first_warning_at)}`}
              {forecast.ttf_status === "forecast" && ` · ${percent(forecast.ttf_confidence)} confidence`}
            </p>
          </div>
        )}
        {next ? (
          <div className="ct-next">
            <h2>Next action</h2>
            <p className="ct-next-title">{next.title}</p>
            <p>{next.action}</p>
            <DecisionButtons recommendation={next} onDecide={onDecide} />
          </div>
        ) : (
          <div className="ct-next">
            <h2>Next action</h2>
            <p>Nothing to do. No recommendation was raised for this run.</p>
          </div>
        )}
      </div>
    </section>
  );
}

export function DecisionButtons({
  recommendation,
  onDecide,
}: {
  recommendation: Recommendation;
  onDecide: Decide;
}) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  if (recommendation.decision !== "pending") {
    return (
      <p className="ct-decided" role="status">
        <Icon name={recommendation.decision === "approved" ? "low" : "close"} size={14} />
        {humanize(recommendation.decision)}. Recorded only: LogPulse never runs actions.
      </p>
    );
  }

  const decide = async (decision: "approved" | "dismissed") => {
    setBusy(true);
    setFailed(null);
    try {
      await onDecide(recommendation.id, decision);
    } catch (error) {
      setFailed(error instanceof Error ? error.message : "The decision was not saved.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className="ct-actions">
        <button type="button" className="ct-button" disabled={busy} onClick={() => decide("approved")}>
          Approve
        </button>
        <button type="button" className="ct-button-quiet" disabled={busy} onClick={() => decide("dismissed")}>
          Dismiss
        </button>
      </div>
      {failed && <p className="ct-inline-error" role="alert">{failed}</p>}
    </>
  );
}

export function Facts({ result }: { result: ResultPayload }) {
  const { summary } = result;
  const facts = [
    ["Log events", count(summary.total_events)],
    ["Errors", count(summary.error_count)],
    ["Warnings", count(summary.warn_count)],
    ["Anomalies", count(summary.anomaly_count)],
    ["Containers", count(summary.containers)],
    ["Nodes", count(summary.nodes.length)],
    [
      "Time range",
      summary.time_start && summary.time_end
        ? `${day(summary.time_start)}, ${clock(summary.time_start)} to ${clock(summary.time_end)}`
        : "Unknown",
    ],
  ];
  return (
    <dl className="ct-facts">
      {facts.map(([label, value]) => (
        <div key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const AGENT_LABELS: Record<AgentTiming["agent"], string> = {
  ingestion: "Ingestion",
  anomaly: "Anomaly",
  correlation: "Correlation",
  metrics: "Metrics",
  prediction: "Prediction",
  advisor: "Advisor",
};
const STAGES: AgentTiming["agent"][][] = [
  ["ingestion"],
  ["anomaly", "correlation", "metrics"],
  ["prediction"],
  ["advisor"],
];

export function Pipeline({
  agents,
  result,
}: {
  agents: AgentStates;
  result: ResultPayload | null;
}) {
  const timings = new Map(result?.timings.agents.map((t) => [t.agent, t]));
  const speedup = result?.timings.speedup_x;
  return (
    <div className="ct-pipeline">
      <ol aria-label="Agent pipeline">
        {STAGES.map((stage, index) => (
          <li key={stage[0]}>
            {index > 0 && <Icon name="arrow" />}
            <ul>
              {stage.map((agent) => {
                const live = agents[agent];
                const timing = timings.get(agent);
                const state = live?.state ?? timing?.status ?? "queued";
                const ms = live?.duration_ms ?? timing?.duration_ms;
                return (
                  <li key={agent} className={`ct-agent ct-agent-${state}`}>
                    <span className="ct-agent-dot" aria-hidden="true" />
                    {AGENT_LABELS[agent]}
                    <span className="ct-agent-time">
                      {state === "completed" && ms != null ? milliseconds(ms) : humanize(state)}
                    </span>
                  </li>
                );
              })}
            </ul>
          </li>
        ))}
      </ol>
      {result && (
        <p className="ct-muted">
          Finished in {milliseconds(result.timings.wall_ms)}
          {speedup != null && `. Parallel run measured ${speedup.toFixed(2)}× the speed of sequential`}
        </p>
      )}
    </div>
  );
}
