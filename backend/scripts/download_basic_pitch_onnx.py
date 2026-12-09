#!/usr/bin/env python3
"""Download the official Apache-2.0 Spotify Basic Pitch ONNX model (nmp.onnx)
for offline/CoreML execution without installing TensorFlow.
"""
from __future__ import annotations

import argparse
import os
import sys
import urllib.request
import uuid
from pathlib import Path

DEFAULT_ONNX_URL = (
    "https://raw.githubusercontent.com/spotify/basic-pitch/main/"
    "basic_pitch/saved_models/icassp_2022/nmp.onnx"
)
DEFAULT_OUTPUT_PATH = Path.home() / ".cache" / "lamina" / "models" / "nmp.onnx"
MIN_EXPECTED_BYTES = 100 * 1024


def download_model(url: str, output_path: Path, force: bool = False) -> Path:
    if output_path.exists() and not force:
        size = output_path.stat().st_size
        if size >= MIN_EXPECTED_BYTES:
            print(f"Model already present at {output_path} ({size} bytes)")
            return output_path

    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_name(f".{output_path.name}.{uuid.uuid4().hex}.tmp")

    print(f"Downloading Basic Pitch ONNX model from {url} -> {output_path}")
    try:
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
        if len(data) < MIN_EXPECTED_BYTES:
            raise RuntimeError(
                f"Downloaded file unexpectedly small ({len(data)} bytes); aborting."
            )
        tmp_path.write_bytes(data)
        os.replace(tmp_path, output_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()

    print(f"Successfully saved {output_path} ({output_path.stat().st_size} bytes)")
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Download Spotify Basic Pitch nmp.onnx for Lamina (zero TensorFlow)."
    )
    parser.add_argument("--url", default=DEFAULT_ONNX_URL, help="Source URL for nmp.onnx")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Destination path (default: ~/.cache/lamina/models/nmp.onnx)",
    )
    parser.add_argument("--force", action="store_true", help="Re-download even if present")
    args = parser.parse_args()

    try:
        download_model(url=args.url, output_path=args.output.expanduser(), force=args.force)
    except Exception as exc:
        print(f"Download failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
