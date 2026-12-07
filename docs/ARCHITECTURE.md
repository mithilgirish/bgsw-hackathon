# Architecture Decisions

## Parser (Agent 1)
- **Choice:** one regex for parent lines; every other line joins the parent event. Template IDs from Drain3 fitted offline and used match-only.
- **Alternative Rejected:** one event per line (54% of lines are stack-trace fragments with no timestamp or level).
- **Failure Mode:** a source with another timestamp format yields no events and the run fails loudly; such sources need their own adapter.
- **Measured Metric/Latency:** 394,310 lines (213,414 continuation) -> 180,896 events in 4.4s for all 55 applications, single process, without a fitted Drain3 state.
