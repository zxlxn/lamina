from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from app.config import (
    Settings,
    resolve_ffmpeg_bin,
    resolve_ffprobe_bin,
    subprocess_hidden_kwargs,
)
from app.schemas import (
    CatalogAlbumDetailResponse,
    CatalogAlbumItem,
    CatalogArtistDetailResponse,
    CatalogArtistItem,
    CatalogFilter,
    CatalogImportRequest,
    CatalogSearchResponse,
    CatalogSongItem,
    UploadResponse,
)
from app.services.audio_metadata import AudioValidationError, probe_audio_metadata
from app.services.cache import CacheManager, compute_sha256_file

_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_ITUNES_ART_RE = re.compile(r"100x100bb")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_PARENS_RE = re.compile(r"[\(\[\{（【].*?[\)\]\}）】]")
_NON_ALNUM_RE = re.compile(r"[^\w\s가-힣ぁ-んァ-ヶ一-龥]")
_ALLOWED_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}

_LOW_QUALITY_PENALTIES: list[tuple[re.Pattern[str], float]] = [
    (re.compile(r"\b(karaoke|instrumental|backing track|minus one|mr|acoustic|piano|orchestra|lofi|lo-fi|music box|8[- ]?bit|nightcore|sped up|slowed|reverb)\b|반주|노래방|피아노|어쿠스틱|오케스트라|오르골", re.I), 55.0),
    (re.compile(r"\b(ai cover|a\.i\.|cover|tutorial|lesson|guitar cover|drum cover|bass cover|tab|tabs|remix|mashup|postmodern jukebox)\b|커버|기타커버|弾いてみた|歌ってみた|리믹스", re.I), 50.0),
    (re.compile(r"\b(live at|live in|live from|knebworth|wembley|stadium|concert|tour|session|clip|news|reaction|review)\b|\(live\)|라이브|클립|뉴스|엠빅|꺾은", re.I), 40.0),
    (re.compile(r"\b(playlist|medley|mix|compilation|study with me|work with me|bgm|1시간|1 hour)\b|메들리|모음|작업용|安眠|メドレー", re.I), 80.0),
]
_OFFICIAL_BOOST_RE = re.compile(r"\b(official|m/v|mv|music video|audio|topic)\b", re.I)

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
ITUNES_LOOKUP_URL = "https://itunes.apple.com/lookup"

_ytmusic_client: Any | None = None


class CatalogError(ValueError):
    """Raised when catalog lookup, URL validation, or audio import fails."""


def _build_async_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=httpx.Timeout(6.0, connect=3.5),
        follow_redirects=True,
        headers={"User-Agent": "LaminaStudio/0.4 (Local Music App)"},
    )


def _get_ytmusic() -> Any:
    global _ytmusic_client
    if _ytmusic_client is None:
        from ytmusicapi import YTMusic

        _ytmusic_client = YTMusic()
    return _ytmusic_client


def _create_ytdl(opts: dict[str, Any]) -> Any:
    import yt_dlp

    return yt_dlp.YoutubeDL(opts)


def normalize_country(country: str | None) -> str:
    raw = (country or "US").strip().upper()
    if len(raw) == 2 and raw.isalpha():
        return raw
    return "US"


def resolve_itunes_country(country: str | None, query: str = "") -> str:
    """Resolve effective iTunes storefront (KR returns empty results, Kana prefers JP)."""
    if _KANA_RE.search(query):
        return "JP"
    cc = normalize_country(country)
    if cc == "KR":
        return "US"
    return cc


def upscale_itunes_artwork(url: str | None) -> str | None:
    if not url:
        return None
    clean = str(url).strip()
    if not clean:
        return None
    if _ITUNES_ART_RE.search(clean):
        return _ITUNES_ART_RE.sub("600x600bb", clean)
    return re.sub(r"\d+x\d+bb", "600x600bb", clean)


def parse_duration_seconds(
    duration_seconds: Any = None,
    duration_str: str | None = None,
) -> float | None:
    if isinstance(duration_seconds, (int, float)) and duration_seconds > 0:
        return float(duration_seconds)
    if duration_str and ":" in duration_str:
        parts = duration_str.strip().split(":")
        try:
            nums = [int(p) for p in parts]
        except ValueError:
            return None
        if len(nums) == 2:
            return float(nums[0] * 60 + nums[1])
        if len(nums) == 3:
            return float(nums[0] * 3600 + nums[1] * 60 + nums[2])
    return None


def validate_import_target(
    video_id: str | None,
    url: str | None,
) -> tuple[str, str]:
    vid_candidate = (video_id or "").strip()
    if vid_candidate:
        if not _VIDEO_ID_RE.match(vid_candidate):
            raise CatalogError(f"Invalid video ID format: {vid_candidate!r}")
        return f"https://www.youtube.com/watch?v={vid_candidate}", vid_candidate

    raw_url = (url or "").strip()
    if not raw_url:
        raise CatalogError("No track ID or URL provided")

    parsed = urlparse(raw_url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in _ALLOWED_HOSTS:
        raise CatalogError("Only YouTube or YouTube Music URLs are supported")

    extracted_id: str | None = None
    if host == "youtu.be":
        segment = parsed.path.strip("/").split("/")[0]
        if segment:
            extracted_id = segment
    else:
        qs = parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            extracted_id = qs["v"][0]
        else:
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live"}:
                extracted_id = parts[1]

    if not extracted_id or not _VIDEO_ID_RE.match(extracted_id):
        raise CatalogError("Could not extract a valid YouTube video ID from URL")

    return f"https://www.youtube.com/watch?v={extracted_id}", extracted_id


def _parse_itunes_song(
    raw: dict[str, Any],
    max_duration: float,
    fallback_album: str | None = None,
    fallback_art: str | None = None,
) -> CatalogSongItem | None:
    title = str(raw.get("trackName") or "").strip()
    if not title:
        return None
    track_id = str(raw.get("trackId") or "").strip() or None
    artist = str(raw.get("artistName") or "").strip()
    album = str(raw.get("collectionName") or "").strip() or fallback_album
    ms = raw.get("trackTimeMillis")
    dur_sec = round(float(ms) / 1000.0, 2) if isinstance(ms, (int, float)) and ms > 0 else None
    thumb = upscale_itunes_artwork(raw.get("artworkUrl100") or raw.get("artworkUrl60")) or fallback_art

    return CatalogSongItem(
        video_id=None,
        track_id=track_id,
        title=title,
        artist=artist,
        album=album,
        duration_seconds=dur_sec,
        thumbnail_url=thumb,
        too_long=bool(dur_sec is not None and dur_sec > max_duration),
    )


async def get_suggestions(query: str, country: str = "US") -> list[str]:
    clean = query.strip()
    if not clean:
        return []
    cc = resolve_itunes_country(country, clean)
    try:
        async with _build_async_client() as client:
            resp = await client.get(
                ITUNES_SEARCH_URL,
                params={
                    "term": clean,
                    "country": cc,
                    "media": "music",
                    "entity": "song",
                    "limit": 8,
                },
            )
            results = (resp.json().get("results") or []) if resp.status_code == 200 else []
            if not results and len(clean.split()) >= 2:
                suffix = " ".join(clean.split()[1:])
                resp2 = await client.get(
                    ITUNES_SEARCH_URL,
                    params={
                        "term": suffix,
                        "country": resolve_itunes_country(country, suffix),
                        "media": "music",
                        "entity": "song",
                        "limit": 6,
                    },
                )
                if resp2.status_code == 200:
                    results = resp2.json().get("results") or []
    except Exception:
        return []

    seen: set[str] = set()
    suggestions: list[str] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        track_name = str(item.get("trackName") or "").strip()
        artist_name = str(item.get("artistName") or "").strip()
        for candidate in (
            track_name,
            f"{artist_name} {track_name}".strip() if artist_name and track_name else "",
            artist_name,
        ):
            if not candidate:
                continue
            key = candidate.lower()
            if key not in seen:
                seen.add(key)
                suggestions.append(candidate)
            if len(suggestions) >= 8:
                return suggestions
    return suggestions


def _normalize_text(text: str) -> str:
    stripped = _PARENS_RE.sub(" ", text)
    cleaned = _NON_ALNUM_RE.sub(" ", stripped).lower()
    return re.sub(r"\s+", " ", cleaned).strip()


def _dedupe_song_key(title: str, artist: str) -> tuple[str, str]:
    core_title = _normalize_text(title)
    core_artist = _normalize_text(re.split(r"\bfeat\.?|\bft\.?|&|,", artist, flags=re.I)[0])
    return core_title or title.lower().strip(), core_artist


def _extract_yt_display_fields(raw_title: str, channel: str) -> tuple[str, str]:
    """Extract clean song title/artist from common 'Artist - Song' YouTube titles."""
    cleaned = re.sub(
        r"\s*[\(\[](?:official\s*(?:music\s*)?video|m/v|mv|audio|lyrics?|가사(?:/해석)?(?:/번역)?|official\s*lyric\s*video)[\)\]]",
        "",
        raw_title,
        flags=re.I,
    )
    cleaned = re.sub(
        r"\s+(?:official\s+music\s+video|official\s+video|official\s+m/v|m/v|official\s+audio)$",
        "",
        cleaned,
        flags=re.I,
    ).strip()
    if " - " in cleaned:
        left, right = cleaned.split(" - ", 1)
        if left.strip() and right.strip():
            return right.strip(), left.strip()
    return cleaned or raw_title, channel


async def _fetch_itunes_songs(
    clean: str,
    country: str,
    max_duration: float,
) -> list[tuple[CatalogSongItem, float]]:
    cc = resolve_itunes_country(country, clean)
    scored: list[tuple[CatalogSongItem, float]] = []
    try:
        async with _build_async_client() as client:
            resp = await client.get(
                ITUNES_SEARCH_URL,
                params={
                    "term": clean,
                    "country": cc,
                    "media": "music",
                    "entity": "song",
                    "limit": 15,
                },
            )
            resp.raise_for_status()
            rows = resp.json().get("results") or []
            base_boost = 45.0

            if not rows and len(clean.split()) >= 2:
                suffix = " ".join(clean.split()[1:])
                resp2 = await client.get(
                    ITUNES_SEARCH_URL,
                    params={
                        "term": suffix,
                        "country": resolve_itunes_country(country, suffix),
                        "media": "music",
                        "entity": "song",
                        "limit": 10,
                    },
                )
                if resp2.status_code == 200:
                    rows = resp2.json().get("results") or []
                    base_boost = 38.0
    except Exception:
        return []

    for idx, raw in enumerate(rows):
        if not isinstance(raw, dict):
            continue
        item = _parse_itunes_song(raw, max_duration)
        if item is not None:
            scored.append((item, base_boost - idx * 0.4))
    return scored


def _fetch_ytmusic_songs_sync(
    clean: str,
    max_duration: float,
) -> list[tuple[CatalogSongItem, float]]:
    try:
        ytm = _get_ytmusic()
        raw_songs = ytm.search(clean, filter="songs", limit=8) or []
    except Exception:
        return []

    scored: list[tuple[CatalogSongItem, float]] = []
    for idx, s in enumerate(raw_songs):
        if not isinstance(s, dict):
            continue
        vid = str(s.get("videoId") or "").strip()
        title = str(s.get("title") or "").strip()
        if not title or (vid and not _VIDEO_ID_RE.match(vid)):
            continue
        artists = [
            str(a.get("name") or "").strip()
            for a in (s.get("artists") or [])
            if isinstance(a, dict) and a.get("name")
        ]
        artist = ", ".join(artists)
        album_obj = s.get("album")
        album = str(album_obj.get("name") or "").strip() if isinstance(album_obj, dict) else None
        dur_sec = parse_duration_seconds(s.get("duration_seconds"), s.get("duration"))
        thumbs = s.get("thumbnails") or []
        thumb = str(thumbs[-1].get("url") or "").strip() if thumbs and isinstance(thumbs[-1], dict) else None
        if not thumb and vid:
            thumb = f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"

        item = CatalogSongItem(
            video_id=vid or None,
            track_id=None,
            title=title,
            artist=artist,
            album=album or None,
            duration_seconds=dur_sec,
            thumbnail_url=thumb,
            too_long=bool(dur_sec is not None and dur_sec > max_duration),
        )
        scored.append((item, 40.0 - idx * 0.4))
    return scored


def _fetch_ytdlp_songs_sync(
    clean: str,
    max_duration: float,
) -> list[tuple[CatalogSongItem, float]]:
    search_opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
    }
    try:
        with _create_ytdl(search_opts) as ydl:
            info = ydl.extract_info(f"ytsearch10:{clean}", download=False) or {}
    except Exception:
        return []

    entries = info.get("entries") or []
    scored: list[tuple[CatalogSongItem, float]] = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        vid = str(entry.get("id") or "").strip()
        raw_title = str(entry.get("title") or "").strip()
        raw_dur = entry.get("duration")
        dur_sec = float(raw_dur) if isinstance(raw_dur, (int, float)) and raw_dur > 0 else None
        if not vid or not _VIDEO_ID_RE.match(vid) or not raw_title or dur_sec is None:
            continue

        channel = str(entry.get("channel") or entry.get("uploader") or "").strip()
        title, artist = _extract_yt_display_fields(raw_title, channel)
        thumbs = entry.get("thumbnails") or []
        thumb = (
            str(thumbs[-1].get("url") or "").strip()
            if thumbs and isinstance(thumbs[-1], dict)
            else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
        )
        raw_norm = raw_title.lower()
        boost = 34.0 if _OFFICIAL_BOOST_RE.search(raw_norm) else 8.0

        item = CatalogSongItem(
            video_id=vid,
            track_id=None,
            title=title,
            artist=artist,
            album=None,
            duration_seconds=round(dur_sec, 2),
            thumbnail_url=thumb,
            too_long=bool(dur_sec > max_duration),
        )
        scored.append((item, boost - idx * 0.4))
    return scored


def _score_song_candidate(
    item: CatalogSongItem,
    base_boost: float,
    query_tokens: list[str],
    raw_hint: str = "",
) -> float:
    score = base_boost
    haystack = f"{item.title} {item.artist} {item.album or ''} {raw_hint}".lower()
    norm_haystack = _normalize_text(haystack)

    matched_tokens = sum(1 for tok in query_tokens if tok in norm_haystack)
    score += matched_tokens * 14.0
    if query_tokens and matched_tokens == len(query_tokens):
        score += 12.0

    # Reward official artist match directly against query tokens
    artist_tokens = [t for t in _normalize_text(item.artist).split() if len(t) >= 2]
    if any(tok in query_tokens for tok in artist_tokens):
        score += 22.0

    for pattern, penalty in _LOW_QUALITY_PENALTIES:
        if pattern.search(haystack):
            score -= penalty

    if item.too_long:
        score -= 40.0

    return score


def _rank_and_dedupe_songs(
    candidates: list[tuple[CatalogSongItem, float]],
    query: str,
) -> list[CatalogSongItem]:
    query_tokens = [tok for tok in _normalize_text(query).split() if tok]
    merged: dict[tuple[str, str], tuple[CatalogSongItem, float]] = {}

    for item, base_boost in candidates:
        score = _score_song_candidate(item, base_boost, query_tokens)
        key = _dedupe_song_key(item.title, item.artist)
        prev = merged.get(key)
        if prev is None:
            merged[key] = (item, score)
        else:
            prev_item, prev_score = prev
            # Merge metadata: keep highest scored primary fields + borrow missing video_id or art
            if score > prev_score:
                winner = item.model_copy(
                    update={
                        "video_id": item.video_id or prev_item.video_id,
                        "track_id": item.track_id or prev_item.track_id,
                        "album": item.album or prev_item.album,
                        "thumbnail_url": (
                            item.thumbnail_url
                            if (item.track_id and item.thumbnail_url)
                            else (prev_item.thumbnail_url or item.thumbnail_url)
                        ),
                    }
                )
                merged[key] = (winner, score)
            else:
                winner = prev_item.model_copy(
                    update={
                        "video_id": prev_item.video_id or item.video_id,
                        "track_id": prev_item.track_id or item.track_id,
                        "album": prev_item.album or item.album,
                        "thumbnail_url": (
                            prev_item.thumbnail_url
                            if (prev_item.track_id and prev_item.thumbnail_url)
                            else (prev_item.thumbnail_url or item.thumbnail_url)
                        ),
                    }
                )
                merged[key] = (winner, prev_score)

    ranked = sorted(merged.values(), key=lambda pair: pair[1], reverse=True)
    return [pair[0] for pair in ranked[:18]]


async def search_catalog(
    query: str,
    filter_type: CatalogFilter = "songs",
    max_duration: float = 600.0,
    country: str = "US",
) -> CatalogSearchResponse:
    clean = query.strip()
    if not clean:
        return CatalogSearchResponse(query="", filter=filter_type)

    cc = resolve_itunes_country(country, clean)
    songs: list[CatalogSongItem] = []
    albums: list[CatalogAlbumItem] = []
    artists: list[CatalogArtistItem] = []

    if filter_type == "songs":
        itunes_res, ytm_res, ytdl_res = await asyncio.gather(
            _fetch_itunes_songs(clean, country, max_duration),
            asyncio.to_thread(_fetch_ytmusic_songs_sync, clean, max_duration),
            asyncio.to_thread(_fetch_ytdlp_songs_sync, clean, max_duration),
        )
        combined = [*itunes_res, *ytm_res, *ytdl_res]
        songs = _rank_and_dedupe_songs(combined, clean)
    else:
        entity = "album" if filter_type == "albums" else "musicArtist"
        limit = 16 if filter_type == "albums" else 12
        async with _build_async_client() as client:
            resp = await client.get(
                ITUNES_SEARCH_URL,
                params={
                    "term": clean,
                    "country": cc,
                    "media": "music",
                    "entity": entity,
                    "limit": limit,
                },
            )
            resp.raise_for_status()
            raw_items = resp.json().get("results") or []

        if filter_type == "albums":
            for raw in raw_items:
                if not isinstance(raw, dict):
                    continue
                cid = str(raw.get("collectionId") or "").strip()
                title = str(raw.get("collectionName") or "").strip()
                if not cid or not title:
                    continue
                artist = str(raw.get("artistName") or "").strip()
                release_date = str(raw.get("releaseDate") or "").strip()
                year = release_date[:4] if len(release_date) >= 4 and release_date[:4].isdigit() else None
                albums.append(
                    CatalogAlbumItem(
                        browse_id=cid,
                        title=title,
                        artist=artist,
                        year=year,
                        thumbnail_url=upscale_itunes_artwork(raw.get("artworkUrl100")),
                    )
                )
        else:
            for raw in raw_items:
                if not isinstance(raw, dict):
                    continue
                aid = str(raw.get("artistId") or "").strip()
                name = str(raw.get("artistName") or "").strip()
                if not aid or not name:
                    continue
                genre = str(raw.get("primaryGenreName") or "").strip() or None
                artists.append(
                    CatalogArtistItem(
                        browse_id=aid,
                        name=name,
                        subscribers=genre,
                        thumbnail_url=None,
                    )
                )

    return CatalogSearchResponse(
        query=clean,
        filter=filter_type,
        songs=songs,
        albums=albums,
        artists=artists,
    )


async def get_album_detail(
    browse_id: str,
    max_duration: float = 600.0,
    country: str = "US",
) -> CatalogAlbumDetailResponse:
    cc = resolve_itunes_country(country)
    async with _build_async_client() as client:
        resp = await client.get(
            ITUNES_LOOKUP_URL,
            params={
                "id": browse_id,
                "country": cc,
                "entity": "song",
                "limit": 50,
            },
        )
        resp.raise_for_status()
        results = resp.json().get("results") or []

    if not results:
        raise CatalogError(f"Album '{browse_id}' not found")

    header = next(
        (r for r in results if isinstance(r, dict) and r.get("wrapperType") == "collection"),
        results[0],
    )
    title = str(header.get("collectionName") or browse_id).strip()
    artist = str(header.get("artistName") or "").strip()
    release_date = str(header.get("releaseDate") or "").strip()
    year = release_date[:4] if len(release_date) >= 4 and release_date[:4].isdigit() else None
    cover = upscale_itunes_artwork(header.get("artworkUrl100"))

    tracks: list[CatalogSongItem] = []
    for raw in results:
        if not isinstance(raw, dict):
            continue
        if raw.get("wrapperType") == "track" or raw.get("kind") == "song":
            parsed = _parse_itunes_song(
                raw,
                max_duration,
                fallback_album=title,
                fallback_art=cover,
            )
            if parsed is not None:
                tracks.append(parsed)

    return CatalogAlbumDetailResponse(
        browse_id=browse_id,
        title=title,
        artist=artist,
        year=year,
        thumbnail_url=cover,
        tracks=tracks,
    )


async def get_artist_detail(
    browse_id: str,
    max_duration: float = 600.0,
    country: str = "US",
) -> CatalogArtistDetailResponse:
    cc = resolve_itunes_country(country)
    async with _build_async_client() as client:
        songs_req = client.get(
            ITUNES_LOOKUP_URL,
            params={"id": browse_id, "country": cc, "entity": "song", "limit": 15},
        )
        albums_req = client.get(
            ITUNES_LOOKUP_URL,
            params={"id": browse_id, "country": cc, "entity": "album", "limit": 12},
        )
        songs_resp, albums_resp = await asyncio.gather(songs_req, albums_req)
        songs_resp.raise_for_status()
        albums_resp.raise_for_status()
        song_rows = songs_resp.json().get("results") or []
        album_rows = albums_resp.json().get("results") or []

    if not song_rows and not album_rows:
        raise CatalogError(f"Artist '{browse_id}' not found")

    artist_header = next(
        (
            r
            for r in (song_rows + album_rows)
            if isinstance(r, dict) and r.get("wrapperType") == "artist"
        ),
        {},
    )
    name = str(artist_header.get("artistName") or browse_id).strip()

    top_songs: list[CatalogSongItem] = []
    for raw in song_rows:
        if not isinstance(raw, dict):
            continue
        if raw.get("wrapperType") == "track" or raw.get("kind") == "song":
            parsed = _parse_itunes_song(raw, max_duration)
            if parsed is not None:
                top_songs.append(parsed)

    albums: list[CatalogAlbumItem] = []
    for raw in album_rows:
        if not isinstance(raw, dict):
            continue
        if raw.get("wrapperType") == "collection":
            cid = str(raw.get("collectionId") or "").strip()
            alb_title = str(raw.get("collectionName") or "").strip()
            if not cid or not alb_title:
                continue
            release_date = str(raw.get("releaseDate") or "").strip()
            year = (
                release_date[:4]
                if len(release_date) >= 4 and release_date[:4].isdigit()
                else None
            )
            albums.append(
                CatalogAlbumItem(
                    browse_id=cid,
                    title=alb_title,
                    artist=str(raw.get("artistName") or name).strip(),
                    year=year,
                    thumbnail_url=upscale_itunes_artwork(raw.get("artworkUrl100")),
                )
            )

    thumb = (
        albums[0].thumbnail_url
        if albums and albums[0].thumbnail_url
        else top_songs[0].thumbnail_url
        if top_songs
        else None
    )

    return CatalogArtistDetailResponse(
        browse_id=browse_id,
        name=name,
        thumbnail_url=thumb,
        top_songs=top_songs,
        albums=albums,
    )


def _pick_best_duration_candidate(
    candidates: list[tuple[str, float | None]],
    target_duration: float | None,
    max_duration: float,
) -> str | None:
    valid: list[tuple[float, str]] = []
    for idx, (vid, dur) in enumerate(candidates):
        if not _VIDEO_ID_RE.match(vid):
            continue
        if dur is not None and dur > max_duration:
            continue
        if target_duration and target_duration > 0 and dur is not None and dur > 0:
            score = abs(dur - target_duration) + idx * 0.25
        else:
            score = 100.0 + idx
        valid.append((score, vid))
    if not valid:
        return None
    valid.sort(key=lambda pair: pair[0])
    return valid[0][1]


def _resolve_audio_target_for_itunes_track(
    title: str,
    artist: str | None,
    duration_seconds: float | None,
    max_duration: float,
) -> tuple[str, str]:
    search_term = f"{artist} {title}".strip() if artist else title.strip()
    if not search_term:
        raise CatalogError("No track query provided")

    # Tier 1: ytmusicapi official studio song match by duration similarity
    try:
        ytm = _get_ytmusic()
        raw_songs = ytm.search(search_term, filter="songs", limit=5) or []
        ytm_candidates: list[tuple[str, float | None]] = []
        for s in raw_songs:
            if not isinstance(s, dict):
                continue
            vid = str(s.get("videoId") or "").strip()
            dur = parse_duration_seconds(s.get("duration_seconds"), s.get("duration"))
            if vid:
                ytm_candidates.append((vid, dur))
        best_vid = _pick_best_duration_candidate(
            ytm_candidates, duration_seconds, max_duration
        )
        if best_vid:
            return f"https://www.youtube.com/watch?v={best_vid}", best_vid
    except Exception:
        pass

    # Tier 2: yt-dlp ytsearch3 fallback
    try:
        search_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": True,
        }
        with _create_ytdl(search_opts) as ydl:
            info = ydl.extract_info(f"ytsearch3:{search_term} audio", download=False) or {}
        entries = info.get("entries") or []
        ytdl_candidates: list[tuple[str, float | None]] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            vid = str(entry.get("id") or "").strip()
            raw_dur = entry.get("duration")
            dur = float(raw_dur) if isinstance(raw_dur, (int, float)) else None
            if vid:
                ytdl_candidates.append((vid, dur))
        best_vid = _pick_best_duration_candidate(
            ytdl_candidates, duration_seconds, max_duration
        )
        if best_vid:
            return f"https://www.youtube.com/watch?v={best_vid}", best_vid
    except Exception:
        pass

    raise CatalogError(f"Could not find an audio stream matching '{search_term}'")


def _sanitize_filename_part(value: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', " ", value).strip()
    return re.sub(r"\s+", " ", cleaned)[:120]


_YTDLP_CLIENT_TIERS: tuple[list[str], ...] = (
    ["android_vr", "tv"],
    ["ios", "mweb"],
    ["web_safari", "default"],
)


def _extract_info_with_client_fallback(
    url: str,
    base_opts: dict[str, Any],
    download: bool,
    tmp_dir: Path | None = None,
) -> dict[str, Any]:
    """Run yt-dlp extract_info across multiple YouTube player_client tiers to avoid HTTP 403."""
    last_exc: Exception | None = None
    for idx, clients in enumerate(_YTDLP_CLIENT_TIERS):
        if download and idx > 0 and tmp_dir is not None and tmp_dir.exists():
            for part_file in tmp_dir.glob("*.part"):
                part_file.unlink(missing_ok=True)

        attempt_opts = dict(base_opts)
        existing_extractor_args = dict(attempt_opts.get("extractor_args") or {})
        existing_yt_args = dict(existing_extractor_args.get("youtube") or {})
        existing_yt_args["player_client"] = list(clients)
        existing_extractor_args["youtube"] = existing_yt_args
        attempt_opts["extractor_args"] = existing_extractor_args

        try:
            with _create_ytdl(attempt_opts) as ydl:
                return ydl.extract_info(url, download=download) or {}
        except CatalogError:
            raise
        except Exception as exc:
            last_exc = exc
            continue

    raise CatalogError(f"Failed to download audio stream: {last_exc}") from last_exc


def import_youtube_audio(
    req: CatalogImportRequest,
    settings: Settings,
    cache: CacheManager,
) -> UploadResponse:
    if (req.video_id or "").strip() or (req.url or "").strip():
        norm_url, vid = validate_import_target(req.video_id, req.url)
        source_kind = "youtube_url"
    else:
        norm_url, vid = _resolve_audio_target_for_itunes_track(
            req.title or "",
            req.artist,
            req.duration_seconds,
            settings.max_duration_seconds,
        )
        source_kind = "itunes"

    if (
        req.duration_seconds is not None
        and req.duration_seconds > settings.max_duration_seconds
    ):
        raise CatalogError(
            f"Track duration {req.duration_seconds:.0f}s exceeds limit of "
            f"{settings.max_duration_seconds:.0f}s (10 minutes)"
        )

    settings.ensure_dirs()
    ffmpeg_bin = resolve_ffmpeg_bin(settings.ffmpeg_bin)
    ffprobe_bin = resolve_ffprobe_bin(settings.ffprobe_bin)
    tmp_dir = settings.uploads_dir / f"ytdl_{uuid.uuid4().hex}"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    try:
        probe_opts = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "noplaylist": True,
            "ffmpeg_location": ffmpeg_bin,
        }
        info = _extract_info_with_client_fallback(
            norm_url,
            probe_opts,
            download=False,
        )

        pre_duration = info.get("duration")
        if (
            isinstance(pre_duration, (int, float))
            and pre_duration > settings.max_duration_seconds
        ):
            raise CatalogError(
                f"Track duration {pre_duration:.0f}s exceeds limit of "
                f"{settings.max_duration_seconds:.0f}s (10 minutes)"
            )

        dl_opts = {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": str(tmp_dir / "%(id)s.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "ffmpeg_location": ffmpeg_bin,
        }
        dl_info = (
            _extract_info_with_client_fallback(
                norm_url,
                dl_opts,
                download=True,
                tmp_dir=tmp_dir,
            )
            or info
        )

        candidates = [
            p
            for p in tmp_dir.iterdir()
            if p.is_file() and not p.name.endswith(".part")
        ]
        if not candidates:
            raise CatalogError("Failed to download audio stream")

        audio_path = candidates[0]
        ext = audio_path.suffix.lower()

        if ext not in settings.allowed_extensions:
            converted_path = tmp_dir / f"{vid}.m4a"
            try:
                proc = subprocess.run(
                    [
                        ffmpeg_bin,
                        "-nostdin",
                        "-y",
                        "-v",
                        "error",
                        "-i",
                        str(audio_path),
                        "-vn",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "256k",
                        str(converted_path),
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=120,
                    check=False,
                    **subprocess_hidden_kwargs(),
                )
            except subprocess.TimeoutExpired as exc:
                raise CatalogError("Audio container conversion timed out") from exc
            if proc.returncode != 0 or not converted_path.exists():
                raise CatalogError(
                    f"Audio container conversion failed: {proc.stderr.strip()}"
                )
            audio_path.unlink(missing_ok=True)
            audio_path = converted_path
            ext = ".m4a"

        if audio_path.stat().st_size > settings.max_upload_bytes:
            raise CatalogError("Downloaded audio exceeds 150 MB limit")

        sha256 = compute_sha256_file(audio_path)

        resolved_title = (
            (req.title or "").strip()
            or str(dl_info.get("track") or dl_info.get("title") or vid).strip()
        )
        resolved_artist = (
            (req.artist or "").strip()
            or str(dl_info.get("artist") or dl_info.get("uploader") or "").strip()
            or None
        )
        resolved_album = (req.album or "").strip() or (
            str(dl_info.get("album") or "").strip() or None
        )
        resolved_thumb = (req.thumbnail_url or "").strip() or (
            str(dl_info.get("thumbnail") or "").strip() or None
        )

        safe_title = _sanitize_filename_part(resolved_title) or vid
        safe_artist = _sanitize_filename_part(resolved_artist) if resolved_artist else ""
        display_name = (
            f"{safe_artist} - {safe_title}{ext}" if safe_artist else f"{safe_title}{ext}"
        )

        existing = cache.get_upload(sha256)
        if existing is not None:
            if cache.get_source_meta(sha256) is None:
                cache.save_source_meta(
                    sha256,
                    {
                        "title": resolved_title,
                        "artist": resolved_artist,
                        "album": resolved_album,
                        "thumbnail_url": resolved_thumb,
                        "duration_seconds": existing.metadata.duration_seconds,
                        "source_url": norm_url,
                        "video_id": vid,
                        "source_kind": source_kind,
                    },
                )
            return existing

        try:
            metadata = probe_audio_metadata(
                audio_path,
                max_duration_seconds=settings.max_duration_seconds,
                ffprobe_bin=ffprobe_bin,
            )
        except AudioValidationError as exc:
            raise CatalogError(str(exc)) from exc

        upload_resp = cache.save_upload(
            sha256=sha256,
            temp_file=audio_path,
            extension=ext,
            filename=display_name,
            metadata=metadata,
        )

        cache.save_source_meta(
            sha256,
            {
                "title": resolved_title,
                "artist": resolved_artist,
                "album": resolved_album,
                "thumbnail_url": resolved_thumb,
                "duration_seconds": metadata.duration_seconds,
                "source_url": norm_url,
                "video_id": vid,
                "source_kind": source_kind,
            },
        )
        return upload_resp
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
