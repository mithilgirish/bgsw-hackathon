"use client";

import { useCallback, useRef, useState } from "react";
import { apiFor } from "@/lib/logpulse/api";
import type { ResultPayload, RunRequest, StatusEvent } from "@/types/contracts";

/** `seenAt` is when this state first arrived (performance.now), for the live per-agent timer. */
export type AgentStates = Partial<Record<StatusEvent["agent"], StatusEvent & { seenAt: number }>>;

/** One line of the live log: a step an agent reported. `afterMs` is when it first arrived. */
export type Activity = StatusEvent & { key: string; afterMs: number };

/** Later messages about the same step update its line, so repeats (and polling) never duplicate it. */
function record(log: Activity[], event: StatusEvent, afterMs: number): Activity[] {
  if (event.state === "queued" && !event.step) return log;
  const key = `${event.agent}|${event.state}|${event.step ?? ""}`;
  const at = log.findIndex((entry) => entry.key === key);
  return at < 0
    ? [...log, { ...event, key, afterMs }]
    : log.map((entry, i) => (i === at ? { ...event, key, afterMs: entry.afterMs } : entry));
}

interface RunState {
  loading: boolean;
  result: ResultPayload | null;
  /** When `result` is the browser's saved copy because the backend is unreachable: when it was saved. */
  savedAt: number | null;
  agents: AgentStates;
  activity: Activity[];
  error: string | null;
  /** The latest request: its number, when it started and what was asked for. */
  run: number;
  startedAt: number;
  request: RunRequest | null;
}

export function useRun() {
  const [state, setState] = useState<RunState>({
    loading: true,
    result: null,
    savedAt: null,
    agents: {},
    activity: [],
    error: null,
    run: 0,
    startedAt: 0,
    request: null,
  });
  const controller = useRef<AbortController | null>(null);

  /** Analyse `request`, or with `runId`, show that existing analysis (for example one a live alert started). */
  const start = useCallback(async (request: RunRequest, runId?: string) => {
    controller.current?.abort();
    const current = (controller.current = new AbortController());
    const startedAt = performance.now();
    setState((previous) => ({
      ...previous,
      loading: true,
      agents: {},
      activity: [],
      error: null,
      run: previous.run + 1,
      startedAt,
      request,
    }));
    try {
      const server = apiFor(request.application_id);
      const onStatus = (message: StatusEvent) => {
        // A backend older than the live progress fields leaves them out.
        const event = { ...message, facts: message.facts ?? {} };
        if (!current.signal.aborted) {
          const arrived = performance.now();
          setState((s) => {
            const before = s.agents[event.agent];
            const seenAt = before?.state === event.state ? before.seenAt : arrived;
            return {
              ...s,
              agents: { ...s.agents, [event.agent]: { ...event, seenAt } },
              activity: record(s.activity, event, arrived - startedAt),
            };
          });
        }
      };
      const { result, savedAt } = runId
        ? await server.open(runId, request, onStatus, current.signal)
        : await server.run(request, onStatus, current.signal);
      if (!current.signal.aborted) {
        setState((s) => ({ ...s, loading: false, result, savedAt }));
      }
    } catch (error) {
      if (current.signal.aborted) return;
      const message = error instanceof Error ? error.message : "The analysis failed.";
      setState((s) => ({ ...s, loading: false, result: null, error: message }));
    }
  }, []);

  const fail = useCallback((message: string) => {
    setState((s) => ({ ...s, loading: false, result: null, error: message }));
  }, []);

  // A run is only cancelled by starting another one. Next hides pages instead of
  // unmounting them, so cancelling on cleanup would leave the page stuck loading.
  return { ...state, start, fail };
}
