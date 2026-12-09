import { useEffect, useRef, type MouseEvent } from "react";
import { Download, MicOff, Guitar, RotateCcw } from "lucide-react";
import { getStemDownloadUrl } from "../api/client";
import type { StemMixerEngine } from "../audio/StemMixerEngine";
import { useI18n } from "../i18n/I18nContext";
import {
  STEM_NAMES,
  type AudioExportFormat,
  type SeparationEngineId,
  type SeparationResult,
  type StemName,
  type TrackMixSetting,
} from "../types/api";

interface StemStyleMeta {
  id: StemName;
  barHex: string;
  playedHex: string;
  textVar: string;
}

const STEM_STYLES: StemStyleMeta[] = [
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

interface StemMixerProps {
  sha256: string | null;
  engine: SeparationEngineId;
  separation: SeparationResult | null;
  mixerReady: boolean;
  stemsLoading: boolean;
  stemsLoadProgress: { loaded: number; total: number };
  mixerError: string | null;
  exportingFormat: AudioExportFormat | null;
  tracks: Record<StemName, TrackMixSetting>;
  durationSeconds: number;
  loopEnabled: boolean;
  loopStart: number | null;
  loopEnd: number | null;
  mixerEngine: StemMixerEngine;
  onUpdateTrack: (stem: StemName, patch: Partial<TrackMixSetting>) => void;
  onApplyPreset: (preset: "reset" | "no_vocal" | "no_guitar") => void;
  onExportMix: (format: AudioExportFormat) => void;
  onSeek: (seconds: number) => void;
}

function drawWaveform(
  canvas: HTMLCanvasElement,
  peaks: number[] | undefined,
  barColor: string,
  playedColor: string,
  playRatio: number,
  loopRange: [number, number] | null,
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

  if (loopRange) {
    const [aRatio, bRatio] = loopRange;
    ctx.fillStyle = "rgba(94, 234, 212, 0.16)";
    ctx.fillRect(aRatio * w, 0, Math.max(1, (bRatio - aRatio) * w), h);
  }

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
    ctx.fillStyle = "#0F172A";
    ctx.fillRect(px, 0, 1.5, h);
  }
}

export function StemMixer({
  sha256,
  engine,
  separation,
  mixerReady,
  stemsLoading,
  stemsLoadProgress,
  mixerError,
  exportingFormat,
  tracks,
  durationSeconds,
  loopEnabled,
  loopStart,
  loopEnd,
  mixerEngine,
  onUpdateTrack,
  onApplyPreset,
  onExportMix,
  onSeek,
}: StemMixerProps) {
  const { messages, format } = useI18n();
  const canvasRefs = useRef<Partial<Record<StemName, HTMLCanvasElement | null>>>({});
  const meterRefs = useRef<Partial<Record<StemName, HTMLDivElement | null>>>({});

  const anySolo = STEM_NAMES.some((stem) => tracks[stem].solo);

  useEffect(() => {
    let rafId = 0;

    const renderFrame = () => {
      const current = mixerEngine.getCurrentTime();
      const playRatio =
        durationSeconds > 0
          ? Math.max(0, Math.min(1, current / durationSeconds))
          : 0;

      const loopRange: [number, number] | null =
        loopEnabled &&
        loopStart !== null &&
        loopEnd !== null &&
        loopEnd > loopStart &&
        durationSeconds > 0
          ? [
              Math.max(0, loopStart / durationSeconds),
              Math.min(1, loopEnd / durationSeconds),
            ]
          : null;

      const levels = mixerEngine.getTrackLevels();

      for (const spec of STEM_STYLES) {
        const canvas = canvasRefs.current[spec.id];
        const setting = tracks[spec.id];
        const isDimmed =
          setting.muted ||
          setting.volume === 0 ||
          (anySolo && !setting.solo);

        if (canvas) {
          drawWaveform(
            canvas,
            separation?.peaks?.[spec.id],
            spec.barHex,
            spec.playedHex,
            playRatio,
            loopRange,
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
  }, [
    anySolo,
    durationSeconds,
    loopEnabled,
    loopStart,
    loopEnd,
    mixerEngine,
    separation,
    tracks,
  ]);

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
  const activeCount = STEM_NAMES.filter((s) => {
    const t = tracks[s];
    return !t.muted && t.volume > 0 && (!anySolo || t.solo);
  }).length;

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
              : sha256
                ? messages.mixer.stagedHint
                : messages.mixer.emptyHint}
        </span>
      </div>

      {hasSeparation && (
        <div className="mixer-toolbar">
          <div className="mixer-preset-group">
            <button
              type="button"
              className="btn"
              onClick={() => onApplyPreset("reset")}
            >
              <RotateCcw size={13} />
              {messages.mixer.presetReset}
            </button>
            <button
              type="button"
              className={`btn ${tracks.vocals.muted && !tracks.guitar.muted ? "btn--active" : ""}`}
              onClick={() => onApplyPreset("no_vocal")}
            >
              <MicOff size={13} />
              {messages.mixer.presetNoVocal}
            </button>
            <button
              type="button"
              className={`btn ${tracks.guitar.muted && !tracks.vocals.muted ? "btn--active" : ""}`}
              onClick={() => onApplyPreset("no_guitar")}
            >
              <Guitar size={13} />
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
              <Download size={13} />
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
              <Download size={13} />
              {exportingFormat === "wav"
                ? messages.mixer.exportingMr
                : messages.mixer.exportMrWav}
            </button>
          </div>
        </div>
      )}

      {mixerError && (
        <div className="alert-error" role="alert" style={{ marginBottom: "12px" }}>
          <span>{mixerError}</span>
        </div>
      )}

      <div className="stem-list">
        {STEM_STYLES.map((spec) => {
          const setting = tracks[spec.id];
          const volumePct = Math.round(setting.volume * 100);
          return (
            <div key={spec.id} className="stem-row">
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
                  onClick={() =>
                    onUpdateTrack(spec.id, { muted: !setting.muted })
                  }
                >
                  {messages.mixer.mute}
                </button>
                <button
                  type="button"
                  className={`ms-btn ${setting.solo ? "ms-btn--solo" : ""}`}
                  disabled={!hasSeparation}
                  onClick={() =>
                    onUpdateTrack(spec.id, { solo: !setting.solo })
                  }
                >
                  {messages.mixer.solo}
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
                    <a
                      className="dl-pill"
                      href={getStemDownloadUrl(sha256, spec.id, "mp3", engine)}
                      download
                    >
                      {messages.mixer.downloadMp3}
                    </a>
                    <a
                      className="dl-pill"
                      href={getStemDownloadUrl(sha256, spec.id, "wav", engine)}
                      download
                    >
                      {messages.mixer.downloadWav}
                    </a>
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
