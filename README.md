<div align="center">

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/lamina-banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/lamina-banner-light.svg" />
    <img alt="Lamina" src="docs/assets/lamina-banner-light.svg" width="680" />
  </picture>
</p>

<p align="center">
  <strong>Local 6-stem audio separation, Dettato HD transcription, guitar tablature, piano roll editor, and synced lyrics studio — zero cloud, zero TensorFlow.</strong>
</p>

<p align="center">
  <strong>English</strong> &#183; <a href="./README.ko.md">한국어</a>
</p>

<p align="center">
  <a href="https://github.com/zxlxn/lamina/releases/latest">
    <img src="https://img.shields.io/badge/Download_for_macOS-Apple_Silicon_.dmg-0F172A?style=for-the-badge&amp;logo=apple&amp;logoColor=5EEAD4" alt="Download for macOS (Apple Silicon .dmg)" />
  </a>
  &nbsp;
  <a href="https://github.com/zxlxn/lamina/releases/latest">
    <img src="https://img.shields.io/badge/Download_for_Windows-x64_.exe-0F172A?style=for-the-badge&amp;logo=windows&amp;logoColor=7DD3FC" alt="Download for Windows (x64 .exe)" />
  </a>
</p>

<p align="center">
  <a href="https://github.com/zxlxn/lamina/releases/latest"><img src="https://img.shields.io/github/v/release/zxlxn/lamina?style=flat-square&amp;label=Release&amp;color=54BEFA&amp;labelColor=0F172A" alt="Latest Release" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F172A?style=flat-square" alt="MIT License" /></a>
  <img src="https://img.shields.io/badge/Tauri-v2-1E293B?style=flat-square&amp;logo=tauri&amp;logoColor=54BEFA" alt="Tauri v2" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-334155?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/React%2018-TypeScript-0F172A?style=flat-square&amp;logo=react&amp;logoColor=7DD3FC" alt="React 18 TypeScript" />
  <img src="https://img.shields.io/badge/PyTorch-MPS%20%C2%B7%20CUDA-334155?style=flat-square&amp;logo=pytorch&amp;logoColor=white" alt="PyTorch MPS CUDA" />
  <img src="https://img.shields.io/badge/TensorFlow-Zero-2FD9C1?style=flat-square&amp;labelColor=0F172A" alt="Zero TensorFlow" />
  <img src="https://img.shields.io/badge/i18n-KO%20%C2%B7%20JA%20%C2%B7%20EN-8194F8?style=flat-square&amp;labelColor=0F172A" alt="KO JA EN" />
</p>

<p align="center">
  <a href="#download">Download</a> &#183;
  <a href="#features">Features</a> &#183;
  <a href="#architecture">Architecture</a> &#183;
  <a href="#dev-quick-start">Dev Quick Start</a> &#183;
  <a href="#license">License</a>
</p>

</div>

---

## Download

| Platform | Installer | Hardware Acceleration | Release |
| --- | --- | --- | --- |
| **macOS** (Apple Silicon `arm64`) | `.dmg` | PyTorch **MPS** + ONNX Runtime CPU | [Download macOS (.dmg)](https://github.com/zxlxn/lamina/releases/latest) |
| **Windows** (64-bit `x64`) | `.exe` / `.msi` | PyTorch **CUDA (`cu124`)** (auto-detected via `nvidia-smi`) or CPU | [Download Windows (.exe)](https://github.com/zxlxn/lamina/releases/latest) |

- **Zero Manual Python Setup**: On first launch, the Tauri v2 desktop app automatically acquires standalone [`uv`](https://github.com/astral-sh/uv), provisions Python 3.11, installs hardware-matched PyTorch and audio/score packages with a live progress bar, downloads `nmp.onnx`, and caches `env_stamp.json` so subsequent launches start in **1–2 seconds**. App updates preserve existing ~2 GB `torch`/`torchaudio` wheels via pinned constraints.
- **Selective In-App Updater**: Checks GitHub Releases quietly in the background and shows a non-intrusive notification bar (`Update` / `Later`) without interrupting active studio sessions.
- **First-Run OS Tip (Unsigned Builds)**: On macOS, if Gatekeeper blocks opening, run `xattr -cr /Applications/Lamina.app` (or right-click → **Open**). On Windows SmartScreen, click **More info → Run anyway**.

---

## Features

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>1. 6-Stem Separation &amp; Zero-Wait Mixer</strong><br />
      Separates <code>Vocals</code>, <code>Drums</code>, <code>Bass</code>, <code>Guitar</code>, <code>Piano</code>, and <code>Other</code> using stable <code>HTDemucs 6s</code> by default (with experimental <code>BS-RoFormer-SW</code> available in Settings &rarr; Beta), conservative level-based vocal/piano presence preservation, and two-stage BPM / Beat Grid / Bar Downbeat (<code>Beat This!</code>) / Key analysis (with manual popover adjustment). Plays original audio immediately and hot-swaps seamlessly to the 6-channel WebAudio mixer with <code>0–150%</code> faders, Mute/Solo, and 320 kbps MP3/WAV export.
    </td>
    <td width="50%" valign="top">
      <strong>2. Specialist MIDI Routing &amp; Guitar Chord Prior</strong><br />
      Routes each instrument to its specialist MIT/Apache engine: <code>TorchFCPE</code> monophonic F0 contour for vocals, bass, and First Guitar solo cross-correction; optional <code>hf-midi-transcription</code> (<code>guitar-gaps.pth</code>) for clean/acoustic guitar; and <code>Dettato × Basic Pitch</code> with overtone suppression for distorted electric guitar. Combines 3-layer First/Second Guitar separation, Guitar Chord Prior voicing rescoring (keeping <code>maj7</code>/<code>sus4</code>/<code>add9</code> tensions), and a 1-click <code>Single Guitar | First &amp; Second</code> tab toggle.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>3. Interactive Score/Tab, Piano Roll &amp; Pause/Cancel Control</strong><br />
      Renders beat-aligned <code>alphaTab</code> tablature with a Viterbi DP fretboard optimizer (auto-detecting Standard / Eb / Drop D tuning) and Light / Dark theme synchronization. Supports multi-select editing in Canvas Piano Roll, <code>smplr</code> auditioning, chunk-checkpointed <strong>Pause / Resume</strong>, instant worker termination on <strong>Stop</strong>, and atomic <code>.mid</code> / DAW <code>.zip</code> exports.
    </td>
    <td width="50%" valign="top">
      <strong>4. Catalog Search, Artwork &amp; LRCLIB Lyrics</strong><br />
      Searches Apple iTunes Search/Lookup (<code>KR/JP/US</code> auto-country) with Song/Album/Artist drill-down and resolves studio audio via <code>ytmusicapi</code> / <code>yt-dlp</code> (plus direct URL paste). Loads 600&#215;600 artwork and <code>lrclib.net</code> timestamped <code>.lrc</code> lyrics with center auto-scroll and click-to-seek navigation.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>5. Instant Library &amp; <code>.lamina</code> Share Bundles</strong><br />
      Reopens cached stems, MIDI, <code>notes.json</code>, covers, and lyrics in ~0.5s via the slide-over Library drawer and exports/imports self-contained <code>.lamina</code> ZIP bundles (Opus 192k or MP3 320k + edited MIDI + analysis) for instant playback without re-analyzing. Enforces <code>MAX_CONCURRENT_JOBS = 1</code> FIFO queuing with ETA countdown and <strong>Run now</strong> preemption.
    </td>
    <td width="50%" valign="top">
      <strong>6. Native Desktop App &amp; Apple Neutral Charcoal Dark Mode</strong><br />
      Tauri v2 shell isolates all writable data inside OS <code>app_data_dir</code>, spawns FastAPI on an ephemeral port, cleans up child process trees on exit, provides trilingual <strong>KO / JA / EN</strong> Light, Neutral Charcoal Dark, and System themes alongside performance, storage, and Beta settings, and checks GitHub Releases optionally via <code>tauri-plugin-updater</code>.
    </td>
  </tr>
</table>

---

## Architecture

```text
+-----------------------------------------------------------------------------------+
| Tauri v2 Thin Shell (macOS .app / Windows .exe)                                   |
|  * First-Run uv Auto-Bootstrap (Python 3.11 -> PyTorch MPS/CUDA/CPU -> nmp.onnx)  |
|  * env_stamp.json Fast Start (1-2s) + Ephemeral Port + Process-Group Cleanup      |
|  * Selective Auto-Updater (latest.json -> optional download & relaunch)           |
+-----------------------------------------------------------------------------------+
                                          |
                                          v
  [ Catalog Search (iTunes/YT) ]        [ Local Audio: WAV / MP3 / FLAC / M4A ]
                  \                                       /
                   '--------------.       .--------------'
                                  v       v
                   FastAPI Upload + SHA-256 Content Cache
                     |                                |
      Zero-Wait (<3s)|                                | Isolated Spawn Queue
      Original Audio |                                | (MAX_CONCURRENT_JOBS = 1)
      + 600px Cover  |                                v
      + LRCLIB .lrc  |                    6-Stem Separation (BS-RoFormer-SW / HTDemucs 6s)
                     |                    -> Stage-2 BPM / Beat-Grid / Key & Presence Check
                     |                                |
                     |             +------------------+------------------+
                     |             |                                     |
                     |             v                                     v
                     |      6 WAV Stems                       Dettato HD (30s chunks)
                     |    (hot-swap preserving             × Basic Pitch ONNX Ensemble
                     |     playback timestamp)             + Guitar 75Hz-5.5kHz Filter
                     |                                     + 3-Zone First/Second Guitar
                     |                                     + Pause/Resume Checkpoints
                     |                                                   |
                     +---------------------.      .----------------------'
                                           v      v
        +------------------+------------------+------------------+------------------+
        | 6-Ch WebAudio    | alphaTab Score   | Canvas Piano     | .lamina Bundles  |
        | Mixer + 320k MP3 | & Viterbi DP Tab | Roll + smplr     | + Multitrack MID |
        | Export           | Viewer           | Editor           | + 6-Stem DAW.ZIP |
        +------------------+------------------+------------------+------------------+
```

| Layer | Technologies |
| --- | --- |
| **Desktop Shell** | Tauri v2, Rust (`uv` incremental bootstrap + `torch` constraints, `env_stamp.json`, `tauri-plugin-updater`, `tauri-plugin-process`) |
| **Backend API** | FastAPI, Pydantic v2, Uvicorn (`--reload-exclude 'tmp/*'`) |
| **Orchestration & Cache** | Python `multiprocessing` (`spawn`) workers, checkpoint Pause/Resume & fast Cancel, `MAX_CONCURRENT_JOBS = 1` FIFO queue, SHA-256 disk cache |
| **Separation & DSP** | PyTorch, torchaudio, Demucs (`htdemucs_6s`), `audio-separator` (`BS-RoFormer-SW`), `beat-this` (MIT), librosa, scipy, soundfile, `static-ffmpeg` |
| **MIDI & Tab Engine** | `torchfcpe` (MIT), `hf-midi-transcription` (optional MIT), `dettato`, `onnxruntime` (CUDA / DirectML / CPU), `pretty_midi`, chord prior + Viterbi fretboard optimizer + AlphaTex |
| **Catalog & Lyrics** | Apple iTunes Search/Lookup API, `ytmusicapi`, `yt-dlp`, `lrclib.net` |
| **Frontend Studio** | React 18, TypeScript, Vite, WebAudio API (`StemMixerEngine`), `smplr`, `@coderline/alphatab`, HTML5 Canvas, Light / Neutral Charcoal Dark themes |

---

## Dev Quick Start

Running directly from source in Web Dev Mode remains 100% supported alongside desktop builds.

### Prerequisites

- **Python 3.11**
- **Node.js 18+** (`npm`)
- **FFmpeg & FFprobe** on `PATH` (`brew install ffmpeg` on macOS, `sudo apt install ffmpeg` on Linux, `winget install Gyan.FFmpeg` on Windows)
- **Rust toolchain** *(optional, only required for local `cargo` / Tauri desktop builds)*

### macOS (Apple Silicon) & Linux

```bash
git clone https://github.com/zxlxn/lamina.git && cd lamina
./scripts/setup.sh     # Creates .venv, installs Python + npm deps, fetches optional nmp.onnx
./scripts/start.sh     # Starts FastAPI (:8000) & Vite (:5173) — open http://localhost:5173
```

### Windows (NVIDIA CUDA / CPU)

```bat
git clone https://github.com/zxlxn/lamina.git && cd lamina
py -3.11 -m venv .venv && .venv\Scripts\activate
pip install --upgrade pip && pip install -r backend\requirements.txt && npm --prefix frontend install
python backend\scripts\download_basic_pitch_onnx.py
scripts\start.bat
```

### Server & Cache Management Scripts

| Script | Platform | Purpose |
| --- | --- | --- |
| [`scripts/setup.sh`](./scripts/setup.sh) | macOS / Linux | One-time dev environment setup (`.venv`, pip packages, `npm install`, `nmp.onnx`) |
| [`scripts/start.sh`](./scripts/start.sh) | macOS / Linux | Clears ports `8000`/`5173`, launches backend + frontend, cleans up on `Ctrl+C` |
| [`scripts/stop.sh`](./scripts/stop.sh) | macOS / Linux | Safely terminates active Uvicorn, Vite, and spawned worker processes |
| [`scripts/clean-cache.sh`](./scripts/clean-cache.sh) | macOS / Linux | Verifies servers are stopped, then clears `tmp/` and reports freed disk space |
| [`scripts/start.bat`](./scripts/start.bat) | Windows | Launches FastAPI backend window and Vite frontend dev server |
| [`scripts/clean-cache.bat`](./scripts/clean-cache.bat) | Windows | Verifies ports `8000`/`5173` are idle, then clears `tmp\` runtime directories |

For signing keys, GitHub Secrets, and tagged desktop release builds, see [`docs/RELEASE.md`](./docs/RELEASE.md).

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
├── .github/workflows/
│   └── release-desktop.yml # macOS arm64 & Windows x64 Tauri v2 release matrix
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
│   ├── public/             # lamina-logo.png, favicon.svg, Bravura fonts & AOSP Sonivox soundfonts
│   └── src/
│       ├── audio/          # Synchronized 6-stem WebAudio engine + smplr MIDI synth
│       ├── components/     # BootstrapScreen, UpdateBanner, FloatingHeader, LibraryDrawer, StemSidebar, ScoreTabViewer, PianoRollEditor, LyricsViewer
│       ├── desktop/        # Tauri runtime detection, IPC wrappers, resolveApiUrl()
│       └── i18n/           # ko.ts, ja.ts, en.ts
├── src-tauri/
│   ├── src/                # lib.rs, main.rs, bootstrap.rs (uv stream), backend.rs (process manager)
│   ├── icons/              # Generated PNG, macOS .icns, Windows .ico suite
│   ├── Cargo.toml
│   └── tauri.conf.json
├── scripts/                # Brand icon generator + macOS/Linux/Windows dev scripts
└── docs/
    ├── RELEASE.md          # Signing key, GitHub Secrets, and release tag guide
    ├── assets/             # Light & dark SVG README hero banners
    └── screenshots/        # Documentation screenshots directory
```

</details>

<details>
<summary><strong>API Endpoints Summary</strong></summary>

| Group | Endpoints |
| --- | --- |
| **Uploads** | `POST /api/uploads` (fast header metadata probe + SHA-256 deduplication) |
| **Jobs & Queue** | `POST /api/jobs` · `GET /api/jobs` · `GET /api/jobs/{job_id}` · `POST /api/jobs/{job_id}/pause` · `POST /api/jobs/{job_id}/resume` · `POST /api/jobs/{job_id}/cancel` · `POST /api/jobs/{job_id}/prioritize` |
| **Audio & Mixdown** | `GET /api/audio/{sha256}/original` · `GET /api/audio/{sha256}/stems/{track}` · `GET /api/audio/{sha256}/download/{track}` · `POST /api/audio/{sha256}/export-mix` · `PATCH /api/tracks/{sha256}/analysis` |
| **MIDI, Tab & DAW Pack** | `GET /api/midi/{job_id}/notes` · `PATCH /api/midi/{job_id}/notes` · `GET /api/midi/{job_id}/alphatex` · `GET /api/midi/{sha256}/download/all-multitrack` · `GET /api/midi/{sha256}/export-daw-pack` |
| **Catalog & Lyrics** | `GET /api/catalog/suggestions` · `GET /api/catalog/search` · `GET /api/catalog/album/{id}` · `GET /api/catalog/artist/{id}` · `POST /api/catalog/import` · `GET /api/catalog/enrichment/{sha256}` |
| **Library & Bundles** | `GET /api/library` · `POST /api/library/{sha256}/open` · `DELETE /api/library/{sha256}` · `GET /api/library/{sha256}/export-bundle` · `POST /api/library/import-bundle` |
| **System & Cache** | `GET /api/system/hardware` · `PATCH /api/system/settings` · `POST /api/system/cache/clear` |

</details>

<details>
<summary><strong>Optional Configuration &amp; Verification</strong></summary>

- **RoFormer separation engine** (kept in a separate requirements file to avoid dependency conflicts):
  ```bash
  .venv/bin/pip install -r backend/requirements-roformer.txt
  ```
- **Environment variables** (`LAMINA_` prefix; injected automatically under `app_data_dir` in Desktop builds):
  - `LAMINA_TMP_DIR` — storage path for uploads, cache, jobs, exports (default `./tmp`)
  - `LAMINA_FFMPEG_BIN` / `LAMINA_FFPROBE_BIN` — custom FFmpeg binary paths
  - `LAMINA_BASIC_PITCH_ONNX_PATH` — custom `nmp.onnx` path (default `~/.cache/lamina/models/nmp.onnx`)
- **Automated Verification**:
  ```bash
  .venv/bin/pytest -v -m "not integration" backend/tests
  npm --prefix frontend run build
  cargo check --manifest-path src-tauri/Cargo.toml
  ```

</details>

<details>
<summary><strong>Third-Party Open-Source Credits</strong></summary>

- **Tauri v2** (MIT / Apache-2.0) &amp; **uv** (`astral-sh/uv`, MIT / Apache-2.0)
- **PyTorch &amp; torchaudio** (BSD-3-Clause)
- **BS-RoFormer-SW** (`audio-separator`, MIT) &amp; **Demucs** (`htdemucs_6s`, MIT)
- **Beat This!** (`CPJKU/beat_this`, MIT) &amp; **TorchFCPE** (MIT)
- **hf-midi-transcription** (`guitar-gaps.pth`, MIT)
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
