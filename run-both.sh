#!/usr/bin/env bash
set -Eeuo pipefail

python /app/server2.py \
  --host 0.0.0.0 --port 8001 \
  --service-name "${SERVER2_SERVICE_NAME:-backend-single}" \
  --workers "${SERVER2_WORKERS:-1}" \
  --max-inflight "${SERVER2_MAX_INFLIGHT:-4}" \
  --delay-ms "${SERVER2_DELAY_MS:-250}" &
server2_pid=$!

python /app/server1.py \
  --host 0.0.0.0 --port 8000 \
  --service-name "${SERVER1_SERVICE_NAME:-gateway-single}" \
  --server2-url "${SERVER2_URL:-http://127.0.0.1:8001}" \
  --workers "${SERVER1_WORKERS:-1}" \
  --max-inflight "${SERVER1_MAX_INFLIGHT:-64}" \
  --upstream-timeout "${UPSTREAM_TIMEOUT:-30}" &
server1_pid=$!

stop_services() {
  kill -TERM "$server1_pid" "$server2_pid" 2>/dev/null || true
  wait "$server1_pid" 2>/dev/null || true
  wait "$server2_pid" 2>/dev/null || true
}
trap stop_services TERM INT

set +e
wait -n "$server1_pid" "$server2_pid"
exit_code=$?
set -e
stop_services
exit "$exit_code"

