"use client";

import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { AgentTiming, RunRequest } from "@/types/contracts";
import { count, milliseconds } from "./format";
import type { Activity, AgentStates } from "./useRun";

type Agent = AgentTiming["agent"];
type State = "queued" | "running" | "completed" | "failed";

const WIDTH = 1000;
const HEIGHT = 440;
/** A run quicker than this (a cached result) never shows the screen. */
const SHOW_AFTER_MS = 250;
/** Once shown it stays long enough to be read, then holds on the finished state. */
const AT_LEAST_MS = 1200;
const HOLD_MS = 800;

const AGENTS: Record<Agent, { name: string; work: string; colour: string; icon: string }> = {
  ingestion: {
    name: "Ingestion",
    work: "Parsing the log lines",
    colour: "#50237f",
    icon: "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6",
  },
  anomaly: {
    name: "Anomaly",
    work: "Running the detectors",
    colour: "#971b87",
    icon: "M3 12h4l2.5-6 4 12 2.5-6h5",
  },
  correlation: {
    name: "Correlation",
    work: "Linking related events",
    colour: "#00629a",
    icon: "M8 7.2l8 3M7.2 8.2l3.2 7.600M16.600 13l-3.400 3.600M8 6a2 2 0 1 1-4 0 2 2 0 0 1 4 0M20 11a2 2 0 1 1-4 0 2 2 0 0 1 4 0M13.500 18a2 2 0 1 1-4 0 2 2 0 0 1 4 0",
  },
  metrics: {
    name: "Metrics",
    work: "Counting errors",
    colour: "#007bc0",
    icon: "M3 20h18M6 20v-8M12 20V5M18 20v-5",
  },
  prediction: {
    name: "Prediction",
    work: "Scoring the risk",
    colour: "#18837e",
    icon: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7.500V12l3 2",
  },
  advisor: {
    name: "Advisor",
    work: "Writing the advice",
    colour: "#00884a",
    icon: "M4 4.500h16v11.500h-9l-5 4v-4H4zM8 9h8M8 12.500h5",
  },
};

const ORDER = Object.keys(AGENTS) as Agent[];

/** What a finished agent is summed up by: one of the values it reported, and the words for it. */
const FOUND: Record<Agent, [string, string]> = {
  ingestion: ["Log events", "log events"],
  anomaly: ["Anomalous windows", "anomalous windows"],
  correlation: ["Links", "links found"],
  metrics: ["Machines", "machines checked"],
  prediction: ["Targets at risk", "targets at risk"],
  advisor: ["Actions", "actions"],
};

/** The running totals across the top, each filled in by the agent that measures it. */
const READOUTS: [string, Agent][] = [
  ["Log events", "ingestion"],
  ["Errors", "ingestion"],
  ["Warnings", "ingestion"],
  ["Containers flagged", "anomaly"],
  ["Anomalous windows", "anomaly"],
  ["Targets at risk", "prediction"],
];
const LOG_LINES = 6;

const shown = (value: number | string) => (typeof value === "number" ? count(value) : value);

/** What one line of the live log says. A partial count is only shown while that step is the current one. */
function describe(entry: Activity, current: boolean) {
  if (entry.state === "failed") return entry.message ?? "Failed";
  if (entry.state === "completed") {
    const found = Object.entries(entry.facts).map(([name, value]) => `${name.toLowerCase()} ${shown(value)}`);
    const took = entry.duration_ms != null ? `Done in ${milliseconds(entry.duration_ms)}` : "Done";
    return found.length ? `${took}: ${found.join(", ")}` : took;
  }
  const step = entry.step ?? "Started";
  const { done, total } = entry;
  return done != null && total != null && (current || done === total) ? `${step}, ${count(done)} of ${count(total)}` : step;
}
const PARALLEL: Agent[] = ["anomaly", "correlation", "metrics"];

interface Graph {
  at: Record<Agent, [number, number]>;
  links: [Agent, Agent][];
}

/** The same shape as the backend's LangGraph: fan out after ingestion, join before prediction. */
const FAN_OUT: Graph = {
  at: {
    ingestion: [100, 200],
    anomaly: [380, 52],
    correlation: [380, 200],
    metrics: [380, 348],
    prediction: [660, 200],
    advisor: [900, 200],
  },
  links: [
    ...PARALLEL.map((agent): [Agent, Agent] => ["ingestion", agent]),
    ...PARALLEL.map((agent): [Agent, Agent] => [agent, "prediction"]),
    ["prediction", "advisor"],
  ],
};

const IN_TURN: Graph = {
  at: Object.fromEntries(ORDER.map((agent, i) => [agent, [85 + i * 166, 110]])) as Graph["at"],
  links: ORDER.slice(1).map((agent, i): [Agent, Agent] => [ORDER[i], agent]),
};

const finished = (state: State) => state === "completed" || state === "failed";

/**
 * How a connector looks: "waiting" until its source starts, "ready" once the source is done and the target
 * has not started, "flowing" while either end is working, and "carried" once both are done.
 */
function flowOf(from: State, to: State) {
  if (from === "queued") return "waiting";
  if (from === "running" || to === "running") return "flowing";
  if (to === "queued") return "ready";
  return "carried";
}

/** Whether the screen is up: shown for slow runs at once for requested ones, and not torn down in a flash. */
export function useAnalysisScreen(run: number, loading: boolean, failed: boolean, requested: boolean) {
  const [visible, setVisible] = useState(false);
  const since = useRef(0);

  useEffect(() => {
    if (!run) return;
    let timer: ReturnType<typeof setTimeout>;
    if (loading) {
      timer = setTimeout(
        () => {
          since.current = performance.now();
          setVisible(true);
        },
        requested ? 0 : SHOW_AFTER_MS,
      );
    } else {
      const wait = failed ? 0 : Math.max(HOLD_MS, AT_LEAST_MS - (performance.now() - since.current));
      timer = setTimeout(() => setVisible(false), wait);
    }
    return () => clearTimeout(timer);
  }, [run, loading, failed, requested]);

  return visible && !failed;
}

/** What the orchestrator is doing right now, in words. */
function narrate(states: Record<Agent, State>, mode: RunRequest["execution_mode"], done: boolean, note: string | null) {
  if (done) return "All findings are in.";
  const broken = ORDER.find((agent) => states[agent] === "failed");
  if (broken) return `The ${AGENTS[broken].name} agent failed. The others carry on.`;
  const running = ORDER.filter((agent) => states[agent] === "running");
  if (running.length > 1) return `${running.length} agents are working side by side.`;
  if (running.length === 1) return `The ${AGENTS[running[0]].name} agent is working.`;
  if (ORDER.every((agent) => states[agent] === "queued")) {
    const waiting = note ? `${note}.` : "";
    if (mode === "benchmark") return `Timing a sequential run first, so the two can be compared. ${waiting}`.trim();
    return waiting || "The orchestrator is starting the agents.";
  }
  return "The orchestrator is handing over to the next agent.";
}

export function AnalysisScreen({
  agents,
  activity,
  mode,
  application,
  startedAt,
  wallMs,
}: {
  agents: AgentStates;
  activity: Activity[];
  mode: RunRequest["execution_mode"];
  application: string;
  startedAt: number;
  /** Set once the result has arrived. */
  wallMs: number | null;
}) {
  const done = wallMs !== null;
  const [now, setNow] = useState(startedAt);

  useEffect(() => {
    if (done) return;
    const timer = setInterval(() => setNow(performance.now()), 100);
    return () => clearInterval(timer);
  }, [done]);

  const states = Object.fromEntries(
    ORDER.map((agent) => [agent, done ? (agents[agent]?.state === "failed" ? "failed" : "completed") : (agents[agent]?.state ?? "queued")]),
  ) as Record<Agent, State>;
  const complete = ORDER.filter((agent) => finished(states[agent])).length;
  const graph = mode === "sequential" ? IN_TURN : FAN_OUT;

  /** The line under an agent's name: what it will do, is doing, or found. */
  const doing = (agent: Agent) => {
    const event = agents[agent];
    if (states[agent] === "running") return event?.step ?? "Starting";
    const [fact, words] = FOUND[agent];
    const value = event?.facts[fact];
    return states[agent] === "completed" && value !== undefined ? `${shown(value)} ${words}` : AGENTS[agent].work;
  };

  const time = (agent: Agent) => {
    const event = agents[agent];
    if (states[agent] === "queued") return "Waiting";
    if (states[agent] === "running") {
      const elapsed = milliseconds(Math.max(0, now - (event?.seenAt ?? now)));
      return event?.done != null && event.total != null ? `${count(event.done)} of ${count(event.total)}, ${elapsed}` : elapsed;
    }
    if (states[agent] === "failed") return "Failed";
    return event?.duration_ms != null ? milliseconds(event.duration_ms) : "Done";
  };

  return (
    <section className="ct-live" data-done={done || undefined} aria-label="Analysis in progress">
      <header className="ct-live-head">
        <div>
          <h2>{done ? "Analysis complete" : `Analysing ${application.replace("application_", "application ")}`}</h2>
          <p role="status">{narrate(states, mode, done, agents.ingestion?.step ?? null)}</p>
        </div>
        <p className="ct-live-clock">
          <strong>{milliseconds(wallMs ?? Math.max(0, now - startedAt))}</strong>
          <span>
            {complete} of {ORDER.length} agents done
          </span>
        </p>
      </header>

      <dl className="ct-live-readouts">
        {READOUTS.map(([name, agent]) => {
          const value = agents[agent]?.facts[name];
          return (
            <div key={name} style={{ "--agent": AGENTS[agent].colour } as CSSProperties}>
              <dt>{name}</dt>
              <dd data-empty={value === undefined || undefined}>{value === undefined ? "–" : shown(value)}</dd>
            </div>
          );
        })}
      </dl>

      <div className={`ct-live-stage ${mode === "sequential" ? "ct-live-turns" : ""}`}>
        <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} preserveAspectRatio="none" aria-hidden="true">
          <defs>
            <linearGradient id="ct-live-spectrum" gradientUnits="userSpaceOnUse" x1="60" y1="0" x2="940" y2="0">
              {ORDER.map((agent, i) => (
                <stop key={agent} offset={i / (ORDER.length - 1)} stopColor={AGENTS[agent].colour} />
              ))}
            </linearGradient>
          </defs>
          {graph.links.map(([from, to]) => {
            const [x1, y1] = graph.at[from];
            const [x2, y2] = graph.at[to];
            const middle = (x1 + x2) / 2;
            const path = `M${x1} ${y1} C${middle} ${y1} ${middle} ${y2} ${x2} ${y2}`;
            const flow = flowOf(states[from], states[to]);
            return (
              <g key={`${from}-${to}`} className={`ct-live-link ct-live-link-${flow}`}>
                <path d={path} />
                <path d={path} className="ct-live-current" />
              </g>
            );
          })}
        </svg>

        <ol>
          {ORDER.map((agent) => (
            <li
              key={agent}
              className={`ct-live-agent ct-live-${states[agent]}`}
              style={
                {
                  "--agent": AGENTS[agent].colour,
                  left: `${(graph.at[agent][0] / WIDTH) * 100}%`,
                  top: `${(graph.at[agent][1] / HEIGHT) * 100}%`,
                } as CSSProperties
              }
            >
              <span className="ct-live-disc" aria-hidden="true">
                <svg viewBox="0 0 24 24">
                  <path d={AGENTS[agent].icon} />
                </svg>
                {finished(states[agent]) && (
                  <svg viewBox="0 0 16 16" className="ct-live-mark">
                    <path d={states[agent] === "failed" ? "M5 5l6 6M11 5l-6 6" : "M4 8.500l2.600 2.600L12 5.500"} />
                  </svg>
                )}
              </span>
              <strong>{AGENTS[agent].name}</strong>
              <span className="ct-live-work">{doing(agent)}</span>
              <span className="ct-live-time">
                <span className="ct-hidden">{states[agent]}, </span>
                {time(agent)}
              </span>
              {states[agent] === "running" && !!agents[agent]?.total && (
                <span className="ct-live-meter" aria-hidden="true">
                  <i style={{ width: `${(100 * (agents[agent]?.done ?? 0)) / (agents[agent]?.total ?? 1)}%` }} />
                </span>
              )}
            </li>
          ))}
        </ol>
      </div>

      <div
        className="ct-live-progress"
        role="progressbar"
        aria-label="Agents finished"
        aria-valuemin={0}
        aria-valuemax={ORDER.length}
        aria-valuenow={complete}
      >
        <span style={{ clipPath: `inset(0 ${100 - (complete / ORDER.length) * 100}% 0 0)` }} />
      </div>

      <div className="ct-live-log">
        <h3>Live activity</h3>
        <ol>
          {activity
            .slice(-LOG_LINES)
            .reverse()
            .map((entry) => (
              <li key={entry.key} style={{ "--agent": AGENTS[entry.agent].colour } as CSSProperties}>
                <time>{(entry.afterMs / 1000).toFixed(1)} s</time>
                <strong>{AGENTS[entry.agent].name}</strong>
                <span>
                  {describe(entry, entry.state === "running" && agents[entry.agent]?.step === entry.step && !done)}
                </span>
              </li>
            ))}
        </ol>
      </div>
    </section>
  );
}
