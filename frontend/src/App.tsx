import { useCallback, useEffect, useMemo, useState } from "react";
import {
  createJob,
  exportCustomMix,
  fetchEngines,
  fetchHealth,
  fetchJob,
  uploadAudioFile,
} from "./api/client";
import { StemMixerEngine } from "./audio/StemMixerEngine";
import { FloatingHeader } from "./components/FloatingHeader";
import { FloatingTransportBar } from "./components/FloatingTransportBar";
import { StemMixer } from "./components/StemMixer";
import { UploadZone } from "./components/UploadZone";
import { useI18n } from "./i18n/I18nContext";
import {
  STEM_NAMES,
  type AudioExportFormat,
  type EngineInfo,
  type JobRecord,
  type SeparationEngineId,
  type SeparationResult,
  type StemName,
  type TrackMixSetting,
  type UploadResponse,
} from "./types/api";

function createDefaultTracks(): Record<StemName, TrackMixSetting> {
  const out = {} as Record<StemName, TrackMixSetting>;
  for (const stem of STEM_NAMES) {
    out[stem] = { volume: 1.0, muted: false, solo: false };
  }
  return out;
}

function isSeparationResult(
  result: JobRecord["result"],
): result is SeparationResult {
  return Boolean(
    result &&
      typeof result === "object" &&
      "stems" in result &&
      "peaks" in result &&
      "bpm" in result,
  );
}

export function App() {
  const { messages } = useI18n();
  const mixerEngine = useMemo(() => new StemMixerEngine(), []);

  const [healthStatus, setHealthStatus] = useState<"checking" | "ok" | "error">(
    "checking",
  );
  const [healthError, setHealthError] = useState<string | null>(null);
  const [engines, setEngines] = useState<EngineInfo[]>([]);
  const [selectedEngine, setSelectedEngine] =
    useState<SeparationEngineId>("htdemucs_6s");

  const [upload, setUpload] = useState<UploadResponse | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [job, setJob] = useState<JobRecord | null>(null);
  const [jobSubmitting, setJobSubmitting] = useState(false);

  const [separation, setSeparation] = useState<SeparationResult | null>(null);
  const [tracks, setTracks] =
    useState<Record<StemName, TrackMixSetting>>(createDefaultTracks);
  const [mixerReady, setMixerReady] = useState(false);
  const [stemsLoading, setStemsLoading] = useState(false);
  const [stemsLoadProgress, setStemsLoadProgress] = useState({
    loaded: 0,
    total: 6,
  });
  const [mixerError, setMixerError] = useState<string | null>(null);
  const [exportingFormat, setExportingFormat] =
    useState<AudioExportFormat | null>(null);

  const [isPlaying, setIsPlaying] = useState(false);
  const [durationSeconds, setDurationSeconds] = useState(0);
  const [loopEnabled, setLoopEnabled] = useState(false);
  const [loopStart, setLoopStart] = useState<number | null>(null);
  const [loopEnd, setLoopEnd] = useState<number | null>(null);

  useEffect(() => {
    return () => {
      mixerEngine.dispose();
    };
  }, [mixerEngine]);

  useEffect(() => {
    let active = true;
    fetchHealth()
      .then(() => {
        if (active) {
          setHealthStatus("ok");
          setHealthError(null);
        }
      })
      .catch((err: unknown) => {
        if (active) {
          setHealthStatus("error");
          setHealthError(err instanceof Error ? err.message : String(err));
        }
      });

    fetchEngines()
      .then((list) => {
        if (active) setEngines(list);
      })
      .catch(() => {
        // Health check already surfaces backend connection status
      });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    if (!job || (job.status !== "queued" && job.status !== "running")) {
      return;
    }
    const timer = window.setInterval(() => {
      fetchJob(job.job_id)
        .then((latest) => setJob(latest))
        .catch((err: unknown) => {
          setJob((prev) =>
            prev
              ? {
                  ...prev,
                  status: "failed",
                  error: err instanceof Error ? err.message : String(err),
                }
              : prev,
          );
        });
    }, 300);
    return () => window.clearInterval(timer);
  }, [job]);

  // Load separated stems into WebAudio mixer when job succeeds
  useEffect(() => {
    if (
      !job ||
      job.status !== "succeeded" ||
      job.job_type !== "separate_stems" ||
      !isSeparationResult(job.result)
    ) {
      return;
    }

    const result = job.result;
    let cancelled = false;

    setSeparation(result);
    setMixerReady(false);
    setStemsLoading(true);
    setMixerError(null);
    setIsPlaying(false);
    setLoopEnabled(false);
    setLoopStart(null);
    setLoopEnd(null);

    mixerEngine
      .loadStems(result.stems, (loaded, total) => {
        if (!cancelled) {
          setStemsLoadProgress({ loaded, total });
        }
      })
      .then((decodedDuration) => {
        if (cancelled) return;
        setDurationSeconds(decodedDuration);
        setMixerReady(true);
        mixerEngine.updateTrackMix(tracks);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setMixerError(
          err instanceof Error ? err.message : messages.mixer.decodeError,
        );
      })
      .finally(() => {
        if (!cancelled) {
          setStemsLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
    // Intentionally load only when a separation job completes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.job_id, job?.status]);

  // Keep WebAudio GainNodes synced with faders/M/S
  useEffect(() => {
    mixerEngine.updateTrackMix(tracks);
  }, [mixerEngine, tracks]);

  // Keep React play state aligned if playback reaches natural end
  useEffect(() => {
    if (!isPlaying) return;
    const id = window.setInterval(() => {
      if (!mixerEngine.isPlaying()) {
        setIsPlaying(false);
      }
    }, 200);
    return () => window.clearInterval(id);
  }, [isPlaying, mixerEngine]);

  const handleUploadFile = async (file: File) => {
    mixerEngine.pause();
    setIsPlaying(false);
    setUploading(true);
    setUploadError(null);
    setJob(null);
    setSeparation(null);
    setMixerReady(false);
    setMixerError(null);
    setLoopEnabled(false);
    setLoopStart(null);
    setLoopEnd(null);
    setTracks(createDefaultTracks());

    try {
      const result = await uploadAudioFile(file);
      setUpload(result);
      setDurationSeconds(result.metadata.duration_seconds);
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : String(err));
    } finally {
      setUploading(false);
    }
  };

  const handleRunSeparation = async (force: boolean) => {
    if (!upload) return;
    mixerEngine.pause();
    setIsPlaying(false);
    setJobSubmitting(true);
    setUploadError(null);
    try {
      const created = await createJob({
        sha256: upload.sha256,
        job_type: "separate_stems",
        force,
        options: { engine: selectedEngine },
      });
      setJob(created);
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : String(err));
    } finally {
      setJobSubmitting(false);
    }
  };

  const handleUpdateTrack = useCallback(
    (stem: StemName, patch: Partial<TrackMixSetting>) => {
      setMixerError(null);
      setTracks((prev) => ({
        ...prev,
        [stem]: { ...prev[stem], ...patch },
      }));
    },
    [],
  );

  const handleApplyPreset = useCallback(
    (preset: "reset" | "no_vocal" | "no_guitar") => {
      setMixerError(null);
      const next = createDefaultTracks();
      if (preset === "no_vocal") {
        next.vocals.muted = true;
      } else if (preset === "no_guitar") {
        next.guitar.muted = true;
      }
      setTracks(next);
    },
    [],
  );

  const handleExportMix = async (format: AudioExportFormat) => {
    if (!upload || !separation) return;
    const anySolo = STEM_NAMES.some((s) => tracks[s].solo);
    const hasActive = STEM_NAMES.some((s) => {
      const t = tracks[s];
      return !t.muted && t.volume > 0 && (!anySolo || t.solo);
    });
    if (!hasActive) {
      setMixerError(messages.mixer.noActiveStemsError);
      return;
    }

    setExportingFormat(format);
    setMixerError(null);
    try {
      const baseName = upload.filename.replace(/\.[^/.]+$/, "");
      await exportCustomMix(
        upload.sha256,
        {
          engine: separation.engine,
          format,
          tracks,
        },
        baseName,
      );
    } catch (err: unknown) {
      setMixerError(err instanceof Error ? err.message : String(err));
    } finally {
      setExportingFormat(null);
    }
  };

  const handleTogglePlay = async () => {
    if (!mixerReady) return;
    if (mixerEngine.isPlaying()) {
      mixerEngine.pause();
      setIsPlaying(false);
    } else {
      await mixerEngine.play();
      setIsPlaying(true);
    }
  };

  const handleReturnToStart = async () => {
    if (!mixerReady) return;
    const target =
      loopEnabled && loopStart !== null ? loopStart : 0;
    await mixerEngine.seek(target);
  };

  const handleSeek = async (seconds: number) => {
    if (!mixerReady) return;
    await mixerEngine.seek(seconds);
  };

  const handleSetA = async () => {
    const pos = mixerEngine.getCurrentTime();
    let nextEnd = loopEnd;
    if (nextEnd !== null && nextEnd <= pos + 0.05) {
      nextEnd = null;
    }
    const nextEnabled = nextEnd !== null ? loopEnabled : false;
    setLoopStart(pos);
    setLoopEnd(nextEnd);
    setLoopEnabled(nextEnabled);
    await mixerEngine.setLoop(nextEnabled, pos, nextEnd);
  };

  const handleSetB = async () => {
    const pos = mixerEngine.getCurrentTime();
    const startVal = loopStart !== null && loopStart < pos - 0.05 ? loopStart : 0;
    const nextEnabled = pos > startVal + 0.05;
    setLoopStart(startVal);
    setLoopEnd(pos);
    setLoopEnabled(nextEnabled);
    await mixerEngine.setLoop(nextEnabled, startVal, pos);
  };

  const handleToggleLoop = async () => {
    if (loopStart === null || loopEnd === null || loopEnd <= loopStart) return;
    const next = !loopEnabled;
    setLoopEnabled(next);
    await mixerEngine.setLoop(next, loopStart, loopEnd);
  };

  const handleClearLoop = async () => {
    setLoopEnabled(false);
    setLoopStart(null);
    setLoopEnd(null);
    await mixerEngine.setLoop(false, null, null);
  };

  return (
    <div className="app-shell">
      <FloatingHeader
        healthStatus={healthStatus}
        healthError={healthError}
        upload={upload}
        separation={separation}
      />

      <main className="main-canvas">
        <UploadZone
          upload={upload}
          uploading={uploading}
          uploadError={uploadError}
          engines={engines}
          selectedEngine={selectedEngine}
          onSelectEngine={setSelectedEngine}
          job={job}
          jobSubmitting={jobSubmitting}
          onUploadFile={handleUploadFile}
          onRunSeparation={handleRunSeparation}
        />

        <StemMixer
          sha256={upload?.sha256 ?? null}
          engine={separation?.engine ?? selectedEngine}
          separation={separation}
          mixerReady={mixerReady}
          stemsLoading={stemsLoading}
          stemsLoadProgress={stemsLoadProgress}
          mixerError={mixerError}
          exportingFormat={exportingFormat}
          tracks={tracks}
          durationSeconds={durationSeconds}
          loopEnabled={loopEnabled}
          loopStart={loopStart}
          loopEnd={loopEnd}
          mixerEngine={mixerEngine}
          onUpdateTrack={handleUpdateTrack}
          onApplyPreset={handleApplyPreset}
          onExportMix={handleExportMix}
          onSeek={handleSeek}
        />
      </main>

      <FloatingTransportBar
        ready={mixerReady}
        isPlaying={isPlaying}
        durationSeconds={durationSeconds}
        loopEnabled={loopEnabled}
        loopStart={loopStart}
        loopEnd={loopEnd}
        mixerEngine={mixerEngine}
        onTogglePlay={handleTogglePlay}
        onReturnToStart={handleReturnToStart}
        onSeek={handleSeek}
        onSetA={handleSetA}
        onSetB={handleSetB}
        onToggleLoop={handleToggleLoop}
        onClearLoop={handleClearLoop}
      />
    </div>
  );
}

export default App;
