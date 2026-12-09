from __future__ import annotations

import importlib.util
import shutil
import tempfile
from pathlib import Path

from app.schemas import SeparationEngineId, StemName
from app.services.separation.base import (
    ProgressCallback,
    SeparationEngine,
    cleanup_memory,
    decode_audio_stereo_f32,
    write_stem_wav_atomic,
)
from app.services.separation.htdemucs_engine import Htdemucs6sEngine


class RoformerHybridEngine(SeparationEngine):
    """Optional RoFormer (audio-separator) + htdemucs_6s hybrid engine."""

    engine_id: SeparationEngineId = "roformer_hybrid"
    ROFORMER_MODEL = "model_bs_roformer_ep_317_sdr_12.9755.ckpt"

    def is_available(self) -> bool:
        return importlib.util.find_spec("audio_separator") is not None

    def unavailable_reason(self) -> str:
        if self.is_available():
            return ""
        return (
            "Optional package 'audio-separator' is not installed. "
            "Install via: pip install -r backend/requirements-roformer.txt"
        )

    def separate(
        self,
        audio_path: Path,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        ffmpeg_bin: str = "ffmpeg",
    ) -> dict[StemName, Path]:
        if not self.is_available():
            raise RuntimeError(self.unavailable_reason())

        from audio_separator.separator import Separator  # type: ignore[import-not-found]

        output_dir.mkdir(parents=True, exist_ok=True)
        if on_progress:
            on_progress(28.0, "loading_model")

        with tempfile.TemporaryDirectory(prefix="lamina_roformer_") as work_dir_str:
            work_dir = Path(work_dir_str)
            separator = Separator(output_dir=str(work_dir), output_format="WAV")
            separator.load_model(model_filename=self.ROFORMER_MODEL)

            if on_progress:
                on_progress(45.0, "separating_stems")

            generated_files = [Path(p) for p in separator.separate(str(audio_path))]
            del separator
            cleanup_memory()

            vocals_src: Path | None = None
            instrumental_src: Path | None = None
            for file_path in generated_files:
                lower = file_path.name.lower()
                if "vocal" in lower and "instrumental" not in lower:
                    vocals_src = file_path
                elif "instrumental" in lower or "no_vocals" in lower:
                    instrumental_src = file_path

            if vocals_src is None or instrumental_src is None:
                raise RuntimeError(
                    f"RoFormer output did not contain vocals and instrumental files: {generated_files}"
                )

            vocals_target = output_dir / "vocals.wav"
            shutil.move(str(vocals_src), str(vocals_target))
            # Normalize stereo 44.1kHz WAV for consistent WebAudio/ffmpeg sync
            vocals_arr = decode_audio_stereo_f32(vocals_target, target_sr=44100, ffmpeg_bin=ffmpeg_bin)
            write_stem_wav_atomic(vocals_target, vocals_arr, samplerate=44100)
            del vocals_arr
            cleanup_memory()

            inst_dir = work_dir / "inst_stems"
            ht_engine = Htdemucs6sEngine()
            inst_stems = ht_engine.separate(
                audio_path=instrumental_src,
                output_dir=inst_dir,
                on_progress=on_progress,
                ffmpeg_bin=ffmpeg_bin,
            )

            output_paths: dict[StemName, Path] = {"vocals": vocals_target}
            for stem_name, src_path in inst_stems.items():
                if stem_name == "vocals":
                    continue
                target = output_dir / f"{stem_name}.wav"
                shutil.move(str(src_path), str(target))
                output_paths[stem_name] = target

        cleanup_memory()
        return output_paths
