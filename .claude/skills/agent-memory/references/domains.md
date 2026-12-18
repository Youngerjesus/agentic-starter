# Agent Memory 용도 지도와 등록

현재 등록 프로젝트 또는 그 Git worktree에서 `am map --json`을 실행한다. `am map --project <slug>`는 현재 환경과 지정한 프로젝트를 대조한다. `am domain list`, `am domain show <용도>`, `am domain schema <용도>`, `am domain relations <용도>`에도 `--project`와 `--json`을 붙일 수 있다. 지도에는 등록, 연결, 현재 이용 가능 여부, 공유 범위, 동작별 권한과 원본 소속이 따로 나온다.

- 코딩 규칙과 설계 결정은 `am domain show coding`에서 조회 경로를 찾는다. 기존 L4는 Git 규칙·스킬과 기존 기억 승인 체계다. 지도에서 결정의 `read_routes`는 목록과 상세를 각각 표시한다. 막힌 경로의 이유는 `list_issue` 또는 `detail_issue`에 나온다. 코딩과 거래의 쓰기는 원본별 담당 도구의 승인 절차를 따른다. 지도에서 용도의 `actions.write`는 공통 `am domain write` 지원 여부를, 원본의 `actions.write`는 기존 담당 도구의 쓰기 경로를 가리킨다. 현재 DB 역할에 `decision_records`의 `INSERT` 권한이 없으면 지도에서 코딩 결정 원본의 쓰기가 제한되고 기록 명령 안내가 빠진다. 지도 원본의 `write_issue`에 `database_write_refused`, 진단의 `issues`에 `database_write_refused:decisions`가 표시된다.
- 작업 과정·실패 경험 조회는 [Context Loader](../../context-loading/SKILL.md)에 맡긴다. 담당자는 `am op related`와 `am op search --query '<찾을 내용>'`으로 공유된 L2 경험·L3 패턴·L4 지식을 찾는다. Operation의 L4는 조건과 반례가 있는 판단 원칙이다. 다른 프로젝트에서 공유 승인한 요약을 검색할 수 있으며 L1 원자료는 공유되지 않는다. 지도는 Operation의 기록 테이블, 벡터와 그래프의 설치 상태 및 현재 역할 권한을 확인한다.

## 환경 연결

`AGENT_MEMORY_HOME/domains.toml`은 실행 환경이 관리한다. 파일이 없어도 기존 프로젝트 설정과 기본값이 적용된다. 신규 용도는 연결하기 전까지 등록 상태로만 보인다. 연결을 지워도 원본과 ID는 유지된다. 기존 기본 연결을 끄려면 `enabled = false`를 지정한다.

```toml
[projects.my-project.operation]
actions = ["read", "diagnose"]

[projects.my-project.lab-notebook]
enabled = true
version = 1
source_version = 1
actions = ["read", "write", "diagnose"]
sources = { records = "my-project" }
source_path = "lab/notebook.tsv"
```

`sources.records`는 `am register`에 등록된 원본 프로젝트다. 신규 용도의 공통 경로는 현재 작업 환경이 소유한 원본에 적용한다. 경로는 원본 루트 기준 상대 경로다. 버전은 담당 도구가 선언한 지원 버전과 같아야 한다. 다른 프로젝트나 다른 연결의 권한은 상속되지 않는다.

## 업무 도구 추가

업무가 소유한 기존 도구와 원본을 연결한다. 공용 패키지와 같이 설치하는 개발자 소유 코드를 `agent_memory/domains_adapter_<이름>.py`에 두고 아래 인터페이스를 제공한다. 환경 설정에는 용도 ID와 원본 경로만 적는다. 패키지 밖의 파일이나 설정에서 지정한 Python 모듈은 불러오지 않는다.

```python
from .domains_extension import Adapter
from .notebook_tools import diagnose, get_entries, save_entry, validate_entry

ADAPTER = Adapter(
    id="lab-notebook",
    version=1,
    source_version=1,
    description="실험 장비 기록",
    examples=("교정 일지에서 장비 ID 찾기",),
    avoid="가설과 결과 해석은 operation에 기록한다.",
    source_owner="실험 장비 일지",
    skill="lab/SKILL.md",
    evidence="장비 ID와 점검 기록 위치가 있어야 한다.",
    schema={"required": ["equipment", "reading", "evidence", "expected_version"]},
    relations=(),
    read=get_entries,
    diagnose=diagnose,
    validate=validate_entry,
    write=save_entry,
)
```

콜백의 `source`는 현재 체크아웃에서 권한을 확인한 원본의 절대 경로다. 미리 보기는 파일·DB를 쓰거나 유료 호출을 하지 않으며, 검증을 통과한 입력에만 승인 다이제스트를 발급한다.

- `read(source: Path, item_id: str | None) -> dict`는 실제 원본 소유 도구에서 조회한다. ID가 없으면 조회 범위를 원본 도구 규칙으로 정한다. 쓰기를 지원하는 도구의 ID 조회는 `{"item":{"id":"<ID>","version":1, ...}}`를 반환한다. 이 `version`은 담당 원본에서 확인한 양의 정수다.
- `diagnose(source: Path) -> list[str]`는 원본을 읽어 스키마·근거·원본 버전 불일치를 구별한다. 결과에는 기록 원문을 담지 않고 오류 코드만 반환한다.
- `validate(source: Path, payload: dict) -> None`은 입력 스키마를 검사하고, 입력에 담은 예상 상태나 버전과 근거를 현재 원본과 대조한다. 예시의 `expected_version`은 기록하려는 대상의 예상 버전이며 `evidence`는 현재 원본에서 대조할 점검 기록의 참조다. 공통 경로는 권한과 JSON 입력을 검사한 뒤 미리 보기와 실제 기록에서 모두 이 검증기를 호출한다. 검증기는 읽기 전용이며 실패하면 `agent_memory.errors`의 예외를 올린다.
- `write(source: Path, payload: dict) -> dict`는 선택이다. 쓰기를 선언하면 검증기도 제공해야 한다. 담당 도구는 저장과 같은 원자적 작업에서 동일 원본의 예상 상태나 버전과 근거를 다시 대조한다. 확인한 입력을 저장한 뒤 실제 ID와 버전을 재조회해 `{"id":"<ID>","version":1}`로 돌려준다. 공통 경로도 같은 원본의 `read(source, id)`를 호출해 `item`의 ID와 버전을 영수증과 대조한다. 재시도와 충돌도 원본 도구가 처리한다. 저장 직후 검증이 실패하면 `ReadBackError`에 실제 저장 상태를 넣는다.
- `relations`는 지원하는 방향과 양 끝의 목록이다. 관계를 저장하지 않는 도구는 빈 튜플을 사용한다.

`am domain read lab-notebook --id <ID> --json`은 해당 환경의 원본에서 찾는다. `am domain diagnose lab-notebook --json`은 같은 원본을 검사한다. 쓰기 입력을 `am domain write lab-notebook --input entry.json --dry-run --json`에 줘서 검사와 승인을 받을 내용을 확인한다. 소유자 승인 뒤 동일한 내용을 `--approval <approval_digest>`로 제출한다. 공통 경로는 두 경우 모두 계좌번호·자격 증명 등 보관할 수 없는 입력을 담당 검사 전에 거절한다. 이 거절 결과에는 입력값이나 다이제스트가 없다. 실제 제출 시 입력 스키마, 현재 원본과 쓰기 권한을 다시 확인하고 승인된 프로젝트·용도·버전·경로·입력과 대조한다.

기존 `am` 명령과 야간 처리는 기존 저장소와 계약을 그대로 사용한다. 신규 용도의 자료는 해당 용도가 소유한 도구에서 조회한다.

조회 결과는 `ok`, `domain`, `project`, `source_project`와 담당 도구가 반환한 필드를 담는다. 쓰기 미리 보기는 `saved: false`, `payload`, `approval_digest`를 반환한다. 소유자는 그 미리 보기에 나온 내용을 승인하고 호출자가 다이제스트를 전달한다. 다이제스트는 승인한 내용과 실행 입력을 대조한다. 소유자 확인은 기존 대화에서 받고, 담당 원본이 요구하는 별도 역할과 승인 절차도 따른다. 쓰기 결과는 `saved: true`와 담당 도구가 재조회한 `id`, `version`을 담는다. 진단 실패는 종료 코드 8과 `issues` 목록을 반환한다. 관계가 있으면 각 요소를 `{"type":"...", "from":"...", "to":"..."}`로 적는다.

입력 및 스키마 오류에는 `UsageError("설명", {"reason": "invalid_schema"})`, 근거 불일치에는 `RefusedError("설명", {"reason": "evidence_mismatch"})`, 원본 버전 불일치에는 `RefusedError("설명", {"reason": "source_version_mismatch"})`를 사용할 수 있다. 읽을 ID가 없으면 `NotFoundError`를 사용한다. 설명과 오류 세부에는 비밀이나 원본 데이터 값을 넣지 않는다.

같은 용도에 두 번째 도구를 연결하려면 별도 패키지 파일에서 같은 `id`와 고유한 `tool="archive"`를 선언한다. 최초 도구의 `tool` 기본값은 `"default"`다. 환경 표의 `tool = "archive"`가 그 도구를 선택한다. 지도의 `tool_path`에서 실제 패키지 경로를 확인한다. 같은 용도와 도구 선택지의 중복 선언은 진단 오류다.
