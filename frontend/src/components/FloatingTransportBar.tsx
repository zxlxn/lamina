import { useEffect, useRef, type MouseEvent } from "react";
import { Pause, Play, SkipBack } from "lucide-react";
import type { MonitorMode } from "../audio/MidiSynthEngine";
import type { StemMixerEngine } from "../audio/StemMixerEngine";
import { useI18n } from "../i18n/I18nContext";

interface FloatingTransportBarProps {
  ready: boolean;
  isPlaying: boolean;
  durationSeconds: number;
  mixerEngine: StemMixerEngine;
  monitorMode: MonitorMode;
  blendRatio: number;
  hasMidi: boolean;
  studioMode?: boolean;
  onChangeMonitorMode: (mode: MonitorMode) => void;
  onChangeBlendRatio: (ratio: number) => void;
  onTogglePlay: () => void;
  onReturnToStart: () => void;
  onSeek: (seconds: number) => void;
}

function formatMinutesSeconds(seconds: number): string {
  const safe = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function FloatingTransportBar({
  ready,
  isPlaying,
  durationSeconds,
  mixerEngine,
  monitorMode,
  blendRatio,
  hasMidi,
  studioMode = false,
  onChangeMonitorMode,
  onChangeBlendRatio,
  onTogglePlay,
  onReturnToStart,
  onSeek,
}: FloatingTransportBarProps) {
  const { messages } = useI18n();
  const fillRef = useRef<HTMLDivElement | null>(null);
  const currentTimeRef = useRef<HTMLSpanElement | null>(null);

  useEffect(() => {
    let rafId = 0;

    const tick = () => {
      const pos = mixerEngine.getCurrentTime();
      const pct =
        durationSeconds > 0
          ? Math.max(0, Math.min(100, (pos / durationSeconds) * 100))
          : 0;

      if (fillRef.current) {
        fillRef.current.style.width = `${pct.toFixed(2)}%`;
      }
      if (currentTimeRef.current) {
        currentTimeRef.current.textContent = formatMinutesSeconds(pos);
      }
      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [durationSeconds, mixerEngine]);

  const handleTrackClick = (event: MouseEvent<HTMLDivElement>) => {
    if (!ready || durationSeconds <= 0) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const ratio = Math.max(
      0,
      Math.min(1, (event.clientX - rect.left) / rect.width),
    );
    onSeek(ratio * durationSeconds);
  };

  return (
    <footer
      className={
        studioMode
          ? "floating-transport-wrap floating-transport-wrap--studio"
          : "floating-transport-wrap"
      }
    >
      <div
        className={`floating-transport liquid-glass glass-window ${studioMode ? "floating-transport--wide" : ""}`}
      >
        <div className="transport-controls">
          <button
            type="button"
            className="transport-icon-btn"
            disabled={!ready}
            aria-label={messages.transport.returnToStart}
            title={messages.transport.returnToStart}
            onClick={onReturnToStart}
          >
            <SkipBack size={15} strokeWidth={1.5} />
          </button>
          <button
            type="button"
            className={`transport-icon-btn ${ready ? "transport-icon-btn--primary" : ""}`}
            disabled={!ready}
            aria-label={
              isPlaying ? messages.transport.pause : messages.transport.play
            }
            title={
              isPlaying ? messages.transport.pause : messages.transport.play
            }
            onClick={onTogglePlay}
          >
            {isPlaying ? (
              <Pause size={15} strokeWidth={1.5} />
            ) : (
              <Play size={15} strokeWidth={1.5} />
            )}
          </button>
        </div>

        <div className="transport-track" onClick={handleTrackClick}>
          <div ref={fillRef} className="transport-track-fill" />
        </div>

        <div className="transport-time mono-num">
          <span ref={currentTimeRef}>00:00</span> /{" "}
          {formatMinutesSeconds(durationSeconds)}
        </div>

        <div
          className="transport-monitor-group"
          role="group"
          aria-label={messages.transport.monitorAriaLabel}
        >
          <button
            type="button"
            className={`monitor-btn ${monitorMode === "stems" ? "monitor-btn--active" : ""}`}
            onClick={() => onChangeMonitorMode("stems")}
          >
            {messages.transport.monitorStems}
          </button>
          <button
            type="button"
            className={`monitor-btn ${monitorMode === "midi" ? "monitor-btn--active" : ""}`}
            disabled={!hasMidi}
            title={!hasMidi ? messages.transport.monitorPreparingHint : undefined}
            onClick={() => onChangeMonitorMode("midi")}
          >
            {messages.transport.monitorMidi}
          </button>
          <button
            type="button"
            className={`monitor-btn ${monitorMode === "blend" ? "monitor-btn--active" : ""}`}
            disabled={!hasMidi}
            title={!hasMidi ? messages.transport.monitorPreparingHint : undefined}
            onClick={() => onChangeMonitorMode("blend")}
          >
            {messages.transport.monitorBlend}
          </button>
        </div>

        {monitorMode === "blend" && (
          <div className="transport-balance-wrap">
            <span className="transport-balance-label">
              {messages.transport.balanceOriginal}
            </span>
            <input
              type="range"
              className="transport-balance-slider"
              min={0}
              max={100}
              step={1}
              value={blendRatio}
              aria-label={messages.transport.balanceAriaLabel}
              onChange={(e) => onChangeBlendRatio(Number(e.target.value))}
            />
            <span className="transport-balance-label">
              {messages.transport.balanceSheet}
            </span>
          </div>
        )}
      </div>
    </footer>
  );
}
