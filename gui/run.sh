#!/usr/bin/env bash
# FoamFlow Studio — start the server (and print the URL a browser can open).
#   ./gui/run.sh            -> http://127.0.0.1:8000
#   ./gui/run.sh 9000       -> pick a port
#   HOST=0.0.0.0 ./gui/run.sh 8000   -> reachable from the network
set -euo pipefail
cd "$(dirname "$0")/.."
PORT="${1:-${PORT:-8000}}"
HOST="${HOST:-127.0.0.1}"
exec python3 -m uvicorn gui.backend.server:app --host "$HOST" --port "$PORT" "${@:2}"
