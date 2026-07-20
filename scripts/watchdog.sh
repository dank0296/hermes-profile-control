#!/usr/bin/env bash
# Keep Profile Control alive — safe to run from cron every minute.
set -euo pipefail
PORT="${PROFILE_CONTROL_PORT:-4871}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG="${PROFILE_CONTROL_LOG:-$ROOT/data/server.log}"
PIDFILE="$ROOT/data/server.pid"

if curl -sf --max-time 2 "http://127.0.0.1:${PORT}/api/health" >/dev/null; then
  exit 0
fi

mkdir -p "$ROOT/data"

if [[ -f "$PIDFILE" ]]; then
  old=$(cat "$PIDFILE" || true)
  if [[ -n "${old:-}" ]] && kill -0 "$old" 2>/dev/null; then
    kill "$old" 2>/dev/null || true
    sleep 1
  fi
  rm -f "$PIDFILE"
fi

export HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
export PROFILE_CONTROL_HOST="${PROFILE_CONTROL_HOST:-127.0.0.1}"
export PROFILE_CONTROL_PORT="$PORT"
nohup python3 "$ROOT/server.py" >>"$LOG" 2>&1 &
echo $! >"$PIDFILE"
sleep 1
curl -sf --max-time 3 "http://127.0.0.1:${PORT}/api/health" >/dev/null
