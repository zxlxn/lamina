from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[2]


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
