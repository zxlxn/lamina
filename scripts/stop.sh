#!/usr/bin/env zsh
set -euo pipefail

ROOT_DIR="${0:A:h:h}"
stopped=0

terminate_pids() {
  local label="$1"
  shift
  local pids=("$@")
  local alive=()
  for pid in $pids; do
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      kill -TERM "$pid" 2>/dev/null || true
      alive+=("$pid")
    fi
  done
  if (( ${#alive[@]} == 0 )); then
    return 0
  fi

  stopped=$((stopped + ${#alive[@]}))
  echo "Stopping $label (PIDs: ${alive[*]})..."
  sleep 2

  for pid in $alive; do
    if kill -0 "$pid" 2>/dev/null; then
      kill -KILL "$pid" 2>/dev/null || true
    fi
  done
}

port8000=("${(@f)$(lsof -ti :8000 2>/dev/null || true)}")
terminate_pids "backend (:8000)" $port8000

port5173=("${(@f)$(lsof -ti :5173 2>/dev/null || true)}")
terminate_pids "frontend (:5173)" $port5173

uvicorn_pids=("${(@f)$(pgrep -f "$ROOT_DIR/.venv/.*uvicorn app.main:app" 2>/dev/null || true)}")
terminate_pids "uvicorn reloader" $uvicorn_pids

worker_pids=("${(@f)$(pgrep -f "$ROOT_DIR/.venv/.*multiprocessing\\.spawn" 2>/dev/null || true)}")
terminate_pids "Lamina workers" $worker_pids

vite_pids=("${(@f)$(pgrep -f "$ROOT_DIR/frontend/node_modules/.*/vite" 2>/dev/null || true)}")
terminate_pids "Vite dev server" $vite_pids

if (( stopped == 0 )); then
  echo "No running Lamina backend, frontend, or worker processes found."
else
  echo "Stopped Lamina processes cleanly."
fi
