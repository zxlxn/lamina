# Lamina Spec (v0.1 — Local All-Instrument Stem & MIDI Studio)

## Goal
로컬 풀곡 음원(WAV/MP3/FLAC/M4A, 최대 10분/150MB)을 업로드하면:
1. 모든 악기(Vocals, Drums, Bass, Guitar, Piano, Other)를 로컬 Apple Silicon으로 분리하고
2. 6채널 실시간 스템 믹서로 악기별 청취·Mute/Solo·A-B 구간 루프 및 커스텀 MR(320kbps MP3) 다운로드를 제공하며
3. 각 악기를 정제된 MIDI(박자 퀀타이즈·키 스냅·고스트노트 제거)와 실시간 악보/타브로 변환한다.

## Non-Negotiable Architecture Rules
- 업로드 검증은 전체 오디오 디코딩 금지(soundfile.info / ffprobe 헤더 메타데이터만 0.05초 내 읽기).
- 모든 분리·MIDI 변환은 프로세스 격리 비동기 Job(POST /api/jobs/... -> GET /api/jobs/{id}) + SHA-256 캐시 적용.
- 프론트엔드 최상단 React ErrorBoundary 필수, 대용량 오디오 재생은 스트리밍/WebAudio 기반(메인 스레드 프리징 금지).
- 다국어 UI: 한국어(KO) · 일본어(JA) · 영어(EN) 3개 국어 경량 TypeScript i18n 지원 (브라우저 언어 자동 감지 + localStorage 저장 + 무새로고침 전환, 이모지·국기 아이콘 금지).
- 개발 서버 실행 시 --reload-exclude 'tmp/*' 필수.

## Milestones
- M1: 프로젝트 스캐폴딩(FastAPI + Vite/React), Lamina 화이트 미니멀 + 플로팅 리퀴드 글라스 셸(4분쉼표 플랫 SVG 로고 포함), 풀곡 고속 메타데이터 업로드 API, SHA-256 캐시, 프로세스 격리 비동기 Job 매니저, React ErrorBoundary + pytest/build 검증
- M2: 6스템 풀곡 분리(htdemucs_6s 저메모리 세그먼트 + audio-separator RoFormer 엔진 추상화 옵션), BPM/Key 자동 감지, 6채널 실시간 동기화 WebAudio 믹서(볼륨 0~150%/Mute/Solo/파형·레벨 미터/A-B 루프/보컬·기타 제거 MR 프리셋), 개별 스템 및 커스텀 MR 320kbps MP3/WAV 다운로드(RFC 5987 UTF-8 파일명), KO/JA/EN 3개 국어 UI
- M3: 전 악기 MIDI 변환(TensorFlow 금지 · onnxruntime CoreML/CPU Basic Pitch + 오프라인 DSP 폴백 + 드럼 킥/스네어/하이햇 GM Ch.10) + 기타 전용 2트랙 분할(스테레오 L/C/R 분석 + Fretboard-Aware 5프렛/6음 충돌 분리 → guitar_lead / guitar_rhythm) + MIDI 자동 클리닝(고스트노트 50ms 컷 / 1/8·1/16 퀀타이즈 / 원곡 Key 스냅) + M4용 notes.json 캐시 + 멀티트랙 통합 .MID & 6스템+MIDI DAW 원클릭 .ZIP 팩(RFC 5987 UTF-8 파일명) + KO/JA/EN UI
- M3.5: Dettato HD 메인 MIDI 엔진(kobimusic/dettato Apache-2.0, Stage 1 transcriber 15.3M + Stage 2 evidence 4.9M, grouper/drums 스킵, PyTorch MPS 30초 세그먼트/2초 오버랩 청킹 + 매 청크 empty_cache/gc) + Basic Pitch ONNX/DSP 빠른 폴백 선택, 기타 전용 De-Distortion 전처리(80Hz~3.5kHz 대역 필터 + 40ms 서스테인 병합 + 기타·베이스 key_snap 기본 False), 퍼스트/세컨 기타 3단계 정밀 분할(1순위 기음 대역 스테레오 L/R 패닝 → 2순위 센터 단음 리드 vs 50ms 화음 리듬 → 3순위 5프렛/6음 지판 충돌 해소), KO/JA/EN UI 확장
- M4: Viterbi DP 기반 기타(6현)·베이스(4현) 지판 운지 최적화 + AlphaTex 변환 API + alphaTab(MPL-2.0) 화이트 미니멀 인터랙티브 악보/타브 뷰어(재생 마디 동기화·마디 클릭 탐색·에러 핸들러) + HTML5 Canvas 경량 피아노롤 편집기(다중 선택 삭제·반음 이동·퍼스트/세컨 기타 트랙 이동·Undo·PATCH 원자적 저장 및 .mid/.zip 재생성) + KO/JA/EN 3개 국어 UI
- M4.5: 스튜디오 2단 100vh DAW 워크스페이스 전면 개편(업로드 전 중앙 UploadZone, 분리 후 좌측 접이식 6스템 믹서 사이드바 + 우측 5개 세그먼트 탭 [파형 믹서 / 악보 & 타브 / 피아노롤 / 분할 보기 / MIDI & 내보내기], 헤더 새 곡 열기, 전역 단축키 Space/F/1~6, 플로팅 바 비침범 하단 여백 보장) + 가상 뷰포트 캔버스 피아노롤(Retina 풀곡 빈 화면 버그 근본 해결·중앙 피치 자동 센터링·Playhead Auto-Follow 및 수동 스크롤 자동 일시정지·MIDI 미변환 CTA) + 순수 WebAudio MidiSynthEngine(외부 사운드폰트 없음·원곡 스템/MIDI 신스/동시 블렌드 모니터 모드·건반/노트/반음이동 즉시 미리듣기) + KO/JA/EN 3개 국어 UI
- Phase 1 (소비자 음악 스튜디오 제품화): AI·개발자 티 100% 제거(헤더 마일스톤/엔진 배지·업로드 기술 메타/PID·A-B 루프 삭제, mm:ss 시간 포맷, 소비자용 KO/JA/EN 문구), M/S 1.5px 플랫 SVG 아이콘(VolumeX/Headphones), 업로드→6스템 분리→백그라운드 MIDI 원스톱 자동 실행 + 내보내기 탭 접이식 고급 설정, 좌측 믹서와 smplr MIDI 신스 100% 통합(원곡 / 악보음 / 함께 듣기 단일 3단 스위치)
- Phase 2: 원곡↔악보음 RMS 자동 메이크업 게인 + 소프트 리미터 + 함께 듣기 동등 전력 밸런스 슬라이더(0~100%) + ytmusicapi(MIT, 비인증) 기반 실시간 자동완성·곡/앨범/아티스트 카탈로그 검색·드릴다운 및 yt-dlp bestaudio 원클릭 불러오기(SHA-256 캐시 연동) + 공식 앨범 커버(내장 커버/ytmusicapi 600x600/iTunes 600x600 폴백) & LRCLIB 실시간 싱크 가사(.lrc 파싱·클릭 탐색·중앙 자동 스크롤·로컬 캐시) + KO/JA/EN UI
- Phase 2.5: Apple iTunes Search/Lookup 공식 카탈로그 1차 검색 엔진(country=KR/JP/US 자동 적용, 곡/앨범/아티스트·앨범/아티스트 드릴다운·600x600 커버·150ms 자동완성) + 2단계 공식 오디오 매칭(ytmusicapi -> yt-dlp) + Zero-Wait 3초 즉시 스튜디오 진입·원곡 즉시 재생(GET /api/audio/{sha256}/original)·매끄러운 6스템 전환(재생 위치 유지) + Job 실시간 ETA(started_at/elapsed_seconds/eta_seconds) 및 2단계 악보(basic_pitch 빠른 자동 -> 정밀 분석 HD 원클릭 dettato 업그레이드) + 개정된 DESIGN.md 전 창 Liquid Glass 플로팅 UI 및 담백한 Apple 미니멀 톤
- Phase 2.8: 보관함(Library) 0.5초 즉시 열기(GET /api/library · POST /api/library/{sha256}/open · DELETE /api/library/{sha256}, 캐시 곡 스캔/복원 및 LibraryGrid UI) + Dettato HD 기본 자동 생성 및 무손실 가속(-48 dBFS 무음/저에너지 청크 추론 스킵, torch.inference_mode(), other 스템 고속 basic_pitch 처리) + 청크/세그먼트 실측 기반 EMA 단조 ETA 예측 및 프론트엔드 1초 부드러운 카운트다운 + KO/JA/EN UI
- Phase 2.9: 상단 플로팅 헤더 독립 보관함 버튼 & Liquid Glass 슬라이드오버 드로어(LibraryDrawer, 검색/업로드 창에서 보관함 탭 분리) + 과부하 방지 단일 활성 작업 큐(MAX_CONCURRENT_JOBS=1, 자동 FIFO 승격, 중복 제출 병합, POST /api/jobs/{job_id}/cancel · /prioritize) + 전 곡 실시간 작업 상태/진행률/ETA/대기순위 통합 모니터(GET /api/library & LibraryOpenResponse 활성 Job 이어받기) + 로컬 macOS zsh 서버 관리 스크립트(scripts/start.sh, scripts/stop.sh, scripts/clean-cache.sh) + KO/JA/EN UI
- Desktop v0.1 (Tauri v2 데스크톱 패키징): Thin Shell(`src-tauri/`) + OS `app_data_dir` 쓰기 경로 격리(`LAMINA_TMP_DIR`, `LAMINA_BASIC_PITCH_ONNX_PATH`) + `uv` 자동 확보·실시간 진행률 스트리밍(`bootstrap:progress`: Python 3.11 → OS/GPU별 PyTorch MPS/CUDA cu124/CPU → 오디오/악보 패키지 → `nmp.onnx` → 로컬 FastAPI/uvicorn 서버) + `env_stamp.json` 증분 캐시(평시 1~2초 기동) + 프로세스 그룹/트리 안전 종료 + `BootstrapScreen` & `tauri-plugin-updater` 선택적 새 버전 알림(`UpdateBanner`) + GitHub Actions macOS/Windows 자동 릴리스(`.github/workflows/release-desktop.yml`, `docs/RELEASE.md`) + 기존 웹 개발 모드 100% 호환 유지
- Phase 3 (예정): MIDI-Guided 퍼스트/세컨드 기타 오디오 분리(7채널 믹서)
- M5 (보류): 실시간 속도(50~120%)·피치 이조(-6~+6 반음) + 같은 Wi-Fi 스마트폰 QR 리모컨
