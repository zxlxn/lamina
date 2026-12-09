import { Download, FileArchive, Music, RefreshCw } from "lucide-react";
import {
  getDawPackDownloadUrl,
  getMidiMultitrackDownloadUrl,
  getMidiTrackDownloadUrl,
} from "../api/client";
import { useI18n } from "../i18n/I18nContext";
import type { Messages } from "../i18n/types";
import type {
  JobRecord,
  MidiCleanOptions,
  MidiTrackName,
  MidiTranscriptionResult,
  QuantizeGrid,
  SeparationEngineId,
} from "../types/api";

interface MidiPanelProps {
  sha256: string | null;
  separationEngine: SeparationEngineId;
  hasSeparatedStems: boolean;
  keyLabel: string | null;
  options: MidiCleanOptions;
  onChangeOptions: (patch: Partial<MidiCleanOptions>) => void;
  midiJob: JobRecord | null;
  midiSubmitting: boolean;
  midiResult: MidiTranscriptionResult | null;
  midiError: string | null;
  onRunMidi: (force: boolean) => void;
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

function translateBackend(
  backend: MidiTranscriptionResult["backend"],
  messages: Messages,
): string {
  if (backend === "onnx_coreml") return messages.midi.backendOnnxCoreml;
  if (backend === "onnx_cpu") return messages.midi.backendOnnxCpu;
  return messages.midi.backendDspFallback;
}

export function MidiPanel({
  sha256,
  separationEngine,
  hasSeparatedStems,
  keyLabel,
  options,
  onChangeOptions,
  midiJob,
  midiSubmitting,
  midiResult,
  midiError,
  onRunMidi,
}: MidiPanelProps) {
  const { messages } = useI18n();
  const isRunning =
    midiSubmitting ||
    midiJob?.status === "queued" ||
    midiJob?.status === "running";

  return (
    <section className="surface-card" aria-label={messages.midi.sectionTitle}>
      <div className="section-header">
        <h2 className="section-title">{messages.midi.sectionTitle}</h2>
        <span className="section-caption">
          {hasSeparatedStems
            ? messages.midi.readyHint
            : messages.midi.waitingStemsHint}
        </span>
      </div>

      <div className="midi-options-bar">
        <div className="midi-toggles-group">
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

          <label className="select-pill">
            <span>{messages.midi.quantizeLabel}</span>
            <select
              className="select-control"
              value={options.quantize}
              disabled={!hasSeparatedStems || isRunning}
              onChange={(e) =>
                onChangeOptions({ quantize: e.target.value as QuantizeGrid })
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
              checked={options.key_snap}
              disabled={!hasSeparatedStems || isRunning}
              onChange={(e) => onChangeOptions({ key_snap: e.target.checked })}
            />
            <span>
              {messages.midi.keySnapToggle}
              {keyLabel ? ` (${keyLabel})` : ""}
            </span>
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
            onClick={() => onRunMidi(false)}
          >
            <Music size={14} />
            {messages.midi.convertBtn}
          </button>
          <button
            type="button"
            className="btn"
            disabled={!hasSeparatedStems || isRunning}
            onClick={() => onRunMidi(true)}
          >
            <RefreshCw size={14} />
            {messages.midi.forceReconvertBtn}
          </button>
        </div>
      </div>

      {midiError && (
        <div className="alert-error" role="alert">
          <span>{midiError}</span>
        </div>
      )}

      {midiJob && (
        <div className="job-panel">
          <div className="progress-track">
            <div
              className="progress-fill"
              style={{
                width: `${Math.min(100, Math.max(0, midiJob.progress))}%`,
              }}
            />
          </div>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              flexWrap: "wrap",
              gap: "8px",
              fontSize: "12px",
              color: "#475569",
            }}
          >
            <span>{translateStage(midiJob.stage, messages)}</span>
            <span className="mono-num">
              {midiJob.progress.toFixed(0)}% · {messages.upload.workerPidLabel}=
              {midiJob.worker_pid ?? "cache"} ·{" "}
              {midiJob.cached
                ? messages.upload.cacheSourceLabel
                : messages.upload.freshSourceLabel}
            </span>
          </div>

          {midiJob.status === "failed" && (
            <div className="alert-error" role="alert">
              <strong>
                {midiJob.error || messages.midi.jobFailedFallback}
              </strong>
              {midiJob.stderr && (
                <pre className="stderr-pre">{midiJob.stderr}</pre>
              )}
            </div>
          )}
        </div>
      )}

      {midiResult && sha256 && (
        <>
          <div className="midi-export-bar">
            <div className="meta-pill" title={midiResult.backend_detail}>
              <span className="mono-num">
                {translateBackend(midiResult.backend, messages)}
              </span>
              <span>·</span>
              <span className="mono-num">{midiResult.key_label}</span>
            </div>

            <div className="mixer-export-group">
              <a
                className="btn btn--primary"
                href={getMidiMultitrackDownloadUrl(
                  sha256,
                  midiResult.options_hash,
                )}
                download
              >
                <Download size={14} />
                {messages.midi.downloadAllMid}
              </a>
              <a
                className="btn"
                href={getDawPackDownloadUrl(
                  sha256,
                  separationEngine,
                  midiResult.options_hash,
                )}
                download
              >
                <FileArchive size={14} />
                {messages.midi.downloadDawZip}
              </a>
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

                  <span className="mini-badge mono-num">
                    {item.is_drum
                      ? messages.midi.gmDrumChannel
                      : `${messages.midi.gmProgramPrefix} ${item.program}`}
                  </span>

                  <span className="midi-stat mono-num">
                    {item.note_count} {messages.midi.notesUnit}
                  </span>

                  <span className="midi-substat mono-num">
                    {messages.midi.removedGhostsLabel} {item.removed_ghost_notes} ·{" "}
                    {messages.midi.snappedKeyLabel} {item.snapped_key_notes}
                  </span>

                  <div className="stem-downloads">
                    <a
                      className="dl-pill"
                      href={getMidiTrackDownloadUrl(
                        sha256,
                        item.track,
                        midiResult.options_hash,
                      )}
                      download
                    >
                      {messages.midi.downloadTrackMid}
                    </a>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
    </section>
  );
}
