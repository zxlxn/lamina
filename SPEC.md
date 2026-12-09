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
- M4: 브라우저 경량 피아노롤(잡음 노트 클릭 삭제) + alphaTab(MPL-2.0) 실시간 악보·기타/베이스/드럼 타브 뷰어
- M5: 실시간 속도(50~120%)·피치 이조(-6~+6 반음) + 같은 Wi-Fi 스마트폰 QR 리모컨
