# GEMINI (<project-name>)

This repository is optimized for both Codex and Google Gemini / Antigravity AI agents.

## Core Directives for Gemini / Antigravity

1. **Constitutional Alignment**:
   - Strictly follow the core invariants in [AGENTS.md](AGENTS.md) and [VISION.md](VISION.md).
   - Maintain clean architectural boundaries, fail-closed assertions, and minimal blast radius across all implementations.

2. **Customizations, Skills & Teamwork in Antigravity**:
   - Skills come from `.claude/skills` (named in `.agents/skills.json`) plus `.agents/skills`, a committed folder of links to the skills that exist only in `.codex/skills` (`codex-review`, `codex-agy-teamwork`). `scripts/dev/sync_agents_skills.py` rebuilds the links; do not edit or delete them by hand. Skills conform to Antigravity skill specifications.
   - When executing procedural workflows (e.g. `tdd-workflow`), load and follow the corresponding skill's `SKILL.md`.
   - Subagents can be invoked via `invoke_subagent` or defined via `define_subagent` when multi-agent evaluation or separation of duties is required.
   - Any agent folders or temporary agent definitions created under `.agents/` for `/teamwork-preview` or multi-agent tasks are transient and MUST be deleted after the task is finished to prevent repository clutter.
   - When initiating Antigravity teamwork or `/goal` planning, all bootstrap and planning artifacts (`original_request`, project plan, `test_infra`, test readiness/scenarios, progress tracking, etc.) must be created and preserved under `.teamwork/<task-name>/`.
   - **Review & Finding Arbitration Topology**: Structural architectural changes, complex tasks, and multi-agent reviews should be audited through independent reviewer agents and guidelines. Final completion strictly requires finding arbitration / victory audit sign-off with zero hard-gate waivers.
   - **Mandatory External Codex Review Gate for Complex Tasks**: For complex Teamwork tasks (structural architectural changes, core workflow alterations, Depth >= 2), the external OpenAI Codex review supervisor (`.agents/skills/codex-review`) can be invoked during execution or before final gate evaluation (`evaluate-gate`) to conduct an independent programmatic audit of the implementation, architecture, and verification evidence.

3. **Testing & Verification**:
   - Offline verification: `scripts/verify` baseline.
   - Tooling verification: `scripts/verify --codex-tooling`.
   - Complete application regression: `scripts/verify --regression`.
