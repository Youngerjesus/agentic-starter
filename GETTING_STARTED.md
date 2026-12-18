# Getting Started From This Template

이 문서는 이 레포를 새 제품 레포의 출발점으로 클론한 직후, 첫 개발을 시작하기 전에 템플릿 상태를 실제 프로젝트 운영 상태로 전환하는 절차를 정리한다.

## Who This Is For

- 이 레포를 복제해서 새 프로젝트를 시작하는 사람
- 프로젝트의 첫 에이전트 세션을 준비하는 사람
- `AGENTS.md`, 요구사항 문서, 계획 문서, 검증 스크립트를 프로젝트 계약으로 만들 책임이 있는 사람

## What This Repository Is

이 레포는 애플리케이션 자체가 아니라 Codex, Claude Code, Gemini 또는 Antigravity와 함께 개발하기 위한 운영 템플릿이다. 루트 문서, 호스트별 에이전트와 스킬, `scripts/verify`, 요구사항/계획 디렉터리 구조가 새 프로젝트의 작업 방식이 된다.

기본 루트 구조:

- `AGENTS.md`: 에이전트와 유지보수자를 위한 최상위 운영 계약
- `README.md`: 사람을 위한 프로젝트 진입점
- `VISION.md`: 제품의 최종 방향, 궁극적인 목표, 원칙, 성공 기준
- `docs/`: 시스템 구조와 작업 규칙
- `src/`: 프로젝트 모듈과 모듈 색인
- `scripts/`: 공용 도구와 검증 스크립트
- `.runtime/`: Git으로 보존할 작업별 산출물
- `scripts/verify`: 완료 전 baseline 검증
- `goal-requirements/`, `requirements/`, `plans/`: 목표, 요구사항, 계획 산출물
- `contexts/`: 디자인, 검토, 실행 맥락 등 필요한 보조 산출물
- `.codex/`, `.claude/`: 호스트별 에이전트, 스킬, 설정
- `.agents/skills.json`, `.agents/skills/`: Antigravity가 읽는 공통 스킬 경로와 Codex에만 있는 스킬의 상대 링크
- [시스템 지도](docs/system-map.md)와 [모듈 목록](src/README.md)

## First Rule

템플릿 레포에서는 일부 작업 산출물을 의도적으로 git에서 제외한다. 실제 프로젝트에서는 요구사항, 계획, 진행 상태, 검증 근거가 제품 작업의 source of truth가 되므로 먼저 추적 정책을 바꿔야 한다.

클론 직후 아래 블록을 `.gitignore`에서 제거할지 결정한다. 일반적인 제품 레포에서는 제거하는 것이 기본값이다.

```gitignore
/contexts/*
!/contexts/.gitkeep
/goal-requirements/*
!/goal-requirements/.gitkeep
/plans/*
!/plans/.gitkeep
/requirements/*
!/requirements/.gitkeep
```

`.runtime/<작업이름>/`은 로그를 포함해 Git 추적 대상이다. 공개할 수 있는 산출물만 선별해 커밋한다. `.env`, 인증 키, 캐시, 빌드 결과, `temp/`와 `.runtime/` 밖의 일반 로그는 계속 제외한다.

## Bootstrap Checklist

1. 깨끗한 클론인지 확인한다.

   ```bash
   git status --short --ignored
   ```

   이 템플릿 레포의 로컬 작업 디렉터리를 복사한 경우, ignored 상태의 오래된 `goal-requirements/`, `requirements/`, `plans/`, `contexts/` 파일이 섞일 수 있다. 새 프로젝트에서 재사용할 의도가 없다면 제거하고 시작한다.

2. 프로젝트 이름과 목적을 반영한다.

   - `README.md`: 프로젝트 이름, 한 줄 설명, 실행 환경, 기술 스택, 개발·테스트·배포 명령
   - `VISION.md`: core value, 궁극적인 목표, 문제, 대상 사용자, 성공 기준, anti-goals
   - `goal-requirements/`, `requirements/`, `plans/`: 첫 목표, 요구사항, 계획 및 진행 상태

3. `CLAUDE.md`에 프로젝트 계약을 적고 `cp CLAUDE.md AGENTS.md`로 두 지침을 맞춘다.

   최소한 다음 placeholder를 실제 내용으로 대체한다.

   - `CLAUDE.md`, `GEMINI.md`의 `<project-name>`
   - 사용자와 승인된 계약의 권한
   - 프로젝트에 실제로 필요한 불변조건과 금지사항
   - 직접 SSOT, 좁은 기본 범위, 증거 기반 완료 원칙
   - 프로젝트에서 사용할 조건부 workflow의 소유자 경로

   제품 방향은 `VISION.md`, 사람용 발견 경로는 `README.md`, 상세 workflow는 해당 skill/script가 소유한다. `AGENTS.md`에 전체 절차, 테스트 목록, 파일 지도, 수치 기반 리팩터링 압박을 다시 복사하지 않는다. 사용자가 기대하는 evidence 수준이나 durable invariant가 바뀌면 코드와 함께 갱신한다.

4. 초기 프로젝트 세팅 후 에이전트와 방향성 인터뷰를 진행한다.

   템플릿 placeholder를 채운 뒤 바로 구현으로 넘어가지 말고, 사용할 에이전트와 짧은 인터뷰를 진행해 프로젝트의 방향성, 궁극적인 목표, 성공 기준, 비목표를 명확히 한다. 이 인터뷰는 에이전트가 이후 요구사항, 계획, 구현 판단에서 `VISION.md`를 상위 제품 계약으로 사용할 수 있게 만드는 과정이다.

   인터뷰에서 최소한 다음을 확인한다.

   - 이 프로젝트가 최종적으로 만들어야 하는 변화나 결과
   - 반드시 만족시켜야 하는 핵심 사용자와 사용 상황
   - 단기 milestone과 장기 vision 사이의 우선순위
   - 성공으로 볼 수 있는 관찰 가능한 신호
   - 제품이 의도적으로 하지 않을 일과 피해야 할 복잡도

   인터뷰 후 `VISION.md`와 필요한 경우 `README.md`를 갱신한다. durable repository invariant나 조건부 routing이 바뀔 때만 `CLAUDE.md`를 고쳐 `AGENTS.md`에 복사한다.

5. 템플릿 도구를 확인하고 `scripts/verify`에 프로젝트 검증 명령을 추가한다.

   Git과 Bash, Python 3.12 이상을 준비한다. 가상 환경을 쓰면 검증할 인터프리터를 직접 지정할 수 있다.

   ```bash
   python3 -m venv .venv
   export PYTHON="$PWD/.venv/bin/python"
   "$PYTHON" -m pip install "pytest>=8.4,<9" pytest-xdist PyYAML "jsonschema>=4.18,<5"
   "$PYTHON" scripts/dev/sync_agents_skills.py --check
   scripts/verify
   ```

   이 환경은 템플릿의 기본 검사와 Python 회귀 검사용이다. macOS에서 agy를 격리 실행하는 기능은 macOS 키체인과 시스템 도구를 쓴다. 다른 시스템에서는 해당 검사가 실제로 실행됐는지 확인한다.

   스킬을 추가하거나 이름을 바꾼 뒤에는 `scripts/dev/sync_agents_skills.py`를 실행하고 변경된 링크도 커밋한다. 새 Python 모듈은 `src/README.md`에 연결하고 [배치 규칙](docs/rules/repo-layout.md)에 따라 모듈 README를 작성한다.

   운영 파일을 별도로 보호해야 하면 [Claude Code 보호 경로 설정](docs/rules/protected-paths.md)을 읽고 대상 경로를 지정한다. 실제 접근 통제는 운영 환경의 파일 권한으로 관리한다.

   프로젝트별 실험 기록 위치와 예산은 [탐색 설정](.claude/skills/exploration-loop/references/repo-bindings.md)을 맞춘다. [Neon](.claude/skills/neon-mode/SKILL.md)은 참여 스킬에서 기본으로 선택되는 외부 자문이다. 사용 전에 허용된 자료와 비용, agy 설치와 로그인을 확인한다. 현재 호스트만 쓰려면 요청에 “Codex로” 또는 “Claude로”를 명시한다. [메모리](.claude/skills/agent-memory/SKILL.md)는 사용할 프로젝트만 별도로 등록한다. 복제만으로 DB, 로그인 정보, 예약 작업이 설정되지는 않는다.

   Agent Memory 서버와 CLI는 포함하지 않는다. [설치 가이드](.claude/skills/agent-memory/references/installation.md)에서 외부 패키지 준비와 PostgreSQL 설정 방법을 확인한다. 이미 설치했다면 [연동 안내](.claude/skills/agent-memory/SKILL.md)에 따라 등록 상태만 확인한다. 연결하지 않아도 기본 검증은 실행할 수 있다.

   옵션 없는 `scripts/verify`는 모든 일반 작업 완료 전에 통과해야 하는 빠른 offline baseline이다. 새 프로젝트에서는 스택에 맞는 빠른 체크를 기본 모드에 추가하고, 전체 애플리케이션 회귀검사는 `--regression`에 추가한다. 템플릿에서 상속한 Codex 워크플로 검증은 `--codex-tooling`에 그대로 유지한다.

   예:

   - Python: `ruff`, `mypy` 또는 `pyright`, `pytest`
   - TypeScript: `eslint` 또는 `biome`, `tsc`, `vitest` 또는 `jest`
   - UI: 기본 모드의 빠른 컴포넌트 테스트와 `--regression`의 전체 브라우저 회귀검사

   요구사항:

   - 어느 cwd에서 실행해도 repo root 기준으로 동작한다.
   - secret 없이 실행된다.
   - 누락된 도구나 실패한 체크를 조용히 skip하지 않는다.
   - 일반 baseline은 가능하면 10~30초 안에 끝나야 한다.
   - 느리지만 offline에서 재현 가능한 애플리케이션 검사는 `scripts/verify --regression`에 둔다.
   - `.codex/`, Codex agent/skill, 오케스트레이터와 해당 테스트는 `scripts/verify --codex-tooling`에서 검증한다.
   - Claude Code 스킬과 에이전트는 `scripts/verify --claude-tooling`으로 검사한다.
   - `scripts/verify --focus tests/agy_login`은 대상만, `scripts/verify --regression --fast`는 표본을 검사한다. 전체 회귀가 필요한 경우 `scripts/verify --regression`을 실행한다. 적용 범위는 `config/regression.yaml`에서 관리한다.
   - sandbox나 네트워크가 필요한 외부 연동은 `scripts/verify --external`에 둔다. 이 모드는 production이나 실거래를 기본 대상으로 삼지 않는다.
   - 모든 전문 모드는 공통 fast preflight를 먼저 실행하지만, 전문 모드끼리는 서로를 암묵적으로 포함하지 않는다. 변경 영역과 task contract가 요구하는 모드를 각각 실행한다.

6. 요구사항 및 계획 산출물을 추적 가능하게 만든다.

   `.gitignore`를 조정한 뒤, 첫 제품 작업 전 다음 디렉터리를 프로젝트 기록으로 사용한다.

   - `goal-requirements/<goal-id>/sequence.md`: 여러 요구사항으로 나뉘는 목표의 실행 순서
   - `goal-requirements/<goal-id>/progress.md`: 목표 단위 진행 상태
   - `requirements/<requirement-id>/requirements.md`: 구현 전 요구사항 source of truth
   - `requirements/<requirement-id>/research.md`: 필요한 경우 기술 조사
   - `requirements/<requirement-id>/technical-design.md`: 필요한 경우 구현 설계
   - `requirements/<requirement-id>/decisions.md`: 작업 중 확정된 결정
   - `requirements/<requirement-id>/evidence.md`: 검증 및 리뷰 근거
   - `plans/<plan-id>/plan.md`: 승인된 실행 계획
   - `plans/<plan-id>/secondary_plan.md`: 상세 실행 계획
   - `plans/<plan-id>/reviews/*.md`: 계획 단계 리뷰가 필요한 경우의 리뷰 산출물

   이 파일들은 완료 보고서의 대체물이 아니라 제품이 왜 이렇게 만들어졌는지 추적하는 durable record다.

7. UI가 있는 프로젝트라면 `DESIGN.md`를 확정한다.

   UI, 브랜드, 앱 shell, 디자인 시스템, 사용자 경험이 의미 있는 프로젝트라면 `DESIGN.md`를 삭제하지 말고 실제 visual contract로 채운다.

   UI가 없는 라이브러리, CLI, 백엔드 전용 프로젝트라면 `DESIGN.md`를 삭제하거나 "not applicable" 이유를 문서화한다. `AGENTS.md`의 UI 관련 규칙도 프로젝트 현실에 맞춰 정리한다.

8. `scripts/init_worktree.sh`를 유지하고 필요한 setup을 추가한다.

   goal-requirements 구현은 해당 sequence/orchestrator 계약을 따른다. 템플릿은 `scripts/init_worktree.sh`를 제공하며, 이 스크립트가 target worktree preflight의 실행 소유자다.

   프로젝트별 setup이 필요한 경우 기본 검증 뒤에 추가한다:

   - generated client, local toolchain, git hook 등 새 worktree마다 반복 설정이 필요함
   - 일반 install 명령이나 `scripts/verify`만으로는 작업 가능한 상태가 되지 않음
   - repo 안에서만 끝나는 local-safe setup임

   계약:

   - idempotent 해야 한다.
   - 첫 번째 인자로 task worktree path를 받는다.
   - secret, machine-specific path, 외부 automation runtime state를 쓰지 않는다.
   - 실패하면 이유를 명확히 출력한다.

   기본 골격:

   ```bash
   #!/usr/bin/env bash
   set -euo pipefail

   worktree_path="${1:?usage: scripts/init_worktree.sh <worktree-path>}"
   # Validate that worktree_path is an isolated non-main task worktree.

   # Add only setup that every fresh task worktree needs after validation.
   ```

9. 환경 변수 정책을 정한다.

   - 실제 secret은 commit하지 않는다.
   - `.env.example`에는 필요한 변수명과 설명만 둔다.
   - secret-dependent 검증은 기본 `scripts/verify`나 `--regression`, `--codex-tooling`에 넣지 않는다. sandbox 또는 네트워크 연동이라면 `--external`에 두고 필요한 secret 이름만 문서화한다.
   - local path, 개인 계정 정보, 외부 자동화 상태는 문서나 fixture에 넣지 않는다.

10. 첫 요구사항 또는 첫 goal sequence를 만든다.

   작은 작업이면 `requirements/<requirement-id>/requirements.md`부터 시작한다. 여러 요구사항으로 나뉘는 목표라면 `goal-requirements/<goal-id>/sequence.md`와 `goal-requirements/<goal-id>/progress.md`를 만든 뒤, sequence에 listed된 모든 `requirements/<requirement-id>/requirements.md`와 기본 state 파일을 upfront로 작성한다. 실행은 첫 unchecked requirement slice부터 하나씩 진행한다.

   어떤 경로를 선택하든, 구현 전에 완료 조건과 verification evidence를 먼저 적는다.

11. 부트스트랩 완료를 커밋한다.

    첫 기능 구현 전에 최소한 다음이 커밋되어 있어야 한다.

    - 프로젝트화된 `README.md`
    - 프로젝트화된 `AGENTS.md`
    - 채워진 `VISION.md`
    - 조정된 `.gitignore`
    - 실제 baseline을 실행하는 `scripts/verify`
    - 필요한 경우 `DESIGN.md`, `.env.example`, `scripts/init_worktree.sh`

## Template Integrity Checks

클론 직후 다음 항목이 빠져 있으면 첫 기능 구현보다 템플릿 복원을 먼저 처리한다.

- `.codex/config.toml`이 현재 프로젝트에서 사용할 에이전트와 모델 정책을 설명한다.
- `.codex/docs/template_customization.md` 같은 템플릿 메타데이터가 필요하다면 현재 bootstrap 버전을 기록한다.
- `scripts/verify`가 tracked 파일만으로 실행된다. 검증 스크립트가 untracked 테스트나 로컬 파일에 의존하면 먼저 추적하거나 제거한다.
- `README.md`와 `AGENTS.md`가 현재 루트 구조를 기준으로 설명한다. 오래된 `main/...` 경로가 남아 있으면 실제 경로로 고친다.

## First Session

새 프로젝트에서 첫 에이전트 세션을 열 때는 다음처럼 시작한다.

```text
이 레포는 방금 템플릿에서 부트스트랩한 새 프로젝트야.
먼저 GETTING_STARTED.md, AGENTS.md, README.md, VISION.md, scripts/verify, .gitignore를 읽고,
부트스트랩 누락 사항을 찾아줘. 그런 다음 프로젝트의 방향성과 궁극적인 목표를 이해하기 위한 인터뷰 질문을 해줘.
아직 구현하지 말고 필요한 수정 체크리스트와 우선순위를 제안해줘.
```

부트스트랩 계약이 정리된 뒤에 첫 기능 요구사항을 작성하고 구현을 시작한다.

## Completion Criteria

첫 개발을 시작할 준비가 된 상태는 다음 조건을 만족한다.

- `AGENTS.md`에 남은 template placeholder가 없다.
- `.gitignore`가 실제 프로젝트의 durable artifacts를 숨기지 않는다.
- `scripts/verify`가 현재 스택의 안정적인 local baseline을 실행한다.
- `VISION.md`, `README.md`, 진행 상황 문서가 실제 프로젝트 상태를 설명한다.
- 초기 방향성 인터뷰 결과가 `VISION.md`와 `AGENTS.md`에 반영되어 있다.
- 요구사항 또는 goal-requirements 경로 중 하나가 선택되어 첫 작업의 source of truth가 만들어져 있다.
- `scripts/verify`가 통과하거나, 아직 구현 전이라 통과할 수 없는 이유와 다음 수정 작업이 명확히 기록되어 있다.
