# 5-minute demo script

Works from `http://localhost:8000/docs` today; the same steps apply once the frontend is connected.
Before presenting: start the server, run all four scenarios once (so they are cached), check
`GET /api/health`, and read `advisor_summary.provider_used` so you know which LLM is answering.

| Time | Do | Say |
|---|---|---|
| 0:00 (30s) | Show the agent diagram | Six agents: parse; then anomaly, correlation and metrics in parallel; predict; advise |
| 0:30 (60s) | `POST /run` `{"scenario_id":"disk_full","execution_mode":"benchmark","use_cache":false}`, then `/status` | Live status and timings per agent |
| 1:30 (60s) | `/results`: `anomalies`, `evidence_graph`, `root_cause` | The earliest serious event, the suspect node, the log lines behind it |
| 2:30 (45s) | `predictions` | Risk per node and service, time to failure, and what "heuristic" means |
| 3:15 (45s) | `POST /chat` "Why is this node failing?" then "What should I do?"; approve R1 | Every answer cites log lines; nothing is executed automatically |
| 4:00 (30s) | Run `machine_down`, `network_disconnection`, `normal` | The normal run stays quiet |
| 4:30 (30s) | `GET /evaluation` | Honest results and limits |

Be upfront about these, since a judge may spot them:
- The demo runs are single, chosen applications. The normal one is a quiet one; 4 of 11 normal runs raise alarms.
- Without your classifier the `machine_down` demo run is labelled network disconnection, which is wrong.
- "Predicting failure" here means flagging fault evidence; early warning is not reliable on this dataset.
- Parallel execution barely changes the runtime at this data size.
