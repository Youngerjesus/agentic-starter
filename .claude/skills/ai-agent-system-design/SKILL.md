---
name: ai-agent-system-design
description: "AI 에이전트 시스템 전체를 설계하거나 검토한다. 목표·역할·권한·정보·맥락·기억·상태·피드백·관측·복구·평가·비용·운영·메타 개선을 함께 다룬다. 생산·선별 하네스뿐 아니라 대화형 서비스, 업무 도우미, 연구·자동화 시스템에도 사용한다. 일반 복합 시스템의 동학·Meadows 8관점·조건부 독립 검토·명시적 3모델 고급 사고도 통합한다. 서비스 blueprint는 system-design, ADR은 architecture, 기억 실행은 agent-memory로 연결한다."
---

# AI 에이전트 시스템 설계

에이전트 하나의 프롬프트보다 전체 시스템의 결과와 연결을 설계하는 진입점이다. `design`은 설계 제안, `review`는 근거에 따른 결함·대안·검증 제안이다. 현재 모델과 자체 에이전트가 읽기 전용 분석을 맡고 Neon이 병렬로 의견을 낸다. 별도 다중 모델 조합은 명시 요청 때 `multi-model-consultation`을 쓴다. 독립 검토를 실제 수행하지 않았다면 자기검토라고 밝힌다.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. Launch `system-analysis` alongside native system analysis once the goal and constraints are known. Launch `system-review` with any independent systems reviewer when a candidate needs that review. Count agy from an explicit tri-model consultation once for the stage it covers.

## 범위와 권한

- 직접 출처, 승인된 요구사항·`User Intent.md`·제품 계약을 먼저 읽는다. 가정과 확인 사실을 나누고 계약 충돌을 보고한다.
- 설계·검토는 구현, 배포, 운영 실행, 유료 호출, DB 쓰기를 승인하지 않는다. 문서 저장도 요청되거나 허용된 범위에서만 한다. 실행은 기존 승인 범위를 확인하고 별도 실행 절차로 넘긴다.
- 역할은 책임 경계다. 역할마다 에이전트·프로세스를 만들거나 특정 단계 수를 강제하지 않는다. 단일 에이전트와 코드·도구만으로 충분하면 그 구조를 택한다.
- 전체 에이전트 설계는 여기서 통합한다. 동학만 깊이 볼 때도 이 패키지의 [심화 workflow](references/systems-thinking-workflow.md), API·용량·인프라 blueprint는 [system-design](../system-design/SKILL.md), 특정 선택·ADR은 [architecture](../architecture/SKILL.md), 데이터 정합성은 `data-system-designer`/`data-system-reviewer`로 연결한다. 제품 문제·범위 미정은 `problem-solution-fit`/`requirement-clarifier`로 넘긴다.

Codex에서 역할 간 상태 소유권·도구 API·모듈 의존성 같은 중요한 구조를 설계하거나 검토할 때는 구현 전에 Root가 직접 `Architecture Agent`(`architecture-agent`)에 판단할 문제와 근거 경로를 보내 읽기 전용 자문을 받는다. 같은 결정과 근거에는 기존 자문을 활용한다. 동학 분석·Neon·독립 검토는 각 절차를 유지한다. 호스트 전용이면 외부 호출을 생략한다. 단독 작업 지시가 있거나 역할을 쓸 수 없으면 Root가 직접 분석하고 자문을 생략한 이유를 밝힌다.

## 조건별 읽기

먼저 [저장소 설계 원칙](references/agent-system-principles.md), [통합 기준](references/framework.md)과 [출처·적용 우선순위](references/sources-and-policy.md)를 읽는다. 설계 예시는 필요한 항목만 읽는다.

| 조건 | 추가 자료 |
|---|---|
| 후보 탐색·평가·선별·조합이 실제 목적 | [후보 탐색과 평가](references/ai-agent-treasure-hunter-system-design.md), [반복 탐색 운영](references/treasure-harness-builder-proposal.md) |
| 실제 실행·0결과·조용한 실패·복구 검증 | [실행 결과 확인](references/observability-driven-verification-oac.md) · 실행 계약 작성은 기존 `requirement-clarifier`의 OAC 절차 |
| 감시·자동 조절·영구 개선·RSI | [에이전트 개선 평가](references/meta-agent-and-rsi.md) |
| 실제 운영 결과를 다음 의사결정에 반영하고 반복 업무를 개선 | [Operation Loop](references/operation-loop.md) |
| 에이전트가 읽고 쓰는 환경(기록·도구·문서·모듈 README·검증·기억) 설계 | [에이전트 지향 환경 설계](references/agent-oriented-environment-design.md) §3–5·10, 검증 환경은 §7 보충(결과 요약·빠른 피드백) |
| 피드백·지연·저량·시스템 함정 집중 분석 | [Meadows framework](references/meadows-framework.md); 전체 구조를 생산 퍼널로 바꾸지 않는다 |
| 과거 경험 검색·결정·실험·지식 재사용 | [agent-memory](../agent-memory/SKILL.md)의 Commands, Planned retrieval, Decision records, Experiment records, lifecycle·승인 절 |

[파일 목록과 체크섬](references/source-manifest.json)으로 설계 예시의 변경을 확인할 수 있다.

## 동학 심화와 도구

AI 외의 일반 복합 시스템에서도 피드백·저량/유량·지연·목표 정렬·여섯 함정·회복탄력성·자기조직화·개입 지점을 분석한다. [Meadows 8관점](references/meadows-framework.md), [심화 workflow와 설계/리뷰 출력](references/systems-thinking-workflow.md)을 적용한다. 단순 선형 연결도 목적에 충분하면 적절하다. 연결 복잡도나 에이전트 수를 품질로 보지 않는다.

- 독립 분석 요청 또는 복합·비가역 설계의 별도 감사가 필요하고 허용될 때 기존 `thinking-in-systems-architect` / `thinking-in-systems-reviewer` 역할을 선택한다. 설계 후 독립 리뷰를 붙이는 `design-and-review`도 지원한다. 실제 실행 없이는 독립 검토로 보고하지 않는다.
- 명시적 고급 사고/3모델 요청은 [Codex·Claude·Gemini runbook](references/tri-model-consultation.md)과 [multi-model-consultation](../multi-model-consultation/SKILL.md)을 따른다. 기본 Neon 병렬 자문에는 적용하지 않는다.
- [systems_audit.py](scripts/systems_audit.py)의 `audit <model.json>`은 보존·병목·루프/지연·함정 모델을, `tri-preflight <participants.json>`과 `verify-tri-run <manifest.json>`은 3모델 준비와 실제 캡처 완료·정체성을 검사한다. 구조 검사 결과는 의미 품질이나 현재 모델 실행의 대체 증거가 아니다.

## Workflow

1. **목적과 경계.** 사용자의 최종 결과, 전체 목표와 로컬 목표, 필수 조건·품질·진단 지표, 비목표, 권한과 예산을 정리한다. 생산·선별인지부터 판단하고 대화형·업무형이면 해당 요청·행동 흐름으로 설계한다. 더 단순한 기존 방식과 비교한다.
2. **책임과 정보.** 각 행동을 코드·모델·사람·혼합으로 나누고 이유를 적는다. 형식·상한·권한은 코드, 의미·관련성·중요도는 모델/사람이 판단한다. 입출력·도구·신뢰 경계·문맥 구성·근거 전달·저장과 검색·통합 책임을 연결한다. [설계 원칙의 목적별 역할 구성과 설계 승인](references/agent-system-principles.md#목적별-역할-구성과-설계-승인)에 따라 Orchestrator·Observer·Meta·Improve·Worker·Reviewer 책임을 목적별로 합치거나 생략하고, ADAS 후보 탐색은 가치와 비용에 따라 선택한다. 문자열 겹침으로 의미를 판정하지 않는다.
3. **상태와 동학.** 실제 정상 경로와 주요 실패·재진입 경로를 그린다. 저량·유입·유출·대기·피드백·관측/판단/작동 지연, 병목과 자원 쏠림을 확인한다. 입력이 처리·대기·거절·완료 중 어디에 있는지 설명할 수 있게 한다.
4. **관측에서 복구까지.** 실패 원인 가설마다 관측 신호→감지 책임→허용 행동→복구/종료→재관측을 연결한다. 살아 있는 프로세스·로그 존재와 실제 결과를 구분한다. 0결과는 실제 입력·처리 경로·분모·거절 이유를 확인해 정상 무결과, 목표 미달, 미실행, 관측 부족을 구분한다.
5. **평가·비용·종료.** 결과를 보기 전에 수락 기준·독립 판정·비교 입력·금지 결과·한도를 정의한다. 추가 행동의 정보가치·기회비용을 보고 재시도/시간/비용 한도, 안전 종료·보류·사람 인계를 정한다. 필수 검증 불가 시 통과시키지 않는다. 사례 수치나 통과율을 보편 기준으로 복사하지 않는다.
6. **운영과 기억.** 시작·중단·재개·권한·버전·관측·알림·복구·인계를 정한다. 작업/운영 저장소와 재사용 기억을 분리한다. 재사용 기억은 기존 agent-memory의 조회·근거·상태·승인·결정·실험 경로를 사용하며 별도 메모리 DB나 GBrain 동기화 파이프라인을 신설하지 않는다. 미설치·미등록·사용 금지 시 그 한계를 보고하고 설계를 계속하되 임의 설치·등록·DB 쓰기는 하지 않는다.
7. **개선과 검토.** 실행·평가·메타·거버넌스 책임, 감시/현재 운영 조절/다음 실행에 남는 개선을 구분한다. 원인 가설→제한 실험→독립 비교→채택/기각/판정 불가→롤백을 설계한다. 개선기 변경과 평가·권한 변경 경계를 분리한다. 개선 산출물, 개선기 향상, RSI·가속은 각각 필요한 비교로만 주장한다.
8. **종합과 답변 완성.** 아래 출력 순서로 `design` 제안 또는 `review` 지적을 작성한다. 주요 실패마다 관측→감지·진단 담당과 현재 실행 조절 담당·권한→허용 개입/보류·결정 인계→복구 후 원래 결과 확인을 완성한 뒤 개선 주장을 다룬다. 자동/메타 시스템의 책임과 세 기능을 실제 대상에 대응한다. 빠진 연결은 채우되 입력에 없는 주체·권한은 제안/미정으로 남긴다. 독립 하위 결과의 일치·충돌·조건 차이와 여섯 시스템 함정도 최종 전체에서 확인한다.

## 출력

작업 크기에 맞춰 아래 순서로 쓴다. 무관한 항목은 이유와 함께 생략한다. `review`는 각 지적에 근거 위치·실패 시나리오·전체 목표 영향을, `design`은 최소 구조와 정상 흐름을 연결한다.

1. **판정과 경계.** 목표·비목표·제약·출처, 사실/가정/미확인 사항, 핵심 결론을 밝힌다.
2. **관측과 복구 대응.** 중요한 실패마다 아래 표를 채운다. 관측 자체의 지연·오류·감시자 고장도 다룬다. 두 담당은 같은 주체일 수 있지만, 조사 책임만으로 중단·재개·복구 권한을 대신하지 않는다. 기존 승인 범위에서는 허용 개입을 연결하고, 권한이 미정이면 가능한 진단, 보류할 변경·재개, 결정을 요청할 책임을 해당 실패에 명시한다. 주체·권한을 추정하지 말고 미정 또는 제안으로 표시한다. 복구 확인은 살아 있음이 아니라 사용자가 원한 결과까지 이어진다.

   | 실패/원인 가설 | 실제 관측·분모·기대값 | 감지·진단 담당 | 현재 실행 조절 담당·확정된 권한 | 허용 진단·개입/보류·결정 인계 | 복구 후 원래 결과 확인 |
   |---|---|---|---|---|---|

3. **책임과 운영 구조.** 역할·권한·입출력·문맥/기억·상태 경계를 설명한다. 자동/메타 시스템은 실행 결과를 만드는 책임, 결과를 판정하는 평가 책임, 변경을 제안·시험하는 메타 책임, 목표·평가·권한과 채택을 결정하는 거버넌스 책임을 실제 대상에 대응한다. 감시는 출력 2의 감지·진단 담당과 신호로, 현재 운영 조절은 실행 조절 담당의 확정 권한과 허용 개입·보류·결정 인계로 연결한다. 지속 개선은 누가 무엇을 바꿔 어떤 독립 비교와 기존 승인 범위 또는 필요한 결정으로 다음 실행에 남기는지 적는다. 책임 분리는 고정된 에이전트 수를 뜻하지 않는다.
4. **평가와 개선 증거.** 수락 기준·독립 판정·버전/기준선·비용/종료·운영 인계를 제시한다. 메타 개선이면 원인 가설·제한 실험·채택/기각/판정 불가·롤백을 연결하고 산출물 향상, 개선기 향상, RSI·가속의 증거를 구분한다.
5. **대안과 인계.** 추천 근거·트레이드오프·부작용·남은 결정·다음 검증을 적는다. 실제 관측, 제안된 실험, 미실행을 구분한다.

## Anti-Patterns

- 모든 시스템을 생성→평가→선별 생산 하네스로 만들기, 역할·단계·모델 수 늘리기를 품질로 보기.
- 문서 예시을 현재의 성공 증거로 승격하기.
- 0결과를 무조건 실패/성공으로 처리하거나 누락·미실행을 정상 종료로 숨기기.
- 지표·평가 기준을 낮춰 성과를 만들기, 평가자 수·합의·문구 존재로 의미를 증명하기.
- 재시도로 구조적 원인을 덮기, 감시를 개선·RSI로 부르기, 개선자가 자기 채택까지 독점하기.
- 기록량을 학습으로 보기, 기존 agent-memory를 우회해 병렬 기억·GBrain 경로 만들기.
