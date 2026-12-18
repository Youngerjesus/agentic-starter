---
name: exploration-loop
description: 만든 시스템(판단 단계·수집기·검색·프롬프트·설정)이 실제로 잘 도는지 재고, 가설을 세워 하나씩 바꿔 실험하고, 탐색 기록에 남겨 다음 탐색을 정하는 반복 루프. "탐색해 봐", "개선 실험 돌려 봐", "어제 탐색 이어서", 여러 방식을 벤치마크로 견줄 때, 탐색 기록을 새로 만들거나 이어 쓸 때 쓴다. 속도·메모리 최적화는 performance-engineering, 원인이 하나인 버그는 systematic-debugging이 맡는다.
---

# 탐색 루프

## Workflow

[공용 절차](../../../.claude/skills/exploration-loop/SKILL.md)를 읽고 따른다. 루프, 판정 말, 다른 스킬과의 경계는 그 문서에서 관리한다. 함께 읽는 파일도 그 폴더에 있다:

- 탐색 기록 틀: `../../../.claude/skills/exploration-loop/templates/exploration-log.md`
- 실행 전 점검: `../../../.claude/skills/exploration-loop/references/preflight-checks.md`
- 공정성 검토(기존안 대 대안): `../../../.claude/skills/exploration-loop/references/fairness-review.md`
- 이 저장소에서의 연결: `../../../.claude/skills/exploration-loop/references/repo-bindings.md`

두 제안자와 독립 검토자의 역할은 공용 절차와 연결 파일을 따른다. 무료 비교도 공정성 검토 표를 확인한다.


## Anti-Patterns

- 원본을 읽지 않고 이 파일만 보고 진행하기
- 절차를 이 파일에 옮겨 적어 원본과 어긋나게 하기
