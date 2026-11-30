#!/usr/bin/env bash
# Start FoamFlow Studio. Usage: ./gui/run.sh [port]
set -e
cd "$(dirname "$0")/.." || exit 1
PORT="${1:-8000}"
HOST="${HOST:-0.0.0.0}"
PY="${PYTHON:-python3}"
exec "$PY" -m uvicorn gui.backend.server:app --host "$HOST" --port "$PORT" --log-level warning
