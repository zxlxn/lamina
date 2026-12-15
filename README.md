# Lamina

Local All-Instrument Stem Separation, Transcription, Score/Tab & Piano Roll Studio.

[한국어 문서 (Korean)](./README.ko.md)

Lamina turns any local audio track or catalog selection into a synchronized 6-stem mixer, guitar/bass tablature, interactive notation, editable piano roll, and DAW bundle — running locally on Apple Silicon (MPS), CUDA, or CPU with zero cloud lock-in and zero TensorFlow dependencies.

---

## Core Features

### 1. 6-Stem Audio Separation & Real-Time Mixer
- **Full-Song 6-Stem Separation**: Separates `Vocals`, `Drums`, `Bass`, `Guitar`, `Piano`, and `Other` using Demucs `htdemucs_6s` in low-memory segmented mode (`segment=7.8`, `shifts=1`, `overlap=0.25`) with Apple Silicon MPS cache cleanup between stages, plus an optional RoFormer engine abstraction (`backend/requirements-roformer.txt`).
- **Automatic BPM & Key Analysis**: Estimates tempo and musical key (`major`/`minor`) during analysis to anchor MIDI quantization, key snapping, and notation bar grids.
- **Zero-Wait Studio Entry**: Plays the original track immediately within seconds after upload or import, then seamlessly upgrades in-place to the synchronized 6-channel WebAudio stem mixer preserving the current playback timestamp.
- **Channel Controls & Custom Mix Export**: Per-stem volume (`0–150%`), Mute, Solo, live waveform seeking, one-click `No Vocals` and `No Guitar` presets, individual stem downloads (MP3/WAV), and 320 kbps MP3 / WAV custom mix export via `ffmpeg` with RFC 5987 UTF-8 filenames.

### 2. Dettato HD Transcription & Twin Guitar Lead/Rhythm Split
- **Dettato HD Main Engine (`kobimusic/dettato`)**: Runs Stage 1 `transcriber` and Stage 2 `evidence` error refinement over 30-second overlapping chunks (`torch.inference_mode()`), skipping silent/low-energy chunks (`-48 dBFS`) and preserving fast `basic_pitch` handling for `other` stems and quick fallback mode.
- **Guitar De-Distortion Preprocessing & Postprocessing**: Band-limits guitar audio (`80 Hz – 3.5 kHz`) prior to transcription to suppress cymbal bleed and high-harmonic distortion artifacts, merges over-segmented sustain fragments (`<= 40 ms` gap), and keeps `key_snap` disabled by default for guitar/bass so bends and chromatic riffs stay intact.
- **3-Stage Guitar Lead / Rhythm Split (`guitar_lead` / `guitar_rhythm`)**:
  1. Frequency-band stereo panning energy analysis (`L/C/R`) per note onset window.
  2. Monophonic upper-register melody vs. `<= 50 ms` chord/power-chord rhythm separation in center overlap regions.
  3. Fretboard-aware conflict resolution (`> 5` frets span or `> 6` simultaneous voices).
- **GM Drum Transcription & Cleaning**: Energy-band drum detection (`Kick`, `Snare`, `Hi-Hat/Cymbal` on GM Channel 10), configurable ghost-note filtering (`50 ms`), rhythmic quantization (`off | 1/8 | 1/16`), and DAW export (`all_multitrack.mid` + WAV stems `.zip`).

### 3. Interactive Score/Tab Viewer & Canvas Piano Roll Editor
- **`alphaTab` Score & Tablature**: Renders guitar tab, bass tab, piano, vocals, and percussion notation synced to audio playback with beat-by-beat cursor interpolation and click-to-seek bars.
- **Viterbi DP Fretboard Optimizer**: Pure-Python dynamic programming assigns natural `(string, fret)` fingerings across 6-string guitar (`E2–E4`) and 4-string bass (`E1–G2`) with 5-fret span and open-string preferences.
- **HTML5 Canvas Virtual-Viewport Piano Roll**: High-DPI note editor supporting multi-select deletion, semitone transposition, one-click `guitar_lead` <-> `guitar_rhythm` track transfer, Undo, live auditioning via `smplr` WebAudio soundfonts with automatic RMS loudness matching, and atomic `PATCH` saving that immediately updates both notation and `.mid`/`.zip` downloads.

### 4. Catalog Search, Official Artwork & LRCLIB Synced Lyrics
- **Hybrid Catalog Search & Import**: Uses Apple iTunes Search/Lookup (`country` auto-selected for `KR/JP/US`) for structured song, album, and artist drill-down, paired with `ytmusicapi` / `yt-dlp` audio resolution and direct link import.
- **Album Cover & `.lrc` Synced Lyrics**: Fetches embedded or official `600x600` artwork and timestamped lyrics via `lrclib.net` with center auto-scrolling and click-to-seek navigation.

### 5. Instant Local Library, Single-Active Job Queue & Trilingual UI
- **0.5s Library Reopen**: Cached stems, MIDI, `notes.json`, covers, and lyrics reopen directly from the SHA-256 cache via the slide-over Library drawer.
- **Single-Active Worker Queue (`MAX_CONCURRENT_JOBS = 1`)**: Prevents CPU/MPS contention by keeping one active worker process at a time, automatically queuing additional requests FIFO and exposing live progress, chunk-calibrated ETA, **Run now** (safe preemption + resume), and **Cancel** controls.
- **KO / JA / EN Localization**: Type-safe trilingual UI with automatic browser language detection, instant switching without reload, and Liquid Glass workspace styling.

---

## Tech Stack & Architecture

| Layer | Technologies |
| --- | --- |
| **Backend API** | FastAPI, Pydantic v2, Uvicorn (`--reload-exclude 'tmp/*'`) |
| **Job Orchestration** | Python `multiprocessing` (`spawn`) isolated workers, `MAX_CONCURRENT_JOBS = 1` FIFO queue, SHA-256 filesystem cache |
| **Audio Separation & DSP** | PyTorch, torchaudio, Demucs (`htdemucs_6s`), librosa, scipy, soundfile, ffmpeg/ffprobe |
| **MIDI & Notation Engine** | `dettato`, `onnxruntime` (CoreML / CPU), `pretty_midi`, pure-Python Viterbi fretboard optimizer + AlphaTex builder |
| **Catalog & Enrichment** | Apple iTunes Search/Lookup API, `ytmusicapi`, `yt-dlp`, `lrclib.net` |
| **Frontend Studio** | React 18, TypeScript, Vite, WebAudio API (`StemMixerEngine`), `smplr`, `@coderline/alphatab`, HTML5 Canvas |

```text
lamina/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI routers (uploads, jobs, audio, midi, catalog, library)
│   │   ├── services/
│   │   │   ├── separation/ # htdemucs_6s + RoFormer abstraction
│   │   │   ├── midi/       # Dettato HD, Basic Pitch ONNX/DSP, drums, guitar split, cleaner, optimizer, exporter
│   │   │   ├── job_manager.py
│   │   │   ├── library_service.py
│   │   │   └── worker_tasks.py
│   │   ├── config.py
│   │   └── main.py
│   ├── scripts/download_basic_pitch_onnx.py
│   └── tests/              # Pytest suite (unit + isolated mock integration)
├── frontend/
│   ├── public/             # Bravura notation fonts & AOSP Sonivox soundfonts
│   └── src/
│       ├── audio/          # Synchronized 6-stem WebAudio engine + smplr MIDI synth
│       ├── components/     # Header, LibraryDrawer, StemSidebar, ScoreTabViewer, PianoRollEditor, LyricsViewer, etc.
│       └── i18n/           # ko.ts, ja.ts, en.ts
├── scripts/                # Cross-platform setup, start/stop, and cache management scripts
└── docs/screenshots/       # Documentation screenshots directory
```

---

## Quick Start

### Prerequisites
- **Python 3.11**
- **Node.js 18+** (with `npm`)
- **FFmpeg & FFprobe** available on `PATH` (`brew install ffmpeg` on macOS, `sudo apt install ffmpeg` on Ubuntu/Debian, or Windows `winget install Gyan.FFmpeg`)

### macOS (Apple Silicon) & Linux

1. **One-time setup** (creates `.venv`, installs Python + Node dependencies, downloads optional `nmp.onnx`):
   ```bash
   ./scripts/setup.sh
   ```
2. **Start both servers** (Backend on `:8000`, Frontend on `:5173`):
   ```bash
   ./scripts/start.sh
   ```
   Open [http://localhost:5173](http://localhost:5173) in your browser. Press `Ctrl+C` to stop cleanly.
3. **Additional server management scripts**:
   ```bash
   ./scripts/stop.sh         # Safely terminate backend, frontend, and spawned worker processes
   ./scripts/clean-cache.sh  # Remove cached tracks/jobs in tmp/ (requires servers stopped first)
   ```

### Windows (NVIDIA CUDA / CPU)

1. **Create environment & install dependencies** (PowerShell or Command Prompt):
   ```bat
   py -3.11 -m venv .venv
   .venv\Scripts\activate
   python -m pip install --upgrade pip
   pip install -r backend\requirements.txt
   npm --prefix frontend install
   python backend\scripts\download_basic_pitch_onnx.py
   ```
2. **Start and clean cache**:
   ```bat
   scripts\start.bat
   scripts\clean-cache.bat
   ```

### Optional Configuration
- **RoFormer separation engine** (install separately to keep dependency graphs clean):
  ```bash
  .venv/bin/pip install -r backend/requirements-roformer.txt
  ```
- **Environment variables** (prefixed with `LAMINA_`):
  - `LAMINA_TMP_DIR`: Custom path for uploads/cache/jobs/exports (defaults to `./tmp`).
  - `LAMINA_FFMPEG_BIN` / `LAMINA_FFPROBE_BIN`: Custom `ffmpeg`/`ffprobe` binary paths.
  - `LAMINA_BASIC_PITCH_ONNX_PATH`: Custom location for `nmp.onnx` (defaults to `~/.cache/lamina/models/nmp.onnx`).

---

## Screenshots

Place captured UI screenshots under `docs/screenshots/` and link them here:

<!--
![Studio Workspace](docs/screenshots/studio-mixer.png)
![Score & Tab Viewer](docs/screenshots/score-tab.png)
![Piano Roll Editor](docs/screenshots/piano-roll.png)
![Library Drawer](docs/screenshots/library-drawer.png)
-->

- `docs/screenshots/` is pre-created for local Studio Mixer, Score & Tab, Piano Roll, and Library Drawer captures.

---

## Verification

```bash
# Backend unit tests (excludes live audio model integration test)
.venv/bin/pytest -v -m "not integration" backend/tests

# Frontend TypeScript check & Vite production bundle
npm --prefix frontend run build
```

---

## Third-Party Open-Source Credits

Lamina builds upon the following open-source projects and public services:

- **PyTorch & torchaudio** (BSD-3-Clause)
- **Demucs** (`htdemucs_6s`, MIT)
- **Dettato** (`kobimusic/dettato`, Apache-2.0)
- **Spotify Basic Pitch** (`nmp.onnx` weights, Apache-2.0) & **ONNX Runtime** (MIT)
- **alphaTab** (`@coderline/alphatab`, MPL-2.0)
- **Bravura Font** (SIL Open Font License 1.1)
- **AOSP Sonivox EAS SoundFont** (Apache-2.0)
- **smplr** (MIT) & **Lucide Icons** (ISC)
- **FastAPI** / **Uvicorn** / **Pydantic** / **librosa** / **pretty_midi** / **React** / **Vite**
- **ytmusicapi** (MIT), **yt-dlp** (Unlicense), **Apple iTunes Search API**, and **LRCLIB** (`lrclib.net`)

---

## Disclaimer — Personal Local Use Only

Lamina is intended strictly for **personal local music practice, transcription study, and educational use**. Audio separation and MIDI transcription run locally on your machine; you are solely responsible for ensuring that any audio files or streams you import comply with applicable copyright laws and third-party terms of service. Do not redistribute copyrighted audio stems or commercial tracks generated with this tool.

---

## License

Released under the [MIT License](./LICENSE).
