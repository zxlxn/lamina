export type Locale = "ko" | "ja" | "en";

export interface Messages {
  header: {
    studioSubtitle: string;
    engineReady: string;
    backendOffline: string;
    checking: string;
    bpmUnit: string;
  };
  upload: {
    sectionTitle: string;
    formatHint: string;
    dropTitleEmpty: string;
    dropTitleUploading: string;
    dropSubtitle: string;
    chooseFile: string;
    replaceTrack: string;
    uploadFailed: string;
    labelFormatProbe: string;
    labelDuration: string;
    labelSampleRateCh: string;
    labelSizeCache: string;
    labelSha256: string;
    cacheHit: string;
    cacheMiss: string;
    pipelineTitle: string;
    pipelineSubtitle: string;
    engineLabel: string;
    engineHtdemucs: string;
    engineRoformer: string;
    engineUnavailable: string;
    runSeparation: string;
    forceRerun: string;
    workerPidLabel: string;
    cacheSourceLabel: string;
    freshSourceLabel: string;
    jobFailedFallback: string;
  };
  stages: {
    queued: string;
    worker_started: string;
    analyzing_bpm_key: string;
    loading_model: string;
    separating_stems: string;
    writing_stems: string;
    computing_peaks: string;
    completed: string;
    cache_hit: string;
    failed: string;
    worker_crashed: string;
    probing_header_in_worker: string;
    finalizing_metadata: string;
    running_echo_check: string;
  };
  stems: {
    vocals: string;
    drums: string;
    bass: string;
    guitar: string;
    piano: string;
    other: string;
  };
  mixer: {
    sectionTitle: string;
    emptyHint: string;
    stagedHint: string;
    readyHint: string;
    loadingStems: string;
    presetReset: string;
    presetNoVocal: string;
    presetNoGuitar: string;
    exportMrMp3: string;
    exportMrWav: string;
    exportingMr: string;
    mute: string;
    solo: string;
    downloadMp3: string;
    downloadWav: string;
    noActiveStemsError: string;
    decodeError: string;
  };
  transport: {
    play: string;
    pause: string;
    returnToStart: string;
    setA: string;
    setB: string;
    loopOn: string;
    loopOff: string;
    clearLoop: string;
    abLabel: string;
  };
  errorBoundary: {
    title: string;
    subtitle: string;
    recover: string;
    reload: string;
  };
}
