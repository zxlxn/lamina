import { useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  Download,
  FileArchive,
  Pause,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Square,
} from "lucide-react";
import {
  downloadFileFromApi,
  getDawPackDownloadUrl,
  getMidiMultitrackDownloadUrl,
  getMidiTrackDownloadUrl,
} from "../api/client";
import { useI18n } from "../i18n/I18nContext";
import type { Messages } from "../i18n/types";
import type {
  EngineInfo,
  JobRecord,
  MidiCleanOptions,
  MidiEngineId,
  MidiEngineInfo,
  MidiTrackName,
  MidiTranscriptionResult,
  QuantizeGrid,
  SeparationEngineId,
  StemName,
} from "../types/api";

interface MidiPanelProps {
  sha256: string | null;
  separationEngine: SeparationEngineId;
  engines: EngineInfo[];
  selectedSeparationEngine: SeparationEngineId;
  onSelectSeparationEngine: (engine: SeparationEngineId) => void;
  onRerunSeparation: () => void;
  hasSeparatedStems: boolean;
  skippedStems?: StemName[];
  midiEngines: MidiEngineInfo[];
  options: MidiCleanOptions;
  onChangeOptions: (patch: Partial<MidiCleanOptions>) => void;
  midiJob: JobRecord | null;
  midiSubmitting: boolean;
  midiResult: MidiTranscriptionResult | null;
  midiError: string | null;
  busyJobId?: string | null;
  onRunMidi: (force: boolean) => void;
  onPauseMidi?: (jobId: string) => void;
  onResumeMidi?: (jobId: string) => void;
  onCancelMidi?: (jobId: string) => void;
}

const TRACK_COLORS: Record<MidiTrackName, { bar: string; text: string }> = {
  vocals: { bar: "var(--stem-vocals-bar)", text: "var(--stem-vocals-text)" },
  guitar_lead: { bar: "var(--stem-guitar-bar)", text: "var(--stem-guitar-text)" },
  guitar_rhythm: { bar: "var(--stem-guitar-bar)", text: "var(--stem-guitar-text)" },
  guitar: { bar: "var(--stem-guitar-bar)", text: "var(--stem-guitar-text)" },
  bass: { bar: "var(--stem-bass-bar)", text: "var(--stem-bass-text)" },
  piano: { bar: "var(--stem-piano-bar)", text: "var(--stem-piano-text)" },
  other: { bar: "var(--stem-other-bar)", text: "var(--stem-other-text)" },
  drums: { bar: "var(--stem-drums-bar)", text: "var(--stem-drums-text)" },
};

function translateStage(stage: string, messages: Messages): string {
  const dict = messages.stages as Record<string, string>;
  return dict[stage] ?? stage;
}

export function MidiPanel({
  sha256,
  separationEngine,
  engines,
  selectedSeparationEngine,
  onSelectSeparationEngine,
  onRerunSeparation,
  hasSeparatedStems,
  skippedStems = [],
  midiEngines,
  options,
  onChangeOptions,
  midiJob,
  midiSubmitting,
  midiResult,
  midiError,
  busyJobId = null,
  onRunMidi,
  onPauseMidi,
  onResumeMidi,
  onCancelMidi,
}: MidiPanelProps) {
  const { messages } = useI18n();
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const handleFileDownload = async (
    key: string,
    url: string,
    fallbackFilename: string,
  ) => {
    setDownloadingKey(key);
    setDownloadError(null);
    try {
      await downloadFileFromApi(url, fallbackFilename);
    } catch (err) {
      setDownloadError(err instanceof Error ? err.message : String(err));
    } finally {
      setDownloadingKey((prev) => (prev === key ? null : prev));
    }
  };

  const isRunning =
    midiSubmitting ||
    midiJob?.status === "queued" ||
    midiJob?.status === "running";

  const dettatoInfo = midiEngines.find((e) => e.id === "dettato");
  const dettatoAvailable = dettatoInfo?.available ?? true;
  const roformerInfo = engines.find((e) => e.id === "roformer_hybrid");
  const roformerAvailable = roformerInfo?.available ?? false;

  return (
    <section className="surface-card" aria-label={messages.midi.sectionTitle}>
      <div className="section-header">
        <h2 className="section-title">{messages.midi.sectionTitle}</h2>
        <span className="section-caption">{messages.midi.readyHint}</span>
      </div>

      {isRunning && (
        <div className="job-panel" style={{ marginTop: 0, marginBottom: "14px" }}>
          <div className="midi-job-head-row">
            <div className="section-title" style={{ fontSize: "13px" }}>
              {messages.midi.generatingTitle}
            </div>
            {midiJob && (midiJob.status === "running" || midiJob.status === "queued") && (
              <div className="midi-job-actions-inline">
                {onPauseMidi && (
                  <button
                    type="button"
                    className="btn btn--compact"
                    disabled={busyJobId === midiJob.job_id}
                    onClick={() => onPauseMidi(midiJob.job_id)}
                  >
                    <Pause size={12} strokeWidth={1.5} />
                    {messages.midi.pauseBtn}
                  </button>
                )}
                {onCancelMidi && (
                  <button
                    type="button"
                    className="btn btn--compact btn--danger-subtle"
                    disabled={busyJobId === midiJob.job_id}
                    onClick={() => onCancelMidi(midiJob.job_id)}
                  >
                    <Square size={10} strokeWidth={1.75} />
                    {messages.midi.cancelBtn}
                  </button>
                )}
              </div>
            )}
          </div>
          <div className="progress-track">
            <div
              className="progress-fill"
              style={{
                width: `${Math.min(100, Math.max(4, midiJob?.progress ?? 0))}%`,
              }}
            />
          </div>
          <div className="landing-progress-foot">
            <span>
              {midiJob
                ? translateStage(midiJob.stage, messages)
                : messages.stages.queued}
            </span>
            <span className="mono-num">
              {Math.round(midiJob?.progress ?? 0)}%
            </span>
          </div>
        </div>
      )}

      {midiJob?.status === "paused" && (
        <div
          className="job-panel midi-paused-panel"
          style={{ marginTop: 0, marginBottom: "14px" }}
        >
          <div className="midi-job-head-row">
            <div className="section-title" style={{ fontSize: "13px" }}>
              {messages.midi.pausedTitle}
            </div>
            <div className="midi-job-actions-inline">
              {onResumeMidi && (
                <button
                  type="button"
                  className="btn btn--primary btn--compact"
                  disabled={busyJobId === midiJob.job_id}
                  onClick={() => onResumeMidi(midiJob.job_id)}
                >
                  <Play size={12} strokeWidth={1.5} />
                  {messages.midi.resumeBtn}
                </button>
              )}
              {onCancelMidi && (
                <button
                  type="button"
                  className="btn btn--compact btn--danger-subtle"
                  disabled={busyJobId === midiJob.job_id}
                  onClick={() => onCancelMidi(midiJob.job_id)}
                >
                  <Square size={10} strokeWidth={1.75} />
                  {messages.midi.cancelBtn}
                </button>
              )}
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
            <span>{translateStage(midiJob.stage, messages)}</span>
            <span className="mono-num">{Math.round(midiJob.progress)}%</span>
          </div>
        </div>
      )}

      {(midiError || downloadError) && (
        <div className="alert-error" role="alert" style={{ marginBottom: "12px" }}>
          <span>{downloadError || midiError}</span>
        </div>
      )}

      {midiJob?.status === "failed" && midiJob.stage === "cancelled" && (
        <div
          className="job-panel midi-cancelled-panel"
          style={{ marginTop: 0, marginBottom: "14px" }}
        >
          <div className="midi-job-head-row">
            <span className="section-caption">{messages.midi.cancelledTitle}</span>
            <button
              type="button"
              className="btn btn--compact"
              disabled={!hasSeparatedStems || isRunning}
              onClick={() => onRunMidi(true)}
            >
              <RefreshCw size={12} strokeWidth={1.5} />
              {messages.workspace.retryMidiCta}
            </button>
          </div>
        </div>
      )}

      {midiJob?.status === "failed" && midiJob.stage !== "cancelled" && (
        <div className="alert-error" role="alert" style={{ marginBottom: "12px" }}>
          <strong>{midiJob.error || messages.midi.jobFailedFallback}</strong>
          {midiJob.stderr && (
            <details className="error-details">
              <summary>{messages.errorBoundary.detailsLabel}</summary>
              <pre className="stderr-pre">{midiJob.stderr}</pre>
            </details>
          )}
          <div style={{ marginTop: "6px" }}>
            <button
              type="button"
              className="btn"
              disabled={!hasSeparatedStems || isRunning}
              onClick={() => onRunMidi(true)}
            >
              <RefreshCw size={13} strokeWidth={1.5} />
              {messages.workspace.retryMidiCta}
            </button>
          </div>
        </div>
      )}

      {midiResult && sha256 && (
        <>
          <div className="midi-export-bar" style={{ marginTop: 0 }}>
            <div className="meta-pill">
              <span className="mono-num">{midiResult.key_label}</span>
            </div>

            <div className="mixer-export-group">
              <button
                type="button"
                className="btn btn--primary"
                disabled={downloadingKey === "multitrack"}
                onClick={() =>
                  void handleFileDownload(
                    "multitrack",
                    getMidiMultitrackDownloadUrl(sha256, midiResult.options_hash),
                    "lamina_multitrack.mid",
                  )
                }
              >
                <Download size={14} strokeWidth={1.5} />
                {messages.midi.downloadAllMid}
              </button>
              <button
                type="button"
                className="btn"
                disabled={downloadingKey === "daw-pack"}
                onClick={() =>
                  void handleFileDownload(
                    "daw-pack",
                    getDawPackDownloadUrl(
                      sha256,
                      separationEngine,
                      midiResult.options_hash,
                    ),
                    "lamina_daw_pack.zip",
                  )
                }
              >
                <FileArchive size={14} strokeWidth={1.5} />
                {messages.midi.downloadDawZip}
              </button>
            </div>
          </div>

          <div className="midi-track-list">
            {midiResult.tracks.map((item) => {
              const color = TRACK_COLORS[item.track] ?? TRACK_COLORS.other;
              return (
                <div key={item.track} className="midi-track-row">
                  <div className="stem-label-wrap">
                    <span
                      className="stem-swatch"
                      style={{ backgroundColor: color.bar }}
                    />
                    <span
                      className="stem-name"
                      style={{ color: color.text }}
                    >
                      {messages.stems[item.track]}
                    </span>
                  </div>

                  <span className="midi-stat mono-num">
                    {item.note_count} {messages.midi.notesUnit}
                  </span>

                  <div className="stem-downloads">
                    <button
                      type="button"
                      className="dl-pill"
                      disabled={downloadingKey === `track:${item.track}`}
                      onClick={() =>
                        void handleFileDownload(
                          `track:${item.track}`,
                          getMidiTrackDownloadUrl(
                            sha256,
                            item.track,
                            midiResult.options_hash,
                          ),
                          `${item.track}.mid`,
                        )
                      }
                    >
                      {messages.midi.downloadTrackMid}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}

      <div className="advanced-section">
        <button
          type="button"
          className="btn advanced-toggle-btn"
          aria-expanded={advancedOpen}
          onClick={() => setAdvancedOpen((v) => !v)}
        >
          <SlidersHorizontal size={13} strokeWidth={1.5} />
          <span>{messages.midi.advancedSettings}</span>
          {advancedOpen ? (
            <ChevronUp size={13} strokeWidth={1.5} />
          ) : (
            <ChevronDown size={13} strokeWidth={1.5} />
          )}
        </button>

        {advancedOpen && (
          <div className="advanced-panel">
            <div className="midi-options-bar">
              <div className="midi-toggles-group">
                <label className="select-pill">
                  <span>{messages.midi.midiEngineLabel}</span>
                  <select
                    className="select-control"
                    aria-label={messages.midi.midiEngineLabel}
                    value={options.midi_engine}
                    disabled={!hasSeparatedStems || isRunning}
                    onChange={(e) =>
                      onChangeOptions({
                        midi_engine: e.target.value as MidiEngineId,
                      })
                    }
                  >
                    <option value="dettato" disabled={!dettatoAvailable}>
                      {messages.midi.midiEngineDettato}
                    </option>
                    <option value="basic_pitch">
                      {messages.midi.midiEngineBasicPitch}
                    </option>
                  </select>
                </label>

                <label className="select-pill">
                  <span>{messages.midi.quantizeLabel}</span>
                  <select
                    className="select-control"
                    value={options.quantize}
                    disabled={!hasSeparatedStems || isRunning}
                    onChange={(e) =>
                      onChangeOptions({
                        quantize: e.target.value as QuantizeGrid,
                      })
                    }
                  >
                    <option value="off">{messages.midi.quantizeOff}</option>
                    <option value="1/8">{messages.midi.quantize8}</option>
                    <option value="1/16">{messages.midi.quantize16}</option>
                  </select>
                </label>

                <label className="check-pill">
                  <input
                    type="checkbox"
                    checked={options.guitar_de_distortion}
                    disabled={!hasSeparatedStems || isRunning}
                    onChange={(e) =>
                      onChangeOptions({ guitar_de_distortion: e.target.checked })
                    }
                  />
                  <span>{messages.midi.guitarDeDistortionToggle}</span>
                </label>

                <label className="check-pill">
                  <input
                    type="checkbox"
                    checked={options.ghost_note_cut}
                    disabled={!hasSeparatedStems || isRunning}
                    onChange={(e) =>
                      onChangeOptions({ ghost_note_cut: e.target.checked })
                    }
                  />
                  <span>{messages.midi.ghostCutToggle}</span>
                </label>

                <label className="check-pill">
                  <input
                    type="checkbox"
                    checked={options.key_snap_guitar_bass}
                    disabled={!hasSeparatedStems || isRunning}
                    onChange={(e) =>
                      onChangeOptions({ key_snap_guitar_bass: e.target.checked })
                    }
                  />
                  <span>{messages.midi.keySnapGuitarBassToggle}</span>
                </label>

                <label className="check-pill">
                  <input
                    type="checkbox"
                    checked={options.multi_guitar_split}
                    disabled={!hasSeparatedStems || isRunning}
                    onChange={(e) =>
                      onChangeOptions({ multi_guitar_split: e.target.checked })
                    }
                  />
                  <span>{messages.midi.multiGuitarToggle}</span>
                </label>
              </div>

              <div className="job-actions">
                <button
                  type="button"
                  className="btn btn--primary"
                  disabled={!hasSeparatedStems || isRunning}
                  onClick={() => onRunMidi(true)}
                >
                  <RefreshCw size={13} strokeWidth={1.5} />
                  {messages.midi.applyAndRebuild}
                </button>
              </div>
            </div>

            {skippedStems.length > 0 && (
              <div className="midi-override-box">
                <span className="section-caption">
                  {messages.presence.skippedManualOverride}
                </span>
                <div className="midi-toggles-group">
                  {skippedStems.map((stem) => {
                    const forcedList = options.force_transcribe_stems ?? [];
                    const isForced = forcedList.includes(stem);
                    return (
                      <label key={stem} className="check-pill">
                        <input
                          type="checkbox"
                          checked={isForced}
                          disabled={!hasSeparatedStems || isRunning}
                          onChange={(e) => {
                            const nextForced = e.target.checked
                              ? Array.from(new Set([...forcedList, stem]))
                              : forcedList.filter((s) => s !== stem);
                            onChangeOptions({
                              force_transcribe_stems: nextForced,
                            });
                          }}
                        />
                        <span>
                          {messages.stems[stem]} ({messages.presence.absentBadge})
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="advanced-sep-row">
              <label className="select-pill">
                <span>{messages.upload.engineLabel}</span>
                <select
                  aria-label={messages.upload.engineLabel}
                  className="select-control"
                  value={selectedSeparationEngine}
                  onChange={(e) =>
                    onSelectSeparationEngine(
                      e.target.value as SeparationEngineId,
                    )
                  }
                >
                  <option value="htdemucs_6s">
                    {messages.upload.engineHtdemucs}
                  </option>
                  <option value="bs_roformer_sw">
                    {messages.upload.engineBsRoformer}
                  </option>
                  <option
                    value="roformer_hybrid"
                    disabled={!roformerAvailable}
                  >
                    {messages.upload.engineRoformer}
                    {!roformerAvailable
                      ? ` (${messages.upload.engineUnavailable})`
                      : ""}
                  </option>
                </select>
              </label>

              <button
                type="button"
                className="btn"
                onClick={onRerunSeparation}
              >
                <RefreshCw size={13} strokeWidth={1.5} />
                {messages.upload.rerunSeparation}
              </button>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
