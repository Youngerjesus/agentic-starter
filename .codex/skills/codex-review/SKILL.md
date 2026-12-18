---
name: codex-review
description: External headless Codex review adapter for Antigravity and other callers, with contained read-only execution and preserved compatibility and diagnostic bundles.
---

# Codex Review External Adapter

Use this skill when Antigravity or another external system needs to invoke Codex as a headless reviewer. This skill is an execution adapter only. The external root runs as the canonical Codex Review Orchestrator (CRO), while the caller retains scope, repair, acceptance, completion, and commit authority.

## Input Contract

The primary input is a non-empty natural-language Review Agenda. Supply it as the positional `review_request` argument or pipe it over standard input. If both are absent or blank, the command exits with code `2`.

A diff is optional context. The reviewer may inspect the current workspace when no diff is attached. An empty or fully filtered diff does not skip the review.

```bash
python3 .codex/skills/codex-review/scripts/runner.py \
  "Review this workspace. Focus on correctness and regressions."
```

Optional arguments:

| Argument | Purpose |
| :--- | :--- |
| `--diff-file`, `-d` | Attach a unified diff after deterministic filtering and secret scrubbing. |
| `--task-name`, `-t` | Choose the contained attempt directory name. |
| `--output-dir`, `-o` | Override the attempt output directory. |
| `--ignore-file` | Add path filters for an explicit diff attachment. |
| `--json` | Print adapter execution metadata as JSON. |
| `--timeout` | Set the absolute contained-process timeout. |
| `--schema` | Opt in to the bundled `schemas/finding_schema.json` compatibility output. Other schemas are rejected. |
| `--engine` | `codex` (default) or `gpt-api`. The `CODEX_REVIEW_ENGINE` environment variable sets the default. |
| `--model`, `--max-usd`, `--dry-run` | `gpt-api` only (exit `2` with `codex`): model id, cost cap in USD (default `2.0`), save the first request body without calling the API. |

## Execution Boundary

The adapter starts exactly one contained `codex exec` root process with a read-only sandbox and `multi_agent` enabled. It loads `.codex/agents/codex-review-orchestrator.toml` and passes its canonical `developer_instructions`, model, and reasoning effort directly to the root through CLI configuration. There is exactly one CRO owner; no generic root dispatches a second CRO.

The adapter launches CRO only. It makes canonical read-only roles available by absolute configuration paths: generic implementation/test review, OAC verification, security, performance, visual/reference fidelity, combined requirement conformance and goal outcome, and conditional scope arbitration. It supplies the absolute canonical guidance directory, effective-test guideline and `review-guidelines/references/review-perspectives.md`. Configuration availability does not launch a team; CRO selects children by the stage-based policy below. The caller's working directory remains the reviewed candidate.

At requirement completion review with an accepted applicable OAC, CRO owns the dedicated `oac-verifier` runtime-review handoff and reports its actual evidence/verdict and unmet observations. A general review or early contract approval cannot substitute for required runtime verification. Missing execution authority or evidence is disclosed rather than turned into invented PASS or an unsupported candidate-defect claim. Static and preimplementation reviews retain justified applicability and future-verification boundaries.

CRO selection is fixed and stage-based. A per-change review applies `implementation-brake`, solo for a simple low-risk change or with one `reviewer` for a non-trivial change. A requirement completion review calls `requirement-outcome-reviewer`, plus `oac-verifier` when an accepted OAC applies. Other specialists run only when the agenda explicitly asks for them or the accepted contract requires that dedicated role. Each child assignment must explicitly preserve the inherited read-only boundary and forbid edits, further delegation, scope decisions, repair, and completion authority. Conditional scope-arbiter feedback remains advisory to the external caller.

A missing, malformed, or non-read-only canonical role fails with `CODEX_CONFIGURATION_FAILED` and preserves an attempt bundle. Unsupported native delegation or CLI execution fails explicitly, with no retry through the superseded solo adapter. When an agenda requires independent evidence that cannot be obtained, the CRO must disclose the incomplete question and unmet evidence; a returned response does not imply that the required perspective ran.

The adapter preserves process-group containment, bounded startup/activity/progress/absolute timers, interrupt escalation, secret redaction, ignore filtering, and explicit failure reporting. It does not modify reviewed files.

## OpenAI API Backend

`--engine gpt-api` sends the same agenda, sanitized diff (same ignore filtering and secret scrubbing) and canonical CRO instructions to one OpenAI model through the Responses API (`POST /v1/responses`; default `gpt-6.2-sol`, reasoning effort from the CRO role) instead of starting `codex exec`. Use it when Codex quota is unavailable. Chat Completions is not used because it rejects function tools together with reasoning effort for this model. Requests are stateless (`store: false`): each turn re-sends the conversation with the previous output items (including encrypted reasoning) echoed back, and the prompt estimate counts them. Reusable review instructions are the first developer message and stay at the start of every request.

```bash
python3 .codex/skills/codex-review/scripts/runner.py --engine gpt-api \
  "Review this workspace. Focus on correctness and regressions."
```

- Boundary: a single model with read-only tools only (`read_file`, `list_dir`, `grep`, `git_status`, `git_diff`, `git_log`) scoped to the working directory and the canonical guidance directory. Paths are resolved through symlinks; escapes, `.git` internals and secret files (`.env*`, `*.pem`, `*.key`, `id_rsa*`, credentials, secrets) are refused, ignoring case. Git runs a fixed argument whitelist with fixed `a/` `b/` prefixes and literal pathspecs; `git_diff` revisions must be commit refs or ranges (no `:` paths); each endpoint is resolved to an object id that `git cat-file -t` confirms is a commit, and only those ids reach `git diff`. Diffs, diff stats and status entries drop every file whose old or new name is a secret or `.git` path, and diffs drop `* Unmerged path` lines naming one; git-quoted names (non-ASCII, tabs, quotes) are decoded first and a name that cannot be decoded is dropped. A stat line whose name git shortened to `.../tail` is checked on the visible tail only, so it may remain with that tail and its change counts. Tool output is secret-redacted and size-capped. No command execution, so tests and `quality_report.py` cannot run.
- Self-inspection: the model is the reviewer itself and must read the workspace with these tools before reporting; the first request uses `tool_choice: "required"`, later turns `auto`, a forced final turn `none`. A run that completes with zero successful tool calls still exits `0` but sets `inspection_warning` in `metadata.json` (`tool_calls` counts every executed call, `successful_tool_calls` the ones that returned `ok`); the runner then prints one `WARNING: ...` line to stderr and `review_report.md` starts with a marked warning block.
- No native child agents: the model applies each required perspective itself; the response must end with a "Perspectives not run independently" disclosure listing each required perspective (for example `reviewer`, `requirement-outcome-reviewer`, `oac-verifier`) and execution step that could not run. A gpt-api review is never a substitute for a required independent child result.
- Limits: about 20 turns; 8,000 output tokens per tool turn and 32,000 for the final answer turn (reasoning included; `metadata.json` `limits` shows both); 1.5M total tokens; 16 tool calls per turn (further calls get a refusal). A tool turn cut short by its output cap still runs any tool calls it carries; without calls, the next turn is forced to answer with the final cap. A cut-short final turn is `GPT_API_OUTPUT_INVALID`. `--timeout` is the overall deadline, also checked per tool call and per file in grep walks; each git process gets at most min(20 s, time left), never below 1 s; a regex grep runs in a child process killed after at most 15 s. A request whose estimated prompt exceeds 260K tokens is never sent: the oldest tool results are truncated first, else the run stops with `GPT_API_BUDGET_EXCEEDED`.
- Known limits: the prompt estimate (half a token per ASCII character, one per other character) is deliberately high but not a strict upper bound. `git_status` and `git_diff` cover the whole repository even when the working directory is a subdirectory of it.
- Cost guard: the estimate reserves the default 30-minute cache write rate for the whole prompt and the output rate for the turn's output cap, priced from the `PRICING` table in `scripts/gpt_api_backend.py` with its source. A tool turn is sent only while the actual spend plus its worst case plus a final turn's worst case (at the prompt grown by the tool turn's output cap) stays within `--max-usd` and the total-token cap; otherwise that turn is forced to answer without tools. When the first prompt cannot afford one tool turn plus one final turn, the run fails with `GPT_API_BUDGET_EXCEEDED` before any request (a dry run too) and names the minimum budget (`minimum_budget_usd` in `metadata.json`; about $0.43 for a 2.8K-token first prompt), so the budget never forces a review that skipped inspection. A forced final turn truncates the oldest tool results to fit the remaining budget, else `GPT_API_BUDGET_EXCEEDED` before the request. `--max-usd` must be a finite number greater than 0 (else exit `2`). A malformed API response ends as `GPT_API_OUTPUT_INVALID` with a bundle. Per-turn and total usage and the estimated cost are in `metadata.json`.
- Key: `OPENAI_API_KEY` from the environment, else the repository `.env` (in a worktree, then the main checkout's `.env`). It is never printed and is scrubbed from every bundle file, nested ones included; a file that cannot be scrubbed is deleted (else truncated, else the whole bundle is removed), listed in `scrub_removed_files` / `scrub_unremovable_files` and on stderr, and the run fails with `GPT_API_SCRUB_FAILED` (an earlier failure reason is kept).
- `--dry-run` writes `request_body.json` into the bundle, exits `0` with status `DRY_RUN`, and needs no key.
- `--schema` adds a line asking for a JSON object to the user message, which every request re-sends.

## Static Quality Reporting

For an implementation candidate whose required reviews pass, CRO runs read-only static analysis before its acceptance recommendation. The shared adapter is `scripts/quality_report.py`:

```bash
python3 .codex/skills/codex-review/scripts/quality_report.py --project-root /path/to/candidate --scope src --scope .codex
```

The installed code-gardening helper runs Ruff, Radon and Pyright with a whole-run 45-second deadline; missing tools/helper, crashes, malformed output and coverage gaps remain explicitly incomplete. The adapter produces a compact report (<= 20,000 bytes) by default that discloses exact totals and omitted sample counts; selective detail can be queried on-demand via `--file`, `--function`, and `--rule` without reading raw diagnostics into model context. The adapter exits zero for advisory reporting; this is neither static quality PASS nor candidate approval. `--output` may save evidence only outside the reviewed source tree, and `--detail-output` may save full raw details outside the candidate. Temporary caches are external. `scripts/verify --codex-tooling` uses the same adapter in both execution paths under its existing cleanup/time bounds.

Agy's actual `import-review` PASS boundary scans the bound frozen snapshot, preserves the closed review bundle unchanged, writes `<review-evidence-stem>-static-analysis.json` (compact) and `<review-evidence-stem>-static-analysis-detail.json` (detail) beside round evidence and emits disposition, static status, report location and compact report on stderr for the importing caller. Non-PASS reviews retain their existing findings/decision path without analysis. Structural warnings and minor diagnostics do not request repair or another review generation. Confirmed major defects and existing agreed gate violations remain ordinary evidence-backed review findings; tool severity alone cannot establish either. Changed candidates require refreshed affected reviews and a new scan.

## Result Contract

Exit codes remain:

- `0`: the contained review completed and produced a non-empty valid response.
- `1`: execution, timeout, containment, authentication, stall, or output validation failed.
- `2`: CLI input or schema selection is invalid.

Each attempt preserves this diagnostic bundle:

- `metadata.json`
- `events.jsonl`
- `stderr.log`
- `sanitized_diff.patch`
- `preflight_audit_log.json`
- `review_report.md`
- `review_findings.json` only when `--schema` is supplied and valid structured findings are returned

Relevant failures are `CODEX_CONFIGURATION_FAILED`, `CODEX_STARTUP_FAILED`, `CODEX_AUTH_FAILED`, `CODEX_STALL_CONFIRMED`, `CODEX_ABSOLUTE_TIMEOUT`, `CODEX_OUTPUT_INVALID`, and `CODEX_INTERRUPT_TIMEOUT`. A terminal event without a non-empty review response is `CODEX_OUTPUT_INVALID`. A failure recorded after the terminal event (timeout, error, non-zero exit or cleanup) still fails the run, and the first failure reason is kept; a bundle file that cannot be written is `CODEX_BUNDLE_WRITE_FAILED` (`GPT_API_BUNDLE_WRITE` for `gpt-api`), and `metadata.json` is written last (`gpt-api` rewrites it after its post-bundle steps, or removes it when that rewrite fails). The `gpt-api` engine uses `GPT_API_CONFIG` (role, model pricing, key or cap missing/invalid), `GPT_API_AUTH` (HTTP 401/403), `GPT_API_TIMEOUT`, `GPT_API_OUTPUT_INVALID` (malformed, empty, refused, `incomplete` (for example `max_output_tokens`) or schema-invalid response), `GPT_API_BUDGET_EXCEEDED` and `GPT_API_HTTP_ERROR` (other HTTP or network failure after bounded retries, or a response carrying an `error` object). `--json` output names the `engine`; `events.jsonl` holds one event per API turn and per tool call.

## Boundaries

- External callers provide the Review Agenda; this adapter does not decide user scope or final acceptance.
- The contained CRO and all of its evidence and feedback children are read-only. The CRO alone owns review synthesis and stopping; the caller owns acceptance.
- Findings are evidence for the external caller. They do not authorize repair, completion, or commit. Adapter completion means a valid response was returned, not that the reviewed candidate was approved.
- Positional/stdin input, optional flags, exit codes, redaction, containment, timeout/stall behavior, and result bundles are compatibility-sensitive.
- No fixed finding schema is required unless `--schema` is explicitly selected.

## Verification

```bash
python3 tests/codex/verify_codex_review_skill.py
```

When inherited Codex workflow contracts change, also run `scripts/verify --codex-tooling`.

The single requirement-outcome-reviewer returns separate conformance and goal-outcome judgments; overall success requires both dimensions. No second mandatory outcome reviewer or duplicate generic review is added. Concrete uncertainty or dispute may request a bounded independent generic review with a distinct goal lens.
