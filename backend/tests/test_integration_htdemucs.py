from __future__ import annotations

from pathlib import Path

import pytest

from app.schemas import STEM_NAMES
from app.services.separation.htdemucs_engine import Htdemucs6sEngine


@pytest.mark.integration
def test_real_htdemucs_6s_separation(sample_wav_path: Path, tmp_path: Path) -> None:
    engine = Htdemucs6sEngine()
    out_dir = tmp_path / "real_stems"
    stems = engine.separate(audio_path=sample_wav_path, output_dir=out_dir)
    assert set(stems.keys()) == set(STEM_NAMES)
    for stem_path in stems.values():
        assert stem_path.exists()
        assert stem_path.stat().st_size > 44
