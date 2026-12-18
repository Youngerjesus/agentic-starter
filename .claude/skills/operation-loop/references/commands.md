# Operation Loop 명령과 입력 예시

프로젝트 폴더에서 실행한다. 예시의 문장·UUID·시각은 형식을 보여 주는 가상 자료다. 읽기 예시의 `RECORD_ID`에는 조회할 수 있는 ID를 넣는다. 쓰기에서 다른 항목을 참조할 때는 실제 승인할 ID와 버전을 넣는다.

## 작업 환경과 메타정보

```sh
am map --json
am op info --json
am op schema --json
am op schema --kind operation --json
am op relations --json
am op explain evaluation --json
```

`schema`, `relations`, `explain`은 DB 연결 없이 읽을 수 있다. 입력 형식·종류별 상태·반례와 정정 예시는 이 명령의 정의를 따른다. 버전이 지원되지 않으면 그 버전에 맞는 설명을 찾아 확인한다.

`info`의 현재 프로젝트·권한·도구는 등록된 용도 연결에서 온다. 실험 루트는 연결된 기록 작업 폴더 아래 `experiments/`다. `project_context`에는 현재 읽기 권한이 있는 프로젝트의 기록용 목표와 지표를 표시한다. 선택 사항은 Agent Memory 홈의 `operation.toml`에 둔다. 예를 들어 등록한 slug가 `example-work`이면 다음과 같이 쓴다.

```toml
[projects.example-work]
context = "리뷰 중 발견한 유사한 실패 사례가 다음 선택에 쓰였는지 확인"
goal = "다음 검토에서 반복되는 오류를 줄인다"
metrics = ["다시 열린 검토 건수, 단위는 건"]
data_sources = ["승인된 검토 기록"]
tools = ["exploration-loop", "requirement-clarifier"]
budget_limits = ["추가 벤치마크 호출은 현재 승인 범위에서만 사용"]
```

`context`와 `goal`은 비어 있지 않은 문자열이다. 나머지 값은 비어 있지 않은 문자열 목록이다. 출처 파일과 프로젝트 절을 표시한다. 생략된 값은 `value: null`과 파일·프로젝트·필드 중 빠진 곳을 나타내는 `reason`을 반환한다. 읽기 권한이 없으면 설정을 열지 않고 `project_context_reason`에 이유를 표시한다. 기록용 값은 업무의 범위를 전달하며 외부 전송·비용·데이터 접근 권한은 기존 승인에 따른다. 여기에 비밀이나 원자료를 넣지 않는다. `external_embedding`은 공통 임베딩 제공자와 승인된 입력 범위를 안내한다.

## 발견과 복원

과거 경험 조회를 맡은 Context Loader가 아래 명령으로 조회 조건과 후속 읽기를 정한다. 과거 기준 시각이 주어지면 `list`, `search`, `related`, `get`, `graph`에 `--as-of`를 적용한다.

현재 프로젝트에서 다른 프로젝트의 L2 경험, L3 패턴, L4 지식을 각각 찾을 수 있다. `example-work`를 원 프로젝트의 slug로 바꿔 쓴다. 전체 프로젝트에서 찾을 때는 `--source-project`를 생략한다. 출처만 알고 질문이 없으면 `list`를 쓴다.

```sh
am op list --source-project example-work --kind experience --json
am op search '실패가 반복된 조건' --source-project example-work --kind pattern --json
am op related --intent '같은 오류의 재발 방지' --source-project example-work --kind knowledge --json
```

```sh
am op related --context '비슷한 검토 실패가 반복된다' --intent '실제 반복 오류 감소' \
  --hypothesis '이전 근거를 선별해 제공' --question '결과까지 좋아졌는가' --json
am op list --kind evaluation --source-project example-work --status final --json
am op search '검색만 개선되고 판단이 그대로였던 시도' --limit 5 --json
am op related RECORD_ID --depth 2 --limit 10 --json
am op get RECORD_ID --version 2 --as-of 2026-12-14T20:00:00+09:00 --json
am op get RECORD_ID --history --json
am op graph RECORD_ID --version 2 --as-of 2026-12-14T20:00:00+09:00 --json
am op due --as-of 2026-12-14T20:00:00+09:00 --json
am op list --unevaluated --json
```

검색 결과의 출처와 이유를 먼저 확인한다. 실제 사용 기록에는 해당 ID와 버전, 당시 상태와 선택에 준 영향을 둔다. 공유 항목은 공개 ID로 연다. 조회가 정상으로 끝난 무결과, 권한·벡터·그래프 오류, 근거 파일 접근 불가는 서로 다르게 보고한다.

## 미리보기와 승인

`operation.json`은 단일 작업의 제안이다. 초기 제목·설명 키를 생략하면 확인된 질문·상황에서 채워진 표현과 출처를 미리보기에서 확인한다.

```json
{
  "kind": "operation",
  "data": {
    "context": "과거 비교에서 검색 성과는 올랐고 최종 판단 변화는 조사 중이다.",
    "intent": "최종 판단의 오류를 줄인다.",
    "question": "관련성으로 골라 준 사례가 최종 판단을 바꾸는가?",
    "actor": "project-agent"
  }
}
```

```sh
am op create --input operation.json --dry-run --json > preview.json
jq '.payload.embedding_inputs' preview.json
```

미리보기는 저장이나 외부 임베딩 호출 없이 `payload`에 요청·항목 ID와 기대 버전을 고정한다. `data`와 `public`, 관계별 양 끝 및 공개 범위, 미리보기의 주의 사항을 소유자에게 보여 준다. 저장·공개 범위와 별도로 위 명령으로 `.payload.embedding_inputs`를 열어 외부 임베딩에 보낼 수 있는 정확한 검색 표현을 보여 준다. 목록은 요청 항목 순서대로 `{id, local, public}`을 담는다. `local`과 `public`은 새 벡터가 필요할 때 보낼 정확한 문자열이며 `null`이면 해당 표현이 없다. 표현이 그대로면 기존 벡터를 재사용해 전송하지 않는다. 공개 승인과 별도로 전송할 표현을 기존 권한과 비용 범위에서 승인받는다.

승인 범위나 표현이 달라졌으면 해당 기록의 `data`·`public`과 영향을 받는 관계·참조를 고치고 미리보기를 다시 실행한다. `embedding_inputs`는 미리보기가 다시 계산한다. 명시적으로 승인된 마지막 미리보기의 `.payload` 전체와 `.approval_digest`를 같은 프로젝트에서 같은 쓰기 명령으로 제출한다. 지문은 외부 전송 표현까지 포함한다. CLI는 JSON 파일과 표준 입력을 받는다.

```sh
jq '.payload' preview.json > approved.json
am op create --input approved.json --approval "$(jq -r '.approval_digest' preview.json)" --json
```

일괄 입력은 최상위 `request_id`와 `items`를 사용하며 각 항목은 위 단일 항목과 같은 형태다. 새 항목은 기대 버전 0이다. 새 항목의 ID를 먼저 정하면 같은 일괄 요청의 관계에서 참조할 수 있다. 승인 범위를 줄일 때는 빠진 연결과 참조도 함께 조정하고 변경된 미리보기를 확인한다. `--kind`는 한 항목의 생략된 종류를 채우거나 일괄 항목들이 공통 종류인지 검사한다. 여러 종류를 묶을 때는 각 항목의 `kind`를 지정한다.

일반 정정은 현재 표현을 갱신하고 당시 열 수 있던 공개본을 보존한다. 공개 승인을 거둬 이전 표현을 더 이상 공유할 수 없으면 선택 공개 종류는 `public: null`로 전부 철회한다. 계속 공유할 새 표현을 두면서 이전 공개 이력을 철회할 때는 같은 항목에 새 `public`과 `withdraw_previous_public: true`를 제안한다. 공용 L4는 현재의 공용 표현이 필요하다. 변경마다 새 승인을 받는다.

### 원본 공유를 철회했을 때

- 다른 프로젝트가 만든 독립적인 결정은 남는다. 철회된 인용은 과거 시점으로 조회해도 볼 수 없다.
- `derived_from`으로 원본에 의존하는 경험·패턴·지식은 원본 공유가 철회되면 함께 가려진다. 다른 근거를 추가하거나 연결만 취소해도 기존 파생 근거가 사라지지는 않는다. 다시 사용하려면 재공개된 원본의 정확한 공개 ID·버전과 해당 파생 기록 버전을 함께 검토해 연결을 다시 승인받는다. 다른 원본에도 의존했다면 그 원본의 공개 상태도 확인한다.
- 원본이 지금도 공개돼 있다면 나중에 추가한 연결을 과거 조회에 소급해 표시하지 않는다. 공개 예정 시각을 앞당길 때는 같은 요청에 넣은 공개 관계가 참조할 버전도 미리보기에서 확인한다.

## 실행 결과와 정정

예시에서는 작업과 행동이 이미 존재하며 결과 레코드가 버전 1에서 비공개 부분 관측이었다고 가정한다. `outcome-correction.json`에 전체 데이터와 현재 기대 버전, 고친 곳의 직전 버전과 이유를 넣는다. 이미 공유 중인 결과를 계속 공유하려면 정정 내용을 반영한 공개용 `public`을 포함해 승인을 받는다. 공유 중인 결과에 `public: null`을 제출하면 공유를 철회한다. 이전에 철회한 결과를 다시 공유할 때도 공개용 `public`을 넣어 새 승인을 받는다. 처음 등록하는 부분 결과는 `expected_version: 0`, `status: "partial"`을 쓰고 새 레코드 ID에 관측된 값만 둔다.

```json
{
  "id": "10000000-0000-4000-8000-000000000001",
  "kind": "outcome",
  "expected_version": 1,
  "public": null,
  "data": {
    "title": "실행 A의 최종 판단 오류",
    "description": "중복을 제거한 전체 관측 기록으로 부분 집계를 확정했다.",
    "operation_id": "20000000-0000-4000-8000-000000000001",
    "action_id": "30000000-0000-4000-8000-000000000001",
    "metric": "최종 판단 오류",
    "unit": "건",
    "window": "고정 평가 사례의 전체 실행 구간",
    "baseline": 3,
    "value": 3,
    "delta": 0,
    "status": "final",
    "observed_at": "2026-12-11T15:00:00+09:00",
    "received_at": "2026-12-14T13:00:00+09:00",
    "correction": {
      "id": "10000000-0000-4000-8000-000000000001",
      "version": 1,
      "reason": "부분 관측에 중복 집계가 있어 원본에서 전체 값을 다시 확인했다."
    }
  }
}
```

```sh
am op outcome --input outcome-correction.json --dry-run --json
am op explain evaluation --json
```

이 예시로 말할 수 있는 것은 구간 내 기준선 대비 오류 차이 0건이다. 효과의 원인, 다른 조건의 효과, 당시 결정의 타당성은 각 평가 대상에 맞는 근거가 필요하다. `evaluate`에서는 대상 ID·종류, 지표·구간과 실제 사용한 결과 버전을 지정한다. 정정 전에 쓰인 버전으로 과거 결정을 복원하고 정정된 값의 영향을 다시 평가한다.

## 직접 쓰기와 공용 반례

`am op explain experience`, `am op explain pattern`, `am op explain knowledge`에 각 종류의 JSON 예시가 있다. 하위 기록이 없어도 접근 가능한 직접 근거가 있으면 `write`를 쓴다. 다음은 후보 경험의 파일 없는 미리보기다.

```sh
am op write --kind experience --input - --dry-run --json <<'JSON'
{
  "data": {
    "title": "검색 후 판단 변화 미관측",
    "description": "관련 사례가 더 많이 검색됐지만 고정 관측 구간에서 오류 건수는 같았다.",
    "context": "같은 판단 도구로 과거 사례 제공 방식만 비교했다.",
    "action": "사례 검색 후보의 구성을 바꿨다.",
    "result": "검색 재현은 나아졌고 최종 판단 오류 건수는 변화가 없었다.",
    "limitations": "한 조건에서만 최종 판단을 비교했다.",
    "status": "candidate"
  }
}
JSON
```

타 프로젝트의 공용 지식을 실제로 적용한 뒤 반례를 얻었다면 로컬 원자료를 먼저 식별한다. 공유 승인된 관측을 별도로 제안하고 결과→지식의 `challenges` 관계를 검토한다. 아래는 출발이 자체 관측, 도착이 읽을 수 있는 공용 지식이라고 가정한 `counterexample.json`이다. 두 ID와 정확한 버전은 `get`으로 확인한다.

```json
{
  "kind": "relation",
  "data": {
    "src": "10000000-0000-4000-8000-000000000001",
    "src_version": 2,
    "dst": "40000000-0000-4000-8000-000000000001",
    "dst_version": 3,
    "type": "challenges",
    "reason": "현재 관측에서 기대했던 판단 개선을 확인하지 못했다.",
    "evidence": "기준선과 동일한 판단 오류를 관측했다.",
    "certainty": "confirmed",
    "conditions": "이 실행의 고정 평가 사례와 관측 구간",
    "actor": "project-agent",
    "occurred_at": "2026-12-14T16:00:00+09:00"
  },
  "public": {
    "type": "challenges",
    "reason": "이 실행의 비교에서 판단 개선을 확인하지 못했다.",
    "evidence": "기준선과 동일한 판단 오류를 관측했다.",
    "certainty": "confirmed",
    "conditions": "단일 실행의 평가 구간"
  }
}
```

```sh
am op link --input counterexample.json --dry-run --json
```

반례를 공개하려면 출발 관측의 공개용 표현과 관계 표현이 각각 승인돼야 한다. 위 예시의 결과가 아직 `public: null`이면 공개 관계는 거절된다. 그 경우 로컬 관계를 제안하거나 승인받은 결과 공개 표현을 함께 미리 본다. `certainty`는 확인한 관계의 확실성을 말하며 모든 환경에서의 영향에 대한 판정으로 확대하지 않는다. 두 레코드의 공개 범위를 넘는 원문과 비공개 ID는 공개 표현에서 제외한다. 기각·대체·재검증은 담당 프로젝트가 근거를 검토한 다음 상태에 반영한다.

## 진단과 응답 회수

```sh
am op check RECORD_ID --version 2 --json
am op audit --json
```

- 입력·권한·버전 문제는 검토할 필드나 이유를 보고한다. 저장 전 실패면 수정된 안을 미리 본다.
- 저장됨과 확인 실패, 커밋 여부 미확인은 서로 다른 상태다. 최초 승인 입력과 요청 ID를 인계할 수 있게 보존한다. 요청을 다시 보내야 할 때 해당 명령과 승인 지문을 그대로 써서 원래 저장 버전을 조회한다. 외부 호출 과금 여부가 불명이면 비용 확인 없이 자동 재시도하지 않는다.
- `check`/`audit`은 정합성·접근·파일·색인 문제를 찾는 읽기 전용 진단이다. 원본으로 오류를 확인한 뒤 별도 승인된 경로에서 고치고 같은 명령으로 대조한다. 스키마·색인 일치 여부와 주장 자체의 타당성은 별도로 기록한다.
- 접근 가능한 로컬 파일 참조는 `version`만으로 기록할 수 있으며, 진단에는 `unverified`(`local_artifact_version_unverified`)로 표시된다. 입력한 `sha256`이 현재 파일과 일치하면 파일 내용에 대해 `verified`를 반환한다. 함께 적은 `version`은 작성자가 붙인 표기로 남는다. 외부 URI는 접속 없이 `unverified`로 표시한다.
