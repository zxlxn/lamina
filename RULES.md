# Lamina Engineering Rules (Antigravity)
1. SPEC FIRST: 모든 구현은 SPEC.md의 현재 마일스톤 범위만 구현한다. 요청하지 않은 기능(로그인, 결제, 클라우드 DB, 유튜브 다운로드)은 절대 추가하지 않는다.
2. DESIGN CONTRACT: 모든 프론트엔드 UI는 DESIGN.md를 100% 준수하며 완료 전 금지 항목 위반 0건을 자가 점검한다.
3. RED-GREEN VERIFICATION: 모든 핵심 모듈은 pytest 단위 테스트를 먼저 작성하고 통과 확인 후 완료를 보고한다.
4. NO SILENT FAILURES: try/except로 에러를 삼키지 말고 실제 stderr와 테스트 출력을 그대로 보고한다.
5. CIRCUIT BREAKER: 같은 오류 수정이 3회 반복되면 즉시 중단하고 원인 가설과 대안을 보고한다.
6. COMMIT GATE: 사용자 승인 없이 git commit/push를 실행하지 않는다.
7. MAC APPLE SILICON SAFETY: TensorFlow는 절대 설치하지 않는다(PyTorch MPS + onnxruntime만 사용). 무거운 오디오 추론은 별도 워커 프로세스에서 실행하고 단계마다 gc.collect() + torch.mps.empty_cache()를 호출한다.
8. QUOTA HYGIENE: .ignore에 등록된 오디오·모델·의존성 폴더는 읽거나 검색하지 않는다.
