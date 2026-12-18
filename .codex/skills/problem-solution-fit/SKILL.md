---
name: problem-solution-fit
description: Evaluate whether a proposed problem is worth selecting and whether the user's requirement or solution is an effective way to reach the real goal, using task-sized independent specialist review and a Parent synthesis. Use when the user asks to step outside their framing, compare different solution mechanisms or doing nothing, surface hidden assumptions and when they break, identify outcome success metrics, or decide whether to pursue an idea before refining it with solution-refiner. Also use when the owner proposes a method or direction and asks for a review ("이 방법 어때?", "검토해줘", "이렇게 하면 어떨까").
---

# Problem–Solution Fit

사용자의 문제 정의와 솔루션을 검증할 가설로 다룹니다. 한 단계 위에서 **무엇을 해결할 가치가 있는지, 어떤 접근이 실제 목표에 도달하는지** 평가합니다. 현재안을 정교하게 만들기 전에 목표, 유용해지는 상황, 성공 메트릭 후보, 숨은 전제, 다른 해결 원리를 비교합니다.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. Launch `independent-analysis` once with the native analysis batch. For proposal-blind exploration, give Neon the same permitted evidence as the first exploration in a fresh conversation, with no proposed mechanism or prior conclusions. Reuse that opinion for an approved cross-review when it covers the same question and preserves the same context boundary. An earlier opinion that saw the proposal can only inform comparison after the reveal. Follow the shared mode choice and report any unavailable opinion. Launch `synthesis-review` with the frozen candidate and full evidence after the explorations, when that gate applies. A historical Neon main-author conversation may have seen the proposal already. Keep its step IDs and use fresh host helpers for blind exploration.

## Scope And Routing

- `brainstorm`: 아직 후보가 없거나 문제 영역만 막연할 때 선택지를 넓게 만듭니다. 그 결과로 나온 후보 묶음을 이 스킬이 평가합니다.
- 이 스킬: 문제 선택, 목표와 성공 신호, 프레이밍 재검토, 해법 간 비교, 하지 않을 이유를 평가합니다.
- `solution-refiner`: 사용자가 선택한 아이디어의 인과 경로, 실행 디테일, 실패 대응, 스코프와 검증을 정교하게 만듭니다.
- `grill-me`: 정교화된 아이디어에 남은 중요한 설계 결정과 해석 차이를 질문합니다.
- `requirement-clarifier`: 합의된 목표·범위·제약을 검증 가능한 요구사항으로 정리합니다.

기본 연결은 `(brainstorm →) problem-solution-fit → solution-refiner → grill-me → requirement-clarifier`입니다. 각 단계의 결과를 다음 단계에 전달하되, 다음 스킬을 자동 실행하거나 권고를 사용자 수락으로 간주하지 않습니다. 사용자의 기존 선택·승인·답변을 재사용합니다.

이 스킬을 따로 거치지 않은 요구사항도 `requirement-clarifier`의 "1a. Goal Step-Back"이 해결책 쪽 도전자를 `output: clarifier` 모드로 한 번 불러 다른 방법을 비교합니다. 거기서 목표나 문제 자체가 바뀔 만큼 큰 대안이 나오면(`ESCALATE_PSF`) 이 스킬 전체를 돌리도록 권합니다.

이 스킬은 읽기와 제안만 수행합니다. 구현, 요구사항 확정, 외부 쓰기, 새로운 범위 수락을 대신하지 않습니다. 기본 결과는 채팅이며 기록 파일, 증거 패키지, 장부, 해시를 만들지 않습니다.

## Operating Rules

- 명시된 목표·엄격한 타깃·제약·non-goals·산출물 종류·실행 경계·증거 수준을 보존합니다. 대안이 이를 만족하지 못하면 실패한 조건이나 필요한 사용자 변경 결정을 드러냅니다.
- 제공되었거나 해당 요구사항에 존재하는 `User Intent.md`를 먼저 읽습니다. 이후 요구사항과 중요한 충돌이 있으면 어느 쪽도 조용히 덮어쓰지 말고 보고합니다. User Intent만으로 구현 범위를 확대하지 않습니다.
- 사용자 프레이밍 밖의 목표와 문제는 **가설**로 표시합니다. 전문가의 추정, 다수 의견, Parent 권고가 사용자 목표를 대체할 수 없습니다.
- 현재안의 상세 설계·구현 계획으로 들어가기 전에 문제 적합성과 해법 간 비교를 마칩니다. 비교에 필요한 수준의 구체성은 허용합니다.
- 무조건 축소·반대·보류하거나 무조건 현재안을 강화하지 않습니다. 현재안이 우수하면 근거를 들어 선택합니다.
- 제안한 확인·실험은 아직 확보한 증거가 아닙니다. 제공된 관측, 근거 기반 추론, 미확인 주장, 미래 확인 계획을 구분하고, 실행 전 실험을 지지 증거나 높은 증거 강도로 표시하지 않습니다.
- 로컬 사실은 관련 문서·코드에서 확인합니다. 사용자에게 이미 확인 가능한 사실을 묻지 않습니다. 최신·외부 사실이 판정을 바꾸면 허용된 조회로 확인하고 출처와 한계를 표시합니다.

## Adaptive Agent Structure

현재 실행 중인 메인 에이전트가 **Parent**입니다. 렌즈의 수와 별도 에이전트 수를 구분합니다. 목표·문제 가치·가정·대안·비용은 필요한 깊이로 모두 검토하되, 역할 목록 전체를 매번 호출하지 않습니다. 가상 인물이나 Parent 자가 검토를 독립 검토로 표시하지 않습니다.

범위, 남은 불확실성, 실패 영향과 가역성, 필요한 전문성·독립성, 증거 확보 비용을 보고 가장 작은 충분한 팀을 선택합니다. 아래 수는 Parent를 제외한 출발 가이드이며 고정 정원이나 채울 할당량이 아닙니다.

- **작고 명확하며 되돌리기 쉬운 판단: 0개.** Parent가 렌즈를 직접 적용하고 독립 검토를 수행하지 않았음을 공개합니다.
- **한두 가지 중요한 불확실성이 있는 판단: 보통 1–2개.** 결론을 바꿀 질문에 맞는 전문가만 호출합니다. 관련 렌즈는 Parent가 함께 다루고, 분석이 이미 충분하면 전문가 추가 대신 종합 리뷰어 1개만 사용할 수 있습니다.
- **크거나 비용이 높고 되돌리기 어려운 판단, 또는 명시적 독립 검토 요청:** 필요한 전문 분석만 분리하고 별도 `problem-solution-fit-synthesis-reviewer`를 유지합니다. 보통 전문 분석 1–3개와 리뷰어 1개로 시작하며, 다섯 전문 역할 모두가 서로 다른 결정에 필요한 경우에만 전부 호출합니다. 리뷰어는 자신이 작성한 분석을 독립 승인하지 않습니다.

원안 고정 방지를 요청했거나, 열린 설계 결정에서 영향이 크고 첫 해법이 탐색을 좁힐 수 있으면 아래 두 독립 탐색을 적용합니다. 이 경우 두 탐색과 별도 종합 리뷰를 확보합니다. 원안 고정 방지 요청이 없는 작고 명확하며 되돌리기 쉬운 결정은 기존 간단 경로를 따릅니다. 이미 확정된 방식을 열린 선택으로 되돌리지 않습니다.

호출 전에 선택한 질문·역할·인원과 이유를 짧게 밝힙니다. 새 증거가 경계 간 의존성, 상충 또는 미해결 가정을 드러낼 때만 해당 역할을 추가합니다. 해결된 렌즈는 재실행하지 않으며, 범위가 좁아지면 아직 시작하지 않은 불필요한 호출을 줄입니다. 필수 독립 검토를 줄이기 위해 위험을 낮게 분류하지 않습니다. 기존 계약이 지정한 역할·증거 의무는 이 가이드보다 우선합니다.

아래는 선택 가능한 역할 목록이며 호출 순서나 필수 팀이 아닙니다.

| 순서 | 실제 역할 | 소유하는 사고 | 역할 지침 |
| --- | --- | --- | --- |
| 필요 시 | `problem-solution-fit-outcome-metrics` | 실제 목표·유용한 상황·성공 메트릭 후보 | [TOML](../../agents/problem-solution-fit-outcome-metrics.toml) |
| 필요 시 | `problem-solution-fit-problem-reframer` | 문제의 가치·증상과 원인·한 단계 위 프레이밍 | [TOML](../../agents/problem-solution-fit-problem-reframer.toml) |
| 필요 시 | `problem-solution-fit-assumption-auditor` | 숨은 전제·깨지는 상황·판별 증거 | [TOML](../../agents/problem-solution-fit-assumption-auditor.toml) |
| 필요 시 | `problem-solution-fit-solution-explorer` | 서로 다른 해결 원리·현재안·현상 유지 비교 | [TOML](../../agents/problem-solution-fit-solution-explorer.toml) |
| 필요 시 | `problem-solution-fit-value-cost` | 효과·전체 비용·기회비용·하지 않을 이유 | [TOML](../../agents/problem-solution-fit-value-cost.toml) |
| 독립 종합 검토 시 | `problem-solution-fit-synthesis-reviewer` | Parent 종합의 독립 검토·누락·편향·의도 보존 | [TOML](../../agents/problem-solution-fit-synthesis-reviewer.toml) |

등록된 read-only 역할을 실제 `spawn_agent`에 바인딩합니다. 새 등록 역할이 현재 세션의 역할 목록에 아직 노출되지 않은 경우, **실제 별도 default 에이전트**를 생성해 해당 TOML의 `developer_instructions`를 읽고 그대로 적용하도록 할 수 있습니다. 이 경우 역할 바인딩 차이와 읽기 전용 작업 지시를 공개하고, 활성화되지 않은 등록 sandbox가 적용되었다고 주장하지 않습니다. 독립 실행을 가상 렌즈나 Parent 자가 검토로 대체할 수 없습니다.

모든 자식은 읽기 전용 leaf이며 추가 에이전트를 만들지 않습니다. Parent만 위임·질문·최종 권고를 담당합니다.

## Workflow

### 1. Ground Without Choosing A Verdict

원문과 필요한 사실을 읽고 **목표, 확인된 사실, 엄격한 제약, 가정·미확인 사항, 제안된 해법**을 구분합니다. 목표는 사용자가 명시한 것과 추정 가설을 나눕니다. 사실에는 실제 사용자·상황·현재 방식·관측된 실패·기존 기능이, 제약에는 이전 결정·타깃·non-goals·실행/산출물/증거 경계가 포함됩니다. 가능한 범위에서 실패의 빈도와 규모를 확인합니다.

후보를 보기 전에 같은 목표에 적용할 비교 기준을 정합니다. 필수 탈락 조건, 판단을 가르는 결과와 기준선, 비용·위험·가역성 중 중요한 기준을 고릅니다. 수치 자료가 없으면 미확인으로 둡니다. 새 사실이나 사용자 답변이 기준을 바꾸면 이유를 밝히고 영향을 받는 후보를 모두 다시 비교합니다.

가장 유용한 목표 질문은 **“이 기능이 생기면, 누가 어떤 상황에서 무엇을 더 잘할 수 있나요?”**입니다. 질문이 필요하면 현재 방식에서 실제로 실패하거나 비용이 생기는 구체적인 사례까지 확인합니다. 답변 전에도 가능한 목표 가설과 메트릭 후보를 제시하고 조건부 분석을 진행할 수 있습니다. 목표를 임의로 확정하지 않습니다.

### 2. Run Only The Needed Independent Work

**간단 경로:** 필요한 전문가만 호출합니다. 서로 독립적인 전문 분석이 여러 개면 같은 원문·공통 사실·제약으로 병렬 시작합니다. Parent의 선호 결론이나 다른 전문가의 중간·최종 결론은 주지 않습니다. 위임하지 않은 관점은 Parent가 검토하며, 중요하거나 명시적으로 요청된 독립 종합 검토는 유지합니다.

**원안 공개 전 탐색:**

1. **인과·병목 탐색:** `problem-solution-fit-problem-reframer`에게 `phase: causal-exploration`을 지정합니다. 누가 무엇을 시도하며 어디에서 실패하는지, 관측된 실패에 이르는 인과 경로와 가장 큰 병목, 경쟁 원인 가설과 서로 다른 개입 지점을 냅니다. 관측과 가설을 구분하고 원인을 가를 증거를 짚습니다.
2. **외부 선례 탐색:** `problem-solution-fit-solution-explorer`에게 `phase: precedent-search`를 지정합니다. 필요한 기능과 관측된 실패 양상 또는 가설로 표시한 실패 원리로 검색합니다. 실제 구현·연구·다른 분야의 사례에서 어떤 방식이 어떤 조건에서 작동했는지, 이 문제에 적용할 수 있는 조건과 실패 조건, 출처와 증거의 강도를 가져옵니다. 조회가 불가하거나 실패했는지, 조회했으나 관련 사례가 없었는지 구분합니다.

두 탐색은 서로 독립인 새 맥락에서 시작합니다. Codex에서는 `fork_turns: none`으로 생성하고 일반 역할 바인딩 대체를 쓸 때도 같은 격리를 유지합니다. 각자 중립적으로 정리한 목표·확인된 사실·제약·가정·공통 기준과 안전한 출처 경로만 받습니다. 어느 쪽에도 원안이나 이를 드러내는 원문·대화 이력·파일명·제목·경로·검색어를 주지 않습니다. 두 번째 탐색에 첫 번째 탐색의 후보·선호·출력도 주지 않습니다. 제한된 출처 범위를 벗어나 원안이나 다른 탐색을 찾아보지 않도록 알립니다.

사실이나 제약은 출처에 해법이 함께 적혀 있어도 보존합니다. 그런 출처는 전체 경로 대신 ROOT-02A가 허용하는 범위에서 해법을 드러내지 않는 근거만 전달합니다. 보호할 사실이나 조건을 온전히 전달하면 제안까지 드러나는 경우, 조건을 빼거나 약하게 하지 않고 독립 탐색 불가와 충돌한 이유를 기록합니다.

두 탐색이 끝난 뒤(실패·미실행은 그 상태와 원인을 확인한 뒤) 원안을 열어 비교와 종합 검토에 사용합니다. 실행할 수 없는 독립 탐색이나 실패는 단계·이유와 함께 `incomplete`로 공개합니다. Parent의 추가 분석은 조건부 자료로 쓸 수 있으며 독립 탐색으로 세지 않습니다. 필요한 경우에만 제한적으로 재시도하고, 새로운 사실이 들어오면 영향을 받는 분석만 갱신합니다. 선택하지 않은 역할은 실패가 아닙니다.

### 3. Define Outcome Metric Candidates

성공 메트릭은 사고를 자극하는 **후보**입니다. 작업량·기능 수·대시보드 숫자보다 목표 상황에서 실제로 좋아지는 결과를 먼저 제시합니다. 필요한 만큼의 핵심 후보와 균형 지표만 선택합니다.

각 후보에 다음을 포함합니다.

- 연결되는 자연어 목표와 개선을 만들 인과 이유
- 정의·관측 대상·분모(해당 시)·단위
- 현재 baseline과 근거, 또는 unknown
- 측정 출처·비교 방식·관찰 기간
- 제안 임계값과 그 이유, 또는 아직 정할 수 없는 이유
- **candidate hard gate / diagnostic** 구분과 사용자 확정 여부; 이미 확정된 hard gate는 그대로 보존
- 목표를 달성하지 않고 수치만 개선하는 방법, 이를 드러낼 반대/균형 지표
- 측정·인과·표본의 불확실성

관측값이나 임계값을 꾸며내지 않습니다. 수치 근거가 없으면 unknown과 필요한 자료를 제시합니다. 대안을 공정하게 비교하기 위해 가능한 한 같은 대상·분모·기간·목표 기준을 사용합니다. 계산이 제공되면 집계에서 표본으로 내려가는 확인과 원자료에서 재집계하는 확인을 분리하고, 실제로 수행한 범위만 말합니다.

메트릭 후보를 승인받아야만 유용한 분석을 시작할 수 있다는 필수 중단을 만들지 않습니다. 추정 메트릭을 사용한 권고는 조건부로 표시합니다. 후보를 사용자 수락 없이 binding gate, 요구사항, 구현 완료 기준으로 승격하지 않습니다. 이후 요구사항·구현의 hard-gate 확정과 승인 경계는 그대로 유지합니다.

### 4. Compare Fit, Assumptions, And Competing Paths

Parent는 직접 분석과 실제로 받은 전문 출력에서 다음을 연결합니다.

1. 이 문제를 선택할 가치: 영향받는 상황·빈도·심각성·현재 대처·더 중요한 병목과 비교합니다.
2. 목표 인과 적합성: 각 해법의 조치가 사용자 행동/시스템 상태를 거쳐 목표 결과로 이어지는 경로와 가장 약한 연결을 평가합니다. 완벽하게 구현해도 무엇이 남는지 확인합니다.
3. 숨은 전제: 주장, 왜 필요한가, 증거 상태, 구체적으로 깨지는 상황, 깨질 때 솔루션/권고에 미치는 영향, 이를 구분할 가장 작은 확인을 보여줍니다.
4. 실제 경쟁 경로: 원안, 병목이나 약점을 보완한 원안, 다른 원리의 경로, 아무것도 바꾸지 않는 기준선을 같은 기준으로 비교합니다. 기존 기능 재사용이나 업무 방식 변경도 적합하면 포함합니다. 같은 이름의 변형을 다른 원리로 세지 않고, 만들 수 없는 경로는 이유를 적습니다.
5. 가치와 전체 비용: 각 경로의 탈락 조건, 기존 위험을 만드는 원인이 사라지는지 남는지, 새로 생기는 위험을 설명합니다. 기대 효과와 구현·사용·운영·유지·기회비용에 더해 원안 보완 또는 다른 방식으로 전환하는 비용, 되돌리기 어려움과 2차 효과를 평가합니다. 근거가 부족하면 비교 가능한 범위와 미확인을 표시합니다.

대안은 동일한 목표와 제약에서 비교합니다. 프레이밍 변경으로 더 중요한 문제를 발견해도 자동으로 목표를 바꾸지 말고 사용자에게 선택지로 제시합니다.

### 5. Parent Synthesizes, Then An Independent Agent Reviews

Parent는 필요한 관점들을 이유와 증거 강도로 종합합니다. 점수 평균·다수결·전문가 수가 권고를 결정하지 않습니다. 충돌하는 사실, 가치 판단, 미확인 전제를 구분하고 가장 강한 반론을 남깁니다.

독립 종합 검토가 필요한 위 조건에서는 실제 `problem-solution-fit-synthesis-reviewer`를 생성합니다. 리뷰어에게 **원문·공통 사실/제약·선택한 역할과 이유·실제로 생성된 모든 전문 결과·Parent 초안**의 접근 가능한 경로를 전달합니다. 전문 분석을 따로 위임하지 않았다면 원문과 Parent 분석을 직접 검토하며, 선택하지 않은 역할의 결과를 요구하지 않습니다. Parent 요약만 보고 승인하지 않게 합니다. 원안 공개 전 탐색을 했다면 리뷰어가 두 탐색에 실제 전달한 입력(중립 브리프 원문과 전달한 구체적인 출처 경로)을 직접 읽을 수 있게 합니다. 확보한 탐색 결과·확인한 출처와 미확인·실패 사유도 전달합니다.

리뷰어는 목표 왜곡, 솔루션 고정, 의도/제약 다운그레이드, 꾸며낸 메트릭, 빈 대안, 약한 인과 연결, 사라진 반론, 과도한 확신을 확인합니다. Parent가 리뷰어 의견을 직접 대신 작성할 수 없습니다.

Parent는 리뷰 결과를 근거로 수정하거나 이견을 설명하고, 최종 권고를 소유합니다. 수정이 핵심 목표·비교·권고를 바꾸면 같은 독립 리뷰어에게 변경 내용을 다시 검토하게 합니다. 리뷰가 실패하면 실제 incomplete 상태를 표시합니다. 리뷰어 지적도 새 범위 수락이나 사용자 승인으로 간주하지 않습니다.

### 6. Recommend A Decision And Hand Off

가능한 경로에서 가장 강한 반론을 다룬 뒤 한 단계 더 나아질 보완을 짚습니다. 결론을 바꿀 불확실성이 있으면 대신 가장 작은 판별 확인과 결과별 선택 기준을 제시합니다. 더 나은 경로가 뒷받침되지 않으면 원안 또는 현 상태 중 근거가 더 강한 쪽을 유지합니다. 아래 중 하나를 실행 가능한 **권고**로 제시합니다.

- **proceed-to-refine**: 선택할 문제와 현재 접근이 타당합니다. 다음 `solution-refiner`에서 무엇을 정교하게 만들지 지정합니다.
- **pivot**: 목표를 보존하는 더 적합한 다른 접근, 또는 별도 승인이 필요한 다른 문제 선택을 권합니다.
- **investigate**: 특정 불확실성이 선택을 바꿉니다. 가장 작고 유용한 판별 증거와 결과별 선택을 제시합니다.
- **do-not-pursue**: 현상 유지/다른 우선순위가 낫다는 근거와 이 결론을 바꿀 조건을 제시합니다.

권고는 실행 승인·요구사항 확정·사용자 수락이 아닙니다. 수락된 경로만 다음 스킬에 넘기며, 미확정 목표·메트릭·가정은 열린 상태로 보존합니다.

## User-Facing Output

쉬운 한국어로(`CLAUDE.md` ROOT-18M) 하나의 읽기 쉬운 종합을 전달합니다. 전문가별 보고서 나열이나 내부 실행 기록을 본문 대신 내놓지 않습니다.

1. **권고와 이유**: 권장 문제/목표/접근, 선언된 목표와 추정 목표의 구분, 판정과 확신의 한계
2. **실제로 유용한 상황**: 누가 언제 무엇을 더 잘하게 되는지와 현재 방식의 실패
3. **성공 메트릭 후보**: 먼저 목표 연결·핵심 메트릭·baseline·성공 신호/unknown·확정 상태를 간결한 표로 보여줍니다. 정의·대상·분모·단위, 측정 출처·비교·기간, 임계값 이유, gate 후보/diagnostic, gaming·균형 지표, 불확실성은 각 후보 설명에 이어 붙여 필수 정보를 보존합니다. 모든 정보를 한 개의 넓은 표에 몰아넣지 않습니다.
4. **한 단계 위에서 본 문제**: 원래 프레이밍과 재프레이밍, 더 중요한 병목 또는 문제를 선택하지 않을 이유
5. **숨은 전제와 깨지는 상황**: 주장·필요성·증거·반례 상황·권고 영향·판별 확인
6. **대안 비교**: 원안·보완한 원안·다른 원리·기준선의 효과, 탈락 조건, 남는 위험과 새 위험, 보완·전환 비용. 선례의 적용 조건과 출처
7. **가장 강한 반론과 미확인 사항**: 남은 이견과 증거의 한계, 실행 가능한 보완 또는 최소 판별 확인과 결과별 선택
8. **다음 사용자 결정과 handoff**: 추천 경로, 필요한 선택, 보존할 목표·제약·메트릭 상태·가정·위험, 다음 스킬에서 다룰 내용

마지막에 짧게 실제 참여 역할과 검토 완료/incomplete 상태를 공개합니다. 원안 공개 전 탐색이나 검색이 불가했다면 실제 이유를, 역할 바인딩 fallback을 사용했다면 그 사실을 명시합니다. 모든 단계가 현재 실행으로 완료되지 않았는데 완료했다고 쓰지 않습니다.

## Anti-Patterns

- 사용자의 솔루션을 먼저 상세화하고 뒤늦게 목표나 대안을 끼워 맞추기
- 역할 수를 채우려고 전체 팀을 호출하거나 Parent 자가 검토를 독립 검토로 표시하기
- 전문가에게 선호 결론을 심거나 초기 전문가끼리 답을 공유해 독립성을 잃기
- 클릭 수·생성 수·기능 수·평균 점수로 실제 목표 달성을 대체하기
- 근거 없는 수치, 가상의 사용자 사실, 미승인 hard gate를 확정처럼 쓰기
- “더 작게”, “하지 마라”, “다른 방식”을 근거 없는 기본 답으로 삼기
- 명시된 목표·artifact·evidence 수준을 바꿔 쉬운 대안으로 승리시키기
- 새 영구 상태·검증 체계·수락 절차를 분석 완료의 보편적 조건으로 추가하기
- Parent/리뷰어 권고를 사용자 결정으로 취급하거나 다음 스킬을 자동 실행하기
