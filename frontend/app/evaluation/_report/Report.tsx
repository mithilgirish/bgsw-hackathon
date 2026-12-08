"use client";

import { useEffect, useState } from "react";
import { count, percent } from "@/app/_control-tower/format";
import { TopBar } from "@/app/_control-tower/TopBar";
import { Icon, Section } from "@/app/_control-tower/ui";
import { api } from "@/lib/logpulse/api";
import { matches, modelCard, type ModelCard } from "@/lib/logpulse/model-card";
import type { EvaluationReport, Rate } from "@/types/evaluation";
import { EarlyWarning, Runs } from "./EarlyWarning";
import { EveryModel, JobResults } from "./ModelCard";
import { Classifier, Runtime, TimeToFailure, TrainedModels } from "./Models";

const outOf = (rate: Rate) => (rate.total ? `${count(rate.flagged)} of ${count(rate.total)}` : "Not measurable");

function Summary({ report }: { report: EvaluationReport }) {
  const warning = report.early_warning;
  const { early, late, missed, runs_with_onset: onsets } = warning;
  const lead = warning.lead_time_minutes;
  const lines = warning.lead_time_lines;
  const detected = warning.detection_rate_abnormal_runs;
  const containers = warning.fpr_normal_containers;

  return (
    <section className="ct-verdict" aria-label="Headline result">
      <div className="ct-verdict-main">
        <p className="ct-verdict-state">
          {warning.source === "baseline_threshold" ? (
            <span className="ct-risk ct-risk-medium">
              <Icon name="medium" size={14} />
              Rule-based baseline
            </span>
          ) : (
            <span className="ct-risk ct-risk-low">
              <Icon name="low" size={14} />
              Trained model {warning.model_file}
            </span>
          )}
          {warning.in_sample && <span className="ct-risk ct-risk-high">Measured on training data</span>}
        </p>
        <h1>{onsets ? `Warned before failure in ${early} of ${onsets} runs` : "Early warning could not be measured"}</h1>
        {onsets > 0 && (
          <p className="ct-verdict-text">
            Of the {count(onsets)} runs with a detected failure onset, {count(late)} were warned late and {count(missed)}{" "}
            got no warning.
            {lead && ` When it was early, the median lead was ${lead.median.toFixed(1)} minutes`}
            {lead && lines && `, or ${count(Math.round(lines.median))} log lines`}
            {lead && "."}
          </p>
        )}
        <p className="ct-verdict-meta">
          A failure starts at its onset: {report.onset_definition.charAt(0).toLowerCase() + report.onset_definition.slice(1)}
        </p>
      </div>

      <div className="ct-verdict-side">
        <div className="ct-ttf">
          <h2>False alarms on normal runs</h2>
          <p className="ct-ttf-value">{outOf(warning.fpr_normal_runs)}</p>
          <p>
            {containers.total
              ? `${outOf(containers)} normal containers (${percent(containers.rate)})`
              : "Per container: not measurable"}
          </p>
        </div>
        <div className="ct-ttf">
          <h2>Faulty runs that raised an alarm</h2>
          <p className="ct-ttf-value">{outOf(detected)}</p>
          <p>
            Flagging every run would catch all {count(report.dataset.abnormal_runs)}, with false alarms on all{" "}
            {count(report.dataset.normal_runs)} normal runs.
          </p>
        </div>
      </div>
    </section>
  );
}

function Dataset({ report }: { report: EvaluationReport }) {
  const d = report.dataset;
  const facts = [
    ["Runs", d.runs],
    ["Normal", d.normal_runs],
    ["Faulty", d.abnormal_runs],
    ["Containers", d.containers],
    ["Log lines", d.log_lines],
    ["Training containers", d.train_containers],
    ["Normal test containers", d.test_normal_containers],
  ] as const;
  return (
    <Section title="What was measured" note={`Scored in ${report.window_seconds}-second windows.`}>
      <dl className="ct-facts">
        {facts.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{count(value)}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

export function Report() {
  const [report, setReport] = useState<EvaluationReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [card, setCard] = useState<ModelCard | null>(null);

  // Also re-runs when the page is shown again, so newly measured runtimes appear.
  useEffect(() => {
    const controller = new AbortController();
    api.evaluation(controller.signal).then(
      (next) => {
        setReport(next);
        setError(null);
      },
      (reason) => {
        if (controller.signal.aborted) return;
        setReport(null);
        setError(reason instanceof Error ? reason.message : "The report could not be loaded.");
      },
    );
    modelCard(controller.signal).then(setCard, () => {
      if (!controller.signal.aborted) setCard(null);
    });
    return () => controller.abort();
  }, [attempt]);

  // Never shown beside a report of a different training run.
  const served = card && report?.trained_models && matches(card, report.trained_models) ? card : null;

  return (
    <div className="ct">
      <TopBar current="/evaluation">
        <button type="button" className="ct-button-quiet" onClick={() => setAttempt((n) => n + 1)}>
          <Icon name="run" />
          Reload report
        </button>
      </TopBar>

      <main className="ct-wrap">
        {error && (
          <div className="ct-failure" role="alert">
            <h1>No evaluation report</h1>
            <p>{error}</p>
            <button
              type="button"
              className="ct-button"
              onClick={() => {
                setError(null);
                setAttempt((n) => n + 1);
              }}
            >
              Try again
            </button>
          </div>
        )}

        {!report && !error && (
          <div className="ct-skeleton" role="status">
            <span className="ct-hidden">Loading the evaluation report</span>
            <div /><div /><div />
          </div>
        )}

        {report && (
          <>
            {report.is_mock && (
              <p className="ct-notice ev-mock">
                <strong>Mock report.</strong> Some numbers on this page are invented to show the layout. Do not quote
                them; connect the backend for measured results.
              </p>
            )}
            <Summary report={report} />
            {report.caveats.length > 0 && (
              <aside className="ev-caveats" aria-labelledby="caveats-title">
                <h2 id="caveats-title">Read these figures with care</h2>
                <ul>
                  {report.caveats.map((caveat, index) => <li key={index}>{caveat}</li>)}
                </ul>
              </aside>
            )}
            {report.trained_models && <TrainedModels data={report.trained_models} />}
            {served && (
              <>
                <JobResults card={served} />
                <EveryModel card={served} />
              </>
            )}
            {report.trained_models && !served && (
              <p className="ct-notice">
                Detailed model results are not shown: this server has no model card that matches the report.
              </p>
            )}
            <EarlyWarning data={report.early_warning} />
            <TimeToFailure data={report.ttf} />
            {(report.classifier.status === "ok" || !report.trained_models) && (
              <Classifier data={report.classifier} invented={report.is_mock} />
            )}
            <Runtime data={report.runtime} invented={report.is_mock} />
            <Runs runs={report.early_warning.runs} />
            <Dataset report={report} />
            <p className="ct-foot">
              Report generated {report.generated_at.slice(0, 16).replace("T", " ")} UTC · schema {report.schema_version}
            </p>
          </>
        )}
      </main>
    </div>
  );
}
