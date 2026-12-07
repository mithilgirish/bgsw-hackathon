#!/usr/bin/env bash
# Build and run the whole app locally:  ./scripts/start.sh   (Ctrl+C stops it)
# Other ports:  PORT=3100 API_PORT=8100 ./scripts/start.sh
set -euo pipefail
cd "$(dirname "$0")/.."

PORT="${PORT:-3000}"
API_PORT="${API_PORT:-8000}"

for tool in uv node npm curl; do
  command -v "$tool" >/dev/null || { echo "Missing '$tool'. Install it and run again." >&2; exit 1; }
done
for port in "$PORT" "$API_PORT"; do
  if (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    echo "Port $port is already in use. Stop what is running there, or set PORT / API_PORT." >&2
    exit 1
  fi
done

echo "==> Python packages"
uv sync --extra cursor --quiet
echo "==> Data"
uv run python -m scripts.setup_data
report="${LOGPULSE_DATA_DIR:-data}/artifacts/evaluation_report.json"
[ -f "$report" ] || uv run python -m app.ml.evaluate_all >/dev/null
echo "==> Frontend"
[ -d frontend/node_modules ] || (cd frontend && npm ci)
(cd frontend && BACKEND_URL="http://127.0.0.1:$API_PORT" npm run build)

trap 'trap - EXIT INT TERM; kill $(jobs -p) 2>/dev/null; wait' EXIT INT TERM
echo "==> Starting the backend (loading models)"
uv run uvicorn app.main:app --port "$API_PORT" &
until curl -sf "http://127.0.0.1:$API_PORT/api/health" >/dev/null; do
  kill -0 $! 2>/dev/null || { echo "The backend did not start." >&2; exit 1; }
  sleep 1
done
(cd frontend && exec node_modules/.bin/next start -H 127.0.0.1 -p "$PORT") &
echo "==> LogPulse is at http://localhost:$PORT"
wait -n
