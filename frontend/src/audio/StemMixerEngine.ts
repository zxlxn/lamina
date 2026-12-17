import { resolveApiUrl } from "../desktop/runtime";
import {
  STEM_NAMES,
  type AudioTrackName,
  type GuitarSplitStemName,
  type StemName,
  type TrackMixSetting,
} from "../types/api";

const ALL_AUDIO_TRACKS: AudioTrackName[] = [
  ...STEM_NAMES,
  "guitar_1",
  "guitar_2",
];
const SPLIT_AUDIO_TRACKS: AudioTrackName[] = [
  "vocals",
  "drums",
  "bass",
  "guitar_1",
  "guitar_2",
  "piano",
  "other",
];

export class StemMixerEngine {
  private ctx: AudioContext | null = null;
  private masterGain: GainNode | null = null;
  private originalGain: GainNode | null = null;
  private originalBuffer: AudioBuffer | null = null;
  private buffers: Partial<Record<AudioTrackName, AudioBuffer>> = {};
  private gainNodes: Partial<Record<AudioTrackName, GainNode>> = {};
  private analyserNodes: Partial<Record<AudioTrackName, AnalyserNode>> = {};
  private timeBuffers: Partial<Record<AudioTrackName, Float32Array<ArrayBuffer>>> = {};
  private activeSources: AudioBufferSourceNode[] = [];

  private mode: "idle" | "original" | "stems" = "idle";
  private hasSplitGuitars = false;
  private durationSeconds = 0;
  private playing = false;
  private anchorAudioTime = 0;
  private anchorOffset = 0;
  private pausedOffset = 0;

  private latestMix: Record<AudioTrackName, TrackMixSetting> | null = null;
  private masterVolume = 1.0;
  private measuredRms = 0.18;
  private loadToken = 0;

  private ensureContext(): AudioContext {
    if (!this.ctx) {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext })
          .webkitAudioContext;
      this.ctx = new AudioCtx();
      this.masterGain = this.ctx.createGain();
      this.masterGain.gain.value = this.masterVolume;
      this.masterGain.connect(this.ctx.destination);

      this.originalGain = this.ctx.createGain();
      this.originalGain.gain.value = 1.0;
      this.originalGain.connect(this.masterGain);

      for (const stem of ALL_AUDIO_TRACKS) {
        const gain = this.ctx.createGain();
        const analyser = this.ctx.createAnalyser();
        analyser.fftSize = 256;
        gain.connect(analyser);
        analyser.connect(this.masterGain);
        this.gainNodes[stem] = gain;
        this.analyserNodes[stem] = analyser;
        this.timeBuffers[stem] = new Float32Array(
          new ArrayBuffer(analyser.fftSize * 4),
        );
      }
    }
    return this.ctx;
  }

  public async loadOriginalAudio(url: string): Promise<number> {
    const token = ++this.loadToken;
    this.stopInternal(false);
    this.pausedOffset = 0;
    this.buffers = {};
    this.originalBuffer = null;
    this.mode = "idle";
    this.durationSeconds = 0;

    const ctx = this.ensureContext();
    const response = await fetch(resolveApiUrl(url));
    if (!response.ok) {
      throw new Error(`Failed to fetch original audio: HTTP ${response.status}`);
    }
    const arrayBuf = await response.arrayBuffer();
    const audioBuf = await ctx.decodeAudioData(arrayBuf);
    if (token !== this.loadToken) {
      return 0;
    }

    this.originalBuffer = audioBuf;
    this.mode = "original";
    this.durationSeconds = audioBuf.duration;
    this.measuredRms = this.computeRmsFromBuffers([audioBuf]);
    return this.durationSeconds;
  }

  public async upgradeToStems(
    stemUrls: Record<StemName, string>,
    onProgress?: (loaded: number, total: number) => void,
    extraUrls?: Partial<Record<GuitarSplitStemName, string>> | null,
  ): Promise<number> {
    const token = this.loadToken;
    const ctx = this.ensureContext();
    const decoded: Partial<Record<AudioTrackName, AudioBuffer>> = {};
    const fetchQueue: Array<{ track: AudioTrackName; url: string }> = STEM_NAMES.map(
      (stem) => ({ track: stem, url: stemUrls[stem] }),
    );
    const hasSplitUrls = Boolean(extraUrls?.guitar_1 && extraUrls?.guitar_2);
    if (hasSplitUrls && extraUrls?.guitar_1 && extraUrls?.guitar_2) {
      fetchQueue.push({ track: "guitar_1", url: extraUrls.guitar_1 });
      fetchQueue.push({ track: "guitar_2", url: extraUrls.guitar_2 });
    }

    const totalCount = fetchQueue.length;
    let loadedCount = 0;
    let maxDur = this.durationSeconds;
    onProgress?.(0, totalCount);

    for (let i = 0; i < fetchQueue.length; i += 2) {
      const batch = fetchQueue.slice(i, i + 2);
      await Promise.all(
        batch.map(async ({ track, url }) => {
          const response = await fetch(resolveApiUrl(url));
          if (!response.ok) {
            throw new Error(
              `Failed to fetch stem '${track}': HTTP ${response.status}`,
            );
          }
          const arrayBuf = await response.arrayBuffer();
          const audioBuf = await ctx.decodeAudioData(arrayBuf);
          if (token !== this.loadToken) return;
          decoded[track] = audioBuf;
          if (audioBuf.duration > maxDur) {
            maxDur = audioBuf.duration;
          }
          loadedCount += 1;
          onProgress?.(loadedCount, totalCount);
        }),
      );
      if (token !== this.loadToken) {
        return 0;
      }
    }

    const wasPlaying = this.playing;
    const resumePos = this.getCurrentTime();

    this.stopSourcesOnly();
    this.buffers = decoded;
    this.originalBuffer = null;
    this.mode = "stems";
    this.hasSplitGuitars = Boolean(decoded.guitar_1 && decoded.guitar_2);
    this.durationSeconds = maxDur;
    const activeTrackIds = this.getActiveAudioTracks();
    const activeBufs = activeTrackIds
      .map((s) => decoded[s])
      .filter((b): b is AudioBuffer => Boolean(b));
    this.measuredRms = this.computeRmsFromBuffers(activeBufs);
    if (this.latestMix) {
      this.updateTrackMix(this.latestMix);
    }

    if (wasPlaying) {
      await this.play(resumePos);
    } else {
      this.pausedOffset = Math.min(maxDur, resumePos);
    }
    return this.durationSeconds;
  }

  public async loadStems(
    stemUrls: Record<StemName, string>,
    onProgress?: (loaded: number, total: number) => void,
    extraUrls?: Partial<Record<GuitarSplitStemName, string>> | null,
  ): Promise<number> {
    this.loadToken += 1;
    this.stopInternal(false);
    this.pausedOffset = 0;
    this.buffers = {};
    this.originalBuffer = null;
    this.mode = "idle";
    this.hasSplitGuitars = false;
    this.durationSeconds = 0;
    return this.upgradeToStems(stemUrls, onProgress, extraUrls);
  }

  private getActiveAudioTracks(): AudioTrackName[] {
    return this.hasSplitGuitars ? SPLIT_AUDIO_TRACKS : STEM_NAMES;
  }

  public getMeasuredRms(): number {
    return this.measuredRms;
  }

  private computeRmsFromBuffers(activeBuffers: AudioBuffer[]): number {
    const usable = activeBuffers.filter((b) => b && b.length > 0);
    if (usable.length === 0) return 0.18;

    const minLength = Math.min(...usable.map((b) => b.length));
    const windowSize = 1024;
    if (minLength < windowSize) return 0.18;

    const windows = 16;
    const channelData = usable.map((b) => b.getChannelData(0));
    let totalSq = 0;
    let totalSamples = 0;

    for (let w = 0; w < windows; w += 1) {
      const start = Math.floor(((w + 0.5) / windows) * (minLength - windowSize));
      for (let i = 0; i < windowSize; i += 4) {
        let sum = 0;
        for (let ch = 0; ch < channelData.length; ch += 1) {
          sum += channelData[ch][start + i];
        }
        totalSq += sum * sum;
        totalSamples += 1;
      }
    }

    if (totalSamples === 0) return 0.18;
    const rms = Math.sqrt(totalSq / totalSamples);
    return Math.max(0.06, Math.min(0.45, rms));
  }

  public isReady(): boolean {
    if (this.mode === "original") {
      return Boolean(this.originalBuffer);
    }
    if (this.mode === "stems") {
      return STEM_NAMES.every((stem) => Boolean(this.buffers[stem]));
    }
    return false;
  }

  public hasSeparatedStems(): boolean {
    return (
      this.mode === "stems" &&
      STEM_NAMES.every((stem) => Boolean(this.buffers[stem]))
    );
  }

  public getOrCreateAudioContext(): AudioContext {
    return this.ensureContext();
  }

  public setMasterVolume(volume: number): void {
    const clamped = Math.max(0, Math.min(1.5, volume));
    this.masterVolume = clamped;
    if (this.ctx && this.masterGain) {
      this.masterGain.gain.setTargetAtTime(clamped, this.ctx.currentTime, 0.02);
    }
  }

  public getDuration(): number {
    return this.durationSeconds;
  }

  public isPlaying(): boolean {
    return this.playing;
  }

  public updateTrackMix(tracks: Record<AudioTrackName, TrackMixSetting>): void {
    this.latestMix = tracks;
    if (!this.ctx) return;

    const activeTracks = this.getActiveAudioTracks();
    const anySolo = activeTracks.some((stem) => tracks[stem]?.solo);
    const now = this.ctx.currentTime;

    for (const stem of ALL_AUDIO_TRACKS) {
      const gainNode = this.gainNodes[stem];
      if (!gainNode) continue;
      if (!activeTracks.includes(stem)) {
        gainNode.gain.setTargetAtTime(0.0, now, 0.015);
        continue;
      }
      const setting = tracks[stem];
      const active =
        Boolean(setting) &&
        !setting.muted &&
        setting.volume > 0 &&
        (!anySolo || setting.solo);
      const targetGain = active ? setting.volume : 0.0;
      gainNode.gain.setTargetAtTime(targetGain, now, 0.015);
    }
  }

  public async play(fromOffset?: number): Promise<void> {
    if (!this.isReady()) return;
    const ctx = this.ensureContext();
    if (ctx.state === "suspended") {
      await ctx.resume();
    }

    let offset =
      fromOffset !== undefined ? fromOffset : this.getCurrentTime();
    if (this.durationSeconds > 0 && offset >= this.durationSeconds) {
      offset = 0;
    }

    this.stopSourcesOnly();

    const startAt = ctx.currentTime + 0.04;
    const sources: AudioBufferSourceNode[] = [];

    if (this.mode === "original" && this.originalBuffer && this.originalGain) {
      const src = ctx.createBufferSource();
      src.buffer = this.originalBuffer;
      src.connect(this.originalGain);
      src.start(startAt, Math.max(0, offset));
      sources.push(src);
    } else if (this.mode === "stems") {
      for (const stem of this.getActiveAudioTracks()) {
        const buffer = this.buffers[stem];
        const gainNode = this.gainNodes[stem];
        if (!buffer || !gainNode) continue;

        const src = ctx.createBufferSource();
        src.buffer = buffer;
        src.connect(gainNode);
        src.start(startAt, Math.max(0, offset));
        sources.push(src);
      }
    }

    if (sources.length > 0) {
      sources[0].onended = () => {
        if (!this.playing) return;
        const nowPos = this.getCurrentTime();
        if (nowPos >= this.durationSeconds - 0.05) {
          this.playing = false;
          this.pausedOffset = 0;
          this.activeSources = [];
        }
      };
    }

    this.activeSources = sources;
    this.anchorAudioTime = startAt;
    this.anchorOffset = offset;
    this.playing = true;
  }

  public pause(): void {
    if (!this.playing) return;
    this.pausedOffset = this.getCurrentTime();
    this.stopSourcesOnly();
    this.playing = false;
  }

  public async seek(seconds: number): Promise<void> {
    const clamped = Math.max(0, Math.min(this.durationSeconds, seconds));
    this.pausedOffset = clamped;
    if (this.playing) {
      await this.play(clamped);
    }
  }

  public getCurrentTime(): number {
    if (!this.playing || !this.ctx) {
      return this.pausedOffset;
    }
    const elapsed = Math.max(0, this.ctx.currentTime - this.anchorAudioTime);
    const rawPos = this.anchorOffset + elapsed;
    return Math.min(this.durationSeconds, rawPos);
  }

  public getTrackLevels(): Record<AudioTrackName, number> {
    const levels = {} as Record<AudioTrackName, number>;
    const activeTracks = this.getActiveAudioTracks();
    for (const stem of ALL_AUDIO_TRACKS) {
      if (!this.playing || this.mode !== "stems" || !activeTracks.includes(stem)) {
        levels[stem] = 0;
        continue;
      }
      const analyser = this.analyserNodes[stem];
      const buf = this.timeBuffers[stem];
      if (!analyser || !buf) {
        levels[stem] = 0;
        continue;
      }
      analyser.getFloatTimeDomainData(buf);
      let sumSq = 0;
      for (let i = 0; i < buf.length; i += 1) {
        sumSq += buf[i] * buf[i];
      }
      const rms = Math.sqrt(sumSq / buf.length);
      levels[stem] = Math.min(1, rms * 3.2);
    }
    return levels;
  }

  public dispose(): void {
    this.loadToken += 1;
    this.stopInternal(true);
    this.buffers = {};
    this.originalBuffer = null;
    this.mode = "idle";
  }

  private stopSourcesOnly(): void {
    for (const src of this.activeSources) {
      src.onended = null;
      try {
        src.stop();
      } catch {
        // Source already stopped
      }
      try {
        src.disconnect();
      } catch {
        // Already disconnected
      }
    }
    this.activeSources = [];
  }

  private stopInternal(closeCtx: boolean): void {
    this.stopSourcesOnly();
    this.playing = false;
    if (closeCtx && this.ctx) {
      void this.ctx.close();
      this.ctx = null;
      this.masterGain = null;
      this.originalGain = null;
      this.gainNodes = {};
      this.analyserNodes = {};
      this.timeBuffers = {};
    }
  }
}
