"use client";

import { useState } from "react";
import type { HealthRow, ResultPayload } from "@/types/contracts";
import { clock, count, humanize, percent, timeToFailure, warningLead, warningSource } from "./format";
import { DecisionButtons, type Decide, type OpenEvidence } from "./Overview";
import { Evidence, RiskBadge, Section } from "./ui";

const PREVIEW = 6;

export function Predictions({ result, onEvidence }: { result: ResultPayload; onEvidence: OpenEvidence }) {
  if (!result.predictions.length) {
    return (
      <Section title="Predictions">
        <p className="ct-empty">No target reached a risk worth reporting in this run.</p>
      </Section>
    );
  }
  return (
    <Section
      title="Predictions"
      note="Failure type, risk and evidence are judged from the complete log; the early warning shows what had been logged at the time. Scores marked heuristic are not probabilities."
    >
      <div className="ct-scroll">
        <table className="ct-table-wide">
          <thead>
            <tr>
              <th>Target</th><th>Likely failure</th><th>Risk</th><th>Score</th>
              <th>Time to failure</th><th>Early warning</th><th>Evidence</th>
            </tr>
          </thead>
          <tbody>
            {result.predictions.map((p) => {
              const ttf = timeToFailure(p.ttf_seconds, p.ttf_status);
              return (
                <tr key={p.id}>
                  <td>
                    <strong>{p.target}</strong>
                    <span className="ct-sub">{humanize(p.target_type)}</span>
                  </td>
                  <td>{humanize(p.failure_type)}</td>
                  <td><RiskBadge risk={p.risk_level} /></td>
                  <td>
                    {percent(p.risk_score)}
                    <span className="ct-sub">{humanize(p.score_kind)}</span>
                  </td>
                  <td>
                    {ttf.value}
                    <span className="ct-sub">{ttf.reason}</span>
                  </td>
                  <td>
                    {p.first_warning_at ? clock(p.first_warning_at) : "None"}
                    {p.first_warning_at && (
                      <>
                        <span className="ct-sub">
                          {warningSource(p.warning_source)}
                          {p.lead_seconds !== null && ` · ${warningLead(p.lead_seconds)}`}
                        </span>
                        <span className="ct-sub">
                          <Evidence ids={p.warning_evidence} onOpen={onEvidence} label={`${p.target}: known at the warning`} />
                        </span>
                      </>
                    )}
                  </td>
                  <td><Evidence ids={p.evidence} onOpen={onEvidence} label={`${p.target}: ${humanize(p.failure_type)}`} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Section>
  );
}

export function Recommendations({
  result,
  onEvidence,
  onDecide,
}: {
  result: ResultPayload;
  onEvidence: OpenEvidence;
  onDecide: Decide;
}) {
  if (!result.recommendations.length) return null;
  return (
    <Section title="Recommended actions" note="Approving records your decision. Nothing is executed.">
      <ol className="ct-recommendations">
        {result.recommendations.map((r) => (
          <li key={r.id}>
            <div>
              <h3>{r.title}</h3>
              <p>{r.action}</p>
              <p className="ct-muted">Why: {r.why}</p>
            </div>
            <dl>
              <div><dt>Expected impact</dt><dd>{r.expected_impact}</dd></div>
              <div><dt>Estimated recovery</dt><dd>{r.est_recovery}</dd></div>
              <div><dt>Confidence</dt><dd>{percent(r.confidence)}</dd></div>
              <div><dt>Evidence</dt><dd><Evidence ids={r.evidence} onOpen={onEvidence} label={r.title} /></dd></div>
            </dl>
            <div><DecisionButtons recommendation={r} onDecide={onDecide} /></div>
          </li>
        ))}
      </ol>
    </Section>
  );
}

function HealthTable({ label, rows }: { label: string; rows: HealthRow[] }) {
  return (
    <div className="ct-scroll">
      <table>
        <thead>
          <tr><th>{label}</th><th>Risk</th><th>Events</th><th>Warnings</th><th>Errors</th></tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.name}>
              <td><strong>{row.name}</strong></td>
              <td><RiskBadge risk={row.risk_level} /></td>
              <td>{count(row.events)}</td>
              <td>{count(row.warns)}</td>
              <td>{count(row.errors)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Health({ result }: { result: ResultPayload }) {
  return (
    <Section title="Health by machine and service">
      <div className="ct-split">
        <HealthTable label="Machine" rows={result.metrics_series.node_health} />
        <HealthTable label="Service" rows={result.metrics_series.service_health} />
      </div>
    </Section>
  );
}

export function Anomalies({ result, onEvidence }: { result: ResultPayload; onEvidence: OpenEvidence }) {
  const [all, setAll] = useState(false);
  const real = result.anomalies.filter((a) => a.is_anomaly);
  const dismissed = result.anomalies.length - real.length;
  const shown = all ? real : real.slice(0, PREVIEW);

  return (
    <Section
      title="Anomalies"
      note={dismissed ? `${count(dismissed)} spikes were judged normal and are left out.` : undefined}
    >
      {!real.length ? (
        <p className="ct-empty">No anomalous window was found.</p>
      ) : (
        <>
          <div className="ct-scroll">
            <table className="ct-table-wide">
              <thead>
                <tr><th>Window</th><th>Kind</th><th>Severity</th><th>Machine</th><th>Detectors</th><th>Evidence</th></tr>
              </thead>
              <tbody>
                {shown.map((a) => (
                  <tr key={a.id}>
                    <td>{clock(a.window_start)} to {clock(a.window_end)}</td>
                    <td>{humanize(a.kind)}</td>
                    <td><RiskBadge risk={a.severity} /></td>
                    <td>{a.node}</td>
                    <td>{a.detectors.map(humanize).join(", ")}</td>
                    <td><Evidence ids={a.evidence} onOpen={onEvidence} label={`${humanize(a.kind)} on ${a.node}`} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {real.length > PREVIEW && (
            <button type="button" className="ct-link ct-more" onClick={() => setAll(!all)}>
              {all ? "Show fewer" : `Show all ${count(real.length)} anomalies`}
            </button>
          )}
        </>
      )}
    </Section>
  );
}
