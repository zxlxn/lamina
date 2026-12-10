import { useEffect, useRef, useState } from "react";
import { AlignLeft } from "lucide-react";
import type { StemMixerEngine } from "../audio/StemMixerEngine";
import { useI18n } from "../i18n/I18nContext";
import type { TrackEnrichmentResponse } from "../types/api";

interface LyricsViewerProps {
  enrichment: TrackEnrichmentResponse | null;
  loading: boolean;
  mixerEngine: StemMixerEngine;
  mixerReady: boolean;
  onSeek: (seconds: number) => void;
}

export function LyricsViewer({
  enrichment,
  loading,
  mixerEngine,
  mixerReady,
  onSeek,
}: LyricsViewerProps) {
  const { messages } = useI18n();
  const [autoScroll, setAutoScroll] = useState(true);
  const [activeIdx, setActiveIdx] = useState(-1);

  const autoScrollRef = useRef(autoScroll);
  autoScrollRef.current = autoScroll;
  const lineRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const lastIdxRef = useRef(-1);

  const lines = enrichment?.synced_lines ?? [];
  const isSynced = enrichment?.lyrics_status === "synced" && lines.length > 0;

  useEffect(() => {
    lastIdxRef.current = -1;
    setActiveIdx(-1);
    if (!isSynced) return;

    let rafId = 0;

    const tick = () => {
      const pos = mixerEngine.getCurrentTime();
      let found = -1;
      for (let i = 0; i < lines.length; i += 1) {
        if (lines[i].time_sec <= pos + 0.15) {
          found = i;
        } else {
          break;
        }
      }

      if (found !== lastIdxRef.current) {
        lastIdxRef.current = found;
        setActiveIdx(found);
        if (found >= 0 && autoScrollRef.current) {
          const el = lineRefs.current[found];
          el?.scrollIntoView({ block: "center", behavior: "smooth" });
        }
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(rafId);
  }, [isSynced, lines, mixerEngine]);

  return (
    <section
      className="surface-card surface-card--fill"
      aria-label={messages.lyrics.sectionTitle}
    >
      <div className="section-header section-header--compact">
        <div className="section-title-row">
          <h2 className="section-title">{messages.lyrics.sectionTitle}</h2>
          <span className="section-caption">
            {isSynced ? messages.lyrics.syncedHint : messages.lyrics.plainHint}
          </span>
        </div>

        {isSynced && (
          <label className="check-pill">
            <input
              type="checkbox"
              checked={autoScroll}
              onChange={(e) => setAutoScroll(e.target.checked)}
            />
            <span>{messages.lyrics.autoScroll}</span>
          </label>
        )}
      </div>

      <div className="lyrics-scroll">
        {loading && (
          <div className="lyrics-empty-state">
            <span className="section-caption">{messages.lyrics.loading}</span>
          </div>
        )}

        {!loading && isSynced && (
          <div className="lyrics-lines">
            {lines.map((line, idx) => {
              const isActive = idx === activeIdx;
              return (
                <button
                  key={`${line.time_sec}-${idx}`}
                  ref={(el) => {
                    lineRefs.current[idx] = el;
                  }}
                  type="button"
                  disabled={!mixerReady}
                  className={`lyrics-line-btn ${isActive ? "lyrics-line-btn--active" : ""}`}
                  onClick={() => onSeek(line.time_sec)}
                >
                  {line.text}
                </button>
              );
            })}
          </div>
        )}

        {!loading &&
          enrichment?.lyrics_status === "plain" &&
          enrichment.plain_lyrics && (
            <div className="lyrics-plain">{enrichment.plain_lyrics}</div>
          )}

        {!loading &&
          (!enrichment || enrichment.lyrics_status === "not_found") && (
            <div className="lyrics-empty-state">
              <div className="dropzone-icon">
                <AlignLeft size={18} strokeWidth={1.5} />
              </div>
              <p className="midi-empty-title" style={{ fontSize: "14px" }}>
                {messages.lyrics.notFoundTitle}
              </p>
              <p className="midi-empty-hint">{messages.lyrics.notFoundHint}</p>
            </div>
          )}
      </div>
    </section>
  );
}
