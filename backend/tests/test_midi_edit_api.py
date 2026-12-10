from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pretty_midi
from fastapi.testclient import TestClient

from app.config import Settings
from tests.test_midi_api import _poll_job, _seed_separated_track


def test_m4_notes_alphatex_and_patch_reexport_flow(
    client: TestClient,
    tmp_settings: Settings,
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("LAMINA_FORCE_DSP_MIDI", "1")
    sha256 = _seed_separated_track(tmp_settings, tmp_path)

    create_resp = client.post(
        "/api/jobs",
        json={
            "sha256": sha256,
            "job_type": "transcribe_midi",
            "options": {
                "midi_engine": "basic_pitch",
                "separation_engine": "htdemucs_6s",
                "multi_guitar_split": True,
            },
        },
    )
    assert create_resp.status_code == 202
    job_id = create_resp.json()["job_id"]
    done = _poll_job(client, job_id)
    assert done["status"] == "succeeded", done
    options_hash = done["result"]["options_hash"]

    # 1. GET /api/midi/{job_id}/notes
    notes_resp = client.get(f"/api/midi/{job_id}/notes")
    assert notes_resp.status_code == 200, notes_resp.text
    notes_body = notes_resp.json()
    assert notes_body["job_id"] == job_id
    assert notes_body["sha256"] == sha256
    assert "guitar_lead" in notes_body["tracks"]
    assert "guitar_rhythm" in notes_body["tracks"]

    # 2. GET /api/midi/{job_id}/alphatex for guitar, bass, piano, drums
    for tr in ("guitar_lead", "bass", "piano", "drums"):
        tex_resp = client.get(f"/api/midi/{job_id}/alphatex?track={tr}")
        assert tex_resp.status_code == 200, tex_resp.text
        tex_data = tex_resp.json()
        assert tex_data["track"] == tr
        assert tex_data["bpm"] == 120.0
        assert tex_data["total_bars"] >= 1
        assert len(tex_data["alphatex"]) > 0

    # 3. PATCH /api/midi/{job_id}/notes: replace lead/rhythm with exact edited notes
    edited_tracks = dict(notes_body["tracks"])
    edited_tracks["guitar_lead"] = [
        {"pitch": 78, "start": 0.0, "end": 0.5, "velocity": 110, "pan_score": 0.4},
    ]
    edited_tracks["guitar_rhythm"] = [
        {"pitch": 40, "start": 0.0, "end": 0.8, "velocity": 95, "pan_score": -0.3},
        {"pitch": 47, "start": 0.0, "end": 0.8, "velocity": 92, "pan_score": -0.3},
    ]

    patch_resp = client.patch(
        f"/api/midi/{job_id}/notes",
        json={"tracks": edited_tracks},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    patch_body = patch_resp.json()
    summary_by_track = {t["track"]: t["note_count"] for t in patch_body["tracks"]}
    assert summary_by_track["guitar_lead"] == 1
    assert summary_by_track["guitar_rhythm"] == 2

    # 4. Re-fetch notes & alphatex -> reflects edits immediately
    after_notes = client.get(f"/api/midi/{job_id}/notes").json()
    assert len(after_notes["tracks"]["guitar_lead"]) == 1
    assert after_notes["tracks"]["guitar_lead"][0]["pitch"] == 78
    assert len(after_notes["tracks"]["guitar_rhythm"]) == 2

    tex_after = client.get(f"/api/midi/{job_id}/alphatex?track=guitar_lead").json()
    assert tex_after["note_count"] == 1
    assert tex_after["fingerings"][0]["pitch"] == 78

    # 5. Individual .mid, all-multitrack .mid, and DAW ZIP reflect edits immediately
    lead_mid_resp = client.get(
        f"/api/midi/{sha256}/download/guitar_lead?options_hash={options_hash}"
    )
    assert lead_mid_resp.status_code == 200
    pm_lead = pretty_midi.PrettyMIDI(io.BytesIO(lead_mid_resp.content))
    assert len(pm_lead.instruments[0].notes) == 1
    assert pm_lead.instruments[0].notes[0].pitch == 78

    multi_resp = client.get(
        f"/api/midi/{sha256}/download/all-multitrack?options_hash={options_hash}"
    )
    assert multi_resp.status_code == 200
    pm_multi = pretty_midi.PrettyMIDI(io.BytesIO(multi_resp.content))
    lead_inst = next(i for i in pm_multi.instruments if i.name == "Guitar 1 (Lead)")
    rhythm_inst = next(i for i in pm_multi.instruments if i.name == "Guitar 2 (Rhythm)")
    assert [n.pitch for n in lead_inst.notes] == [78]
    assert {n.pitch for n in rhythm_inst.notes} == {40, 47}

    zip_resp = client.get(
        f"/api/midi/{sha256}/export-daw-pack?engine=htdemucs_6s&options_hash={options_hash}"
    )
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
        multi_name = next(n for n in zf.namelist() if n.endswith("_all_multitrack.mid"))
        pm_zip = pretty_midi.PrettyMIDI(io.BytesIO(zf.read(multi_name)))
        zip_lead = next(i for i in pm_zip.instruments if i.name == "Guitar 1 (Lead)")
        assert [n.pitch for n in zip_lead.notes] == [78]

    # 6. Validation & 404 checks
    bad_patch = client.patch(
        f"/api/midi/{job_id}/notes",
        json={
            "tracks": {
                "guitar_lead": [
                    {"pitch": 130, "start": 0.5, "end": 0.2, "velocity": 90}
                ]
            }
        },
    )
    assert bad_patch.status_code == 422

    missing_resp = client.get("/api/midi/nonexistent_job_id/notes")
    assert missing_resp.status_code == 404
