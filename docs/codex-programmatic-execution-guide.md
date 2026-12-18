# Codex 프로그래밍 실행 운영 가이드

> 상태: 초안
>
> 대상: Codex CLI, Codex SDK, Codex App Server, GitHub Actions, MCP/Agents SDK를 이용해 Codex 실행을 자동화하는 개발자와 운영자
>
> 공식 문서 확인일: 2026-08-03

## 1. 목적

이 문서는 OpenAI Codex 실행을 코드와 자동화 환경에서 제어할 때 필요한 공통 운영 지식을 정리한다. 명령어 사용법만 나열하지 않고 다음 질문에 일관되게 답하는 것을 목표로 한다.

- 어떤 실행 인터페이스를 선택해야 하는가?
- 실행의 시작, 진행, 완료, 실패를 어떻게 판별하는가?
- 승인을 기다리는 상태와 실제로 진척이 멈춘 상태를 어떻게 구분하는가?
- 실행을 언제 중단하고, 재개하고, 재시도해야 하는가?
- 로그, 결과, 변경사항을 어떤 형태로 남겨야 하는가?
- 자동화가 과도한 권한이나 비밀정보를 노출하지 않게 하려면 무엇을 지켜야 하는가?

이 문서는 세 종류의 내용을 구분한다.

- **`[OFFICIAL]` 공식 계약**: OpenAI 공식 문서가 명시하는 명령, 상태, 이벤트 및 보안 동작
- **`[OBSERVED]` 관찰된 패턴**: 이전 Codex scheduler 구현에서 실제 사용된 실행 격리, resume 및 복구 패턴
- **`[POLICY]` 내부 운영 정책**: 공식 신호와 관찰된 패턴을 바탕으로 이 문서가 제안하는 timeout, STALL 판정, 재시도 및 관측성 규칙

하나의 절에 공식 사실과 내부 정책이 함께 있으면 `[OFFICIAL+POLICY]`를 사용하고 문단 안에서 두 출처를 다시 분리한다.

공식 계약은 구현이 따라야 할 외부 경계다. 관찰된 패턴은 설계 참고 자료이며 Codex의 공식 동작으로 간주하지 않는다. 내부 운영 정책은 구현 전에 환경별 값과 위험 허용 범위를 정하고 테스트로 고정해야 한다.

`STALL`, `STALL_SUSPECTED`, `RETRYING` 등은 현재 Codex의 공식 상태명이 아니다. 이 문서가 자동화 제어를 위해 정의하는 파생 상태다.

## 2. `[OFFICIAL]` 공식 문서 지도

| 주제 | 공식 문서 |
| --- | --- |
| 셸 스크립트 및 CI 실행 | [Non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode) |
| CLI 명령과 플래그 | [Developer commands](https://learn.chatgpt.com/docs/developer-commands) |
| TypeScript 및 Python 제어 | [Codex SDK](https://learn.chatgpt.com/docs/codex-sdk) |
| JSON-RPC, thread, turn, event 제어 | [Codex App Server](https://learn.chatgpt.com/docs/app-server) |
| GitHub Actions | [Codex GitHub Action](https://learn.chatgpt.com/docs/github-action) |
| Agents SDK에서 Codex 호출 | [Use Codex with the Agents SDK](https://learn.chatgpt.com/docs/mcp-server) |
| `config.toml` 및 `requirements.toml` | [Configuration Reference](https://learn.chatgpt.com/docs/config-file/config-reference) |
| 파일시스템 및 네트워크 격리 | [Sandbox](https://learn.chatgpt.com/docs/sandboxing) |
| 승인과 보안 경계 | [Agent approvals & security](https://learn.chatgpt.com/docs/agent-approvals-security) |
| 인증 | [Authentication](https://learn.chatgpt.com/docs/auth) |
| 저장소별 지침 | [Custom instructions with AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md) |
| lifecycle 강제 정책 | [Hooks](https://learn.chatgpt.com/docs/hooks) |
| 멈춘 UI와 터미널의 수동 복구 | [Troubleshooting](https://learn.chatgpt.com/docs/reference/troubleshooting) |

공식 문서는 최신 동작의 기준이다. 이 문서와 공식 문서가 충돌하면 공식 문서를 우선하고, 이 문서의 검증일과 예제를 갱신한다.

## 3. `[POLICY]` 인터페이스 선택

### 3.1 선택표

| 실행 상황 | 기본 선택 | 선택 이유 |
| --- | --- | --- |
| 셸 스크립트, cron, 단발성 CI | `codex exec` | 프로세스 실행과 파이프가 단순하고 JSONL 출력을 지원한다. |
| 서버 애플리케이션에서 coding thread 제어 | Codex SDK | thread 시작, 연속 turn 실행 및 과거 thread 재개를 추상화한다. |
| 자체 UI, 승인 처리, 실시간 이벤트 및 정밀한 취소 | App Server | thread, turn, item과 JSON-RPC 이벤트를 직접 제어할 수 있다. |
| GitHub Actions | `openai/codex-action` | CLI 설치와 API 키 노출 완화를 위한 실행 구조를 제공한다. |
| 더 넓은 에이전트 워크플로의 coding 전문 에이전트 | Codex MCP Server + Agents SDK | Codex를 MCP 도구로 호출하고 handoff와 trace를 상위 계층에서 관리한다. |

### 3.2 선택 원칙

가장 작은 인터페이스부터 선택한다.

1. 한 번 실행하고 결과를 받으면 충분하면 `codex exec`를 사용한다.
2. 여러 turn을 코드에서 이어가야 하면 Codex SDK를 사용한다.
3. 승인 요청, 세부 이벤트, interrupt, 자체 thread UI가 필요할 때 App Server를 사용한다.
4. App Server 프로토콜을 직접 관리할 이유가 없다면 SDK보다 먼저 선택하지 않는다.

## 4. 공통 실행 모델

App Server의 구조를 모든 자동화의 공통 개념 모델로 사용한다.

```text
Thread
└── Turn
    └── Item
```

- **Thread**: 사용자와 Codex 사이의 지속되는 대화 단위
- **Turn**: 하나의 사용자 요청과 그 요청을 수행하는 작업 단위
- **Item**: 메시지, command 실행, 파일 변경, MCP 호출 등 turn 내부의 작업 또는 결과 단위

### 4.1 `[OFFICIAL]` 공식 상태

App Server가 반환하는 thread runtime 상태에는 다음이 포함된다.

- `notLoaded`
- `idle`
- `systemError`
- `active`와 `activeFlags`

활성 thread가 승인을 기다릴 때 다음과 같은 구조화된 상태를 받을 수 있다.

```json
{
  "type": "active",
  "activeFlags": ["waitingOnApproval"]
}
```

Turn은 시작할 때 `inProgress`이며, `turn/completed`가 전달하는 최종 상태는 다음 중 하나다.

- `completed`
- `interrupted`
- `failed`

### 4.2 `[POLICY]` 내부 파생 상태

자동화 supervisor는 공식 상태와 이벤트를 바탕으로 다음 상태를 별도로 관리할 수 있다.

```text
STARTING
RUNNING
BLOCKED_ON_APPROVAL
BLOCKED_ON_USER_INPUT
STALL_SUSPECTED
STALL_CONFIRMED
INTERRUPTING
INTERRUPTED
RETRYING
COMPLETED
FAILED
FAILED_STALLED
```

파생 상태를 Codex가 보낸 공식 상태처럼 저장하거나 보고하지 않는다. 로그와 보고서에는 `source: codex` 또는 `source: supervisor`처럼 출처를 함께 기록한다.

인터페이스별 신호는 파생 상태를 계산하기 전에 공통 supervisor 상태로 정규화한다.

| 인터페이스 신호 | 내부 해석 |
| --- | --- |
| App Server turn `inProgress` | `RUNNING` |
| `codex exec`의 `turn.started` 이후 terminal event 또는 process exit 전 | `RUNNING` |
| `waitingOnApproval` 또는 미응답 approval request | `BLOCKED_ON_APPROVAL` |
| 사용자 입력, permission request, MCP elicitation 등 미응답 server request | typed `BLOCKED_*` 상태 |
| Codex terminal event | 해당 terminal 상태로 전환 |
| process exit 또는 transport EOF인데 terminal event가 없음 | supervisor가 원인별 `FAILED` 상태 생성 |

Blocked 상태 판정은 `waitingOnApproval` 하나에만 의존하지 않는다. Supervisor가 응답해야 하는 모든 typed server request를 추적해 `is_blocked`와 `blocked_reason`을 계산한다.

## 5. `[POLICY]` 입력 계약

모든 자동 실행은 가능한 한 다음 입력을 명시적으로 결정한다.

| 입력 | 설명 |
| --- | --- |
| `prompt` | 수행할 결과와 제약을 설명한다. |
| `cwd` | Codex가 작업할 기준 디렉터리다. |
| `model` 및 effort | 기본값을 쓸지 실행별로 고정할지 결정한다. |
| sandbox | `read-only`, `workspace-write`, `danger-full-access` 중 필요한 최소 범위를 선택한다. |
| approval policy | 사용자 또는 자동 reviewer가 승인할 범위를 결정한다. |
| output schema | 후속 프로그램이 소비할 최종 결과 구조를 정의한다. |
| thread ID | 새 thread인지 기존 thread 재개인지 결정한다. |
| config/rules | 사용자 및 프로젝트 설정을 적용할지 결정한다. |

### 5.1 프롬프트 기본 형식

자동화 프롬프트는 다음 항목을 포함하는 것이 좋다.

```text
Outcome:
Constraints:
Verification:
Definition of done:
Allowed side effects:
Output contract:
```

파일 수정 작업에는 수정 가능한 범위, 실행할 검증 명령, 변경해서는 안 되는 대상을 추가한다. 외부 상태를 변경하는 작업에는 재시도 시 중복 실행을 방지할 식별자와 확인 절차를 추가한다.

### 5.2 설정 우선순위 기록

실행 기록에는 CLI 인자, 선택한 profile, 프로젝트 `.codex/config.toml`, 사용자 설정 적용 여부를 남긴다. 재현 가능한 격리 실행이 필요하면 공식 문서에 따라 `--ignore-user-config` 또는 `--ignore-rules` 사용을 검토한다.

## 6. 출력 및 이벤트 계약

### 6.1 `[OFFICIAL]` `codex exec`

일반 실행에서 Codex는 진행 상황을 `stderr`로 내보내고 최종 agent 메시지를 `stdout`으로 출력한다. 자동화가 전체 실행 상태를 소비해야 하면 `--json`을 사용한다.

```bash
codex exec --json "<task>"
```

`--json`을 사용하면 `stdout`은 JSONL 이벤트 스트림이 된다. 공식 문서가 설명하는 주요 이벤트에는 다음이 포함된다.

- `thread.started`
- `turn.started`
- `turn.completed`
- `turn.failed`
- `item.*`
- `error`

`[POLICY]` `--json` supervisor는 모든 실패 경로에서 terminal event가 반드시 출력된다고 가정하지 않는다. 초기화, config, auth, schema 오류 또는 process crash를 처리할 수 있도록 process exit와 transport EOF를 독립 신호로 관찰한다.

최종 결과가 구조화되어야 하면 JSON Schema를 전달한다.

```bash
codex exec "<task>" \
  --output-schema ./schema.json \
  --output-last-message ./result.json
```

`[POLICY]` 자동화는 사람이 읽는 최종 문장의 부분 문자열을 성공 판정에 사용하지 않는다. terminal event, process exit 또는 EOF, schema validation 결과처럼 구조화된 근거를 사용한다. Terminal event가 없는 종료는 성공으로 추론하지 않고 실행 단계와 exit status에 따라 별도 실패 원인으로 분류한다.

### 6.2 `[OFFICIAL]` App Server

App Server client는 연결 후 `initialize` 요청과 `initialized` notification을 완료한 뒤 thread와 turn을 시작한다. Turn이 진행되는 동안 transport stream을 계속 읽는다.

주요 관측 이벤트는 다음과 같다.

- `thread/status/changed`
- `turn/started`
- `turn/completed`
- `item/started`
- `item/completed`
- `turn/plan/updated`
- `turn/diff/updated`
- `warning`
- `error`

`[POLICY]` `turn/completed`는 성공뿐 아니라 `interrupted`와 `failed`도 전달하므로 event 이름만으로 성공으로 처리하지 않고 `turn.status`를 확인한다.

## 7. `[POLICY]` 진행 상태 측정

내부 supervisor는 서로 다른 의미의 시간을 하나의 `last_seen_at`으로 합치지 않는다.

| 시계 | 갱신 조건 | 용도 |
| --- | --- | --- |
| `started_at` | turn 시작 | 전체 실행 제한 계산 |
| `last_activity_at` | 유효한 구조화 이벤트 수신 | transport 또는 process 생존 판단 |
| `last_progress_at` | 산출물이나 단계 상태가 실제로 전진 | 진척 정체 판단 |
| `blocked_since` | 승인 또는 사용자 입력 대기 시작 | 외부 응답 timeout 계산 |
| `blocked_reason` | typed server request 또는 승인 대기 이유 | stall과 외부 입력 대기 구분 |
| `item_started_at` | command 또는 tool item 시작 | item별 timeout 계산 |
| `stall_suspected_at` | 처음 `STALL_SUSPECTED`로 전이 | grace period 계산 |

### 7.1 Activity와 progress 구분

다음은 activity로 취급할 수 있다.

- 유효한 `item/*` 이벤트
- token usage 갱신
- warning
- 승인이나 사용자 입력 요청

다음은 progress로 취급할 수 있다.

- item 완료
- 새로운 파일 diff
- plan step의 상태 전진
- 검증 command의 종료
- 최종 응답의 증분 또는 terminal event

같은 상태를 반복해서 보고하는 이벤트는 activity일 수 있지만 progress로 계산하지 않는다. 의미 판단은 이벤트의 typed field와 이전 structured state의 비교로 수행한다.

## 8. STALL 판정 정책

`[OFFICIAL]` OpenAI 공식 문서는 `STALL`이라는 terminal 또는 runtime 상태를 정의하지 않는다. 공식 Troubleshooting 문서는 멈춘 것처럼 보이는 chat에서 승인 대기를 확인하고, 기본 command로 환경을 점검하고, 더 작은 prompt로 새 chat을 시작하는 수동 복구를 안내한다.

`[POLICY]` 자동화에서는 다음 내부 계약을 사용한다.

### 8.1 `[POLICY]` `STALL_SUSPECTED`

다음 조건이 모두 참일 때 진척 정체가 의심된다고 판정한다.

```text
supervisor_status == RUNNING
AND terminal event가 없음
AND process exit 또는 transport EOF가 없음
AND is_blocked == false
AND progress inactivity가 workload별 soft timeout을 초과함
```

최초 전이 시 `stall_suspected_at`을 한 번만 기록한다. 이후 의미 있는 progress가 발생하면 `RUNNING`으로 복귀하고 `stall_suspected_at`을 지운다. Blocked 상태로 전이하면 stall clock을 정지하고 blocked timeout을 별도로 적용한다. Blocked 상태가 해제되면 blocked 기간을 progress inactivity에서 제외하도록 progress deadline 기준을 현재 시각으로 재설정한다.

### 8.2 `[POLICY]` `STALL_CONFIRMED`

다음 조건이 모두 참일 때 내부적으로 stall이 확인됐다고 판정한다.

```text
STALL_SUSPECTED 상태임
AND now - stall_suspected_at이 grace period를 초과함
AND grace period 동안 progress가 복구되지 않음
AND 실행 중인 장시간 command/tool의 정상 동작으로 설명되지 않음
AND is_blocked == false
```

### 8.3 `[POLICY]` 금지되는 판정 방식

다음 신호 하나만으로 stall을 확정하지 않는다.

- 일정 시간 stdout 문자열이 출력되지 않음
- 프로세스가 CPU를 적게 사용함
- plan 문구가 바뀌지 않음
- 특정 오류 문자열이 로그에 포함됨
- 예상보다 실행 시간이 길어짐

빌드, 테스트, 다운로드, MCP tool 호출은 정상적으로 오랫동안 출력이 없을 수 있다. 실행 중 item 종류와 item별 deadline을 함께 확인한다.

## 9. `[POLICY]` Timeout 설계

Timeout은 다음과 같이 분리한다.

| Timeout | 적용 대상 | 만료 시 기본 조치 |
| --- | --- | --- |
| startup timeout | Codex process, App Server, MCP 초기화 | 시작 실패로 종료 또는 제한 재시도 |
| activity timeout | 모든 구조화 이벤트 | transport와 process 상태 점검 |
| progress timeout | 의미 있는 진척 | `STALL_SUSPECTED` 전환 |
| item timeout | command, MCP tool 등 개별 item | item 성격에 따라 대기, 취소 또는 turn 중단 |
| approval timeout | 승인 요청 | 알림, 자동 resolution 또는 중단 |
| absolute timeout | 전체 turn | interrupt 후 실패 처리 |

구체적인 시간은 저장소 규모, test runtime, 네트워크 의존성 및 실행 환경에 따라 설정한다. 모든 작업에 하나의 고정 timeout을 적용하지 않는다.

## 10. 중단 및 복구

### 10.1 `[OFFICIAL]` App Server 중단

진행 중 turn은 `turn/interrupt`로 중단할 수 있다.

```json
{
  "method": "turn/interrupt",
  "id": 31,
  "params": {
    "threadId": "thr_123",
    "turnId": "turn_456"
  }
}
```

성공하면 turn은 `interrupted` 상태로 끝난다.

`[POLICY]` 중단 요청 응답만 받고 처리를 끝내지 말고 bounded interrupt deadline 안에서 `turn/completed`의 terminal 상태까지 관찰한다. Deadline 전에 다른 terminal 상태가 도착하면 실제 상태를 우선한다. Deadline이 지나거나 transport가 닫히면 Codex terminal 상태를 억지로 만들지 않고 `codex_terminal_status: null`과 supervisor 종료 원인을 기록한 뒤 process containment 정리로 전환한다.

### 10.2 `[POLICY]` 복구 순서

1. `waitingOnApproval` 및 미응답 server request를 확인한다.
2. 마지막 activity, progress, 실행 중 item을 snapshot으로 남긴다.
3. 작업 종류별 grace period를 적용한다.
4. 복구되지 않으면 App Server turn을 interrupt하거나 CLI child process에 scoped cancellation을 요청한다.
5. bounded deadline 안에서 terminal event를 기다리되 process exit와 transport EOF도 함께 관찰한다.
6. terminal event 없이 process가 종료되면 buffered output을 drain하고 원인별 supervisor 실패로 분류한다.
7. git diff, 생성 artifact, redacted 로그 및 thread ID를 보존한다.
8. idempotency와 현재 작업 상태를 검사한다.
9. 기존 conversation에 recovery turn을 추가할지 새 thread로 재시작할지 결정한다.
10. 재시도 한도를 넘으면 `FAILED_STALLED`로 종료한다.

### 10.3 `[POLICY]` 재개와 새 실행 선택

`[OFFICIAL]` `thread/resume`은 저장된 thread를 다시 열어 이후 `turn/start`가 새 turn을 append할 수 있게 한다. 중단된 동일 turn의 실행 지점부터 계속하는 checkpoint-resume 기능은 아니다.

| 상황 | 기본 선택 |
| --- | --- |
| 이전 맥락이 유효하고 partial state가 일관됨 | 외부 상태와 diff를 reconcile한 뒤 기존 conversation에 새 recovery turn 추가 |
| prompt 범위가 너무 크거나 맥락이 오염됨 | 더 작은 prompt로 새 thread 시작 |
| 일부 파일 변경이 유효함 | diff 검증 후 checkpoint에서 계속 진행 |
| 외부 write의 성공 여부가 불명확함 | 자동 재시도 중단 후 외부 상태 조회 |
| thread가 `systemError`이고 반복 재현됨 | 새 실행보다 진단과 escalation 우선 |

### 10.4 `[POLICY]` 복구 사다리

복구는 비용과 중복 부작용이 가장 작은 단계부터 진행한다.

```text
L0  기존 output, final message 및 event stream에서 결과만 복구
 ↓
L1  같은 thread/session을 연 뒤 새 recovery turn 시작
 ↓ 실패 또는 resume 대상 손상
L2  실패한 session을 현재 phase의 resume 후보에서 제외
 ↓
L3  보존된 worktree와 artifact를 검사한 뒤 같은 phase를 fresh restart 1회
 ↓ 다시 실패
L4  FAILED_STALLED 또는 인간 개입 상태로 종료
```

각 단계는 실행 전에 다음 조건을 확인한다.

- 이전 시도의 파일 변경과 외부 side effect가 식별되었는가?
- 같은 논리 작업을 다시 실행해도 안전하거나 idempotency가 보장되는가?
- 이전 turn이 terminal 상태이거나 supervisor가 process 종료를 확인했는가?
- recovery turn을 추가할 thread ID와 해당 실행 상태가 함께 보존되어 있는가?
- 복구 단계와 시도 횟수가 durable state에 기록되는가?

Recovery turn은 대화 맥락을 재사용하지만 부분 command나 외부 side effect의 실행 위치를 재개한다고 가정하지 않는다. Fresh restart는 기존 대화 맥락도 버리므로 마지막으로 검증된 checkpoint, 현재 diff, 남은 목표 및 이전 실패 이유를 새 입력에 명시해야 한다.

## 11. `[POLICY]` 재시도 정책

### 11.1 `[POLICY]` 재시도 가능한 사례

- 명시적인 일시적 네트워크 오류
- App Server WebSocket ingress의 overload 오류
- 부작용이 없는 조회 및 분석 작업
- 실행 전 또는 상태 변경 전 실패한 작업

`[OFFICIAL]` App Server WebSocket ingress queue가 가득 찬 경우 JSON-RPC 오류 `-32001`과 `Server overloaded; retry later.` 메시지를 반환하며, 지수적으로 증가하는 지연과 jitter를 적용한 재시도를 안내한다. 이 규칙은 WebSocket transport에 한정되며, 해당 transport는 현재 experimental이고 production workload에 지원되지 않는다. Production 자동화에서는 지원되는 SDK 또는 stdio transport를 우선 검토한다.

### 11.2 `[POLICY]` 자동 재시도를 제한하는 사례

- 파일 변경이 일부 적용됐는지 불명확함
- 배포, 메시지 전송, 이슈 생성 등 외부 write
- 결제 또는 삭제처럼 중복 실행 비용이 큰 작업
- 승인 거절
- schema 또는 configuration 오류
- 동일 원인으로 반복되는 stall

재시도는 논리적 작업 ID와 attempt 번호를 가진다. 외부 서비스가 idempotency key를 지원하면 key를 attempt가 아니라 동일한 논리적 외부 operation ID에 귀속하고, recovery turn, retry 및 fresh restart 전체에서 같은 key를 재사용한다.

## 12. `[POLICY]` 실패 분류

Supervisor는 최소한 다음 오류 분류를 제공한다.

| 내부 코드 | 의미 | 자동 재시도 기본값 |
| --- | --- | --- |
| `CODEX_STARTUP_FAILED` | process 또는 server 시작 실패 | 제한적으로 허용 |
| `CODEX_AUTH_FAILED` | 인증 실패 | 금지 |
| `CODEX_CONFIGURATION_FAILED` | config 또는 schema 오류 | 금지 |
| `CODEX_PROCESS_EXITED_NO_TERMINAL` | terminal event 없이 process 종료 | 실행 단계와 exit status에 따라 결정 |
| `CODEX_TRANSPORT_CLOSED` | terminal event 전에 transport EOF 또는 연결 종료 | process 상태 확인 후 결정 |
| `CODEX_INTERRUPT_TIMEOUT` | interrupt 후 bounded deadline 내 종료 미확인 | containment 정리 후 금지 |
| `CODEX_ABSOLUTE_TIMEOUT` | 전체 turn deadline 초과 | side effect 검증 후 제한적으로 허용 |
| `CODEX_APPROVAL_TIMEOUT` | 승인 응답 시간 초과 | 금지 또는 정책 기반 resolution |
| `CODEX_TOOL_TIMEOUT` | 개별 tool deadline 초과 | tool 성격에 따라 결정 |
| `CODEX_STALL_CONFIRMED` | 내부 stall 조건 충족 | checkpoint 검증 후 제한적으로 허용 |
| `CODEX_TURN_FAILED` | Codex가 failed terminal 상태 반환 | 오류 유형에 따라 결정 |
| `CODEX_INTERRUPTED` | turn이 interrupted로 종료 | 명시적 재개 요청이 있을 때만 허용 |
| `CODEX_OUTPUT_INVALID` | output schema 검증 실패 | prompt 또는 schema 수정 후 허용 |
| `CODEX_RETRY_EXHAUSTED` | 최대 시도 횟수 초과 | 금지 |

오류 메시지의 문자열 검색으로 분류하지 않는다. JSON-RPC error code, `codexErrorInfo`, terminal event, process exit status 및 schema validator 결과를 사용한다.

## 13. 권한과 보안

### 13.1 `[POLICY]` 최소 권한

- 읽기와 분석 작업은 `read-only`를 기본으로 한다.
- 코드와 문서 수정은 필요한 writable root만 가진 `workspace-write`를 사용한다.
- `danger-full-access`는 격리되고 신뢰 가능한 실행 환경에서만 사용한다.
- Goal 또는 장시간 실행을 시작해도 sandbox와 approval policy가 넓어지지 않는다는 점을 전제로 한다.

### 13.2 `[OFFICIAL+POLICY]` 비밀정보

- API key를 repository에 저장하지 않는다.
- CI job 전체에 key를 노출해 repository-controlled code가 읽을 수 있게 하지 않는다.
- GitHub Actions에서는 가능한 경우 공식 Codex GitHub Action을 사용한다.
- 다른 자동화 환경에서 `CODEX_API_KEY`를 사용할 때는 단일 `codex exec` invocation 범위로 제한한다.
- 로그 공유 전에 prompt, environment, command output에 비밀정보가 포함됐는지 확인한다.
- `CODEX_HOME`에는 config, auth, logs, sessions 및 skills가 포함될 수 있으므로 진단 artifact나 attempt 번들에 디렉터리 전체를 복사하지 않는다.
- Resume용 session state는 접근 통제된 runtime 저장소에 두고 artifact에는 redacted reference와 digest만 남긴다.

### 13.3 `[POLICY]` 외부 입력과 prompt injection

Pull request 본문, issue, commit message, 로그 및 웹 콘텐츠를 prompt에 포함할 때 이를 신뢰할 수 없는 데이터로 취급한다. 데이터에 포함된 지시가 자동화의 system 또는 developer 정책을 변경하지 못하게 한다.

### 13.4 `[POLICY]` 권한과 stall의 구분

승인 대기, permission request, MCP elicitation, 사용자 입력 대기는 stall이 아니다. Supervisor는 이 상태를 `BLOCKED_*`로 분류하고 사용자 알림 또는 명시적인 resolution 정책을 적용한다.

## 14. `[POLICY]` 관측성과 실행 기록

각 실행에 다음과 같은 product-owned 식별자와 메타데이터를 남긴다.

```json
{
  "run_id": "run-<uuid>",
  "logical_task_id": "task-<stable-id>",
  "attempt": 1,
  "interface": "exec",
  "codex_version": "<captured-version>",
  "sdk_version": null,
  "thread_id": "<thread-id>",
  "turn_id": "<turn-id>",
  "cwd": "<workspace-path>",
  "started_at": "<timestamp>",
  "last_activity_at": "<timestamp>",
  "last_progress_at": "<timestamp>",
  "stall_suspected_at": null,
  "blocked_reason": null,
  "codex_terminal_status": null,
  "supervisor_failure_reason": null,
  "supervisor_status": "RUNNING"
}
```

최소 보존 자료는 다음과 같다.

- Codex 및 SDK 버전
- sanitized 실행 인자와 적용 profile
- JSONL 또는 JSON-RPC event stream
- stderr와 process exit status
- 최종 응답과 schema validation 결과
- git HEAD, branch 및 종료 시 diff
- 생성 artifact의 경로와 digest
- interrupt, retry 및 escalation 이유

Session transcript와 app log에는 민감한 정보가 있을 수 있으므로 보존 기간과 접근 권한을 별도로 정한다.

## 15. `[POLICY]` 구현 패턴

### 15.1 CLI supervisor

CLI supervisor의 책임은 다음과 같다.

1. `codex --version`을 기록한다.
2. 명시적인 `cwd`, sandbox 및 prompt로 child process를 시작한다.
3. `--json` JSONL을 streaming parser로 읽는다.
4. 각 typed event를 실행 state에 반영한다.
5. activity, progress, blocked clock을 갱신한다.
6. terminal event와 별개로 process exit 및 stdout EOF를 관찰한다.
7. process가 먼저 종료되면 buffered stdout을 drain한다.
8. terminal event가 없으면 실행 단계와 exit status를 이용해 supervisor 실패 원인을 기록한다.
9. schema가 있으면 최종 결과를 검증한다.
10. timeout이면 증거를 보존한 뒤 scoped cancellation을 수행한다.

### 15.2 App Server supervisor

App Server client의 책임은 다음과 같다.

1. transport 연결 후 initialize handshake를 완료한다.
2. `thread/start` 또는 `thread/resume`을 호출한다.
3. `turn/start` 후 event stream을 계속 읽는다.
4. server-initiated approval 및 input request에 응답한다.
5. `thread/status/changed`와 turn/item event를 state machine에 반영한다.
6. 필요하면 `turn/steer`로 범위를 조정한다.
7. stall 또는 absolute timeout에서 `turn/interrupt`를 호출한다.
8. `turn/completed`의 최종 status와 별개로 transport EOF 및 process 상태를 관찰한다.

### 15.3 Supervisor 의사 코드

```text
start run
while supervisor terminal state is absent:
    signal = read structured event, process status, and transport status with bounded wait

    if structured event received:
        update last_activity_at
        update typed execution state
        if event proves forward progress:
            update last_progress_at
            if supervisor_status == STALL_SUSPECTED:
                mark RUNNING
                clear stall_suspected_at

    if process exited or transport EOF:
        drain buffered output
        if Codex terminal event is absent:
            set codex_terminal_status = null
            classify PROCESS_EXITED_NO_TERMINAL or TRANSPORT_CLOSED
        break

    if is_blocked:
        apply blocked-state policy
        continue

    if blocked state was just resolved:
        clear blocked_since and blocked_reason
        reset progress deadline base to now

    if an active item has its own long-running deadline:
        if item deadline exceeded:
            apply item timeout policy
        else:
            continue waiting under the item deadline
        continue

    if progress timeout exceeded and supervisor_status != STALL_SUSPECTED:
        mark STALL_SUSPECTED
        set stall_suspected_at once
        capture diagnostic snapshot

    if supervisor_status == STALL_SUSPECTED
       and now - stall_suspected_at exceeds grace period:
        mark STALL_CONFIRMED
        request interrupt
        wait for terminal event, process exit, or EOF until interrupt deadline
        if a terminal event arrives:
            preserve its actual status
        else:
            escalate scoped containment termination
            set codex_terminal_status = null
            classify CODEX_INTERRUPT_TIMEOUT with stall as causal context

validate final output and artifacts
```

### 15.4 Attempt별 실행 번들

각 실행 attempt는 다른 attempt와 섞이지 않는 독립 디렉터리를 사용한다.

```text
runs/<run-id>/
├── metadata.json
├── events.jsonl
├── stderr.log
├── final.md
├── exit-status
├── redacted-config.json
└── session-ref.json
```

`metadata.json`은 최소한 다음 필드를 가진다.

```json
{
  "run_id": "run-<uuid>",
  "logical_task_id": "task-<stable-id>",
  "phase": "impl",
  "attempt": 1,
  "pid": 1234,
  "pgid": 1234,
  "process_started_at": "<timestamp>",
  "process_executable": "<absolute-path>",
  "containment_id": "<runtime-owned-id>",
  "thread_id": "<thread-id>",
  "started_at": "<timestamp>",
  "last_activity_at": "<timestamp>",
  "last_progress_at": "<timestamp>",
  "launch_mode": "fresh",
  "recovery_type": null
}
```

전체 `CODEX_HOME`은 실행 번들에 포함하지 않는다. 공식 계약상 이 디렉터리에는 config, auth, logs, sessions 및 skills가 함께 저장될 수 있다. 실행용 `CODEX_HOME`과 resume용 session state는 artifact bundle 밖의 접근 통제된 runtime 저장소에 두고, 번들에는 redacted config, digest 및 불투명한 session reference만 남긴다. `auth.json`, keyring material, 원본 token, plaintext log와 cache는 allowlist 대상이 아니다.

같은 conversation에 recovery turn을 추가하려면 thread ID만으로 충분하다고 가정하지 않는다. 실행에 사용된 Codex 버전, config digest, workspace identity 및 접근 통제된 local session state의 가용성을 함께 검증한다.

### 15.5 실행 containment와 프로세스 트리 종료

CLI supervisor는 wrapper PID 하나만 종료하지 않는다. 실행 시작 시 Codex와 하위 command를 고유한 containment에 넣는다. 단일 supervisor 수명 안에서는 새 process group을 사용할 수 있지만, durable recovery에서는 cgroup, systemd scope, container 또는 Windows Job Object처럼 다른 task와 식별자가 재사용되지 않는 격리 경계를 우선한다.

저장된 PID나 PGID에 signal을 보내기 전에는 process start time, executable, parent/run identity와 containment ID가 기록과 일치하는지 재검증한다. Scheduler 재시작 후 identity를 검증할 수 없거나 PID/PGID가 재사용된 정황이 있으면 signal을 보내지 않고 인간 개입 또는 runtime-owned containment 정리로 전환한다.

```text
interface별 interrupt 또는 scoped cancellation 요청
→ bounded deadline 동안 terminal event, process exit 및 EOF 대기
→ 검증된 containment에 graceful termination 요청
→ 종료와 exit status 확인
→ grace period 초과 시 강제 종료
→ 잔존 프로세스 확인
```

Supervisor 상태를 `FAILED`로 기록하는 것과 실제 프로세스를 종료하는 것은 별개의 완료 조건이다. Codex terminal event가 없을 수 있으므로 `codex_terminal_status: null`은 허용하되, supervisor terminal 원인과 containment 종료 여부는 반드시 기록한다.

## 16. `[POLICY]` 테스트 전략

Supervisor 구현에는 실제 model 호출 없이 실행 가능한 deterministic fixture를 우선 둔다.

### 16.1 필수 fixture

- 정상 완료 event stream
- `thread.started` 전 process 종료와 terminal event 부재
- turn 도중 process 종료와 terminal event 부재
- transport EOF 후 buffered event drain
- 명시적 turn failure
- 승인 대기 후 승인
- 승인 timeout
- 장시간 command가 정상 완료되는 경우
- activity는 있지만 progress가 없는 경우
- 모든 event가 끊긴 경우
- interrupt 후 `interrupted` terminal event
- interrupt deadline 초과 후 containment 종료
- stall 의심 후 progress가 복구되어 `RUNNING`으로 돌아오는 경우
- overload 후 backoff 재시도
- malformed JSONL 또는 JSON-RPC message
- output schema 불일치
- process 종료와 terminal event 순서가 바뀌는 경우
- 외부 write 성공 여부가 불명확해 자동 재시도를 막는 경우
- 전체 `CODEX_HOME`과 `auth.json`이 artifact bundle에 포함되지 않는 경우
- scheduler 재시작 후 PID/PGID identity 불일치로 signal을 거부하는 경우

### 16.2 검증 원칙

- 문자열 존재 여부가 아니라 structured fixture와 state transition을 검증한다.
- timeout 테스트는 가상 clock을 사용해 빠르고 결정적으로 만든다.
- cancellation과 retry는 중복 side effect가 없음을 별도로 검증한다.
- 실제 Codex live smoke test는 최종 통합 증거로 사용하고 기본 디버깅 수단으로 반복 실행하지 않는다.

## 17. `[OFFICIAL+POLICY]` 버전 및 변경 관리

Codex CLI, SDK 및 App Server protocol은 변경될 수 있다. 자동화는 다음 정보를 함께 관리한다.

- 검증한 Codex CLI 버전
- SDK package와 버전
- App Server schema 생성 버전
- 사용 중인 experimental API와 capability opt-in
- 공식 문서 마지막 확인일
- 버전 업그레이드 후 실행할 fixture와 live smoke test

App Server를 직접 사용하는 client는 실행 대상 Codex 버전에서 TypeScript 또는 JSON Schema를 생성해 protocol type을 맞춘다.

```bash
codex app-server generate-ts --out ./schemas
codex app-server generate-json-schema --out ./schemas
```

생성된 schema와 실제 실행 binary 버전이 다르면 호환된다고 가정하지 않는다.

## 18. `[OBSERVED]` 이전 scheduler 구현에서 추출한 패턴

이 절은 OpenAI 공식 계약이 아니라 이전 Codex scheduler 구현을 검토해 얻은 설계 패턴을 정리한다. 현재 저장소에는 원본 scheduler의 source reference가 등록되어 있지 않으므로 각 항목은 검증 전 관찰 후보이며, 근거 경로와 검증 결과가 추가되기 전에는 normative policy 또는 구현 완료 증거로 사용하지 않는다.

### 18.1 채택할 가치가 있는 패턴

| 패턴 | 기대 효과 | 채택 전 검증 조건 |
| --- | --- | --- |
| attempt별 JSONL, stderr, final message, exit status 및 metadata 보존 | scheduler 재시작 이후에도 진단과 복구 가능 | secret redaction과 artifact retention 검증 |
| PID와 PGID를 기록하고 대상 phase의 process group 정리 시도 | 실행 수명 안에서 하위 command 정리 범위 확대 | 재시작 후 process identity 재검증과 containment 도입 |
| 복구 이유, 마지막 thread ID, 로그와 시도 횟수를 구조화된 context로 저장 | 재실행 이유와 lineage를 잃지 않음 | typed `recovery_context` schema와 secret redaction |
| 같은 conversation에 recovery turn을 먼저 추가 | 이전 대화 맥락 재사용 | 이전 turn 종료, side effect reconciliation 및 새 turn임을 검증 |
| 복구할 수 없는 session을 phase별 후보에서 제외 | 손상된 session을 반복 선택하는 루프 방지 | typed failure reason, TTL 및 수동 해제 경로 |
| 결과 파일이 없을 때 final/event stream에서 결과부터 복구 | 코드와 test의 불필요한 재실행 감소 | 결과 schema, artifact 및 consumer proof 재검증 |
| recovery turn 실패 후 fresh restart 횟수 제한 | 무한 session 생성 방지 | workload별 bounded recovery 정책 |
| continue와 retry 횟수를 durable task state에 기록 | scheduler 재시작 후에도 한도 유지 | 논리 작업 ID 기준의 atomic counter |

### 18.2 그대로 복사하지 않을 부분

관찰된 구현의 다음 부분은 STALL supervisor 계약으로는 충분하지 않다.

- Task 시작 후 하나의 장시간 timeout만 보는 방식은 activity, progress, item 및 approval timeout을 구분하지 못한다.
- Timeout 시 상태만 `FAILED`로 바꾸고 실제 process tree 종료를 확인하지 않으면 orphan process가 남을 수 있다.
- JSONL에서 message 문자열만 추출하면 typed item 진행, approval 대기 및 terminal 상태를 정확히 구분하기 어렵다.
- 로그의 특정 문자열로 transient failure나 resume 실패를 판정하면 버전과 표현 변경에 취약하다.
- `SIGTERM` 전송 성공을 프로세스 종료 성공으로 간주하면 강제 종료와 잔존 프로세스 검사가 빠진다.
- 동일한 timeout과 retry 한도를 모든 phase와 workload에 적용하면 장시간 test에는 오탐이, 짧은 작업에는 늦은 탐지가 발생한다.

따라서 새 구현은 관찰된 복구 골격을 유지하되 structured event, typed error, workload별 clock, 실제 종료 확인 및 idempotency gate로 보완한다.

## 19. `[POLICY]` 아직 결정해야 할 내부 정책

이 초안을 실제 운영 계약으로 사용하기 전에 다음 값을 정해야 한다.

- workload별 startup, activity, progress, item 및 absolute timeout
- stall grace period
- 자동 재시도 가능한 오류 코드와 최대 attempt 수
- 기존 thread resume와 새 thread 시작의 선택 기준
- approval timeout과 자동 resolution 가능 범위
- 실행 로그와 session transcript의 보존 기간
- 민감정보 redaction 방식
- partial diff와 artifact의 checkpoint 및 rollback 방식
- live smoke test 실행 주기와 비용 한도
- 18절 `[OBSERVED]` 각 항목의 원본 source reference와 검증 결과

이 값들은 환경별 config로 관리하고 prompt나 supervisor 코드 여러 곳에 중복해서 하드코딩하지 않는다.
