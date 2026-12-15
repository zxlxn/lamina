<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/lamina-banner-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/lamina-banner-light.svg" />
  <img alt="Lamina" src="docs/assets/lamina-banner-light.svg" width="640" />
</picture>

<p><strong>Local 6-stem audio separation, Dettato HD transcription, guitar tablature, piano roll editor, and synced lyrics studio — zero cloud, zero TensorFlow.</strong></p>

<p>
  <strong>English</strong> &#183; <a href="./README.ko.md">한국어</a>
</p>

<p>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F172A?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-334155?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/React%2018-TypeScript-0F172A?style=flat-square&amp;logo=react&amp;logoColor=7DD3FC" alt="React 18 TypeScript" />
  <img src="https://img.shields.io/badge/PyTorch-MPS%20%C2%B7%20CUDA%20%C2%B7%20CPU-334155?style=flat-square&amp;logo=pytorch&amp;logoColor=white" alt="PyTorch MPS CUDA CPU" />
  <img src="https://img.shields.io/badge/TensorFlow-Zero%20Dependency-5EEAD4?style=flat-square&amp;labelColor=0F172A" alt="Zero TensorFlow" />
  <img src="https://img.shields.io/badge/i18n-KO%20%C2%B7%20JA%20%C2%B7%20EN-7DD3FC?style=flat-square&amp;labelColor=0F172A" alt="KO JA EN" />
</p>

<p>
  <a href="#features">Features</a> &#183;
  <a href="#architecture">Architecture</a> &#183;
  <a href="#quick-start">Quick Start</a> &#183;
  <a href="#controls">Controls</a> &#183;
  <a href="#license">License</a>
</p>

</div>

---

## Features

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>1. 6-Stem Separation &amp; Zero-Wait Mixer</strong><br />
      Separates <code>Vocals</code>, <code>Drums</code>, <code>Bass</code>, <code>Guitar</code>, <code>Piano</code>, and <code>Other</code> with Demucs <code>htdemucs_6s</code> (low-memory segmented MPS/CUDA/CPU inference + RoFormer option) and detects BPM/Key. Streams original audio within seconds and hot-swaps seamlessly to the 6-channel WebAudio mixer with <code>0–150%</code> faders, Mute/Solo, <code>No Vocals</code>/<code>No Guitar</code> presets, and 320 kbps MP3/WAV mixdown export.
    </td>
    <td width="50%" valign="top">
      <strong>2. Dettato HD &amp; Twin Guitar Lead/Rhythm Split</strong><br />
      Runs <code>kobimusic/dettato</code> Stage 1 <code>transcriber</code> + Stage 2 <code>evidence</code> across 30s chunks (<code>-48 dBFS</code> silence skip, <code>torch.inference_mode()</code>, fast Basic Pitch ONNX/DSP fallback). Pre-filters guitar stems (<code>80 Hz–3.5 kHz</code>), merges sustain splits (<code>&lt;= 40 ms</code>), and splits <code>guitar_lead</code> / <code>guitar_rhythm</code> via stereo L/C/R panning, chord-vs-melody heuristics, and 5-fret collision resolution.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>3. Interactive Score/Tab &amp; Canvas Piano Roll</strong><br />
      Renders beat-interpolated <code>alphaTab</code> notation and tablature using a pure-Python Viterbi DP fretboard optimizer (6-string guitar / 4-string bass). Edit notes directly in a Retina HTML5 Canvas piano roll (multi-select delete, transpose, lead/rhythm transfer, undo) with RMS-matched <code>smplr</code> auditioning and atomic <code>PATCH</code> regeneration of <code>.mid</code> and DAW <code>.zip</code> packs.
    </td>
    <td width="50%" valign="top">
      <strong>4. Catalog Search, Artwork &amp; LRCLIB Synced Lyrics</strong><br />
      Searches Apple iTunes Search/Lookup (<code>KR/JP/US</code> auto-country) with Song/Album/Artist drill-down and resolves studio audio via <code>ytmusicapi</code> / <code>yt-dlp</code> (plus direct URL paste). Loads 600&#215;600 artwork and <code>lrclib.net</code> timestamped <code>.lrc</code> lyrics with center auto-scroll and click-to-seek navigation.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>5. Instant Library &amp; Single-Active Job Queue</strong><br />
      Reopens cached stems, MIDI, <code>notes.json</code>, covers, and lyrics in ~0.5s via the slide-over Library drawer. Enforces <code>MAX_CONCURRENT_JOBS = 1</code> in an isolated <code>spawn</code> FIFO queue with live per-track progress, chunk-calibrated ETA countdown, safe <strong>Run now</strong> preemption, and <strong>Cancel</strong> control.
    </td>
    <td width="50%" valign="top">
      <strong>6. Trilingual UI &amp; Liquid Glass Studio</strong><br />
      Ships with native <strong>KO / JA / EN</strong> localization (automatic browser detection + instant switch), fixed <code>100vh</code> floating Liquid Glass workspace layout, zero AI/debug clutter in consumer controls, and RFC 5987 UTF-8 safe file downloads.
    </td>
  </tr>
</table>

---

## Architecture

```text
  [ Apple iTunes / YouTube Search ]     [ Local Audio: WAV / MP3 / FLAC / M4A ]
                  \                                       /
                   '--------------.       .--------------'
                                  v       v
                   FastAPI Upload + SHA-256 Content Cache
                     |                                |
      Zero-Wait (<3s)|                                | Isolated Spawn Queue
      Original Audio |                                | (MAX_CONCURRENT_JOBS = 1)
      + 600px Cover  |                                v
      + LRCLIB .lrc  |                    Demucs htdemucs_6s + BPM / Key
                     |                    (Segmented MPS/CUDA/CPU + gc)
                     |                                |
                     |             +------------------+------------------+
                     |             |                                     |
                     |             v                                     v
                     |      6 WAV Stems                       Dettato HD (30s chunks)
                     |    (hot-swap preserving             + Basic Pitch ONNX / DSP
                     |     playback timestamp)             + Guitar 80Hz-3.5kHz Filter
                     |                                     + 3-Stage Lead/Rhythm Split
                     |                                     + GM Drum Band Detector
                     |                                                   |
                     +---------------------.      .----------------------'
                                           v      v
        +------------------+------------------+------------------+------------------+
        | 6-Ch WebAudio    | alphaTab Score   | Canvas Piano     | Multitrack .MID  |
        | Mixer + 320k MP3 | & Viterbi DP Tab | Roll + smplr     | + 6-Stem DAW.ZIP |
        +------------------+------------------+------------------+------------------+
```

| Layer | Technologies |
| --- | --- |
| **Backend API** | FastAPI, Pydantic v2, Uvicorn (`--reload-exclude 'tmp/*'`) |
| **Orchestration & Cache** | Python `multiprocessing` (`spawn`) workers, `MAX_CONCURRENT_JOBS = 1` FIFO queue, SHA-256 disk cache |
| **Separation & DSP** | PyTorch, torchaudio, Demucs (`htdemucs_6s`), librosa, scipy, soundfile, ffmpeg/ffprobe |
| **MIDI & Tab Engine** | `dettato`, `onnxruntime` (CoreML / CPU), `pretty_midi`, pure-Python Viterbi fretboard optimizer + AlphaTex builder |
| **Catalog & Lyrics** | Apple iTunes Search/Lookup API, `ytmusicapi`, `yt-dlp`, `lrclib.net` |
| **Frontend Studio** | React 18, TypeScript, Vite, WebAudio API (`StemMixerEngine`), `smplr`, `@coderline/alphatab`, HTML5 Canvas |

---

## Quick Start

### Prerequisites

- **Python 3.11**
- **Node.js 18+** (`npm`)
- **FFmpeg & FFprobe** on `PATH` (`brew install ffmpeg` on macOS, `sudo apt install ffmpeg` on Linux, `winget install Gyan.FFmpeg` on Windows)

### macOS (Apple Silicon) & Linux

```bash
git clone https://github.com/<your-username>/lamina.git && cd lamina
./scripts/setup.sh     # Creates .venv, installs Python + npm deps, fetches optional nmp.onnx
./scripts/start.sh     # Starts FastAPI (:8000) & Vite (:5173) — open http://localhost:5173
```

### Windows (NVIDIA CUDA / CPU)

```bat
py -3.11 -m venv .venv && .venv\Scripts\activate
pip install --upgrade pip && pip install -r backend\requirements.txt && npm --prefix frontend install
python backend\scripts\download_basic_pitch_onnx.py
scripts\start.bat
```

### Server & Cache Management Scripts

| Script | Platform | Purpose |
| --- | --- | --- |
| [`scripts/setup.sh`](./scripts/setup.sh) | macOS / Linux | One-time environment setup (`.venv`, pip packages, `npm install`, `nmp.onnx`) |
| [`scripts/start.sh`](./scripts/start.sh) | macOS / Linux | Clears ports `8000`/`5173`, launches backend + frontend, cleans up on `Ctrl+C` |
| [`scripts/stop.sh`](./scripts/stop.sh) | macOS / Linux | Safely terminates active Uvicorn, Vite, and spawned worker processes |
| [`scripts/clean-cache.sh`](./scripts/clean-cache.sh) | macOS / Linux | Verifies servers are stopped, then clears `tmp/` and reports freed disk space |
| [`scripts/start.bat`](./scripts/start.bat) | Windows | Launches FastAPI backend window and Vite frontend dev server |
| [`scripts/clean-cache.bat`](./scripts/clean-cache.bat) | Windows | Verifies ports `8000`/`5173` are idle, then clears `tmp\` runtime directories |

---

## Controls

| Context | Shortcut / Control | Action |
| --- | --- | --- |
| **Global Transport** | `Space` | Play / Pause synchronized stems & sheet audio |
| **Piano Roll / Transport** | `F` | Toggle Playhead Auto-Follow (automatically pauses on manual scroll) |
| **Stem Mixer** | `1` – `6` | Toggle Solo on Vocals, Drums, Bass, Guitar, Piano, Other |
| **Monitor Switch** | `Original` / `Sheet Audio` / `Both` | Switch playback source cleanly with unified M/S, RMS gain matching, and balance slider |
| **Piano Roll Editing** | `Delete` / `Backspace` · `↑` / `↓` · `Cmd/Ctrl + Z` | Remove selected ghost notes, transpose ±1 semitone, undo edits before atomic `Save` |

---

## Screenshots

Place UI captures inside [`docs/screenshots/`](./docs/screenshots/) and uncomment below:

<!--
![Studio Mixer](docs/screenshots/studio-mixer.png)
![Score & Tab Viewer](docs/screenshots/score-tab.png)
![Piano Roll Editor](docs/screenshots/piano-roll.png)
![Library Drawer](docs/screenshots/library-drawer.png)
-->

---

<details>
<summary><strong>Project Structure</strong></summary>

```text
lamina/
├── backend/
│   ├── app/
│   │   ├── api/            # uploads, jobs (+ cancel/prioritize), audio, midi, catalog, library
│   │   ├── services/
│   │   │   ├── separation/ # htdemucs_6s + RoFormer engine abstraction
│   │   │   ├── midi/       # Dettato HD, Basic Pitch ONNX/DSP, drums, guitar split, cleaner, optimizer, exporter
│   │   │   ├── job_manager.py
│   │   │   ├── library_service.py
│   │   │   └── worker_tasks.py
│   │   ├── config.py
│   │   └── main.py
│   ├── scripts/download_basic_pitch_onnx.py
│   └── tests/              # Unit + isolated worker pytest suite
├── frontend/
│   ├── public/             # Bravura notation fonts & AOSP Sonivox soundfonts
│   └── src/
│       ├── audio/          # Synchronized 6-stem WebAudio engine + smplr MIDI synth
│       ├── components/     # FloatingHeader, LibraryDrawer, StemSidebar, ScoreTabViewer, PianoRollEditor, LyricsViewer
│       └── i18n/           # ko.ts, ja.ts, en.ts
├── scripts/                # macOS/Linux/Windows setup, start/stop, and cache scripts
└── docs/
    ├── assets/             # Light & dark SVG README banners
    └── screenshots/        # Documentation screenshots directory
```

</details>

<details>
<summary><strong>API Endpoints Summary</strong></summary>

| Group | Endpoints |
| --- | --- |
| **Uploads** | `POST /api/uploads` (fast header metadata probe + SHA-256 deduplication) |
| **Jobs & Queue** | `POST /api/jobs` · `GET /api/jobs` · `GET /api/jobs/{job_id}` · `POST /api/jobs/{job_id}/cancel` · `POST /api/jobs/{job_id}/prioritize` |
| **Audio & Mixdown** | `GET /api/audio/{sha256}/original` · `GET /api/audio/{sha256}/stems/{track}` · `GET /api/audio/{sha256}/download/{track}` · `POST /api/audio/{sha256}/export-mix` |
| **MIDI, Tab & DAW Pack** | `GET /api/midi/{job_id}/notes` · `PATCH /api/midi/{job_id}/notes` · `GET /api/midi/{job_id}/alphatex` · `GET /api/midi/{sha256}/download/all-multitrack` · `GET /api/midi/{sha256}/export-daw-pack` |
| **Catalog & Lyrics** | `GET /api/catalog/suggestions` · `GET /api/catalog/search` · `GET /api/catalog/album/{id}` · `GET /api/catalog/artist/{id}` · `POST /api/catalog/import` · `GET /api/catalog/enrichment/{sha256}` |
| **Library** | `GET /api/library` (with live job progress/ETA/queue position) · `POST /api/library/{sha256}/open` · `DELETE /api/library/{sha256}` |

</details>

<details>
<summary><strong>Optional Configuration &amp; Verification</strong></summary>

- **RoFormer separation engine** (kept in a separate requirements file to avoid dependency conflicts):
  ```bash
  .venv/bin/pip install -r backend/requirements-roformer.txt
  ```
- **Environment variables** (`LAMINA_` prefix):
  - `LAMINA_TMP_DIR` — storage path for uploads, cache, jobs, exports (default `./tmp`)
  - `LAMINA_FFMPEG_BIN` / `LAMINA_FFPROBE_BIN` — custom FFmpeg binary paths
  - `LAMINA_BASIC_PITCH_ONNX_PATH` — custom `nmp.onnx` path (default `~/.cache/lamina/models/nmp.onnx`)
- **Automated Verification**:
  ```bash
  .venv/bin/pytest -v -m "not integration" backend/tests
  npm --prefix frontend run build
  ```

</details>

<details>
<summary><strong>Third-Party Open-Source Credits</strong></summary>

- **PyTorch &amp; torchaudio** (BSD-3-Clause)
- **Demucs** (`htdemucs_6s`, MIT)
- **Dettato** (`kobimusic/dettato`, Apache-2.0)
- **Spotify Basic Pitch** (`nmp.onnx`, Apache-2.0) &amp; **ONNX Runtime** (MIT)
- **alphaTab** (`@coderline/alphatab`, MPL-2.0)
- **Bravura Font** (SIL Open Font License 1.1)
- **AOSP Sonivox EAS SoundFont** (Apache-2.0)
- **smplr** (MIT) &amp; **Lucide Icons** (ISC)
- **FastAPI** / **Uvicorn** / **Pydantic** / **librosa** / **pretty_midi** / **React** / **Vite**
- **ytmusicapi** (MIT), **yt-dlp** (Unlicense), **Apple iTunes Search API**, and **LRCLIB** (`lrclib.net`)

</details>

<details>
<summary><strong>Disclaimer — Personal Local Use Only</strong></summary>

Lamina is intended strictly for **personal local music practice, transcription study, and educational use**. Audio separation and MIDI transcription execute locally on your hardware; you are solely responsible for ensuring that any audio files or streams you import comply with applicable copyright laws and third-party terms of service. Do not redistribute copyrighted audio stems or commercial tracks generated with this tool.

</details>

---

## License

Released under the [MIT License](./LICENSE).
