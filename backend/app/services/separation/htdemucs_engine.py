from __future__ import annotations

import os
from pathlib import Path

import torch

from app.schemas import STEM_NAMES, SeparationEngineId, StemName
from app.services.separation.base import (
    ProgressCallback,
    SeparationEngine,
    cleanup_memory,
    decode_audio_stereo_f32,
    write_stem_wav_atomic,
)


class Htdemucs6sEngine(SeparationEngine):
    """Demucs htdemucs_6s engine tuned for Apple Silicon memory safety."""

    engine_id: SeparationEngineId = "htdemucs_6s"
    MODEL_NAME = "htdemucs_6s"
    DEFAULT_SEGMENT = 7.8
    DEFAULT_SHIFTS = 1
    DEFAULT_OVERLAP = 0.25

    def __init__(
        self,
        segment: float = DEFAULT_SEGMENT,
        shifts: int = DEFAULT_SHIFTS,
        overlap: float = DEFAULT_OVERLAP,
    ) -> None:
        self.segment = segment
        self.shifts = shifts
        self.overlap = overlap

    def is_available(self) -> bool:
        return True

    def unavailable_reason(self) -> str:
        return ""

    def separate(
        self,
        audio_path: Path,
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        ffmpeg_bin: str = "ffmpeg",
    ) -> dict[StemName, Path]:
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        from demucs.apply import apply_model
        from demucs.pretrained import get_model

        output_dir.mkdir(parents=True, exist_ok=True)
        device = "mps" if torch.backends.mps.is_available() else "cpu"

        if on_progress:
            on_progress(28.0, "loading_model")

        model = get_model(self.MODEL_NAME)
        model.to(device)
        model.eval()
        target_sr = int(getattr(model, "samplerate", 44100))

        stereo_np = decode_audio_stereo_f32(
            audio_path, target_sr=target_sr, ffmpeg_bin=ffmpeg_bin
        )
        mix = torch.from_numpy(stereo_np).unsqueeze(0)
        del stereo_np

        if on_progress:
            on_progress(45.0, "separating_stems")

        sources = None
        try:
            with torch.no_grad():
                sources = apply_model(
                    model,
                    mix,
                    device=device,
                    shifts=self.shifts,
                    split=True,
                    overlap=self.overlap,
                    segment=self.segment,
                    progress=False,
                )
        finally:
            del mix
            cleanup_memory()

        if on_progress:
            on_progress(82.0, "writing_stems")

        model_sources = list(getattr(model, "sources", STEM_NAMES))
        stems_tensor = sources[0].detach().cpu()
        del sources, model
        cleanup_memory()

        output_paths: dict[StemName, Path] = {}
        try:
            for idx, source_name in enumerate(model_sources):
                if source_name not in STEM_NAMES:
                    continue
                stem_name: StemName = source_name  # type: ignore[assignment]
                stem_path = output_dir / f"{stem_name}.wav"
                stem_np = stems_tensor[idx].numpy()
                write_stem_wav_atomic(stem_path, stem_np, samplerate=target_sr)
                output_paths[stem_name] = stem_path
        finally:
            del stems_tensor
            cleanup_memory()

        if set(output_paths.keys()) != set(STEM_NAMES):
            missing = sorted(set(STEM_NAMES) - set(output_paths.keys()))
            raise RuntimeError(f"htdemucs_6s did not emit expected stems: {missing}")

        return output_paths
