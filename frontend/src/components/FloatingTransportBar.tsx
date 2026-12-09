import { useEffect, useRef, type MouseEvent } from "react";
import { Pause, Play, Repeat, SkipBack } from "lucide-react";
import type { StemMixerEngine } from "../audio/StemMixerEngine";
import { useI18n } from "../i18n/I18nContext";

interface FloatingTransportBarProps {
  ready: boolean;
  isPlaying: boolean;
  durationSeconds: number;
  loopEnabled: boolean;
  loopStart: number | null;
  loopEnd: number | null;
  mixerEngine: StemMixerEngine;
  onTogglePlay: () => void;
  onReturnToStart: () => void;
  onSeek: (seconds: number) => void;
  onSetA: () => void;
  onSetB: () => void;
  onToggleLoop: () => void;
  onClearLoop: () => void;
}

function formatTimecode(seconds: number): string {
  const safe = Math.max(0, seconds);
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, "0")}:${secs.toFixed(2).padStart(5, "0")}`;
}

export function FloatingTransportBar({
  ready,
  isPlaying,
  durationSeconds,
  loopEnabled,
  loopStart,
  loopEnd,
  mixerEngine,
  onTogglePlay,
  onReturnToStart,
  onSeek,
  onSetA,
  onSetB,
  onToggleLoop,
  onClearLoop,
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
        currentTimeRef.current.textContent = formatTimecode(pos);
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

  const loopLeftPct =
    loopStart !== null && durationSeconds > 0
      ? Math.max(0, Math.min(100, (loopStart / durationSeconds) * 100))
      : 0;
  const loopWidthPct =
    loopStart !== null &&
    loopEnd !== null &&
    loopEnd > loopStart &&
    durationSeconds > 0
      ? Math.max(
          0,
          Math.min(100 - loopLeftPct, ((loopEnd - loopStart) / durationSeconds) * 100),
        )
      : 0;

  return (
    <footer className="floating-transport-wrap">
      <div className="floating-transport liquid-glass">
        <div className="transport-controls">
          <button
            type="button"
            className="transport-icon-btn"
            disabled={!ready}
            aria-label={messages.transport.returnToStart}
            title={messages.transport.returnToStart}
            onClick={onReturnToStart}
          >
            <SkipBack size={15} />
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
            {isPlaying ? <Pause size={15} /> : <Play size={15} />}
          </button>
        </div>

        <div className="transport-track" onClick={handleTrackClick}>
          {loopWidthPct > 0 && (
            <div
              className="transport-loop-range"
              style={{
                left: `${loopLeftPct}%`,
                width: `${loopWidthPct}%`,
              }}
            />
          )}
          <div ref={fillRef} className="transport-track-fill" />
        </div>

        <div className="transport-ab-group">
          <button
            type="button"
            className={`ab-btn ${loopStart !== null ? "ab-btn--active" : ""}`}
            disabled={!ready}
            onClick={onSetA}
          >
            {messages.transport.setA}
            {loopStart !== null ? ` ${formatTimecode(loopStart)}` : ""}
          </button>
          <button
            type="button"
            className={`ab-btn ${loopEnd !== null ? "ab-btn--active" : ""}`}
            disabled={!ready}
            onClick={onSetB}
          >
            {messages.transport.setB}
            {loopEnd !== null ? ` ${formatTimecode(loopEnd)}` : ""}
          </button>
          <button
            type="button"
            className={`ab-btn ${loopEnabled ? "ab-btn--active" : ""}`}
            disabled={
              !ready ||
              loopStart === null ||
              loopEnd === null ||
              loopEnd <= loopStart
            }
            onClick={onToggleLoop}
          >
            <Repeat
              size={11}
              style={{ verticalAlign: "-1px", marginRight: "4px" }}
            />
            {loopEnabled
              ? messages.transport.loopOn
              : messages.transport.loopOff}
          </button>
          {(loopStart !== null || loopEnd !== null) && (
            <button
              type="button"
              className="ab-btn"
              onClick={onClearLoop}
            >
              {messages.transport.clearLoop}
            </button>
          )}
        </div>

        <div className="transport-time mono-num">
          <span ref={currentTimeRef}>00:00.00</span> /{" "}
          {formatTimecode(durationSeconds)}
        </div>
      </div>
    </footer>
  );
}
