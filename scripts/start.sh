#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
export PROFILE_CONTROL_HOST="${PROFILE_CONTROL_HOST:-0.0.0.0}"
export PROFILE_CONTROL_PORT="${PROFILE_CONTROL_PORT:-4871}"
mkdir -p "$ROOT/data"
cd "$ROOT"
exec python3 "$ROOT/server.py"
