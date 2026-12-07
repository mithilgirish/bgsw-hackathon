"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/logpulse/api";
import type { RunRequest, Scenario } from "@/types/contracts";
import { Activity } from "./Activity";
import { AnalysisScreen, useAnalysisScreen } from "./AnalysisScreen";
import { Facts, Pipeline, Verdict } from "./Overview";
import { Anomalies, Health, Predictions, Recommendations } from "./Risks";
import { RootCause } from "./RootCause";
import { Advisor, LogInspector, type Inspection } from "./Sheets";
import { TopBar } from "./TopBar";
import { Icon } from "./ui";
import { useRun } from "./useRun";

type Mode = RunRequest["execution_mode"];
type ScenarioId = RunRequest["scenario_id"];

const MODES: { value: Mode; label: string }[] = [
  { value: "parallel", label: "Parallel agents" },
  { value: "sequential", label: "Sequential agents" },
  { value: "benchmark", label: "Compare both" },
];

export function ControlTower() {
  const { loading, result, savedAt, agents, activity, error, run: runNumber, startedAt, request, start, fail } = useRun();
  // "Run analysis" skips the cache, so it was asked for and shows the screen at once.
  const analysing = useAnalysisScreen(runNumber, loading, error !== null, request?.use_cache === false);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [scenarioId, setScenarioId] = useState<ScenarioId>("disk_full");
  const [applicationId, setApplicationId] = useState<string | null>(null);
  const [mode, setMode] = useState<Mode>("parallel");
  const [attempt, setAttempt] = useState(0);
  const [inspection, setInspection] = useState<Inspection | null>(null);
  const [advisorOpen, setAdvisorOpen] = useState(false);
  const [decisions, setDecisions] = useState<Record<string, "approved" | "dismissed">>({});
  const loaded = useRef(false);

  const run = useCallback(
    (id: ScenarioId, application: string | null, execution: Mode, useCache = true) => {
      setDecisions({});
      void start({
        scenario_id: id,
        application_id: application,
        execution_mode: execution,
        use_cache: useCache,
      });
    },
    [start],
  );

  // Load the catalogue once, then analyse the first available scenario.
  useEffect(() => {
    if (loaded.current) return;
    const controller = new AbortController();
    api.scenarios(controller.signal).then(
      (list) => {
        loaded.current = true;
        setScenarios(list);
        const first = list.find((s) => s.id === "disk_full") ?? list[0];
        if (!first) return fail("The backend has no data yet. Run `uv run python -m scripts.setup_data`, then try again.");
        setScenarioId(first.id);
        run(first.id, null, "parallel");
      },
      (reason) => {
        if (!controller.signal.aborted) fail(reason instanceof Error ? reason.message : "Could not load scenarios.");
      },
    );
    return () => controller.abort();
  }, [attempt, fail, run]);

  const scenario = scenarios.find((s) => s.id === scenarioId);

  const openEvidence = (ids: string[], title: string) => {
    const unique = [...new Set(ids)];
    const lines = unique.flatMap((id) => result?.evidence_events[id] ?? []);
    setInspection({ title, lines, missing: unique.length - lines.length });
  };

  const decide = async (id: string, decision: "approved" | "dismissed") => {
    if (!result) return;
    await api.decide(id, { run_id: result.run_id, decision });
    setDecisions((current) => ({ ...current, [id]: decision }));
  };

  const shown = result && {
    ...result,
    recommendations: result.recommendations.map((r) => ({ ...r, decision: decisions[r.id] ?? r.decision })),
  };

  const retry = () => {
    if (scenarios.length) run(scenarioId, applicationId, mode, false);
    else {
      loaded.current = false;
      setAttempt((n) => n + 1);
    }
  };

  return (
    <div className="ct">
      <TopBar current="/">
        <button type="button" className="ct-button-quiet" disabled={!result} onClick={() => setAdvisorOpen(true)}>
          <Icon name="chat" />
          Ask Advisor
        </button>
      </TopBar>

      <main className="ct-wrap">
        <div className="ct-runbar">
          <fieldset className="ct-segmented" disabled={!scenarios.length}>
            <legend className="ct-hidden">Scenario</legend>
            {scenarios.map((s) => (
              <label key={s.id}>
                <input
                  type="radio"
                  name="scenario"
                  checked={s.id === scenarioId}
                  onChange={() => {
                    setScenarioId(s.id);
                    setApplicationId(null);
                    run(s.id, null, mode);
                  }}
                />
                <span>{s.label}</span>
              </label>
            ))}
          </fieldset>
          <div className="ct-run-options">
            {scenario && scenario.application_ids.length > 1 && (
              <label>
                <span className="ct-hidden">Application</span>
                <select
                  value={applicationId ?? scenario.default_application_id}
                  onChange={(event) => {
                    setApplicationId(event.target.value);
                    run(scenarioId, event.target.value, mode);
                  }}
                >
                  {scenario.application_ids.map((id) => (
                    <option key={id} value={id}>{id.replace("application_", "App ")}</option>
                  ))}
                </select>
              </label>
            )}
            <label>
              <span className="ct-hidden">Execution mode</span>
              <select value={mode} onChange={(event) => setMode(event.target.value as Mode)}>
                {MODES.map((m) => (
                  <option key={m.value} value={m.value}>{m.label}</option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="ct-button"
              disabled={loading || !scenarios.length}
              onClick={() => run(scenarioId, applicationId, mode, false)}
            >
              <Icon name="run" />
              {loading ? "Analysing…" : "Run analysis"}
            </button>
          </div>
        </div>

        {analysing && request ? (
          <AnalysisScreen
            key={runNumber}
            agents={agents}
            activity={activity}
            mode={request.execution_mode}
            application={
              request.application_id ??
              scenarios.find((s) => s.id === request.scenario_id)?.default_application_id ??
              "the logs"
            }
            startedAt={startedAt}
            wallMs={!loading && result ? result.timings.wall_ms : null}
          />
        ) : (
          <Pipeline agents={agents} result={loading ? null : result} />
        )}

        {error && (
          <div className="ct-failure" role="alert">
            <h1>The analysis did not finish</h1>
            <p>{error}</p>
            <button type="button" className="ct-button" onClick={retry}>Try again</button>
          </div>
        )}

        {!analysing && loading && !result && (
          <div className="ct-skeleton" role="status">
            <span className="ct-hidden">Analysing logs</span>
            <div /><div /><div />
          </div>
        )}

        {!analysing && shown && (
          <div key={shown.run_id} className="ct-results" data-stale={loading || undefined} aria-busy={loading}>
            {savedAt !== null && (
              <p className="ct-notice ct-offline" role="status">
                <strong>The backend is offline.</strong> This is the analysis saved in this browser on{" "}
                {new Date(savedAt).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}, so it may be out of
                date.
              </p>
            )}
            {shown.errors.length > 0 && (
              <details className="ct-notice">
                <summary>
                  {shown.errors.length} {shown.errors.length === 1 ? "step" : "steps"} used a fallback or reported a problem
                </summary>
                <ul>{shown.errors.map((message, index) => <li key={index}>{message}</li>)}</ul>
              </details>
            )}
            <Verdict result={shown} onEvidence={openEvidence} onDecide={decide} />
            <Facts result={shown} />
            <Activity metrics={shown.metrics_series} />
            {shown.summary.health !== "healthy" && (
              <>
                <RootCause result={shown} onEvidence={openEvidence} />
                <Recommendations result={shown} onEvidence={openEvidence} onDecide={decide} />
              </>
            )}
            <Predictions result={shown} onEvidence={openEvidence} />
            <Anomalies result={shown} onEvidence={openEvidence} />
            <Health result={shown} />
            <p className="ct-foot">
              {shown.application_id.replace("application_", "Application ")} · {shown.summary.services.length} services
              {" · "}Classifier {shown.classifier.status === "ok" ? "loaded" : "not available"}
            </p>
          </div>
        )}
      </main>

      {shown && (
        <Advisor
          key={shown.run_id}
          open={advisorOpen}
          result={shown}
          onClose={() => setAdvisorOpen(false)}
          onCite={(citation) => {
            const full = shown.evidence_events[citation.event_id];
            setInspection({ title: "Cited log line", lines: [full ?? citation], missing: 0 });
          }}
        />
      )}
      <LogInspector inspection={inspection} onClose={() => setInspection(null)} />
    </div>
  );
}
