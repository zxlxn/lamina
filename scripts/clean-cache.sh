#!/usr/bin/env zsh
set -euo pipefail

ROOT_DIR="${0:A:h:h}"
TMP_DIR="$ROOT_DIR/tmp"

active_8000=("${(@f)$(lsof -ti :8000 2>/dev/null || true)}")
active_5173=("${(@f)$(lsof -ti :5173 2>/dev/null || true)}")

if (( ${#active_8000[@]} > 0 || ${#active_5173[@]} > 0 )); then
  echo "Error: Lamina server is currently running (ports 8000/5173)." >&2
  echo "Please run ./scripts/stop.sh first before cleaning cache." >&2
  exit 1
fi

mkdir -p "$TMP_DIR/cache" "$TMP_DIR/jobs" "$TMP_DIR/exports" "$TMP_DIR/uploads"

before_kb=$(du -sk "$TMP_DIR" | awk '{print $1}')
before_human=$(du -sh "$TMP_DIR" | awk '{print $1}')

for sub in cache jobs exports uploads; do
  target="$TMP_DIR/$sub"
  if [[ -d "$target" ]]; then
    find "$target" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
  fi
done

after_kb=$(du -sk "$TMP_DIR" | awk '{print $1}')
freed_kb=$(( before_kb - after_kb ))
if (( freed_kb < 0 )); then
  freed_kb=0
fi
freed_mb=$(awk -v kb="$freed_kb" 'BEGIN { printf "%.2f", kb / 1024.0 }')

echo "Cleaned Lamina tmp directories (cache, jobs, exports, uploads)."
echo "Before: $before_human -> Freed: ${freed_mb} MB"
