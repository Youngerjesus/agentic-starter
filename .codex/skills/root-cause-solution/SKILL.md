---
name: root-cause-solution
description: Use after a root cause or strong causal model is identified and the user wants a real solution, alternative interventions, dialectical synthesis, and an execution-ready plan before implementation.
---

# Root Cause Solution

이 스킬은 근본 원인 조사 이후, 실제 해결책을 설계하는 전용 스킬입니다.
목적은 "무엇이 원인인가"를 다시 조사하는 것이 아니라, 밝혀진 원인을 어떤 개입 지점에서 어떻게 해결해야 가장 실제적인지 판단하는 것입니다.

핵심 역할은 아래입니다.

- 근본 원인과 증거 품질을 고정합니다.
- 여러 개입 지점과 해결 원리를 비교합니다.
- 제1원칙, 역발상, 시스템 사고, second-order 사고를 사용해 대안을 깊게 봅니다.
- 충돌하는 대안을 변증법적으로 종합합니다.
- 최종 해결책이 원인 메커니즘을 닫는지 리뷰합니다.
- 구현, spec 작성, 또는 운영 실행으로 넘길 수 있는 handoff 를 만듭니다.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. After the causal and metric gates, launch `interventions` alongside the solution Explorer/Thinker work. Launch `solution-review` with the independent reviewer once the candidate exists. Reuse the relevant call when it covers an approved cross-review.

## Trigger

다음 요청에서 사용합니다.

- "근본 원인을 바탕으로 해결책을 찾아줘"
- "원인은 알았는데 실제 솔루션을 설계해줘"
- "대안을 탐색하고 종합해서 해결책을 내줘"
- "이 문제를 근본적으로 해결하는 방법을 생각해줘"
- "증상 패치 말고 재발하지 않는 해결책을 찾아줘"
- "first principles / inversion / systems thinking 으로 해결안을 찾아줘"

다음 경우에는 다른 스킬이 우선입니다.

- 원인 자체가 아직 불명확하면 `systematic-debugging`
- 문제 선택이나 솔루션 적합성을 상위 관점에서 검토하려면 `problem-solution-fit`; 선택한 아이디어를 정교하게 만들려면 `solution-refiner`
- 이미 작성된 구현을 ship 전에 검토하려면 `implementation-brake`
- 바로 테스트 주도 구현이 가능한 좁은 수정이면 `tdd-workflow`
- 요구사항/spec 으로 고정해야 하는 제품 기능이면 `spec-creator` 또는 `requirement-clarifier`

## Core Posture

- 해결책은 원인 메커니즘을 닫아야 합니다. 증상을 덮는 패치는 실패입니다.
- 해결책 평가 전에 현재 결정에 적용되는 승인 권한을 먼저 확인합니다. 현재 유효한 evaluation contract 또는 human 이 명시적으로 승인한 기준이 있으면 이를 재사용하고, 같은 기준을 다시 승인받지 않습니다.
- 적용 가능한 승인 기준이 없거나 기존 기준에 실제 공백이 있을 때만 first-principles decision-quality metrics 를 만들고 human approval 을 받습니다.
- "더 큰 설계"보다 "가장 작은 durable intervention"을 우선합니다.
- 계약을 만족하는 후보끼리는 구현과 운영의 전체 lifecycle 복잡성을 기대이익과 비교하고, 원인을 닫는 가장 단순한 후보를 우선합니다.
- 좋은 해결책은 무엇을 고칠지뿐 아니라 무엇을 고치지 않을지도 정합니다.
- root cause evidence 가 약하면 해결책을 꾸미지 말고 조사로 되돌립니다.
- 깊은 사고법은 목적이 아니라 도구입니다. 출력은 실행 가능해야 합니다.

## Evidence Gate

먼저 원인 증거를 판정합니다.

- `strong`: 재현, 로그, 비교, 테스트, trace, contract evidence 로 원인 메커니즘이 설명됨
- `medium`: 가장 유력한 causal model 이 있고 반대 가설 일부가 배제됨
- `weak`: 원인 후보는 있으나 증거가 부족하거나 경쟁 가설이 남아 있음

`weak`이면 기본 verdict 는 `[NEEDS MORE EVIDENCE]`입니다.
이 경우 해결책을 확정하지 말고 `systematic-debugging`으로 돌아갈 다음 관찰 또는 실험을 제시합니다.

## Workflow

### 1. Ground the causal model

아래를 짧게 고정합니다.

- symptom
- expected behavior
- root cause or causal model
- evidence quality
- affected users, systems, data, policies, or workflows
- constraints and non-negotiables

### 2. Resolve metric authority

해결책 후보를 평가하기 전에 새 metrics 를 만드는 대신, 먼저 이미 승인된 기준이 현재 결정의 권한이 될 수 있는지 확인합니다.

- 재사용 가능한 권한은 현재 requirement 와 scope 에 연결되고, owning workflow 에서 accepted 또는 READY 이며, evidence fingerprint 나 semantic hash 기준으로 stale 하지 않고, 상위 계약과 충돌하지 않는 evaluation contract 또는 명시적인 human 승인 기준입니다.
- 파일이 존재하거나 비슷한 문구가 있다는 사실만으로 승인을 추론하지 않습니다. 계약의 승인 상태, freshness, 현재 causal model 과의 semantic coverage 를 확인합니다.
- 재사용할 때는 source path 또는 사용자 승인 발화, acceptance 상태, freshness 근거, causal closure·durability·verification feasibility·scope/reversibility coverage 와 미충족 항목을 기록합니다.
- 전체 coverage 이면 기존 승인을 그대로 사용하여 후보 평가로 진행합니다. 별도의 metric approval 을 요청하지 않습니다.
- 일부만 coverage 하면 승인된 부분은 유지하고, uncovered delta 에 대해서만 metrics 와 approval 을 요청합니다.
- 계약이 없으면 아래 규칙으로 새 metrics 를 정의하고 승인받습니다. stale 계약은 owning workflow 에서 갱신되기 전까지 재사용하지 않으며, 계약 충돌은 임의로 해석하지 말고 중단하여 보고합니다.

```json metric-authority-policy
{
  "version": 1,
  "authority_precedence": [
    {
      "condition": "current_accepted_contract_with_full_coverage",
      "action": "reuse_without_new_approval"
    },
    {
      "condition": "current_accepted_contract_with_partial_coverage",
      "action": "approve_uncovered_delta_only"
    },
    {
      "condition": "no_accepted_contract",
      "action": "define_and_request_metric_approval"
    },
    {
      "condition": "stale_contract",
      "action": "refresh_before_reuse"
    },
    {
      "condition": "conflicting_contract",
      "action": "stop_and_report_conflict"
    }
  ],
  "candidate_selection": {
    "required_comparison": [
      "implementation_lifecycle_complexity",
      "expected_contract_backed_benefit"
    ],
    "rule": "choose_lowest_complexity_candidate_that_closes_cause_and_satisfies_contract",
    "extra_complexity": "allowed_only_for_named_contract_backed_risk"
  }
}
```

새 기준 또는 uncovered delta 가 필요한 경우에만 first-principles decision-quality metrics 를 만듭니다.

- metrics 는 현재 문제의 원인 메커니즘, invariant, 제약, 사용자 또는 운영 결과에서 도출합니다.
- 3-5개 이하의 orthogonal metric 으로 제한하고, 각 metric 에 pass/fail 또는 비교 기준을 둡니다.
- metric 은 "좋아 보임", "깔끔함" 같은 취향어가 아니라 해결책 품질을 가르는 관찰 가능한 기준이어야 합니다.
- metrics 에는 최소한 causal closure, durability, verification feasibility, scope/reversibility 중 현재 결정에 필요한 축을 포함합니다.
- 새 metrics 또는 uncovered delta 를 human 이 승인하기 전에는 후보 평가, synthesis, recommended solution, implementation verdict 로 넘어가지 않습니다.

필요한 승인이 없으면 미승인 부분의 metrics 초안과 approval request 만 제시하고 `[NEEDS METRIC APPROVAL]`로 멈춥니다.
승인 후에는 승인된 metrics 를 기준으로만 후보를 비교하고, 평가 중 metric 을 바꿔야 하면 다시 human approval 을 받습니다. 기존 승인 계약을 재사용한 경우에도 승인되지 않은 새 의무를 평가 기준에 추가하지 않습니다.

### 3. Map intervention points

최소 3개 이상의 개입 지점을 검토합니다.

- local patch
- invariant hardening
- boundary contract change
- state model or data model change
- data repair or migration
- workflow/process change
- observability or alerting change
- rollback, mitigation, or staged rollout
- larger architecture correction

모든 지점을 길게 설명하지 말고, 실제로 plausible 한 지점만 비교합니다.

### 4. Generate solution candidates

기본적으로 아래 후보를 만듭니다.

- **Minimal durable fix**: 가장 작은 변경으로 causal mechanism 을 닫는 해결책
- **Systemic fix**: 재발 경로와 유사 경로까지 줄이는 해결책
- **Subtraction fix**: 복잡성, 상태, feature, branch, process 를 제거하는 해결책
- **Divergent fix**: 현재 사고방식과 다른 개입 지점에서 출발하는 해결책

각 plausible 후보는 아래 두 축을 함께 비교합니다.

- **Implementation lifecycle complexity**: 새 컴포넌트와 ownership boundary, public API, persisted state 또는 schema, mutation·failure·recovery 경로, migration, 테스트·운영·유지보수 의무를 구체적으로 셉니다.
- **Expected contract-backed benefit**: 어떤 승인 기준과 causal failure path 를 닫는지, 영향과 발생 가능성을 얼마나 줄이는지, 그 효과를 어떤 evidence 로 검증할 수 있는지 적습니다.

근거 없는 가중 합계나 정밀한 숫자로 판단을 꾸미지 않습니다. 먼저 causal closure 또는 승인 계약을 만족하지 못하는 후보를 탈락시키고, 남은 후보 중 전체 lifecycle 복잡성이 가장 낮은 해결책을 선택합니다. 더 복잡한 후보는 승인 계약에 명시된 위험을 추가로 닫는 기대이익이 있고 그 차이를 검증할 수 있을 때만 선택합니다.

### 5. Deepen the candidates

필요한 사고법만 사용합니다.

- First principles: 반드시 지켜야 하는 원리, invariant, contract 는 무엇인가
- Inversion: 이 해결책이 실패하게 만들려면 무엇이 필요할까
- Systems thinking: 다른 컴포넌트, 사용자, 운영 흐름에 어떤 feedback 이 생기는가
- Second-order thinking: 단기 해결 뒤 장기 비용, 유지보수, 재발 패턴은 무엇인가

### 6. Synthesize dialectically

후보를 단순 투표하지 않습니다.

- 현재 가장 직관적인 해결책의 강점
- 반대 또는 divergent 해결책의 강점
- 둘이 충돌하는 지점
- 더 높은 수준에서 합칠 수 있는 해결 원리
- 최종 선택과 버린 선택

### 7. Review the solution

최종 해결책을 아래 기준으로 압박 검토합니다.

- 승인된 decision-quality metrics 를 통과하는가
- metric authority 의 source, freshness, coverage, uncovered delta 가 명확하고 중복 승인을 만들지 않는가
- 원인 메커니즘을 실제로 닫는가
- 증상 마스킹이 아닌가
- 과도한 범위 확장이 아닌가
- 더 단순한 계약 충족 후보보다 추가된 lifecycle 복잡성이 구체적인 기대이익으로 정당화되는가
- regression proof 가 가능한가
- failure, rollback, staged rollout 경로가 있는가
- 구현자가 임의 결정을 내려야 하는 빈칸이 남아 있지 않은가

### 8. Hand off

해결책을 직접 구현하지 않습니다.
다음 스킬 또는 작업으로 넘길 수 있게 handoff 를 만듭니다.

- 좁은 코드 수정: `tdd-workflow`
- 설계 영향이 큰 수정: `architecture`
- 상태 조합, 복구, edge path 가 복잡한 수정: `scenario-brake`
- 제품 요구사항 또는 계약 문서화: `spec-creator`
- 높은 위험, 정책, 보안, 데이터 손실 가능성: human escalation

## Companion Agents

메인 에이전트가 causal model, 승인 기준, 최종 synthesis 와 handoff 를 책임집니다. 역할 목록은 필수 fan-out 이 아니라 필요한 전문성을 고르는 메뉴입니다.

### Adaptive delegation

범위와 ownership boundary, 남은 모호성, 실패 영향과 가역성, 원인 증거의 품질, 작업 간 의존성을 보고 위임 규모를 선택합니다. 단순한 파일 수나 역할 수로 결정하지 않습니다.

- **작고 경계가 명확한 문제**: 원인 증거가 충분하고 영향이 제한적이며 되돌리기 쉬우면 자식 0명으로 진행할 수 있습니다. 메인 에이전트가 필요한 사고법과 solution review 를 직접 수행합니다.
- **중간 규모 문제**: 별도 관점이 실제 결정을 바꿀 불확실성만 위임합니다. 보통 0–2명으로 충분하며, thinker 와 explorer 의 관련 질문은 한 명에게 묶을 수 있습니다. 같은 자료를 같은 관점으로 다시 읽게 하지 않습니다.
- **크거나 위험이 높은 문제**: 독립 reviewer 를 별도로 유지합니다. thinker/explorer 는 서로 다른 유용한 불확실성이 있을 때만 추가하며, 합성 결과에 의존하는 review 는 synthesis 이후 수행합니다. 큰 문제라는 이유만으로 모든 역할을 생성하지 않습니다.
- **명시적 독립 검토 요청 또는 적용 계약의 독립성 요구**: 규모와 관계없이 별도 reviewer 를 사용합니다. 후보를 만들거나 synthesis 에 참여한 에이전트는 그 결과의 독립 reviewer 를 겸하지 않습니다.

숫자는 정원이나 최소 인원이 아니라 가이드입니다. 선택 이유와 위임할 질문을 기존 작업 설명에 짧게 적고, 새 증거·범위·위험·의존성이 드러나면 규모를 재평가합니다. 기존 결과를 재사용하고 새로 열린 질문이나 변경된 결론만 추가로 검토하며, 의미 있는 변화 없이 자식을 재실행하지 않습니다. 별도 독립 검토가 필요한데 실행할 수 없으면 메인의 자체 검토로 충족했다고 주장하지 말고 그 한계를 보고합니다.

위임 시 원인 증거와 승인 기준의 원문 경로, 필요한 절, 작업 범위와 질문을 전달합니다. 비용 절감을 이유로 Evidence Gate, metric authority, 사용자 승인, scope 또는 요구된 독립성을 약화하지 않습니다. 아래 사용 조건은 이 선택 기준에 따라 필요한 역할을 고르는 신호입니다.

### Root Cause Solution Thinker

사용 조건:

- causal model 이 복합적입니다.
- 여러 시스템의 상호작용이나 second-order cost 가 중요합니다.
- 사용자가 깊은 사고, 제1원칙, 역발상, 시스템 사고를 명시적으로 요청합니다.

역할:

- 원인과 해결 원리를 더 근본 단위로 재모델링합니다.
- 최종 결론이 아니라 synthesis 재료를 제공합니다.

### Root Cause Solution Explorer

사용 조건:

- 현재 해결책 후보가 너무 좁습니다.
- 사용자가 다른 대안, 다각도 탐색, 발산 사고를 명시적으로 요청합니다.
- 다른 개입 지점에서 더 나은 해결책이 나올 가능성이 있습니다.

역할:

- local patch 밖의 alternative intervention point 를 탐색합니다.
- subtraction, process, policy, data, architecture, observability 해결책을 비교합니다.

### Root Cause Solution Reviewer

사용 조건:

- 선택한 해결책의 비용, 위험, 되돌리기 어려움이 큽니다.
- 최종 해결책이 실제 root cause 를 닫는지 독립 검토가 필요합니다.
- thinker/explorer 결과를 합성한 뒤, 남은 충돌이나 과신 위험에 독립 검토가 필요합니다. 보조 에이전트를 사용했다는 사실만으로 reviewer 를 자동 추가하지 않습니다.

역할:

- 최종 해결책의 허점, 과신, symptom masking, test gap 을 압박 검토합니다.
- 더 작은 durable intervention 이 가능한지 확인합니다.

## Output Shape

응답은 아래 순서를 기본으로 합니다.

1. **Problem and causal model**
2. **Evidence quality**
3. **Metric authority**
4. **Decision-quality metrics and uncovered delta**
5. **Metric approval**
6. **Solution candidates and complexity-benefit comparison**
7. **Intervention point analysis**
8. **Dialectical synthesis**
9. **Recommended solution**
10. **Execution plan**
11. **Verification plan**
12. **Rejected alternatives**
13. **Residual risks**

판정은 반드시 아래 중 하나로 끝냅니다.

- `[IMPLEMENT]`: 해결책이 명확하고 바로 구현 가능한 상태
- `[IMPLEMENT WITH GUARDS]`: 구현하되 테스트, rollback, staged rollout, monitoring guard 가 필요함
- `[NEEDS METRIC APPROVAL]`: decision-quality metrics 에 대한 human approval 이 아직 없음
- `[NEEDS MORE EVIDENCE]`: root cause 또는 제약 증거가 부족함
- `[ESCALATE]`: 높은 위험, 정책, 보안, 데이터 손실, irreversible decision 이 있음
- `[DO NOT IMPLEMENT]`: 제안된 해결책이 실제 원인을 닫지 못하거나 더 큰 실패를 만듦

## Constraints

- root cause discovery 를 대신하지 않습니다.
- 구현을 직접 수행하지 않습니다.
- 모든 문제를 architecture redesign 으로 키우지 않습니다.
- companion agents 를 routine fix 에 강제하지 않습니다.
- output 은 사고 과정 나열이 아니라 실행 가능한 해결책이어야 합니다.
