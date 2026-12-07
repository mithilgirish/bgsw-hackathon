# Architecture Decisions

## Parser (Agent 1)
- **Choice:** one regex for parent lines; every other line joins the parent event. Template IDs from Drain3 fitted offline and used match-only.
- **Alternative Rejected:** one event per line (54% of lines are stack-trace fragments with no timestamp or level).
- **Failure Mode:** a source with another timestamp format yields no events and the run fails loudly; such sources need their own adapter.
- **Measured Metric/Latency:** 394,310 lines (213,414 continuation) -> 180,896 events in 4.4s for all 55 applications, single process, without a fitted Drain3 state.

## Silent-task watchdog (Agent 2)
- **Choice:** alarm when a RUNNING task attempt reports no progress for 30s (Medium) or 60s (High). Causal, so it works for `as_of` replay.
- **Alternative Rejected:** extrapolating the error rate (most runs have few warnings before the first failure message).
- **Failure Mode:** slow but healthy tasks raise false alarms (2 of 11 normal runs at 30s, 0 at 60s); unavailable without an application-master log.
- **Measured Metric/Latency:** at 30s, 38 of 43 failed runs alarm; 19 of 24 alarms with a later failure message came first, median 224s. All runs used, no hold-out.

## Orchestrator (LangGraph)
- **Choice:** ingestion -> [anomaly || metrics] -> findings, with a join barrier and a sequential mode for comparison.
- **Alternative Rejected:** claiming a parallel speed-up.
- **Failure Mode:** ingestion is about 90% of run time and Python threads share the GIL, so fan-out does not help yet.
- **Measured Metric/Latency:** end-to-end 70-550ms per demo application; parallel was no faster than sequential (single runs, warm process).
