from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

import torch

from app.config import configure_torch_runtime, resolve_torch_device
from app.schemas import STEM_NAMES, SeparationEngineId, StemName

UnitProgressCallback = Callable[[float, str, int, int, float], None]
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
        on_unit_progress: UnitProgressCallback | None = None,
    ) -> dict[StemName, Path]:
        os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        from demucs.apply import apply_model
        from demucs.pretrained import get_model

        output_dir.mkdir(parents=True, exist_ok=True)
        device = configure_torch_runtime(resolve_torch_device())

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
            on_progress(35.0, "separating_stems")

        total_samples = int(mix.shape[-1])
        stride_samples = max(1, int((1.0 - self.overlap) * int(target_sr * self.segment)))
        max_shift = int(0.5 * target_sr) if self.shifts > 0 else 0
        padded_len = total_samples + max_shift
        n_seg_offsets = max(1, len(range(0, padded_len, stride_samples)))
        n_submodels = len(getattr(model, "models", [model]))
        expected_segments = max(1, n_submodels * max(1, self.shifts) * n_seg_offsets)
        done_segments = 0

        if on_unit_progress:
            on_unit_progress(35.0, "separating_stems", 0, expected_segments, 4.0)

        def _on_segment(info: dict) -> None:
            nonlocal done_segments
            if info.get("state") != "end":
                return
            done_segments += 1
            if done_segments % 4 == 0:
                if (
                    device == "cuda"
                    and hasattr(torch, "cuda")
                    and torch.cuda.is_available()
                ):
                    torch.cuda.empty_cache()
                elif (
                    device == "mps"
                    and hasattr(torch, "mps")
                    and torch.backends.mps.is_available()
                ):
                    torch.mps.empty_cache()
            ratio = min(1.0, done_segments / expected_segments)
            pct = round(35.0 + ratio * 47.0, 1)
            if on_progress:
                on_progress(pct, "separating_stems")
            if on_unit_progress:
                on_unit_progress(pct, "separating_stems", done_segments, expected_segments, 4.0)

        model_sources = list(getattr(model, "sources", STEM_NAMES))

        try:
            with torch.inference_mode():
                sources = apply_model(
                    model,
                    mix,
                    device=device,
                    shifts=self.shifts,
                    split=True,
                    overlap=self.overlap,
                    segment=self.segment,
                    progress=False,
                    callback=_on_segment,
                )
            stems_tensor = sources[0].detach().cpu()
            del sources
        finally:
            del mix, model
            cleanup_memory()

        if on_progress:
            on_progress(83.0, "writing_stems")

        output_paths: dict[StemName, Path] = {}
        try:
            saved_idx = 0
            for idx, source_name in enumerate(model_sources):
                if source_name not in STEM_NAMES:
                    continue
                stem_name: StemName = source_name  # type: ignore[assignment]
                stem_path = output_dir / f"{stem_name}.wav"
                stem_np = stems_tensor[idx].numpy()
                write_stem_wav_atomic(stem_path, stem_np, samplerate=target_sr)
                output_paths[stem_name] = stem_path
                saved_idx += 1
                if on_progress:
                    on_progress(83.0 + (saved_idx / len(STEM_NAMES)) * 8.0, "writing_stems")
        finally:
            del stems_tensor
            cleanup_memory()

        if set(output_paths.keys()) != set(STEM_NAMES):
            missing = sorted(set(STEM_NAMES) - set(output_paths.keys()))
            raise RuntimeError(f"htdemucs_6s did not emit expected stems: {missing}")

        return output_paths
