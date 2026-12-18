# Agentic Starter

Codex, Claude Code, Gemini와 Antigravity를 번갈아 사용해도 같은 요구사항과 검증 기준으로 개발할 수 있는 프로젝트 템플릿입니다. 공통 작업 규칙, 도구별 에이전트와 스킬, 로컬 검증 스크립트를 함께 제공합니다.

예를 들어 CSV 가져오기 기능을 만든다면, 먼저 에이전트와 중복 행 처리 기준을 정합니다. 합의한 동작을 요구사항으로 남기면 다음 세션에서 다른 도구로 구현하거나 같은 기준으로 변경 사항을 검토할 수 있습니다.

[시작 가이드](GETTING_STARTED.md) · [작업 흐름](docs/system-map.md) · [스킬 선택 가이드](docs/skill-routing.md) · [문서 목록](docs/document-map.md)

## 빠르게 시작하기

새 프로젝트는 GitHub에서 [이 템플릿으로 저장소 만들기](https://github.com/Youngerjesus/agentic-starter/generate)를 선택한 뒤 만든 저장소를 클론하세요. 템플릿을 먼저 살펴보려면 아래 명령으로 원본을 받습니다.

```bash
git clone https://github.com/Youngerjesus/agentic-starter.git
cd agentic-starter
```

기본 검사에는 Git, Bash, Python 3.12 이상이 필요합니다. 아래 명령은 프로젝트 루트에서 실행합니다. 모델 로그인이나 API 키 없이 검사할 수 있습니다.

```bash
python3 -m venv .venv
export PYTHON="$PWD/.venv/bin/python"
"$PYTHON" -m pip install "pytest>=8.4,<9" pytest-xdist PyYAML "jsonschema>=4.18,<5"
scripts/verify
```

마지막에 `4 ok, 0 failed`가 표시되면 기본 검사를 통과한 것입니다. 새 셸에서는 `export PYTHON="$PWD/.venv/bin/python"`을 다시 실행하세요. 일부 Antigravity 격리 테스트는 macOS 시스템 도구를 사용합니다.

## 도구별 설정

| 도구 | 먼저 읽는 문서 | 설정과 역할 |
| --- | --- | --- |
| Codex | [AGENTS.md](AGENTS.md) | [모델과 동시 실행 수](.codex/config.toml) · [에이전트](.codex/agents/) · [스킬](.codex/skills/) |
| Claude Code | [CLAUDE.md](CLAUDE.md) | [설정과 보호 경로 훅](.claude/settings.json) · [에이전트](.claude/agents/) · [스킬](.claude/skills/) |
| Gemini / Antigravity | [GEMINI.md](GEMINI.md) | [공유 스킬 경로](.agents/skills.json) · [Codex 전용 스킬 링크](.agents/skills/) |

사용하는 도구만 설치하고 인증하세요. 첫 실행 전에는 해당 도구의 모델 이름, 추론 강도, 동시 실행 수를 계정과 비용 한도에 맞추세요. 일부 스킬은 다른 도구의 파일을 참조하므로 숨김 디렉터리와 심볼릭 링크를 함께 유지하세요.

## 첫 작업을 맡기기

1. [VISION.md](VISION.md)에 사용자와 해결할 문제를, [기술 스택](docs/tech_stack.md)에 실행 환경과 테스트 방법을 적습니다.
2. `CLAUDE.md`에 프로젝트 이름과 공통 규칙을 작성하고 `cp CLAUDE.md AGENTS.md`로 동기화합니다. `GEMINI.md`의 프로젝트 이름도 바꿉니다. 기본 응답 언어는 한국어입니다.
3. 요구사항과 계획을 팀과 공유하려면 [추적 정책](GETTING_STARTED.md#first-rule)을 확인하세요. 기본 [Git 제외 목록](.gitignore)은 `requirements/`, `goal-requirements/`, `plans/`, `contexts/` 아래의 작업 기록을 제외합니다.

첫 세션에서는 이렇게 요청해 보세요.

> CSV로 고객 목록을 가져오는 기능을 만들고 싶어. VISION.md와 기술 스택을 읽고, 중복 행과 잘못된 이메일을 어떻게 처리할지 먼저 질문해 줘. 답변을 바탕으로 입력 예시와 예상 결과가 있는 요구사항 초안을 작성해 줘. 구현과 외부 모델 호출은 보류해 줘.

| 작업 | 관련 스킬 |
| --- | --- |
| 문제와 성공 기준 정하기 | [problem-solution-fit](.codex/skills/problem-solution-fit/SKILL.md) → [solution-refiner](.codex/skills/solution-refiner/SKILL.md) |
| 모호한 조건을 질문하고 요구사항 작성하기 | [grill-me](.claude/skills/grill-me/SKILL.md) → [requirement-clarifier](.claude/skills/requirement-clarifier/SKILL.md) |
| 테스트를 작성하고 실패 원인 조사하기 | [tdd-workflow](.codex/skills/tdd-workflow/SKILL.md) · [systematic-debugging](.claude/skills/systematic-debugging/SKILL.md) |
| 변경 사항 검토와 인수인계 | [Codex 리뷰](.codex/skills/codex-review/SKILL.md) · [Claude 리뷰](.claude/skills/claude-review/SKILL.md) · [handoff](.codex/skills/handoff/SKILL.md) |

## 검증 명령

| 명령 | 확인하는 내용 |
| --- | --- |
| `scripts/verify` | 변경 사항의 공백 오류, 공통 모듈 로딩, 스킬 링크, 모듈 문서 |
| `scripts/verify --regression` | 프로젝트의 전체 오프라인 회귀 테스트 |
| `scripts/verify --codex-tooling` | Codex 에이전트 설정, 스킬과 검증 도구 |
| `scripts/verify --claude-tooling` | Claude Code 에이전트 설정, 스킬과 검증 도구 |

새 앱의 테스트는 [검증 가이드](docs/rules/verification.md)에 따라 추가하세요. 스킬을 추가하거나 이름을 바꾼 뒤에는 `"$PYTHON" scripts/dev/sync_agents_skills.py`로 공유 링크를 갱신하세요.

## 선택 기능과 데이터 관리

- **외부 모델**을 쓰는 [Neon](.claude/skills/neon-mode/SKILL.md)과 [다중 모델 자문](.codex/skills/multi-model-consultation/SKILL.md)은 호출 전에 보낼 자료, 로그인 상태, 비용을 확인하세요.
- **Playwright MCP**가 필요하면 [.mcp.example.json](.mcp.example.json)의 실행 명령과 패키지 버전을 검토한 뒤 로컬 `.mcp.json`으로 복사하세요. 프로젝트 MCP 서버를 일괄 승인하지 않습니다.
- **[Agent Memory](.claude/skills/agent-memory/SKILL.md)**는 호환되는 외부 설치가 있을 때만 연결합니다. 서버, 데이터베이스, 세션 기록과 예약 작업은 포함하지 않습니다.
- **비밀값**은 로컬 환경에서 관리하세요. 공개 전에는 `git diff --cached`로 커밋할 파일을 직접 확인하세요. 리뷰와 로그인 테스트에는 마스킹 검사용 가짜 토큰이 들어 있습니다.

외부 자료의 출처와 라이선스는 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)에 정리했습니다.
