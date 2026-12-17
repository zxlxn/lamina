import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
} from "react";
import {
  AlignVerticalJustifyCenter,
  ArrowDown,
  ArrowRightLeft,
  ArrowUp,
  Navigation,
  RotateCcw,
  Save,
  Sparkles,
  Trash2,
} from "lucide-react";
import { patchMidiNotes } from "../api/client";
import type { MidiSynthEngine } from "../audio/MidiSynthEngine";
import type { StemMixerEngine } from "../audio/StemMixerEngine";
import { useI18n } from "../i18n/I18nContext";
import { useSettings } from "../state/settingsStore";
import type {
  MidiNotesPatchResponse,
  MidiTrackName,
  NoteEventDto,
} from "../types/api";

interface PianoRollEditorProps {
  jobId: string;
  bpm: number;
  durationSeconds: number;
  tracksMap: Partial<Record<MidiTrackName, NoteEventDto[]>>;
  availableTracks: MidiTrackName[];
  activeTrack: MidiTrackName;
  onSelectTrack: (track: MidiTrackName) => void;
  mixerEngine: StemMixerEngine;
  midiSynth: MidiSynthEngine;
  mixerReady: boolean;
  followPlayhead: boolean;
  onChangeFollowPlayhead: (follow: boolean) => void;
  onSeek: (seconds: number) => void;
  onDraftChange?: (draft: Partial<Record<MidiTrackName, NoteEventDto[]>>) => void;
  onSaved: (
    nextTracks: Partial<Record<MidiTrackName, NoteEventDto[]>>,
    patchResp: MidiNotesPatchResponse,
  ) => void;
  compact?: boolean;
  isHdMidi?: boolean;
  upgradingHd?: boolean;
  hdEtaText?: string | null;
  onUpgradeHd?: () => void;
}

const TRACK_COLORS: Record<MidiTrackName, { fill: string; stroke: string }> = {
  vocals: { fill: "#5EEAD4", stroke: "#0F766E" },
  guitar_lead: { fill: "#7DD3FC", stroke: "#0369A1" },
  guitar_rhythm: { fill: "#7DD3FC", stroke: "#0369A1" },
  guitar: { fill: "#7DD3FC", stroke: "#0369A1" },
  bass: { fill: "#4FD1C5", stroke: "#115E59" },
  piano: { fill: "#A5B4FC", stroke: "#3730A3" },
  other: { fill: "#CBD5E1", stroke: "#475569" },
  drums: { fill: "#93A8D8", stroke: "#1E3A8A" },
};

const PITCH_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const DRUM_LABELS: Record<number, string> = {
  36: "Kick",
  38: "Snare",
  42: "HH-C",
  46: "HH-O",
  49: "Crash",
  51: "Ride",
};

const GUTTER_W = 58;
const RULER_H = 26;
const ROW_H = 16;

function formatPitchLabel(pitch: number, isDrum: boolean): string {
  if (isDrum) {
    return DRUM_LABELS[pitch] ?? `GM ${pitch}`;
  }
  const pc = PITCH_NAMES[pitch % 12];
  const oct = Math.floor(pitch / 12) - 1;
  return `${pc}${oct}`;
}

function isBlackKeyPitch(pitch: number): boolean {
  const pc = pitch % 12;
  return pc === 1 || pc === 3 || pc === 6 || pc === 8 || pc === 10;
}

function cloneTracksMap(
  map: Partial<Record<MidiTrackName, NoteEventDto[]>>,
): Partial<Record<MidiTrackName, NoteEventDto[]>> {
  const copy: Partial<Record<MidiTrackName, NoteEventDto[]>> = {};
  for (const [k, list] of Object.entries(map)) {
    if (list) {
      copy[k as MidiTrackName] = list.map((n) => ({ ...n }));
    }
  }
  return copy;
}

export function PianoRollEditor({
  jobId,
  bpm,
  durationSeconds,
  tracksMap,
  availableTracks,
  activeTrack,
  onSelectTrack,
  mixerEngine,
  midiSynth,
  mixerReady,
  followPlayhead,
  onChangeFollowPlayhead,
  onSeek,
  onDraftChange,
  onSaved,
  compact = false,
  isHdMidi = false,
  upgradingHd = false,
  hdEtaText = null,
  onUpgradeHd,
}: PianoRollEditorProps) {
  const { messages, format } = useI18n();
  const { resolvedTheme } = useSettings();
  const isDark = resolvedTheme === "dark";
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const [viewport, setViewport] = useState<{ width: number; height: number }>({
    width: 0,
    height: 0,
  });
  const [draftTracks, setDraftTracks] = useState<
    Partial<Record<MidiTrackName, NoteEventDto[]>>
  >(() => cloneTracksMap(tracksMap));
  const [undoStack, setUndoStack] = useState<
    Array<Partial<Record<MidiTrackName, NoteEventDto[]>>>
  >([]);
  const [selectedIndices, setSelectedIndices] = useState<Set<number>>(
    () => new Set(),
  );
  const [pxPerSec, setPxPerSec] = useState(110);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);

  // Marquee in virtual note-grid coordinates (origin at GUTTER_W, RULER_H)
  const [marquee, setMarquee] = useState<{
    gx0: number;
    gy0: number;
    gx1: number;
    gy1: number;
  } | null>(null);
  const dragStartRef = useRef<{ gx: number; gy: number } | null>(null);

  const followRef = useRef(followPlayhead);
  followRef.current = followPlayhead;
  const onChangeFollowRef = useRef(onChangeFollowPlayhead);
  onChangeFollowRef.current = onChangeFollowPlayhead;

  const autoScrollStampRef = useRef(0);
  const lastScrollLeftRef = useRef(0);
  const centeredKeyRef = useRef<string>("");
  const previewPitchRef = useRef<{ pitch: number; until: number } | null>(null);

  // Sync draft when a new MIDI job or external PATCH updates tracksMap
  useEffect(() => {
    setDraftTracks(cloneTracksMap(tracksMap));
    setUndoStack([]);
    setSelectedIndices(new Set());
    setDirty(false);
    setSaveError(null);
  }, [jobId, tracksMap]);

  // Notify MidiSynthEngine whenever local draft edits change
  useEffect(() => {
    onDraftChange?.(draftTracks);
  }, [draftTracks, onDraftChange]);

  // Clear selection when switching track tab
  useEffect(() => {
    setSelectedIndices(new Set());
  }, [activeTrack]);

  // Observe visible viewport size (never allocate a full-song backing canvas)
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;

    const updateSize = () => {
      const w = el.clientWidth;
      const h = el.clientHeight;
      setViewport((prev) =>
        prev.width === w && prev.height === h ? prev : { width: w, height: h },
      );
    };

    updateSize();

    if (typeof ResizeObserver === "undefined") {
      window.addEventListener("resize", updateSize);
      return () => window.removeEventListener("resize", updateSize);
    }

    const observer = new ResizeObserver(updateSize);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  const notes = useMemo(
    () => draftTracks[activeTrack] ?? [],
    [draftTracks, activeTrack],
  );
  const isDrum = activeTrack === "drums";

  // Dynamic pitch range covering notes cleanly with playable padding
  const { minPitch, maxPitch, medianPitch } = useMemo(() => {
    if (isDrum) {
      return { minPitch: 34, maxPitch: 59, medianPitch: 42 };
    }
    if (notes.length === 0) {
      return { minPitch: 36, maxPitch: 84, medianPitch: 60 };
    }
    let lo = 127;
    let hi = 0;
    const pitches: number[] = [];
    for (const n of notes) {
      if (n.pitch < lo) lo = n.pitch;
      if (n.pitch > hi) hi = n.pitch;
      pitches.push(n.pitch);
    }
    pitches.sort((a, b) => a - b);
    const med = pitches[Math.floor(pitches.length / 2)] ?? 60;
    return {
      minPitch: Math.max(0, Math.min(lo - 8, 36)),
      maxPitch: Math.min(127, Math.max(hi + 8, 84)),
      medianPitch: med,
    };
  }, [isDrum, notes]);

  const totalDuration = useMemo(() => {
    let maxEnd = Math.max(8, durationSeconds);
    for (const n of notes) {
      if (n.end > maxEnd) maxEnd = n.end;
    }
    return maxEnd + 2.0;
  }, [durationSeconds, notes]);

  const pitchCount = maxPitch - minPitch + 1;
  const virtualW = Math.max(
    viewport.width,
    Math.ceil(GUTTER_W + totalDuration * pxPerSec),
  );
  const virtualH = Math.max(
    viewport.height,
    RULER_H + pitchCount * ROW_H,
  );

  const centerOnMedianPitch = useCallback(() => {
    const el = scrollRef.current;
    if (!el || viewport.height <= RULER_H) return;
    const contentH = viewport.height - RULER_H;
    const targetRowY = (maxPitch - medianPitch) * ROW_H;
    const maxScrollTop = Math.max(0, virtualH - viewport.height);
    const targetScrollTop = Math.max(
      0,
      Math.min(maxScrollTop, targetRowY - contentH / 2 + ROW_H / 2),
    );
    el.scrollTop = targetScrollTop;
  }, [maxPitch, medianPitch, viewport.height, virtualH]);

  // Auto-center vertical pitch viewport once per track load once viewport & notes exist
  useEffect(() => {
    if (viewport.height <= RULER_H) return;
    const key = `${jobId}:${activeTrack}:${notes.length > 0 ? "populated" : "empty"}`;
    if (centeredKeyRef.current === key) return;
    centeredKeyRef.current = key;
    centerOnMedianPitch();
  }, [activeTrack, centerOnMedianPitch, jobId, notes.length, viewport.height]);

  // Attach non-passive wheel listener for Cmd/Ctrl horizontal zoom and Follow-pause
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;

    const onWheel = (event: WheelEvent) => {
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        const rect = el.getBoundingClientRect();
        const pointerX = Math.max(GUTTER_W, event.clientX - rect.left);
        const factor = event.deltaY < 0 ? 1.12 : 0.89;

        setPxPerSec((prev) => {
          const next = Math.max(40, Math.min(280, Math.round(prev * factor)));
          if (next === prev) return prev;
          const timeAtCursor = (el.scrollLeft + (pointerX - GUTTER_W)) / prev;
          window.requestAnimationFrame(() => {
            if (!scrollRef.current) return;
            autoScrollStampRef.current = performance.now();
            scrollRef.current.scrollLeft = Math.max(
              0,
              timeAtCursor * next - (pointerX - GUTTER_W),
            );
            lastScrollLeftRef.current = scrollRef.current.scrollLeft;
          });
          return next;
        });
        return;
      }

      if (
        Math.abs(event.deltaX) > 2 &&
        mixerEngine.isPlaying() &&
        followRef.current
      ) {
        onChangeFollowRef.current(false);
      }
    };

    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [mixerEngine]);

  const handleScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const deltaX = Math.abs(el.scrollLeft - lastScrollLeftRef.current);
    lastScrollLeftRef.current = el.scrollLeft;

    if (
      deltaX > 2 &&
      mixerEngine.isPlaying() &&
      followRef.current &&
      performance.now() - autoScrollStampRef.current > 120
    ) {
      onChangeFollowRef.current(false);
    }
  }, [mixerEngine]);

  const pushUndoAndCommit = useCallback(
    (
      updater: (
        prev: Partial<Record<MidiTrackName, NoteEventDto[]>>,
      ) => Partial<Record<MidiTrackName, NoteEventDto[]>>,
    ) => {
      setDraftTracks((prev) => {
        setUndoStack((stack) => [...stack.slice(-49), cloneTracksMap(prev)]);
        return updater(prev);
      });
      setDirty(true);
      setSavedNotice(false);
      setSaveError(null);
    },
    [],
  );

  const handleDeleteSelected = useCallback(() => {
    if (selectedIndices.size === 0) return;
    pushUndoAndCommit((prev) => {
      const next = cloneTracksMap(prev);
      const cur = next[activeTrack] ?? [];
      next[activeTrack] = cur.filter((_, idx) => !selectedIndices.has(idx));
      return next;
    });
    setSelectedIndices(new Set());
  }, [activeTrack, pushUndoAndCommit, selectedIndices]);

  const handleTransposeSelected = useCallback(
    (semitones: number) => {
      if (selectedIndices.size === 0 || isDrum) return;
      const previewTargets: Array<{ pitch: number; velocity: number }> = [];
      pushUndoAndCommit((prev) => {
        const next = cloneTracksMap(prev);
        const cur = next[activeTrack] ?? [];
        next[activeTrack] = cur.map((n, idx) => {
          if (!selectedIndices.has(idx)) return n;
          const nextPitch = Math.max(0, Math.min(127, n.pitch + semitones));
          if (previewTargets.length < 3) {
            previewTargets.push({ pitch: nextPitch, velocity: n.velocity });
          }
          return { ...n, pitch: nextPitch };
        });
        return next;
      });
      for (const item of previewTargets) {
        midiSynth.previewNote(activeTrack, item.pitch, 0.2, item.velocity);
      }
    },
    [activeTrack, isDrum, midiSynth, pushUndoAndCommit, selectedIndices],
  );

  const canMoveGuitar =
    (activeTrack === "guitar_lead" && availableTracks.includes("guitar_rhythm")) ||
    (activeTrack === "guitar_rhythm" && availableTracks.includes("guitar_lead"));

  const targetGuitarTrack: MidiTrackName | null =
    activeTrack === "guitar_lead"
      ? "guitar_rhythm"
      : activeTrack === "guitar_rhythm"
        ? "guitar_lead"
        : null;

  const handleMoveGuitarNotes = useCallback(() => {
    if (!canMoveGuitar || !targetGuitarTrack || selectedIndices.size === 0) {
      return;
    }
    pushUndoAndCommit((prev) => {
      const next = cloneTracksMap(prev);
      const srcList = next[activeTrack] ?? [];
      const dstList = next[targetGuitarTrack] ?? [];

      const moved: NoteEventDto[] = [];
      const kept: NoteEventDto[] = [];
      srcList.forEach((n, idx) => {
        if (selectedIndices.has(idx)) moved.push(n);
        else kept.push(n);
      });

      next[activeTrack] = kept;
      next[targetGuitarTrack] = [...dstList, ...moved].sort(
        (a, b) => a.start - b.start || a.pitch - b.pitch,
      );
      return next;
    });
    setSelectedIndices(new Set());
  }, [
    activeTrack,
    canMoveGuitar,
    pushUndoAndCommit,
    selectedIndices,
    targetGuitarTrack,
  ]);

  const handleUndo = useCallback(() => {
    setUndoStack((stack) => {
      if (stack.length === 0) return stack;
      const previous = stack[stack.length - 1];
      setDraftTracks(previous);
      setSelectedIndices(new Set());
      setDirty(true);
      setSavedNotice(false);
      return stack.slice(0, -1);
    });
  }, []);

  const handleSave = async () => {
    setSaving(true);
    setSaveError(null);
    setSavedNotice(false);
    try {
      const resp = await patchMidiNotes(jobId, draftTracks);
      setDirty(false);
      setSavedNotice(true);
      onSaved(cloneTracksMap(draftTracks), resp);
    } catch (err: unknown) {
      setSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Delete" || event.key === "Backspace") {
      if (selectedIndices.size > 0) {
        event.preventDefault();
        handleDeleteSelected();
      }
    } else if (event.key === "ArrowUp") {
      if (selectedIndices.size > 0 && !isDrum) {
        event.preventDefault();
        handleTransposeSelected(1);
      }
    } else if (event.key === "ArrowDown") {
      if (selectedIndices.size > 0 && !isDrum) {
        event.preventDefault();
        handleTransposeSelected(-1);
      }
    } else if (
      (event.metaKey || event.ctrlKey) &&
      event.key.toLowerCase() === "z"
    ) {
      event.preventDefault();
      handleUndo();
    }
  };

  // Virtual viewport render + 60fps Playhead Auto-Follow loop
  useEffect(() => {
    const vw = viewport.width;
    const vh = viewport.height;
    if (vw <= 0 || vh <= 0) return;

    let rafId = 0;

    const draw = () => {
      const scrollEl = scrollRef.current;
      const canvas = canvasRef.current;
      if (!scrollEl || !canvas) {
        rafId = window.requestAnimationFrame(draw);
        return;
      }

      const pos = mixerEngine.getCurrentTime();
      const contentW = Math.max(80, vw - GUTTER_W);

      // Smooth Playhead Auto-Follow (pauses when user scrolls horizontally)
      if (mixerEngine.isPlaying() && followRef.current) {
        const playheadX = pos * pxPerSec;
        const relX = playheadX - scrollEl.scrollLeft;
        if (relX > contentW * 0.7 || relX < 0) {
          const maxScrollLeft = Math.max(0, virtualW - vw);
          const target = Math.max(
            0,
            Math.min(maxScrollLeft, playheadX - contentW * 0.25),
          );
          if (Math.abs(target - scrollEl.scrollLeft) > 0.75) {
            autoScrollStampRef.current = performance.now();
            if (Math.abs(target - scrollEl.scrollLeft) > contentW * 0.6) {
              scrollEl.scrollLeft = target;
            } else {
              const step = (target - scrollEl.scrollLeft) * 0.22;
              scrollEl.scrollLeft += Math.abs(step) < 1 ? target - scrollEl.scrollLeft : step;
            }
            lastScrollLeftRef.current = scrollEl.scrollLeft;
          }
        }
      }

      const scrollLeft = scrollEl.scrollLeft;
      const scrollTop = scrollEl.scrollTop;

      const dpr = window.devicePixelRatio || 1;
      const targetW = Math.floor(vw * dpr);
      const targetH = Math.floor(vh * dpr);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }

      const ctx = canvas.getContext("2d");
      if (ctx) {
        const themeColors = isDark
          ? {
              bg: "#161618",
              blackRow: "#1C1C1E",
              octaveLine: "rgba(255, 255, 255, 0.14)",
              rowLine: "rgba(255, 255, 255, 0.05)",
              barLine: "rgba(255, 255, 255, 0.18)",
              selectedStroke: "#F5F5F7",
              marqueeFill: "rgba(255, 255, 255, 0.12)",
              marqueeStroke: "#F5F5F7",
              playhead: "#F5F5F7",
              rulerBg: "#1C1C1E",
              rulerBorder: "rgba(255, 255, 255, 0.10)",
              rulerTick: "rgba(255, 255, 255, 0.22)",
              rulerText: "#A1A1A6",
              gutterBg: "#1C1C1E",
              gutterPreview: "rgba(255, 255, 255, 0.18)",
              gutterBlack: "#111113",
              gutterOctText: "#F5F5F7",
              gutterNoteText: "#A1A1A6",
            }
          : {
              bg: "#FFFFFF",
              blackRow: "#F8FAFC",
              octaveLine: "#E2E8F0",
              rowLine: "#F1F5F9",
              barLine: "#CBD5E1",
              selectedStroke: "#0F172A",
              marqueeFill: "rgba(15, 118, 110, 0.12)",
              marqueeStroke: "#0F766E",
              playhead: "#0F766E",
              rulerBg: "#F8FAFC",
              rulerBorder: "#E2E8F0",
              rulerTick: "#CBD5E1",
              rulerText: "#475569",
              gutterBg: "#FFFFFF",
              gutterPreview: "#CCFBF1",
              gutterBlack: "#F1F5F9",
              gutterOctText: "#0F172A",
              gutterNoteText: "#475569",
            };

        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

        // Background
        ctx.fillStyle = themeColors.bg;
        ctx.fillRect(0, 0, vw, vh);

        const effectiveBpm = bpm > 0 ? bpm : 120;
        const beatSec = 60.0 / effectiveBpm;

        const tStart = Math.max(0, scrollLeft / pxPerSec);
        const tEnd = (scrollLeft + contentW) / pxPerSec;

        const firstRow = Math.max(0, Math.floor(scrollTop / ROW_H));
        const lastRow = Math.min(
          pitchCount - 1,
          Math.ceil((scrollTop + (vh - RULER_H)) / ROW_H),
        );

        // 1. Clipped central note grid (pitch rows + beat lines + notes + marquee + playhead)
        ctx.save();
        ctx.beginPath();
        ctx.rect(GUTTER_W, RULER_H, vw - GUTTER_W, vh - RULER_H);
        ctx.clip();

        for (let rowIdx = firstRow; rowIdx <= lastRow; rowIdx += 1) {
          const p = maxPitch - rowIdx;
          const sy = RULER_H + rowIdx * ROW_H - scrollTop;
          if (!isDrum && isBlackKeyPitch(p)) {
            ctx.fillStyle = themeColors.blackRow;
            ctx.fillRect(GUTTER_W, sy, vw - GUTTER_W, ROW_H);
          }
          ctx.fillStyle = p % 12 === 0 && !isDrum ? themeColors.octaveLine : themeColors.rowLine;
          ctx.fillRect(GUTTER_W, sy + ROW_H - 1, vw - GUTTER_W, 1);
        }

        const firstBeat = Math.max(0, Math.floor(tStart / beatSec));
        const lastBeat = Math.ceil(tEnd / beatSec);
        for (let b = firstBeat; b <= lastBeat; b += 1) {
          const sx = GUTTER_W + b * beatSec * pxPerSec - scrollLeft;
          const isBarLine = b % 4 === 0;
          ctx.fillStyle = isBarLine ? themeColors.barLine : themeColors.rowLine;
          ctx.fillRect(sx, RULER_H, 1, vh - RULER_H);
        }

        const palette = TRACK_COLORS[activeTrack] ?? TRACK_COLORS.other;
        for (let i = 0; i < notes.length; i += 1) {
          const n = notes[i];
          if (n.pitch < minPitch || n.pitch > maxPitch) continue;
          if (n.end < tStart || n.start > tEnd) continue;

          const sy = RULER_H + (maxPitch - n.pitch) * ROW_H - scrollTop + 1;
          if (sy + ROW_H < RULER_H || sy > vh) continue;

          const sx = GUTTER_W + n.start * pxPerSec - scrollLeft;
          const sw = Math.max(6, (n.end - n.start) * pxPerSec);
          const sh = ROW_H - 2;
          const isSelected = selectedIndices.has(i);

          ctx.fillStyle = palette.fill;
          ctx.fillRect(sx, sy, sw, sh);
          ctx.strokeStyle = isSelected ? themeColors.selectedStroke : palette.stroke;
          ctx.lineWidth = isSelected ? 2 : 1;
          ctx.strokeRect(sx + 0.5, sy + 0.5, Math.max(2, sw - 1), sh - 1);
        }

        if (marquee) {
          const mx =
            GUTTER_W + Math.min(marquee.gx0, marquee.gx1) - scrollLeft;
          const my =
            RULER_H + Math.min(marquee.gy0, marquee.gy1) - scrollTop;
          const mw = Math.abs(marquee.gx1 - marquee.gx0);
          const mh = Math.abs(marquee.gy1 - marquee.gy0);
          ctx.fillStyle = themeColors.marqueeFill;
          ctx.fillRect(mx, my, mw, mh);
          ctx.strokeStyle = themeColors.marqueeStroke;
          ctx.lineWidth = 1;
          ctx.strokeRect(mx, my, mw, mh);
        }

        if (pos >= 0 && pos <= totalDuration + beatSec * 4) {
          const playSx = GUTTER_W + pos * pxPerSec - scrollLeft;
          if (playSx >= GUTTER_W && playSx <= vw) {
            ctx.fillStyle = themeColors.playhead;
            ctx.fillRect(playSx, RULER_H, 1.5, vh - RULER_H);
          }
        }
        ctx.restore();

        // 2. Sticky top bar ruler
        ctx.save();
        ctx.beginPath();
        ctx.rect(GUTTER_W, 0, vw - GUTTER_W, RULER_H);
        ctx.clip();
        ctx.fillStyle = themeColors.rulerBg;
        ctx.fillRect(GUTTER_W, 0, vw - GUTTER_W, RULER_H);
        ctx.fillStyle = themeColors.rulerBorder;
        ctx.fillRect(GUTTER_W, RULER_H - 1, vw - GUTTER_W, 1);

        ctx.font = '500 10px "JetBrains Mono", monospace';
        for (let b = firstBeat; b <= lastBeat; b += 1) {
          if (b % 4 !== 0) continue;
          const sx = GUTTER_W + b * beatSec * pxPerSec - scrollLeft;
          ctx.fillStyle = themeColors.rulerTick;
          ctx.fillRect(sx, 0, 1, RULER_H);
          ctx.fillStyle = themeColors.rulerText;
          ctx.fillText(String(Math.floor(b / 4) + 1), sx + 4, 16);
        }

        const playSx = GUTTER_W + pos * pxPerSec - scrollLeft;
        if (playSx >= GUTTER_W - 6 && playSx <= vw + 6) {
          ctx.fillStyle = themeColors.playhead;
          ctx.beginPath();
          ctx.moveTo(playSx - 4, RULER_H - 1);
          ctx.lineTo(playSx + 4, RULER_H - 1);
          ctx.lineTo(playSx, RULER_H - 8);
          ctx.closePath();
          ctx.fill();
        }
        ctx.restore();

        // 3. Sticky left piano keyboard gutter
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, RULER_H, GUTTER_W, vh - RULER_H);
        ctx.clip();

        ctx.fillStyle = themeColors.gutterBg;
        ctx.fillRect(0, RULER_H, GUTTER_W, vh - RULER_H);

        const nowMs = performance.now();
        const activePreviewPitch =
          previewPitchRef.current && previewPitchRef.current.until > nowMs
            ? previewPitchRef.current.pitch
            : null;

        ctx.font = '500 10px "JetBrains Mono", monospace';
        for (let rowIdx = firstRow; rowIdx <= lastRow; rowIdx += 1) {
          const p = maxPitch - rowIdx;
          const sy = RULER_H + rowIdx * ROW_H - scrollTop;

          if (activePreviewPitch === p) {
            ctx.fillStyle = themeColors.gutterPreview;
            ctx.fillRect(0, sy, GUTTER_W - 1, ROW_H);
          } else if (!isDrum && isBlackKeyPitch(p)) {
            ctx.fillStyle = themeColors.gutterBlack;
            ctx.fillRect(0, sy, GUTTER_W - 1, ROW_H);
          }

          ctx.fillStyle = themeColors.rulerBorder;
          ctx.fillRect(0, sy + ROW_H - 1, GUTTER_W - 1, 1);

          if (isDrum) {
            if (p in DRUM_LABELS) {
              ctx.fillStyle = themeColors.gutterOctText;
              ctx.fillText(DRUM_LABELS[p], 6, sy + ROW_H - 4);
            }
          } else if (
            p % 12 === 0 ||
            activePreviewPitch === p ||
            p === minPitch ||
            p === maxPitch
          ) {
            ctx.fillStyle = p % 12 === 0 ? themeColors.gutterOctText : themeColors.gutterNoteText;
            ctx.fillText(formatPitchLabel(p, false), 6, sy + ROW_H - 4);
          }
        }

        ctx.fillStyle = themeColors.rulerBorder;
        ctx.fillRect(GUTTER_W - 1, RULER_H, 1, vh - RULER_H);
        ctx.restore();

        // 4. Top-left corner block
        ctx.fillStyle = themeColors.rulerBg;
        ctx.fillRect(0, 0, GUTTER_W, RULER_H);
        ctx.fillStyle = themeColors.rulerBorder;
        ctx.fillRect(GUTTER_W - 1, 0, 1, RULER_H);
        ctx.fillRect(0, RULER_H - 1, GUTTER_W, 1);
      }

      rafId = window.requestAnimationFrame(draw);
    };

    rafId = window.requestAnimationFrame(draw);
    return () => window.cancelAnimationFrame(rafId);
  }, [
    activeTrack,
    bpm,
    isDark,
    isDrum,
    marquee,
    maxPitch,
    minPitch,
    mixerEngine,
    notes,
    pitchCount,
    pxPerSec,
    selectedIndices,
    totalDuration,
    viewport.height,
    viewport.width,
    virtualW,
  ]);

  const toScreenCoords = (event: MouseEvent<HTMLCanvasElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return {
      sx: event.clientX - rect.left,
      sy: event.clientY - rect.top,
    };
  };

  const toGridCoords = (sx: number, sy: number) => {
    const scrollEl = scrollRef.current;
    const scrollLeft = scrollEl?.scrollLeft ?? 0;
    const scrollTop = scrollEl?.scrollTop ?? 0;
    return {
      gx: sx - GUTTER_W + scrollLeft,
      gy: sy - RULER_H + scrollTop,
    };
  };

  const hitTestNote = (gx: number, gy: number): number | null => {
    for (let i = notes.length - 1; i >= 0; i -= 1) {
      const n = notes[i];
      if (n.pitch < minPitch || n.pitch > maxPitch) continue;
      const nx = n.start * pxPerSec;
      const nw = Math.max(6, (n.end - n.start) * pxPerSec);
      const ny = (maxPitch - n.pitch) * ROW_H + 1;
      const nh = ROW_H - 2;
      if (gx >= nx && gx <= nx + nw && gy >= ny && gy <= ny + nh) {
        return i;
      }
    }
    return null;
  };

  const handleMouseDown = (event: MouseEvent<HTMLCanvasElement>) => {
    const { sx, sy } = toScreenCoords(event);
    const { gx, gy } = toGridCoords(sx, sy);

    // Top bar ruler click -> seek playback
    if (sy <= RULER_H && sx >= GUTTER_W) {
      if (mixerReady) {
        onSeek(Math.max(0, gx / pxPerSec));
      }
      return;
    }

    // Left keyboard gutter click -> audition pitch via MidiSynthEngine
    if (sx < GUTTER_W && sy > RULER_H) {
      const rowIdx = Math.floor(gy / ROW_H);
      const pitch = maxPitch - rowIdx;
      if (pitch >= minPitch && pitch <= maxPitch) {
        previewPitchRef.current = { pitch, until: performance.now() + 260 };
        midiSynth.previewNote(activeTrack, pitch, 0.25, 100);
      }
      return;
    }

    if (sx < GUTTER_W || sy <= RULER_H) return;

    const hitIdx = hitTestNote(gx, gy);
    if (hitIdx !== null) {
      const hitNote = notes[hitIdx];
      previewPitchRef.current = {
        pitch: hitNote.pitch,
        until: performance.now() + 240,
      };
      midiSynth.previewNote(
        activeTrack,
        hitNote.pitch,
        Math.min(0.35, Math.max(0.14, hitNote.end - hitNote.start)),
        hitNote.velocity,
      );

      setSelectedIndices((prev) => {
        const next = new Set(event.shiftKey ? prev : []);
        if (event.shiftKey && next.has(hitIdx)) {
          next.delete(hitIdx);
        } else {
          next.add(hitIdx);
        }
        return next;
      });
      dragStartRef.current = null;
      setMarquee(null);
      return;
    }

    if (!event.shiftKey) {
      setSelectedIndices(new Set());
    }
    dragStartRef.current = { gx, gy };
    setMarquee({ gx0: gx, gy0: gy, gx1: gx, gy1: gy });
  };

  const handleMouseMove = (event: MouseEvent<HTMLCanvasElement>) => {
    if (!dragStartRef.current) return;
    const { sx, sy } = toScreenCoords(event);
    const { gx, gy } = toGridCoords(sx, sy);
    setMarquee({
      gx0: dragStartRef.current.gx,
      gy0: dragStartRef.current.gy,
      gx1: gx,
      gy1: gy,
    });
  };

  const handleMouseUp = (event: MouseEvent<HTMLCanvasElement>) => {
    if (!dragStartRef.current) return;
    const { sx, sy } = toScreenCoords(event);
    const { gx, gy } = toGridCoords(sx, sy);
    const gx0 = Math.min(dragStartRef.current.gx, gx);
    const gx1 = Math.max(dragStartRef.current.gx, gx);
    const gy0 = Math.min(dragStartRef.current.gy, gy);
    const gy1 = Math.max(dragStartRef.current.gy, gy);

    if (gx1 - gx0 > 4 || gy1 - gy0 > 4) {
      const next = new Set(event.shiftKey ? selectedIndices : []);
      notes.forEach((n, idx) => {
        if (n.pitch < minPitch || n.pitch > maxPitch) return;
        const nx0 = n.start * pxPerSec;
        const nx1 = nx0 + Math.max(6, (n.end - n.start) * pxPerSec);
        const ny0 = (maxPitch - n.pitch) * ROW_H + 1;
        const ny1 = ny0 + ROW_H - 2;
        if (nx1 >= gx0 && nx0 <= gx1 && ny1 >= gy0 && ny0 <= gy1) {
          next.add(idx);
        }
      });
      setSelectedIndices(next);
    }
    dragStartRef.current = null;
    setMarquee(null);
  };

  const handleZoomStep = (delta: number) => {
    const scrollEl = scrollRef.current;
    setPxPerSec((prev) => {
      const next = Math.max(40, Math.min(280, prev + delta));
      if (scrollEl && next !== prev) {
        const viewCenterTime =
          (scrollEl.scrollLeft + Math.max(0, viewport.width - GUTTER_W) / 2) /
          prev;
        window.requestAnimationFrame(() => {
          if (!scrollRef.current) return;
          autoScrollStampRef.current = performance.now();
          scrollRef.current.scrollLeft = Math.max(
            0,
            viewCenterTime * next -
              Math.max(0, viewport.width - GUTTER_W) / 2,
          );
          lastScrollLeftRef.current = scrollRef.current.scrollLeft;
        });
      }
      return next;
    });
  };

  return (
    <section
      className={`surface-card surface-card--fill ${compact ? "surface-card--compact" : ""}`}
      aria-label={messages.pianoRoll.sectionTitle}
      tabIndex={0}
      onKeyDown={handleKeyDown}
    >
      <div className="section-header section-header--compact">
        <div className="section-title-row">
          <h2 className="section-title">{messages.pianoRoll.sectionTitle}</h2>
          <span className="section-caption">
            {messages.pianoRoll.auditionHint}
          </span>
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
          {dirty && (
            <span className="mini-badge mono-num">
              {messages.pianoRoll.unsavedBadge}
            </span>
          )}
          <span className="meta-pill mono-num">
            {format(messages.pianoRoll.selectedCount, {
              count: selectedIndices.size,
            })}
          </span>
        </div>
      </div>

      <div
        className="track-tabs track-tabs--compact"
        role="tablist"
        aria-label={messages.pianoRoll.sectionTitle}
      >
        {availableTracks.map((tr) => (
          <button
            key={tr}
            type="button"
            role="tab"
            aria-selected={activeTrack === tr}
            className={`track-tab ${activeTrack === tr ? "track-tab--active" : ""}`}
            onClick={() => onSelectTrack(tr)}
          >
            {messages.stems[tr]} ({(draftTracks[tr] ?? []).length})
          </button>
        ))}
      </div>

      <div className="pianoroll-toolbar">
        <div className="job-actions">
          <button
            type="button"
            className="btn"
            disabled={selectedIndices.size === 0}
            onClick={handleDeleteSelected}
          >
            <Trash2 size={13} />
            {messages.pianoRoll.deleteSelected}
          </button>
          <button
            type="button"
            className="btn"
            disabled={selectedIndices.size === 0 || isDrum}
            onClick={() => handleTransposeSelected(1)}
          >
            <ArrowUp size={13} />
            {messages.pianoRoll.pitchUp}
          </button>
          <button
            type="button"
            className="btn"
            disabled={selectedIndices.size === 0 || isDrum}
            onClick={() => handleTransposeSelected(-1)}
          >
            <ArrowDown size={13} />
            {messages.pianoRoll.pitchDown}
          </button>
          {canMoveGuitar && (
            <button
              type="button"
              className="btn"
              disabled={selectedIndices.size === 0}
              onClick={handleMoveGuitarNotes}
            >
              <ArrowRightLeft size={13} />
              {activeTrack === "guitar_lead"
                ? messages.pianoRoll.moveToRhythm
                : messages.pianoRoll.moveToLead}
            </button>
          )}
          <button
            type="button"
            className="btn"
            disabled={undoStack.length === 0}
            onClick={handleUndo}
          >
            <RotateCcw size={13} />
            {messages.pianoRoll.undo}
          </button>
        </div>

        <div className="job-actions">
          <button
            type="button"
            className={`btn ${followPlayhead ? "btn--active" : ""}`}
            onClick={() => onChangeFollowPlayhead(!followPlayhead)}
          >
            <Navigation size={12} />
            {followPlayhead
              ? messages.pianoRoll.followOn
              : messages.pianoRoll.followOff}
          </button>
          <button
            type="button"
            className="btn"
            onClick={centerOnMedianPitch}
            title={messages.pianoRoll.centerPitch}
          >
            <AlignVerticalJustifyCenter size={12} />
            {messages.pianoRoll.centerPitch}
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => handleZoomStep(-24)}
          >
            -
          </button>
          <span className="section-caption mono-num">{pxPerSec}px/s</span>
          <button
            type="button"
            className="btn"
            onClick={() => handleZoomStep(24)}
          >
            +
          </button>
          <button
            type="button"
            className="btn btn--primary"
            disabled={saving || !dirty}
            onClick={handleSave}
          >
            <Save size={13} />
            {saving ? messages.pianoRoll.saving : messages.pianoRoll.saveAndSync}
          </button>
        </div>
      </div>

      {saveError && (
        <div className="alert-error" role="alert">
          <span>{saveError}</span>
        </div>
      )}

      {savedNotice && !dirty && (
        <div className="score-saved-banner">{messages.pianoRoll.savedToast}</div>
      )}

      <div className="pianoroll-stage-wrap">
        <div
          ref={scrollRef}
          className="pianoroll-viewport"
          onScroll={handleScroll}
        >
          <div
            className="pianoroll-spacer"
            style={{ width: `${virtualW}px`, height: `${virtualH}px` }}
          >
            <canvas
              ref={canvasRef}
              className="pianoroll-sticky-canvas"
              style={{
                width: `${viewport.width}px`,
                height: `${viewport.height}px`,
              }}
              onMouseDown={handleMouseDown}
              onMouseMove={handleMouseMove}
              onMouseUp={handleMouseUp}
              onMouseLeave={handleMouseUp}
            />
          </div>
        </div>

        {notes.length === 0 && (
          <div className="pianoroll-empty-overlay">
            {messages.pianoRoll.emptyTrackNotice}
          </div>
        )}
      </div>

      {!compact && (
        <div className="section-caption pianoroll-footer-hint">
          {messages.pianoRoll.shortcutsHint}
        </div>
      )}
    </section>
  );
}
