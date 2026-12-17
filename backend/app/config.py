from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STATIC_MEDIA_CACHE: tuple[str, str] | None = None


def clear_media_binary_cache() -> None:
    """Reset cached static-ffmpeg executable paths (mainly for unit tests)."""
    global _STATIC_MEDIA_CACHE
    _STATIC_MEDIA_CACHE = None


def subprocess_hidden_kwargs() -> dict[str, Any]:
    """Return Windows CREATE_NO_WINDOW kwargs to suppress console flicker."""
    if sys.platform == "win32":
        return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def _resolve_static_media_pair() -> tuple[str, str] | None:
    global _STATIC_MEDIA_CACHE
    if _STATIC_MEDIA_CACHE is not None:
        return _STATIC_MEDIA_CACHE
    try:
        from static_ffmpeg.run import get_or_fetch_platform_executables_else_raise

        ffmpeg_path, ffprobe_path = get_or_fetch_platform_executables_else_raise()
        if ffmpeg_path and ffprobe_path:
            _STATIC_MEDIA_CACHE = (str(ffmpeg_path), str(ffprobe_path))
            return _STATIC_MEDIA_CACHE
    except Exception:
        return None
    return None


def _resolve_media_binary(
    kind: Literal["ffmpeg", "ffprobe"],
    configured: str | None = None,
) -> str:
    env_var = "LAMINA_FFMPEG_BIN" if kind == "ffmpeg" else "LAMINA_FFPROBE_BIN"
    candidates_to_check: list[str] = []

    if configured and configured.strip() and configured.strip() != kind:
        candidates_to_check.append(configured.strip())

    env_val = os.environ.get(env_var, "").strip()
    if env_val and env_val != kind:
        candidates_to_check.append(env_val)

    for cand in candidates_to_check:
        found = shutil.which(cand)
        if found:
            return found
        return cand

    on_path = shutil.which(kind)
    if on_path:
        return on_path

    if sys.platform == "darwin" or os.name == "posix":
        for directory in ("/opt/homebrew/bin", "/usr/local/bin"):
            candidate_path = Path(directory) / kind
            if candidate_path.is_file():
                return str(candidate_path)

    static_pair = _resolve_static_media_pair()
    if static_pair is not None:
        return static_pair[0] if kind == "ffmpeg" else static_pair[1]

    return kind


def resolve_ffmpeg_bin(configured: str | None = None) -> str:
    """Resolve ffmpeg executable via env, PATH, macOS Homebrew, or static-ffmpeg."""
    return _resolve_media_binary("ffmpeg", configured=configured)


def resolve_ffprobe_bin(configured: str | None = None) -> str:
    """Resolve ffprobe executable via env, PATH, macOS Homebrew, or static-ffmpeg."""
    return _resolve_media_binary("ffprobe", configured=configured)


def resolve_torch_device() -> Literal["cuda", "mps", "cpu"]:
    """Resolve best available PyTorch compute device: cuda -> mps -> cpu."""
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        return "cpu"

    if hasattr(torch, "cuda") and torch.cuda.is_available():
        return "cuda"
    if hasattr(torch, "backends") and hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def resolve_default_separation_engine(
    device: str | None = None,
) -> Literal["bs_roformer_sw", "htdemucs_6s"]:
    """Return high-quality BS-RoFormer-SW on GPU/MPS accelerators, else standard HTDemucs 6s."""
    dev = device if device in ("cuda", "mps", "cpu") else resolve_torch_device()
    if dev in ("cuda", "mps"):
        return "bs_roformer_sw"
    return "htdemucs_6s"


def configure_torch_runtime(
    device: str | None = None,
) -> Literal["cuda", "mps", "cpu"]:
    """Configure runtime threading/fallback flags for the active PyTorch device."""
    resolved: Literal["cuda", "mps", "cpu"]
    if device in ("cuda", "mps", "cpu"):
        resolved = device  # type: ignore[assignment]
    else:
        resolved = resolve_torch_device()

    if resolved == "mps":
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    elif resolved == "cpu":
        raw_threads = os.environ.get("LAMINA_CPU_THREADS", "").strip()
        threads: int | None = None
        if raw_threads:
            try:
                parsed = int(raw_threads)
                if parsed > 0:
                    threads = parsed
            except ValueError:
                threads = None
        if threads is None:
            threads = max(1, int((os.cpu_count() or 2) * 0.75))
        try:
            import torch  # type: ignore[import-not-found]

            torch.set_num_threads(threads)
        except Exception:
            pass

    return resolved


class Settings(BaseSettings):
    """Application settings for Lamina backend."""

    model_config = SettingsConfigDict(env_prefix="LAMINA_", extra="ignore")

    tmp_dir: Path = _REPO_ROOT / "tmp"
    max_upload_bytes: int = 150 * 1024 * 1024  # 150 MB
    max_duration_seconds: float = 600.0  # 10 minutes
    allowed_extensions: tuple[str, ...] = (".wav", ".mp3", ".flac", ".m4a")
    upload_chunk_size: int = 1024 * 1024  # 1 MB
    ffmpeg_bin: str = "ffmpeg"
    ffprobe_bin: str = "ffprobe"
    basic_pitch_onnx_path: Path = (
        Path.home() / ".cache" / "lamina" / "models" / "nmp.onnx"
    )

    @property
    def uploads_dir(self) -> Path:
        return self.tmp_dir / "uploads"

    @property
    def cache_dir(self) -> Path:
        return self.tmp_dir / "cache"

    @property
    def jobs_dir(self) -> Path:
        return self.tmp_dir / "jobs"

    @property
    def exports_dir(self) -> Path:
        return self.tmp_dir / "exports"

    def ensure_dirs(self) -> None:
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
