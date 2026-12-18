# 시스템 지도

이 템플릿에서 작업을 맡기고 결과를 확인하는 흐름이다. 제품을 시작하면 [제품 목표](../VISION.md), 실제 구성 요소, 외부 서비스와 데이터 저장 위치를 여기에 추가한다. 설정이나 책임이 바뀌면 해당 경로도 함께 갱신한다.

## 작업 흐름

```mermaid
flowchart TD
    User[사용자 요청] --> Root[담당 에이전트]
    Rules[프로젝트 계약과 규칙] --> Root
    Root --> Design[요구사항과 설계]
    Design --> Approval{실행 승인}
    Approval -->|승인| Task[작업 배정]
    Task --> Worker[격리된 작업 공간에서 구현]
    Worker --> Tests[오프라인 검사]
    Worker --> Review[독립 검토]
    Tests --> Result[근거 확인과 결과 보고]
    Review --> Result
    Result --> User
```

## 어디를 확인할까

| 확인할 내용 | 시작점 | 확인 방법 |
|---|---|---|
| 작업 범위와 승인 | [공통 지침](../CLAUDE.md)과 [문서 지도](document-map.md) | 사용자 요청과 요구사항의 인수 조건을 대조한다. |
| 역할과 권한 | [Codex 설정](../.codex/config.toml), [Claude 에이전트](../.claude/agents/), [Gemini 안내](../GEMINI.md) | 역할 파일의 도구 권한과 위임 범위를 확인한다. |
| 스킬 선택 | [스킬 안내](skill-routing.md) | 두 호스트의 스킬과 Antigravity 링크를 확인한다. |
| 외부 코드 검토 | [검증 규칙](rules/verification.md), [Agy 검토](../.codex/skills/agy-review/SKILL.md) | Codex는 Claude와 Agy에, Claude는 Codex와 Agy에 같은 후보의 검토를 맡긴다. |
| 구현과 외부 도구 연결 | [프로젝트 모듈](../src/README.md), [agy 로그인 보호 도구](../scripts/agy_login/README.md) | 각 README에서 입력, 출력, 실패 처리와 테스트를 찾는다. |
| 검증 | [검증 규칙](rules/verification.md), [검사 실행기](../scripts/verify) | 실제 실행한 모드, 대상, 종료 상태와 누락한 검사를 기록한다. |
| 이전 시도와 결과 | [메모리 규칙](rules/memory.md), [실험 기록](document-map.md#작업과-실험-기록) | 조회 권한, 자료 출처, 승인 여부와 관측 시점을 확인한다. |

## 외부 연결

외부 모델 자문과 Agent Memory는 설치 및 접근 권한을 별도로 확인한다. 비밀 값, 사용자 대화 원본, 로컬 실행 상태는 템플릿에 넣지 않는다. 외부 서비스를 사용할 수 없으면 어떤 검토나 조회를 하지 못했는지 보고한다.
