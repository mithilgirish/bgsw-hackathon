"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, apiFor } from "@/lib/logpulse/api";
import { isUpload, listUploads, type Upload, type Uploads } from "@/lib/logpulse/uploads";
import type { LiveAlert, RunRequest, Scenario } from "@/types/contracts";
import { Activity } from "./Activity";
import { AnalysisScreen, useAnalysisScreen } from "./AnalysisScreen";
import { LiveAlerts } from "./LiveAlerts";
import { Facts, Pipeline, Verdict } from "./Overview";
import { Anomalies, Health, Predictions, Recommendations } from "./Risks";
import { RootCause } from "./RootCause";
import { Advisor, LogInspector, type Inspection } from "./Sheets";
import { TopBar } from "./TopBar";
import { Icon } from "./ui";
import { UploadSheet } from "./Upload";
import { useRun } from "./useRun";

type ScenarioId = RunRequest["scenario_id"];

export function ControlTower() {
  const { loading, result, savedAt, agents, activity, error, run: runNumber, startedAt, request, start, fail } = useRun();
  // "Run analysis" skips the cache, so it was asked for and shows the screen at once.
  const analysing = useAnalysisScreen(runNumber, loading, error !== null, request?.use_cache === false);
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [scenarioId, setScenarioId] = useState<ScenarioId>("disk_full");
  const [applicationId, setApplicationId] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [inspection, setInspection] = useState<Inspection | null>(null);
  const [advisorOpen, setAdvisorOpen] = useState(false);
  const [decisions, setDecisions] = useState<Record<string, "approved" | "dismissed">>({});
  const [uploads, setUploads] = useState<Uploads | null>(null);
  /** Set while an upload is being shown instead of a dataset scenario. */
  const [uploadId, setUploadId] = useState<string | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  /** Set while a live job from a Hadoop node is being shown. */
  const [liveId, setLiveId] = useState<string | null>(null);
  /** How many applications the served models were never shown; null when the report does not say. */
  const [heldOut, setHeldOut] = useState<number | null>(null);
  const loaded = useRef(false);
  const chose = useRef(false); // an upload was picked, so the first scenario must not replace it

  const run = useCallback(
    (id: ScenarioId, application: string | null, useCache = true) => {
      setDecisions({});
      void start({
        scenario_id: id,
        application_id: application,
        execution_mode: "parallel",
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
        if (!chose.current) run(first.id, null);
      },
      (reason) => {
        if (!controller.signal.aborted) fail(reason instanceof Error ? reason.message : "Could not load scenarios.");
      },
    );
    return () => controller.abort();
  }, [attempt, fail, run]);

  useEffect(() => {
    if (api.mode === "sample") return;
    const controller = new AbortController();
    listUploads(controller.signal).then(setUploads, (reason) => {
      if (controller.signal.aborted) return;
      const message = reason instanceof Error ? reason.message : "Uploads could not be listed.";
      setUploads({ available: false, reason: message, uploads: [] });
    });
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    const controller = new AbortController();
    api.evaluation(controller.signal).then(
      (report) => setHeldOut(report.trained_models?.held_out_jobs ?? null),
      () => {}, // without a report the page says nothing about training
    );
    return () => controller.abort();
  }, [attempt]);

  /**
   * Whether the models trained on a dataset application. The backend holds out each scenario's default
   * (app/utils/scenarios.py), or nothing when it serves the models trained on everything.
   */
  const trainedOn = (id: string) => {
    if (isUpload(id) || heldOut === null) return null;
    if (heldOut === 0) return true;
    if (heldOut !== scenarios.length) return null;
    return !scenarios.some((s) => s.default_application_id === id);
  };
  const training = (id: string) => ({ true: " · used in training", false: " · new to the models", null: "" })[`${trainedOn(id)}`];

  const scenario = uploadId || liveId ? undefined : scenarios.find((s) => s.id === scenarioId);
  const stored = uploads?.uploads ?? [];
  const nameOf = (id: string) => stored.find((u) => u.id === id)?.name;

  /** Uploads run like any application. The backend files them under "normal", which says nothing about them. */
  const runUpload = (id: string, useCache = true) => {
    chose.current = true;
    setLiveId(null);
    setUploadId(id);
    run("normal", id, useCache);
  };

  const uploaded = (upload: Upload) => {
    setUploads((current) => ({
      available: true,
      reason: null,
      uploads: [upload, ...(current?.uploads ?? []).filter((u) => u.id !== upload.id)],
    }));
    setUploadOpen(false);
    runUpload(upload.id);
  };

  /** The analysis a live alert started; "Run analysis" then analyses everything received so far. */
  const openLive = (alert: LiveAlert) => {
    chose.current = true;
    setUploadId(null);
    setLiveId(alert.application_id);
    setDecisions({});
    void start(
      { scenario_id: "live", application_id: alert.application_id, execution_mode: "parallel", use_cache: true },
      alert.run_id,
    );
  };

  const runSelected = () =>
    liveId
      ? run("live", liveId, false)
      : uploadId
        ? runUpload(uploadId, false)
        : run(scenarioId, applicationId, false);

  const openEvidence = (ids: string[], title: string) => {
    const unique = [...new Set(ids)];
    const lines = unique.flatMap((id) => result?.evidence_events[id] ?? []);
    setInspection({ title, lines, missing: unique.length - lines.length });
  };

  const decide = async (id: string, decision: "approved" | "dismissed") => {
    if (!result) return;
    await apiFor(result.application_id).decide(id, { run_id: result.run_id, decision });
    setDecisions((current) => ({ ...current, [id]: decision }));
  };

  const shown = result && {
    ...result,
    recommendations: result.recommendations.map((r) => ({ ...r, decision: decisions[r.id] ?? r.decision })),
  };

  const retry = () => {
    if (liveId || uploadId || scenarios.length) runSelected();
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
        <LiveAlerts onOpen={openLive} openRunId={result?.scenario_id === "live" ? result.run_id : null} />
        <div className="ct-runbar">
          <fieldset className="ct-segmented" disabled={!scenarios.length && !stored.length}>
            <legend className="ct-hidden">Scenario</legend>
            {scenarios.map((s) => (
              <label key={s.id}>
                <input
                  type="radio"
                  name="scenario"
                  checked={!uploadId && !liveId && s.id === scenarioId}
                  onChange={() => {
                    setUploadId(null);
                    setLiveId(null);
                    setScenarioId(s.id);
                    setApplicationId(null);
                    run(s.id, null);
                  }}
                />
                <span>{s.label}</span>
              </label>
            ))}
            {liveId && (
              <label>
                <input type="radio" name="scenario" checked readOnly />
                <span>Live: {liveId.replace("application_", "App ")}</span>
              </label>
            )}
            {stored.length > 0 && (
              <label>
                <input type="radio" name="scenario" checked={uploadId !== null && !liveId} onChange={() => runUpload(stored[0].id)} />
                <span>Uploaded logs</span>
              </label>
            )}
          </fieldset>
          <div className="ct-run-options">
            <button
              type="button"
              className="ct-button-quiet"
              disabled={api.mode === "sample"}
              title={api.mode === "sample" ? "Uploading needs the live backend" : undefined}
              onClick={() => setUploadOpen(true)}
            >
              <Icon name="upload" />
              Upload logs
            </button>
            {uploadId && (
              <label>
                <span className="ct-hidden">Uploaded logs</span>
                <select className="ct-upload-select" value={uploadId} onChange={(event) => runUpload(event.target.value)}>
                  {stored.map((u) => (
                    <option key={u.id} value={u.id}>{u.name}</option>
                  ))}
                </select>
              </label>
            )}
            {scenario && scenario.application_ids.length > 1 && (
              <label>
                <span className="ct-hidden">Application</span>
                <select
                  value={applicationId ?? scenario.default_application_id}
                  onChange={(event) => {
                    setApplicationId(event.target.value);
                    run(scenarioId, event.target.value);
                  }}
                >
                  {scenario.application_ids.map((id) => (
                    <option key={id} value={id}>{id.replace("application_", "App ") + training(id)}</option>
                  ))}
                </select>
              </label>
            )}
            <button
              type="button"
              className="ct-button"
              disabled={loading || (!uploadId && !liveId && !scenarios.length)}
              onClick={runSelected}
            >
              <Icon name="run" />
              {loading ? "Analysing…" : "Run analysis"}
            </button>
          </div>
        </div>

        <Pipeline agents={agents} result={loading ? null : result} />

        {analysing && request && (
          <AnalysisScreen
            key={runNumber}
            agents={agents}
            activity={activity}
            application={
              (isUpload(request.application_id) ? nameOf(request.application_id!) : request.application_id) ??
              scenarios.find((s) => s.id === request.scenario_id)?.default_application_id ??
              "the logs"
            }
            startedAt={startedAt}
            wallMs={!loading && result ? result.timings.wall_ms : null}
          />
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
            {(stored.find((u) => u.id === shown.application_id)?.skipped.length ?? 0) > 0 && (
              <p className="ct-notice">
                Left out because they hold no Hadoop log lines:{" "}
                {stored.find((u) => u.id === shown.application_id)!.skipped.join(", ")}
              </p>
            )}
            {trainedOn(shown.application_id) && (
              <p className="ct-notice">
                The models trained on this application, so this result is likely better than they would manage on new
                logs.
              </p>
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
              {isUpload(shown.application_id)
                ? `Uploaded logs: ${nameOf(shown.application_id) ?? shown.application_id}`
                : shown.application_id.replace("application_", "Application ")}
              {" · "}{shown.summary.services.length} services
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
      <UploadSheet
        open={uploadOpen}
        uploads={uploads}
        onClose={() => setUploadOpen(false)}
        onUploaded={uploaded}
        onSelect={(id) => {
          setUploadOpen(false);
          runUpload(id);
        }}
      />
    </div>
  );
}
