"use client";

import { useState } from "react";
import { count, percent } from "@/app/_control-tower/format";
import { Section } from "@/app/_control-tower/ui";
import type { ModelCard, ModelRow, Scores } from "@/lib/logpulse/model-card";

const LEVELS = [
  ["job", "Whole job"],
  ["container (distinguishable)", "Containers that differ"],
  ["container (all)", "All containers"],
] as const;

const score = (value: number) => value.toFixed(2);

/**
 * Specificity of the job detector, worked out from its precision, recall and the job counts.
 * Null if those do not give whole numbers of jobs, so nothing is guessed.
 */
function specificity({ precision, recall }: Scores, faulty: number, normal: number) {
  const caught = recall * faulty;
  const falseAlarms = caught / precision - caught;
  const whole = (n: number) => Math.abs(n - Math.round(n)) < 0.01;
  return normal && whole(caught) && whole(falseAlarms) ? (normal - Math.round(falseAlarms)) / normal : null;
}

export function JobResults({ card }: { card: ModelCard }) {
  const job = card.metrics.job_level;
  const container = card.metrics.failure_type_container;
  const detector = job.job_detector_main_split;
  const faulty = job.n_jobs - job.n_normal_jobs;
  const share = faulty / job.n_jobs;
  const normalCorrect = specificity(detector, faulty, job.n_normal_jobs);

  // Flagging every job needs no model: its scores follow from the job counts alone.
  const rows = [
    { name: "Trained job detector", ...detector, specificity: normalCorrect },
    {
      name: "Flag every job (no model)",
      precision: share,
      recall: 1,
      f1: (2 * share) / (share + 1),
      roc_auc: 0.5,
      pr_auc: share,
      specificity: 0,
    },
  ];
  const types = [
    ["Job model, mean of repeats", `${percent(job.job_type_accuracy_mean)} ± ${percent(job.job_type_accuracy_std)}`],
    ["Job model, main split", percent(job.job_type_accuracy_main_split)],
    ["Job model, macro F1", score(job.job_type_macro_f1_mean)],
    ["Always guessing the commonest type", percent(job.majority_baseline)],
    ["Jobs judged by container votes", percent(container.job_accuracy)],
    ["Single containers", `${percent(container.container_accuracy)}, macro F1 ${score(container.container_macro_f1)}`],
  ];

  return (
    <Section
      title="Is the job failing, and how?"
      note={`${card.evaluation}. ${count(job.n_jobs)} jobs, of which ${count(job.n_normal_jobs)} are normal.`}
    >
      <div className="ct-scroll">
        <table className="ct-table-wide ev-partial">
          <thead>
            <tr>
              <th>Detecting a faulty job</th><th>Precision</th><th>Recall</th><th>Specificity</th>
              <th>Balanced accuracy</th><th>F1</th><th>ROC-AUC</th><th>PR-AUC</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.name}>
                <th scope="row">{row.name}</th>
                <td>{percent(row.precision)}</td>
                <td>{percent(row.recall)}</td>
                <td>{row.specificity === null ? "Not measurable" : percent(row.specificity)}</td>
                <td>{row.specificity === null ? "Not measurable" : percent((row.recall + row.specificity) / 2)}</td>
                <td>{score(row.f1)}</td>
                <td>{score(row.roc_auc)}</td>
                <td>{score(row.pr_auc)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="ct-muted ev-settings">
        Main split of the training run. Specificity and balanced accuracy are worked out from its precision, recall and
        job counts.
      </p>
      <h3 className="ev-subhead">Naming the failure type</h3>
      <dl className="ev-list ev-narrow">
        {types.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

export function EveryModel({ card }: { card: ModelCard }) {
  const [level, setLevel] = useState<string>(LEVELS[0][0]);
  const job = card.metrics.job_level;
  const share = (job.n_jobs - job.n_normal_jobs) / job.n_jobs;

  const groups: [string, ModelRow[]][] = [
    ["Anomaly detectors", card.metrics.anomaly_detectors],
    ["Failure prediction", card.metrics.failure_prediction],
  ];
  /** Catching every job at the share of faulty ones is what flagging everything does. */
  const flagsEverything = (row: ModelRow) =>
    row.level === "job" && row.recall === 1 && Math.abs(row.precision - share) < 0.001;

  return (
    <Section
      title="Every trained model"
      note="Scores from cross-validation. ROC-AUC near 0.5 is no better than chance."
      actions={
        <fieldset className="ct-segmented ev-levels">
          <legend className="ct-hidden">Level the models are judged at</legend>
          {LEVELS.map(([value, label]) => (
            <label key={value}>
              <input type="radio" name="level" checked={level === value} onChange={() => setLevel(value)} />
              <span>{label}</span>
            </label>
          ))}
        </fieldset>
      }
    >
      {groups.map(([title, rows]) => (
        <div key={title}>
          <h3 className="ev-subhead">{title}</h3>
          <div className="ct-scroll">
            <table className="ct-table-wide ev-partial">
              <thead>
                <tr><th>Model</th><th>Precision</th><th>Recall</th><th>F1</th><th>ROC-AUC</th><th>PR-AUC</th></tr>
              </thead>
              <tbody>
                {rows.filter((row) => row.level === level).map((row) => (
                  <tr key={row.model}>
                    <th scope="row">
                      {row.model.replaceAll("_", " ")}
                      {card.models[row.model] && <span className="ct-sub">{card.models[row.model]}</span>}
                      {flagsEverything(row) && <span className="ct-sub ev-warn">Same result as flagging every job</span>}
                    </th>
                    <td>{percent(row.precision)}</td>
                    <td>{percent(row.recall)}</td>
                    <td>{score(row.f1)}</td>
                    <td>{score(row.roc_auc)}</td>
                    <td>{score(row.pr_auc)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ))}
      <h3 className="ev-subhead">Limits stated by the training run</h3>
      <ul className="ev-limits">
        {card.limitations.map((limit) => <li key={limit}>{limit}</li>)}
      </ul>
      <p className="ct-muted ev-settings">{card.name} · {card.dataset}</p>
    </Section>
  );
}
