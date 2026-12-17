# Lamina Design Contract (Minimal White / Apple Neutral Charcoal Surface + Liquid Glass + Logo Pastel Key Tints)
1. BRAND IDENTITY:
   - App Name: Lamina
   - Brand Mark: 순수 플랫 2D 4분쉼표(Quarter Rest) 투명 PNG 로고 (`frontend/public/lamina-logo.png`, `1024x1024 RGBA`, 4배 슈퍼샘플링, 약 84% 타이트 여백 트리밍, `#2FD9C1 -> #54BEFA -> #8194F8` 파스텔 오로라 그라데이션 채우기, 3D·그림자 없음) 및 동기화된 `frontend/public/favicon.svg`.
   - 상단 플로팅 헤더 로고 크기 `30px` + 워드마크 `Lamina` (`Plus Jakarta Sans`, `600`, `-0.03em`, `#1E293B`). favicon 및 apple-touch-icon으로 `lamina-logo.png` 연결.
2. LIQUID GLASS SCOPE (All-Window Floating Liquid Glass):
   - 극도로 은은한 파스텔 배경(#F8FAFC 기본 + #5EEAD4 / #7DD3FC / #A5B4FC 5~6% 방사형 메쉬) 위에 떠 있는 모든 플로팅 스튜디오 창(상단 헤더 · 좌측 스템 사이드바 · 우측 메인 워크스페이스 · 새 곡 모달 · 하단 트랜스포트 바)에 일관된 Apple Liquid Glass 플로팅 스타일을 적용한다.
   - 플로팅 인셋 그리드: 외곽 여백 12px, 패널 간 간격 12px.
     * 상단 플로팅 헤더: 높이 56px, border-radius 18px
     * 좌측 플로팅 스템 사이드바: 너비 272px(접힘 시 56px), border-radius 20px
     * 우측 플로팅 메인 워크스페이스: flex 1, border-radius 20px
     * 하단 플로팅 트랜스포트 바: 높이 68px, border-radius 22px
   - Unified Floating Liquid Glass 스펙: background rgba(255, 255, 255, 0.72), backdrop-filter blur(24px) saturate(180%), border 1px solid rgba(255, 255, 255, 0.85), box-shadow inset 0 1px 0 rgba(255, 255, 255, 0.95), 0 8px 30px rgba(15, 23, 42, 0.06), @media (prefers-reduced-transparency: reduce) 시 불투명 #FFFFFF 폴백.
   - 악보/타브 및 피아노롤 내부 읽기 시트는 가독성을 위해 rgba(255, 255, 255, 0.88) 시트를 사용한다.
3. STRICT BAN (AI Slop 금지):
   - **버튼 · 하단 트랜스포트 바 · 타임라인 · 슬라이더 · 프로그레스 바에 진한 다색 그라데이션(`linear-gradient(...)`) 및 쨍한 원색(`#0D9488`, `#0284C7`, `#4F46E5`) 전면 금지**.
   - 네온 발광(glow) 금지, 푸른 슬레이트/네온/사이버펑크 다크 배경 금지, 이모지 아이콘 금지, 과장된 바운스 애니메이션 금지, SVG 왜곡 필터(브라우저 깨짐 원인) 금지, TSX 인라인 backdropFilter 남발 금지(global.css 토큰 클래스만 사용).
   - **Apple Neutral Charcoal 다크모드 계약** (`data-theme="dark"` / 시스템 다크모드):
     * 배경 캔버스: `#111113` 순수 무채색(다크모드 오로라 메쉬 완전 비활성화 `opacity: 0` / `background-image: none`)
     * 기본 서피스: `#1C1C1E` / 서브 서피스: `#242426`, `#2C2C2E` / 헤어라인 보더: `rgba(255, 255, 255, 0.08)`
     * 다크 리퀴드 글래스: `background: rgba(28, 28, 30, 0.84)`, `border: 1px solid rgba(255, 255, 255, 0.08)`, 읽기 시트 `rgba(28, 28, 30, 0.90)`
     * 캔버스·악보 다크 서피스: `#161618` / `#262629` / `#3A3A3C` 무채색
     * 텍스트: Primary `#F5F5F7` / 워드마크 `#F5F5F7` / Secondary `#A1A1A6` / Muted `#6E6E73`
     * 다크모드 주요 활성 CTA 버튼: `#F5F5F7` 배경 + `#111113` 텍스트 (네온·푸른 글로우 금지)
4. COLOR PALETTE & RESTRAINED ACCENTS:
   - 기본 캔버스: #F8FAFC + 5~6% 은은한 메쉬(#5EEAD4 / #7DD3FC / #A5B4FC) / 헤어라인 보더: #E2E8F0
   - 본문 텍스트 위계: Primary `#0F172A` / 워드마크 `#1E293B` / Secondary `#475569` / Muted·플레이스홀더 `#94A3B8` (Primary·Secondary 본문은 WCAG AA 4.5:1 이상 대비 준수)
   - Apple-Minimal UI 컨트롤:
     * 재생 버튼 & 주요 CTA 버튼: 단색 다크 슬레이트(#0F172A 원형/둥근 버튼 + 흰색 아이콘/텍스트, 호버 #1E293B).
     * 타임라인 · 볼륨 슬라이더: 깔끔한 단색 슬레이트(#334155).
     * 프로그레스 바: 얇은 단색 로고 스카이 파스텔(#7DD3FC).
     * 활성 탭 · 선택 칩 · 포커스 링: 연한 스카이 파스텔 단색 틴트(rgba(125, 211, 252, 0.18)) + #0F172A 텍스트.
   - 파스텔 오로라 스템 컬러 (도트 · 트랙 바 · 파형):
     * Vocals: #5EEAD4 (텍스트 #0F766E)
     * Guitar: #7DD3FC (텍스트 #0369A1)
     * Piano / MIDI: #A5B4FC (텍스트 #3730A3)
     * Bass: #4FD1C5 (텍스트 #115E59)
     * Drums: #93A8D8 (텍스트 #1E3A8A)
     * Other: #CBD5E1 (텍스트 #475569)
5. TYPOGRAPHY & GEOMETRY:
   - Display / 워드마크 & 주요 헤딩 폰트: `"Plus Jakarta Sans", "Inter", "Pretendard Variable", "Pretendard", "Noto Sans JP", "Hiragino Sans", -apple-system, BlinkMacSystemFont, sans-serif` (워드마크 `Lamina`: `600`, `-0.03em`, `#1E293B`)
   - UI 본문 폰트: `"Inter", "Pretendard Variable", "Pretendard", "Noto Sans JP", "Hiragino Sans", "Hiragino Kaku Gothic ProN", -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo", sans-serif` (`cv02`, `cv03`, `cv04`, `cv11` 가독성 피처 적용)
   - 수치(BPM, Key, 타임코드, 남은 시간 ETA, MIDI 노트 수): `"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace` + `font-variant-numeric: tabular-nums` 고정폭 정렬.
