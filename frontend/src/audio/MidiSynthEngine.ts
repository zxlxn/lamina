import { CacheStorage, DrumMachine, Soundfont, type NoteHandle } from "smplr";
import type { StemMixerEngine } from "./StemMixerEngine";
import {
  STEM_NAMES,
  type AudioTrackName,
  type MidiTrackName,
  type NoteEventDto,
  type TrackMixSetting,
} from "../types/api";

const SPLIT_AUDIO_TRACKS: AudioTrackName[] = [
  "vocals",
  "drums",
  "bass",
  "guitar_1",
  "guitar_2",
  "piano",
  "other",
];

export type MonitorMode = "stems" | "midi" | "blend";

const LOOKAHEAD_SEC = 0.12;
const SCHEDULER_INTERVAL_MS = 25;
const MAX_CONCURRENT_PLAYBACK_HANDLES = 48;

const TRACK_SOUNDFONT_MAP: Record<Exclude<MidiTrackName, "drums">, string> = {
  guitar_lead: "electric_guitar_clean",
  guitar_rhythm: "acoustic_guitar_steel",
  guitar: "acoustic_guitar_steel",
  bass: "electric_bass_finger",
  piano: "acoustic_grand_piano",
  vocals: "electric_piano_1",
  other: "acoustic_grand_piano",
};

const TRACK_LEVEL_SCALE: Record<MidiTrackName, number> = {
  guitar_lead: 0.95,
  guitar_rhythm: 0.78,
  guitar: 0.82,
  bass: 0.92,
  piano: 0.80,
  vocals: 0.82,
  other: 0.65,
  drums: 0.84,
};

function midiToFreq(pitch: number): number {
  return 440 * Math.pow(2, (pitch - 69) / 12);
}

function mapMidiTrackToAudioTrack(
  track: MidiTrackName,
  hasSplitGuitars: boolean,
): AudioTrackName {
  if (hasSplitGuitars) {
    if (track === "guitar_lead" || track === "guitar") {
      return "guitar_1";
    }
    if (track === "guitar_rhythm") {
      return "guitar_2";
    }
    return track as AudioTrackName;
  }
  if (track === "guitar_lead" || track === "guitar_rhythm" || track === "guitar") {
    return "guitar";
  }
  return track as AudioTrackName;
}

type InstrumentEntry =
  | {
      kind: "soundfont";
      instance: ReturnType<typeof Soundfont>;
      status: "loading" | "ready" | "failed";
    }
  | {
      kind: "drums";
      instance: ReturnType<typeof DrumMachine>;
      status: "loading" | "ready" | "failed";
      groups: string[];
    };

interface ActivePlaybackEntry {
  track: MidiTrackName;
  stop: () => void;
}

/**
 * Sampled WebAudio MIDI synthesizer using `smplr` Soundfonts + DrumMachine
 * synchronized to StemMixerEngine's AudioContext clock and left-sidebar Mute/Solo/Volume.
 */
export class MidiSynthEngine {
  private compressor: DynamicsCompressorNode | null = null;
  private softLimiter: DynamicsCompressorNode | null = null;
  private synthBus: GainNode | null = null;
  private noiseBuffer: AudioBuffer | null = null;

  private instruments = new Map<string, InstrumentEntry>();
  private sharedStorage: ReturnType<typeof CacheStorage> | undefined;

  private monitorMode: MonitorMode = "stems";
  private referenceRms = 0.18;
  private blendRatio = 50;
  private tracksMap: Partial<Record<MidiTrackName, NoteEventDto[]>> = {};
  private stemMix: Record<AudioTrackName, TrackMixSetting> | null = null;
  private hasSplitGuitars = false;

  private schedulerTimer: number | null = null;
  private lastScheduledSec = 0;
  private activePlaybackHandles: ActivePlaybackEntry[] = [];

  constructor(private readonly mixerEngine: StemMixerEngine) {}

  private ensureAudioGraph(): {
    ctx: AudioContext;
    synthBus: GainNode;
  } {
    const ctx = this.mixerEngine.getOrCreateAudioContext();
    if (!this.compressor || !this.softLimiter || !this.synthBus) {
      const softLimiter = ctx.createDynamicsCompressor();
      softLimiter.threshold.value = -6;
      softLimiter.knee.value = 6;
      softLimiter.ratio.value = 12;
      softLimiter.attack.value = 0.002;
      softLimiter.release.value = 0.08;
      softLimiter.connect(ctx.destination);

      const compressor = ctx.createDynamicsCompressor();
      compressor.threshold.value = -16;
      compressor.knee.value = 12;
      compressor.ratio.value = 3;
      compressor.attack.value = 0.006;
      compressor.release.value = 0.16;
      compressor.connect(softLimiter);

      const synthBus = ctx.createGain();
      synthBus.gain.value = this.computeBusGain();
      synthBus.connect(compressor);

      this.softLimiter = softLimiter;
      this.compressor = compressor;
      this.synthBus = synthBus;
    }
    return {
      ctx,
      synthBus: this.synthBus,
    };
  }

  private getStorage() {
    if (!this.sharedStorage && typeof caches !== "undefined") {
      try {
        this.sharedStorage = CacheStorage("lamina-smplr-v1");
      } catch {
        this.sharedStorage = undefined;
      }
    }
    return this.sharedStorage;
  }

  private ensureInstrument(track: MidiTrackName): InstrumentEntry {
    const cacheKey =
      track === "drums" ? "dm:LM-2" : `sf:${TRACK_SOUNDFONT_MAP[track]}`;
    const existing = this.instruments.get(cacheKey);
    if (existing) {
      return existing;
    }

    const { ctx, synthBus } = this.ensureAudioGraph();
    const storage = this.getStorage();

    if (track === "drums") {
      const dm = DrumMachine(ctx, {
        instrument: "LM-2",
        destination: synthBus,
        volume: 105,
        ...(storage ? { storage } : {}),
      });
      const entry: InstrumentEntry = {
        kind: "drums",
        instance: dm,
        status: "loading",
        groups: [],
      };
      this.instruments.set(cacheKey, entry);

      void dm.ready
        .then(() => {
          entry.status = "ready";
          entry.groups = dm.getGroupNames();
        })
        .catch(() => {
          entry.status = "failed";
        });
      return entry;
    }

    const sfName = TRACK_SOUNDFONT_MAP[track];
    const sf = Soundfont(ctx, {
      instrument: sfName,
      destination: synthBus,
      volume: 105,
      ...(storage ? { storage } : {}),
    });
    const entry: InstrumentEntry = {
      kind: "soundfont",
      instance: sf,
      status: "loading",
    };
    this.instruments.set(cacheKey, entry);

    void sf.ready
      .then(() => {
        entry.status = "ready";
      })
      .catch(() => {
        entry.status = "failed";
      });
    return entry;
  }

  private preloadAllTrackInstruments(): void {
    if (this.monitorMode === "stems") return;
    for (const key of Object.keys(this.tracksMap)) {
      this.ensureInstrument(key as MidiTrackName);
    }
  }

  private getNoiseBuffer(ctx: AudioContext): AudioBuffer {
    if (!this.noiseBuffer) {
      const length = Math.floor(ctx.sampleRate * 0.35);
      const buffer = ctx.createBuffer(1, length, ctx.sampleRate);
      const data = buffer.getChannelData(0);
      for (let i = 0; i < length; i += 1) {
        data[i] = Math.random() * 2 - 1;
      }
      this.noiseBuffer = buffer;
    }
    return this.noiseBuffer;
  }

  private computeMakeupGain(): number {
    return Math.max(0.85, Math.min(2.4, this.referenceRms / 0.085));
  }

  private computeEqualPowerSplit(): { stemGain: number; synthScale: number } {
    const r = Math.max(0, Math.min(100, this.blendRatio)) / 100;
    return {
      stemGain: Math.min(1.0, Math.cos(r * Math.PI * 0.5) * 1.1),
      synthScale: Math.min(1.0, Math.sin(r * Math.PI * 0.5) * 1.1),
    };
  }

  private computeBusGain(): number {
    const makeup = this.computeMakeupGain();
    if (this.monitorMode === "blend") {
      return makeup * this.computeEqualPowerSplit().synthScale;
    }
    return makeup;
  }

  private applyGains(): void {
    if (this.monitorMode === "blend") {
      this.mixerEngine.setMasterVolume(this.computeEqualPowerSplit().stemGain);
    } else if (this.monitorMode === "midi") {
      this.mixerEngine.setMasterVolume(0.0);
    } else {
      this.mixerEngine.setMasterVolume(1.0);
    }

    if (this.synthBus) {
      const ctx = this.mixerEngine.getOrCreateAudioContext();
      this.synthBus.gain.setTargetAtTime(
        this.computeBusGain(),
        ctx.currentTime,
        0.02,
      );
    }
  }

  private getActiveTrackNames(): AudioTrackName[] {
    return this.hasSplitGuitars ? SPLIT_AUDIO_TRACKS : STEM_NAMES;
  }

  private getActiveStemCount(): number {
    const activeNames = this.getActiveTrackNames();
    if (!this.stemMix) return activeNames.length;
    const anySolo = activeNames.some((s) => this.stemMix![s]?.solo);
    let count = 0;
    for (const s of activeNames) {
      const st = this.stemMix[s];
      if (st && !st.muted && st.volume > 0 && (!anySolo || st.solo)) {
        count += 1;
      }
    }
    return count;
  }

  private dynamicHeadroomGain(): number {
    const activeCount = this.getActiveStemCount();
    if (this.monitorMode === "midi") {
      return activeCount <= 2 ? 0.92 : 0.72;
    }
    if (this.monitorMode === "blend") {
      return activeCount <= 2 ? 0.85 : 0.66;
    }
    return 0.0;
  }

  public setReferenceRms(rms: number): void {
    this.referenceRms = Math.max(0.06, Math.min(0.45, rms));
    this.applyGains();
  }

  public setBlendRatio(ratio: number): void {
    this.blendRatio = Math.max(0, Math.min(100, ratio));
    if (this.monitorMode === "blend") {
      this.applyGains();
    }
  }

  public setMonitorMode(mode: MonitorMode): void {
    this.monitorMode = mode;
    this.applyGains();

    if (mode === "stems") {
      this.stopPlaybackVoices();
    } else {
      this.preloadAllTrackInstruments();
      if (this.mixerEngine.isPlaying()) {
        this.lastScheduledSec = this.mixerEngine.getCurrentTime();
      }
    }
  }

  public getMonitorMode(): MonitorMode {
    return this.monitorMode;
  }

  public setNotesMap(map: Partial<Record<MidiTrackName, NoteEventDto[]>>): void {
    const next: Partial<Record<MidiTrackName, NoteEventDto[]>> = {};
    for (const [track, list] of Object.entries(map)) {
      if (!list) continue;
      next[track as MidiTrackName] = [...list].sort(
        (a, b) => a.start - b.start || a.pitch - b.pitch,
      );
    }
    this.tracksMap = next;
    this.preloadAllTrackInstruments();
  }

  public setHasSplitGuitars(split: boolean): void {
    this.hasSplitGuitars = split;
  }

  public setStemMix(tracks: Record<AudioTrackName, TrackMixSetting>): void {
    this.stemMix = tracks;
    if (this.monitorMode === "stems" || this.activePlaybackHandles.length === 0) {
      return;
    }

    // Immediately stop active notes belonging to tracks that were muted or non-soloed
    const remaining: ActivePlaybackEntry[] = [];
    for (const entry of this.activePlaybackHandles) {
      if (this.isTrackAudible(entry.track).audible) {
        remaining.push(entry);
      } else {
        entry.stop();
      }
    }
    this.activePlaybackHandles = remaining;
  }

  public notifySeek(seconds: number): void {
    this.lastScheduledSec = Math.max(0, seconds);
    this.stopPlaybackVoices();
  }

  public startSync(): void {
    this.stopSync();
    this.preloadAllTrackInstruments();
    this.lastScheduledSec = this.mixerEngine.getCurrentTime();
    this.schedulerTimer = window.setInterval(() => {
      this.tickScheduler();
    }, SCHEDULER_INTERVAL_MS);
  }

  public stopSync(): void {
    if (this.schedulerTimer !== null) {
      window.clearInterval(this.schedulerTimer);
      this.schedulerTimer = null;
    }
    this.stopPlaybackVoices();
  }

  public previewNote(
    track: MidiTrackName,
    pitch: number,
    durationSec = 0.25,
    velocity = 96,
  ): void {
    const { ctx } = this.ensureAudioGraph();
    if (ctx.state === "suspended") {
      void ctx.resume();
    }
    const startAt = ctx.currentTime + 0.005;
    const dur = Math.max(0.1, Math.min(0.45, durationSec));
    const tunedVel = this.shapeVelocity(velocity, TRACK_LEVEL_SCALE[track] * 0.85);
    this.scheduleInstrumentNote(track, pitch, startAt, dur, tunedVel, false);
  }

  private shapeVelocity(rawVel: number, scale: number): number {
    const clamped = Math.max(1, Math.min(127, rawVel));
    const curved = Math.pow(clamped / 127, 0.85) * 105 * scale;
    return Math.round(Math.max(18, Math.min(112, curved)));
  }

  private isTrackAudible(
    track: MidiTrackName,
  ): { audible: boolean; gain: number } {
    if (!this.stemMix) {
      return { audible: true, gain: 1.0 };
    }
    const stem = mapMidiTrackToAudioTrack(track, this.hasSplitGuitars);
    const activeNames = this.getActiveTrackNames();
    const anySolo = activeNames.some((s) => this.stemMix![s]?.solo);
    const setting = this.stemMix[stem];
    if (!setting) return { audible: true, gain: 1.0 };
    const audible =
      !setting.muted && setting.volume > 0 && (!anySolo || setting.solo);
    return { audible, gain: Math.min(1.3, setting.volume) };
  }

  private tickScheduler(): void {
    if (this.monitorMode === "stems" || !this.mixerEngine.isPlaying()) {
      return;
    }

    const { ctx } = this.ensureAudioGraph();
    if (ctx.state === "suspended") return;

    const pos = this.mixerEngine.getCurrentTime();
    const now = ctx.currentTime;

    let windowStart = pos;
    if (pos < this.lastScheduledSec - 0.05) {
      this.stopPlaybackVoices();
      windowStart = pos;
    } else {
      windowStart = Math.max(pos, this.lastScheduledSec);
    }

    const windowEnd = pos + LOOKAHEAD_SEC;
    if (windowEnd <= windowStart) {
      this.lastScheduledSec = windowEnd;
      return;
    }

    const headroom = this.dynamicHeadroomGain();

    for (const [trackKey, list] of Object.entries(this.tracksMap)) {
      if (!list || list.length === 0) continue;
      const track = trackKey as MidiTrackName;
      const { audible, gain: stemGain } = this.isTrackAudible(track);
      if (!audible) continue;

      const trackScale = TRACK_LEVEL_SCALE[track] * headroom * stemGain;

      for (let i = 0; i < list.length; i += 1) {
        const note = list[i];
        if (note.start < windowStart) continue;
        if (note.start >= windowEnd) break;

        const delay = Math.max(0.005, note.start - pos);
        const dur = Math.max(0.08, Math.min(2.4, note.end - note.start));
        const vel = this.shapeVelocity(note.velocity, trackScale);

        this.scheduleInstrumentNote(
          track,
          note.pitch,
          now + delay,
          dur,
          vel,
          true,
        );
      }
    }

    this.lastScheduledSec = windowEnd;
  }

  private resolveDrumSample(groups: string[], pitch: number): string {
    if (groups.length === 0) return "kick";
    const match = (re: RegExp): string | undefined =>
      groups.find((g) => re.test(g));

    if (pitch === 35 || pitch === 36) {
      return match(/kick|bd|bass/i) ?? groups[0];
    }
    if (pitch === 38 || pitch === 40) {
      return match(/snare|sd/i) ?? groups[0];
    }
    if (pitch === 42 || pitch === 44) {
      return match(/closed|ch|hihat|hh/i) ?? groups[0];
    }
    if (pitch === 46) {
      return match(/open|oh|hihat|hh/i) ?? groups[0];
    }
    if (pitch === 49 || pitch === 51 || pitch === 55 || pitch === 57 || pitch === 59) {
      return match(/crash|cym|ride|open|oh|hh/i) ?? groups[groups.length - 1];
    }
    return match(/tom|perc|clap|rim/i) ?? groups[0];
  }

  private pushPlaybackHandle(
    track: MidiTrackName,
    handle: NoteHandle | (() => void),
  ): void {
    if (this.activePlaybackHandles.length >= MAX_CONCURRENT_PLAYBACK_HANDLES) {
      const oldest = this.activePlaybackHandles.shift();
      if (oldest) oldest.stop();
    }
    const stop = () => {
      try {
        handle();
      } catch {
        // Already stopped
      }
    };
    this.activePlaybackHandles.push({ track, stop });
  }

  private scheduleInstrumentNote(
    track: MidiTrackName,
    pitch: number,
    startTime: number,
    durationSec: number,
    velocity: number,
    trackAsPlayback: boolean,
  ): void {
    const entry = this.ensureInstrument(track);

    if (entry.status === "ready") {
      if (entry.kind === "drums") {
        const sampleNote = this.resolveDrumSample(entry.groups, pitch);
        const handle = entry.instance.start({
          note: sampleNote,
          time: startTime,
          velocity,
        });
        if (trackAsPlayback) {
          this.pushPlaybackHandle(track, handle);
        }
        return;
      }

      const ampRelease = track === "bass" ? 0.18 : 0.24;
      const handle = entry.instance.start({
        note: pitch,
        time: startTime,
        duration: durationSec,
        velocity,
        ampRelease,
      });
      if (trackAsPlayback) {
        this.pushPlaybackHandle(track, handle);
      }
      return;
    }

    // Soft lowpass offline / warm-up fallback
    this.triggerSoftFallbackVoice(
      track,
      pitch,
      startTime,
      durationSec,
      velocity,
      trackAsPlayback,
    );
  }

  private triggerSoftFallbackVoice(
    track: MidiTrackName,
    pitch: number,
    startTime: number,
    durationSec: number,
    velocity: number,
    trackAsPlayback: boolean,
  ): void {
    const { ctx, synthBus } = this.ensureAudioGraph();
    const level = Math.max(0.02, Math.min(0.24, (velocity / 127) * 0.22));
    const outGain = ctx.createGain();
    outGain.connect(synthBus);

    if (track === "drums") {
      const isKick = pitch === 35 || pitch === 36;
      if (isKick) {
        const osc = ctx.createOscillator();
        osc.type = "sine";
        osc.frequency.setValueAtTime(120, startTime);
        osc.frequency.exponentialRampToValueAtTime(48, startTime + 0.08);
        outGain.gain.setValueAtTime(0.001, startTime);
        outGain.gain.linearRampToValueAtTime(level * 1.1, startTime + 0.004);
        outGain.gain.exponentialRampToValueAtTime(0.0001, startTime + 0.14);
        osc.connect(outGain);
        osc.start(startTime);
        osc.stop(startTime + 0.15);
        if (trackAsPlayback) {
          this.pushPlaybackHandle(track, () => {
            try {
              osc.stop();
            } catch {
              // ignore
            }
            outGain.disconnect();
          });
        }
        return;
      }

      const noise = ctx.createBufferSource();
      noise.buffer = this.getNoiseBuffer(ctx);
      const filter = ctx.createBiquadFilter();
      filter.type = pitch >= 42 ? "highpass" : "bandpass";
      filter.frequency.setValueAtTime(pitch >= 42 ? 5200 : 1200, startTime);
      const decay = pitch === 42 || pitch === 44 ? 0.045 : 0.11;
      outGain.gain.setValueAtTime(0.001, startTime);
      outGain.gain.linearRampToValueAtTime(level * 0.6, startTime + 0.003);
      outGain.gain.exponentialRampToValueAtTime(0.0001, startTime + decay);
      noise.connect(filter);
      filter.connect(outGain);
      noise.start(startTime);
      noise.stop(startTime + decay + 0.01);
      if (trackAsPlayback) {
        this.pushPlaybackHandle(track, () => {
          try {
            noise.stop();
          } catch {
            // ignore
          }
          outGain.disconnect();
        });
      }
      return;
    }

    const freq = midiToFreq(pitch);
    const osc1 = ctx.createOscillator();
    const osc2 = ctx.createOscillator();
    const osc2Gain = ctx.createGain();
    const filter = ctx.createBiquadFilter();

    osc1.type = "sine";
    osc1.frequency.setValueAtTime(freq, startTime);
    osc2.type = "triangle";
    osc2.frequency.setValueAtTime(freq, startTime);
    osc2Gain.gain.value = 0.25;

    filter.type = "lowpass";
    filter.frequency.setValueAtTime(track === "bass" ? 420 : 1100, startTime);
    filter.Q.value = 0.5;

    const releaseAt = startTime + durationSec;
    outGain.gain.setValueAtTime(0.0001, startTime);
    outGain.gain.linearRampToValueAtTime(level, startTime + 0.01);
    outGain.gain.exponentialRampToValueAtTime(Math.max(0.001, level * 0.45), releaseAt);
    outGain.gain.exponentialRampToValueAtTime(0.0001, releaseAt + 0.14);

    osc1.connect(filter);
    osc2.connect(osc2Gain);
    osc2Gain.connect(filter);
    filter.connect(outGain);

    osc1.start(startTime);
    osc2.start(startTime);
    osc1.stop(releaseAt + 0.15);
    osc2.stop(releaseAt + 0.15);

    if (trackAsPlayback) {
      this.pushPlaybackHandle(track, () => {
        try {
          osc1.stop();
          osc2.stop();
        } catch {
          // ignore
        }
        outGain.disconnect();
      });
    }
  }

  private stopPlaybackVoices(): void {
    const entries = this.activePlaybackHandles;
    this.activePlaybackHandles = [];
    for (const entry of entries) {
      entry.stop();
    }
  }

  public dispose(): void {
    this.stopSync();
    for (const entry of this.instruments.values()) {
      try {
        entry.instance.stop();
        entry.instance.output.disconnect();
      } catch {
        // ignore
      }
    }
    this.instruments.clear();
    this.tracksMap = {};
    this.stemMix = null;
    this.compressor = null;
    this.softLimiter = null;
    this.synthBus = null;
    this.noiseBuffer = null;
  }
}
