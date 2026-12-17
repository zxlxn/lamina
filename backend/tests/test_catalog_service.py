from __future__ import annotations

import shutil
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from app.services import catalog_service


def _itunes_mock_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        qs = parse_qs(request.url.query.decode("utf-8"))
        country = (qs.get("country") or ["US"])[0]

        if "itunes.apple.com/search" in url:
            entity = (qs.get("entity") or ["song"])[0]
            term = (qs.get("term") or [""])[0]
            if entity == "song":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "wrapperType": "track",
                                "trackId": 9001,
                                "trackName": f"{term} ({country})",
                                "artistName": "Artist One",
                                "collectionName": "Debut LP",
                                "trackTimeMillis": 215000,
                                "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                            },
                            {
                                "wrapperType": "track",
                                "trackId": 9002,
                                "trackName": f"{term} Marathon",
                                "artistName": "Artist Two",
                                "collectionName": "Long Mix",
                                "trackTimeMillis": 750000,
                                "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                            },
                        ]
                    },
                )
            if entity == "album":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "wrapperType": "collection",
                                "collectionId": 55501,
                                "collectionName": f"{term} Album",
                                "artistName": "Artist One",
                                "releaseDate": "2024-03-10T00:00:00Z",
                                "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                            }
                        ]
                    },
                )
            if entity == "musicArtist":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "wrapperType": "artist",
                                "artistId": 77701,
                                "artistName": f"{term} Band",
                                "primaryGenreName": "Rock",
                            }
                        ]
                    },
                )

        if "itunes.apple.com/lookup" in url:
            entity = (qs.get("entity") or ["song"])[0]
            item_id = (qs.get("id") or [""])[0]
            if item_id == "55501":
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "wrapperType": "collection",
                                "collectionId": 55501,
                                "collectionName": "Debut LP",
                                "artistName": "Artist One",
                                "releaseDate": "2024-03-10T00:00:00Z",
                                "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                            },
                            {
                                "wrapperType": "track",
                                "trackId": 9001,
                                "trackName": "Track One",
                                "artistName": "Artist One",
                                "collectionName": "Debut LP",
                                "trackTimeMillis": 198000,
                                "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                            },
                        ]
                    },
                )
            if item_id == "77701":
                if entity == "song":
                    return httpx.Response(
                        200,
                        json={
                            "results": [
                                {"wrapperType": "artist", "artistId": 77701, "artistName": "Artist One"},
                                {
                                    "wrapperType": "track",
                                    "trackId": 9003,
                                    "trackName": "Hit Song",
                                    "artistName": "Artist One",
                                    "collectionName": "Debut LP",
                                    "trackTimeMillis": 198000,
                                    "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                                },
                            ]
                        },
                    )
                if entity == "album":
                    return httpx.Response(
                        200,
                        json={
                            "results": [
                                {"wrapperType": "artist", "artistId": 77701, "artistName": "Artist One"},
                                {
                                    "wrapperType": "collection",
                                    "collectionId": 55501,
                                    "collectionName": "Debut LP",
                                    "artistName": "Artist One",
                                    "releaseDate": "2024-03-10T00:00:00Z",
                                    "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                                },
                            ]
                        },
                    )

        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_validate_import_target_whitelist() -> None:
    norm_url, vid = catalog_service.validate_import_target("dQw4w9WgXcQ", None)
    assert norm_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert vid == "dQw4w9WgXcQ"

    norm2, vid2 = catalog_service.validate_import_target(
        None, "https://youtu.be/abc123DEF45?t=10"
    )
    assert vid2 == "abc123DEF45"
    assert "youtube.com/watch?v=abc123DEF45" in norm2

    norm3, vid3 = catalog_service.validate_import_target(
        None, "https://music.youtube.com/watch?v=xyz987LMN12"
    )
    assert vid3 == "xyz987LMN12"
    assert "xyz987LMN12" in norm3

    for bad in ("file:///etc/passwd", "https://evil.example.com/watch?v=dQw4w9WgXcQ", "not a url"):
        with pytest.raises(catalog_service.CatalogError):
            catalog_service.validate_import_target(None, bad)


def test_itunes_catalog_suggestions_search_and_lookup_drilldown(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transport = _itunes_mock_transport()
    monkeypatch.setattr(
        catalog_service,
        "_build_async_client",
        lambda: httpx.AsyncClient(transport=transport, timeout=5.0),
    )
    monkeypatch.setattr(catalog_service, "_fetch_ytmusic_songs_sync", lambda q, m: [])
    monkeypatch.setattr(catalog_service, "_fetch_ytdlp_songs_sync", lambda q, m: [])

    sugg_resp = client.get(
        "/api/catalog/suggestions", params={"q": "faded", "country": "KR"}
    )
    assert sugg_resp.status_code == 200
    assert "faded (US)" in sugg_resp.json()["suggestions"]

    songs_resp = client.get(
        "/api/catalog/search",
        params={"q": "faded", "filter": "songs", "country": "JP"},
    )
    assert songs_resp.status_code == 200
    songs = songs_resp.json()["songs"]
    assert len(songs) == 2
    assert songs[0]["track_id"] == "9001"
    assert songs[0]["title"] == "faded (JP)"
    assert "600x600bb" in songs[0]["thumbnail_url"]
    assert songs[0]["duration_seconds"] == pytest.approx(215.0)
    assert songs[0]["too_long"] is False
    assert songs[1]["too_long"] is True

    alb_resp = client.get(
        "/api/catalog/search", params={"q": "faded", "filter": "albums"}
    )
    assert alb_resp.status_code == 200
    assert alb_resp.json()["albums"][0]["browse_id"] == "55501"
    assert "600x600bb" in alb_resp.json()["albums"][0]["thumbnail_url"]

    art_resp = client.get(
        "/api/catalog/search", params={"q": "faded", "filter": "artists"}
    )
    assert art_resp.status_code == 200
    assert art_resp.json()["artists"][0]["browse_id"] == "77701"
    assert art_resp.json()["artists"][0]["subscribers"] == "Rock"

    alb_detail = client.get(
        "/api/catalog/album/55501", params={"country": "KR"}
    )
    assert alb_detail.status_code == 200
    assert alb_detail.json()["tracks"][0]["track_id"] == "9001"

    art_detail = client.get(
        "/api/catalog/artist/77701", params={"country": "KR"}
    )
    assert art_detail.status_code == 200
    assert art_detail.json()["top_songs"][0]["title"] == "Hit Song"
    assert art_detail.json()["albums"][0]["browse_id"] == "55501"


def test_catalog_import_itunes_track_resolves_ytmusic_and_ytdlp_fallback(
    client: TestClient,
    sample_wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeYTMusicMatcher:
        def search(self, query: str, filter: str = "songs", limit: int = 5):
            return [
                {"videoId": "wrongDur001", "title": query, "duration_seconds": 400},
                {"videoId": "bestMatch11", "title": query, "duration_seconds": 212},
            ]

    seen_urls: list[str] = []

    class _FakeYdlOk:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url: str, download: bool = True):
            seen_urls.append(url)
            if url.startswith("ytsearch"):
                return {
                    "entries": [
                        {"id": "ytdlFallbk1", "duration": 210.0, "title": "Fallback Song"}
                    ]
                }
            if download:
                outtmpl = self.opts["outtmpl"]
                vid = "bestMatch11" if "bestMatch11" in url else "ytdlFallbk1"
                target = Path(outtmpl.replace("%(id)s", vid).replace("%(ext)s", "wav"))
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(sample_wav_path, target)
                return {"id": vid, "ext": "wav", "duration": 212.0}
            return {"id": "bestMatch11", "duration": 212.0}

    monkeypatch.setattr(catalog_service, "_get_ytmusic", lambda: _FakeYTMusicMatcher())
    monkeypatch.setattr(catalog_service, "_create_ytdl", lambda opts: _FakeYdlOk(opts))

    resp = client.post(
        "/api/catalog/import",
        json={
            "title": "Faded",
            "artist": "Alan Walker",
            "album": "Different World",
            "duration_seconds": 212.0,
            "thumbnail_url": "https://is1-ssl.mzstatic.com/image/thumb/600x600bb.jpg",
        },
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert len(payload["sha256"]) == 64
    assert any("bestMatch11" in u for u in seen_urls)

    meta = client.app.state.cache.get_source_meta(payload["sha256"])
    assert meta is not None
    assert meta["source_kind"] == "itunes"
    assert "600x600bb" in meta["thumbnail_url"]

    # Tier-2 yt-dlp fallback when ytmusicapi raises
    class _BrokenYTMusic:
        def search(self, query: str, filter: str = "songs", limit: int = 5):
            raise RuntimeError("ytmusicapi unavailable")

    seen_urls.clear()
    monkeypatch.setattr(catalog_service, "_get_ytmusic", lambda: _BrokenYTMusic())
    resp2 = client.post(
        "/api/catalog/import",
        json={"title": "Spring Thief", "artist": "Yorushika", "duration_seconds": 210.0},
    )
    assert resp2.status_code == 200, resp2.text
    assert any("ytdlFallbk1" in u for u in seen_urls)

    # Reject > 10 minutes
    class _FakeYdlTooLong(_FakeYdlOk):
        def extract_info(self, url: str, download: bool = True):
            return {"id": "long1234567", "duration": 720.0, "title": "Too Long"}

    monkeypatch.setattr(catalog_service, "_create_ytdl", lambda opts: _FakeYdlTooLong(opts))
    resp_long = client.post("/api/catalog/import", json={"video_id": "long1234567"})
    assert resp_long.status_code == 400


def test_catalog_country_resolution_and_hybrid_ranking(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert catalog_service.resolve_itunes_country("KR", "밤양갱") == "US"
    assert catalog_service.resolve_itunes_country("KR", "YOASOBI 夜に駆ける") == "JP"
    assert catalog_service.resolve_itunes_country("US", "Oasis") == "US"

    def fake_handler(request: httpx.Request) -> httpx.Response:
        qs = parse_qs(request.url.query.decode("utf-8"))
        term = (qs.get("term") or [""])[0]
        if term == "Artist Title":
            return httpx.Response(200, json={"results": []})
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "wrapperType": "track",
                        "trackId": 1001,
                        "trackName": "Title [Piano]",
                        "artistName": "Piano Cover Channel",
                        "collectionName": "Piano Covers",
                        "trackTimeMillis": 145000,
                        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                    },
                    {
                        "wrapperType": "track",
                        "trackId": 1002,
                        "trackName": "Title",
                        "artistName": "Artist",
                        "collectionName": "Title - Single",
                        "trackTimeMillis": 146000,
                        "artworkUrl100": "https://is1-ssl.mzstatic.com/image/thumb/100x100bb.jpg",
                    },
                ]
            },
        )

    transport = httpx.MockTransport(fake_handler)
    monkeypatch.setattr(
        catalog_service,
        "_build_async_client",
        lambda: httpx.AsyncClient(transport=transport, timeout=5.0),
    )
    monkeypatch.setattr(
        catalog_service,
        "_fetch_ytmusic_songs_sync",
        lambda q, m: [
            (
                catalog_service.CatalogSongItem(
                    video_id="ytm12345678",
                    title="Title",
                    artist="Artist",
                    duration_seconds=146.0,
                    thumbnail_url="https://lh3.googleusercontent.com/art",
                ),
                40.0,
            )
        ],
    )
    monkeypatch.setattr(
        catalog_service,
        "_fetch_ytdlp_songs_sync",
        lambda q, m: [
            (
                catalog_service.CatalogSongItem(
                    video_id="cov12345678",
                    title="Title (AI Cover)",
                    artist="CoverUser",
                    duration_seconds=147.0,
                ),
                8.0,
            ),
            (
                catalog_service.CatalogSongItem(
                    video_id="mvo12345678",
                    title="Title",
                    artist="Artist Official",
                    duration_seconds=150.0,
                ),
                34.0,
            ),
        ],
    )

    resp = client.get("/api/catalog/search", params={"q": "Artist Title", "country": "KR"})
    assert resp.status_code == 200
    songs = resp.json()["songs"]
    assert len(songs) >= 2
    assert songs[0]["artist"] == "Artist"
    assert songs[0]["video_id"] == "ytm12345678"
    assert songs[0]["track_id"] == "1002"
    assert "Piano Cover Channel" not in songs[0]["artist"]
    assert "CoverUser" not in songs[0]["artist"]


def test_import_youtube_audio_retries_on_403_and_passes_ffmpeg_location(
    client: TestClient,
    sample_wav_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import config as app_config

    monkeypatch.setattr(app_config, "resolve_ffmpeg_bin", lambda configured=None: "/mock/bin/ffmpeg")
    monkeypatch.setattr(catalog_service, "resolve_ffmpeg_bin", lambda configured=None: "/mock/bin/ffmpeg")
    monkeypatch.setattr(catalog_service, "resolve_ffprobe_bin", lambda configured=None: "ffprobe")

    observed_dl_clients: list[list[str]] = []
    observed_ffmpeg_locations: list[str] = []
    observed_formats: list[str] = []

    class _RetryingYdl:
        def __init__(self, opts: dict):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def extract_info(self, url: str, download: bool = True):
            clients = list((self.opts.get("extractor_args") or {}).get("youtube", {}).get("player_client") or [])
            observed_ffmpeg_locations.append(str(self.opts.get("ffmpeg_location") or ""))
            if not download:
                return {"id": "retry403vid", "duration": 1.0, "title": "Retry Song", "artist": "Tester"}

            observed_dl_clients.append(clients)
            observed_formats.append(str(self.opts.get("format") or ""))
            if clients == ["android_vr", "tv"]:
                raise RuntimeError("HTTP Error 403: Forbidden")

            outtmpl = self.opts["outtmpl"]
            target = Path(outtmpl.replace("%(id)s", "retry403vid").replace("%(ext)s", "wav"))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sample_wav_path, target)
            return {"id": "retry403vid", "duration": 1.0, "title": "Retry Song", "artist": "Tester"}

    monkeypatch.setattr(catalog_service, "_create_ytdl", lambda opts: _RetryingYdl(opts))

    resp = client.post("/api/catalog/import", json={"video_id": "retry403vid"})
    assert resp.status_code == 200, resp.text
    assert len(resp.json()["sha256"]) == 64
    assert observed_dl_clients == [["android_vr", "tv"], ["ios", "mweb"]]
    assert observed_formats == [
        "bestaudio[ext=m4a]/bestaudio/best",
        "bestaudio[ext=m4a]/bestaudio/best",
    ]
    assert all(loc == "/mock/bin/ffmpeg" for loc in observed_ffmpeg_locations)


def test_resolve_ffprobe_bin_fallback_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types
    from app import config as app_config

    app_config.clear_media_binary_cache()
    monkeypatch.delenv("LAMINA_FFPROBE_BIN", raising=False)

    # 1) Explicit LAMINA_FFPROBE_BIN takes highest priority
    monkeypatch.setenv("LAMINA_FFPROBE_BIN", "/custom/ffprobe")
    monkeypatch.setattr(app_config.shutil, "which", lambda name: None)
    assert app_config.resolve_ffprobe_bin() == "/custom/ffprobe"

    # 2) shutil.which on PATH when env var is unset
    monkeypatch.delenv("LAMINA_FFPROBE_BIN", raising=False)
    monkeypatch.setattr(app_config.shutil, "which", lambda name: "/usr/bin/ffprobe" if name == "ffprobe" else None)
    assert app_config.resolve_ffprobe_bin() == "/usr/bin/ffprobe"

    # 3) static_ffmpeg fallback when PATH and standard macOS locations have no ffprobe
    monkeypatch.setattr(app_config.shutil, "which", lambda name: None)
    monkeypatch.setattr(app_config.Path, "is_file", lambda self: False)

    fake_ffmpeg = str(tmp_path / "static_ffmpeg")
    fake_ffprobe = str(tmp_path / "static_ffprobe")
    fake_run_mod = types.ModuleType("static_ffmpeg.run")
    fake_run_mod.get_or_fetch_platform_executables_else_raise = lambda: (fake_ffmpeg, fake_ffprobe)
    fake_pkg = types.ModuleType("static_ffmpeg")
    fake_pkg.run = fake_run_mod
    monkeypatch.setitem(sys.modules, "static_ffmpeg", fake_pkg)
    monkeypatch.setitem(sys.modules, "static_ffmpeg.run", fake_run_mod)
    app_config.clear_media_binary_cache()

    assert app_config.resolve_ffmpeg_bin() == fake_ffmpeg
    assert app_config.resolve_ffprobe_bin() == fake_ffprobe
    app_config.clear_media_binary_cache()
