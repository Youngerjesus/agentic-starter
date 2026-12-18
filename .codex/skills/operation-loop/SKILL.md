---
name: operation-loop
description: "목표는 있지만 해결 방법이 불확실할 때 관련 작업·실패·반례를 먼저 찾고, 선택·실행·실제 결과를 다음 판단에 잇는다. 이전 작업을 재개하거나 타 프로젝트의 경험·지식을 적용하고 검토할 때도 쓴다."
---

# Operation Loop

현재 프로젝트에서 볼 수 있는 기록과, 연결 프로젝트에서 공유 승인을 받은 L2 경험(`experience`), L3 패턴(`pattern`), L4 지식(`knowledge`)을 찾는다. 원본 자료와 내부 식별자는 원 프로젝트에 둔다.

## Workflow

1. [공통 절차](../../../.claude/skills/operation-loop/SKILL.md)를 읽고 따른다. 두 호스트 모두 프로젝트 폴더에서 기존 Agent Memory의 `am` 명령을 쓴다.
2. 과거 경험과 반례 조회는 읽기 전용 [Context Loader](../context-loading/SKILL.md#operation-loop-lookup)에 맡긴다. 추천·등록 전의 ID 없는 아이디어, 재개할 작업, 다른 프로젝트의 결과와 이유를 묻는 경우에도 맡긴다. 문제·목표·질문·가설과 현재 프로젝트·조회 범위·기준 시각·접근 및 전송 제약을 전달한다. 로더가 조회와 후속 확인을 정하며, PostgreSQL에 접근할 수 없으면 Root가 로더의 허용된 읽기 명령을 현재 프로젝트에서 대신 실행하고 필요한 최소 결과나 오류를 같은 로더에게 돌려준다.
3. [명령과 요청 예시](../../../.claude/skills/operation-loop/references/commands.md) 및 [실험 README](../../../.claude/skills/operation-loop/references/experiment-readme.md)를 필요할 때 사용한다. 실제 쓰기는 공통 절차의 프로젝트별 소유자 승인 범위에서 수행한다.
4. Root는 로더가 확인한 공개 범위, ID·버전과 결과·이유·불확실성을 보고 실제 사용할 근거를 정한다. 사용한 근거만 `informed_by`로 제안한다. 재개할 작업 ID·버전, 당시 근거와 입수 시각, 실제 결과와 남은 평가, 다음 행동을 남긴다.

## Anti-Patterns

공유 승인된 요약만 타 프로젝트에서 조회한다. 원자료, 내부 식별자와 미승인 관계는 원 프로젝트에 둔다.
