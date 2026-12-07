# Architecture Decisions

Numbers were measured on the 55 LogHub Hadoop applications. Only the four demo applications are unseen by the
default models (`app/ml/models_holdout`), so run-wide results are not an estimate of accuracy on new data.

## Parser (Agent 1)
- **Choice:** one regex for parent lines; every other line joins the parent event. Drain3 groups messages for display;
  the trained models use the published AECID template ids.
- **Alternative Rejected:** one event per line (stack-trace fragments have no timestamp or level).
- **Failure Mode:** another timestamp format yields no events and the run fails loudly.
- **Measured:** 180,896 events; rebuilt id sequences match the published ones for 978 of 978 containers.

## Silent-task watchdog (Agent 2)
- **Choice:** alarm when a RUNNING task attempt reports nothing for 120 s, twice the longest silence in a normal
  non-demo application (58 s). It uses past lines only, and counts down to Hadoop's 600 s task timeout.
- **Alternative Rejected:** 60 s, which fired on 2 more faulty runs but sits just above normal behaviour.
- **Failure Mode:** unavailable without an application-master log; silent on faults where tasks keep reporting.
- **Measured:** fires on 20 of 44 faulty runs and 0 of 11 normal runs.

## Prediction (Agent 4)
- **Choice:** keep what was knowable at the warning (`first_warning_at`, `warning_evidence`) apart from what is judged
  from the complete log (risk, failure type, `evidence`). When the job model says Low, rules alone cannot say High.
- **Alternative Rejected:** showing the final failure type as if it had been predicted. Replaying the 19 faulty runs
  that had an early warning with only the lines logged by then, the models answered "machine down" for all 19.
- **Failure Mode:** time-to-failure is usually unavailable; the warning does not name the failure type.
- **Measured:** 43 of 44 faulty runs flagged, 41 with the right type; 5 of 11 normal runs still flagged (none critical).

## Orchestrator (LangGraph)
- **Choice:** ingestion -> [anomaly || correlation || metrics] -> prediction -> advisor, in worker processes. A failed
  step makes the health "unknown", never "healthy". Timed-out work is not retried, because it cannot be cancelled.
- **Alternative Rejected:** threads (CPU-bound agents would not run together).
- **Failure Mode:** each worker holds its own copy of the models (about 500 MB each).
- **Measured:** parallel and sequential give identical results; 1.8 s (disk full) and 5.3 s (network) per run with
  warm workers, mostly the trained models, so parallelism gains little.

## Advisor (Agent 5)
- **Choice:** actions come from a fixed playbook; the LLM only explains them. Replies are treated as untrusted, bounded
  by a time budget, and may cite only the lines they were given. Healthy runs never call it.
- **Alternative Rejected:** letting the LLM choose actions or numbers.
- **Failure Mode:** claims in prose other than line ids are not verified (no Verifier agent yet).
- **Measured:** not measured against a live provider.

## Frontend to backend
- **Choice:** the browser calls `/api` on the frontend server, which proxies to the backend. Progress streams over SSE
  with `Cache-Control: no-transform`; the proxy timeout is 180 s.
- **Alternative Rejected:** calling the backend directly, which needs CORS, a public API port and an address baked
  into the browser bundle. Falling back to sample data when the backend is down, which would look like live results.
- **Failure Mode:** the backend address is fixed when the frontend is built. With the backend down the page says so.
- **Measured:** agent progress arrives as each agent finishes; a 35 s LLM reply passes (the default limit is 30 s).

## Storage and reuse
- **Choice:** one SQLite file for results, parsed lines (with full-text search), agent outputs, finding-to-line links,
  decisions and vectors (sqlite-vec). A result is looked up by a fingerprint of log files, models and settings, and a
  repeat gets the same `run_id`. The browser revalidates by ETag and keeps results in IndexedDB. Agents still pass
  data in memory; the database records it and is not the transport.
- **Alternative Rejected:** a database server (another process to run for one machine); the earlier JSON files, which
  wrote another full copy per request and could not be searched or joined.
- **Failure Mode:** one API process only (live progress is held in memory). If just the language model fails, the
  analysis is reused and the explanation retried at most every 5 minutes. Offline, the browser's copy may be out of
  date, and says when it was saved.
- **Measured:** results identical to the previous code for all four scenarios in both modes, with analysis time
  within a few percent. A repeat is answered in about 30 ms (it took 0.8 to 5.5 s to compute). 8 analyses of 4
  applications (18,223 lines) take 27 MB.

