import { useEffect, useRef, useState } from "react";
import {
  Download,
  Headphones,
  Music,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  VolumeX,
} from "lucide-react";
import { resolveApiUrl } from "../desktop/runtime";
import type { StemMixerEngine } from "../audio/StemMixerEngine";
import { useI18n } from "../i18n/I18nContext";
import {
  type AudioExportFormat,
  type AudioTrackName,
  type TrackMixSetting,
} from "../types/api";

interface StemSidebarMeta {
  id: AudioTrackName;
  barHex: string;
  playedHex: string;
  textVar: string;
  shortcut: string;
}

const BASE_SIDEBAR_SPECS: StemSidebarMeta[] = [
  {
    id: "vocals",
    barHex: "#5EEAD4",
    playedHex: "#0F766E",
    textVar: "var(--stem-vocals-text)",
    shortcut: "1",
  },
  {
    id: "drums",
    barHex: "#93A8D8",
    playedHex: "#1E3A8A",
    textVar: "var(--stem-drums-text)",
    shortcut: "2",
  },
  {
    id: "bass",
    barHex: "#4FD1C5",
    playedHex: "#115E59",
    textVar: "var(--stem-bass-text)",
    shortcut: "3",
  },
  {
    id: "guitar",
    barHex: "#7DD3FC",
    playedHex: "#0369A1",
    textVar: "var(--stem-guitar-text)",
    shortcut: "4",
  },
  {
    id: "piano",
    barHex: "#A5B4FC",
    playedHex: "#3730A3",
    textVar: "var(--stem-piano-text)",
    shortcut: "5",
  },
  {
    id: "other",
    barHex: "#CBD5E1",
    playedHex: "#475569",
    textVar: "var(--stem-other-text)",
    shortcut: "6",
  },
];

const SPLIT_GUITAR_SIDEBAR_SPECS: StemSidebarMeta[] = [
  {
    id: "guitar_1",
    barHex: "#7DD3FC",
    playedHex: "#0369A1",
    textVar: "var(--stem-guitar-text)",
    shortcut: "4",
  },
  {
    id: "guitar_2",
    barHex: "#67E8F9",
    playedHex: "#0E7490",
    textVar: "var(--stem-guitar-text)",
    shortcut: "4",
  },
];

const SPLIT_SIDEBAR_SPECS: StemSidebarMeta[] = BASE_SIDEBAR_SPECS.flatMap((spec) =>
  spec.id === "guitar" ? SPLIT_GUITAR_SIDEBAR_SPECS : [spec],
);

interface StemSidebarProps {
  tracks: Record<AudioTrackName, TrackMixSetting>;
  hasSplitGuitars?: boolean;
  collapsed: boolean;
  onToggleCollapse: () => void;
  mixerEngine: StemMixerEngine;
  mixerReady: boolean;
  stemsReady?: boolean;
  separationProgress?: number;
  separationEtaText?: string | null;
  separationError?: string | null;
  onRetrySeparation?: () => void;
  exportingFormat: AudioExportFormat | null;
  trackTitle?: string;
  artist?: string | null;
  coverUrl?: string | null;
  bpm?: number;
  keyLabel?: string;
  onUpdateTrack: (stem: AudioTrackName, patch: Partial<TrackMixSetting>) => void;
  onApplyPreset: (preset: "reset" | "no_vocal" | "no_guitar") => void;
  onExportMix: (format: AudioExportFormat) => void;
}

export function StemSidebar({
  tracks,
  hasSplitGuitars = false,
  collapsed,
  onToggleCollapse,
  mixerEngine,
  mixerReady,
  stemsReady = true,
  separationProgress = 0,
  separationEtaText = null,
  separationError = null,
  onRetrySeparation,
  exportingFormat,
  trackTitle,
  artist,
  coverUrl,
  bpm,
  keyLabel,
  onUpdateTrack,
  onApplyPreset,
  onExportMix,
}: StemSidebarProps) {
  const { messages } = useI18n();
  const meterRefs = useRef<Partial<Record<AudioTrackName, HTMLDivElement | null>>>({});
  const resolvedCoverUrl = coverUrl ? resolveApiUrl(coverUrl) : null;
  const [coverFailed, setCoverFailed] = useState(false);

  const sidebarSpecs = hasSplitGuitars ? SPLIT_SIDEBAR_SPECS : BASE_SIDEBAR_SPECS;

  useEffect(() => {
    setCoverFailed(false);
  }, [resolvedCoverUrl]);

  const anySolo = sidebarSpecs.some((spec) => tracks[spec.id].solo);
  const activeCount = sidebarSpecs.filter((spec) => {
    const t = tracks[spec.id];
    return !t.muted && t.volume > 0 && (!anySolo || t.solo);
  }).length;
  const guitarMuted = hasSplitGuitars
    ? tracks.guitar_1.muted && tracks.guitar_2.muted
    : tracks.guitar.muted;

  useEffect(() => {
    if (collapsed) return;
    let rafId = 0;

    const tickMeters = () => {
      const levels = mixerEngine.getTrackLevels();
      for (const spec of sidebarSpecs) {
        const el = meterRefs.current[spec.id];
        if (!el) continue;
        const setting = tracks[spec.id];
        const dimmed =
          setting.muted ||
          setting.volume === 0 ||
          (anySolo && !setting.solo);
        const level = dimmed ? 0 : levels[spec.id] ?? 0;
        el.style.transform = `scaleX(${level.toFixed(3)})`;
      }
      rafId = window.requestAnimationFrame(tickMeters);
    };

    rafId = window.requestAnimationFrame(tickMeters);
    return () => window.cancelAnimationFrame(rafId);
  }, [anySolo, collapsed, mixerEngine, sidebarSpecs, tracks]);

  if (collapsed) {
    return (
      <aside
        className="stem-sidebar stem-sidebar--collapsed glass-window"
        aria-label={messages.workspace.sidebarTitle}
      >
        <button
          type="button"
          className="sidebar-collapse-btn"
          title={messages.workspace.expandSidebar}
          aria-label={messages.workspace.expandSidebar}
          onClick={onToggleCollapse}
        >
          <PanelLeftOpen size={15} strokeWidth={1.5} />
        </button>

        <div className="sidebar-collapsed-list">
          {sidebarSpecs.map((spec) => {
            const setting = tracks[spec.id];
            const isDimmed =
              setting.muted ||
              setting.volume === 0 ||
              (anySolo && !setting.solo);
            return (
              <button
                key={spec.id}
                type="button"
                className={`sidebar-mini-solo ${setting.solo ? "sidebar-mini-solo--active" : ""}`}
                title={`${messages.stems[spec.id]} (${messages.mixer.soloTooltip} · ${spec.shortcut})`}
                aria-label={`${messages.stems[spec.id]} ${messages.mixer.soloTooltip}`}
                aria-pressed={setting.solo}
                onClick={() =>
                  onUpdateTrack(spec.id, { solo: !setting.solo })
                }
              >
                <span
                  className="sidebar-mini-dot"
                  style={{
                    backgroundColor: spec.barHex,
                    opacity: isDimmed ? 0.35 : 1,
                  }}
                />
                <span className="mono-num">{spec.shortcut}</span>
              </button>
            );
          })}
        </div>
      </aside>
    );
  }

  return (
    <aside
      className="stem-sidebar glass-window"
      aria-label={messages.workspace.sidebarTitle}
    >
      <div className="stem-sidebar-header">
        <span className="stem-sidebar-title">
          {messages.workspace.sidebarTitle}
        </span>
        <button
          type="button"
          className="sidebar-collapse-btn"
          title={messages.workspace.collapseSidebar}
          aria-label={messages.workspace.collapseSidebar}
          onClick={onToggleCollapse}
        >
          <PanelLeftClose size={15} strokeWidth={1.5} />
        </button>
      </div>

      {trackTitle && (
        <div className="sidebar-track-card">
          {resolvedCoverUrl && !coverFailed ? (
            <img
              src={resolvedCoverUrl}
              alt=""
              className="sidebar-cover-img"
              referrerPolicy="no-referrer"
              onError={() => setCoverFailed(true)}
            />
          ) : (
            <div className="sidebar-cover-placeholder">
              <Music size={16} strokeWidth={1.5} />
            </div>
          )}
          <div className="sidebar-track-meta">
            <span className="sidebar-track-title" title={trackTitle}>
              {trackTitle}
            </span>
            <span className="sidebar-track-sub">
              {artist ? `${artist}` : ""}
              {bpm ? `${artist ? " · " : ""}${bpm.toFixed(0)} ${messages.header.bpmUnit}` : ""}
              {keyLabel ? ` · ${keyLabel}` : ""}
            </span>
          </div>
        </div>
      )}

      {!stemsReady && (
        <div className="sidebar-separation-status" role="status" aria-live="polite">
          {separationError ? (
            <>
              <span className="sidebar-separation-error">{separationError}</span>
              {onRetrySeparation && (
                <button
                  type="button"
                  className="btn sidebar-retry-btn"
                  onClick={onRetrySeparation}
                >
                  <RefreshCw size={12} strokeWidth={1.5} />
                  {messages.upload.retrySeparation}
                </button>
              )}
            </>
          ) : (
            <>
              <div className="sidebar-separation-row">
                <span className="sidebar-separation-label">
                  {messages.workspace.separatingBanner}
                </span>
                <span className="sidebar-separation-pct mono-num">
                  {Math.round(separationProgress)}%
                </span>
              </div>
              <div className="progress-track progress-track--thin">
                <div
                  className="progress-fill"
                  style={{
                    width: `${Math.max(4, Math.min(100, separationProgress))}%`,
                  }}
                />
              </div>
              {separationEtaText && (
                <span className="sidebar-separation-eta mono-num">
                  {separationEtaText}
                </span>
              )}
            </>
          )}
        </div>
      )}

      <div className="stem-sidebar-presets">
        <button
          type="button"
          className={`sidebar-preset-btn ${
            !tracks.vocals.muted && !guitarMuted && !anySolo
              ? "sidebar-preset-btn--active"
              : ""
          }`}
          disabled={!stemsReady}
          onClick={() => onApplyPreset("reset")}
        >
          {messages.workspace.presetAll}
        </button>
        <button
          type="button"
          className={`sidebar-preset-btn ${
            tracks.vocals.muted && !guitarMuted
              ? "sidebar-preset-btn--active"
              : ""
          }`}
          disabled={!stemsReady}
          onClick={() => onApplyPreset("no_vocal")}
        >
          {messages.workspace.presetNoVocalShort}
        </button>
        <button
          type="button"
          className={`sidebar-preset-btn ${
            guitarMuted && !tracks.vocals.muted
              ? "sidebar-preset-btn--active"
              : ""
          }`}
          disabled={!stemsReady}
          onClick={() => onApplyPreset("no_guitar")}
        >
          {messages.workspace.presetNoGuitarShort}
        </button>
      </div>

      <div className="stem-sidebar-list">
        {sidebarSpecs.map((spec) => {
          const setting = tracks[spec.id];
          const volumePct = Math.round(setting.volume * 100);
          const isDimmed =
            !stemsReady ||
            setting.muted ||
            setting.volume === 0 ||
            (anySolo && !setting.solo);
          return (
            <div
              key={spec.id}
              className={`stem-strip ${isDimmed ? "stem-strip--dimmed" : ""}`}
            >
              <div className="stem-strip-top">
                <div className="stem-strip-ident">
                  <span
                    className="stem-strip-bar"
                    style={{ backgroundColor: spec.barHex }}
                  />
                  <span
                    className="stem-strip-name"
                    style={{ color: spec.textVar }}
                  >
                    {messages.stems[spec.id]}
                  </span>
                  <span className="stem-strip-shortcut mono-num">
                    {spec.shortcut}
                  </span>
                </div>

                <div className="stem-strip-ms">
                  <button
                    type="button"
                    className={`ms-btn ms-btn--compact ${setting.muted ? "ms-btn--mute" : ""}`}
                    disabled={!mixerReady || !stemsReady}
                    title={messages.mixer.muteTooltip}
                    aria-label={`${messages.stems[spec.id]} ${messages.mixer.muteTooltip}`}
                    aria-pressed={setting.muted}
                    onClick={() =>
                      onUpdateTrack(spec.id, { muted: !setting.muted })
                    }
                  >
                    <VolumeX size={13} strokeWidth={1.5} />
                  </button>
                  <button
                    type="button"
                    className={`ms-btn ms-btn--compact ${setting.solo ? "ms-btn--solo" : ""}`}
                    disabled={!mixerReady || !stemsReady}
                    title={messages.mixer.soloTooltip}
                    aria-label={`${messages.stems[spec.id]} ${messages.mixer.soloTooltip}`}
                    aria-pressed={setting.solo}
                    onClick={() =>
                      onUpdateTrack(spec.id, { solo: !setting.solo })
                    }
                  >
                    <Headphones size={13} strokeWidth={1.5} />
                  </button>
                </div>
              </div>

              <div className="stem-strip-fader">
                <input
                  type="range"
                  className="volume-slider"
                  min={0}
                  max={150}
                  step={1}
                  value={volumePct}
                  disabled={!mixerReady || !stemsReady}
                  aria-label={`${messages.stems[spec.id]} volume`}
                  onChange={(e) =>
                    onUpdateTrack(spec.id, {
                      volume: Number(e.target.value) / 100,
                    })
                  }
                />
                <span className="volume-readout mono-num">{volumePct}%</span>
              </div>

              <div className="meter-track">
                <div
                  ref={(el) => {
                    meterRefs.current[spec.id] = el;
                  }}
                  className="meter-fill"
                  style={{ backgroundColor: spec.playedHex }}
                />
              </div>
            </div>
          );
        })}
      </div>

      <div className="stem-sidebar-footer">
        <button
          type="button"
          className="btn btn--primary sidebar-export-btn"
          disabled={!mixerReady || !stemsReady || exportingFormat !== null || activeCount === 0}
          onClick={() => onExportMix("mp3")}
        >
          <Download size={12} strokeWidth={1.5} />
          {messages.workspace.exportMrMp3Short}
        </button>
        <button
          type="button"
          className="btn sidebar-export-btn"
          disabled={!mixerReady || !stemsReady || exportingFormat !== null || activeCount === 0}
          onClick={() => onExportMix("wav")}
        >
          <Download size={12} strokeWidth={1.5} />
          {messages.workspace.exportMrWavShort}
        </button>
      </div>
    </aside>
  );
}
