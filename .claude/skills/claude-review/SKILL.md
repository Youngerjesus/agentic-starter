---
name: claude-review
description: External headless Claude review adapter for Antigravity and other callers, with contained read-only execution and preserved compatibility and diagnostic bundles.
---

# Claude Review External Adapter

Use this skill when Antigravity or another external system needs to invoke Claude as a headless reviewer. This skill is an execution adapter only. The external root runs as the canonical Claude Review Orchestrator (CRO), while the caller retains scope, repair, acceptance, completion, and commit authority.

## Input Contract

The primary input is a non-empty natural-language Review Agenda. Supply it as the positional `review_request` argument or pipe it over standard input. If both are absent or blank, the command exits with code `2`.

A diff is optional context. The reviewer may inspect the current workspace when no diff is attached. An empty or fully filtered diff does not skip the review.

```bash
python3 .claude/skills/claude-review/scripts/runner.py \
  "Review this workspace. Focus on correctness and regressions."
```

Optional arguments:

| Argument | Purpose |
| :--- | :--- |
| `--diff-file`, `-d` | Make a filtered, secret-scrubbed unified diff available to CRO by file path with a per-file stat (inlined only when 8 KB or less). |
| `--task-name`, `-t` | Choose the contained attempt directory name. |
| `--output-dir`, `-o` | Override the attempt output directory. |
| `--ignore-file` | Add path filters for an explicit diff attachment. |
| `--json` | Print adapter execution metadata as JSON. |
| `--timeout` | Override the absolute contained-process timeout in seconds (default 1800). Leave cleanup time in any outer deadline. |
| `--schema` | Opt in to the bundled `schemas/finding_schema.json` compatibility output. Other schemas are rejected. |

## Execution Boundary

The adapter starts exactly one contained `claude -p` root process (`--output-format stream-json --verbose`) that is read-only: `--disallowedTools` removes `Edit`, `Write` and `NotebookEdit`, `--setting-sources ""` loads no user/project/local settings (so no inherited permission allow-list), `--permission-mode dontAsk` denies anything not pre-approved, and this skill's `scripts/quality_report.py` is explicitly pre-approved for `Bash`. No OS sandbox profile is applied; other `Bash` commands are not pre-approved and are denied by `dontAsk`. It loads `.claude/agents/claude-review-orchestrator.md` and passes its body (via `--append-system-prompt`), `external_model` and `effort` (Fable 5.2 High via `--model` / `--effort`) to the root. The external session applies the same pair to all inline review agents. Native Claude roles retain their own `model`. There is exactly one CRO owner; no generic root dispatches a second CRO. Set `CLAUDE_BIN` to override the `claude` executable.

The adapter launches CRO only. Subagent delegation uses the Claude Code `Agent` tool; the adapter defines the canonical read-only review roles inline with `--agents` from this repository's `.claude/agents/<role>.md` (absolute paths, so they remain available when the reviewed candidate is another repository): generic implementation review (`reviewer`), test review, OAC verification, security, performance, visual/reference fidelity, combined requirement conformance and goal outcome, and conditional scope arbitration. Each child definition also disallows `Agent`, so children cannot delegate further. It supplies the absolute canonical guidance directory (also granted with `--add-dir`), effective-test guideline and `review-guidelines/references/review-perspectives.md`. Configured availability does not launch a team; CRO selects children by the stage-based policy below. The caller's working directory remains the reviewed candidate.

At requirement completion review with an accepted applicable OAC, CRO owns the dedicated `oac-verifier` runtime-review handoff and reports its actual evidence/verdict and unmet observations. A general review or early contract approval cannot substitute for required runtime verification. Missing execution authority or evidence is disclosed rather than turned into invented PASS or an unsupported candidate-defect claim. Static and preimplementation reviews retain justified applicability and future-verification boundaries.

CRO selection is fixed and stage-based. A per-change review applies `implementation-brake`, solo for a simple low-risk change or with one `reviewer` for a non-trivial change. A requirement completion review calls one `requirement-outcome-reviewer`, plus `oac-verifier` when an accepted OAC applies. Other specialists run only when the agenda explicitly asks for them or the accepted contract requires that dedicated role. Each child assignment must explicitly preserve the inherited read-only boundary and forbid edits, further delegation, scope decisions, repair, and completion authority. Conditional scope-arbiter feedback remains advisory to the external caller.

A missing, malformed, or non-read-only canonical role (frontmatter without the CRO’s `external_model`, or without `model`, `effort` or a non-empty body, or without `Edit`/`Write` in `disallowedTools`) fails with `CLAUDE_CONFIGURATION_FAILED` and preserves an attempt bundle. Unsupported subagent configuration or CLI execution fails explicitly, with no retry through the superseded solo adapter. When an agenda requires independent evidence that cannot be obtained, the CRO must disclose the incomplete question and unmet evidence; a returned response does not imply that the required perspective ran.

The adapter preserves process-group containment, bounded startup/activity/progress/absolute timers, interrupt escalation, secret redaction, ignore filtering, and explicit failure reporting. It does not modify reviewed files.

## Static Quality Reporting

For an implementation candidate whose required reviews pass, CRO runs read-only static analysis before its acceptance recommendation. The shared adapter is `scripts/quality_report.py`:

```bash
python3 .claude/skills/claude-review/scripts/quality_report.py --project-root /path/to/candidate --scope src --scope .claude
```

The installed code-gardening helper runs Ruff, Radon and Pyright with a whole-run 45-second deadline; missing tools/helper, crashes, malformed output and coverage gaps remain explicitly incomplete. The adapter produces a compact report (<= 20,000 bytes) by default that discloses exact totals and omitted sample counts; selective detail can be queried on-demand via `--file`, `--function`, and `--rule` without reading raw diagnostics into model context. The adapter exits zero for advisory reporting; this is neither static quality PASS nor candidate approval. `--output` may save evidence only outside the reviewed source tree, and `--detail-output` may save full raw details outside the candidate. Temporary caches are external. `scripts/verify --claude-tooling` uses the same adapter in both execution paths under its existing cleanup/time bounds.

Agy's actual `import-review` PASS boundary scans the bound frozen snapshot, preserves the closed review bundle unchanged, writes `<review-evidence-stem>-static-analysis.json` (compact) and `<review-evidence-stem>-static-analysis-detail.json` (detail) beside round evidence and emits disposition, static status, report location and compact report on stderr for the importing caller. Non-PASS reviews retain their existing findings/decision path without analysis. Structural warnings and minor diagnostics do not request repair or another review generation. Confirmed major defects and existing agreed gate violations remain ordinary evidence-backed review findings; tool severity alone cannot establish either. Changed candidates require refreshed affected reviews and a new scan.

## Result Contract

Exit codes remain:

- `0`: the contained review completed and produced a non-empty valid response.
- `1`: execution, timeout, containment, authentication, stall, or output validation failed.
- `2`: CLI input or schema selection is invalid.

Each attempt preserves this diagnostic bundle:

- `metadata.json`
- `events.jsonl` (the root's stream-json events; `Agent` `tool_use` blocks record subagent dispatches)
- `stderr.log`
- `sanitized_diff.patch`
- `preflight_audit_log.json`
- `review_report.md`
- `review_findings.json` only when `--schema` is supplied and valid structured findings are returned

Relevant failures are `CLAUDE_CONFIGURATION_FAILED`, `CLAUDE_STARTUP_FAILED`, `CLAUDE_AUTH_FAILED`, `CLAUDE_STALL_CONFIRMED`, `CLAUDE_ABSOLUTE_TIMEOUT`, `CLAUDE_OUTPUT_INVALID`, and `CLAUDE_INTERRUPT_TIMEOUT`. The terminal stream-json `result` event decides completion: a non-success or `is_error` result is a failure (`CLAUDE_AUTH_FAILED` when the root reported `authentication_failed`), and a successful result without a non-empty review response is `CLAUDE_OUTPUT_INVALID`. With `--schema`, the bundled schema is passed as `--json-schema` and the result's `structured_output` is validated. A failure recorded after the terminal event (timeout, error, non-zero exit or cleanup) still fails the run, and the first failure reason is kept; a bundle file that cannot be written is `CLAUDE_BUNDLE_WRITE_FAILED`, and `metadata.json` is written last.

## Boundaries

- External callers provide the Review Agenda; this adapter does not decide user scope or final acceptance.
- The contained CRO and all of its evidence and feedback children are read-only. The CRO alone owns review synthesis and stopping; the caller owns acceptance.
- Findings are evidence for the external caller. They do not authorize repair, completion, or commit. Adapter completion means a valid response was returned, not that the reviewed candidate was approved.
- Positional/stdin input, optional flags, exit codes, redaction, containment, timeout/stall behavior, and result bundles are compatibility-sensitive.
- No fixed finding schema is required unless `--schema` is explicitly selected.

## Verification

```bash
python3 tests/claude/verify_claude_review_skill.py
```

When inherited Claude workflow contracts change, also run `scripts/verify --claude-tooling`.
