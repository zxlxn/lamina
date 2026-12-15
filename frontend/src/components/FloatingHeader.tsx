import { useEffect, useState } from "react";
import { FolderOpen, Library, Music } from "lucide-react";
import { useI18n } from "../i18n/I18nContext";
import type { Locale } from "../i18n/types";
import type {
  SeparationResult,
  TrackEnrichmentResponse,
  UploadResponse,
} from "../types/api";
import { resolveApiUrl } from "../desktop/runtime";
import { QuarterRestLogo } from "./QuarterRestLogo";

interface FloatingHeaderProps {
  upload: UploadResponse | null;
  separation: SeparationResult | null;
  enrichment: TrackEnrichmentResponse | null;
  onOpenNewSong?: () => void;
  onOpenLibrary: () => void;
  libraryCount: number;
  activeJobCount: number;
  libraryOpen?: boolean;
  studioMode?: boolean;
}

const LOCALE_OPTIONS: Array<{ id: Locale; label: string }> = [
  { id: "ko", label: "KO" },
  { id: "ja", label: "JA" },
  { id: "en", label: "EN" },
];

function stripExtension(filename: string): string {
  const cleaned = filename.replace(/\.[^/.]+$/, "");
  return cleaned || filename;
}

function formatMinutesSeconds(seconds: number): string {
  const safe = Math.max(0, Math.round(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function FloatingHeader({
  upload,
  separation,
  enrichment,
  onOpenNewSong,
  onOpenLibrary,
  libraryCount,
  activeJobCount,
  libraryOpen = false,
  studioMode = false,
}: FloatingHeaderProps) {
  const { locale, setLocale, messages } = useI18n();
  const [imgFailed, setImgFailed] = useState(false);

  const coverUrl = enrichment?.cover_url
    ? resolveApiUrl(enrichment.cover_url)
    : null;
  useEffect(() => {
    setImgFailed(false);
  }, [coverUrl]);

  const displayTitle = enrichment?.title
    ? enrichment.title
    : upload
      ? stripExtension(upload.filename)
      : "";

  return (
    <header
      className={
        studioMode
          ? "floating-header-wrap floating-header-wrap--studio"
          : "floating-header-wrap"
      }
    >
      <div
        className={`floating-header liquid-glass ${studioMode ? "floating-header--wide" : ""}`}
      >
        <div className="brand-group">
          <QuarterRestLogo size={30} />
          <span className="brand-title">Lamina</span>
        </div>

        <div className="header-meta-group">
          {upload && (
            <div className="meta-pill" title={displayTitle}>
              {coverUrl && !imgFailed ? (
                <img
                  src={coverUrl}
                  alt=""
                  className="header-cover-thumb"
                  referrerPolicy="no-referrer"
                  onError={() => setImgFailed(true)}
                />
              ) : (
                <span className="header-cover-fallback aurora-placeholder">
                  <Music size={11} strokeWidth={1.5} />
                </span>
              )}
              <span className="meta-pill-name">{displayTitle}</span>
              <span className="mono-num">
                {formatMinutesSeconds(upload.metadata.duration_seconds)}
              </span>
              {separation && (
                <>
                  <span>·</span>
                  <span className="mono-num">
                    {separation.bpm.toFixed(0)} {messages.header.bpmUnit}
                  </span>
                  <span>·</span>
                  <span className="mono-num">{separation.key_label}</span>
                </>
              )}
            </div>
          )}

          <button
            type="button"
            className={`btn header-library-btn ${
              libraryOpen ? "header-library-btn--active" : ""
            }`}
            aria-expanded={libraryOpen}
            onClick={onOpenLibrary}
          >
            <Library size={13} strokeWidth={1.5} />
            <span>{messages.header.libraryBtn}</span>
            {activeJobCount > 0 ? (
              <span className="header-library-count mono-num">
                <span className="header-library-dot" aria-hidden="true" />
                {activeJobCount}
              </span>
            ) : libraryCount > 0 ? (
              <span className="header-library-count mono-num">
                {libraryCount}
              </span>
            ) : null}
          </button>

          {upload && onOpenNewSong && (
            <button
              type="button"
              className="btn header-new-song-btn"
              onClick={onOpenNewSong}
            >
              <FolderOpen size={13} strokeWidth={1.5} />
              {messages.header.openNewSong}
            </button>
          )}

          <div
            className="lang-toggle"
            role="group"
            aria-label="Language switcher"
          >
            {LOCALE_OPTIONS.map((opt) => (
              <button
                key={opt.id}
                type="button"
                className={`lang-btn ${locale === opt.id ? "lang-btn--active" : ""}`}
                onClick={() => setLocale(opt.id)}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      </div>
    </header>
  );
}
