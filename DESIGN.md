# Lamina Design Contract (White Minimal + Apple Liquid Glass)
1. BRAND IDENTITY:
   - App Name: Lamina
   - Brand Mark: 순수 플랫 2D 4분쉼표(Quarter Rest) SVG 로고 (#6CE5D6 -> #8EB8F6 -> #AAB6F8 파스텔 오로라 그라데이션 채우기, 3D·그림자 없음). favicon 및 상단 바 로고로 적용.
2. LIQUID GLASS SCOPE (Apple HIG 제1원칙):
   - Liquid Glass는 콘텐츠 위를 떠다니는 조작 레이어(상단 플로팅 헤더 바, 하단 플로팅 트랜스포트/재생 바)에만 제한적으로 사용한다.
   - 본문 콘텐츠(6스템 트랙 리스트, 파형, 피아노롤, 악보, 업로드 존)에는 절대 유리를 쓰지 않고 선명한 단색(Solid) 화이트 미니멀 캔버스로 유지한다.
   - Floating Liquid Glass 스펙: background rgba(255, 255, 255, 0.72), backdrop-filter blur(20px) saturate(160%), border 1px solid rgba(255, 255, 255, 0.85), box-shadow 0 8px 24px rgba(15, 23, 42, 0.06), @media (prefers-reduced-transparency: reduce) 시 불투명 #FFFFFF 폴백.
3. STRICT BAN (AI Slop 금지):
   - 본문 카드에 유리 효과 남발 금지, 보라·네온 발광(glow) 금지, 다크/사이버펑크 배경 금지, 이모지 아이콘 금지, 과장된 바운스 애니메이션 금지, SVG 왜곡 필터(브라우저 깨짐 원인) 금지.
4. COLOR PALETTE (Light Minimal + Pastel Aurora):
   - 캔버스 배경: #F8FAFC / 트랙 표면: #FFFFFF / 1px 헤어라인 보더: #E2E8F0
   - 본문 텍스트: #0F172A / 보조 텍스트: #475569 (WCAG AA 4.5:1 이상 대비 준수)
   - 파스텔 오로라 스템 & 액센트 (그래픽/파형용 파스텔 + 텍스트/아이콘용 딥 톤):
     * Vocals / 메인 활성: #5EEAD4 (텍스트 #0F766E)
     * Guitar: #7DD3FC (텍스트 #0369A1)
     * Piano / MIDI: #A5B4FC (텍스트 #3730A3)
     * Bass: #4FD1C5 (텍스트 #115E59)
     * Drums: #93A8D8 (텍스트 #1E3A8A)
     * Other: #CBD5E1 (텍스트 #475569)
5. TYPOGRAPHY & GEOMETRY:
   - UI 폰트: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Pretendard", sans-serif
   - 수치(BPM, Key, 타임코드, dB, 진행률 %, MIDI 노트 수): JetBrains Mono + font-variant-numeric: tabular-nums 고정폭 정렬.
   - 플로팅 리퀴드 글라스 바는 부드러운 캡슐/라운드(14~16px), 본문 믹서 트랙과 컨트롤은 단정한 미니멀 라운드(6~8px) + 1px 실선 구획.
