from __future__ import annotations

import importlib.util
import logging
import math
import os
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from app.config import (
    Settings,
    configure_torch_runtime,
    resolve_ffmpeg_bin,
    resolve_torch_device,
)
from app.schemas import STEM_NAMES, SeparationEngineId, StemName
from app.services.separation.base import (
    ProgressCallback,
    SeparationEngine,
    cleanup_memory,
    decode_audio_stereo_f32,
    write_stem_wav_atomic,
)
from app.services.separation.htdemucs_engine import Htdemucs6sEngine

UnitProgressCallback = Callable[[float, str, int, int, float], None]

logger = logging.getLogger(__name__)

_STEM_ALIAS_MATCHERS: tuple[tuple[StemName, tuple[str, ...]], ...] = (
    ("vocals", ("vocal",)),
    ("drums", ("drum",)),
    ("bass", ("bass",)),
    ("guitar", ("guitar",)),
    ("piano", ("piano", "keys")),
    ("other", ("other", "inst", "accomp")),
)


class BsRoformerSwEngine(SeparationEngine):
    """Single-pass 6-stem BS-RoFormer-SW engine via audio-separator with safe HTDemucs 6s fallback."""

    engine_id: SeparationEngineId = "bs_roformer_sw"
    MODEL_FILENAME = "BS-Roformer-SW.ckpt"

    def __init__(self) -> None:
        self.fallback_used: bool = False
        self.fallback_reason: str | None = None

    def is_available(self) -> bool:
        return importlib.util.find_spec("audio_separator") is not None

    def unavailable_reason(self) -> str:
        if self.is_available():
            return ""
        return (
            "Optional package 'audio-separator' is not installed "
            "(auto-fallback to htdemucs_6s)."
        )

    def _model_cache_dir(self) -> Path:
        settings = Settings()
        model_dir = settings.tmp_dir / "models" / "audio_separator"
        model_dir.mkdir(parents=True, exist_ok=True)
        return model_dir

    def _match_stem_file(self, stem: StemName, generated: list[Path]) -> Path | None:
        aliases = next((keys for name, keys in _STEM_ALIAS_MATCHERS if name == stem), (stem,))
        for path in generated:
            low = path.name.lower()
            if f"({stem})" in low or f"_{stem}." in low or f"-{stem}." in low:
                return path
        for path in generated:
            low = path.name.lower()
            if any(alias in low for alias in aliases) and "no_" not in low:
                return path
        return None

    def _fallback_htdemucs(
        self,
        reason: str,
        audio_path: Path,
        output_dir: Path,
        on_progress: ProgressCallback | None,
        on_unit_progress: UnitProgressCallback | None,
        ffmpeg_bin: str,
    ) -> dict[StemName, Path]:
        self.fallback_used = True
        self.fallback_reason = reason
        logger.warning(
            "BsRoformerSwEngine unavailable or failed (%s); falling back safely to htdemucs_6s",
            reason,
        )
        cleanup_memory()
        ht_engine = Htdemucs6sEngine()
        return ht_engine.separate(
            audio_path=audio_path,
            output_dir=output_dir,
            on_progress=on_progress,
            on_unit_progress=on_unit_progress,
            ffmpeg_bin=ffmpeg_bin,
        )

    def separate(
        self,
        audio_path: Path,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        on_unit_progress: UnitProgressCallback | None = None,
        ffmpeg_bin: str = "ffmpeg",
    ) -> dict[StemName, Path]:
        self.fallback_used = False
        self.fallback_reason = None

        device = configure_torch_runtime(resolve_torch_device())

        if not self.is_available():
            return self._fallback_htdemucs(
                self.unavailable_reason(),
                audio_path,
                output_dir,
                on_progress,
                on_unit_progress,
                ffmpeg_bin,
            )

        output_dir.mkdir(parents=True, exist_ok=True)
        model_cache_dir = self._model_cache_dir()

        resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
        ffmpeg_parent = Path(resolved_ffmpeg).parent
        if ffmpeg_parent.is_dir():
            cur_path = os.environ.get("PATH", "")
            path_parts = cur_path.split(os.pathsep) if cur_path else []
            parent_str = str(ffmpeg_parent)
            if not path_parts or path_parts[0] != parent_str:
                filtered = [p for p in path_parts if p and p != parent_str]
                os.environ["PATH"] = os.pathsep.join([parent_str, *filtered])

        def _run_with_heartbeat(
            fn: Callable[[], object],
            stage: str,
            min_pct: float,
            max_pct: float,
        ) -> object:
            if on_progress is None:
                return fn()
            stop_evt = threading.Event()
            started_ts = time.monotonic()
            on_progress(min_pct, stage)

            def _beat() -> None:
                span = max(0.5, max_pct - min_pct)
                while not stop_evt.wait(1.2):
                    elapsed = time.monotonic() - started_ts
                    frac = 1.0 - math.exp(-elapsed / 14.0)
                    pct = round(min(max_pct - 0.5, min_pct + span * frac), 1)
                    on_progress(pct, stage)

            thread = threading.Thread(target=_beat, daemon=True, name="bs-roformer-hb")
            thread.start()
            try:
                return fn()
            finally:
                stop_evt.set()
                thread.join(timeout=1.5)

        try:
            from audio_separator.separator import Separator  # type: ignore[import-not-found]

            if on_progress:
                on_progress(18.0, "loading_model")

            model_cached = (model_cache_dir / self.MODEL_FILENAME).is_file()
            load_stage = "loading_model" if model_cached else "downloading_model"

            with tempfile.TemporaryDirectory(prefix="lamina_bs_roformer_") as work_dir_str:
                work_dir = Path(work_dir_str)
                separator = Separator(
                    output_dir=str(work_dir),
                    output_format="WAV",
                    model_file_dir=str(model_cache_dir),
                    use_autocast=(device == "cuda"),
                )
                _run_with_heartbeat(
                    lambda: separator.load_model(model_filename=self.MODEL_FILENAME),
                    stage=load_stage,
                    min_pct=20.0,
                    max_pct=40.0,
                )

                raw_generated = _run_with_heartbeat(
                    lambda: separator.separate(str(audio_path)),
                    stage="separating_stems",
                    min_pct=42.0,
                    max_pct=80.0,
                )
                generated_files = [Path(p) for p in raw_generated]  # type: ignore[arg-type]
                del separator
                cleanup_memory()

                matched: dict[StemName, Path] = {}
                for stem in STEM_NAMES:
                    src = self._match_stem_file(stem, generated_files)
                    if src is None or not src.exists():
                        raise RuntimeError(
                            f"BS-RoFormer-SW output missing stem '{stem}' in {generated_files}"
                        )
                    matched[stem] = src

                if on_progress:
                    on_progress(82.0, "writing_stems")

                output_paths: dict[StemName, Path] = {}
                for stem in STEM_NAMES:
                    target = output_dir / f"{stem}.wav"
                    shutil.move(str(matched[stem]), str(target))
                    arr = decode_audio_stereo_f32(
                        target, target_sr=44100, ffmpeg_bin=ffmpeg_bin
                    )
                    write_stem_wav_atomic(target, arr, samplerate=44100)
                    del arr
                    output_paths[stem] = target
                    cleanup_memory()

            return output_paths
        except Exception as exc:
            return self._fallback_htdemucs(
                f"{type(exc).__name__}: {exc}",
                audio_path,
                output_dir,
                on_progress,
                on_unit_progress,
                ffmpeg_bin,
            )
