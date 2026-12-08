"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/logpulse/api";
import type { LiveAlert, LiveStatus } from "@/types/contracts";
import { clock, humanize } from "./format";

const SHOWN = 3;
const KINDS: Record<LiveAlert["triggers"][number]["kind"], string> = {
  fault_signature: "Known fault",
  silent_task: "Silent task",
  problem_burst: "Problem burst",
};

function headline(alert: LiveAlert) {
  if (alert.state === "analysing") return `Possible incident in ${alert.application_id}: the agents are analysing it`;
  if (alert.state === "failed") return `The analysis of ${alert.application_id} failed`;
  if (alert.health === "healthy") return `${alert.application_id} was checked: no incident`;
  const what = alert.failure_type && alert.failure_type !== "none" ? humanize(alert.failure_type) : "Incident";
  return `${what}${alert.node ? ` on ${alert.node}` : ""} in ${alert.application_id}`;
}

function tone(alert: LiveAlert) {
  if (alert.state === "analysing") return "analysing";
  if (alert.state === "completed" && alert.health === "healthy") return "healthy";
  return "critical";
}

const raised = (alert: LiveAlert) => new Date(alert.raised_at).toLocaleTimeString([], { timeStyle: "medium" });

/** Live jobs from Hadoop nodes: what is being received, and alerts that open the analysis they started. */
export function LiveAlerts({ onOpen, openRunId }: { onOpen: (alert: LiveAlert) => void; openRunId: string | null }) {
  const [status, setStatus] = useState<LiveStatus | null>(null);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  // Nothing renders before the first status arrives, so reading this on the first render cannot mismatch.
  const [permission, setPermission] = useState<NotificationPermission | "unsupported">(() =>
    typeof Notification === "undefined" ? "unsupported" : Notification.permission,
  );
  const known = useRef<Set<string> | null>(null); // alerts already seen, so only new ones notify
  const [switching, setSwitching] = useState(false);
  const [switchError, setSwitchError] = useState<string | null>(null);

  const toggle = async (on: boolean) => {
    if (switching) return; // not `disabled`: that would throw keyboard focus off the switch
    setSwitching(true);
    setSwitchError(null);
    try {
      setStatus(await api.detectLive(on));
    } catch (error) {
      setSwitchError(error instanceof Error ? error.message : "Could not switch detection.");
    } finally {
      setSwitching(false);
    }
  };

  useEffect(() => {
    const controller = new AbortController();
    void api.live((next) => {
      const ids = new Set(next.alerts.map((a) => a.id));
      if (known.current && typeof Notification !== "undefined" && Notification.permission === "granted") {
        for (const alert of next.alerts) {
          if (!known.current.has(alert.id)) {
            new Notification("LogPulse alert", { body: alert.triggers.map((t) => t.detail).join("; "), tag: alert.id });
          }
        }
      }
      known.current = ids;
      setStatus(next);
    }, controller.signal);
    return () => controller.abort();
  }, []);

  if (!status?.enabled) return null;
  const alerts = status.alerts.filter((a) => !hidden.has(a.id)).slice(0, SHOWN);
  const receiving = status.applications.length;

  return (
    <section className="ct-watch" aria-label="Live Hadoop jobs">
      <p className="ct-watch-bar" role="status">
        <span className={`ct-watch-dot ${status.listening && status.detecting ? "" : "ct-watch-dot-off"}`} aria-hidden="true" />
        <strong>Live</strong>
        <button
          type="button"
          role="switch"
          aria-checked={status.detecting}
          className="ct-switch"
          aria-busy={switching}
          onClick={() => void toggle(!status.detecting)}
        >
          <span className="ct-switch-track" aria-hidden="true" />
          Detection {status.detecting ? "on" : "off"}
        </button>
        {status.listening ? ` · receiving logs on ${status.listening}` : " · not receiving (the listener did not start)"}
        {` · ${receiving} ${receiving === 1 ? "job" : "jobs"} · `}
        {status.detecting ? `checked every ${status.check_seconds} s` : "not checked: logs are kept and checked when detection is back on"}
        {switchError && <span className="ct-watch-error">{switchError}</span>}
        {status.applications.map((app) => (
          <span key={app.application_id} className="ct-watch-job">
            {app.application_id.replace("application_", "App ")}: {app.lines.toLocaleString("en-US")} lines
            {app.last_log_time && `, last at ${clock(app.last_log_time)}`}
          </span>
        ))}
        {permission === "default" && (
          <button
            type="button"
            className="ct-link"
            onClick={() => void Notification.requestPermission().then(setPermission)}
          >
            Notify me
          </button>
        )}
      </p>
      {alerts.map((alert) => (
        <article key={alert.id} className={`ct-watch-alert ct-watch-${tone(alert)}`} role="alert">
          <div>
            <h2>{headline(alert)}</h2>
            <p className="ct-muted">
              Raised at {raised(alert)} by the {status.check_seconds}-second check. The agents judge it from the logs
              received so far and analyse it again as more arrive, so the failure type can change while the job runs.
            </p>
            <ul>
              {alert.triggers.map((trigger) => (
                <li key={`${trigger.kind}-${trigger.detail}`}>
                  <strong>{KINDS[trigger.kind]}</strong>: {trigger.detail} · logged at {clock(trigger.log_time)}
                  {/* Log text is untrusted: rendered as text only. */}
                  <code>{trigger.event_line}</code>
                </li>
              ))}
            </ul>
          </div>
          <div className="ct-actions">
            <button
              type="button"
              className="ct-button"
              disabled={alert.run_id === openRunId}
              onClick={() => onOpen(alert)}
            >
              {alert.run_id === openRunId ? "Shown below" : "Open analysis"}
            </button>
            <button
              type="button"
              className="ct-button-quiet"
              onClick={() => setHidden((current) => new Set(current).add(alert.id))}
            >
              Dismiss
            </button>
          </div>
        </article>
      ))}
    </section>
  );
}
