---
name: solution-refiner
description: Refine and stress-test the user's selected idea within its preserved goal. Use for mechanism gaps, design coherence, dependencies, sequencing, failure handling, and same-direction tradeoffs before interactive design clarification; route problem choice, divergent alternatives, and whether to do it to problem-solution-fit.
---

# Solution Refiner

reference @./references/review-lenses.md

사용자가 선택한 아이디어를 더 정교하고 견고한 개념으로 만드는 리뷰입니다. 목표와 해결 방향을 보존하면서 "이 아이디어가 제대로 작동하려면 무엇이 더 명확해야 하는가"를 검토합니다.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. Launch `refinement-analysis` alongside the stress/deepening companions, and `concept-review` alongside the independent reviewer once the refined concept exists.

## Trigger and Boundary

- 선택한 아이디어의 허점, 상호작용, 실패 대응, 범위, 의존성, 같은 방향 안의 설계 선택을 검토할 때 사용합니다.
- 목표, 문제 선택, 요구사항 자체의 적합성, 다른 해결 원리, 하지 않을 이유를 한 단계 위에서 검토하려면 `problem-solution-fit`을 사용합니다.
- 기본 흐름은 `problem-solution-fit` → `solution-refiner` → `grill-me` → `requirement-clarifier`입니다. 앞 단계의 파일이나 완료 표시는 필수 입력이 아닙니다. 사용자가 직접 선택한 아이디어로도 시작할 수 있습니다.
- `grill-me`는 중요한 미결 설계 선택을 사용자와 인터뷰로 좁힙니다. `requirement-clarifier`는 이후 합의한 요구사항을 고정합니다. 이 리뷰는 상세 요구사항이나 구현 계획을 대신 작성하지 않습니다.
- 이미 구현된 코드의 결함 검토는 `implementation-brake`, 실행 중 버그 조사는 `systematic-debugging`의 범위입니다.

## Contract

- 입력에서 목표, 선택한 아이디어, 제약, 비목표, 숨은 전제, 기존 반론을 분리해 보존합니다.
- 성공 메트릭은 상위 단계 또는 사용자 입력을 이어받습니다. **후보**와 **사용자 확정 기준**을 구분하고, 목표나 확정 기준을 재정의하지 않습니다. 후보의 의미나 측정 경로는 보강할 수 있지만 확정 기준으로 승격하지 않습니다.
- 별도의 decision-quality metrics 승인 단계를 만들지 않습니다. 후보 메트릭만 있거나 메트릭이 없어도 검토를 시작하며, 판단에 실제로 영향을 주는 불확실성만 명시합니다.
- 같은 방향 안에서 더 단순하거나 완결적이거나 유연한 설계 선택을 비교합니다. 다른 문제 정의나 해결 원리의 경쟁은 반복하지 않습니다.
- 현재 아이디어를 완벽히 구현해도 목표에 도달하지 못한다는 구체적 근거가 나오면 억지로 보강하지 않습니다. 충돌과 깨지는 전제를 제시하고 `return-to-fit`으로 돌려보냅니다. 문제나 방향을 몰래 바꾸지 않습니다.
- 검토 완료는 구현 승인이나 합의 완료를 뜻하지 않습니다. 제안은 제안으로, 미결 사용자 선택은 미결로 남깁니다.

## Parent and Companion Agents

parent가 입력 경계, 작업 배분, 종합, 최종 권고, 기록을 책임집니다. 다음 역할은 읽기 전용 분석을 수행하며 최종 결정권을 갖지 않습니다.

| Role | 책임 |
| --- | --- |
| `solution-refiner-thinker` | 선택한 아이디어의 구조, 상호작용, 2차 효과, 실패 역추적으로 구체적인 보강안을 만듭니다. |
| `solution-refiner-causal-coverage-reviewer` | 선택한 개입의 작동 조건과 결과까지의 인과 연결에서 보강 가능한 빈칸과 적합성 재검토 신호를 구분합니다. |
| `solution-refiner-scope-targeter` | 목표를 보존하는 범위의 하한·상한과 유지·보강·축소의 실제 비용을 봅니다. |
| `solution-refiner-readiness-reviewer` | 다음 인터뷰에서 정해야 할 선택, 입력, 관찰 방법, 의존성을 찾습니다. 준비도는 **추가 설계 명료화 준비도**입니다. |
| `solution-refiner-reviewer` | parent의 종합과 보조 분석을 독립 검토하여 과신, 누락, 무단 방향 변경, 목표·메트릭 약화를 찾습니다. |

짧고 단순한 리뷰는 parent가 직접 수행할 수 있습니다. 복합적이거나 비용이 크거나 깊은/독립/멀티 에이전트 검토가 요청된 경우 실제 `thinker`와 `reviewer`를 모두 호출합니다. 인과 연결, 범위, 명료화 준비도가 결론을 바꿀 수 있거나 사용자가 해당 검토를 요청하면 관련 lens-owner도 호출합니다. 모두를 의무 호출하지는 않습니다.

- 독립 분석이 가능한 thinker와 lens-owner는 같은 입력 경계를 받고 병렬로 검토합니다.
- 각 agent에게 목표·선택한 방향·후보/확정 메트릭·제약·기존 반론, 맡은 질문, 읽기 전용 경계를 전달합니다. 결론을 유도하지 않습니다.
- reviewer는 원본 입력과 parent의 **초안 종합**, 실제 companion 결과를 받은 뒤 독립 검토합니다. parent는 그 결과를 반영하고 중요한 반론을 보존합니다.
- agent를 실제 호출하고 완료 결과를 읽어야 delegated review로 표시합니다. 호출 실패나 기능 부재를 공개하고 검토 한계를 남깁니다. 역할 이름만 붙인 자체 분석으로 독립성을 주장하지 않습니다.

## Workflow

### 1. Preserve the selected direction

직접 입력과 관련된 원문만 읽고 목표, 선택한 아이디어, 작동할 상황, 제약, 비목표, 기존 전제·반론을 짧게 고정합니다. requirement-local `User Intent.md`가 존재하거나 지정되면 먼저 읽고 보존합니다. 합의된 계약과 실제 상황이 충돌하면 임의로 선택하지 말고 충돌을 보고합니다.

상위 검토 결과가 있으면 선택 이유와 기각한 대안, 남은 불확실성을 이어받습니다. 입력이 없다는 이유로 상위 보고서를 요구하지 않습니다. 방향 선택 자체가 미결이면 `problem-solution-fit`으로 안내합니다. 설계 질문 때문에 가능한 분석까지 멈추지는 않습니다.

### 2. Stress-test how the idea works

`references/review-lenses.md`에서 이 아이디어에 중요한 2–4개 렌즈를 고릅니다. 선택한 개입 → 사용/운영 조건 → 관찰 가능한 변화 → 목표 결과의 연결을 재구성하고 다음을 확인합니다.

- 중간 동작, 책임 경계, 의존성, 순서, 피드백이 서로 일관되는가?
- 어떤 전제가 어떤 상황에서 깨지는가? 그러면 어디서 실패하고 무엇을 관찰할 수 있는가?
- 재시도, 부분 실패, 복구, 성공 이후 운영 비용에 어떤 빈칸이 있는가?
- 기존 목표를 달성하는 데 범위가 부족하거나 불필요한 조정 비용을 만들고 있는가?
- 미결 선택 중 다음 인터뷰에서 반드시 정해야 할 것은 무엇인가?

전제마다 사실/추정/미확인을 구분합니다. 아이디어의 작동을 보강할 수 있는 빈칸과 문제·해결 방향의 적합성을 무너뜨리는 근거를 구분합니다. 후자는 `return-to-fit` 근거로 보존합니다.

### 3. Deepen and propose a refined concept

필요한 companion 분석을 수집해 현재안과 **같은 방향의 보강안**을 비교합니다. 각 변경은 해결하는 실패, 기대 효과, 추가 비용, 유지하는 제약을 설명합니다. 변경할 이유가 없으면 현재안을 유지합니다. 비교표 개수를 맞추기 위한 가짜 선택지는 만들지 않습니다.

축소는 실제 비용·의존성·실패 위험 근거가 있을 때만 제안합니다. 완결성 보강은 목표에 필요한 빠진 동작이 있을 때 제안합니다. 기존 목표·엄격한 타깃·비목표를 약화하거나 확장해야 하는 변경은 합의 사항처럼 쓰지 않습니다.

결론을 바꿀 관찰이 필요하면 조건부 관찰 제안을 남깁니다. 기존 기준선, 관찰값, 결과별 판단, 판단 불가 조건을 구분하고 후보 기준임을 표시합니다. 이 리뷰는 실험 실행을 자동 승인하지 않으며 새 평가 체계나 증거 패키지를 요구하지 않습니다.

### 4. Independently review and synthesize

delegated review에서는 reviewer가 초안 종합과 실제 companion 결과를 검토합니다. parent는 논리, 원본 입력, 증거를 근거로 충돌을 해결합니다. 다수결로 결론을 정하지 않습니다. 채택하지 않은 반론도 맞으면 비용이 크거나 agent 간 실질적 충돌이면 최종 종합에 보존합니다.

다음 중 하나로 명확히 판정합니다.

- `refine-ready`: 현재 개념을 유지하고 다음 설계 명료화로 갈 수 있습니다.
- `refine-with-changes`: 같은 방향의 핵심 보강안을 제시하며 사용자와 더 명료화할 가치가 있습니다.
- `needs-clarification`: 구체적 미결 입력·설계 선택이 판단을 바꿉니다. 관련 질문과 가능한 분석 결과를 함께 남깁니다.
- `return-to-fit`: 구체적 근거가 문제 선택이나 방향의 적합성을 무너뜨립니다. 어떤 전제가 깨지고 목표에 왜 도달하지 못하는지 명시합니다.

첫 세 판정은 `grill-me`에서 미결 설계 선택을 좁힐 준비 상태를 뜻합니다. 구현 가능·승인·요구사항 확정을 뜻하지 않습니다. `return-to-fit`에서는 상세 보강을 중단하고 상위 적합성 검토로 돌아갈 이유를 설명합니다.

### 5. Write the scribe record

기본적으로 parent가 루트 `solution-refiner/<topic-slug>/<YYYY-MM-DD-HHMM>-review.md`에 회의록을 남깁니다. 같은 주제 디렉터리는 재사용하고 기존 기록을 덮어쓰지 않습니다. 사용자가 파일을 원하지 않으면 생략합니다. 쓰기 불가나 repo root 불확정이면 생략 이유를 알립니다.

기록은 목표·선택 방향, 메트릭의 후보/확정 상태, 전제와 깨지는 상황, 실제 lens 분석의 핵심 신호, 현재안/보강안의 tradeoff, 판정 근거, 중요한 반론, 다음 인터뷰 질문, 출처를 담습니다. reviewer를 사용하면 `Reviewer Digest`도 남깁니다. 이 기록은 SSOT, 요구사항, 진척 관리, 구현 승인을 대체하지 않습니다.

## Output Shape

사용자에게 다음을 한 번에 이해할 수 있는 종합으로 전달합니다. agent 결과를 순서대로 복붙하지 않습니다.

1. **선택한 아이디어와 보존한 목표** — 후보/확정 메트릭과 입력 제약을 필요한 만큼 표시합니다.
2. **약한 부분과 깨지는 전제** — 구체적인 상황, 실패, 근거, 판단의 한계를 연결합니다.
3. **정교화한 개념** — 같은 방향의 핵심 보강, 기존안 대비 얻는 것·드는 비용·남은 선택을 설명합니다.
4. **종합 판정** — 판정, 결정적 이유, 보존한 반론(없으면 none), 필요한 후속 확인을 남깁니다.
5. **다음 단계** — `grill-me`에서 정할 질문 또는 `problem-solution-fit`으로 돌아갈 이유를 제시합니다. 다음 스킬을 자동 실행하지 않습니다.

companion을 사용했다면 각 역할의 핵심 신호와 최종 판정에 미친 영향만 간결하게 덧붙입니다. 기록을 만들었으면 실제 절대 경로 링크를 제공합니다.

## Anti-Patterns

- 목표·문제·해결 원리를 다시 경쟁시키며 `problem-solution-fit`을 반복하기.
- 현재 아이디어가 목표를 달성할 수 없다는 증거를 숨기고 설계만 계속 다듬기.
- 메트릭 후보를 확정 기준으로 쓰거나 검토 시작 전에 불필요한 메트릭 승인 단계를 만들기.
- 더 작게, 더 크게, 더 많은 기능을 기본 처방으로 삼기.
- reviewer를 thinker로 대체하거나 실제 호출 없이 독립 검토를 주장하기.
- 미결 선택을 임의로 확정하고 상세 요구사항·실행 준비 완료·구현 승인으로 넘기기.
- 문자열 검사나 추가 증거 문서의 존재로 아이디어의 적합성·품질을 판정하기.
