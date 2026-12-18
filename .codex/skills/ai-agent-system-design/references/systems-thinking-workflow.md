# 시스템 동학 심화 workflow

기존 Thinking in Systems 절차를 이 스킬이 소유합니다. 일반 복합 시스템 동학에도 적용합니다. 본문은 현재 SKILL.md의 승인·기본 모델·조건부 위임 정책을 따릅니다.

## Positioning & Differentiation (기존 시스템 설계 스킬과의 차별점)

이 스킬은 기술 컴포넌트 스펙이나 개별 API를 정의하기 전에 **시스템이 시간과 상태에 따라 어떻게 상호작용하고 진화하는지(System Dynamics)**를 다루는 최상위 관점입니다.

| 스킬 | 다루는 계층과 핵심 질문 | 라우팅 경계 |
|---|---|---|
| **`ai-agent-system-design` 동학 심화** | **집중 시스템 동학(System Dynamics) 설계 및 리뷰**: Elements·Interconnections·Purpose, Inflow·Stock·Outflow, Reinforcing/Balancing 피드백 루프, Delay(지연), Observability & Control, Global vs. Local 목표 정렬, 6대 System Traps, Resilience & Self-Organization, Leverage Points | 에이전트 전체 설계는 `ai-agent-system-design`; 본 스킬은 집중 동학 분석과 다른 복합 시스템 동학 |
| `system-design` | **기술 서비스/인프라 블루프린트**: API 엔드포인트, QPS/대역폭/스토리지 용량 산정, DB/캐시/큐 배치, 가용성·페일오버 | 본 스킬로 상위 루프·스토크·목표 정렬을 확정한 뒤 구체적 서비스/API 설계로 내려갈 때 사용 |
| `architecture` | **개별 기술/구조 의사결정(ADR)**: 특정 기술 스택 비교, 단일 컴포넌트 경계 결정 | 시스템 내 개별 기술 선택이나 ADR 문서화가 필요할 때 사용 |
| `data-system-designer` / `data-system-reviewer` | **DDIA 기반 데이터 정합성**: 트랜잭션 격리, 복제·파티셔닝, 멱등성, 스키마 마이그레이션 | 영속 데이터 스토어와 일관성 불변조건을 상세화·감사할 때 사용 |
| `problem-solution-fit` / `solution-refiner` | **제품 문제 선택 및 아이디어 정교화**: 해결할 가치가 있는 문제인지, 단일 솔루션 개념 보강 | 무엇을 만들지 결정한 뒤, 에이전트 시스템 전체는 `ai-agent-system-design`, 집중 동학 분석은 본 스킬로 연결 |

이 스킬은 읽기와 설계/리뷰 제안만 수행합니다(Read-Only / Proposal Mode). 소스 코드·테스트·설정을 직접 수정하거나 구현을 자동 시작하지 않으며, 구현에는 사용자의 명시적 승인이 별도로 필요합니다.

---

## Execution Modes (기본 독립 에이전트 모드 vs. 고급 사고 모드)

### 1. 기본 분석과 조건부 독립 분석

기본은 현재 모델의 읽기 전용 분석입니다. 독립 분석을 요청받거나 복합·비가역 설계의 별도 감사가 필요하고 런타임에서 허용되면 아래 기존 역할을 사용해 검증·종합합니다. 모든 설계에 하위 에이전트를 강제하지 않습니다.

| 역할 | 용도 | 에이전트 정의 |
|---|---|---|
| `thinking-in-systems-architect` | **시스템/하네스 상위 설계(`design`)**: Paradigm & Goal, Global vs. Local 목표 정렬, Stock-Flow 토폴로지, Reinforcing/Balancing 루프와 Delay 축소, 탈락 정보화(Information Flow), Resilience & Self-Organization, 고레버리지 개입 지점 설계 | `thinking-in-systems-architect` (호스트의 기존 읽기 전용 역할) |
| `thinking-in-systems-reviewer` | **시스템/하네스 상위 평가 및 감사(`review`)**: 로컬 성공에도 전체 통과가 0이 되는 전수 탈락 병목 진단, 피드백 루프/지연 결함, 탈락 정보 증발, 6대 System Traps 전수 감사, Leverage Point 처방 | `thinking-in-systems-reviewer` (호스트의 기존 읽기 전용 역할) |

- **독립 설계 분석을 선택한 경우(`design`)**: `thinking-in-systems-architect`를 호출해 초안 동학 구조를 설계합니다. 복잡하거나 비가역적인 하네스/아키텍처 설계에서는 `thinking-in-systems-reviewer`까지 연이어 호출해 6대 함정과 목표 정렬 실패를 압박 검토한 뒤 종합합니다.
- **독립 리뷰를 선택한 경우(`review`)**: `thinking-in-systems-reviewer`에 대상 경로·제약·관측 사실을 편향 없이 전달해 독립 감사를 수행하고, 호출한 Root가 실제 아티팩트와 대조해 최종 리포트를 작성합니다.
- 런타임 제약으로 서브에이전트 호출이 불가능하거나 실패한 경우, 자가 검토를 독립 에이전트 검토로 위장하지 않고 그 한계를 명시합니다.

### 2. Advanced Thinking Mode (고급 사고 모드 — Codex + Claude + Gemini 3중 프론티어 AI 모델 종합)

사용자가 **"고급 사고 모드"**, **"3중 모델 / 3개 프론티어 모델"**, **"codex, claude, gemini 종합 설계/리뷰"**, 또는 **`/boost` 기반 심층 다중 모델 시스템 사고**를 요청하면 [tri-model-consultation.md](tri-model-consultation.md) 및 [multi-model-consultation](../../multi-model-consultation/SKILL.md)의 프로토콜에 따라 **3대 프론티어 AI 모델 패밀리(Codex [OpenAI] + Claude [Anthropic] + Gemini [Google via AGY])**를 모두 호출하여 종합합니다.

1. **3대 프론티어 모델 독립 분석**:
   - **Codex (OpenAI)**: 호출한 Root 또는 로컬 `thinking-in-systems-*` 서브에이전트(또는 `codex exec --sandbox read-only`)
   - **Claude (Anthropic)**: `claude -p --model <model> --permission-mode plan --tools '' ...`
   - **Gemini (Google)**: `agy --new-project --model=<gemini-model> --mode=plan --sandbox ...`
2. **블라인드 동일 브리프 전달**: 세 모델 모두에게 선호 결론 없이 동일한 시스템 맥락, 제약, 도넬라 메도스 6대 축 질문을 병렬 전달합니다.
3. **호출한 Root의 변증법적 종합**: 다수결 투표가 아니라, 세 프론티어 모델이 찾아낸 Stock/Flow 병목, 숨은 Delay, 6대 System Traps, 그리고 Leverage Point(Parameter vs. Structure/Rule vs. Self-Organization vs. Goal/Paradigm) 제안을 비교·검증하여 **3중 프론티어 모델 종합 테이블**과 통합 설계/리뷰 결론을 제시합니다.

---

## Core Framework: Donella Meadows' *Thinking in Systems*

설계와 리뷰 모두 반드시 아래 8개 핵심 원칙을 관통해야 합니다(상세 기준은 [meadows-framework.md](meadows-framework.md) 참고).

1. **시스템의 3요소와 창발성 (`Elements`, `Interconnections`, `Purpose`)**
   - 개별 모듈의 정교함만으로 전체 가치를 판단하지 않습니다. 단순 선형 연결도 목적을 충족하면 적절하며, 관측된 병목·목표 충돌을 근거로 연결 변경을 검토합니다.
   - **부분 최적화의 역설**: *"생성 -> 평가 -> 필터링 각각 모두 잘해, 근데 통과되는 애가 없어."* 개별 요소가 로컬에서 잘 작동해도 상호작용과 피드백이 끊기면 전체 시스템의 최종 수율(Stock)은 0이 될 수 있습니다.
2. **유량과 저량 (`Inflow`, `Stock`, `Outflow`, `Buffer and Stock`)**
   - 시스템의 핵심 축적 상태(`Stock`)와 유입(`Inflow`)·유출(`Outflow`) 보존 법칙, 그리고 단계 간 속도 차이와 충격을 흡수하는 완충 버퍼(`Buffer and Stock`)를 명시합니다.
3. **피드백 루프와 지연 (`Reinforcing Loop [R]`, `Balancing Loop [B]`, `Feedback & Delays`)**
   - 증폭/성장/폭주를 만드는 `Reinforcing Loop (R)`와 목표 추구/오차 교정/안정을 만드는 `Balancing Loop (B)`를 식별합니다.
   - **지연(Delay) 축소의 원칙**: 시스템은 상태에 따라 행동이 변하므로, 관측·판단·제어에 지연이 있으면 올바른 관측으로도 올바른 행동을 할 수 없습니다(진동·과잉 교정·뒷북 대응). 지연을 줄이거나 제어 주기를 지연 길이에 맞춰 설계합니다.
4. **운영의 두 능력 (`Observability` & `Control`) 및 적응적 태도**
   - **시스템 전체의 행동을 측정**: 로컬 모듈 점수가 아니라 전체 수율, Stock 변화, 루프 반복 분포, 다양성을 측정합니다.
   - **탈락은 단순 종료가 아니라 정보여야 함 (`Information Flow`)**: 기각·탈락·실패가 그냥 폐기(`exit`)되지 않고, 탈락 사유와 병목 차원이 상위 생성·라우팅·할당을 교정하는 구조화된 정보 흐름이 되어야 합니다.
   - **관측·학습·적응**: 시스템을 완벽하고 경직되게 통제하려 하지 말고, 관측하고 배우면서 적응하도록 설계합니다.
5. **목표 정렬 (`Goal Alignment`: `Global Objective` vs. `Local Objective`)**
   - 각 Agent가 자신의 `Local Objective`에 따라 올바르게 행동하더라도 전체 시스템의 `Global Objective (Goal Objective)`는 실패할 수 있습니다. 모든 에이전트의 로컬 보상·게이트·정보 입력이 전체 목표에 기여하는지 검증합니다.
6. **목표와 패러다임의 구별 (`Goal` vs. `Paradigm`)**
   - `Goal`은 달성하려는 최적화 대상이고, `Paradigm`은 왜 그 목표를 달성해야 하며 어떤 방법이 좋은가에 대한 사고방식과 근본 전제입니다.
7. **개입 지점 (`Leverage Points` — 저레버리지에서 고레버리지 순)**
   - `Parameter` (임계값, 재시도 횟수, 가중치)
   - `Structure and Rule` — 특히 3대 핵심 구조 개념인 **`Buffer and Stock`**, **`Feedback & Delays`**, **`Information Flow`** 및 시스템 규칙/권한 경계
   - `Self-Organization` (메타 최적화 / 시스템이 스스로 구조와 전략을 개선하도록 하는 것)
   - `Goal` (시스템 전체의 목표 재정의 및 정렬)
   - `Paradigm` (근본 전제와 사고방식의 전환)
8. **6대 시스템 함정 (`System Traps`) & 지속성 특성 (`Resilience`, `Self-Organization`)**
   - 6대 함정: `Seeking the Wrong Goal`, `Rule Beating`, `Drift to Low Performance`, `Success to the Successful`, `Shifting the Burden`, `Escalation`
   - 지속성 2대 특성: 충격을 흡수하고 복원하는 **`Resilience(회복탄력성)`**와 스스로 학습·진화하는 **`Self-Organization(자기조직화)`**

---

## Workflow

### Step 1. 작업 모드와 사고 모드 결정

1. **Task Mode 선택**:
   - `design`: 새로운 하네스, 멀티 에이전트 파이프라인, 복잡한 모듈 간 아키텍처의 최상위 동학 설계
   - `review`: 기존 또는 제안된 시스템/하네스/설계의 동학 병목, 전수 탈락 위험, 시스템 함정, 레버리지 포인트 평가
   - `design-and-review`: 상위 설계 생성 후 즉시 독립 리뷰어로 함정·병목 압박 검증
2. **Execution Mode 선택**:
   - 기본값은 **현재 모델 분석**. 독립 검토 요청 또는 복합·비가역 설계의 감사가 필요하고 허용될 때 기존 architect/reviewer 역할을 선택합니다.
   - 사용자가 고급 사고 모드 / 3중 프론티어 모델(`codex`, `claude`, `gemini`)을 요청한 경우 **Advanced Thinking Mode**로 전환하여 [tri-model-consultation.md](tri-model-consultation.md)의 절차를 실행합니다.

### Step 2. 시스템 경계와 사실 고정 (Grounding)

- 관련 요구사항, `User Intent.md`, 기존 아키텍처/하네스 문서 및 핵심 코드 경로만 읽고 사실과 가정을 분리합니다.
- 서브에이전트 또는 3대 프론티어 모델에게 전달할 브리프에는 **접근 가능한 경로·라인 범위와 제약 조건**만 담고, 부모의 선호 결론을 미리 심지 않습니다.

### Step 3. 독립 에이전트 또는 3중 프론티어 모델 실행

- **현재 모델 / 조건부 독립 분석**:
  - 기본은 현재 모델이 직접 분석합니다. 아래 호출은 독립 분석을 선택한 경우입니다.
  - `design`: `thinking-in-systems-architect` 호출 (복합 설계나 `design-and-review` 시 `thinking-in-systems-reviewer`로 후속 독립 감사).
  - `review`: `thinking-in-systems-reviewer` 호출.
- **Advanced Thinking Mode**:
  - 프리플라이트에서 `codex`(OpenAI), `claude`(Anthropic), `agy`(Google Gemini) 3개 모델 패밀리의 다양성과 가용성을 확인합니다(필요 시 `python3`로 [systems_audit.py](../scripts/systems_audit.py) `tri-preflight <participants.json>` 활용).
  - 세 프론티어 모델에서 독립 1차 응답을 수집하고(`verify-tri-run <manifest.json>`으로 `stdout.txt` 완료 상태 및 관측 모델 다양성 검증 가능), 실패·타임아웃이 발생한 모델은 즉시 있는 그대로 기록합니다.

### Step 4. 동학 검증 및 호출한 Root 종합

- 수집된 설계 또는 리뷰를 실제 레포 제약과 대조합니다.
- 정형 동학 모델이 구성된 경우 `python3`로 [systems_audit.py](../scripts/systems_audit.py) `audit <model.json>`을 실행해 Stock 보존, Dead-End 탈락 여부, Local/Global 목표 충돌, 루프/지연 안정성, 6대 함정 커버리지, 레버리지 포인트 수준을 교차 검증할 수 있습니다.
- 다수결이 아닌 **인과적 시스템 동학 근거**로 결론을 종합하고, 하위 스킬(`system-design`, `architecture`, `data-system-designer`, `requirement-clarifier`)로의 handoff 경계를 명시합니다.

---

## Output Format

### A. System Design (`design`) 출력 구조

1. **Paradigm & Global Purpose**: 근본 전제(Paradigm)와 시스템 전체 목표(Global Objective)의 분리 정의
2. **Goal Alignment Matrix (Global vs. Local Objectives)**: 각 에이전트/모듈의 Local Objective, 잠재적 충돌(예: 로컬 엄격성으로 인한 전체 수율 0% 위험), 정렬 메커니즘
3. **Elements, Interconnections & Stock-Flow Diagram**: 핵심 Stock, Inflow, Outflow, Buffer 용량과 보존 법칙, 대상에 필요한 연결 구조(Mermaid/ASCII)
4. **Feedback Loops (`R` / `B`) & Delay Reduction Plan**: 핵심 강화/균형 루프 정의 및 관측·판단·제어 지연(Delay) 축소/완충 장치
5. **Observability, Rejection-as-Information & Adaptive Control**: 시스템 전체 행동 측정 지표, 탈락/실패를 상위 학습 정보(`Information Flow`)로 전환하는 경로, 과잉 통제를 피하는 적응형 제어 루프
6. **Resilience & Self-Organization (Meta-Optimization)**: 충격/분포 이동 흡수 설계 및 시스템의 자기 개선(메타 최적화) 메커니즘
7. **Leverage Points & 6 System Traps Defense Table**: 개입 지점 계층별 설계 근거와 6대 함정 각각의 예방 구조
8. **Execution Mode Summary & Next Handoff**: 실행 모드(독립 서브에이전트 또는 Codex·Claude·Gemini 3중 프론티어 모델 종합 테이블), 미결 결정 사항, 하위 스킬(`system-design` 등) 연결 가이드

### B. System Review / Evaluation (`review`) 출력 구조

1. **Overall Systems Verdict**: `SYSTEM_SOUND` | `STRUCTURAL_TRAP_DETECTED` | `LOOP_OR_DELAY_RISK` | `GOAL_MISALIGNMENT_BLOCKS_YIELD` | `NEEDS_EVIDENCE`
2. **Severity-Ordered Dynamics Findings**:
   - 각 항목에 심각도(`CRITICAL` / `MAJOR` / `MINOR`), 동학 메커니즘(Stock/Flow, Loop, Delay, Goal Misalignment, System Trap), 근거 경로, 창발적 실패 시나리오(예: 모듈별 성공 속 전체 통과 0건), **Leverage Point 처방(레벨 명시: Parameter vs. Buffer/Stock, Feedback/Delays, Information Flow, Structure/Rule, Self-Organization, Goal, Paradigm)**, 검증 관측 신호 포함
3. **Global vs. Local Goal Alignment & Zero-Yield Audit**: 개별 모듈이 올바르게 행동해도 전체 시스템 목표가 무너지는 경계 진단
4. **6 System Traps Scorecard**: `Seeking the Wrong Goal`, `Rule Beating`, `Drift to Low Performance`, `Success to the Successful`, `Shifting the Burden`, `Escalation` 각각의 상태(`CLEAR` / `AT_RISK` / `ACTIVE_TRAP`)와 근거
5. **Observability, Delay & Rejection-Information Audit**: 전체 행동 측정 여부, 지연 위험, 탈락이 단순 종료로 버려지는 구간 진단
6. **Resilience & Self-Organization Evaluation**: 회복탄력성 및 자기조직화(메타 최적화) 수준 평가
7. **Tri-Model Perspective Table (고급 사고 모드 사용 시)**: Codex, Claude, Gemini의 실제 모델 식별자, 핵심 진단, 일치/불일치 지점 및 Root의 채택/기각 근거

---

## Anti-Patterns

- **단순 컴포넌트 나열로 후퇴**: Stock/Flow, 피드백 루프, 지연(Delay), 목표 정렬을 빼고 일반 API/DB 다이어그램(`system-design`)만 그리는 것.
- **Parameter 만능주의**: 구조적 함정(System Trap)이나 정보 단절(Dead-End Rejection)이 원인인데 임계값 숫자나 재시도 횟수(`Parameter`)만 바꾸라고 처방하는 것.
- **로컬 성공의 합 = 전체 성공이라는 착각**: 생성·평가·필터링 각 모듈이 개별 테스트를 통과한다는 이유만으로 전체 파이프라인 수율과 다양성이 확보되었다고 단정하는 것.
- **탈락을 단순 폐기(`exit`)로 설계/방치**: 탈락 사유와 병목 정보가 상위 의사결정/생성 단계로 흐르지 않아 같은 실패를 무한 반복하게 만드는 것.
- **경직된 과잉 통제(Over-Control)**: 복잡한 시스템의 모든 경로를 하드코딩된 규칙으로 묶어 `Rule Beating`과 취성(Brittleness)을 유발하는 것.
- **독립성 또는 3중 모델 실행 위장**: 서브에이전트나 3대 프론티어 모델(`codex`, `claude`, `gemini`)을 실제로 호출하지 않고 호출한 것처럼 꾸미거나, 실패한 모델의 의견을 지어내는 것.
- **승인 없는 구현 착수**: 설계·리뷰 제안 단계에서 사용자 승인 없이 소스 코드, 설정, 테스트를 수정하는 것.
