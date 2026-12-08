# LogPulse Hadoop demo node

This Windows PC runs Hadoop and forwards container syslogs. The LogPulse API runs on the Linux laptop. The Compose file pins the Apache Hadoop image to 3.4.2 and starts one NameNode, one DataNode, one ResourceManager and two NodeManagers. Hadoop and mock receiver ports stay on the Compose network.

## Start and run

1. Enable AMD SVM in BIOS, enable WSL 2, and start Docker Desktop in Linux container mode. Run `docker info --format '{{.OSType}}'` and check that it prints `linux`. The running services have a combined memory limit of 5.25 GiB. Leave headroom for Windows and Docker's VM, and check actual usage with `docker stats --no-stream`.
2. Open PowerShell in `infra/hadoop`. Copy `.env.example` to `.env` and set a local `LOGPULSE_TOKEN`. Leave the URL at `http://mock:8091` for local testing. Compose volumes keep HDFS, NodeManager logs and the sender checkpoints between restarts.
3. Run the scripts below in order. Both demos use the shipped MapReduce SleepJob with a 210s map task. A successful run validates the Hadoop syslog headers and saves the sample. Check the copied samples for private contents before staging them.

```powershell
.\scripts\start.ps1
.\scripts\run-normal.ps1
.\scripts\run-fault.ps1
.\scripts\stop.ps1
```

The fault script restarts the demo ResourceManager with a 180s NodeManager expiry, pauses the worker with a running task for 130s, and checks the actual gap in the ApplicationMaster log for that task attempt. The standard 60s expiry ended the task after 74.1s of silence in a real run, before the 120s watchdog could fire. Let other jobs finish before running the fault script. It restores the 60s setting on exit. If an interrupted terminal leaves a worker paused, unpause the affected worker in Docker Desktop and run `docker compose up -d --no-deps resourcemanager` from a new PowerShell window to restore the default. The MapReduce task timeout retains its 600s default. Finished logs are retained locally for six hours.

## Check delivery and connect the laptop

For a 30s transport test using local fixture logs, run `python -B scripts/test_transport.py`. This checks authentication, the 500-line limit, partial lines, outage, lost acknowledgement and restart, then compares SHA-256 hashes. To repeat with real logs, start a normal job and run the following in a second PowerShell window in `infra/hadoop` while the job is running.

```powershell
docker compose --profile mock stop mock
Start-Sleep -Seconds 30
docker compose --profile mock start mock
```

After the run finishes and the sender catches up, compare each exported sample's SHA-256 with its matching `received/<application_id>/<container_id>.log` using `Get-FileHash`.

To send to the laptop instead of the mock, stop the local stack and set in `.env`:

- `LOGPULSE_URL=http://<laptop-ip>:8100`: the laptop's `LIVE_LISTEN` port. It serves only the ingest route; the
  rest of the LogPulse API stays private to the laptop.
- `LOGPULSE_TOKEN`: the same value as the laptop's `LIVE_TOKEN`.

On the laptop, set `LIVE_LISTEN=0.0.0.0:8100` and `LIVE_TOKEN` in its `.env`, restart the backend, and allow this
PC through its firewall (`sudo ufw allow from <pc-ip> to any port 8100 proto tcp`). Then run `.\scripts\start.ps1 -Live`
and `docker compose exec -T sender python /demo/inspect_logs.py connect` to test TCP reachability from the sender.
When running a demo, check `docker compose logs sender`. The laptop's dashboard lists the job within one check
(30 s), and the fault demo raises a "Silent task" alert that opens the agents' analysis.

Positions are saved per receiver URL. The receiver must handle retransmitted batches after a lost response, using `first_line` to avoid duplicate writes and confirming the full submitted range with `received` and `next_line`. The sender expects append-only UTF-8 Hadoop syslogs with LF line endings. Keep the log volumes and receiver state while testing retries.
