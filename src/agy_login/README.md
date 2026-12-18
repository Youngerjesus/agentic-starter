# agy_login

## 목적

임시 HOME에서 `agy`를 실행할 때 macOS 키체인의 공용 로그인을 보호한다. 토큰 갱신을 키체인에 저장하지 못하면 agy는 HOME의 파일에 대신 저장한 뒤 키체인 항목을 지울 수 있다. 임시 HOME의 토큰 파일 자리를 비어 있지 않은 디렉터리로 만들어 이 경로를 막는다.

## 책임

임시 HOME 준비, 비대화형 프로세스 시작과 제한 시간 처리, 로그인 상실과 사용량 한도 판정, 진단에서 인증 정보 가리기, 로그인 사건 보관, 로그인 확인 시험의 간격 관리를 맡는다. 실제 로그인은 사용자가 하고 시험 호출은 호출자가 실행한다.

## 위치

구현은 `src/agy_login/__init__.py`에 있다. 오프라인 시험은 `tests/agy_login/test_agy_login_guard.py`에 있다. 로그인 사건을 보관할 때는 호출자가 지정한 폴더에 기록한다.

## 인터페이스

- `make_login_home(home, real_home=...)`은 새 임시 HOME에 키체인 경로를 연결하고 네 토큰 경로를 막는다. HOME을 직접 구성하는 호출자는 `block_token_files(home, real_home=...)`을 사용한다. 두 함수 모두 실제 HOME에 통합 로그인 표시 파일이 있으면 임시 HOME에 빈 표시 파일을 만든다. `token_write_rules(home)`는 토큰 경로에 쓰기를 제한하는 macOS 샌드박스 규칙을 반환한다.
- `run(argv, timeout=..., env=...)`은 닫힌 파이프를 표준 입력으로 연결하고 새 세션에서 시작한다. 제한 시간이 지나면 프로세스 그룹을 종료하고 정해진 시간 동안 출력을 수집한 뒤 `subprocess.TimeoutExpired`를 발생시킨다.
- `with_default_print_timeout(args)`는 명시된 값이 없으면 `--print-timeout=1800s`를 붙인다. `print_timeout_seconds(args)`는 초 단위 제한을 읽으며, 중복되거나 해석할 수 없는 값에는 `None`을 반환한다.
- `is_auth_failure(stderr)`와 `auth_line(stderr)`는 전체 표준 오류에서 로그인 상실을 판정하고 기록용 문구를 반환한다. `is_usage_limit(text)`는 사용량 한도를 판정한다. 기록하거나 전달할 진단은 `mask_secrets(text)`로 가린다.
- `keep_login_evidence(home, folder, label=...)`는 로그에서 알아본 로그인 사건을 정해진 문구로 다시 써서 보관한다. `label`에는 시도 번호처럼 공개 가능한 값을 넘긴다.
- `LoginWait(interval_seconds)`에 `failed(at)`로 로그인 상실을 알린다. `probe_due(at)`가 참이면 `probe_started(at)`를 호출하고 평소 실행 경로에서 `PROBE_PROMPT`로 한 번 시험한 뒤 `probe_ended(passed)`에 결과를 넘긴다. 성공하면 대기가 끝난다. 실패하면 지정 간격이 지난 뒤 다음 시험을 할 수 있다.

## 관계

이 패키지는 Python 표준 라이브러리에만 의존한다. 호출자가 실행 명령과 환경을 구성하고 임시 HOME의 수명을 관리한다. 로그인 상실을 판정하면 임시 HOME을 지우기 전에 필요한 사건을 보관하고, 시험을 통과할 때까지 일반 호출을 보류한다. 시험의 제한 시간과 성공 판정도 호출자가 맡는다.

## 제약·불변조건

- 임시 HOME의 토큰 자리는 비어 있지 않은 디렉터리여야 한다. 샌드박스를 적용하는 호출자는 `token_write_rules(home)`를 해당 프로필에 포함한다.
- 별도 실행 함수를 `run(..., start=...)`에 넘길 때는 그 함수가 새 세션을 만들어야 한다.
- `run`은 프로세스 출력을 그대로 반환한다. 로그인 상실을 기록할 때는 `auth_line(stderr)`의 정해진 문구를 사용하고, 다른 진단을 기록하거나 전달할 때는 인증 정보를 가린다.
- 로그인 확인 시험은 한 번에 하나만 진행한다. `LoginWait`에 넘길 시간과 동시 접근 제어는 호출자가 관리한다.

## 쓰는 때와 쓰면 안 되는 때

프로그램이 임시 HOME에서 agy를 비대화형으로 실행할 때 쓴다. 사용자가 직접 대화형 로그인을 해야 할 때는 agy의 로그인 절차를 사용한다.

## 기준(Source of Truth)

토큰 경로, 진단 판정, 시험 간격의 동작 기준은 `src/agy_login/__init__.py`다. `PYTHONPATH=src python3 -m pytest -q tests/agy_login`로 임시 HOME, 진단 마스킹, 로그인 사건 추출, 프로세스 종료와 시험 간격을 오프라인에서 검증한다.
