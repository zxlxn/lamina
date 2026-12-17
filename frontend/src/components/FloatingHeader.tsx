import { useEffect, useRef, useState } from "react";
import {
  FolderOpen,
  Library,
  Music,
  Settings,
  Share2,
  SlidersHorizontal,
  User,
} from "lucide-react";
import { useI18n } from "../i18n/I18nContext";
import { useSettings } from "../state/settingsStore";
import type {
  SeparationResult,
  TrackAnalysisPatchRequest,
  TrackEnrichmentResponse,
  UploadResponse,
} from "../types/api";
import { resolveApiUrl } from "../desktop/runtime";
import { QuarterRestLogo } from "./QuarterRestLogo";

const TONIC_OPTIONS = [
  "C",
  "C#",
  "D",
  "D#",
  "E",
  "F",
  "F#",
  "G",
  "G#",
  "A",
  "A#",
  "B",
];

interface FloatingHeaderProps {
  upload: UploadResponse | null;
  separation: SeparationResult | null;
  enrichment: TrackEnrichmentResponse | null;
  onOpenNewSong?: () => void;
  onOpenLibrary: () => void;
  onOpenSettings: () => void;
  onExportBundle?: () => void;
  bundleExporting?: boolean;
  onUpdateAnalysis?: (payload: TrackAnalysisPatchRequest) => Promise<void>;
  libraryCount: number;
  activeJobCount: number;
  libraryOpen?: boolean;
  studioMode?: boolean;
}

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
  onOpenSettings,
  onExportBundle,
  bundleExporting = false,
  onUpdateAnalysis,
  libraryCount,
  activeJobCount,
  libraryOpen = false,
  studioMode = false,
}: FloatingHeaderProps) {
  const { messages } = useI18n();
  const { settings } = useSettings();
  const [imgFailed, setImgFailed] = useState(false);
  const [popoverOpen, setPopoverOpen] = useState(false);
  const [bpmInput, setBpmInput] = useState("120");
  const [keyTonic, setKeyTonic] = useState("C");
  const [keyMode, setKeyMode] = useState<"major" | "minor">("major");
  const [saving, setSaving] = useState(false);
  const anchorRef = useRef<HTMLDivElement | null>(null);

  const coverUrl = enrichment?.cover_url
    ? resolveApiUrl(enrichment.cover_url)
    : null;
  useEffect(() => {
    setImgFailed(false);
  }, [coverUrl]);

  useEffect(() => {
    if (!separation) {
      setPopoverOpen(false);
      return;
    }
    setBpmInput(String(Math.round(separation.bpm * 10) / 10));
    setKeyTonic(TONIC_OPTIONS.includes(separation.key_tonic) ? separation.key_tonic : "C");
    setKeyMode(separation.key_mode === "minor" ? "minor" : "major");
  }, [separation?.sha256, separation?.bpm, separation?.key_tonic, separation?.key_mode, separation]);

  useEffect(() => {
    if (!popoverOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (anchorRef.current && !anchorRef.current.contains(event.target as Node)) {
        setPopoverOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setPopoverOpen(false);
      }
    };
    window.addEventListener("mousedown", onPointerDown);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("mousedown", onPointerDown);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [popoverOpen]);

  const handleTogglePopover = () => {
    if (!separation || !onUpdateAnalysis) return;
    if (!popoverOpen) {
      setBpmInput(String(Math.round(separation.bpm * 10) / 10));
      setKeyTonic(TONIC_OPTIONS.includes(separation.key_tonic) ? separation.key_tonic : "C");
      setKeyMode(separation.key_mode === "minor" ? "minor" : "major");
    }
    setPopoverOpen((prev) => !prev);
  };

  const handleMultiplyBpm = (factor: number) => {
    const parsed = Number.parseFloat(bpmInput);
    const base = Number.isFinite(parsed) && parsed > 0 ? parsed : separation?.bpm ?? 120;
    const next = Math.min(240, Math.max(40, Math.round(base * factor * 10) / 10));
    setBpmInput(String(next));
  };

  const handleRelativeKey = () => {
    const idx = TONIC_OPTIONS.indexOf(keyTonic);
    if (idx < 0) return;
    if (keyMode === "major") {
      setKeyTonic(TONIC_OPTIONS[(idx + 9) % 12]);
      setKeyMode("minor");
    } else {
      setKeyTonic(TONIC_OPTIONS[(idx + 3) % 12]);
      setKeyMode("major");
    }
  };

  const handleApplyAnalysis = async () => {
    if (!separation || !onUpdateAnalysis || saving) return;
    const parsed = Number.parseFloat(bpmInput);
    const clampedBpm =
      Number.isFinite(parsed) && parsed > 0
        ? Math.min(240, Math.max(40, Math.round(parsed * 10) / 10))
        : separation.bpm;
    setSaving(true);
    try {
      await onUpdateAnalysis({
        bpm: clampedBpm,
        key_tonic: keyTonic,
        key_mode: keyMode,
        requantize_midi: true,
      });
      setPopoverOpen(false);
    } finally {
      setSaving(false);
    }
  };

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
            <div className="meta-pill-anchor" ref={anchorRef}>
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
                    {onUpdateAnalysis ? (
                      <button
                        type="button"
                        className="meta-pill-analysis-btn mono-num"
                        title={messages.header.editBpmKey}
                        aria-expanded={popoverOpen}
                        onClick={handleTogglePopover}
                      >
                        <span>
                          {separation.bpm.toFixed(0)} {messages.header.bpmUnit}
                        </span>
                        <span>·</span>
                        <span>{separation.key_label}</span>
                        <SlidersHorizontal size={11} strokeWidth={1.5} />
                      </button>
                    ) : (
                      <>
                        <span className="mono-num">
                          {separation.bpm.toFixed(0)} {messages.header.bpmUnit}
                        </span>
                        <span>·</span>
                        <span className="mono-num">{separation.key_label}</span>
                      </>
                    )}
                  </>
                )}
              </div>

              {popoverOpen && separation && onUpdateAnalysis && (
                <div
                  className="analysis-popover glass-window"
                  role="dialog"
                  aria-label={messages.header.editBpmKey}
                >
                  <div className="analysis-popover-title">
                    {messages.header.editBpmKey}
                  </div>

                  <div className="analysis-popover-row">
                    <label className="analysis-popover-label" htmlFor="header-bpm-input">
                      {messages.header.bpmLabel}
                    </label>
                    <div className="analysis-popover-bpm-group">
                      <input
                        id="header-bpm-input"
                        type="number"
                        className="analysis-bpm-input mono-num"
                        min={40}
                        max={240}
                        step={0.5}
                        value={bpmInput}
                        onChange={(e) => setBpmInput(e.target.value)}
                      />
                      <div className="analysis-popover-quick">
                        <button
                          type="button"
                          className="btn"
                          onClick={() => handleMultiplyBpm(0.5)}
                        >
                          ×0.5
                        </button>
                        <button
                          type="button"
                          className="btn"
                          onClick={() => handleMultiplyBpm(2)}
                        >
                          ×2
                        </button>
                      </div>
                    </div>
                  </div>

                  <div className="analysis-popover-row">
                    <label className="analysis-popover-label" htmlFor="header-key-select">
                      {messages.header.keyLabel}
                    </label>
                    <div className="analysis-popover-key-group">
                      <select
                        id="header-key-select"
                        className="analysis-key-select mono-num"
                        value={keyTonic}
                        onChange={(e) => setKeyTonic(e.target.value)}
                      >
                        {TONIC_OPTIONS.map((tonic) => (
                          <option key={tonic} value={tonic}>
                            {tonic}
                          </option>
                        ))}
                      </select>
                      <button
                        type="button"
                        className={`btn ${keyMode === "major" ? "btn--active" : ""}`}
                        onClick={() => setKeyMode("major")}
                      >
                        {messages.header.major}
                      </button>
                      <button
                        type="button"
                        className={`btn ${keyMode === "minor" ? "btn--active" : ""}`}
                        onClick={() => setKeyMode("minor")}
                      >
                        {messages.header.minor}
                      </button>
                    </div>
                  </div>

                  <div className="analysis-popover-actions">
                    <button
                      type="button"
                      className="btn"
                      onClick={handleRelativeKey}
                    >
                      {messages.header.relativeKey}
                    </button>
                    <div className="analysis-popover-submit-group">
                      <button
                        type="button"
                        className="btn"
                        disabled={saving}
                        onClick={() => setPopoverOpen(false)}
                      >
                        {messages.header.cancel}
                      </button>
                      <button
                        type="button"
                        className="btn btn--primary"
                        disabled={saving}
                        onClick={() => void handleApplyAnalysis()}
                      >
                        {saving ? messages.header.saving : messages.header.apply}
                      </button>
                    </div>
                  </div>
                </div>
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

          {upload && separation && onExportBundle && (
            <button
              type="button"
              className="btn"
              disabled={bundleExporting}
              title={messages.bundle.exportTooltip}
              onClick={onExportBundle}
            >
              <Share2 size={13} strokeWidth={1.5} />
              <span>
                {bundleExporting
                  ? messages.bundle.exporting
                  : messages.bundle.exportBtn}
              </span>
            </button>
          )}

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

          <button
            type="button"
            className="btn header-profile-btn"
            aria-label={messages.header.profileSettings}
            title={messages.header.profileSettings}
            onClick={onOpenSettings}
          >
            <User size={13} strokeWidth={1.5} />
            {settings.displayName.trim() ? (
              <span className="header-profile-name">
                {settings.displayName.trim()}
              </span>
            ) : (
              <Settings size={13} strokeWidth={1.5} />
            )}
          </button>
        </div>
      </div>
    </header>
  );
}
