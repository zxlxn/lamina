from __future__ import annotations

import gc
import importlib.util
from pathlib import Path

import pytest
import torch

from app.schemas import STEM_NAMES
from app.services.separation.base import compute_waveform_peaks
from app.services.separation.htdemucs_engine import Htdemucs6sEngine
from app.services.separation.roformer_engine import RoformerHybridEngine


def test_htdemucs_low_memory_defaults() -> None:
    engine = Htdemucs6sEngine()
    assert engine.segment == 7.8
    assert engine.shifts == 1
    assert engine.overlap == 0.25


def test_htdemucs_separate_with_mocked_model(
    sample_wav_path: Path,
    tmp_path: Path,
    monkeypatch,
) -> None:
    captured_apply_kwargs: dict[str, object] = {}
    gc_calls: list[int] = []

    class FakeModel:
        samplerate = 44100
        sources = list(STEM_NAMES)

        def to(self, device):
            return self

        def eval(self):
            return self

    def fake_get_model(name: str):
        assert name == "htdemucs_6s"
        return FakeModel()

    def fake_apply_model(model, mix, **kwargs):
        captured_apply_kwargs.update(kwargs)
        # mix shape: (1, 2, samples) -> return (1, 6, 2, samples)
        samples = mix.shape[-1]
        return torch.zeros((1, len(STEM_NAMES), 2, samples), dtype=torch.float32)

    orig_collect = gc.collect

    def spy_collect():
        gc_calls.append(1)
        return orig_collect()

    monkeypatch.setattr("demucs.pretrained.get_model", fake_get_model)
    monkeypatch.setattr("demucs.apply.apply_model", fake_apply_model)
    monkeypatch.setattr(gc, "collect", spy_collect)

    progress_events: list[tuple[float, str]] = []
    engine = Htdemucs6sEngine()
    out_dir = tmp_path / "stems"
    stems = engine.separate(
        audio_path=sample_wav_path,
        output_dir=out_dir,
        on_progress=lambda pct, stage: progress_events.append((pct, stage)),
    )

    assert captured_apply_kwargs["segment"] == 7.8
    assert captured_apply_kwargs["shifts"] == 1
    assert captured_apply_kwargs["overlap"] == 0.25
    assert captured_apply_kwargs["split"] is True
    assert set(stems.keys()) == set(STEM_NAMES)
    for stem_path in stems.values():
        assert stem_path.exists()
        assert stem_path.stat().st_size > 44
    assert len(progress_events) >= 2
    assert len(gc_calls) >= 1


def test_compute_waveform_peaks(sample_wav_path: Path) -> None:
    peaks = compute_waveform_peaks(sample_wav_path, num_bins=120)
    assert len(peaks) == 120
    assert all(isinstance(p, float) and 0.0 <= p <= 1.0 for p in peaks)


def test_roformer_unavailable_raises_clear_error(
    sample_wav_path: Path,
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        importlib.util,
        "find_spec",
        lambda name: None if name == "audio_separator" else object(),
    )
    engine = RoformerHybridEngine()
    assert engine.is_available() is False
    with pytest.raises(RuntimeError, match="requirements-roformer.txt"):
        engine.separate(
            audio_path=sample_wav_path,
            output_dir=tmp_path / "roformer_out",
        )
