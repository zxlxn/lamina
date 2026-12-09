import { STEM_NAMES, type StemName, type TrackMixSetting } from "../types/api";

export class StemMixerEngine {
  private ctx: AudioContext | null = null;
  private masterGain: GainNode | null = null;
  private buffers: Partial<Record<StemName, AudioBuffer>> = {};
  private gainNodes: Partial<Record<StemName, GainNode>> = {};
  private analyserNodes: Partial<Record<StemName, AnalyserNode>> = {};
  private timeBuffers: Partial<Record<StemName, Float32Array<ArrayBuffer>>> = {};
  private activeSources: AudioBufferSourceNode[] = [];

  private durationSeconds = 0;
  private playing = false;
  private anchorAudioTime = 0;
  private anchorOffset = 0;
  private pausedOffset = 0;

  private loopEnabled = false;
  private loopStart: number | null = null;
  private loopEnd: number | null = null;

  private latestMix: Record<StemName, TrackMixSetting> | null = null;
  private loadToken = 0;

  private ensureContext(): AudioContext {
    if (!this.ctx) {
      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext })
          .webkitAudioContext;
      this.ctx = new AudioCtx();
      this.masterGain = this.ctx.createGain();
      this.masterGain.gain.value = 1.0;
      this.masterGain.connect(this.ctx.destination);

      for (const stem of STEM_NAMES) {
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

  public async loadStems(
    stemUrls: Record<StemName, string>,
    onProgress?: (loaded: number, total: number) => void,
  ): Promise<number> {
    const token = ++this.loadToken;
    this.stopInternal(false);
    this.pausedOffset = 0;
    this.buffers = {};
    this.durationSeconds = 0;

    const ctx = this.ensureContext();
    let loadedCount = 0;
    onProgress?.(0, STEM_NAMES.length);

    // Load in batches of 2 to keep main thread & network smooth
    for (let i = 0; i < STEM_NAMES.length; i += 2) {
      const batch = STEM_NAMES.slice(i, i + 2);
      await Promise.all(
        batch.map(async (stem) => {
          const response = await fetch(stemUrls[stem]);
          if (!response.ok) {
            throw new Error(
              `Failed to fetch stem '${stem}': HTTP ${response.status}`,
            );
          }
          const arrayBuf = await response.arrayBuffer();
          const audioBuf = await ctx.decodeAudioData(arrayBuf);
          if (token !== this.loadToken) return;
          this.buffers[stem] = audioBuf;
          if (audioBuf.duration > this.durationSeconds) {
            this.durationSeconds = audioBuf.duration;
          }
          loadedCount += 1;
          onProgress?.(loadedCount, STEM_NAMES.length);
        }),
      );
      if (token !== this.loadToken) {
        return 0;
      }
    }

    if (this.latestMix) {
      this.updateTrackMix(this.latestMix);
    }
    return this.durationSeconds;
  }

  public isReady(): boolean {
    return STEM_NAMES.every((stem) => Boolean(this.buffers[stem]));
  }

  public getDuration(): number {
    return this.durationSeconds;
  }

  public isPlaying(): boolean {
    return this.playing;
  }

  public updateTrackMix(tracks: Record<StemName, TrackMixSetting>): void {
    this.latestMix = tracks;
    if (!this.ctx) return;

    const anySolo = STEM_NAMES.some((stem) => tracks[stem].solo);
    const now = this.ctx.currentTime;

    for (const stem of STEM_NAMES) {
      const gainNode = this.gainNodes[stem];
      if (!gainNode) continue;
      const setting = tracks[stem];
      const active =
        !setting.muted && setting.volume > 0 && (!anySolo || setting.solo);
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
    if (this.isLoopValid() && this.loopStart !== null && this.loopEnd !== null) {
      if (offset < this.loopStart || offset >= this.loopEnd) {
        offset = this.loopStart;
      }
    }

    this.stopSourcesOnly();

    const startAt = ctx.currentTime + 0.04;
    const loopActive = this.isLoopValid();
    const sources: AudioBufferSourceNode[] = [];

    for (const stem of STEM_NAMES) {
      const buffer = this.buffers[stem];
      const gainNode = this.gainNodes[stem];
      if (!buffer || !gainNode) continue;

      const src = ctx.createBufferSource();
      src.buffer = buffer;
      if (loopActive && this.loopStart !== null && this.loopEnd !== null) {
        src.loop = true;
        src.loopStart = this.loopStart;
        src.loopEnd = this.loopEnd;
      }
      src.connect(gainNode);
      src.start(startAt, Math.max(0, offset));
      sources.push(src);
    }

    if (sources.length > 0 && !loopActive) {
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

  public async setLoop(
    enabled: boolean,
    startSec: number | null,
    endSec: number | null,
  ): Promise<void> {
    this.loopEnabled = enabled;
    this.loopStart = startSec;
    this.loopEnd = endSec;
    if (this.playing) {
      const current = this.getCurrentTime();
      await this.play(current);
    }
  }

  public getCurrentTime(): number {
    if (!this.playing || !this.ctx) {
      return this.pausedOffset;
    }
    const elapsed = Math.max(0, this.ctx.currentTime - this.anchorAudioTime);
    const rawPos = this.anchorOffset + elapsed;

    if (
      this.isLoopValid() &&
      this.loopStart !== null &&
      this.loopEnd !== null
    ) {
      const loopLen = this.loopEnd - this.loopStart;
      if (rawPos >= this.loopStart && loopLen > 0) {
        return this.loopStart + ((rawPos - this.loopStart) % loopLen);
      }
    }
    return Math.min(this.durationSeconds, rawPos);
  }

  public getTrackLevels(): Record<StemName, number> {
    const levels = {} as Record<StemName, number>;
    for (const stem of STEM_NAMES) {
      if (!this.playing) {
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
  }

  private isLoopValid(): boolean {
    return (
      this.loopEnabled &&
      this.loopStart !== null &&
      this.loopEnd !== null &&
      this.loopEnd > this.loopStart + 0.05
    );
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
      this.gainNodes = {};
      this.analyserNodes = {};
      this.timeBuffers = {};
    }
  }
}
