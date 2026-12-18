# Document Map

This document is the canonical navigation map for repository documents and durable workflow artifacts. `CLAUDE.md` defines the repository constitution and routes agents here; `GETTING_STARTED.md` is only for turning the template into a new project.

## Project Entry And Durable Contracts

- `README.md`: human-facing project entrypoint, onboarding, and workflow discovery.
- `CLAUDE.md`: always-loaded layer-0 guidance (project contract, approval, safety and evidence core, a table of contents into `docs/rules/`) for Claude Code and Codex.
- `AGENTS.md`: byte-identical copy of `CLAUDE.md` for Codex (`tests/verification/test_agent_guidance_parity.py` checks it).
- `docs/rules/{coding,delegation,efficiency,memory,monitoring,repo-layout,reporting,testing,verification}.md`: on-demand layer-1 rule details; `CLAUDE.md`'s table of contents says which task reads which file.
- `VISION.md`: final product direction, ultimate goal, principles, success criteria, and product constraints.
- `DESIGN.md`: visual contract and UI foundation source of truth when the repository has a meaningful UI, brand, or user-facing experience.
- `GETTING_STARTED.md`: one-time instructions for bootstrapping a new project from this template.
- `docs/document-map.md`: this canonical document and artifact map.
- `docs/skill-routing.md`: when to use a repository skill vs an overlapping synced plugin skill (`engineering:*`, `design:*`, `animatedwebs:*`).

## 프로젝트 코드와 작업 기록

- [프로젝트 모듈](../src/README.md)에서 제품 코드와 각 모듈의 사용법을 찾는다. 새 모듈은 개발자가 이 목록에 연결한다.
- [agy 로그인 보호](../scripts/agy_login/README.md)는 Neon이 사용하는 공용 도구다. `scripts/verify --focus tests/agy_login`으로 확인한다.
- [작업별 산출물](../.runtime/)은 담당 에이전트가 `.runtime/<작업이름>/`에 저장한다. 반복 작업은 날짜나 회차별로 구분한다. `git status --short --untracked-files=all -- .runtime/`으로 변경을 보고, `git ls-files .runtime/`으로 보존된 파일을 확인한다. 로그를 포함하므로 커밋 전에 민감한 내용을 검토한다.

## Ideas And Goal Sequences

- `ideas/`: pre-contract ideas, observations, and experiment candidates not yet accepted as requirements.
- `idea-results/`: evaluated idea outcomes, linked back to their source idea and resulting requirements, plans, code, tests, or evidence.
- `solution-refiner/<topic-slug>/<YYYY-MM-DD-HHMM>-review.md`: selected-solution refinement notes before design clarification; these are advisory records rather than accepted requirements or implementation approval.
- `goal-requirements/<id>/sequence.md`: ordered requirement slices and gate contract for a selected multi-slice goal.
- `goal-requirements/<id>/progress.md`: sequence-level status and next action.

## Requirement Artifacts

- `requirements/<requirement-id>/requirements.md`: accepted requirement-slice source of truth.
- `requirements/<requirement-id>/review-state.yml`: structured review status and artifact references.
- `requirements/<requirement-id>/reviews/post-ship-constraint-cost.*`: historical Codex advisory artifacts from the retired post-SHIP constraint-cost review; preserve these requirement-hash-bound records. The current workflow does not require this review; human decisions remain authoritative.
- `requirements/<requirement-id>/architecture.md`: optional system-level architecture design.
- User-selected standalone inputs: research, technical-design, or architecture artifacts are authoritative only when explicitly selected or supplied for the current requirement or Plan; they are not automatic requirements or stage state.
- `requirements/<requirement-id>/progress.md`: current gate, status, blockers, and next action.
- `requirements/<requirement-id>/decisions.md`: material decisions made while executing the requirement slice.
- `requirements/<requirement-id>/evidence.md`: verification, evaluation, and review evidence.
- `requirements/<requirement-id>/{scripts,tests}/`: requirement-specific tooling and focused regression tests.

## Plan Artifacts

- `plans/<plan-id>/plan.md`: accepted primary implementation plan.
- `plans/<plan-id>/secondary_plan.md`: accepted scheduler-sized detailed plan when required.
- `plans/<plan-id>/plan_handoff.toml`: accepted Plan-to-Impl handoff.
- `plans/<plan-id>/reviews/`: durable Plan-stage review artifacts when their review lenses apply.

## 작업과 실험 기록

- `experiments/`: 독립 실험 자료를 둘 기본 폴더다. 담당 에이전트가 실험별 자료를 저장하며 `git ls-files experiments/`로 보존된 파일을 찾는다. 빈 폴더도 `.gitkeep`으로 유지한다.
- [시스템 지도](system-map.md) → [모듈 목록](../src/README.md) → 각 모듈의 README와 구현으로 이동한다.
- [작업 기록](../.claude/skills/operation-loop/SKILL.md)과 [조회 명령](../.claude/skills/operation-loop/references/commands.md)은 목표, 가설, 결정, 결과와 평가를 잇는다. 승인 범위는 [메모리 규칙](rules/memory.md)을 따른다.
- [벤치마크 목록](../benchmarks/README.md)에서 세트별 재현 명령을 찾는다. [벤치마크 원칙](benchmark-principles.md)과 [탐색 절차](../.claude/skills/exploration-loop/SKILL.md)를 따른다. 요구사항별 `requirements/<id>/exploration-log.md`는 [기록 양식](../.claude/skills/exploration-loop/templates/exploration-log.md)으로 시작한다.
- [인수인계 절차](../.codex/skills/handoff/references/workflow.md)는 다른 세션에 건넬 문서와 발췌 범위를 정한다.
- [Neon 자문](../.claude/skills/neon-mode/SKILL.md)과 [설정](../.claude/skills/neon-mode/config.yaml)은 참여 스킬의 병렬 자문을 관리한다.

## Workflow Owners And Verification

- `.codex/skills/<skill-name>/SKILL.md`: workflow contract for a specialized skill.
- `.codex/skills/{architecture,system-design}/SKILL.md` and `.claude/skills/{architecture,system-design}/SKILL.md`: standalone ADR/architecture evaluation and end-to-end system blueprint skills; host-led with authorized Neon consultation, with explicit multi-model requests handled by `multi-model-consultation`. Design proposals do not authorize implementation.
- `.codex/skills/ai-agent-system-design/`와 `.claude/skills/ai-agent-system-design/`: 범용 AI 에이전트 시스템 전체 설계/검토 진입점. 설계 원칙과 정보 환경 설계·여섯 함정, Meadows 8관점·일반 복합 시스템 동학·조건부 독립 검토·명시적 3모델 runbook, systems_audit와 테스트, 공개 설계 예시와 적용 기준을 소유한다. Claude는 references/scripts/tests를 상대 링크로 공유한다.
- `.codex/skills/multi-model-consultation/` and `.claude/skills/multi-model-consultation/`: general explicit multi-model opinions/synthesis, shared CLI runbook and owning tests; both roots preserve their invoking model.
- [Agent Memory 외부 설치](../.claude/skills/agent-memory/references/installation.md)는 외부 패키지 준비, PostgreSQL 설정, 프로젝트 등록을 다룬다. [설치 스크립트](../.claude/skills/agent-memory/scripts/install)는 기본 실행 시 로컬 파일과 Python을 확인하며 `--apply`를 지정하면 설치한다.
- [Agent Memory 연결과 기록 예시](../.claude/skills/agent-memory/SKILL.md)는 Codex와 Claude Code의 공통 안내다. 프로젝트 문서는 Git에서 관리하고, 외부 DB를 연결한 경우에만 `am map --json`으로 등록 상태와 용도별 권한을 확인한다. [Operation Loop](../.claude/skills/operation-loop/references/commands.md)에서 작업·가설·결과 등록과 승인 방법을 찾는다.
- `.codex/skills/{brainstorm,metrics-review,product-strategy}/` and `.claude/skills/{brainstorm,metrics-review,product-strategy}/`: product skills adapted from the Anthropic product-management plugin: divergent idea generation before `problem-solution-fit`, the product metric tree and post-launch metric reviews against `VISION.md`, and capability comparison with roadmap ordering (positioning and messaging stay with `marketing`). Routing against the plugin is in `docs/skill-routing.md`.
- `.codex/skills/<skill-name>/{scripts,tests}/`: skill-specific deterministic validation and supporting tooling.
- `.performance/<task-name>/`: task-local performance search map, experiments, negatives, unexplored alternatives and stopping reviews owned by `performance-engineering`.
- `.codex/agents/`: repository-provided custom agent definitions (including `thinking-in-systems-architect` and `thinking-in-systems-reviewer`).
- `.codex/skills/agy-review/SKILL.md`는 두 호스트의 읽기 전용 외부 검토 절차다. `.claude/skills/agy-review/SKILL.md`는 Claude 배포용 사본이며 양쪽 검사에서 정본과 대조한다. Root가 `neon companion`으로 실행해 회차별 `result.json`과 `response.md`를 확인한다.
- `.claude/skills/<skill-name>/`: Claude Code port of the `.codex/skills/` workflow contracts and their tooling (`codex-agy-teamwork` -> `claude-agy-teamwork`, `codex-review` -> `claude-review`).
- `.claude/agents/<agent-name>.md`: Claude Code subagent definitions ported from `.codex/agents/` (model and effort defined per role).
- `.claude/agents/{task-orchestrator,worker,sonnet-worker}.md` and `.claude/skills/task-orchestration/SKILL.md`: nested Root -> task-orchestrator -> worker (Opus) or sonnet-worker (Sonnet 5.5, routine work) / claude-review-orchestrator delegation for approved implementation work.
- `.claude/rules/`: Claude Code copy of `.codex/rules/document_creation_rules.md`.
- `scripts/claude-agy-teamwork`, `tests/claude/`: Claude Code teamwork launcher and the repository-wide checks for the `.claude/` port.
- [보호 경로 설정](rules/protected-paths.md)은 Claude Code가 운영 파일을 실수로 덮어쓰는 일을 줄이기 위한 선택 사항이다.
- `.claude/settings.json` provides Claude Code defaults and the protected-path hook. `.mcp.example.json` is an optional example for local configuration.
- `scripts/verify`: fast, offline repository baseline; use `--regression` for the concrete application's complete offline suite, `--codex-tooling` for inherited Codex workflow verification, `--claude-tooling` for the Claude Code port under `.claude/` and `tests/claude/`, and `--external` for configured sandbox or network integrations.
- `scripts/dev/sync_agents_skills.py` maintains Codex-only links under `.agents/skills/`. `scripts/dev/check_src_readmes.py` checks the module index, headings and paths.
- `config/regression.yaml` and `scripts/verification/` own offline regression selection and execution. Use `scripts/verify --help` for focused runs and replay options.
- `scripts/verify*`: additional purpose-specific verification entrypoints required by a task contract when the canonical modes do not own that boundary.
- `scripts/init_worktree.sh`: isolated sequence-worktree preflight and setup entrypoint.
- `scripts/dev/worktree-setup.sh`: links heavy local dependencies (`node_modules`, `.venv`) from the main checkout into a fresh worktree; idempotent and never links secrets.
- `tests/`: repository-wide behavior and regression coverage.

## Supporting Context

- `contexts/`: task-supporting design, review, execution, or other contextual artifacts that are not a higher-authority contract by default.
