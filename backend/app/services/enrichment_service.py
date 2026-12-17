from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path
from typing import Any

import httpx

from app.config import (
    Settings,
    resolve_ffmpeg_bin,
    resolve_ffprobe_bin,
    subprocess_hidden_kwargs,
)
from app.schemas import LyricLine, LyricsStatus, TrackEnrichmentResponse
from app.services.cache import CacheManager

_NOISE_BRACKETS_RE = re.compile(
    r"[\(\[\【\{]\s*(?:official\s*(?:mv|music\s*video|video|audio|visualizer)|"
    r"lyrics?|mv|m/v|audio|hd|4k|hq|live|remaster(?:ed)?(?:\s*\d{4})?|feat\.?[^)\]]*)"
    r"[^)\]\】\}]*[\)\]\】\}]",
    re.IGNORECASE,
)
_TRAILING_NOISE_RE = re.compile(
    r"\b(?:official\s+music\s+video|official\s+video|official\s+mv|lyrics?)\b",
    re.IGNORECASE,
)
_EXT_RE = re.compile(r"\.(?:wav|mp3|flac|m4a|aac|ogg|webm|opus)$", re.IGNORECASE)
_LRC_TAG_RE = re.compile(r"\[(\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)\]")

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
LRCLIB_GET_URL = "https://lrclib.net/api/get"
LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"


def _build_async_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(5.0, connect=3.0),
        follow_redirects=True,
        headers={"User-Agent": "LaminaStudio/0.3 (Local Music App)"},
    )


def clean_track_query(
    raw_title: str,
    raw_artist: str | None = None,
) -> tuple[str | None, str]:
    title = _EXT_RE.sub("", raw_title.strip())
    title = _NOISE_BRACKETS_RE.sub(" ", title)
    title = _TRAILING_NOISE_RE.sub(" ", title)
    title = re.sub(r"_+", " ", title)
    title = re.sub(r"\s+", " ", title).strip(" -|·")

    artist = raw_artist.strip() if raw_artist and raw_artist.strip() else None
    if artist is None and " - " in title:
        left, right = title.split(" - ", 1)
        left_clean = left.strip()
        right_clean = right.strip()
        if left_clean and right_clean:
            artist = left_clean
            title = right_clean

    return artist, title or raw_title.strip()


def parse_lrc_lines(lrc_text: str) -> list[LyricLine]:
    parsed: list[LyricLine] = []
    for raw_line in lrc_text.splitlines():
        matches = list(_LRC_TAG_RE.finditer(raw_line))
        if not matches:
            continue
        text = _LRC_TAG_RE.sub("", raw_line).strip()
        if not text:
            continue
        for m in matches:
            mins = int(m.group(1))
            secs = float(m.group(2).replace(":", "."))
            parsed.append(
                LyricLine(time_sec=round(mins * 60.0 + secs, 3), text=text)
            )

    parsed.sort(key=lambda item: item.time_sec)
    return parsed


def _extract_local_tags_and_cover(
    audio_path: Path | None,
    ffprobe_bin: str,
    ffmpeg_bin: str,
    cover_target_path: Path,
) -> tuple[dict[str, str], bool]:
    tags: dict[str, str] = {}
    has_embedded_cover = cover_target_path.exists() and cover_target_path.stat().st_size > 256
    if audio_path is None or not audio_path.exists():
        return tags, has_embedded_cover

    resolved_ffprobe = resolve_ffprobe_bin(ffprobe_bin)
    resolved_ffmpeg = resolve_ffmpeg_bin(ffmpeg_bin)
    try:
        proc = subprocess.run(
            [
                resolved_ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format_tags=title,artist,album",
                "-of",
                "json",
                str(audio_path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            **subprocess_hidden_kwargs(),
        )
        if proc.returncode == 0 and proc.stdout:
            payload = json.loads(proc.stdout)
            raw_tags = (payload.get("format") or {}).get("tags") or {}
            for k, v in raw_tags.items():
                if isinstance(k, str) and isinstance(v, str) and v.strip():
                    tags[k.lower()] = v.strip()
    except (OSError, subprocess.SubprocessError, ValueError):
        pass

    if not has_embedded_cover:
        try:
            proc_cov = subprocess.run(
                [
                    resolved_ffmpeg,
                    "-nostdin",
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(audio_path),
                    "-an",
                    "-vcodec",
                    "mjpeg",
                    "-frames:v",
                    "1",
                    str(cover_target_path),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
                **subprocess_hidden_kwargs(),
            )
            if (
                proc_cov.returncode == 0
                and cover_target_path.exists()
                and cover_target_path.stat().st_size > 256
            ):
                has_embedded_cover = True
            elif cover_target_path.exists():
                cover_target_path.unlink(missing_ok=True)
        except (OSError, subprocess.SubprocessError):
            if cover_target_path.exists():
                cover_target_path.unlink(missing_ok=True)

    return tags, has_embedded_cover


async def fetch_itunes_cover(
    client: httpx.AsyncClient,
    title: str,
    artist: str | None,
    duration_sec: float | None,
) -> tuple[str | None, str | None]:
    term = f"{artist} {title}".strip() if artist else title
    if not term:
        return None, None
    try:
        resp = await client.get(
            ITUNES_SEARCH_URL,
            params={
                "term": term,
                "entity": "song",
                "media": "music",
                "limit": 5,
            },
        )
        if resp.status_code != 200:
            return None, None
        results = resp.json().get("results") or []
    except (httpx.HTTPError, ValueError):
        return None, None

    if not results:
        return None, None

    chosen = results[0]
    if duration_sec and duration_sec > 0:
        best_diff = 1e9
        for cand in results:
            ms = cand.get("trackTimeMillis")
            if isinstance(ms, (int, float)) and ms > 0:
                diff = abs((ms / 1000.0) - duration_sec)
                if diff < best_diff:
                    best_diff = diff
                    chosen = cand

    art = str(chosen.get("artworkUrl100") or "").strip()
    if not art:
        return None, None
    art_600 = re.sub(r"100x100bb", "600x600bb", art)
    album = str(chosen.get("collectionName") or "").strip() or None
    return art_600, album


async def fetch_lrclib_lyrics(
    client: httpx.AsyncClient,
    title: str,
    artist: str | None,
    album: str | None,
    duration_sec: float | None,
) -> tuple[LyricsStatus, list[LyricLine], str | None]:
    if not title:
        return "not_found", [], None

    def _extract_from_record(rec: dict[str, Any]) -> tuple[LyricsStatus, list[LyricLine], str | None] | None:
        synced_raw = rec.get("syncedLyrics")
        if isinstance(synced_raw, str) and synced_raw.strip():
            lines = parse_lrc_lines(synced_raw)
            if lines:
                return "synced", lines, None
        plain_raw = rec.get("plainLyrics")
        if isinstance(plain_raw, str) and plain_raw.strip():
            return "plain", [], plain_raw.strip()
        return None

    # 1. Exact get lookup when artist is known
    if artist:
        params: dict[str, Any] = {
            "track_name": title,
            "artist_name": artist,
        }
        if album:
            params["album_name"] = album
        if duration_sec and duration_sec > 0:
            params["duration"] = int(round(duration_sec))
        try:
            r_get = await client.get(LRCLIB_GET_URL, params=params)
            if r_get.status_code == 200:
                extracted = _extract_from_record(r_get.json())
                if extracted is not None:
                    return extracted
        except (httpx.HTTPError, ValueError):
            pass

    # 2. Search fallback
    search_params: dict[str, Any] = (
        {"track_name": title, "artist_name": artist}
        if artist
        else {"q": title}
    )
    try:
        r_search = await client.get(LRCLIB_SEARCH_URL, params=search_params)
        if r_search.status_code != 200:
            return "not_found", [], None
        candidates = r_search.json()
        if not isinstance(candidates, list) or not candidates:
            return "not_found", [], None
    except (httpx.HTTPError, ValueError):
        return "not_found", [], None

    scored: list[tuple[int, float, dict[str, Any]]] = []
    for idx, rec in enumerate(candidates):
        if not isinstance(rec, dict):
            continue
        has_synced = 1 if (isinstance(rec.get("syncedLyrics"), str) and rec.get("syncedLyrics").strip()) else 0
        has_plain = 1 if (isinstance(rec.get("plainLyrics"), str) and rec.get("plainLyrics").strip()) else 0
        if not has_synced and not has_plain:
            continue

        dur_penalty = 0.0
        rec_dur = rec.get("duration")
        if duration_sec and duration_sec > 0 and isinstance(rec_dur, (int, float)):
            diff = abs(float(rec_dur) - duration_sec)
            if diff > 15.0:
                dur_penalty = diff
            else:
                dur_penalty = diff * 0.1
        scored.append((-(has_synced * 10 + has_plain), dur_penalty + idx * 0.01, rec))

    if not scored:
        return "not_found", [], None
    scored.sort(key=lambda x: (x[0], x[1]))
    extracted = _extract_from_record(scored[0][2])
    return extracted if extracted is not None else ("not_found", [], None)


async def enrich_track(
    sha256: str,
    settings: Settings,
    cache: CacheManager,
) -> TrackEnrichmentResponse:
    cached_payload = cache.get_enrichment(sha256)
    if cached_payload is not None:
        return TrackEnrichmentResponse.model_validate(cached_payload)

    upload = cache.get_upload(sha256)
    if upload is None:
        raise FileNotFoundError(f"Upload '{sha256}' not found")

    source_meta = cache.get_source_meta(sha256) or {}
    audio_path = cache.get_audio_path(sha256)
    cover_target = cache.get_cover_path(sha256)

    has_embedded = False
    local_tags: dict[str, str] = {}
    if not source_meta:
        local_tags, has_embedded = _extract_local_tags_and_cover(
            audio_path,
            settings.ffprobe_bin,
            settings.ffmpeg_bin,
            cover_target,
        )

    raw_title = (
        str(source_meta.get("title") or "").strip()
        or local_tags.get("title")
        or upload.filename
    )
    raw_artist = (
        str(source_meta.get("artist") or "").strip()
        or local_tags.get("artist")
        or None
    )
    artist, title = clean_track_query(raw_title, raw_artist)
    album = (
        str(source_meta.get("album") or "").strip()
        or local_tags.get("album")
        or None
    )
    duration_sec = upload.metadata.duration_seconds

    cover_url: str | None = None
    if has_embedded:
        cover_url = f"/api/catalog/cover/{sha256}"
    elif source_meta.get("thumbnail_url"):
        cover_url = str(source_meta["thumbnail_url"]).strip() or None

    lyrics_status: LyricsStatus = "not_found"
    synced_lines: list[LyricLine] = []
    plain_lyrics: str | None = None

    async with _build_async_client() as client:
        if cover_url is None:
            itunes_art, itunes_album = await fetch_itunes_cover(
                client, title, artist, duration_sec
            )
            if itunes_art:
                cover_url = itunes_art
            if album is None and itunes_album:
                album = itunes_album

        lyrics_status, synced_lines, plain_lyrics = await fetch_lrclib_lyrics(
            client, title, artist, album, duration_sec
        )

    resp = TrackEnrichmentResponse(
        sha256=sha256,
        title=title,
        artist=artist,
        album=album,
        cover_url=cover_url,
        lyrics_status=lyrics_status,
        synced_lines=synced_lines,
        plain_lyrics=plain_lyrics,
        source=str(source_meta.get("source_kind") or "local"),
    )
    cache.save_enrichment(sha256, resp.model_dump())
    return resp
