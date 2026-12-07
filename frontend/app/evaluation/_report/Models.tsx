"use client";

import Link from "next/link";
import { count, duration, humanize, milliseconds, percent } from "@/app/_control-tower/format";
import { Section } from "@/app/_control-tower/ui";
import type { ClassifierSection, RuntimeSection, TrainedModelSection, TTFSection } from "@/types/evaluation";

/** Marks numbers that exist only to lay the page out. */
function Title({ text, invented }: { text: string; invented?: boolean }) {
  return (
    <>
      {text}
      {invented && <span className="ev-invented">Invented numbers</span>}
    </>
  );
}

function Compare({ rows }: { rows: { label: string; value: number; shown: string; muted?: boolean }[] }) {
  const largest = Math.max(1, ...rows.map((r) => r.value));
  return (
    <ul className="ct-bars">
      {rows.map((row) => (
        <li key={row.label} className={row.muted ? "ev-reference" : undefined}>
          <span>{row.label}</span>
          <strong>{row.shown}</strong>
          <span className="ct-bar-track">
            <span style={{ width: `${(row.value / largest) * 100}%` }} />
          </span>
        </li>
      ))}
    </ul>
  );
}

export function TimeToFailure({ data }: { data: TTFSection }) {
  const ours = data.median_abs_error_seconds;
  const baseline = data.baseline_median_abs_error_seconds;
  const falseRate = data.false_forecast_windows_normal;
  const verdict =
    ours === null || baseline === null
      ? "There is not enough data to compare the forecast with the baseline."
      : ours < baseline
        ? "The forecast beats the baseline."
        : ours > baseline
          ? "The forecast is currently less accurate than the baseline."
          : "The forecast matches the baseline.";

  return (
    <Section title="Time-to-failure accuracy" note={`${verdict} Lower error is better.`}>
      <div className="ct-split">
        <div>
          <h3>Median error</h3>
          {ours !== null && baseline !== null ? (
            <Compare
              rows={[
                { label: "LogPulse forecast", value: ours, shown: duration(ours) },
                { label: "Baseline", value: baseline, shown: duration(baseline), muted: true },
              ]}
            />
          ) : (
            <p className="ct-muted">Not measurable in this report.</p>
          )}
        </div>
        <dl className="ev-list">
          <div>
            <dt>Typical real time to onset</dt>
            <dd>{data.median_actual_seconds !== null ? duration(data.median_actual_seconds) : "Not measurable"}</dd>
          </div>
          <div>
            <dt>Windows with a forecast</dt>
            <dd>
              {count(data.forecasts_before_onset)} of {count(data.windows_before_onset)} ({percent(data.coverage)})
            </dd>
          </div>
          <div>
            <dt>Runs with a forecast</dt>
            <dd>{count(data.runs_with_forecast)}</dd>
          </div>
          <div>
            <dt>False forecasts on normal runs</dt>
            <dd>
              {falseRate.total
                ? `${count(falseRate.flagged)} of ${count(falseRate.total)} windows (${percent(falseRate.rate)})`
                : "Not measurable"}
            </dd>
          </div>
          <div>
            <dt>Signal watched</dt>
            <dd>{data.signal}, threshold {data.threshold}</dd>
          </div>
        </dl>
      </div>
    </Section>
  );
}

const ratio = (value: number | null) => (value === null ? "Not measurable" : percent(value));

export function TrainedModels({ data }: { data: TrainedModelSection }) {
  const facts = [
    ["Failure type correct", `${percent(data.failure_type_accuracy)} ± ${percent(data.failure_type_accuracy_std)}`],
    ["Always guessing one type", percent(data.majority_baseline)],
    ["Job failure ROC-AUC", `${data.job_detector_roc_auc.toFixed(2)} ± ${data.job_detector_roc_auc_std.toFixed(2)}`],
    ["Jobs", count(data.jobs)],
    ["Normal jobs", count(data.normal_jobs)],
  ];
  const note =
    "Measured by the training run with 5-fold cross-validation grouped by job" +
    (data.held_out_jobs ? `; ${count(data.held_out_jobs)} demo jobs were kept out of training entirely.` : ".");
  return (
    <Section title="Trained models the dashboard uses" note={note}>
      <dl className="ct-facts">
        {facts.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <h3 className="ev-subhead">Early-warning model on a partial log</h3>
      <div className="ct-scroll">
        <table className="ct-table-wide ev-partial">
          <thead>
            <tr>
              <th>Share of log seen</th><th>Faulty containers at High risk</th>
              <th>Normal containers at High risk</th><th>ROC-AUC</th>
            </tr>
          </thead>
          <tbody>
            {data.early_warning.map((row) => (
              <tr key={row.log_seen_percent}>
                <th scope="row">{row.log_seen_percent}%</th>
                <td>{percent(row.caught_at_high)}</td>
                <td>{percent(row.false_alarms_at_high)}</td>
                <td>{row.roc_auc.toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="ct-muted ev-settings">
        Faulty containers that look exactly like normal ones are left out of the first and last column.
      </p>
    </Section>
  );
}
const share = (part: number, whole: number) => (whole ? part / whole : null);

export function Classifier({ data, invented }: { data: ClassifierSection; invented: boolean }) {
  const matrix = data.confusion_matrix;
  if (data.status !== "ok" || !matrix) {
    return (
      <Section title="Failure-type classifier">
        <div className="ct-empty">
          <p>{data.note ?? "No classifier has been evaluated yet."}</p>
          <p>
            Add a model, then run <code>python -m app.ml.evaluate_all</code>.
          </p>
        </div>
      </Section>
    );
  }

  const rowTotals = matrix.map((row) => row.reduce((a, b) => a + b, 0));
  const columnTotals = data.labels.map((_, c) => matrix.reduce((sum, row) => sum + row[c], 0));
  const normal = data.labels.indexOf("normal");
  const facts = [
    // Balanced accuracy is the mean per-class recall.
    ["Balanced accuracy", ratio(data.macro_recall)],
    ["Specificity on normal", normal < 0 ? "Not measurable" : ratio(share(matrix[normal][normal], rowTotals[normal]))],
    ["Accuracy", ratio(data.accuracy)],
    ["Precision", ratio(data.macro_precision)],
    ["F1", ratio(data.macro_f1)],
    ["PR-AUC", data.pr_auc === null ? "Not measurable" : data.pr_auc.toFixed(2)],
    ["Samples", data.samples === null ? "Not measurable" : count(data.samples)],
  ];

  return (
    <Section title={<Title text="Failure-type classifier" invented={invented} />} note={data.note ?? undefined}>
      <dl className="ct-facts">
        {facts.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <h3 className="ev-subhead">Confusion matrix</h3>
      <div className="ct-scroll">
        <table className="ct-table-wide ev-matrix">
          <thead>
            <tr>
              <th>Actual \ Predicted</th>
              {data.labels.map((label) => <th key={label}>{humanize(label)}</th>)}
              <th>Recall</th>
            </tr>
          </thead>
          <tbody>
            {matrix.map((row, r) => (
              <tr key={data.labels[r]}>
                <th scope="row">{humanize(data.labels[r])}</th>
                {row.map((value, c) => {
                  const strength = share(value, rowTotals[r]) ?? 0;
                  return (
                    <td
                      key={data.labels[c]}
                      style={{
                        background: `rgb(0 98 154 / ${strength})`,
                        color: strength >= 0.85 ? "#fff" : undefined,
                      }}
                    >
                      {value}
                    </td>
                  );
                })}
                <td>{ratio(share(row[r], rowTotals[r]))}</td>
              </tr>
            ))}
            <tr>
              <th scope="row">Precision</th>
              {data.labels.map((label, c) => <td key={label}>{ratio(share(matrix[c][c], columnTotals[c]))}</td>)}
              <td />
            </tr>
          </tbody>
        </table>
      </div>
      <p className="ct-muted ev-settings">Duration-only and keyword-rule baselines are not in the report yet.</p>
    </Section>
  );
}

export function Runtime({ data, invented }: { data: RuntimeSection; invented: boolean }) {
  const { sequential_ms: sequential, parallel_ms: parallel, speedup_x: speedup } = data;
  if (data.status !== "ok" || sequential === null || parallel === null) {
    return (
      <Section title="Sequential and parallel agents">
        <div className="ct-empty">
          <p>No runtime has been measured yet.</p>
          <p>
            Choose “Compare both” on the <Link href="/" className="ct-link">Dashboard</Link> and run an analysis.
          </p>
        </div>
      </Section>
    );
  }
  return (
    <Section
      title={<Title text="Sequential and parallel agents" invented={invented} />}
      note={`${speedup !== null ? `Parallel ran at ${speedup.toFixed(2)}× the speed of sequential. ` : ""}The Advisor step is excluded.`}
    >
      <div className="ev-narrow">
        <Compare
          rows={[
            { label: "Sequential", value: sequential, shown: milliseconds(sequential), muted: true },
            { label: "Parallel", value: parallel, shown: milliseconds(parallel) },
          ]}
        />
      </div>
    </Section>
  );
}
