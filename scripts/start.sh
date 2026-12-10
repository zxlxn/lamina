#!/usr/bin/env zsh
set -euo pipefail
unsetopt BG_NICE 2>/dev/null || true

ROOT_DIR="${0:A:h:h}"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
UVICORN_BIN="$ROOT_DIR/.venv/bin/uvicorn"

if [[ ! -x "$UVICORN_BIN" ]]; then
  echo "Error: Python virtualenv uvicorn not found at $UVICORN_BIN" >&2
  exit 1
fi

if [[ ! -f "$FRONTEND_DIR/package.json" ]]; then
  echo "Error: Frontend package.json not found at $FRONTEND_DIR" >&2
  exit 1
fi

clear_port() {
  local port="$1"
  local pids
  pids=("${(@f)$(lsof -ti :"$port" 2>/dev/null || true)}")
  for pid in $pids; do
    if [[ -n "$pid" ]]; then
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  if (( ${#pids[@]} > 0 )); then
    sleep 1
    pids=("${(@f)$(lsof -ti :"$port" 2>/dev/null || true)}")
    for pid in $pids; do
      if [[ -n "$pid" ]]; then
        kill -KILL "$pid" 2>/dev/null || true
      fi
    done
  fi
}

clear_port 8000
clear_port 5173

BACK_PID=""
cleanup() {
  if [[ -n "$BACK_PID" ]]; then
    kill -TERM "$BACK_PID" 2>/dev/null || true
    wait "$BACK_PID" 2>/dev/null || true
  fi
  clear_port 8000
  clear_port 5173
}
trap cleanup EXIT INT TERM

(
  cd "$BACKEND_DIR"
  exec "$UVICORN_BIN" app.main:app --reload --reload-dir app --reload-exclude 'tmp/*' --port 8000
) &
BACK_PID=$!

echo "Lamina servers starting:"
echo "  Frontend: http://localhost:5173"
echo "  Backend:  http://localhost:8000"
echo "Press Ctrl+C to stop both servers cleanly."

npm --prefix "$FRONTEND_DIR" run dev
