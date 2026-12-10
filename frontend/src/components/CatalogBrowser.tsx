import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { ArrowLeft, ChevronRight, Disc, Music, Search, User, X } from "lucide-react";
import {
  fetchCatalogAlbum,
  fetchCatalogArtist,
  fetchCatalogSuggestions,
  searchCatalog,
} from "../api/client";
import { useI18n } from "../i18n/I18nContext";
import type { Locale } from "../i18n/types";
import type {
  CatalogAlbumDetailResponse,
  CatalogArtistDetailResponse,
  CatalogFilter,
  CatalogImportRequest,
  CatalogSearchResponse,
  CatalogSongItem,
} from "../types/api";

interface CatalogBrowserProps {
  disabled?: boolean;
  onImportTrack: (req: CatalogImportRequest) => void;
}

const RECENT_STORAGE_KEY = "lamina_recent_searches";
const MAX_RECENT = 6;

function localeToCountry(locale: Locale): string {
  if (locale === "ko") return "KR";
  if (locale === "ja") return "JP";
  return "US";
}

function isYoutubeUrl(raw: string): boolean {
  const s = raw.trim().toLowerCase();
  return (
    (s.startsWith("http://") || s.startsWith("https://")) &&
    (s.includes("youtube.com") || s.includes("youtu.be"))
  );
}

function formatDuration(seconds: number | null | undefined): string {
  if (!seconds || seconds <= 0) return "--:--";
  const safe = Math.round(seconds);
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function loadRecentSearches(): string[] {
  try {
    const raw = window.localStorage.getItem(RECENT_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed)
      ? parsed.filter((x): x is string => typeof x === "string").slice(0, MAX_RECENT)
      : [];
  } catch {
    return [];
  }
}

function saveRecentSearch(query: string): string[] {
  const clean = query.trim();
  if (!clean || isYoutubeUrl(clean)) return loadRecentSearches();
  const prev = loadRecentSearches().filter(
    (item) => item.toLowerCase() !== clean.toLowerCase(),
  );
  const next = [clean, ...prev].slice(0, MAX_RECENT);
  try {
    window.localStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore storage quota errors
  }
  return next;
}

type DrillView =
  | {
      kind: "album";
      data: CatalogAlbumDetailResponse;
      fromArtist?: CatalogArtistDetailResponse;
    }
  | { kind: "artist"; data: CatalogArtistDetailResponse }
  | null;

export function CatalogBrowser({
  disabled = false,
  onImportTrack,
}: CatalogBrowserProps) {
  const { locale, messages } = useI18n();
  const country = localeToCountry(locale);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const searchSeqRef = useRef(0);
  const skipAutoSearchRef = useRef(false);

  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<CatalogFilter>("songs");
  const [suggestions, setSuggestions] = useState<string[]>([]);
  const [recentSearches, setRecentSearches] = useState<string[]>(() =>
    loadRecentSearches(),
  );
  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [highlightedIdx, setHighlightedIdx] = useState(-1);
  const [failedThumbs, setFailedThumbs] = useState<Set<string>>(() => new Set());

  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [results, setResults] = useState<CatalogSearchResponse | null>(null);
  const [drillView, setDrillView] = useState<DrillView>(null);

  const markThumbFailed = (url: string) => {
    setFailedThumbs((prev) => {
      if (prev.has(url)) return prev;
      const next = new Set(prev);
      next.add(url);
      return next;
    });
  };

  // Debounced iTunes search suggestions (~150ms)
  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed || isYoutubeUrl(trimmed)) {
      setSuggestions([]);
      return;
    }
    const timer = window.setTimeout(() => {
      fetchCatalogSuggestions(trimmed, country)
        .then((resp) => {
          setSuggestions(resp.suggestions);
        })
        .catch(() => {
          setSuggestions([]);
        });
    }, 150);
    return () => window.clearTimeout(timer);
  }, [country, query]);

  // Debounced live search when typing >= 2 characters
  useEffect(() => {
    const trimmed = query.trim();
    if (trimmed.length < 2 || isYoutubeUrl(trimmed)) {
      return;
    }
    if (skipAutoSearchRef.current) {
      skipAutoSearchRef.current = false;
      return;
    }
    const timer = window.setTimeout(() => {
      const seq = searchSeqRef.current + 1;
      searchSeqRef.current = seq;
      setSearching(true);
      setSearchError(null);
      searchCatalog(trimmed, filter, country)
        .then((resp) => {
          if (searchSeqRef.current !== seq) return;
          setResults(resp);
          setDrillView(null);
        })
        .catch((err: unknown) => {
          if (searchSeqRef.current !== seq) return;
          setSearchError(err instanceof Error ? err.message : String(err));
        })
        .finally(() => {
          if (searchSeqRef.current === seq) {
            setSearching(false);
          }
        });
    }, 380);
    return () => window.clearTimeout(timer);
  }, [country, filter, query]);

  // Close autocomplete dropdown on outside click
  useEffect(() => {
    const onDocMouseDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setDropdownOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocMouseDown);
    return () => document.removeEventListener("mousedown", onDocMouseDown);
  }, []);

  const executeSearch = useCallback(
    async (rawQuery: string, targetFilter: CatalogFilter) => {
      const clean = rawQuery.trim();
      if (!clean) return;

      if (isYoutubeUrl(clean)) {
        setDropdownOpen(false);
        onImportTrack({ url: clean });
        return;
      }

      const seq = searchSeqRef.current + 1;
      searchSeqRef.current = seq;
      setRecentSearches(saveRecentSearch(clean));
      setDropdownOpen(false);
      setDrillView(null);
      setSearching(true);
      setSearchError(null);

      try {
        const resp = await searchCatalog(clean, targetFilter, country);
        if (searchSeqRef.current !== seq) return;
        setResults(resp);
      } catch (err: unknown) {
        if (searchSeqRef.current !== seq) return;
        setSearchError(err instanceof Error ? err.message : String(err));
      } finally {
        if (searchSeqRef.current === seq) {
          setSearching(false);
        }
      }
    },
    [country, onImportTrack],
  );

  const handleFilterChange = (nextFilter: CatalogFilter) => {
    setFilter(nextFilter);
    setDrillView(null);
    if (query.trim() && !isYoutubeUrl(query)) {
      void executeSearch(query, nextFilter);
    }
  };

  const handleOpenAlbum = async (
    browseId: string,
    fromArtist?: CatalogArtistDetailResponse,
  ) => {
    setSearching(true);
    setSearchError(null);
    try {
      const detail = await fetchCatalogAlbum(browseId, country);
      setDrillView({ kind: "album", data: detail, fromArtist });
    } catch (err: unknown) {
      setSearchError(err instanceof Error ? err.message : String(err));
    } finally {
      setSearching(false);
    }
  };

  const handleOpenArtist = async (browseId: string) => {
    setSearching(true);
    setSearchError(null);
    try {
      const detail = await fetchCatalogArtist(browseId, country);
      setDrillView({ kind: "artist", data: detail });
    } catch (err: unknown) {
      setSearchError(err instanceof Error ? err.message : String(err));
    } finally {
      setSearching(false);
    }
  };

  const activeDropdownItems =
    query.trim().length > 0 ? suggestions : recentSearches;

  const handleInputKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === "ArrowDown") {
      if (activeDropdownItems.length > 0) {
        event.preventDefault();
        setDropdownOpen(true);
        setHighlightedIdx((prev) =>
          prev + 1 >= activeDropdownItems.length ? 0 : prev + 1,
        );
      }
    } else if (event.key === "ArrowUp") {
      if (activeDropdownItems.length > 0) {
        event.preventDefault();
        setHighlightedIdx((prev) =>
          prev <= 0 ? activeDropdownItems.length - 1 : prev - 1,
        );
      }
    } else if (event.key === "Escape") {
      setDropdownOpen(false);
      setHighlightedIdx(-1);
    } else if (event.key === "Enter") {
      if (event.nativeEvent.isComposing || event.keyCode === 229) {
        return;
      }
      event.preventDefault();
      if (
        dropdownOpen &&
        highlightedIdx >= 0 &&
        highlightedIdx < activeDropdownItems.length
      ) {
        const picked = activeDropdownItems[highlightedIdx];
        skipAutoSearchRef.current = true;
        setQuery(picked);
        setHighlightedIdx(-1);
        void executeSearch(picked, filter);
      } else {
        void executeSearch(query, filter);
      }
    }
  };

  const handlePickSong = (song: CatalogSongItem) => {
    if (disabled || song.too_long) return;
    onImportTrack({
      ...(song.video_id ? { video_id: song.video_id } : {}),
      title: song.title,
      artist: song.artist,
      album: song.album,
      thumbnail_url: song.thumbnail_url,
      duration_seconds: song.duration_seconds,
    });
  };

  const renderSongRow = (song: CatalogSongItem, index: number) => {
    const key = song.track_id || song.video_id || `${song.title}-${index}`;
    const thumbOk = Boolean(song.thumbnail_url && !failedThumbs.has(song.thumbnail_url));
    return (
      <button
        key={key}
        type="button"
        className={`catalog-song-row ${song.too_long ? "catalog-song-row--disabled" : ""}`}
        disabled={disabled || song.too_long}
        onClick={() => handlePickSong(song)}
      >
        <div className="catalog-thumb-wrap">
          {thumbOk ? (
            <img
              src={song.thumbnail_url!}
              alt=""
              className="catalog-thumb"
              loading="lazy"
              referrerPolicy="no-referrer"
              onError={() => markThumbFailed(song.thumbnail_url!)}
            />
          ) : (
            <div className="catalog-thumb-placeholder aurora-placeholder">
              <Music size={16} strokeWidth={1.5} />
            </div>
          )}
        </div>

        <div className="catalog-song-meta">
          <span className="catalog-song-title">{song.title}</span>
          <span className="catalog-song-sub">
            {song.artist}
            {song.album ? ` · ${song.album}` : ""}
          </span>
        </div>

        <div className="catalog-song-right">
          {song.too_long && (
            <span className="mini-badge">{messages.catalog.tooLongBadge}</span>
          )}
          <span className="catalog-song-dur mono-num">
            {formatDuration(song.duration_seconds)}
          </span>
        </div>
      </button>
    );
  };

  return (
    <div className="catalog-browser" ref={wrapRef}>
      <div className="catalog-search-row">
        <div className="catalog-input-box">
          <Search size={15} strokeWidth={1.5} className="catalog-search-icon" />
          <input
            ref={inputRef}
            type="text"
            className="catalog-input"
            value={query}
            disabled={disabled}
            placeholder={messages.catalog.searchPlaceholder}
            onFocus={() => {
              setHighlightedIdx(-1);
              setDropdownOpen(true);
            }}
            onChange={(e) => {
              setQuery(e.target.value);
              setHighlightedIdx(-1);
              setDropdownOpen(true);
            }}
            onKeyDown={handleInputKeyDown}
          />
          {query && (
            <button
              type="button"
              className="catalog-clear-btn"
              aria-label="Clear"
              onClick={() => {
                setQuery("");
                setSuggestions([]);
                setHighlightedIdx(-1);
                inputRef.current?.focus();
              }}
            >
              <X size={13} strokeWidth={1.5} />
            </button>
          )}
        </div>
        <button
          type="button"
          className="btn btn--primary"
          disabled={disabled || searching || !query.trim()}
          onClick={() => void executeSearch(query, filter)}
        >
          {messages.catalog.searchBtn}
        </button>
      </div>

      {dropdownOpen && activeDropdownItems.length > 0 && (
        <div className="catalog-dropdown glass-window" role="listbox">
          {query.trim().length === 0 && (
            <div className="catalog-dropdown-head">
              <span>{messages.catalog.recentSearches}</span>
              <button
                type="button"
                className="catalog-dropdown-clear"
                onClick={() => {
                  try {
                    window.localStorage.removeItem(RECENT_STORAGE_KEY);
                  } catch {
                    // ignore
                  }
                  setRecentSearches([]);
                }}
              >
                {messages.catalog.clearRecent}
              </button>
            </div>
          )}
          {activeDropdownItems.map((item, idx) => (
            <button
              key={item}
              type="button"
              role="option"
              aria-selected={idx === highlightedIdx}
              className={`catalog-dropdown-item ${
                idx === highlightedIdx ? "catalog-dropdown-item--active" : ""
              }`}
              onMouseDown={(e) => {
                e.preventDefault();
                setQuery(item);
                setHighlightedIdx(-1);
                void executeSearch(item, filter);
              }}
            >
              <Search size={12} strokeWidth={1.5} />
              <span>{item}</span>
            </button>
          ))}
        </div>
      )}

      <div className="catalog-toolbar">
        <div className="workspace-seg-group" role="tablist">
          {(
            [
              ["songs", messages.catalog.filterSongs],
              ["albums", messages.catalog.filterAlbums],
              ["artists", messages.catalog.filterArtists],
            ] as Array<[CatalogFilter, string]>
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={filter === id}
              className={`workspace-seg-btn ${
                filter === id ? "workspace-seg-btn--active" : ""
              }`}
              onClick={() => handleFilterChange(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <span className="section-caption">{messages.catalog.pasteUrlHint}</span>
      </div>

      {searchError && (
        <div className="alert-error" role="alert" style={{ marginTop: 0 }}>
          <span>{searchError}</span>
        </div>
      )}

      {searching && (
        <div className="catalog-status">{messages.catalog.searching}</div>
      )}

      {!searching && drillView?.kind === "album" && (
        <div className="catalog-drill">
          <div className="catalog-drill-top">
            <button
              type="button"
              className="btn"
              onClick={() =>
                setDrillView(
                  drillView.fromArtist
                    ? { kind: "artist", data: drillView.fromArtist }
                    : null,
                )
              }
            >
              <ArrowLeft size={13} strokeWidth={1.5} />
              {messages.catalog.back}
            </button>
          </div>

          <div className="catalog-drill-header">
            {drillView.data.thumbnail_url &&
            !failedThumbs.has(drillView.data.thumbnail_url) ? (
              <img
                src={drillView.data.thumbnail_url}
                alt=""
                className="catalog-drill-cover"
                referrerPolicy="no-referrer"
                onError={() => markThumbFailed(drillView.data.thumbnail_url!)}
              />
            ) : (
              <div className="catalog-drill-cover catalog-thumb-placeholder aurora-placeholder">
                <Disc size={24} strokeWidth={1.5} />
              </div>
            )}
            <div className="catalog-drill-info">
              <h3 className="catalog-drill-title">{drillView.data.title}</h3>
              <p className="catalog-song-sub">
                {drillView.data.artist}
                {drillView.data.year ? ` · ${drillView.data.year}` : ""} ·{" "}
                {drillView.data.tracks.length} {messages.catalog.tracksUnit}
              </p>
            </div>
          </div>

          <div className="catalog-results-list">
            {drillView.data.tracks.map(renderSongRow)}
          </div>
        </div>
      )}

      {!searching && drillView?.kind === "artist" && (
        <div className="catalog-drill">
          <div className="catalog-drill-top">
            <button
              type="button"
              className="btn"
              onClick={() => setDrillView(null)}
            >
              <ArrowLeft size={13} strokeWidth={1.5} />
              {messages.catalog.back}
            </button>
          </div>

          <div className="catalog-drill-header">
            {drillView.data.thumbnail_url &&
            !failedThumbs.has(drillView.data.thumbnail_url) ? (
              <img
                src={drillView.data.thumbnail_url}
                alt=""
                className="catalog-artist-avatar"
                referrerPolicy="no-referrer"
                onError={() => markThumbFailed(drillView.data.thumbnail_url!)}
              />
            ) : (
              <div className="catalog-artist-avatar catalog-thumb-placeholder aurora-placeholder">
                <User size={24} strokeWidth={1.5} />
              </div>
            )}
            <div className="catalog-drill-info">
              <h3 className="catalog-drill-title">{drillView.data.name}</h3>
            </div>
          </div>

          {drillView.data.top_songs.length > 0 && (
            <>
              <div className="catalog-section-label">
                {messages.catalog.topSongs}
              </div>
              <div className="catalog-results-list">
                {drillView.data.top_songs.map(renderSongRow)}
              </div>
            </>
          )}

          {drillView.data.albums.length > 0 && (
            <>
              <div className="catalog-section-label">
                {messages.catalog.albums}
              </div>
              <div className="catalog-album-grid">
                {drillView.data.albums.map((alb) => (
                  <button
                    key={alb.browse_id}
                    type="button"
                    className="catalog-album-card"
                    onClick={() =>
                      void handleOpenAlbum(alb.browse_id, drillView.data)
                    }
                  >
                    {alb.thumbnail_url && !failedThumbs.has(alb.thumbnail_url) ? (
                      <img
                        src={alb.thumbnail_url}
                        alt=""
                        className="catalog-album-cover"
                        loading="lazy"
                        referrerPolicy="no-referrer"
                        onError={() => markThumbFailed(alb.thumbnail_url!)}
                      />
                    ) : (
                      <div className="catalog-album-cover catalog-thumb-placeholder aurora-placeholder">
                        <Disc size={22} strokeWidth={1.5} />
                      </div>
                    )}
                    <span className="catalog-album-title">{alb.title}</span>
                    <span className="catalog-album-sub">
                      {alb.year || alb.artist}
                    </span>
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      )}

      {!searching && !drillView && results && (
        <div className="catalog-results-scroll">
          {filter === "songs" &&
            (results.songs.length === 0 ? (
              <div className="catalog-status">{messages.catalog.noResults}</div>
            ) : (
              <div className="catalog-results-list">
                {results.songs.map(renderSongRow)}
              </div>
            ))}

          {filter === "albums" &&
            (results.albums.length === 0 ? (
              <div className="catalog-status">{messages.catalog.noResults}</div>
            ) : (
              <div className="catalog-album-grid">
                {results.albums.map((alb) => (
                  <button
                    key={alb.browse_id}
                    type="button"
                    className="catalog-album-card"
                    onClick={() => void handleOpenAlbum(alb.browse_id)}
                  >
                    {alb.thumbnail_url && !failedThumbs.has(alb.thumbnail_url) ? (
                      <img
                        src={alb.thumbnail_url}
                        alt=""
                        className="catalog-album-cover"
                        loading="lazy"
                        referrerPolicy="no-referrer"
                        onError={() => markThumbFailed(alb.thumbnail_url!)}
                      />
                    ) : (
                      <div className="catalog-album-cover catalog-thumb-placeholder aurora-placeholder">
                        <Disc size={22} strokeWidth={1.5} />
                      </div>
                    )}
                    <span className="catalog-album-title">{alb.title}</span>
                    <span className="catalog-album-sub">
                      {alb.artist}
                      {alb.year ? ` · ${alb.year}` : ""}
                    </span>
                  </button>
                ))}
              </div>
            ))}

          {filter === "artists" &&
            (results.artists.length === 0 ? (
              <div className="catalog-status">{messages.catalog.noResults}</div>
            ) : (
              <div className="catalog-results-list">
                {results.artists.map((art) => (
                  <button
                    key={art.browse_id}
                    type="button"
                    className="catalog-song-row"
                    onClick={() => void handleOpenArtist(art.browse_id)}
                  >
                    <div className="catalog-thumb-wrap">
                      {art.thumbnail_url &&
                      !failedThumbs.has(art.thumbnail_url) ? (
                        <img
                          src={art.thumbnail_url}
                          alt=""
                          className="catalog-thumb catalog-thumb--round"
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          onError={() => markThumbFailed(art.thumbnail_url!)}
                        />
                      ) : (
                        <div className="catalog-thumb-placeholder catalog-thumb--round aurora-placeholder">
                          <User size={16} strokeWidth={1.5} />
                        </div>
                      )}
                    </div>
                    <div className="catalog-song-meta">
                      <span className="catalog-song-title">{art.name}</span>
                      {art.subscribers && (
                        <span className="catalog-song-sub">
                          {art.subscribers}
                        </span>
                      )}
                    </div>
                    <ChevronRight size={15} strokeWidth={1.5} color="#64748B" />
                  </button>
                ))}
              </div>
            ))}
        </div>
      )}
    </div>
  );
}
