<div align="center">

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/lamina-banner-dark.svg" />
    <source media="(prefers-color-scheme: light)" srcset="docs/assets/lamina-banner-light.svg" />
    <img alt="Lamina" src="docs/assets/lamina-banner-light.svg" width="680" />
  </picture>
</p>

<p align="center">
  <strong>로컬 6스템 음원 분리 · Dettato HD 채보 · 인터랙티브 기타 타브 &amp; 피아노롤 · 싱크 가사 스튜디오 — Zero Cloud, Zero TensorFlow.</strong>
</p>

<p align="center">
  <a href="./README.md">English</a> &#183; <strong>한국어</strong>
</p>

<p align="center">
  <a href="https://github.com/zxlxn/lamina/releases/latest">
    <img src="https://img.shields.io/badge/Download_for_macOS-Apple_Silicon_.dmg-0F172A?style=for-the-badge&amp;logo=apple&amp;logoColor=5EEAD4" alt="macOS용 다운로드 (Apple Silicon .dmg)" />
  </a>
  &nbsp;
  <a href="https://github.com/zxlxn/lamina/releases/latest">
    <img src="https://img.shields.io/badge/Download_for_Windows-x64_.exe-0F172A?style=for-the-badge&amp;logo=windows&amp;logoColor=7DD3FC" alt="Windows용 다운로드 (x64 .exe)" />
  </a>
</p>

<p align="center">
  <a href="https://github.com/zxlxn/lamina/releases/latest"><img src="https://img.shields.io/github/v/release/zxlxn/lamina?style=flat-square&amp;label=Release&amp;color=54BEFA&amp;labelColor=0F172A" alt="최신 릴리스" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/License-MIT-0F172A?style=flat-square" alt="MIT 라이선스" /></a>
  <img src="https://img.shields.io/badge/Tauri-v2-1E293B?style=flat-square&amp;logo=tauri&amp;logoColor=54BEFA" alt="Tauri v2" />
  <img src="https://img.shields.io/badge/Python-3.11%2B-334155?style=flat-square&amp;logo=python&amp;logoColor=white" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/React%2018-TypeScript-0F172A?style=flat-square&amp;logo=react&amp;logoColor=7DD3FC" alt="React 18 TypeScript" />
  <img src="https://img.shields.io/badge/PyTorch-MPS%20%C2%B7%20CUDA-334155?style=flat-square&amp;logo=pytorch&amp;logoColor=white" alt="PyTorch MPS CUDA" />
  <img src="https://img.shields.io/badge/TensorFlow-Zero-2FD9C1?style=flat-square&amp;labelColor=0F172A" alt="Zero TensorFlow" />
  <img src="https://img.shields.io/badge/i18n-KO%20%C2%B7%20JA%20%C2%B7%20EN-8194F8?style=flat-square&amp;labelColor=0F172A" alt="KO JA EN" />
</p>

<p align="center">
  <a href="#다운로드">다운로드</a> &#183;
  <a href="#주요-기능">주요 기능</a> &#183;
  <a href="#아키텍처">아키텍처</a> &#183;
  <a href="#개발자-실행">개발자 실행</a> &#183;
  <a href="#라이선스">라이선스</a>
</p>

</div>

---

## 다운로드

| 플랫폼 | 설치 파일 | 하드웨어 가속 | 다운로드 |
| --- | --- | --- | --- |
| **macOS** (Apple Silicon `arm64`) | `.dmg` | PyTorch **MPS** + ONNX Runtime CPU | [macOS (.dmg) 다운로드](https://github.com/zxlxn/lamina/releases/latest) |
| **Windows** (64-bit `x64`) | `.exe` / `.msi` | PyTorch **CUDA (`cu124`)** (`nvidia-smi` 자동 감지) 또는 CPU | [Windows (.exe) 다운로드](https://github.com/zxlxn/lamina/releases/latest) |

- **수동 Python 설정 제로**: 데스크톱 앱을 처음 실행하면 내장 Tauri v2 부트스트랩이 [`uv`](https://github.com/astral-sh/uv)를 자동 확보해 Python 3.11, OS/GPU 맞춤형 PyTorch(MPS/CUDA/CPU), 오디오·악보 패키지 및 `nmp.onnx` 모델을 실시간 진행 바와 함께 설치합니다. 이후 실행부터는 `env_stamp.json` 검증으로 **1~2초** 만에 스튜디오가 열리며, 앱 업데이트 시에도 기존 ~2GB `torch`/`torchaudio` 패키지를 재설치하지 않고 증분 동기화합니다.
- **선택적 인앱 업데이트 알림**: 작업 중인 스튜디오를 강제 종료하지 않고 백그라운드에서 새 버전을 확인한 뒤, 우측 상단 알림 배너(`업데이트` / `나중에`)로 원할 때만 업데이트합니다.
- **미서명 앱 첫 실행 안내**: macOS에서 Gatekeeper 경고가 뜨면 `xattr -cr /Applications/Lamina.app` 실행(또는 우클릭 → **열기**)으로 허용하고, Windows SmartScreen에서는 **추가 정보 → 실행**을 선택하세요.

---

## 주요 기능

<table>
  <tr>
    <td width="50%" valign="top">
      <strong>1. 고품질 6스템 음원 분리 &amp; 지연 없는 믹서</strong><br />
      안정적인 기본 엔진 <code>HTDemucs 6s</code>(설정 &rarr; 베타에서 실험적 <code>BS-RoFormer-SW</code> 전환 지원)로 <code>Vocals</code>, <code>Drums</code>, <code>Bass</code>, <code>Guitar</code>, <code>Piano</code>, <code>Other</code>를 분리하고 보수적 보컬·피아노 활성 판별과 2단계 BPM · <code>Beat This!</code> 다운비트(마디 1박) · Key 분석(헤더 팝오버 수동 보정)을 수행합니다. 업로드 직후 원곡을 먼저 재생하다가 6채널 믹서(Mute/Solo, 320kbps MP3/WAV MR 저장)로 매끄럽게 전환됩니다.
    </td>
    <td width="50%" valign="top">
      <strong>2. 악기별 전문 모델 분업 &amp; 기타 코드 사전 재채점</strong><br />
      보컬·베이스 및 퍼스트 기타 솔로 교차 보정에는 단음 초정밀 <code>TorchFCPE</code>를, 클린·어쿠스틱 기타에는 선택형 <code>hf-midi-transcription</code>(<code>guitar-gaps.pth</code>)을, 디스토션 일렉기타에는 <code>Dettato × Basic Pitch</code> 앙상블과 유령 배음 억제를 적용합니다. 3계층 퍼스트/세컨드 분리, 기타 코드 사전 재채점(<code>maj7</code>/<code>sus4</code>/<code>add9</code> 보존) 및 재분석 없는 <code>단일 기타 | 퍼스트·세컨드</code> 1클릭 전환을 지원합니다.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>3. 인터랙티브 타브/피아노롤 &amp; 일시정지·중단 제어</strong><br />
      Viterbi DP 운지 최적화(Standard / Eb / Drop D 자동 튜닝 감지)가 적용된 <code>alphaTab</code> 악보와 라이트·다크 테마 연동 Canvas 피아노롤을 제공합니다. 청크 체크포인트 기반 <strong>일시정지 / 이어하기</strong>, 즉시 <strong>중단</strong>, 편집 후 <code>.mid</code> 및 DAW <code>.zip</code> 패키지 원자적 재생성을 지원합니다.
    </td>
    <td width="50%" valign="top">
      <strong>4. 곡 검색 · 공식 앨범 커버 · LRCLIB 싱크 가사</strong><br />
      Apple iTunes Search/Lookup(<code>KR/JP/US</code> 자동 지역 선택) 기반 곡·앨범·아티스트 검색/드릴다운과 <code>ytmusicapi</code> / <code>yt-dlp</code> 음원 매칭(직접 URL 지원)을 결합했습니다. 공식 600&#215;600 커버 아트와 <code>lrclib.net</code> 타임스탬프 가사(중앙 자동 스크롤·클릭 이동)를 자동 캐싱합니다.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <strong>5. 0.5초 보관함 &amp; <code>.lamina</code> 공유 번들</strong><br />
      보관함 드로어에서 완료된 곡을 0.5초 만에 다시 열고, 분리된 스템·편집된 MIDI·보정 BPM/Key·가사·커버가 담긴 <code>.lamina</code> 공유 파일(Opus 192k / MP3 320k)을 내보내 재분석 없이 바로 열 수 있습니다. <code>MAX_CONCURRENT_JOBS = 1</code> 큐에서 ETA 카운트다운과 우선 실행을 제공합니다.
    </td>
    <td width="50%" valign="top">
      <strong>6. 네이티브 데스크톱 앱 &amp; 라이트 · 무채색 다크모드</strong><br />
      Tauri v2 셸이 모든 쓰기 경로를 OS <code>app_data_dir</code>로 격리하고 동적 로컬 포트에 FastAPI를 실행하며 종료 시 프로세스 트리를 깔끔하게 정리합니다. <strong>KO / JA / EN</strong> 다국어 UI, 라이트 · 순수 무채색(Apple Neutral Charcoal) 다크 · 시스템 테마, 베타 설정 및 선택적 업데이트 알림을 제공합니다.
    </td>
  </tr>
</table>

---

## 아키텍처

```text
+-----------------------------------------------------------------------------------+
| Tauri v2 Thin Shell (macOS .app / Windows .exe)                                   |
|  * 최초 실행 uv 자동 부트스트랩 (Python 3.11 -> PyTorch MPS/CUDA/CPU -> nmp.onnx) |
|  * env_stamp.json 고속 기동 (1-2초) + 동적 로컬 포트 + 종료 시 프로세스 트리 정리 |
|  * 선택적 자동 업데이트 알림 (latest.json -> 원할 때만 다운로드 & 재시작)         |
+-----------------------------------------------------------------------------------+
                                          |
                                          v
  [ 곡 카탈로그 검색 (iTunes/YT) ]      [ 로컬 음원: WAV / MP3 / FLAC / M4A ]
                  \                                       /
                   '--------------.       .--------------'
                                  v       v
                   FastAPI 업로드 + SHA-256 콘텐츠 캐시
                     |                                |
      3초 즉시 재생  |                                | 격리 Spawn 워커 큐
      원곡 스트리밍  |                                | (MAX_CONCURRENT_JOBS = 1)
      + 600px 커버   |                                v
      + LRCLIB 가사  |                    6-Stem 분리 (BS-RoFormer-SW / HTDemucs 6s)
                     |                    -> 2단계 BPM · 비트 그리드 · Key & 블리드 판별
                     |                                |
                     |             +------------------+------------------+
                     |             |                                     |
                     |             v                                     v
                     |      6개 스템 WAV                      Dettato HD (30초 청크)
                     |    (재생 위치 유지하며               × Basic Pitch ONNX 앙상블
                     |     6채널 믹서 전환)                + 기타 75Hz-5.5kHz 필터
                     |                                     + 3-Zone 퍼스트/세컨드 분리
                     |                                     + 일시정지/이어하기 체크포인트
                     |                                                   |
                     +---------------------.      .----------------------'
                                           v      v
        +------------------+------------------+------------------+------------------+
        | 6채널 WebAudio   | alphaTab 악보    | 캔버스 피아노롤  | .lamina 공유 파일|
        | 믹서 & 320k MP3  | & Viterbi DP 타브| & smplr 악보음   | + 멀티트랙 .MID  |
        | 내보내기         | 뷰어             | 편집기           | + 6스템 DAW .ZIP |
        +------------------+------------------+------------------+------------------+
```

| 계층 | 사용 기술 |
| --- | --- |
| **데스크톱 셸** | Tauri v2, Rust (`uv` 증분 부트스트랩 + `torch` 핀 고정, `env_stamp.json`, `tauri-plugin-updater`, `tauri-plugin-process`) |
| **백엔드 API** | FastAPI, Pydantic v2, Uvicorn (`--reload-exclude 'tmp/*'`) |
| **작업 큐 · 캐시** | Python `multiprocessing` (`spawn`) 격리 워커, 일시정지 체크포인트 & 즉시 중단, `MAX_CONCURRENT_JOBS = 1` FIFO 큐, SHA-256 디스크 캐시 |
| **오디오 분리 · 분석** | PyTorch, torchaudio, Demucs (`htdemucs_6s`), `audio-separator` (`BS-RoFormer-SW`), `beat-this` (MIT), librosa, scipy, soundfile, `static-ffmpeg` |
| **MIDI · 타브 엔진** | `torchfcpe` (MIT), `hf-midi-transcription` (선택 MIT), `dettato`, `onnxruntime` (CUDA / DirectML / CPU), `pretty_midi`, 코드 사전 재채점 + Viterbi DP + AlphaTex |
| **검색 · 가사 연동** | Apple iTunes Search/Lookup API, `ytmusicapi`, `yt-dlp`, `lrclib.net` |
| **프론트엔드 스튜디오** | React 18, TypeScript, Vite, WebAudio API (`StemMixerEngine`), `smplr`, `@coderline/alphatab`, HTML5 Canvas, 라이트 · 무채색 다크 테마 |

---

## 개발자 실행

웹 개발 모드(Web Dev Mode)로 소스에서 직접 실행하는 방식도 100% 동일하게 지원됩니다.

### 사전 준비물

- **Python 3.11**
- **Node.js 18+** (`npm`)
- **FFmpeg &amp; FFprobe** (`PATH` 등록 필수: macOS `brew install ffmpeg`, Linux `sudo apt install ffmpeg`, Windows `winget install Gyan.FFmpeg`)
- **Rust 툴체인** *(선택: 로컬에서 `cargo` / Tauri 데스크톱 빌드를 직접 실행할 때만 필요)*

### macOS (Apple Silicon) &amp; Linux

```bash
git clone https://github.com/zxlxn/lamina.git && cd lamina
./scripts/setup.sh     # .venv 생성, Python + npm 의존성 설치, 선택형 nmp.onnx 다운로드
./scripts/start.sh     # 백엔드(:8000) & 프론트엔드(:5173) 동시 실행 — http://localhost:5173 접속
```

### Windows (NVIDIA CUDA / CPU)

```bat
git clone https://github.com/zxlxn/lamina.git && cd lamina
py -3.11 -m venv .venv && .venv\Scripts\activate
pip install --upgrade pip && pip install -r backend\requirements.txt && npm --prefix frontend install
python backend\scripts\download_basic_pitch_onnx.py
scripts\start.bat
```

### 서버 및 캐시 관리 스크립트

| 스크립트 | 운영체제 | 설명 |
| --- | --- | --- |
| [`scripts/setup.sh`](./scripts/setup.sh) | macOS / Linux | 최초 1회 개발 환경 설치 (`.venv`, pip 패키지, `npm install`, `nmp.onnx`) |
| [`scripts/start.sh`](./scripts/start.sh) | macOS / Linux | 포트 `8000`/`5173` 정리 후 백엔드·프론트엔드 동시 실행 (`Ctrl+C` 깔끔 종료) |
| [`scripts/stop.sh`](./scripts/stop.sh) | macOS / Linux | 실행 중인 Uvicorn, Vite 및 잔여 워커 프로세스 안전 종료 |
| [`scripts/clean-cache.sh`](./scripts/clean-cache.sh) | macOS / Linux | 서버 중단 여부 확인 후 `tmp/` 캐시 정리 및 확보 용량 출력 |
| [`scripts/start.bat`](./scripts/start.bat) | Windows | 백엔드 창 및 Vite 프론트엔드 개발 서버 동시 실행 |
| [`scripts/clean-cache.bat`](./scripts/clean-cache.bat) | Windows | 포트 `8000`/`5173` 유휴 확인 후 `tmp\` 런타임 디렉토리 정리 |

데스크톱 앱 서명 키 발급, GitHub Secrets 설정 및 태그 릴리스 절차는 [`docs/RELEASE.md`](./docs/RELEASE.md)를 참고하세요.

---

## 단축키 및 제어

| 영역 | 단축키 / 컨트롤 | 동작 |
| --- | --- | --- |
| **전역 재생** | `Space` | 원곡 스템 및 악보음 재생 / 일시정지 |
| **피아노롤 · 트랜스포트** | `F` | Playhead 자동 추적 토글 (수동 스크롤 시 자동 일시정지) |
| **트랙 믹서** | `1` – `6` | 보컬 · 드럼 · 베이스 · 기타 · 피아노 · 기타 악기 단독 듣기(Solo) 토글 |
| **모니터 모드** | `원곡` / `악보음` / `함께 듣기` | 좌측 믹서 M/S 연동, 자동 RMS 볼륨 매칭, 원곡↔악보음 밸런스 슬라이더 |
| **피아노롤 편집** | `Delete` / `Backspace` · `↑` / `↓` · `Cmd/Ctrl + Z` | 선택 노트 삭제, ±1 반음 이동, 실행 취소 (`저장` 시 악보·`.mid`·`.zip` 즉시 반영) |

---

## 스크린샷

UI 스크린샷을 [`docs/screenshots/`](./docs/screenshots/)에 저장한 뒤 아래 주석을 해제해 연결할 수 있습니다:

<!--
![스튜디오 믹서](docs/screenshots/studio-mixer.png)
![악보 & 타브 뷰어](docs/screenshots/score-tab.png)
![피아노롤 편집기](docs/screenshots/piano-roll.png)
![보관함 드로어](docs/screenshots/library-drawer.png)
-->

---

<details>
<summary><strong>프로젝트 폴더 구조</strong></summary>

```text
lamina/
├── .github/workflows/
│   └── release-desktop.yml # macOS arm64 & Windows x64 Tauri v2 자동 릴리스 워크플로
├── backend/
│   ├── app/
│   │   ├── api/            # uploads, jobs (+ cancel/prioritize), audio, midi, catalog, library
│   │   ├── services/
│   │   │   ├── separation/ # htdemucs_6s + RoFormer 엔진 추상화
│   │   │   ├── midi/       # Dettato HD, Basic Pitch ONNX/DSP, 드럼, 기타 분할, 클리너, 운지 최적화, 내보내기
│   │   │   ├── job_manager.py
│   │   │   ├── library_service.py
│   │   │   └── worker_tasks.py
│   │   ├── config.py
│   │   └── main.py
│   ├── scripts/download_basic_pitch_onnx.py
│   └── tests/              # pytest 단위 테스트 및 격리 워커 테스트
├── frontend/
│   ├── public/             # lamina-logo.png, favicon.svg, Bravura 악보 폰트 & AOSP Sonivox 사운드폰트
│   └── src/
│       ├── audio/          # 동기화 6채널 WebAudio 믹서 엔진 + smplr MIDI 신스 엔진
│       ├── components/     # BootstrapScreen, UpdateBanner, FloatingHeader, LibraryDrawer, StemSidebar, ScoreTabViewer, PianoRollEditor, LyricsViewer
│       ├── desktop/        # Tauri 런타임 감지, IPC 래퍼, resolveApiUrl()
│       └── i18n/           # ko.ts, ja.ts, en.ts
├── src-tauri/
│   ├── src/                # lib.rs, main.rs, bootstrap.rs (uv 실시간 스트리밍), backend.rs (프로세스 관리)
│   ├── icons/              # 생성된 PNG, macOS .icns, Windows .ico 아이콘 세트
│   ├── Cargo.toml
│   └── tauri.conf.json
├── scripts/                # 브랜드 아이콘 생성기 + macOS/Linux/Windows 개발 스크립트
└── docs/
    ├── RELEASE.md          # 서명 키 생성, GitHub Secrets, 릴리스 태그 가이드
    ├── assets/             # 라이트/다크 SVG README 히어로 배너
    └── screenshots/        # 스크린샷 배치 폴더
```

</details>

<details>
<summary><strong>API 엔드포인트 요약</strong></summary>

| 분류 | 엔드포인트 |
| --- | --- |
| **업로드** | `POST /api/uploads` (고속 헤더 프로브 + SHA-256 캐시 중복 제거) |
| **작업 큐 제어** | `POST /api/jobs` · `GET /api/jobs` · `GET /api/jobs/{job_id}` · `POST /api/jobs/{job_id}/pause` · `POST /api/jobs/{job_id}/resume` · `POST /api/jobs/{job_id}/cancel` · `POST /api/jobs/{job_id}/prioritize` |
| **오디오 · 믹스다운** | `GET /api/audio/{sha256}/original` · `GET /api/audio/{sha256}/stems/{track}` · `GET /api/audio/{sha256}/download/{track}` · `POST /api/audio/{sha256}/export-mix` · `PATCH /api/tracks/{sha256}/analysis` |
| **MIDI · 악보 · DAW 팩** | `GET /api/midi/{job_id}/notes` · `PATCH /api/midi/{job_id}/notes` · `GET /api/midi/{job_id}/alphatex` · `GET /api/midi/{sha256}/download/all-multitrack` · `GET /api/midi/{sha256}/export-daw-pack` |
| **검색 · 커버 · 가사** | `GET /api/catalog/suggestions` · `GET /api/catalog/search` · `GET /api/catalog/album/{id}` · `GET /api/catalog/artist/{id}` · `POST /api/catalog/import` · `GET /api/catalog/enrichment/{sha256}` |
| **보관함 · 공유 번들** | `GET /api/library` · `POST /api/library/{sha256}/open` · `DELETE /api/library/{sha256}` · `GET /api/library/{sha256}/export-bundle` · `POST /api/library/import-bundle` |
| **시스템 · 캐시** | `GET /api/system/hardware` · `PATCH /api/system/settings` · `POST /api/system/cache/clear` |

</details>

<details>
<summary><strong>선택 설정 및 검증 명령</strong></summary>

- **RoFormer 분리 엔진** (의존성 충돌 방지를 위해 별도 requirements로 분리됨):
  ```bash
  .venv/bin/pip install -r backend/requirements-roformer.txt
  ```
- **환경 변수 (`LAMINA_` 접두사; 데스크톱 앱에서는 `app_data_dir` 경로로 자동 주입)**:
  - `LAMINA_TMP_DIR` — 업로드·캐시·작업 저장 경로 (기본값 `./tmp`)
  - `LAMINA_FFMPEG_BIN` / `LAMINA_FFPROBE_BIN` — 사용자 지정 FFmpeg 실행 경로
  - `LAMINA_BASIC_PITCH_ONNX_PATH` — `nmp.onnx` 모델 경로 (기본값 `~/.cache/lamina/models/nmp.onnx`)
- **검증 명령**:
  ```bash
  .venv/bin/pytest -v -m "not integration" backend/tests
  npm --prefix frontend run build
  cargo check --manifest-path src-tauri/Cargo.toml
  ```

</details>

<details>
<summary><strong>오픈소스 서드파티 크레딧</strong></summary>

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
- **ytmusicapi** (MIT), **yt-dlp** (Unlicense), **Apple iTunes Search API**, **LRCLIB** (`lrclib.net`)

</details>

<details>
<summary><strong>면책 조항 — 개인 로컬 연습 및 학습용</strong></summary>

본 프로젝트는 **개인의 로컬 환경에서 악기 연습, 채보 연구, 음악 학습 목적으로만 사용하는 것을 전제**로 설계되었습니다. 모든 오디오 분리와 악보 변환은 사용자 로컬 기기에서 실행되며, 사용자가 불러오는 음원이나 링크에 대한 저작권법 및 각 플랫폼 이용약관 준수 책임은 사용자 본인에게 있습니다. 생성된 스템이나 음원을 무단 재배포하거나 상업적으로 이용하지 마십시오.

</details>

---

## 라이선스

[MIT License](./LICENSE) 조건에 따라 배포됩니다.
