"use client";

import { useCallback, useRef, useState } from "react";
import { api } from "@/lib/logpulse/api";
import type { ResultPayload, RunRequest, StatusEvent } from "@/types/contracts";

export type AgentStates = Partial<Record<StatusEvent["agent"], StatusEvent>>;

interface RunState {
  loading: boolean;
  result: ResultPayload | null;
  agents: AgentStates;
  error: string | null;
}

export function useRun() {
  const [state, setState] = useState<RunState>({
    loading: true,
    result: null,
    agents: {},
    error: null,
  });
  const controller = useRef<AbortController | null>(null);

  const start = useCallback(async (request: RunRequest) => {
    controller.current?.abort();
    const current = (controller.current = new AbortController());
    setState((previous) => ({ ...previous, loading: true, agents: {}, error: null }));
    try {
      const result = await api.run(
        request,
        (event) => {
          if (!current.signal.aborted) {
            setState((s) => ({ ...s, agents: { ...s.agents, [event.agent]: event } }));
          }
        },
        current.signal,
      );
      if (!current.signal.aborted) {
        setState((s) => ({ ...s, loading: false, result }));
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
