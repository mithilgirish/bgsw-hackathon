"use client";

import { useState } from "react";
import { count, duration, humanize } from "@/app/_control-tower/format";
import { Icon, Section, type Risk } from "@/app/_control-tower/ui";
import type { EarlyWarningSection, RunResult, Scenario, Spread } from "@/types/evaluation";

const PREVIEW = 10;
const ORDER: Scenario[] = ["disk_full", "machine_down", "network_disconnection", "normal"];

const OUTCOMES: Record<RunResult["outcome"], { label: string; tone: Risk }> = {
  early: { label: "Warned early", tone: "Low" },
  late: { label: "Warned late", tone: "Medium" },
  missed: { label: "Missed", tone: "High" },
  alarm_without_onset: { label: "Alarm, no onset found", tone: "Medium" },
  quiet: { label: "Quiet, correctly", tone: "Low" },
  false_alarm: { label: "False alarm", tone: "High" },
};

function Outcome({ outcome }: { outcome: RunResult["outcome"] }) {
  const { label, tone } = OUTCOMES[outcome];
  const icon = tone.toLowerCase() as "high" | "medium" | "low";
  return (
    <span className={`ct-risk ct-risk-${icon}`}>
      <Icon name={icon} size={14} />
      {label}
    </span>
  );
}

/** Min to max as a line, the middle half as a block, the median as a tick. */
function SpreadPlot({ title, spread, unit }: { title: string; spread: Spread | null; unit: string }) {
  if (!spread) {
    return (
      <div>
        <h3>{title}</h3>
        <p className="ct-muted">Not measurable in this report.</p>
      </div>
    );
  }
  const scale = spread.max || 1;
  const at = (value: number) => `${(value / scale) * 100}%`;
  // Whole log lines; minutes keep one decimal.
  const digits = unit === "lines" ? 0 : 1;
  const shown = (value: number) => `${Number(value.toFixed(digits)).toLocaleString("en-US")} ${unit}`;
  return (
    <div>
      <h3>{title}</h3>
      <p className="ev-big">
        {shown(spread.median)} <span>median</span>
      </p>
      <div className="ev-spread" aria-hidden="true">
        <span className="ev-spread-range" style={{ left: at(spread.min), width: at(spread.max - spread.min) }} />
        <span className="ev-spread-box" style={{ left: at(spread.p25), width: at(spread.p75 - spread.p25) }} />
        <span className="ev-spread-median" style={{ left: at(spread.median) }} />
      </div>
      <p className="ct-muted">
        Shortest {shown(spread.min)}, longest {shown(spread.max)}. Half fall between {shown(spread.p25)} and{" "}
        {shown(spread.p75)}.
      </p>
    </div>
  );
}

export function EarlyWarning({ data }: { data: EarlyWarningSection }) {
  return (
    <Section
      title="Early warning by failure type"
      note={
        data.window_pr_auc != null && data.window_positive_rate != null
          ? `Window by window, PR-AUC is ${data.window_pr_auc.toFixed(3)}. Random guessing would score ${data.window_positive_rate.toFixed(3)}.`
          : undefined
      }
    >
      <ul className="ct-legend ev-legend">
        <li><span className="ev-early" />Warned early</li>
        <li><span className="ev-other" />Alarmed, but not early</li>
        <li><span className="ev-none" />No alarm</li>
      </ul>
      <div className="ct-scroll">
        <table className="ct-table-wide">
          <thead>
            <tr>
              <th>Failure type</th><th className="ev-bar-col">All runs</th><th>Early</th><th>Alarmed</th>
              <th>With onset</th><th>Median lead</th><th>In log lines</th>
            </tr>
          </thead>
          <tbody>
            {data.by_scenario.map((row) => {
              const parts = [
                { key: "ev-early", value: row.early },
                { key: "ev-other", value: Math.max(0, row.alarmed - row.early) },
                { key: "ev-none", value: Math.max(0, row.runs - row.alarmed) },
              ];
              return (
                <tr key={row.scenario}>
                  <td><strong>{humanize(row.scenario)}</strong></td>
                  <td>
                    <span
                      className="ev-stack"
                      role="img"
                      aria-label={`${parts[0].value} early, ${parts[1].value} alarmed but not early, ${parts[2].value} without an alarm`}
                    >
                      {parts.map(
                        (part) =>
                          part.value > 0 && (
                            <span key={part.key} className={part.key} style={{ flexGrow: part.value }}>
                              {part.value}
                            </span>
                          ),
                      )}
                    </span>
                  </td>
                  <td>{row.early} of {row.runs}</td>
                  <td>{row.alarmed} of {row.runs}</td>
                  <td>{row.runs_with_onset}</td>
                  <td>{row.median_lead_minutes != null ? `${row.median_lead_minutes} min` : "Not measurable"}</td>
                  <td>{row.median_lead_lines != null ? count(row.median_lead_lines) : "Not measurable"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <div className="ct-split ev-spreads">
        <SpreadPlot title="Warning lead in time" spread={data.lead_time_minutes} unit="min" />
        <SpreadPlot title="Warning lead in log lines" spread={data.lead_time_lines} unit="lines" />
      </div>
      <p className="ct-muted ev-settings">
        An alarm fires at a score of {data.alarm_threshold}, looking {data.horizon_windows} windows ahead.
      </p>
    </Section>
  );
}

export function Runs({ runs }: { runs: RunResult[] }) {
  const [scenario, setScenario] = useState<Scenario | "all">("all");
  const [outcome, setOutcome] = useState<RunResult["outcome"] | "all">("all");
  const [all, setAll] = useState(false);

  const scenarios = ORDER.filter((id) => runs.some((r) => r.scenario === id));
  const matching = runs.filter(
    (r) => (scenario === "all" || r.scenario === scenario) && (outcome === "all" || r.outcome === outcome),
  );
  const shown = all ? matching : matching.slice(0, PREVIEW);
  const since = (seconds: number | null) => (seconds === null ? "None" : duration(seconds));
  const lead = (seconds: number | null) =>
    seconds === null ? "Not measurable" : seconds >= 0 ? `${duration(seconds)} ahead` : `${duration(-seconds)} late`;

  return (
    <Section title="Every run" note="Times are counted from the start of each application.">
      <div className="ct-runbar ev-filters">
        <fieldset className="ct-segmented">
          <legend className="ct-hidden">Actual failure type</legend>
          {(["all", ...scenarios] as const).map((value) => (
            <label key={value}>
              <input type="radio" name="evaluation-scenario" checked={scenario === value} onChange={() => setScenario(value)} />
              <span>{value === "all" ? "All" : humanize(value)}</span>
            </label>
          ))}
        </fieldset>
        <label>
          <span className="ct-hidden">Outcome</span>
          <select value={outcome} onChange={(event) => setOutcome(event.target.value as RunResult["outcome"] | "all")}>
            <option value="all">Any outcome</option>
            {Object.entries(OUTCOMES).map(([value, { label }]) => (
              <option key={value} value={value}>{label}</option>
            ))}
          </select>
        </label>
      </div>

      {!matching.length ? (
        <p className="ct-empty">No run matches these filters.</p>
      ) : (
        <>
          <div className="ct-scroll">
            <table className="ct-table-wide">
              <thead>
                <tr>
                  <th>Application</th><th>Actual</th><th>Outcome</th><th>Failure onset</th>
                  <th>First alarm</th><th>Lead</th><th>Lead in lines</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((run) => (
                  <tr key={run.run_id}>
                    <td><strong>{run.run_id.replace("application_", "")}</strong></td>
                    <td>{humanize(run.scenario)}</td>
                    <td><Outcome outcome={run.outcome} /></td>
                    <td>{since(run.onset_seconds)}</td>
                    <td>{since(run.first_alarm_seconds)}</td>
                    <td>{lead(run.lead_seconds)}</td>
                    <td>{run.lead_lines != null ? count(run.lead_lines) : "Not measurable"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="ct-muted ev-count" role="status">
            Showing {shown.length} of {matching.length} runs
            {matching.length > PREVIEW && (
              <>
                {" · "}
                <button type="button" className="ct-link" onClick={() => setAll(!all)}>
                  {all ? "Show fewer" : "Show all"}
                </button>
              </>
            )}
          </p>
        </>
      )}
    </Section>
  );
}
