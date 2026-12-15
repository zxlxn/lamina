#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
VENV_DIR="$ROOT_DIR/.venv"
BACKEND_REQ="$ROOT_DIR/backend/requirements.txt"
FRONTEND_DIR="$ROOT_DIR/frontend"
ONNX_SCRIPT="$ROOT_DIR/backend/scripts/download_basic_pitch_onnx.py"

if command -v python3.11 >/dev/null 2>&1; then
  PYTHON_BIN="python3.11"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
  PY_VER="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  if [[ "$PY_VER" != "3.11" ]]; then
    echo "Warning: Python 3.11 is recommended (found Python $PY_VER)." >&2
  fi
else
  echo "Error: Python 3.11+ is required but was not found on PATH." >&2
  exit 1
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "Error: Node.js / npm is required (Node.js 18+)." >&2
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "Warning: ffmpeg was not found on PATH. Install it (e.g. 'brew install ffmpeg' on macOS or 'sudo apt install ffmpeg' on Linux) before running audio exports." >&2
fi

if [[ ! -d "$VENV_DIR" ]]; then
  echo "Creating Python virtual environment at .venv using $PYTHON_BIN..."
  "$PYTHON_BIN" -m venv "$VENV_DIR"
else
  echo "Using existing virtual environment at .venv."
fi

VENV_PY="$VENV_DIR/bin/python"
echo "Installing backend Python dependencies..."
"$VENV_PY" -m pip install --upgrade pip
"$VENV_PY" -m pip install -r "$BACKEND_REQ"

echo "Installing frontend Node.js dependencies..."
npm --prefix "$FRONTEND_DIR" install

if [[ -f "$ONNX_SCRIPT" ]]; then
  echo "Downloading optional Spotify Basic Pitch ONNX model (nmp.onnx)..."
  if ! "$VENV_PY" "$ONNX_SCRIPT"; then
    echo "Notice: Basic Pitch ONNX download did not complete; Dettato HD and DSP fallback remain available." >&2
  fi
fi

echo ""
echo "Setup complete."
echo "Start Lamina locally with: ./scripts/start.sh"
