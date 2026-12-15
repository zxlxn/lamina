# Lamina

로컬 풀곡 6트랙 스템 분리 · 정밀 MIDI 채보 · 인터랙티브 타브 악보 & 피아노롤 스튜디오.

[English Documentation](./README.md)

Lamina는 로컬 음원 파일이나 검색한 곡을 Apple Silicon(MPS) · CUDA · CPU 환경에서 6채널 실시간 스템 믹서, 기타/베이스 타브 악보, 편집 가능한 피아노롤, DAW 패키지로 한 번에 변환하는 로컬 음악 스튜디오입니다. 클라우드 전송이나 TensorFlow 의존성 없이 개인 Mac/PC에서 독립적으로 동작합니다.

---

## 주요 기능

### 1. 6스템 풀곡 분리 & 실시간 웹오디오 믹서
- **6악기 스템 분리**: Demucs `htdemucs_6s`를 저메모리 세그먼트 방식(`segment=7.8`, `shifts=1`, `overlap=0.25`)으로 실행하고 단계별 Apple Silicon MPS 메모리 캐시 정리를 수행합니다. (`backend/requirements-roformer.txt`를 통한 RoFormer 엔진 추상화 옵션 포함)
- **BPM / Key 자동 감지**: 원곡의 템포와 조성(`major`/`minor`)을 분석해 MIDI 박자 정렬, 키 보정, 악보 마디 그리드에 연동합니다.
- **지연 없는 즉시 스튜디오 진입**: 곡 업로드 또는 가져오기 직후 몇 초 만에 원곡 스트리밍 재생을 시작하며, 분리가 끝나면 현재 재생 위치를 유지한 채 6채널 스템 믹서로 자연스럽게 전환됩니다.
- **믹서 제어 & 커스텀 MR 추출**: 트랙별 볼륨(`0~150%`), 음소거(Mute), 단독 듣기(Solo), 파형 클릭 이동, 원클릭 `보컬 제거` / `기타 제거` 프리셋, 개별 스템 및 `ffmpeg` 기반 320kbps MP3 / WAV 커스텀 MR 다운로드(RFC 5987 UTF-8 한글/일본어 파일명 안전 지원)를 제공합니다.

### 2. Dettato HD 채보 & 퍼스트/세컨 기타 2트랙 분할
- **Dettato HD 메인 엔진 (`kobimusic/dettato`)**: 30초 오버랩 청킹과 `torch.inference_mode()` 기반 Stage 1 `transcriber` + Stage 2 `evidence` 정밀 채보를 실행하며, `-48 dBFS` 미만 무음 청크는 추론을 생략해 속도를 높입니다. (`other` 스템 및 고속 모드에서는 `basic_pitch` ONNX/DSP 폴백 지원)
- **기타 전용 디-디스토션 전·후처리**: 채보 전 `80 Hz ~ 3.5 kHz` 대역 제한 필터로 심벌 블리드와 고역 배음 노이즈를 억제하고, `40 ms` 이하 서스테인 단절 노트를 병합하며, 록·블루스 리프 왜곡을 막기 위해 기타·베이스의 기본 `key_snap`을 비활성화해 두었습니다.
- **3단계 리드/리듬 기타 정밀 분할 (`guitar_lead` / `guitar_rhythm`)**:
  1. 각 노트의 기음 대역 좌/중/우(`L/C/R`) 스테레오 패닝 에너지 비율 우선 분리
  2. 중앙 겹침 구간에서 고음역 단음 리드와 `50 ms` 이내 동시 화음·파워코드 리듬 분리
  3. 5프렛 초과 스팬 / 6음 초과 동시 발음 지판 충돌 해소
- **드럼 GM 변환 & 클리닝**: 대역별 에너지 기반 Kick/Snare/Hi-Hat(GM Ch.10) 생성, 고스트 노트(`50 ms`) 제거, `off | 1/8 | 1/16` 퀀타이즈, 통합 `all_multitrack.mid` 및 6스템+MIDI `.zip` DAW 패키지 내보내기를 지원합니다.

### 3. 인터랙티브 악보/타브 뷰어 & 캔버스 피아노롤 편집기
- **`alphaTab` 악보 · 타브 뷰어**: 기타 1/2 타브, 베이스 타브, 피아노, 보컬, 드럼 악보를 재생 위치에 맞춰 음표 단위 커서 보간으로 추적하며 마디 클릭 이동을 지원합니다.
- **Viterbi DP 지판 운지 최적화**: 순수 Python 동적 계획법으로 6현 기타(`E2–E4`)와 4현 베이스(`E1–G2`)의 손 이동 거리와 개방현 선호도를 반영한 `(string, fret)` 운지를 자동 배정합니다.
- **HTML5 Canvas 경량 피아노롤**: 다중 선택 삭제, 반음 이동, `guitar_lead` <-> `guitar_rhythm` 원클릭 트랙 이동, 실행 취소(`Undo`), `smplr` 사운드폰트 기반 실시간 미리듣기(원곡 대비 자동 RMS 볼륨 매칭)와 원자적 `PATCH` 저장을 통해 악보·다운로드 파일에 즉시 반영합니다.

### 4. 곡 검색 · 공식 앨범 커버 · LRCLIB 실시간 싱크 가사
- **하이브리드 카탈로그 검색**: Apple iTunes Search/Lookup(`KR/JP/US` 지역 자동 적용) 기반 곡/앨범/아티스트 검색·드릴다운과 `ytmusicapi` / `yt-dlp` 음원 매칭 및 직접 링크 가져오기를 지원합니다.
- **앨범 커버 & `.lrc` 싱크 가사**: 공식 600x600 커버 아트와 `lrclib.net` 타임스탬프 가사를 불러와 중앙 자동 스크롤 및 가사 클릭 이동을 제공합니다.

### 5. 즉시 열기 보관함 · 단일 활성 작업 큐 · 3개 국어 UI
- **0.5초 보관함 복원**: 상단 헤더의 독립 `보관함` 드로어에서 완료된 곡의 스템·MIDI·커버·가사를 재계산 없이 바로 엽니다.
- **단일 활성 작업 큐 (`MAX_CONCURRENT_JOBS = 1`)**: CPU/MPS 과부하를 막기 위해 동시에 한 곡씩만 처리하고 나머지는 자동 대기열(`queued`)에 두며, 실시간 진행률·청크 실측 ETA·`우선 실행`(안전 선점 후 자동 재개)·`취소`를 제어할 수 있습니다.
- **한국어 / 일본어 / 영어 (`KO / JA / EN`)**: 브라우저 언어 자동 감지, 무새로고침 전환, Apple Liquid Glass 플로팅 스튜디오 UI를 제공합니다.

---

## 기술 스택 & 구조

| 구분 | 사용 기술 |
| --- | --- |
| **백엔드 API** | FastAPI, Pydantic v2, Uvicorn (`--reload-exclude 'tmp/*'`) |
| **작업 큐 · 캐시** | Python `multiprocessing` (`spawn`) 격리 워커, `MAX_CONCURRENT_JOBS = 1` FIFO 대기열, SHA-256 캐시 |
| **오디오 분리 · 분석** | PyTorch, torchaudio, Demucs (`htdemucs_6s`), librosa, scipy, soundfile, ffmpeg/ffprobe |
| **MIDI · 타브 변환** | `dettato`, `onnxruntime` (CoreML / CPU), `pretty_midi`, Viterbi DP 운지 최적화, AlphaTex 빌더 |
| **검색 · 커버 · 가사** | Apple iTunes Search/Lookup API, `ytmusicapi`, `yt-dlp`, `lrclib.net` |
| **프론트엔드 스튜디오** | React 18, TypeScript, Vite, WebAudio API (`StemMixerEngine`), `smplr`, `@coderline/alphatab`, HTML5 Canvas |

```text
lamina/
├── backend/
│   ├── app/
│   │   ├── api/            # FastAPI 라우터 (uploads, jobs, audio, midi, catalog, library)
│   │   ├── services/
│   │   │   ├── separation/ # htdemucs_6s + RoFormer 추상화
│   │   │   ├── midi/       # Dettato HD, Basic Pitch ONNX/DSP, 드럼, 기타 분할, 클리너, 운지 최적화, 내보내기
│   │   │   ├── job_manager.py
│   │   │   ├── library_service.py
│   │   │   └── worker_tasks.py
│   │   ├── config.py
│   │   └── main.py
│   ├── scripts/download_basic_pitch_onnx.py
│   └── tests/              # pytest 단위 테스트 및 통합 테스트
├── frontend/
│   ├── public/             # Bravura 악보 폰트 및 AOSP Sonivox 사운드폰트
│   └── src/
│       ├── audio/          # 6채널 WebAudio 믹서 엔진 + smplr MIDI 신스 엔진
│       ├── components/     # 헤더, 보관함 드로어, 사이드바, 악보 뷰어, 피아노롤, 가사 뷰어 등
│       └── i18n/           # ko.ts, ja.ts, en.ts
├── scripts/                # macOS/Linux/Windows 설치 · 실행 · 종료 · 캐시 정리 스크립트
└── docs/screenshots/       # 스크린샷 이미지 배치 폴더
```

---

## 빠른 시작

### 사전 준비물
- **Python 3.11**
- **Node.js 18+** (`npm` 포함)
- **FFmpeg & FFprobe** (`PATH` 등록 필수: macOS `brew install ffmpeg`, Ubuntu/Debian `sudo apt install ffmpeg`, Windows `winget install Gyan.FFmpeg`)

### macOS (Apple Silicon) & Linux

1. **최초 1회 설치** (`.venv` 생성, Python/Node 패키지 설치, 선택형 `nmp.onnx` 다운로드):
   ```bash
   ./scripts/setup.sh
   ```
2. **백엔드 & 프론트엔드 동시 실행** (프론트엔드 `:5173`, 백엔드 `:8000`):
   ```bash
   ./scripts/start.sh
   ```
   브라우저에서 [http://localhost:5173](http://localhost:5173) 으로 접속하며, `Ctrl+C`로 두 서버를 깔끔하게 종료할 수 있습니다.
3. **추가 서버 관리 스크립트**:
   ```bash
   ./scripts/stop.sh         # 실행 중인 백엔드, 프론트엔드 및 워커 프로세스 안전 종료
   ./scripts/clean-cache.sh  # 서버 종료 확인 후 tmp/ 캐시 및 작업 파일 정리
   ```

### Windows (NVIDIA CUDA / CPU)

1. **가상환경 생성 및 의존성 설치** (PowerShell 또는 명령 프롬프트):
   ```bat
   py -3.11 -m venv .venv
   .venv\Scripts\activate
   python -m pip install --upgrade pip
   pip install -r backend\requirements.txt
   npm --prefix frontend install
   python backend\scripts\download_basic_pitch_onnx.py
   ```
2. **실행 및 캐시 정리**:
   ```bat
   scripts\start.bat
   scripts\clean-cache.bat
   ```

### 선택 설정
- **RoFormer 분리 엔진 추가 설치** (의존성 충돌 방지를 위해 별도 파일로 분리됨):
  ```bash
  .venv/bin/pip install -r backend/requirements-roformer.txt
  ```
- **환경 변수 (`LAMINA_` 접두사)**:
  - `LAMINA_TMP_DIR`: 업로드·캐시·작업 저장 경로 지정 (기본값 `./tmp`)
  - `LAMINA_FFMPEG_BIN` / `LAMINA_FFPROBE_BIN`: 사용자 지정 `ffmpeg`/`ffprobe` 실행 경로
  - `LAMINA_BASIC_PITCH_ONNX_PATH`: `nmp.onnx` 모델 경로 (기본값 `~/.cache/lamina/models/nmp.onnx`)

---

## 스크린샷

UI 스크린샷을 촬영해 `docs/screenshots/` 아래에 저장한 뒤 연결할 수 있습니다:

<!--
![스튜디오 믹서](docs/screenshots/studio-mixer.png)
![악보 & 타브 뷰어](docs/screenshots/score-tab.png)
![피아노롤 편집기](docs/screenshots/piano-roll.png)
![보관함 드로어](docs/screenshots/library-drawer.png)
-->

- `docs/screenshots/` 폴더가 미리 구성되어 있습니다.

---

## 검증 명령

```bash
# 백엔드 단위 테스트 (실제 무거운 추론 통합 테스트 제외)
.venv/bin/pytest -v -m "not integration" backend/tests

# 프론트엔드 TypeScript 검사 및 프로덕션 빌드
npm --prefix frontend run build
```

---

## 오픈소스 서드파티 크레딧

Lamina는 아래 오픈소스 소프트웨어 및 공개 API의 도움을 받아 구축되었습니다.

- **PyTorch & torchaudio** (BSD-3-Clause)
- **Demucs** (`htdemucs_6s`, MIT)
- **Dettato** (`kobimusic/dettato`, Apache-2.0)
- **Spotify Basic Pitch** (`nmp.onnx`, Apache-2.0) & **ONNX Runtime** (MIT)
- **alphaTab** (`@coderline/alphatab`, MPL-2.0)
- **Bravura Font** (SIL Open Font License 1.1)
- **AOSP Sonivox EAS SoundFont** (Apache-2.0)
- **smplr** (MIT) & **Lucide Icons** (ISC)
- **FastAPI** / **Uvicorn** / **Pydantic** / **librosa** / **pretty_midi** / **React** / **Vite**
- **ytmusicapi** (MIT), **yt-dlp** (Unlicense), **Apple iTunes Search API**, **LRCLIB** (`lrclib.net`)

---

## 면책 조항 — 개인 로컬 연습 및 학습용

본 프로젝트는 **개인의 로컬 환경에서 악기 연습, 채보 연구, 음악 학습 목적으로만 사용하는 것을 전제**로 설계되었습니다. 모든 오디오 분리와 악보 변환은 사용자 로컬 기기에서 실행되며, 사용자가 불러오는 음원이나 링크에 대한 저작권법 및 각 플랫폼 이용약관 준수 책임은 사용자 본인에게 있습니다. 생성된 스템이나 음원을 무단 재배포하거나 상업적으로 이용하지 마십시오.

---

## 라이선스

[MIT License](./LICENSE) 조건에 따라 배포됩니다.
