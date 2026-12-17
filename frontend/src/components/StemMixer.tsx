import { useEffect, useRef, useState, type MouseEvent } from "react";
import {
  Download,
  Guitar,
  Headphones,
  MicOff,
  RefreshCw,
  RotateCcw,
  VolumeX,
} from "lucide-react";
import { downloadFileFromApi, getStemDownloadUrl } from "../api/client";
import type { StemMixerEngine } from "../audio/StemMixerEngine";
import { useI18n } from "../i18n/I18nContext";
import { useSettings } from "../state/settingsStore";
import {
  type AudioExportFormat,
  type AudioTrackName,
  type SeparationEngineId,
  type SeparationResult,
  type TrackMixSetting,
} from "../types/api";

interface StemStyleMeta {
  id: AudioTrackName;
  barHex: string;
  playedHex: string;
  textVar: string;
}

const BASE_STEM_STYLES: StemStyleMeta[] = [
  {
    id: "vocals",
    barHex: "#5EEAD4",
    playedHex: "#0F766E",
    textVar: "var(--stem-vocals-text)",
  },
  {
    id: "drums",
    barHex: "#93A8D8",
    playedHex: "#1E3A8A",
    textVar: "var(--stem-drums-text)",
  },
  {
    id: "bass",
    barHex: "#4FD1C5",
    playedHex: "#115E59",
    textVar: "var(--stem-bass-text)",
  },
  {
    id: "guitar",
    barHex: "#7DD3FC",
    playedHex: "#0369A1",
    textVar: "var(--stem-guitar-text)",
  },
  {
    id: "piano",
    barHex: "#A5B4FC",
    playedHex: "#3730A3",
    textVar: "var(--stem-piano-text)",
  },
  {
    id: "other",
    barHex: "#CBD5E1",
    playedHex: "#475569",
    textVar: "var(--stem-other-text)",
  },
];

const SPLIT_GUITAR_STYLES: StemStyleMeta[] = [
  {
    id: "guitar_1",
    barHex: "#7DD3FC",
    playedHex: "#0369A1",
    textVar: "var(--stem-guitar-text)",
  },
  {
    id: "guitar_2",
    barHex: "#67E8F9",
    playedHex: "#0E7490",
    textVar: "var(--stem-guitar-text)",
  },
];

const SPLIT_STEM_STYLES: StemStyleMeta[] = BASE_STEM_STYLES.flatMap((spec) =>
  spec.id === "guitar" ? SPLIT_GUITAR_STYLES : [spec],
);

interface StemMixerProps {
  sha256: string | null;
  engine: SeparationEngineId;
  separation: SeparationResult | null;
  separationProgress?: number;
  separationEtaText?: string | null;
  separationError?: string | null;
  onRetrySeparation?: () => void;
  mixerReady: boolean;
  stemsLoading: boolean;
  stemsLoadProgress: { loaded: number; total: number };
  mixerError: string | null;
  exportingFormat: AudioExportFormat | null;
  tracks: Record<AudioTrackName, TrackMixSetting>;
  durationSeconds: number;
  mixerEngine: StemMixerEngine;
  onUpdateTrack: (stem: AudioTrackName, patch: Partial<TrackMixSetting>) => void;
  onApplyPreset: (preset: "reset" | "no_vocal" | "no_guitar") => void;
  onExportMix: (format: AudioExportFormat) => void;
  onSeek: (seconds: number) => void;
}

function drawWaveform(
  canvas: HTMLCanvasElement,
  peaks: number[] | undefined,
  barColor: string,
  playedColor: string,
  playheadColor: string,
  playRatio: number,
  dimmed: boolean,
): void {
  const rect = canvas.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;

  const dpr = window.devicePixelRatio || 1;
  const targetW = Math.floor(rect.width * dpr);
  const targetH = Math.floor(rect.height * dpr);
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW;
    canvas.height = targetH;
  }

  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const w = rect.width;
  const h = rect.height;
  ctx.clearRect(0, 0, w, h);

  const samples = peaks && peaks.length > 0 ? peaks : new Array(60).fill(0.15);
  const step = w / samples.length;
  const barW = Math.max(1.5, step * 0.65);
  const midY = h / 2;

  ctx.globalAlpha = dimmed ? 0.32 : 0.92;
  for (let i = 0; i < samples.length; i += 1) {
    const x = i * step;
    const amp = Math.max(0.08, samples[i]);
    const barH = amp * (h - 6);
    const ratio = (i + 0.5) / samples.length;
    ctx.fillStyle = ratio <= playRatio ? playedColor : barColor;
    ctx.fillRect(x, midY - barH / 2, barW, barH);
  }
  ctx.globalAlpha = 1;

  if (playRatio > 0 && playRatio <= 1) {
    const px = playRatio * w;
    ctx.fillStyle = playheadColor;
    ctx.fillRect(px, 0, 1.5, h);
  }
}

export function StemMixer({
  sha256,
  engine,
  separation,
  separationProgress = 0,
  separationEtaText = null,
  separationError = null,
  onRetrySeparation,
  mixerReady,
  stemsLoading,
  stemsLoadProgress,
  mixerError,
  exportingFormat,
  tracks,
  durationSeconds,
  mixerEngine,
  onUpdateTrack,
  onApplyPreset,
  onExportMix,
  onSeek,
}: StemMixerProps) {
  const { messages, format } = useI18n();
  const { resolvedTheme } = useSettings();
  const canvasRefs = useRef<Partial<Record<AudioTrackName, HTMLCanvasElement | null>>>({});
  const meterRefs = useRef<Partial<Record<AudioTrackName, HTMLDivElement | null>>>({});
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const hasSplitGuitars = Boolean(
    separation?.guitar_stems?.guitar_1 && separation?.guitar_stems?.guitar_2,
  );
  const activeStyles = hasSplitGuitars ? SPLIT_STEM_STYLES : BASE_STEM_STYLES;

  const handleStemDownload = async (
    stem: AudioTrackName,
    ext: AudioExportFormat,
  ) => {
    if (!sha256) return;
    const key = `${stem}:${ext}`;
    setDownloadingKey(key);
    setDownloadError(null);
    try {
      await downloadFileFromApi(
        getStemDownloadUrl(sha256, stem, ext, engine),
        `${stem}.${ext}`,
      );
    } catch (err) {
      setDownloadError(err instanceof Error ? err.message : String(err));
    } finally {
      setDownloadingKey((prev) => (prev === key ? null : prev));
    }
  };

  const anySolo = activeStyles.some((spec) => tracks[spec.id].solo);

  useEffect(() => {
    let rafId = 0;

    const renderFrame = () => {
      const current = mixerEngine.getCurrentTime();
      const playRatio =
        durationSeconds > 0
          ? Math.max(0, Math.min(1, current / durationSeconds))
          : 0;

      const levels = mixerEngine.getTrackLevels();

      for (const spec of activeStyles) {
        const canvas = canvasRefs.current[spec.id];
        const setting = tracks[spec.id];
        const isDimmed =
          setting.muted ||
          setting.volume === 0 ||
          (anySolo && !setting.solo);

        if (canvas) {
          const peaks =
            spec.id === "guitar_1" || spec.id === "guitar_2"
              ? separation?.guitar_peaks?.[spec.id]
              : separation?.peaks?.[spec.id];
          drawWaveform(
            canvas,
            peaks,
            resolvedTheme === "dark" ? "rgba(148, 163, 184, 0.32)" : spec.barHex,
            resolvedTheme === "dark" ? spec.barHex : spec.playedHex,
            resolvedTheme === "dark" ? "#F1F5F9" : "#0F172A",
            playRatio,
            isDimmed,
          );
        }

        const meterEl = meterRefs.current[spec.id];
        if (meterEl) {
          const level = isDimmed ? 0 : levels[spec.id] ?? 0;
          meterEl.style.transform = `scaleX(${level.toFixed(3)})`;
        }
      }

      rafId = window.requestAnimationFrame(renderFrame);
    };

    rafId = window.requestAnimationFrame(renderFrame);
    return () => window.cancelAnimationFrame(rafId);
  }, [activeStyles, anySolo, durationSeconds, mixerEngine, resolvedTheme, separation, tracks]);

  const handleWaveformClick = (event: MouseEvent<HTMLDivElement>) => {
    if (!mixerReady || durationSeconds <= 0) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const ratio = Math.max(
      0,
      Math.min(1, (event.clientX - rect.left) / rect.width),
    );
    onSeek(ratio * durationSeconds);
  };

  const hasSeparation = separation !== null && sha256 !== null;
  const activeCount = activeStyles.filter((spec) => {
    const t = tracks[spec.id];
    return !t.muted && t.volume > 0 && (!anySolo || t.solo);
  }).length;
  const guitarMuted = hasSplitGuitars
    ? tracks.guitar_1.muted && tracks.guitar_2.muted
    : tracks.guitar.muted;

  return (
    <section className="surface-card" aria-label={messages.mixer.sectionTitle}>
      <div className="section-header">
        <h2 className="section-title">{messages.mixer.sectionTitle}</h2>
        <span className="section-caption">
          {stemsLoading
            ? format(messages.mixer.loadingStems, {
                loaded: stemsLoadProgress.loaded,
                total: stemsLoadProgress.total,
              })
            : hasSeparation
              ? messages.mixer.readyHint
              : messages.workspace.originalPreviewHint}
        </span>
      </div>

      {!hasSeparation && sha256 && (
        separationError ? (
          <div className="alert-error" role="alert" style={{ marginBottom: "12px" }}>
            <strong>{separationError}</strong>
            {onRetrySeparation && (
              <div style={{ marginTop: "6px" }}>
                <button
                  type="button"
                  className="btn"
                  onClick={onRetrySeparation}
                >
                  <RefreshCw size={13} strokeWidth={1.5} />
                  {messages.upload.retrySeparation}
                </button>
              </div>
            )}
          </div>
        ) : (
          <div className="zero-wait-banner" role="status" aria-live="polite">
            <div className="zero-wait-banner-head">
              <span className="zero-wait-banner-title">
                {messages.workspace.separatingBanner}
              </span>
              <span className="zero-wait-banner-meta mono-num">
                {separationEtaText ? `${separationEtaText} · ` : ""}
                {Math.round(separationProgress)}%
              </span>
            </div>
            <div className="progress-track">
              <div
                className="progress-fill"
                style={{
                  width: `${Math.max(4, Math.min(100, separationProgress))}%`,
                }}
              />
            </div>
          </div>
        )
      )}

      {hasSeparation && (
        <div className="mixer-toolbar">
          <div className="mixer-preset-group">
            <button
              type="button"
              className="btn"
              onClick={() => onApplyPreset("reset")}
            >
              <RotateCcw size={13} strokeWidth={1.5} />
              {messages.mixer.presetReset}
            </button>
            <button
              type="button"
              className={`btn ${tracks.vocals.muted && !guitarMuted ? "btn--active" : ""}`}
              onClick={() => onApplyPreset("no_vocal")}
            >
              <MicOff size={13} strokeWidth={1.5} />
              {messages.mixer.presetNoVocal}
            </button>
            <button
              type="button"
              className={`btn ${guitarMuted && !tracks.vocals.muted ? "btn--active" : ""}`}
              onClick={() => onApplyPreset("no_guitar")}
            >
              <Guitar size={13} strokeWidth={1.5} />
              {messages.mixer.presetNoGuitar}
            </button>
          </div>

          <div className="mixer-export-group">
            <button
              type="button"
              className="btn btn--primary"
              disabled={exportingFormat !== null || activeCount === 0}
              onClick={() => onExportMix("mp3")}
            >
              <Download size={13} strokeWidth={1.5} />
              {exportingFormat === "mp3"
                ? messages.mixer.exportingMr
                : messages.mixer.exportMrMp3}
            </button>
            <button
              type="button"
              className="btn"
              disabled={exportingFormat !== null || activeCount === 0}
              onClick={() => onExportMix("wav")}
            >
              <Download size={13} strokeWidth={1.5} />
              {exportingFormat === "wav"
                ? messages.mixer.exportingMr
                : messages.mixer.exportMrWav}
            </button>
          </div>
        </div>
      )}

      {(mixerError || downloadError) && (
        <div className="alert-error" role="alert" style={{ marginBottom: "12px" }}>
          <span>{downloadError || mixerError}</span>
        </div>
      )}

      <div className="stem-list">
        {activeStyles.map((spec) => {
          const setting = tracks[spec.id];
          const volumePct = Math.round(setting.volume * 100);
          const isDimmed =
            setting.muted ||
            setting.volume === 0 ||
            (anySolo && !setting.solo);
          return (
            <div
              key={spec.id}
              className={`stem-row ${isDimmed ? "stem-row--dimmed" : ""}`}
            >
              <div className="stem-label-wrap">
                <span
                  className="stem-swatch"
                  style={{ backgroundColor: spec.barHex }}
                />
                <div className="stem-label-col">
                  <span className="stem-name" style={{ color: spec.textVar }}>
                    {messages.stems[spec.id]}
                  </span>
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
              </div>

              <div
                className="stem-wave-wrap"
                onClick={handleWaveformClick}
              >
                <canvas
                  ref={(el) => {
                    canvasRefs.current[spec.id] = el;
                  }}
                  className="stem-wave-canvas"
                />
              </div>

              <div className="stem-controls">
                <button
                  type="button"
                  className={`ms-btn ${setting.muted ? "ms-btn--mute" : ""}`}
                  disabled={!hasSeparation}
                  title={messages.mixer.muteTooltip}
                  aria-label={`${messages.stems[spec.id]} ${messages.mixer.muteTooltip}`}
                  aria-pressed={setting.muted}
                  onClick={() =>
                    onUpdateTrack(spec.id, { muted: !setting.muted })
                  }
                >
                  <VolumeX size={14} strokeWidth={1.5} />
                </button>
                <button
                  type="button"
                  className={`ms-btn ${setting.solo ? "ms-btn--solo" : ""}`}
                  disabled={!hasSeparation}
                  title={messages.mixer.soloTooltip}
                  aria-label={`${messages.stems[spec.id]} ${messages.mixer.soloTooltip}`}
                  aria-pressed={setting.solo}
                  onClick={() =>
                    onUpdateTrack(spec.id, { solo: !setting.solo })
                  }
                >
                  <Headphones size={14} strokeWidth={1.5} />
                </button>
                <input
                  type="range"
                  className="volume-slider"
                  min={0}
                  max={150}
                  step={1}
                  value={volumePct}
                  disabled={!hasSeparation}
                  aria-label={`${messages.stems[spec.id]} volume`}
                  onChange={(e) =>
                    onUpdateTrack(spec.id, {
                      volume: Number(e.target.value) / 100,
                    })
                  }
                />
                <span className="volume-readout mono-num">{volumePct}%</span>
              </div>

              <div className="stem-downloads">
                {hasSeparation && sha256 ? (
                  <>
                    <button
                      type="button"
                      className="dl-pill"
                      disabled={downloadingKey === `${spec.id}:mp3`}
                      onClick={() => void handleStemDownload(spec.id, "mp3")}
                    >
                      {messages.mixer.downloadMp3}
                    </button>
                    <button
                      type="button"
                      className="dl-pill"
                      disabled={downloadingKey === `${spec.id}:wav`}
                      onClick={() => void handleStemDownload(spec.id, "wav")}
                    >
                      {messages.mixer.downloadWav}
                    </button>
                  </>
                ) : (
                  <>
                    <span className="dl-pill dl-pill--disabled">
                      {messages.mixer.downloadMp3}
                    </span>
                    <span className="dl-pill dl-pill--disabled">
                      {messages.mixer.downloadWav}
                    </span>
                  </>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}
