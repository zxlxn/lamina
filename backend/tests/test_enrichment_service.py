from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.services import enrichment_service


def test_clean_track_query_strips_video_noise() -> None:
    artist, title = enrichment_service.clean_track_query(
        "Alan Walker - Faded (Official MV) [Lyrics].mp3"
    )
    assert artist == "Alan Walker"
    assert title == "Faded"

    artist2, title2 = enrichment_service.clean_track_query(
        "01_Bohemian Rhapsody (Remastered 2011).flac"
    )
    assert artist2 is None
    assert title2 == "01 Bohemian Rhapsody"


def test_parse_lrc_lines_multi_timestamp_and_sort() -> None:
    lrc = """
[ar:Alan Walker]
[00:25.50][01:10.00]Where are you now
[00:12.00]You were the shadow to my light
[00:18.25]
"""
    lines = enrichment_service.parse_lrc_lines(lrc)
    assert [round(x.time_sec, 2) for x in lines] == [12.0, 25.5, 70.0]
    assert lines[0].text == "You were the shadow to my light"
    assert lines[1].text == "Where are you now"
    assert lines[2].text == "Where are you now"


def test_enrichment_uses_source_meta_lrclib_and_local_cache(
    client: TestClient,
    sample_wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with sample_wav_path.open("rb") as f:
        up = client.post("/api/uploads", files={"file": ("track.wav", f, "audio/wav")})
    assert up.status_code == 200
    sha256 = up.json()["sha256"]

    client.app.state.cache.save_source_meta(
        sha256,
        {
            "title": "Faded",
            "artist": "Alan Walker",
            "album": "Different World",
            "thumbnail_url": "https://lh3.googleusercontent.com/official=w600-h600",
            "source_kind": "youtube_music",
        },
    )

    calls = {"lrclib_get": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "lrclib.net/api/get" in str(request.url):
            calls["lrclib_get"] += 1
            return httpx.Response(
                200,
                json={
                    "trackName": "Faded",
                    "artistName": "Alan Walker",
                    "syncedLyrics": "[00:05.00]You were the shadow\n[00:10.50]To my light",
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        enrichment_service,
        "_build_async_client",
        lambda: httpx.AsyncClient(transport=transport, timeout=5.0),
    )

    r1 = client.get(f"/api/catalog/enrichment/{sha256}")
    assert r1.status_code == 200, r1.text
    d1 = r1.json()
    assert d1["cover_url"] == "https://lh3.googleusercontent.com/official=w600-h600"
    assert d1["lyrics_status"] == "synced"
    assert len(d1["synced_lines"]) == 2
    assert calls["lrclib_get"] == 1

    # Second call should serve straight from tmp/cache/<sha256>/enrichment.json
    r2 = client.get(f"/api/catalog/enrichment/{sha256}")
    assert r2.status_code == 200
    assert calls["lrclib_get"] == 1


def test_enrichment_itunes_fallback_and_network_resilience(
    client: TestClient,
    sample_wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with sample_wav_path.open("rb") as f:
        up = client.post(
            "/api/uploads",
            files={"file": ("Yorushika - Spring Thief (Official MV).wav", f, "audio/wav")},
        )
    assert up.status_code == 200
    sha256 = up.json()["sha256"]

    def handler_itunes_plain(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "itunes.apple.com/search" in url:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackName": "Spring Thief",
                            "artistName": "Yorushika",
                            "collectionName": "Creation",
                            "trackTimeMillis": 285000,
                            "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                        }
                    ]
                },
            )
        if "lrclib.net/api/get" in url:
            return httpx.Response(404)
        if "lrclib.net/api/search" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "trackName": "Spring Thief",
                        "artistName": "Yorushika",
                        "duration": 285,
                        "plainLyrics": "Only line one\nLine two",
                    }
                ],
            )
        return httpx.Response(404)

    monkeypatch.setattr(
        enrichment_service,
        "_build_async_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler_itunes_plain)),
    )

    resp = client.get(f"/api/catalog/enrichment/{sha256}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["artist"] == "Yorushika"
    assert data["title"] == "Spring Thief"
    assert "600x600bb" in data["cover_url"]
    assert data["lyrics_status"] == "plain"
    assert "Only line one" in data["plain_lyrics"]

    # Network failure on a separate entry must still succeed gracefully without blocking
    enrichment_path = client.app.state.cache.get_enrichment_path(sha256)
    enrichment_path.unlink(missing_ok=True)

    def handler_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline", request=request)

    monkeypatch.setattr(
        enrichment_service,
        "_build_async_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler_fail)),
    )
    resp_offline = client.get(f"/api/catalog/enrichment/{sha256}")
    assert resp_offline.status_code == 200
    offline_data = resp_offline.json()
    assert offline_data["lyrics_status"] == "not_found"
    assert offline_data["cover_url"] is None
