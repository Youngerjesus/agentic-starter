# 설계 자료 적용 기준

프로젝트의 사용자 요청과 승인된 요구사항을 우선한다. 여기 실린 숫자와 절차는 설계를 검토하기 위한 예시다. 현재 프로젝트의 테스트 결과와 구분한다.

- 탐색이 필요한 시스템은 [후보 평가](ai-agent-treasure-hunter-system-design.md)와 [재개 및 인계](treasure-harness-builder-proposal.md)를 함께 확인한다.
- 검증 항목은 [실행 결과 확인](observability-driven-verification-oac.md)을 참고해 사용자와 합의한다.
- 반복 개선은 [개선 평가](meta-agent-and-rsi.md)와 [Operation Loop](operation-loop.md)를 참고한다.
- [개발 환경](agent-oriented-environment-design.md)과 [시스템 사고](meadows-framework.md)는 작업의 규모에 맞춰 적용한다.

## 기억 정책의 명시적 차이

현재 작업 상태와 재사용할 지식을 구분한다. 실행 ID, 입력 버전, 원본 결과, 판정 근거를 연결하고 프로젝트별로 접근 권한과 보존 기간을 정한다. 다른 프로젝트에서 쓸 지식은 공유 승인을 받은 뒤에만 옮긴다. 별도 메모리 서비스가 없으면 저장소 문서로 작업을 이어간다.
