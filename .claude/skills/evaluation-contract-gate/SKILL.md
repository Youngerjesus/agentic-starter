---
name: evaluation-contract-gate
description: Create, validate, and enforce requirement-local evaluation contracts before Plan and run Plan-free separated Claude evaluation after implementation-brake before closeout.
---

# Evaluation Contract Gate

Use this skill for goal-requirements slices after Requirement Acceptance and before Plan, and again after a current implementation-brake Reviewer `PASS` and before closeout.

This skill does not grant Agent-call authority. Only the parent session or a current
Task Orchestrator delegation may call the leaf Reviewer. The single
generic Reviewer applies every selected evaluation lens and never calls another
Agent.

## Contract & Lifecycle

Every requirement needs `requirements/<requirement-id>/evaluation/contract.md` unless the human explicitly approves a structured skip (`evaluation/skip-approval.json`) for that specific requirement.

The evaluation contract lifecycle consists of three distinct machine-readable stages:
1. **DRAFT**: The author agent drafts criterion-specific evaluation rows selecting tailored evaluation lenses for each Acceptance Criterion.
2. **CONTRACT_VALID**: Deterministic structural validation confirms 100% 1:1 AC mapping ($\text{set}(AC_{contract}) \equiv \text{set}(AC_{requirements})$), valid lens enums, non-generic proof/commands, and a requirement hash that detects edits to the requirement after the contract was written.
3. **CONTRACT_SHIP**: Independent semantic review fulfills the Evaluation Review Obligations (EO-1 to EO-6); the author never approves their own contract (see Self-Approval Prohibition). The authoritative state is recorded in `evaluation/review-state.yml`.

The canonical validator is:

```bash
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py validate-contract --requirement-dir requirements/<requirement-id>
```

And to check the authoritative contract review state:

```bash
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py review-status --requirement-dir requirements/<requirement-id>
```

## Dynamic Evaluation Lenses Vocabulary

Instead of rigid boilerplate cloning of 6 metrics per AC, authors select one or more tailored evaluation lenses per criterion from the vocabulary:

- **Core Lenses**:
  - `CONTRACT`: Scope preservation, non-goals, user decisions, and anti-downgrade evidence.
  - `EVIDENCE`: Reproducible artifacts, logs, and verifiable trace binding.
  - `BEHAVIOR`: Real CLI, API, runner, or entrypoint behavior verification.
  - `REGRESSION`: Baseline protection, backwards compatibility, and unaffected flow proof.
  - `QUALITY`: Maintainability, structure, error-quality, and safety evidence.
  - `ANTI_GAMING`: Falsifiable assertions, anti-bypass proofs, and anti-weakening tests.
- **Optional Lenses** (select when the criterion calls for them):
  - `SECURITY`: Authentication, authorization, isolation, permissions, and threat mitigations.
  - `PERFORMANCE`: Latency, throughput, resource consumption budgets, and scalability.
  - `FAILURE_PATH`: Fail-closed behavior, error codes, fault injection, and recovery paths.
  - `COMPATIBILITY`: Migration paths, backward compatibility, and interface stability.
  - `UX`: User interaction clarity, responsiveness, and error messaging.
  - `DATA_INTEGRITY`: Consistency, atomicity, durability, and state verification.

**Invariant**: 100% of ACs from `requirements.md` must be present in `contract.md`. No AC may be dropped, omitted, or renamed.

## 6 Evaluation Review Obligations (EO-1 to EO-6)

For semantic approval (`CONTRACT_SHIP`), one independent generic Reviewer evaluates the obligations:

- `EO-1. AC Coverage Completeness`: 100% of ACs from `requirements.md` are covered without arbitrary narrowing.
- `EO-2. Proof Adequacy`: Specified evidence files and producer commands are objectively sufficient to prove that the AC is met.
- `EO-3. Pass/Fail Discriminability`: Pass/fail rules and critical conditions are sharp and distinguish genuine success from false passes.
- `EO-4. Anti-Gaming / Bypass Risk`: The verification design prevents gaming, mocks, tautologies, or bypassed validators.
- `EO-5. Requirement Fidelity`: The evaluation contract faithfully preserves original intent, scope, and non-goals without drift.
- `EO-6. Evaluation Feasibility`: The proposed verification commands and evidence generation are realistic, deterministic, and locally executable.

**Self-Approval Prohibition**: The author or implementer must not approve their own evaluation contract or evaluate their own implementation; evaluation is separated and independent. The gate rejects such results (`AUTHOR_SELF_APPROVAL_PROHIBITED` / `SELF_APPROVAL_FORBIDDEN`).

## Workflow

1. Run `init-contract --mark-ready`. Success means only `CONTRACT_VALID`; it never means Contract SHIP.
2. If a known nonzero verification result may be pre-existing, capture it before the episode with `capture-command-baseline --command-id <typed-id> --attribution-file <typed-json>`.
3. Run `prepare-contract-review`. It resolves contract producer references through code-owned policy, writes preparation records, and generates `dispatch-manifest.json`.
4. Call `record-dispatch-start` before dispatching the Reviewer.
5. The Task Orchestrator calls exactly one registered `reviewer`, which evaluates every scheduled obligation and the full disposition matrix without native fan-out.
6. Record that invocation with `record-contract-review-invocation --role reviewer --task-id <task-id>`, and persist its result with `persist-contract-review-result --role reviewer --task-id <task-id> --result-file <path>`.
7. Run `apply-contract-review`, which validates the review chain, checks the EO obligations, syncs `evaluation/review-state.yml`, and emits `CONTRACT_SHIP`.
8. Downstream processes inspect `review-status` to verify `CONTRACT_SHIP`.
9. During post-implementation review, after a current implementation-brake Reviewer `PASS`, run the physically separate, Plan-free `run-review` and `apply-result` flow under `evaluation/runs/`.

The operator golden path is:

```bash
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py init-contract --requirement-dir requirements/<id> --mark-ready
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py validate-contract --requirement-dir requirements/<id>
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py prepare-contract-review --requirement-dir requirements/<id>
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py record-dispatch-start --requirement-dir requirements/<id>
# Single generic Reviewer:
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py record-contract-review-invocation --requirement-dir requirements/<id> --role reviewer --task-id <task-id>
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py persist-contract-review-result --requirement-dir requirements/<id> --role reviewer --task-id <task-id> --result-file <result.json>
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py apply-contract-review --requirement-dir requirements/<id>
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py review-status --requirement-dir requirements/<id>
```

If review classifies the accepted requirement as defective, run `requirement-recheck`, route its durable handoff through requirement-clarifier, and do not prepare review again until fresh Requirement SHIP, regenerated contract, and regenerated obligations exist.

## Plan-Free Post-Implementation Evaluation

For ordinary current-candidate tasks, post-implementation evaluation evaluates the candidate directly via current test execution and independent review without demanding closed universal provenance packages (no prebuilt evidence envelope, AC ledger, or candidate code tree hash). Reviewers directly inspect the current candidate repository, configuration, and tests, and directly run relevant test suites and validators to reach their verdicts.

Fixed historical audit boundaries and unrepeatable or hazardous executions remain fully intact and preserved without mutation. Explicit source-preservation contracts also retain their accepted protections. For these historical or bounded preservation scopes, the closed input package workflow is retained:

`run-review` accepts a closed input package for bounded audit and preservation flows. Required inputs are exactly
`requirements`, `evaluation_contract`, `implementation_evidence`, `git_status`,
`verification_output`, and `implementation_brake_evidence`. The first two are
derived from `--requirement-dir`. `review_guidelines_evidence` is optional and
is supplied only when that review actually ran. When supplied, it must be the
canonical `reviews/review-guidelines-result.json`; the runner validates it with
`reviews/review-guidelines-request.json`, binds both to the current
implementation evidence and `review-guidelines/SKILL.md`, and fingerprints both
for freshness. `artifact_paths[]` is optional and limited to closed
`evaluation-supplemental-artifact-v1` acceptance evidence with digest- and
provenance-bound recursive dependencies.
The runner writes `input.md` as an index (repo-relative path, byte size, line count, plus a bounded tail for logs); artifact bodies are not embedded, and the evaluator reads them by range or grep. `run-review` stdout omits the large `freshness` block, which stays in `summary.json`; do not read `summary.json` into a prompt.

The canonical implementation-brake artifact is
`reviews/implementation-brake.json` with schema
`implementation-brake-evidence-v2`. Its producer is the registered `reviewer`
and binds the exact implementation-brake guideline and the current canonical
`implementation-brake-request.json` and `implementation-brake-result.json`.
Version 1 is rejected without a compatibility shim.

```bash
python3 .claude/skills/evaluation-contract-gate/scripts/eval_contract.py run-review \
  --requirement-dir requirements/<id> \
  --implementation-evidence <path> \
  --git-status <path> \
  --verification-output <path> \
  --implementation-brake-evidence requirements/<id>/reviews/implementation-brake.json \
  --claude-bin <path> \
  --round 1
```

Planning prerequisites (aliases `plan`, `plan_handoff`, `planning_snapshot`,
`implementation_plan`, `design_handoff`, and unknown prerequisites) are rejected, including inside supplemental artifact manifests.

The evaluator is a solo read-only process with native multi-agent support
disabled. Results are written under `evaluation/runs/<round>/`. To prevent runaway cost, a task is limited to two evaluator process invocations in total, including retries and all rounds; requests beyond the remaining budget are rejected before a process starts.

## Anti-Patterns

- Treating `CONTRACT_VALID` as independent semantic approval.
- Author self-approval or dropping, omitting or renaming accepted ACs.
- Adding planning prerequisites to the separated post-implementation evaluator.
