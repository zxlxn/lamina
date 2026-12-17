import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Music, Pause, Play, RefreshCw, Square } from "lucide-react";
import {
  cancelJob,
  createJob,
  deleteLibraryTrack,
  downloadFileFromApi,
  exportCustomMix,
  fetchEngines,
  fetchHealth,
  fetchJob,
  fetchLibrary,
  fetchMidiEngines,
  fetchMidiNotes,
  fetchSystemHardware,
  fetchTrackEnrichment,
  getBundleExportUrl,
  getOriginalAudioUrl,
  importCatalogTrack,
  importLaminaBundle,
  openLibraryTrack,
  patchSystemSettings,
  patchTrackAnalysis,
  pauseJob,
  prioritizeJob,
  resumeJob,
  uploadAudioFile,
} from "./api/client";
import { MidiSynthEngine, type MonitorMode } from "./audio/MidiSynthEngine";
import { StemMixerEngine } from "./audio/StemMixerEngine";
import { BootstrapScreen } from "./components/BootstrapScreen";
import { FloatingHeader } from "./components/FloatingHeader";
import { FloatingTransportBar } from "./components/FloatingTransportBar";
import { LibraryDrawer } from "./components/LibraryDrawer";
import { LyricsViewer } from "./components/LyricsViewer";
import { MidiPanel } from "./components/MidiPanel";
import { OpenTrackModal } from "./components/OpenTrackModal";
import { PianoRollEditor } from "./components/PianoRollEditor";
import { ScoreTabViewer } from "./components/ScoreTabViewer";
import { SettingsModal } from "./components/SettingsModal";
import { StemMixer } from "./components/StemMixer";
import { StemSidebar } from "./components/StemSidebar";
import { UpdateBanner } from "./components/UpdateBanner";
import { UploadZone } from "./components/UploadZone";
import {
  invokeGetBackendUrl,
  invokeGetBootstrapStatus,
  invokeRetryBootstrap,
  isTauriRuntime,
  listenBootstrapProgress,
  setBackendBaseUrl,
  type BootstrapProgress,
} from "./desktop/runtime";
import { useI18n } from "./i18n/I18nContext";
import { useSettings } from "./state/settingsStore";
import {
  STEM_NAMES,
  type AudioExportFormat,
  type AudioTrackName,
  type CatalogImportRequest,
  type EngineInfo,
  type JobRecord,
  type LibraryOpenResponse,
  type LibraryTrackItem,
  type MidiCleanOptions,
  type MidiEngineInfo,
  type MidiNotesPatchResponse,
  type MidiTrackName,
  type MidiTranscriptionResult,
  type NoteEventDto,
  type SeparationEngineId,
  type SeparationResult,
  type TrackAnalysisPatchRequest,
  type TrackEnrichmentResponse,
  type TrackMixSetting,
  type UploadResponse,
} from "./types/api";

type WorkspaceTab =
  | "mixer"
  | "score"
  | "pianoroll"
  | "split"
  | "lyrics"
  | "midi";

const SPLIT_AUDIO_TRACKS: AudioTrackName[] = [
  "vocals",
  "drums",
  "bass",
  "guitar_1",
  "guitar_2",
  "piano",
  "other",
];

function createDefaultTracks(): Record<AudioTrackName, TrackMixSetting> {
  const out = {} as Record<AudioTrackName, TrackMixSetting>;
  for (const stem of [...STEM_NAMES, "guitar_1", "guitar_2"] as AudioTrackName[]) {
    out[stem] = { volume: 1.0, muted: false, solo: false };
  }
  return out;
}

function createDefaultMidiOptions(
  separationEngine: SeparationEngineId,
): MidiCleanOptions {
  return {
    midi_engine: "dettato",
    separation_engine: separationEngine,
    guitar_de_distortion: true,
    sustain_merge_gap_ms: 40,
    ghost_note_cut: true,
    ghost_note_min_ms: 50,
    quantize: "1/16",
    key_snap: true,
    key_snap_guitar_bass: false,
    multi_guitar_split: true,
  };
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

function isMidiResult(
  result: JobRecord["result"],
): result is MidiTranscriptionResult {
  return Boolean(
    result &&
      typeof result === "object" &&
      "options_hash" in result &&
      "tracks" in result &&
      "multitrack_download_url" in result,
  );
}

export function App() {
  const { messages, format } = useI18n();
  const { settings, updateSettings } = useSettings();
  const settingsRef = useRef(settings);
  settingsRef.current = settings;

  const pickPreferredMidiTrack = useCallback(
    (trackList: MidiTrackName[]): MidiTrackName | null => {
      if (trackList.length === 0) return null;
      if (trackList.includes("guitar_lead")) return "guitar_lead";
      if (trackList.includes("guitar")) return "guitar";
      if (trackList.includes("guitar_rhythm")) return "guitar_rhythm";
      return trackList[0];
    },
    [],
  );
  const mixerEngine = useMemo(() => new StemMixerEngine(), []);
  const midiSynth = useMemo(
    () => new MidiSynthEngine(mixerEngine),
    [mixerEngine],
  );
  const autoMidiKeyRef = useRef<string>("");
  const sessionSeqRef = useRef(0);
  const prefetchedEnrichmentShaRef = useRef<string | null>(null);

  const [desktopReady, setDesktopReady] = useState<boolean>(
    () => !isTauriRuntime(),
  );
  const [bootstrapProgress, setBootstrapProgress] = useState<BootstrapProgress>({
    phase: "python",
    percent: 0,
    detail: "",
    log_line: null,
    backend_url: null,
    error: null,
  });
  const [bootstrapLogs, setBootstrapLogs] = useState<string[]>([]);

  const [backendOffline, setBackendOffline] = useState(false);
  const [engines, setEngines] = useState<EngineInfo[]>([]);
  const [midiEngines, setMidiEngines] = useState<MidiEngineInfo[]>([]);
  const [selectedEngine, setSelectedEngine] = useState<SeparationEngineId>(
    () => settings.separationEngine,
  );

  const [libraryItems, setLibraryItems] = useState<LibraryTrackItem[]>([]);
  const [libraryLoading, setLibraryLoading] = useState(false);
  const [libraryDrawerOpen, setLibraryDrawerOpen] = useState(false);
  const [settingsModalOpen, setSettingsModalOpen] = useState(false);
  const [importingBundle, setImportingBundle] = useState(false);
  const [bundleExporting, setBundleExporting] = useState(false);
  const [librarySyncedAtMs, setLibrarySyncedAtMs] = useState(() => Date.now());
  const [openingLibrarySha, setOpeningLibrarySha] = useState<string | null>(null);
  const [deletingLibrarySha, setDeletingLibrarySha] = useState<string | null>(null);
  const [busyLibraryJobId, setBusyLibraryJobId] = useState<string | null>(null);

  const [upload, setUpload] = useState<UploadResponse | null>(null);
  const [uploading, setUploading] = useState(false);

  useEffect(() => {
    if (!upload) {
      setSelectedEngine(settings.separationEngine);
    }
  }, [settings.separationEngine, upload]);
  const [importingTrack, setImportingTrack] =
    useState<CatalogImportRequest | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [openTrackModalOpen, setOpenTrackModalOpen] = useState(false);

  const [enrichment, setEnrichment] = useState<TrackEnrichmentResponse | null>(
    null,
  );
  const [enrichmentLoading, setEnrichmentLoading] = useState(false);

  const [job, setJob] = useState<JobRecord | null>(null);

  const [separation, setSeparation] = useState<SeparationResult | null>(null);
  const [tracks, setTracks] =
    useState<Record<AudioTrackName, TrackMixSetting>>(createDefaultTracks);
  const tracksRef = useRef(tracks);
  tracksRef.current = tracks;
  const [mixerReady, setMixerReady] = useState(false);
  const [stemsLoading, setStemsLoading] = useState(false);
  const [stemsLoadProgress, setStemsLoadProgress] = useState({
    loaded: 0,
    total: 6,
  });
  const [mixerError, setMixerError] = useState<string | null>(null);
  const [exportingFormat, setExportingFormat] =
    useState<AudioExportFormat | null>(null);

  const [midiOptions, setMidiOptions] = useState<MidiCleanOptions>(() =>
    createDefaultMidiOptions("htdemucs_6s"),
  );
  const midiOptionsRef = useRef(midiOptions);
  midiOptionsRef.current = midiOptions;

  const [midiJob, setMidiJob] = useState<JobRecord | null>(null);
  const [completedMidiJobId, setCompletedMidiJobId] = useState<string | null>(
    null,
  );
  const [midiSubmitting, setMidiSubmitting] = useState(false);
  const [midiResult, setMidiResult] =
    useState<MidiTranscriptionResult | null>(null);
  const [midiError, setMidiError] = useState<string | null>(null);

  const [activeMidiTrack, setActiveMidiTrack] =
    useState<MidiTrackName>("guitar_lead");
  const [midiNotesMap, setMidiNotesMap] = useState<
    Partial<Record<MidiTrackName, NoteEventDto[]>>
  >({});
  const [scoreVersion, setScoreVersion] = useState(0);

  const [activeTab, setActiveTab] = useState<WorkspaceTab>("mixer");
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [followPlayhead, setFollowPlayhead] = useState(true);
  const [monitorMode, setMonitorMode] = useState<MonitorMode>("stems");
  const [blendRatio, setBlendRatio] = useState(50);

  const [isPlaying, setIsPlaying] = useState(false);
  const [durationSeconds, setDurationSeconds] = useState(0);

  const [clockMs, setClockMs] = useState(() => Date.now());
  const [jobEtaSyncMs, setJobEtaSyncMs] = useState(() => Date.now());
  const [midiEtaSyncMs, setMidiEtaSyncMs] = useState(() => Date.now());

  const refreshLibrary = useCallback(async (silent = false) => {
    if (!silent) {
      setLibraryLoading(true);
    }
    try {
      const resp = await fetchLibrary();
      setLibraryItems(resp.tracks);
      setLibrarySyncedAtMs(Date.now());
    } catch {
      // ignore background library refresh failure
    } finally {
      if (!silent) {
        setLibraryLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    return () => {
      midiSynth.dispose();
      mixerEngine.dispose();
    };
  }, [midiSynth, mixerEngine]);

  useEffect(() => {
    if (!isTauriRuntime()) {
      return;
    }

    let cancelled = false;
    let unlisten: (() => void) | null = null;

    const applyProgress = (p: BootstrapProgress) => {
      if (cancelled) return;
      setBootstrapProgress(p);
      if (p.log_line) {
        const line = p.log_line;
        setBootstrapLogs((prev) => {
          const next = [...prev, line];
          return next.length > 300 ? next.slice(next.length - 300) : next;
        });
      }
      if (p.phase === "ready" && p.backend_url) {
        setBackendBaseUrl(p.backend_url);
        setDesktopReady(true);
      }
    };

    void listenBootstrapProgress(applyProgress).then((fn) => {
      if (cancelled) {
        fn();
      } else {
        unlisten = fn;
      }
    });

    void (async () => {
      try {
        const [url, status] = await Promise.all([
          invokeGetBackendUrl(),
          invokeGetBootstrapStatus(),
        ]);
        if (cancelled) return;
        if (status) {
          setBootstrapProgress(status.progress);
          setBootstrapLogs(status.logs);
        }
        const resolvedUrl = url ?? status?.progress.backend_url ?? null;
        if (resolvedUrl && (url || status?.progress.phase === "ready")) {
          setBackendBaseUrl(resolvedUrl);
          setDesktopReady(true);
        }
      } catch {
        // Fallback: rely on bootstrap:progress events
      }
    })();

    return () => {
      cancelled = true;
      unlisten?.();
    };
  }, []);

  useEffect(() => {
    if (!desktopReady) {
      return;
    }
    let active = true;
    fetchHealth()
      .then(() => {
        if (active) setBackendOffline(false);
      })
      .catch(() => {
        if (active) setBackendOffline(true);
      });

    fetchEngines()
      .then((list) => {
        if (active) setEngines(list);
      })
      .catch(() => {
        // Health check surfaces backend availability
      });

    fetchMidiEngines()
      .then((list) => {
        if (active) setMidiEngines(list);
      })
      .catch(() => {
        // Health check surfaces backend availability
      });

    fetchSystemHardware()
      .then((hw) => {
        if (!active) return;
        if (
          !settingsRef.current.separationEngineCustomized &&
          hw.default_separation_engine
        ) {
          updateSettings({ separationEngine: hw.default_separation_engine });
          setSelectedEngine(hw.default_separation_engine);
        }
      })
      .catch(() => {
        // Ignore if hardware endpoint unavailable during transient boot
      });

    void refreshLibrary();

    if (settingsRef.current.cpuThreadPreset !== "auto_75") {
      void patchSystemSettings(settingsRef.current.cpuThreadPreset).catch(() => {});
    }

    return () => {
      active = false;
    };
  }, [desktopReady, refreshLibrary, updateSettings]);

  useEffect(() => {
    setJobEtaSyncMs(Date.now());
  }, [job?.job_id, job?.updated_at, job?.eta_seconds]);

  useEffect(() => {
    setMidiEtaSyncMs(Date.now());
  }, [midiJob?.job_id, midiJob?.updated_at, midiJob?.eta_seconds]);

  const hasActiveQueueInLibrary = useMemo(
    () =>
      libraryItems.some(
        (item) =>
          item.active_job_status === "running" ||
          item.active_job_status === "queued",
      ),
    [libraryItems],
  );

  const activeLibraryJobCount = useMemo(() => {
    const activeShas = new Set<string>();
    for (const item of libraryItems) {
      if (
        item.active_job_status === "running" ||
        item.active_job_status === "queued"
      ) {
        activeShas.add(item.sha256);
      }
    }
    if (job && (job.status === "running" || job.status === "queued")) {
      activeShas.add(job.sha256);
    }
    if (
      midiJob &&
      (midiJob.status === "running" || midiJob.status === "queued")
    ) {
      activeShas.add(midiJob.sha256);
    }
    return activeShas.size;
  }, [job, libraryItems, midiJob]);

  useEffect(() => {
    const active =
      activeLibraryJobCount > 0 ||
      job?.status === "queued" ||
      job?.status === "running" ||
      midiJob?.status === "queued" ||
      midiJob?.status === "running";
    if (!active) return;
    setClockMs(Date.now());
    const id = window.setInterval(() => setClockMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [activeLibraryJobCount, job?.status, midiJob?.status]);

  // Poll Library every 1.5s while the drawer is open or any track has an active/queued job
  useEffect(() => {
    const shouldPoll =
      libraryDrawerOpen ||
      hasActiveQueueInLibrary ||
      job?.status === "queued" ||
      job?.status === "running" ||
      midiJob?.status === "queued" ||
      midiJob?.status === "running";
    if (!shouldPoll) return;
    const id = window.setInterval(() => {
      void refreshLibrary(true);
    }, 1500);
    return () => window.clearInterval(id);
  }, [
    hasActiveQueueInLibrary,
    job?.status,
    libraryDrawerOpen,
    midiJob?.status,
    refreshLibrary,
  ]);

  // Fetch official album cover & LRCLIB synced lyrics in background whenever upload changes
  useEffect(() => {
    if (!upload) {
      setEnrichment(null);
      setEnrichmentLoading(false);
      return;
    }
    if (prefetchedEnrichmentShaRef.current === upload.sha256) {
      prefetchedEnrichmentShaRef.current = null;
      setEnrichmentLoading(false);
      return;
    }

    let cancelled = false;
    setEnrichmentLoading(true);
    fetchTrackEnrichment(upload.sha256)
      .then((data) => {
        if (!cancelled) {
          setEnrichment(data);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setEnrichment(null);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setEnrichmentLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [upload]);

  // Poll stem separation job
  useEffect(() => {
    const jobId = job?.job_id;
    const jobStatus = job?.status;
    if (!jobId || (jobStatus !== "queued" && jobStatus !== "running")) {
      return;
    }
    let cancelled = false;
    let consecutiveFailures = 0;
    const poll = () => {
      fetchJob(jobId)
        .then((latest) => {
          if (cancelled) return;
          consecutiveFailures = 0;
          setJob(latest);
        })
        .catch((err: unknown) => {
          if (cancelled) return;
          consecutiveFailures += 1;
          if (consecutiveFailures >= 3) {
            setJob((prev) =>
              prev && prev.job_id === jobId
                ? {
                    ...prev,
                    status: "failed",
                    error: err instanceof Error ? err.message : String(err),
                  }
                : prev,
            );
          }
        });
    };
    const timer = window.setInterval(poll, 350);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [job?.job_id, job?.status]);

  // Poll MIDI transcription job
  useEffect(() => {
    const midiJobId = midiJob?.job_id;
    const midiJobStatus = midiJob?.status;
    if (
      !midiJobId ||
      (midiJobStatus !== "queued" && midiJobStatus !== "running")
    ) {
      return;
    }
    let cancelled = false;
    let consecutiveFailures = 0;
    const poll = () => {
      fetchJob(midiJobId)
        .then((latest) => {
          if (cancelled) return;
          consecutiveFailures = 0;
          setMidiJob(latest);
        })
        .catch((err: unknown) => {
          if (cancelled) return;
          consecutiveFailures += 1;
          if (consecutiveFailures >= 3) {
            setMidiJob((prev) =>
              prev && prev.job_id === midiJobId
                ? {
                    ...prev,
                    status: "failed",
                    error: err instanceof Error ? err.message : String(err),
                  }
                : prev,
            );
          }
        });
    };
    const timer = window.setInterval(poll, 350);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [midiJob?.job_id, midiJob?.status]);

  // Capture MIDI result and load notes.json on completion
  useEffect(() => {
    if (
      !midiJob ||
      midiJob.status !== "succeeded" ||
      midiJob.job_type !== "transcribe_midi" ||
      !isMidiResult(midiJob.result)
    ) {
      return;
    }

    const res = midiJob.result;
    const finishedJobId = midiJob.job_id;
    setMidiResult(res);
    setCompletedMidiJobId(finishedJobId);
    void refreshLibrary(true);

    const trackList = res.tracks.map((t) => t.track);
    if (trackList.length > 0 && !trackList.includes(activeMidiTrack)) {
      const preferred = pickPreferredMidiTrack(trackList);
      if (preferred) setActiveMidiTrack(preferred);
    }

    let cancelled = false;
    fetchMidiNotes(finishedJobId)
      .then((notesPayload) => {
        if (!cancelled) {
          setMidiNotesMap(notesPayload.tracks);
          setScoreVersion((v) => v + 1);
          void refreshLibrary();
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setMidiError(err instanceof Error ? err.message : String(err));
        }
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [midiJob?.job_id, midiJob?.status]);

  // When separation succeeds: upgrade audio smoothly preserving playback position, match RMS, and auto-start fast MIDI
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
    setMidiOptions((prev) => ({ ...prev, separation_engine: result.engine }));
    setStemsLoading(true);
    setMixerError(null);

    mixerEngine
      .upgradeToStems(
        result.stems,
        (loaded, total) => {
          if (!cancelled) {
            setStemsLoadProgress({ loaded, total });
          }
        },
        result.guitar_stems,
      )
      .then((decodedDuration) => {
        if (cancelled) return;
        setDurationSeconds(decodedDuration);
        setMixerReady(true);
        setIsPlaying(mixerEngine.isPlaying());
        mixerEngine.updateTrackMix(tracksRef.current);
        midiSynth.setReferenceRms(mixerEngine.getMeasuredRms());
        void refreshLibrary();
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

    // Progressive One-Shot: automatically launch MIDI & Score generation in background when enabled
    const autoKey = `${result.sha256}:${result.engine}`;
    if (settingsRef.current.autoGenerateScore && autoMidiKeyRef.current !== autoKey) {
      autoMidiKeyRef.current = autoKey;
      setMidiSubmitting(true);
      setMidiError(null);
      createJob({
        sha256: result.sha256,
        job_type: "transcribe_midi",
        force: false,
        options: {
          ...midiOptionsRef.current,
          separation_engine: result.engine,
        },
      })
        .then((created) => {
          if (cancelled) return;
          setMidiJob(created);
          if (created.status === "succeeded" && isMidiResult(created.result)) {
            setMidiResult(created.result);
          }
        })
        .catch((err: unknown) => {
          if (cancelled) return;
          setMidiError(err instanceof Error ? err.message : String(err));
        })
        .finally(() => {
          if (!cancelled) {
            setMidiSubmitting(false);
          }
        });
    }

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.job_id, job?.status]);

  const hasSplitGuitars = Boolean(
    separation?.guitar_stems?.guitar_1 && separation?.guitar_stems?.guitar_2,
  );

  // Unify left stem mixer Mute/Solo/Volume with both StemMixerEngine & MidiSynthEngine
  useEffect(() => {
    mixerEngine.updateTrackMix(tracks);
    midiSynth.setHasSplitGuitars(hasSplitGuitars);
    midiSynth.setStemMix(tracks);
  }, [hasSplitGuitars, midiSynth, mixerEngine, tracks]);

  useEffect(() => {
    midiSynth.setMonitorMode(monitorMode);
  }, [midiSynth, monitorMode]);

  useEffect(() => {
    midiSynth.setBlendRatio(blendRatio);
  }, [blendRatio, midiSynth]);

  useEffect(() => {
    midiSynth.setNotesMap(midiNotesMap);
  }, [midiNotesMap, midiSynth]);

  useEffect(() => {
    if (isPlaying) {
      midiSynth.startSync();
      const id = window.setInterval(() => {
        if (!mixerEngine.isPlaying()) {
          setIsPlaying(false);
        }
      }, 200);
      return () => {
        window.clearInterval(id);
        midiSynth.stopSync();
      };
    }
    midiSynth.stopSync();
    return undefined;
  }, [isPlaying, midiSynth, mixerEngine]);

  const startSeparationForSha = useCallback(
    async (sha256: string, engine: SeparationEngineId, force: boolean) => {
      setUploadError(null);
      setSeparation(null);
      setMidiJob(null);
      setCompletedMidiJobId(null);
      setMidiResult(null);
      setMidiError(null);
      setMidiNotesMap({});
      autoMidiKeyRef.current = "";
      setMonitorMode("stems");

      try {
        const created = await createJob({
          sha256,
          job_type: "separate_stems",
          force,
          options: { engine },
        });
        setJob(created);
        void refreshLibrary(true);
      } catch (err: unknown) {
        setUploadError(err instanceof Error ? err.message : String(err));
      }
    },
    [refreshLibrary],
  );

  const resetTrackSession = useCallback(() => {
    sessionSeqRef.current += 1;
    mixerEngine.pause();
    midiSynth.stopSync();
    setIsPlaying(false);
    setUploadError(null);
    setUpload(null);
    setEnrichment(null);
    setJob(null);
    setSeparation(null);
    setMixerReady(false);
    setMixerError(null);
    setMidiJob(null);
    setCompletedMidiJobId(null);
    setMidiResult(null);
    setMidiError(null);
    setMidiNotesMap({});
    setMidiOptions(createDefaultMidiOptions(selectedEngine));
    autoMidiKeyRef.current = "";
    setMonitorMode("stems");
    setBlendRatio(50);
    setActiveTab("mixer");
    setFollowPlayhead(true);
    setTracks(createDefaultTracks());
    return sessionSeqRef.current;
  }, [midiSynth, mixerEngine, selectedEngine]);

  const loadOriginalPreview = useCallback(
    (sha256: string, seq: number) => {
      void mixerEngine
        .loadOriginalAudio(getOriginalAudioUrl(sha256))
        .then((decodedDuration) => {
          if (sessionSeqRef.current !== seq || mixerEngine.hasSeparatedStems()) {
            return;
          }
          setDurationSeconds(decodedDuration);
          setMixerReady(true);
          midiSynth.setReferenceRms(mixerEngine.getMeasuredRms());
        })
        .catch((err: unknown) => {
          if (sessionSeqRef.current !== seq) return;
          setMixerError(
            err instanceof Error ? err.message : messages.mixer.decodeError,
          );
        });
    },
    [messages.mixer.decodeError, midiSynth, mixerEngine],
  );

  const applyOpenedTrack = useCallback(
    async (opened: LibraryOpenResponse, seq: number) => {
      if (sessionSeqRef.current !== seq) return;

      if (opened.enrichment) {
        prefetchedEnrichmentShaRef.current = opened.upload.sha256;
        setEnrichment(opened.enrichment);
      }
      setUpload(opened.upload);
      setDurationSeconds(opened.upload.metadata.duration_seconds);

      if (opened.separation) {
        const sep = opened.separation;
        setSeparation(sep);
        setSelectedEngine(sep.engine);
        setMidiOptions((prev) => ({
          ...prev,
          separation_engine: sep.engine,
        }));
        setStemsLoading(true);
        setMixerError(null);

        mixerEngine
          .loadStems(
            sep.stems,
            (loaded, total) => {
              if (sessionSeqRef.current === seq) {
                setStemsLoadProgress({ loaded, total });
              }
            },
            sep.guitar_stems,
          )
          .then((decodedDuration) => {
            if (sessionSeqRef.current !== seq) return;
            setDurationSeconds(decodedDuration);
            setMixerReady(true);
            mixerEngine.updateTrackMix(tracksRef.current);
            midiSynth.setReferenceRms(mixerEngine.getMeasuredRms());
          })
          .catch((err: unknown) => {
            if (sessionSeqRef.current !== seq) return;
            setMixerError(
              err instanceof Error ? err.message : messages.mixer.decodeError,
            );
          })
          .finally(() => {
            if (sessionSeqRef.current === seq) {
              setStemsLoading(false);
            }
          });

        if (opened.midi_result && opened.midi_job_id) {
          autoMidiKeyRef.current = `${opened.upload.sha256}:${sep.engine}`;
          setMidiResult(opened.midi_result);
          setCompletedMidiJobId(opened.midi_job_id);
          const trackList = opened.midi_result.tracks.map((t) => t.track);
          const preferred = pickPreferredMidiTrack(trackList);
          if (preferred) {
            setActiveMidiTrack(preferred);
          }
          fetchMidiNotes(opened.midi_job_id)
            .then((notesPayload) => {
              if (sessionSeqRef.current !== seq) return;
              setMidiNotesMap(notesPayload.tracks);
              setScoreVersion((v) => v + 1);
            })
            .catch((err: unknown) => {
              if (sessionSeqRef.current !== seq) return;
              setMidiError(err instanceof Error ? err.message : String(err));
            });
        } else if (opened.active_midi_job) {
          autoMidiKeyRef.current = `${opened.upload.sha256}:${sep.engine}`;
          setMidiJob(opened.active_midi_job);
        } else if (settingsRef.current.autoGenerateScore) {
          // Stems ready, generate Dettato HD MIDI automatically in background
          autoMidiKeyRef.current = `${opened.upload.sha256}:${sep.engine}`;
          const opts = createDefaultMidiOptions(sep.engine);
          setMidiOptions(opts);
          setMidiSubmitting(true);
          setMidiError(null);
          createJob({
            sha256: opened.upload.sha256,
            job_type: "transcribe_midi",
            force: false,
            options: { ...opts },
          })
            .then((created) => {
              if (sessionSeqRef.current !== seq) return;
              setMidiJob(created);
              if (created.status === "succeeded" && isMidiResult(created.result)) {
                setMidiResult(created.result);
              }
              void refreshLibrary(true);
            })
            .catch((err: unknown) => {
              if (sessionSeqRef.current !== seq) return;
              setMidiError(err instanceof Error ? err.message : String(err));
            })
            .finally(() => {
              if (sessionSeqRef.current === seq) {
                setMidiSubmitting(false);
              }
            });
        }
      } else {
        loadOriginalPreview(opened.upload.sha256, seq);
        if (opened.active_separation_job) {
          setJob(opened.active_separation_job);
        } else {
          await startSeparationForSha(opened.upload.sha256, selectedEngine, false);
        }
      }
    },
    [
      loadOriginalPreview,
      messages.mixer.decodeError,
      midiSynth,
      mixerEngine,
      pickPreferredMidiTrack,
      refreshLibrary,
      selectedEngine,
      startSeparationForSha,
    ],
  );

  const handleImportBundle = async (file: File) => {
    const seq = resetTrackSession();
    setLibraryDrawerOpen(false);
    setImportingBundle(true);
    setUploadError(null);
    try {
      const imported = await importLaminaBundle(file);
      if (sessionSeqRef.current !== seq) return;
      await applyOpenedTrack(imported.open_result, seq);
      void refreshLibrary(true);
    } catch (err: unknown) {
      setUploadError(
        err instanceof Error ? err.message : messages.bundle.importFailed,
      );
    } finally {
      setImportingBundle(false);
    }
  };

  const handleExportBundle = async (
    targetSha?: string,
    titleHint?: string,
    artistHint?: string | null,
  ) => {
    const sha = targetSha ?? upload?.sha256;
    if (!sha) return;
    const quality = settingsRef.current.defaultBundleQuality;
    const cleanTitle = (
      titleHint ??
      enrichment?.title ??
      upload?.filename.replace(/\.[^/.]+$/, "") ??
      sha.slice(0, 12)
    ).trim();
    const cleanArtist = (artistHint ?? enrichment?.artist ?? "").trim();
    const fallbackName = cleanArtist
      ? `${cleanArtist} - ${cleanTitle}.lamina`
      : `${cleanTitle}.lamina`;

    setBundleExporting(true);
    setUploadError(null);
    try {
      await downloadFileFromApi(getBundleExportUrl(sha, quality), fallbackName);
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : String(err));
    } finally {
      setBundleExporting(false);
    }
  };

  const handleUploadFile = async (file: File) => {
    if (file.name.toLowerCase().endsWith(".lamina")) {
      await handleImportBundle(file);
      return;
    }
    const seq = resetTrackSession();
    setUploading(true);
    try {
      const result = await uploadAudioFile(file);
      setUpload(result);
      setDurationSeconds(result.metadata.duration_seconds);
      setUploading(false);
      loadOriginalPreview(result.sha256, seq);
      await startSeparationForSha(result.sha256, selectedEngine, false);
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : String(err));
      setUploading(false);
    }
  };

  const handleImportCatalogTrack = async (req: CatalogImportRequest) => {
    const seq = resetTrackSession();
    setImportingTrack(req);
    try {
      const result = await importCatalogTrack(req);
      setUpload(result);
      setDurationSeconds(result.metadata.duration_seconds);
      setImportingTrack(null);
      loadOriginalPreview(result.sha256, seq);
      await startSeparationForSha(result.sha256, selectedEngine, false);
    } catch (err: unknown) {
      setUploadError(
        err instanceof Error ? err.message : messages.catalog.importFailed,
      );
      setImportingTrack(null);
    }
  };

  const handleOpenLibraryTrack = async (sha256: string) => {
    const seq = resetTrackSession();
    setLibraryDrawerOpen(false);
    setOpeningLibrarySha(sha256);
    try {
      const opened = await openLibraryTrack(sha256);
      await applyOpenedTrack(opened, seq);
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : String(err));
    } finally {
      setOpeningLibrarySha(null);
    }
  };

  const handleDeleteLibraryTrack = async (sha256: string) => {
    setDeletingLibrarySha(sha256);
    try {
      await deleteLibraryTrack(sha256);
      setLibraryItems((prev) => prev.filter((item) => item.sha256 !== sha256));
      if (upload?.sha256 === sha256) {
        resetTrackSession();
      }
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : String(err));
    } finally {
      setDeletingLibrarySha(null);
    }
  };

  const handleCancelLibraryJob = async (jobId: string) => {
    setBusyLibraryJobId(jobId);
    try {
      const updated = await cancelJob(jobId);
      setJob((prev) => (prev && prev.job_id === jobId ? updated : prev));
      setMidiJob((prev) => {
        if (prev && prev.job_id === jobId) {
          setMidiSubmitting(false);
          return updated;
        }
        return prev;
      });
      await refreshLibrary(true);
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLibraryJobId(null);
    }
  };

  const handlePauseJob = async (jobId: string) => {
    setBusyLibraryJobId(jobId);
    try {
      const updated = await pauseJob(jobId);
      setJob((prev) => (prev && prev.job_id === jobId ? updated : prev));
      setMidiJob((prev) => (prev && prev.job_id === jobId ? updated : prev));
      await refreshLibrary(true);
    } catch (err: unknown) {
      setMidiError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLibraryJobId(null);
    }
  };

  const handleResumeJob = async (jobId: string) => {
    setBusyLibraryJobId(jobId);
    setMidiError(null);
    try {
      const updated = await resumeJob(jobId);
      setJob((prev) => (prev && prev.job_id === jobId ? updated : prev));
      setMidiJob((prev) => (prev && prev.job_id === jobId ? updated : prev));
      await refreshLibrary(true);
    } catch (err: unknown) {
      setMidiError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLibraryJobId(null);
    }
  };

  const handleUpdateAnalysis = async (payload: TrackAnalysisPatchRequest) => {
    if (!upload) return;
    const resp = await patchTrackAnalysis(upload.sha256, payload);
    setSeparation((prev) =>
      prev
        ? {
            ...prev,
            bpm: resp.bpm,
            key_tonic: resp.key_tonic,
            key_mode: resp.key_mode,
            key_label: resp.key_label,
          }
        : prev,
    );
    if (resp.midi_requantized) {
      setMidiResult((prev) =>
        prev
          ? {
              ...prev,
              bpm: resp.bpm,
              key_tonic: resp.key_tonic,
              key_mode: resp.key_mode,
              key_label: resp.key_label,
            }
          : prev,
      );
      if (completedMidiJobId) {
        try {
          const notesPayload = await fetchMidiNotes(completedMidiJobId);
          setMidiNotesMap(notesPayload.tracks);
        } catch {
          // Score viewer refresh below will still pull updated bars
        }
      }
      setScoreVersion((v) => v + 1);
    }
    await refreshLibrary(true);
  };

  const handlePrioritizeLibraryJob = async (jobId: string) => {
    setBusyLibraryJobId(jobId);
    try {
      const updated = await prioritizeJob(jobId);
      setJob((prev) => (prev && prev.job_id === jobId ? updated : prev));
      setMidiJob((prev) => (prev && prev.job_id === jobId ? updated : prev));
      await refreshLibrary(true);
    } catch (err: unknown) {
      setUploadError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLibraryJobId(null);
    }
  };

  const handleRunMidi = async (force: boolean) => {
    if (!upload || !separation) return;
    setMidiSubmitting(true);
    setMidiError(null);
    try {
      const created = await createJob({
        sha256: upload.sha256,
        job_type: "transcribe_midi",
        force,
        options: {
          ...midiOptions,
          separation_engine: separation.engine,
        },
      });
      setMidiJob(created);
      if (created.status === "succeeded" && isMidiResult(created.result)) {
        setMidiResult(created.result);
      }
      void refreshLibrary(true);
    } catch (err: unknown) {
      setMidiError(err instanceof Error ? err.message : String(err));
    } finally {
      setMidiSubmitting(false);
    }
  };

  const handleUpgradeMidiHd = async () => {
    if (!upload || !separation) return;
    const nextOptions: MidiCleanOptions = {
      ...midiOptions,
      midi_engine: "dettato",
      separation_engine: separation.engine,
    };
    setMidiOptions(nextOptions);
    setMidiSubmitting(true);
    setMidiError(null);
    try {
      const created = await createJob({
        sha256: upload.sha256,
        job_type: "transcribe_midi",
        force: false,
        options: { ...nextOptions },
      });
      setMidiJob(created);
      if (created.status === "succeeded" && isMidiResult(created.result)) {
        setMidiResult(created.result);
      }
      void refreshLibrary(true);
    } catch (err: unknown) {
      setMidiError(err instanceof Error ? err.message : String(err));
    } finally {
      setMidiSubmitting(false);
    }
  };

  const handleDraftChange = useCallback(
    (draft: Partial<Record<MidiTrackName, NoteEventDto[]>>) => {
      midiSynth.setNotesMap(draft);
    },
    [midiSynth],
  );

  const handleNotesSaved = useCallback(
    (
      nextTracks: Partial<Record<MidiTrackName, NoteEventDto[]>>,
      patchResp: MidiNotesPatchResponse,
    ) => {
      setMidiNotesMap(nextTracks);
      midiSynth.setNotesMap(nextTracks);
      setMidiResult((prev) =>
        prev ? { ...prev, tracks: patchResp.tracks } : prev,
      );
      setScoreVersion((v) => v + 1);
    },
    [midiSynth],
  );

  const handleSelectSeparationQuality = useCallback(
    (engine: SeparationEngineId) => {
      setSelectedEngine(engine);
      updateSettings({
        separationEngine: engine,
        separationEngineCustomized: true,
      });
    },
    [updateSettings],
  );

  const handleUpdateTrack = useCallback(
    (stem: AudioTrackName, patch: Partial<TrackMixSetting>) => {
      setMixerError(null);
      setTracks((prev) => ({
        ...prev,
        [stem]: { ...prev[stem], ...patch },
      }));
    },
    [],
  );

  const handleExportMix = async (format: AudioExportFormat) => {
    if (!upload || !separation) return;
    const activeNames = hasSplitGuitars ? SPLIT_AUDIO_TRACKS : STEM_NAMES;
    const anySolo = activeNames.some((s) => tracks[s].solo);
    const hasActive = activeNames.some((s) => {
      const t = tracks[s];
      return !t.muted && t.volume > 0 && (!anySolo || t.solo);
    });
    if (!hasActive) {
      setMixerError(messages.mixer.noActiveStemsError);
      return;
    }

    const exportTracks = {} as Partial<Record<AudioTrackName, TrackMixSetting>>;
    for (const s of activeNames) {
      exportTracks[s] = tracks[s];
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
          tracks: exportTracks as Record<AudioTrackName, TrackMixSetting>,
        },
        baseName,
      );
    } catch (err: unknown) {
      setMixerError(err instanceof Error ? err.message : String(err));
    } finally {
      setExportingFormat(null);
    }
  };

  const handleTogglePlay = useCallback(async () => {
    if (!mixerReady) return;
    if (mixerEngine.isPlaying()) {
      mixerEngine.pause();
      setIsPlaying(false);
    } else {
      setFollowPlayhead(true);
      await mixerEngine.play();
      setIsPlaying(true);
    }
  }, [mixerEngine, mixerReady]);

  const handleReturnToStart = async () => {
    if (!mixerReady) return;
    midiSynth.notifySeek(0);
    await mixerEngine.seek(0);
  };

  const handleSeek = useCallback(
    async (seconds: number) => {
      if (!mixerReady) return;
      midiSynth.notifySeek(seconds);
      await mixerEngine.seek(seconds);
    },
    [midiSynth, mixerEngine, mixerReady],
  );

  // Global DAW shortcuts: Space (Play/Pause), F (Follow toggle), 1-6 (Stem Solo toggle)
  useEffect(() => {
    const onGlobalKeyDown = (event: globalThis.KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target) {
        const tag = target.tagName;
        if (
          tag === "INPUT" ||
          tag === "TEXTAREA" ||
          tag === "SELECT" ||
          target.isContentEditable
        ) {
          return;
        }
      }

      if (event.metaKey || event.ctrlKey || event.altKey) {
        return;
      }

      if (event.code === "Space" && upload !== null && mixerReady) {
        event.preventDefault();
        void handleTogglePlay();
        return;
      }

      if (event.code === "KeyF" && !event.shiftKey && upload !== null) {
        event.preventDefault();
        setFollowPlayhead((prev) => !prev);
        return;
      }

      if (separation !== null && !event.shiftKey) {
        const digitMatch = /^Digit([1-6])$/.exec(event.code);
        if (digitMatch) {
          event.preventDefault();
          const stemIdx = Number(digitMatch[1]) - 1;
          const stem = STEM_NAMES[stemIdx];
          if (stem) {
            setTracks((prev) => ({
              ...prev,
              [stem]: { ...prev[stem], solo: !prev[stem].solo },
            }));
          }
        }
      }
    };

    window.addEventListener("keydown", onGlobalKeyDown, { capture: true });
    return () =>
      window.removeEventListener("keydown", onGlobalKeyDown, { capture: true });
  }, [handleTogglePlay, mixerReady, separation, upload]);

  const availableMidiTracks = useMemo(
    () => (midiResult ? midiResult.tracks.map((t) => t.track) : []),
    [midiResult],
  );

  const formatEtaText = useCallback(
    (targetJob: JobRecord | null, syncedAtMs: number): string | null => {
      if (
        !targetJob ||
        (targetJob.status !== "queued" && targetJob.status !== "running")
      ) {
        return null;
      }
      const eta = targetJob.eta_seconds;
      if (
        eta === null ||
        eta === undefined ||
        !Number.isFinite(eta) ||
        eta <= 0
      ) {
        return null;
      }
      const driftSec = Math.max(0, (clockMs - syncedAtMs) / 1000);
      const rounded = Math.max(1, Math.round(eta - driftSec));
      if (rounded < 60) {
        return format(messages.workspace.etaSeconds, { sec: rounded });
      }
      const mins = Math.floor(rounded / 60);
      const secs = rounded % 60;
      return format(messages.workspace.etaMinutesSeconds, {
        min: mins,
        sec: secs,
      });
    },
    [
      clockMs,
      format,
      messages.workspace.etaMinutesSeconds,
      messages.workspace.etaSeconds,
    ],
  );

  const isStudioMode = upload !== null;
  const isMidiRunning =
    midiSubmitting ||
    midiJob?.status === "queued" ||
    midiJob?.status === "running";
  const separationEtaText = formatEtaText(job, jobEtaSyncMs);
  const separationError =
    job?.status === "failed"
      ? job.error || messages.upload.jobFailedFallback
      : uploadError;
  const midiEtaText = formatEtaText(midiJob, midiEtaSyncMs);
  const isHdMidi = midiResult?.midi_engine === "dettato";
  const upgradingHd = isMidiRunning && midiOptions.midi_engine === "dettato";

  const sidebarTrackTitle =
    enrichment?.title ||
    (upload ? upload.filename.replace(/\.[^/.]+$/, "") : undefined);

  const workspaceTabs: Array<{ id: WorkspaceTab; label: string }> = [
    { id: "mixer", label: messages.workspace.tabMixer },
    { id: "score", label: messages.workspace.tabScore },
    { id: "pianoroll", label: messages.workspace.tabPianoRoll },
    { id: "split", label: messages.workspace.tabSplit },
    { id: "lyrics", label: messages.lyrics.tabLabel },
    { id: "midi", label: messages.workspace.tabMidi },
  ];

  const renderMidiPreparingState = () => {
    const activePrepJob = midiJob ?? (separation === null ? job : null);
    const activePrepEta = midiJob ? midiEtaText : separationEtaText;
    const showRunningBar =
      (activePrepJob &&
        activePrepJob.status !== "failed" &&
        activePrepJob.status !== "paused") ||
      midiSubmitting;
    const isCancelled =
      midiJob?.status === "failed" && midiJob.stage === "cancelled";
    const canGenerateNow =
      !showRunningBar &&
      midiJob?.status !== "paused" &&
      !isCancelled &&
      midiJob?.status !== "failed" &&
      separation !== null;
    const displayPct = Math.round(activePrepJob?.progress ?? 0);
    const displayStage = activePrepJob
      ? (messages.stages as Record<string, string>)[activePrepJob.stage] ??
        activePrepJob.stage
      : messages.stages.queued;

    return (
      <div className="surface-card surface-card--fill midi-empty-state">
        <div className="midi-empty-inner">
          <div className="dropzone-icon">
            <Music size={18} strokeWidth={1.5} />
          </div>
          <h3 className="midi-empty-title">
            {isCancelled
              ? messages.midi.cancelledTitle
              : canGenerateNow
                ? messages.midi.notStartedTitle
                : messages.workspace.midiPreparingTitle}
          </h3>
          <p className="midi-empty-hint">
            {messages.workspace.midiPreparingHint}
          </p>

          {midiJob?.status === "paused" && (
            <div className="job-panel midi-empty-progress midi-paused-panel">
              <div className="midi-job-head-row">
                <span className="section-title" style={{ fontSize: "13px" }}>
                  {messages.midi.pausedTitle}
                </span>
                <div className="midi-job-actions-inline">
                  <button
                    type="button"
                    className="btn btn--primary btn--compact"
                    disabled={busyLibraryJobId === midiJob.job_id}
                    onClick={() => void handleResumeJob(midiJob.job_id)}
                  >
                    <Play size={12} strokeWidth={1.5} />
                    {messages.midi.resumeBtn}
                  </button>
                  <button
                    type="button"
                    className="btn btn--compact btn--danger-subtle"
                    disabled={busyLibraryJobId === midiJob.job_id}
                    onClick={() => void handleCancelLibraryJob(midiJob.job_id)}
                  >
                    <Square size={10} strokeWidth={1.75} />
                    {messages.midi.cancelBtn}
                  </button>
                </div>
              </div>
              <div className="progress-track">
                <div
                  className="progress-fill"
                  style={{
                    width: `${Math.min(100, Math.max(4, midiJob.progress))}%`,
                  }}
                />
              </div>
              <div className="landing-progress-foot">
                <span>
                  {(messages.stages as Record<string, string>)[midiJob.stage] ??
                    midiJob.stage}
                </span>
                <span className="mono-num">{Math.round(midiJob.progress)}%</span>
              </div>
            </div>
          )}

          {showRunningBar && (
            <div className="job-panel midi-empty-progress">
              <div className="progress-track">
                <div
                  className="progress-fill"
                  style={{
                    width: `${Math.min(100, Math.max(4, displayPct))}%`,
                  }}
                />
              </div>
              <div className="landing-progress-foot">
                <span>{displayStage}</span>
                <div className="midi-empty-eta-actions">
                  <span className="mono-num">
                    {activePrepEta ? `${activePrepEta} · ` : ""}
                    {displayPct}%
                  </span>
                  {midiJob &&
                    (midiJob.status === "running" ||
                      midiJob.status === "queued") && (
                      <>
                        <button
                          type="button"
                          className="btn btn--compact"
                          disabled={busyLibraryJobId === midiJob.job_id}
                          onClick={() => void handlePauseJob(midiJob.job_id)}
                        >
                          <Pause size={11} strokeWidth={1.5} />
                          {messages.midi.pauseBtn}
                        </button>
                        <button
                          type="button"
                          className="btn btn--compact btn--danger-subtle"
                          disabled={busyLibraryJobId === midiJob.job_id}
                          onClick={() => void handleCancelLibraryJob(midiJob.job_id)}
                        >
                          <Square size={10} strokeWidth={1.75} />
                          {messages.midi.cancelBtn}
                        </button>
                      </>
                    )}
                </div>
              </div>
            </div>
          )}

          {isCancelled && (
            <div className="midi-job-actions-inline">
              <button
                type="button"
                className="btn btn--primary"
                disabled={isMidiRunning || separation === null}
                onClick={() => void handleRunMidi(true)}
              >
                <RefreshCw size={13} strokeWidth={1.5} />
                {messages.workspace.retryMidiCta}
              </button>
            </div>
          )}

          {canGenerateNow && (
            <div className="midi-job-actions-inline">
              <button
                type="button"
                className="btn btn--primary"
                disabled={isMidiRunning}
                onClick={() => void handleRunMidi(false)}
              >
                <Play size={13} strokeWidth={1.5} />
                {messages.midi.startGenerateBtn}
              </button>
            </div>
          )}

          {midiJob?.status === "failed" && midiJob.stage !== "cancelled" && (
            <div
              className="alert-error"
              role="alert"
              style={{ width: "100%", textAlign: "left" }}
            >
              <strong>{midiJob.error || messages.midi.jobFailedFallback}</strong>
              <div style={{ marginTop: "6px" }}>
                <button
                  type="button"
                  className="btn"
                  disabled={isMidiRunning}
                  onClick={() => handleRunMidi(true)}
                >
                  <RefreshCw size={13} strokeWidth={1.5} />
                  {messages.workspace.retryMidiCta}
                </button>
              </div>
            </div>
          )}

          {midiError && (
            <div className="alert-error" role="alert">
              <span>{midiError}</span>
            </div>
          )}
        </div>
      </div>
    );
  };

  const handleRetryBootstrap = useCallback(() => {
    setBootstrapLogs([]);
    setBootstrapProgress({
      phase: "python",
      percent: 0,
      detail: "",
      log_line: null,
      backend_url: null,
      error: null,
    });
    void invokeRetryBootstrap();
  }, []);

  if (!desktopReady) {
    return (
      <BootstrapScreen
        progress={bootstrapProgress}
        logs={bootstrapLogs}
        onRetry={handleRetryBootstrap}
      />
    );
  }

  return (
    <div
      className={
        isStudioMode
          ? "app-shell app-shell--studio"
          : "app-shell app-shell--landing"
      }
    >
      <UpdateBanner />

      <FloatingHeader
        upload={upload}
        separation={separation}
        enrichment={enrichment}
        onOpenNewSong={upload ? () => setOpenTrackModalOpen(true) : undefined}
        onOpenLibrary={() => {
          setLibraryDrawerOpen(true);
          void refreshLibrary(true);
        }}
        onOpenSettings={() => setSettingsModalOpen(true)}
        onExportBundle={
          upload && separation ? () => void handleExportBundle() : undefined
        }
        canExportBundle={Boolean(
          upload && separation && midiResult && !isMidiRunning,
        )}
        bundleExporting={bundleExporting}
        onUpdateAnalysis={handleUpdateAnalysis}
        libraryCount={libraryItems.length}
        activeJobCount={activeLibraryJobCount}
        libraryOpen={libraryDrawerOpen}
        studioMode={isStudioMode}
      />

      <SettingsModal
        open={settingsModalOpen}
        onClose={() => setSettingsModalOpen(false)}
        activeSha={upload?.sha256 ?? null}
        onCacheCleared={() => void refreshLibrary(true)}
      />

      <LibraryDrawer
        open={libraryDrawerOpen}
        onClose={() => setLibraryDrawerOpen(false)}
        items={libraryItems}
        loading={libraryLoading}
        activeSha={upload?.sha256 ?? null}
        openingSha={openingLibrarySha}
        deletingSha={deletingLibrarySha}
        busyJobId={busyLibraryJobId}
        activeJobCount={activeLibraryJobCount}
        clockMs={clockMs}
        syncedAtMs={librarySyncedAtMs}
        onOpenTrack={handleOpenLibraryTrack}
        onDeleteTrack={handleDeleteLibraryTrack}
        onPrioritizeJob={handlePrioritizeLibraryJob}
        onPauseJob={handlePauseJob}
        onResumeJob={handleResumeJob}
        onCancelJob={handleCancelLibraryJob}
        importingBundle={importingBundle}
        onImportBundle={(file) => void handleImportBundle(file)}
        onExportBundle={(sha, title, artist) =>
          void handleExportBundle(sha, title, artist)
        }
      />

      <OpenTrackModal
        open={openTrackModalOpen}
        onClose={() => setOpenTrackModalOpen(false)}
        separationEngine={selectedEngine}
        onChangeSeparationEngine={handleSelectSeparationQuality}
        onUploadFile={handleUploadFile}
        onImportTrack={handleImportCatalogTrack}
      />

      {!isStudioMode ? (
        <main className="landing-canvas">
          <UploadZone
            upload={upload}
            uploading={uploading || importingBundle}
            importing={importingTrack}
            uploadError={uploadError}
            backendOffline={backendOffline}
            job={job}
            separationEngine={selectedEngine}
            onChangeSeparationEngine={handleSelectSeparationQuality}
            onUploadFile={handleUploadFile}
            onImportTrack={handleImportCatalogTrack}
            onRetrySeparation={() => {}}
          />
        </main>
      ) : (
        <>
          <div className="studio-body">
            <StemSidebar
              tracks={tracks}
              hasSplitGuitars={hasSplitGuitars}
              collapsed={sidebarCollapsed}
              onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
              mixerEngine={mixerEngine}
              mixerReady={mixerReady}
              stemsReady={separation !== null}
              separationProgress={job?.progress ?? 0}
              separationEtaText={separationEtaText}
              separationError={separationError}
              onRetrySeparation={() => {
                if (upload) {
                  void startSeparationForSha(upload.sha256, selectedEngine, true);
                }
              }}
              exportingFormat={exportingFormat}
              trackTitle={sidebarTrackTitle}
              artist={enrichment?.artist}
              coverUrl={enrichment?.cover_url}
              bpm={separation?.bpm}
              keyLabel={separation?.key_label}
              onUpdateTrack={handleUpdateTrack}
              onExportMix={handleExportMix}
            />

            <main className="studio-workspace glass-window">
              <div className="workspace-tabbar">
                <div
                  className="workspace-seg-group"
                  role="tablist"
                  aria-label="Studio Workspace"
                >
                  {workspaceTabs.map((tab) => (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={activeTab === tab.id}
                      className={`workspace-seg-btn ${
                        activeTab === tab.id ? "workspace-seg-btn--active" : ""
                      }`}
                      onClick={() => setActiveTab(tab.id)}
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>

                <span className="section-caption mono-num workspace-shortcut-hint">
                  {messages.workspace.shortcutsHint}
                </span>
              </div>

              <div className="workspace-content">
                {activeTab === "mixer" && (
                  <div className="workspace-scroll-pane">
                    <StemMixer
                      sha256={upload?.sha256 ?? null}
                      engine={separation?.engine ?? selectedEngine}
                      separation={separation}
                      separationProgress={job?.progress ?? 0}
                      separationEtaText={separationEtaText}
                      separationError={separationError}
                      onRetrySeparation={() => {
                        if (upload) {
                          void startSeparationForSha(upload.sha256, selectedEngine, true);
                        }
                      }}
                      mixerReady={mixerReady}
                      stemsLoading={stemsLoading}
                      stemsLoadProgress={stemsLoadProgress}
                      mixerError={mixerError}
                      exportingFormat={exportingFormat}
                      tracks={tracks}
                      durationSeconds={durationSeconds}
                      mixerEngine={mixerEngine}
                      onUpdateTrack={handleUpdateTrack}
                      onExportMix={handleExportMix}
                      onSeek={handleSeek}
                    />
                  </div>
                )}

                {activeTab === "lyrics" && (
                  <div className="workspace-pane">
                    <LyricsViewer
                      enrichment={enrichment}
                      loading={enrichmentLoading}
                      mixerEngine={mixerEngine}
                      mixerReady={mixerReady}
                      onSeek={handleSeek}
                    />
                  </div>
                )}

                {activeTab === "midi" && (
                  <div className="workspace-scroll-pane">
                    <MidiPanel
                      sha256={upload?.sha256 ?? null}
                      separationEngine={separation?.engine ?? selectedEngine}
                      engines={engines}
                      selectedSeparationEngine={selectedEngine}
                      onSelectSeparationEngine={setSelectedEngine}
                      onRerunSeparation={() => {
                        if (upload) {
                          void startSeparationForSha(
                            upload.sha256,
                            selectedEngine,
                            true,
                          );
                        }
                      }}
                      hasSeparatedStems={separation !== null}
                      skippedStems={
                        separation?.instrument_presence?.skipped_midi_stems ?? []
                      }
                      midiEngines={midiEngines}
                      options={midiOptions}
                      onChangeOptions={(patch) =>
                        setMidiOptions((prev) => ({ ...prev, ...patch }))
                      }
                      midiJob={midiJob}
                      midiSubmitting={midiSubmitting}
                      midiResult={midiResult}
                      midiError={midiError}
                      busyJobId={busyLibraryJobId}
                      onRunMidi={handleRunMidi}
                      onPauseMidi={handlePauseJob}
                      onResumeMidi={handleResumeJob}
                      onCancelMidi={handleCancelLibraryJob}
                    />
                  </div>
                )}

                {(activeTab === "score" ||
                  activeTab === "pianoroll" ||
                  activeTab === "split") &&
                  (!midiResult || !completedMidiJobId ? (
                    renderMidiPreparingState()
                  ) : (
                    <div className="workspace-split-stage">
                      {(activeTab === "score" || activeTab === "split") && (
                        <div className="workspace-pane">
                          <ScoreTabViewer
                            jobId={completedMidiJobId}
                            availableTracks={availableMidiTracks}
                            activeTrack={activeMidiTrack}
                            onSelectTrack={setActiveMidiTrack}
                            scoreVersion={scoreVersion}
                            mixerEngine={mixerEngine}
                            mixerReady={mixerReady}
                            onSeek={handleSeek}
                            compact={activeTab === "split"}
                            isHdMidi={isHdMidi}
                            upgradingHd={upgradingHd}
                            hdEtaText={midiEtaText}
                            onUpgradeHd={handleUpgradeMidiHd}
                          />
                        </div>
                      )}

                      {(activeTab === "pianoroll" || activeTab === "split") && (
                        <div className="workspace-pane">
                          <PianoRollEditor
                            jobId={completedMidiJobId}
                            bpm={midiResult.bpm}
                            durationSeconds={durationSeconds}
                            tracksMap={midiNotesMap}
                            availableTracks={availableMidiTracks}
                            activeTrack={activeMidiTrack}
                            onSelectTrack={setActiveMidiTrack}
                            mixerEngine={mixerEngine}
                            midiSynth={midiSynth}
                            mixerReady={mixerReady}
                            followPlayhead={followPlayhead}
                            onChangeFollowPlayhead={setFollowPlayhead}
                            onSeek={handleSeek}
                            onDraftChange={handleDraftChange}
                            onSaved={handleNotesSaved}
                            compact={activeTab === "split"}
                            isHdMidi={isHdMidi}
                            upgradingHd={upgradingHd}
                            hdEtaText={midiEtaText}
                            onUpgradeHd={handleUpgradeMidiHd}
                          />
                        </div>
                      )}
                    </div>
                  ))}
              </div>
            </main>
          </div>

          <FloatingTransportBar
            ready={mixerReady}
            isPlaying={isPlaying}
            durationSeconds={durationSeconds}
            mixerEngine={mixerEngine}
            monitorMode={monitorMode}
            blendRatio={blendRatio}
            hasMidi={midiResult !== null}
            studioMode={true}
            onChangeMonitorMode={setMonitorMode}
            onChangeBlendRatio={setBlendRatio}
            onTogglePlay={handleTogglePlay}
            onReturnToStart={handleReturnToStart}
            onSeek={handleSeek}
          />
        </>
      )}
    </div>
  );
}

export default App;
