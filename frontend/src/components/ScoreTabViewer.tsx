import { useEffect, useRef, useState } from "react";
import { Sparkles } from "lucide-react";
import * as alphaTab from "@coderline/alphatab";
import { fetchAlphaTex } from "../api/client";
import type { StemMixerEngine } from "../audio/StemMixerEngine";
import { useI18n } from "../i18n/I18nContext";
import { useSettings } from "../state/settingsStore";
import type {
  AlphaTexResponse,
  GuitarTuningOption,
  MidiTrackName,
} from "../types/api";

interface ScoreTabViewerProps {
  jobId: string | null;
  availableTracks: MidiTrackName[];
  activeTrack: MidiTrackName;
  onSelectTrack: (track: MidiTrackName) => void;
  scoreVersion: number;
  mixerEngine: StemMixerEngine;
  mixerReady: boolean;
  onSeek: (seconds: number) => void;
  compact?: boolean;
  isHdMidi?: boolean;
  upgradingHd?: boolean;
  hdEtaText?: string | null;
  onUpgradeHd?: () => void;
}

const TAB_STAVE_TRACKS = new Set<MidiTrackName>([
  "guitar_lead",
  "guitar_rhythm",
  "guitar",
  "bass",
]);

function formatShortTuningLabel(tuningId: string | null | undefined): string {
  if (tuningId === "eb_standard") return "Eb";
  if (tuningId === "drop_d") return "Drop D";
  return "E";
}

export function ScoreTabViewer({
  jobId,
  availableTracks,
  activeTrack,
  onSelectTrack,
  scoreVersion,
  mixerEngine,
  mixerReady,
  onSeek,
  compact = false,
  isHdMidi = false,
  upgradingHd = false,
  hdEtaText = null,
  onUpgradeHd,
}: ScoreTabViewerProps) {
  const { messages, format } = useI18n();
  const { settings, resolvedTheme } = useSettings();
  const scrollWrapRef = useRef<HTMLDivElement | null>(null);
  const surfaceRef = useRef<HTMLDivElement | null>(null);
  const beatHighlightRef = useRef<HTMLDivElement | null>(null);
  const cursorRef = useRef<HTMLDivElement | null>(null);
  const apiRef = useRef<alphaTab.AlphaTabApi | null>(null);

  const [alphaData, setAlphaData] = useState<AlphaTexResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [renderError, setRenderError] = useState<string | null>(null);
  const [autoScroll, setAutoScroll] = useState(true);
  const [activeBarDisplay, setActiveBarDisplay] = useState(1);
  const [guitarTuning, setGuitarTuning] = useState<GuitarTuningOption>("auto");
  const [guitarViewMode, setGuitarViewMode] = useState<"single" | "split">(() =>
    availableTracks.some((t) => t === "guitar_lead" || t === "guitar_rhythm")
      ? "split"
      : "single",
  );
  const [selectedSplitSubtrack, setSelectedSplitSubtrack] = useState<
    "guitar_lead" | "guitar_rhythm"
  >("guitar_lead");

  const hasAnyGuitarTrack = availableTracks.some(
    (t) => t === "guitar" || t === "guitar_lead" || t === "guitar_rhythm",
  );

  useEffect(() => {
    setGuitarTuning("auto");
    setGuitarViewMode(
      availableTracks.some((t) => t === "guitar_lead" || t === "guitar_rhythm")
        ? "split"
        : "single",
    );
    setSelectedSplitSubtrack("guitar_lead");
  }, [jobId, availableTracks]);

  const displayedTracks: MidiTrackName[] = [];
  let insertedGuitarGroup = false;
  for (const tr of availableTracks) {
    if (tr === "guitar" || tr === "guitar_lead" || tr === "guitar_rhythm") {
      if (!insertedGuitarGroup) {
        insertedGuitarGroup = true;
        if (guitarViewMode === "single") {
          displayedTracks.push("guitar");
        } else {
          displayedTracks.push("guitar_lead", "guitar_rhythm");
        }
      }
    } else {
      displayedTracks.push(tr);
    }
  }

  const activeIsGuitar =
    activeTrack === "guitar" ||
    activeTrack === "guitar_lead" ||
    activeTrack === "guitar_rhythm";

  const effectiveTrack: MidiTrackName = activeIsGuitar
    ? guitarViewMode === "single"
      ? "guitar"
      : activeTrack === "guitar_rhythm" ||
          (activeTrack === "guitar" && selectedSplitSubtrack === "guitar_rhythm")
        ? "guitar_rhythm"
        : "guitar_lead"
    : activeTrack;

  const isGuitarTrack =
    effectiveTrack === "guitar" ||
    effectiveTrack === "guitar_lead" ||
    effectiveTrack === "guitar_rhythm";

  const handleSelectDisplayTrack = (tr: MidiTrackName) => {
    if (tr === "guitar") {
      if (availableTracks.includes("guitar")) {
        onSelectTrack("guitar");
      } else if (availableTracks.includes("guitar_lead")) {
        onSelectTrack("guitar_lead");
      }
      return;
    }
    if (tr === "guitar_lead" || tr === "guitar_rhythm") {
      setSelectedSplitSubtrack(tr);
      if (availableTracks.includes(tr)) {
        onSelectTrack(tr);
      } else if (availableTracks.includes("guitar")) {
        onSelectTrack("guitar");
      }
      return;
    }
    onSelectTrack(tr);
  };

  const barsRef = useRef<AlphaTexResponse["bars"]>([]);
  const onSeekRef = useRef(onSeek);
  const mixerReadyRef = useRef(mixerReady);
  const autoScrollRef = useRef(autoScroll);

  barsRef.current = alphaData?.bars ?? [];
  onSeekRef.current = onSeek;
  mixerReadyRef.current = mixerReady;
  autoScrollRef.current = autoScroll;

  // Fetch AlphaTex payload when job, track, or saved version changes
  useEffect(() => {
    if (!jobId || availableTracks.length === 0) {
      setAlphaData(null);
      setFetchError(null);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setFetchError(null);
    setRenderError(null);

    fetchAlphaTex(jobId, effectiveTrack, isGuitarTrack ? guitarTuning : undefined)
      .then((res) => {
        if (!cancelled) {
          setAlphaData(res);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setFetchError(err instanceof Error ? err.message : String(err));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [jobId, effectiveTrack, scoreVersion, availableTracks.length, guitarTuning, isGuitarTrack]);

  // Initialize alphaTab API once per container mount
  useEffect(() => {
    const el = surfaceRef.current;
    if (!el) return;

    const isDark = resolvedTheme === "dark";
    const api = new alphaTab.AlphaTabApi(el, {
      core: {
        engine: "svg",
        useWorkers: true,
        fontDirectory: `${import.meta.env.BASE_URL}font/`,
      },
      player: {
        enablePlayer: false,
      },
      display: {
        scale: settings.scoreZoom / 100,
        staveProfile: alphaTab.StaveProfile.ScoreTab,
        resources: isDark
          ? {
              staffLineColor: "#262629",
              barSeparatorColor: "#3A3A3C",
              mainGlyphColor: "#F5F5F7",
              secondaryGlyphColor: "#A1A1A6",
              scoreInfoColor: "#F5F5F7",
              barNumberColor: "#A1A1A6",
            }
          : {
              staffLineColor: "#CBD5E1",
              barSeparatorColor: "#CBD5E1",
              mainGlyphColor: "#0F172A",
              secondaryGlyphColor: "#475569",
              scoreInfoColor: "#0F172A",
              barNumberColor: "#64748B",
            },
      },
    });

    api.error.on((err: Error) => {
      setRenderError(err?.message || String(err));
    });

    api.beatMouseDown.on((beat: alphaTab.model.Beat) => {
      const bars = barsRef.current;
      if (!mixerReadyRef.current || bars.length === 0) return;
      const barIdx = beat.voice?.bar?.index ?? 0;
      const barTiming = bars[Math.min(bars.length - 1, Math.max(0, barIdx))];
      if (!barTiming) return;

      const barDuration = Math.max(0.01, barTiming.end_sec - barTiming.start_sec);
      const tickRatio = Math.max(
        0,
        Math.min(1, (beat.playbackStart || 0) / 3840),
      );
      onSeekRef.current(barTiming.start_sec + tickRatio * barDuration);
    });

    apiRef.current = api;
    return () => {
      api.destroy();
      apiRef.current = null;
    };
  }, []);

  // Push updated staveProfile + AlphaTex string whenever alphaData updates
  useEffect(() => {
    const api = apiRef.current;
    if (!api || !alphaData) return;

    const targetProfile = TAB_STAVE_TRACKS.has(alphaData.track)
      ? alphaTab.StaveProfile.ScoreTab
      : alphaTab.StaveProfile.Score;

    if (api.settings.display.staveProfile !== targetProfile) {
      api.settings.display.staveProfile = targetProfile;
      api.updateSettings();
    }

    setRenderError(null);
    api.tex(alphaData.alphatex);
  }, [alphaData]);

  // Dynamically sync score resources & zoom scale when theme or scoreZoom changes
  useEffect(() => {
    const api = apiRef.current;
    if (!api) return;
    const isDark = resolvedTheme === "dark";
    const resColors = isDark
      ? {
          staffLine: "#262629",
          barSep: "#3A3A3C",
          mainGlyph: "#F5F5F7",
          secGlyph: "#A1A1A6",
          scoreInfo: "#F5F5F7",
          barNum: "#A1A1A6",
        }
      : {
          staffLine: "#CBD5E1",
          barSep: "#CBD5E1",
          mainGlyph: "#0F172A",
          secGlyph: "#475569",
          scoreInfo: "#0F172A",
          barNum: "#64748B",
        };
    const r = api.settings.display.resources;
    r.staffLineColor = alphaTab.model.Color.fromJson(resColors.staffLine)!;
    r.barSeparatorColor = alphaTab.model.Color.fromJson(resColors.barSep)!;
    r.mainGlyphColor = alphaTab.model.Color.fromJson(resColors.mainGlyph)!;
    r.secondaryGlyphColor = alphaTab.model.Color.fromJson(resColors.secGlyph)!;
    r.scoreInfoColor = alphaTab.model.Color.fromJson(resColors.scoreInfo)!;
    r.barNumberColor = alphaTab.model.Color.fromJson(resColors.barNum)!;
    api.settings.display.scale = settings.scoreZoom / 100;
    api.updateSettings();
    if (alphaData) {
      api.tex(alphaData.alphatex);
    }
  }, [alphaData, resolvedTheme, settings.scoreZoom]);

  // Synchronize beat-by-beat 2px vertical cursor & beat highlight via rAF
  useEffect(() => {
    let rafId = 0;
    let lastBarIdx = -1;
    let lastLineY = -1;

    const findBarIndex = (
      bars: AlphaTexResponse["bars"],
      currentSec: number,
    ): number => {
      if (bars.length === 0) return 0;
      if (currentSec <= bars[0].start_sec) return 0;
      const lastIdx = bars.length - 1;
      if (currentSec >= bars[lastIdx].end_sec) return lastIdx;
      for (let i = 0; i < bars.length; i += 1) {
        if (currentSec >= bars[i].start_sec && currentSec < bars[i].end_sec) {
          return i;
        }
      }
      return lastIdx;
    };

    const updateCursor = () => {
      const bars = barsRef.current;
      const api = apiRef.current;
      const beatHighlightEl = beatHighlightRef.current;
      const cursorEl = cursorRef.current;

      if (bars.length > 0 && api && beatHighlightEl && cursorEl) {
        const currentSec = mixerEngine.getCurrentTime();
        const barIdx = findBarIndex(bars, currentSec);
        const barTiming = bars[barIdx];
        const barSpanSec = Math.max(0.01, barTiming.end_sec - barTiming.start_sec);
        const barProgress = Math.max(
          0,
          Math.min(1, (currentSec - barTiming.start_sec) / barSpanSec),
        );

        const masterBounds =
          api.renderer?.boundsLookup?.findMasterBarByIndex(barIdx) ?? null;

        const vb = masterBounds?.visualBounds ?? masterBounds?.realBounds ?? null;
        if (masterBounds && vb) {
          const rawBeats = masterBounds.bars?.[0]?.beats ?? [];
          let cursorX = vb.x + barProgress * vb.w;
          let hbX = vb.x;
          let hbW = vb.w;

          if (rawBeats.length > 0) {
            const barBeats = [...rawBeats].sort(
              (a, b) =>
                (a.beat?.playbackStart ?? a.beat?.displayStart ?? 0) -
                (b.beat?.playbackStart ?? b.beat?.displayStart ?? 0),
            );

            let barTotalTicks = 3840;
            for (const bb of barBeats) {
              const st = bb.beat?.playbackStart ?? bb.beat?.displayStart ?? 0;
              const dur = bb.beat?.playbackDuration ?? bb.beat?.displayDuration ?? 0;
              if (st + dur > barTotalTicks) {
                barTotalTicks = st + dur;
              }
            }

            const currentTick = barProgress * barTotalTicks;
            let activeIdx = 0;
            for (let k = 0; k < barBeats.length; k += 1) {
              const st =
                barBeats[k].beat?.playbackStart ??
                barBeats[k].beat?.displayStart ??
                0;
              if (st <= currentTick) {
                activeIdx = k;
              } else {
                break;
              }
            }

            const curBeat = barBeats[activeIdx];
            const nextBeat =
              activeIdx + 1 < barBeats.length ? barBeats[activeIdx + 1] : null;

            const x0 =
              curBeat.onNotesX > 0 ? curBeat.onNotesX : curBeat.visualBounds.x;
            const barRightEdge =
              (masterBounds.realBounds?.x ?? vb.x) +
              (masterBounds.realBounds?.w ?? vb.w);
            const x1 = nextBeat
              ? nextBeat.onNotesX > 0
                ? nextBeat.onNotesX
                : nextBeat.visualBounds.x
              : Math.max(x0 + 8, barRightEdge);

            const curStartTick =
              curBeat.beat?.playbackStart ?? curBeat.beat?.displayStart ?? 0;
            const curDurTick = Math.max(
              1,
              curBeat.beat?.playbackDuration ??
                curBeat.beat?.displayDuration ??
                barTotalTicks / barBeats.length,
            );
            const nextStartTick = nextBeat
              ? (nextBeat.beat?.playbackStart ??
                nextBeat.beat?.displayStart ??
                curStartTick + curDurTick)
              : barTotalTicks;

            const t = Math.max(
              0,
              Math.min(
                1,
                (currentTick - curStartTick) /
                  Math.max(1, nextStartTick - curStartTick),
              ),
            );

            cursorX = x0 + (x1 - x0) * t;
            hbX = curBeat.visualBounds
              ? Math.min(curBeat.visualBounds.x, x0 - 6)
              : x0 - 6;
            hbW = Math.max(16, (curBeat.visualBounds?.w ?? 14) + 6);
          }

          cursorEl.style.display = "block";
          cursorEl.style.transform = `translate3d(${cursorX.toFixed(1)}px, ${vb.y.toFixed(1)}px, 0)`;
          cursorEl.style.height = `${vb.h.toFixed(1)}px`;

          beatHighlightEl.style.display = "block";
          beatHighlightEl.style.transform = `translate3d(${hbX.toFixed(1)}px, ${vb.y.toFixed(1)}px, 0)`;
          beatHighlightEl.style.width = `${hbW.toFixed(1)}px`;
          beatHighlightEl.style.height = `${vb.h.toFixed(1)}px`;

          const lineChanged = Math.abs(vb.y - lastLineY) > 4;
          if (barIdx !== lastBarIdx || lineChanged) {
            lastBarIdx = barIdx;
            lastLineY = vb.y;
            setActiveBarDisplay(barIdx + 1);
            if (autoScrollRef.current && scrollWrapRef.current) {
              const wrap = scrollWrapRef.current;
              const targetTop = Math.max(0, vb.y - 36);
              if (
                vb.y < wrap.scrollTop + 12 ||
                vb.y + vb.h > wrap.scrollTop + wrap.clientHeight - 12
              ) {
                wrap.scrollTo({ top: targetTop, behavior: "smooth" });
              }
            }
          }
        } else if (barIdx !== lastBarIdx) {
          lastBarIdx = barIdx;
          setActiveBarDisplay(barIdx + 1);
        }
      } else {
        if (beatHighlightEl) beatHighlightEl.style.display = "none";
        if (cursorEl) cursorEl.style.display = "none";
      }

      rafId = window.requestAnimationFrame(updateCursor);
    };

    rafId = window.requestAnimationFrame(updateCursor);
    return () => window.cancelAnimationFrame(rafId);
  }, [mixerEngine, alphaData]);

  if (!jobId || availableTracks.length === 0) {
    return (
      <section className="surface-card surface-card--fill" aria-label={messages.score.sectionTitle}>
        <div className="section-header">
          <h2 className="section-title">{messages.score.sectionTitle}</h2>
          <span className="section-caption">{messages.workspace.midiPreparingTitle}</span>
        </div>
      </section>
    );
  }

  return (
    <section
      className={`surface-card surface-card--fill ${compact ? "surface-card--compact" : ""}`}
      aria-label={messages.score.sectionTitle}
    >
      <div className="section-header section-header--compact">
        <div className="section-title-row">
          <h2 className="section-title">{messages.score.sectionTitle}</h2>
          {!compact && (
            <span className="section-caption">{messages.score.readyHint}</span>
          )}
        </div>

        <div className="score-header-meta">
          {onUpgradeHd && !isHdMidi && (
            <button
              type="button"
              className="btn btn--aurora"
              disabled={upgradingHd}
              onClick={onUpgradeHd}
            >
              <Sparkles size={13} strokeWidth={1.5} />
              {upgradingHd
                ? `${messages.score.upgradingHd}${hdEtaText ? ` · ${hdEtaText}` : ""}`
                : messages.score.upgradeHdBtn}
            </button>
          )}
          {isHdMidi && (
            <span className="hd-aurora-badge">
              <Sparkles size={12} strokeWidth={1.5} />
              {messages.score.hdDoneBadge}
            </span>
          )}
          {isGuitarTrack && alphaData && (
            <select
              className="tuning-select mono-num"
              aria-label={messages.score.tuningLabel}
              value={guitarTuning}
              onChange={(e) => setGuitarTuning(e.target.value as GuitarTuningOption)}
            >
              <option value="auto">
                {format(messages.score.tuningAuto, {
                  tuning: formatShortTuningLabel(alphaData.tuning_id),
                })}
              </option>
              <option value="standard">{messages.score.tuningStandard}</option>
              <option value="eb_standard">{messages.score.tuningEb}</option>
              <option value="drop_d">{messages.score.tuningDropD}</option>
            </select>
          )}
          {alphaData && (
            <span className="meta-pill mono-num">
              {messages.score.barLabel} {activeBarDisplay} / {alphaData.total_bars}
            </span>
          )}
          <label className="check-pill">
            <input
              type="checkbox"
              checked={autoScroll}
              onChange={(e) => setAutoScroll(e.target.checked)}
            />
            <span>{messages.score.autoScroll}</span>
          </label>
        </div>
      </div>

      <div className="score-tabs-row">
        <div className="track-tabs track-tabs--compact" role="tablist" aria-label={messages.score.sectionTitle}>
          {displayedTracks.map((tr) => (
            <button
              key={tr}
              type="button"
              role="tab"
              aria-selected={effectiveTrack === tr}
              className={`track-tab ${effectiveTrack === tr ? "track-tab--active" : ""}`}
              onClick={() => handleSelectDisplayTrack(tr)}
            >
              {messages.stems[tr]}
            </button>
          ))}
        </div>

        {hasAnyGuitarTrack && (
          <div
            className="guitar-mode-toggle"
            role="group"
            aria-label={messages.score.guitarModeLabel}
          >
            <button
              type="button"
              aria-pressed={guitarViewMode === "single"}
              className={`guitar-mode-btn ${
                guitarViewMode === "single" ? "guitar-mode-btn--active" : ""
              }`}
              onClick={() => setGuitarViewMode("single")}
            >
              {messages.score.guitarModeSingle}
            </button>
            <button
              type="button"
              aria-pressed={guitarViewMode === "split"}
              className={`guitar-mode-btn ${
                guitarViewMode === "split" ? "guitar-mode-btn--active" : ""
              }`}
              onClick={() => setGuitarViewMode("split")}
            >
              {messages.score.guitarModeSplit}
            </button>
          </div>
        )}
      </div>

      {loading && (
        <div className="score-status-banner">{messages.score.loadingScore}</div>
      )}

      {alphaData && alphaData.note_count === 0 && !loading && (
        <div className="score-empty-banner">
          <strong>{messages.score.emptyTrackTitle}</strong>
          <span>{messages.score.emptyTrackHint}</span>
        </div>
      )}

      {fetchError && (
        <div className="alert-error" role="alert">
          <span>{fetchError}</span>
        </div>
      )}

      {renderError && (
        <div className="alert-error" role="alert">
          <strong>{messages.score.renderErrorTitle}</strong>
          <span>{renderError}</span>
        </div>
      )}

      <div ref={scrollWrapRef} className="alphatab-scroll-container alphatab-scroll-container--fill">
        <div className="alphatab-stage">
          <div ref={beatHighlightRef} className="alphatab-beat-highlight" aria-hidden="true" />
          <div ref={cursorRef} className="alphatab-beat-cursor" aria-hidden="true" />
          <div ref={surfaceRef} className="alphatab-surface" />
        </div>
      </div>
    </section>
  );
}
