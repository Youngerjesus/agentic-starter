---
name: implementation-brake
description: Read-only implementation-quality review guideline for finding correctness, regression, failure-path, verification, and concrete complexity risks in a completed candidate. Prefer over engineering:code-review inside the requirement workflow.
---

# Implementation Brake

Use this specialist guideline when the parent agent or a delegated Task Orchestrator asks the registered generic `reviewer` to examine an implemented candidate. The Reviewer applies the general `review-guidelines` provenance and result contract while using this skill for implementation-quality depth.

References:

- `references/review-lenses.md`
- `references/implementation-brake-evidence-v2.schema.json` (optional)
- `scripts/validate_evidence.py` (optional)

## Boundary

This skill supplies review guidance only. It has no Agent dispatch, mutation, repair, arbitration, lifecycle, completion, evaluation, or repository acceptance authority. It does not select or invoke reviewers. The Reviewer is a read-only leaf and returns evidence to the caller that issued the review request.

A review result is not permission to edit. `CHANGES_REQUIRED` identifies evidenced work for the caller to evaluate against accepted scope. `NEEDS_CONTEXT` identifies missing authority or evidence. `PASS` means the reviewed candidate has no material implementation-quality finding under the current evidence; it is not final completion acceptance.

## Required Inputs

- A valid `review-request-v1` target and caller binding.
- Current implementation evidence and candidate/diff identity.
- Current verification output and git status.
- The accepted objective, scope, and affected contracts when supplied.
- Provenance-bound reconstructed context under `review-guidelines` when those fields are incomplete.

The review can start with incomplete objective, scope, or contract hints, but it cannot invent them. Candidate- or diff-derived scope authority requires `NEEDS_CONTEXT`.

## Workflow

1. Validate the review request and bind the candidate, caller, Reviewer role, and this exact guideline revision.
2. Reconstruct only missing context through read-only inspection.
3. Compare changed behavior against the original objective, accepted scope, affected public or persisted contracts, and current callers.
4. Inspect the implementation and tests for:
   - observable correctness and missing behavior;
   - regression and compatibility risk;
   - edge cases, errors, partial success, retry/recovery, and stale-state paths when relevant;
   - weak, missing, dishonest, or non-causal verification;
   - concrete security, performance, persistence, or integration risk;
   - for code that runs inside or beside a long-lived process: every point where the new work can delay, block or outlive the hot path (I/O or logging on start/stop paths, locks shared across threads or processes, another process opening the live store), gaps between a check and the act it guards, and cleanup that can touch files it does not own;
   - unnecessary rigidity or complexity only when it creates a demonstrated defect, regression, or proof gap.
5. Keep out-of-scope findings separate. Do not turn taste-only comments into required changes.
6. Return a `review-result-v1` with `PASS`, `CHANGES_REQUIRED`, or `NEEDS_CONTEXT`.
7. Optional: when a caller or separated evaluator explicitly asks for typed implementation-review evidence, emit an `implementation-brake-evidence-v2` artifact. It is not required for a review result.

## Integrated implementation perspectives

Apply Critical-only maintainability/obvious waste and the detailed shortcut/test-gaming/capability-bypass lenses in `references/review-lenses.md` within this basic review. No separate role is required. Inspect relevant risks proportionally, especially changed tests/fixtures and numeric targets. Dedicated performance, security and OAC obligations retain their own boundaries.

## Evidence v2 (optional)

Only when a caller supplies or requests it. The evidence artifact uses the exact closed schema in `references/implementation-brake-evidence-v2.schema.json`. It binds:

- current requirement identity and semantic hash;
- producer role `reviewer`, its agent revision, and this guideline path plus SHA-256;
- current implementation evidence, git status, verification output, review request, and review result digests;
- the terminal review verdict, verification status, provenance claim identifiers, blockers, and creation time.

Evidence v1 is invalid. Planning artifacts and digests are neither inputs nor prerequisites.

Canonical requirement-local artifacts are:

- `requirements/<requirement-id>/reviews/implementation-brake-request.json` — `review-request-v1`
- `requirements/<requirement-id>/reviews/implementation-brake-result.json` — `review-result-v1`
- `requirements/<requirement-id>/reviews/implementation-brake.json` — `implementation-brake-evidence-v2`

The v2 input digests bind the first two canonical files without adding path fields or planning prerequisites.

Validate with:

```bash
python3 .claude/skills/implementation-brake/scripts/validate_evidence.py \
  --artifact requirements/<requirement-id>/reviews/implementation-brake.json \
  --requirements requirements/<requirement-id>/requirements.md \
  --implementation-evidence <implementation-evidence-path> \
  --git-status <git-status-path> \
  --verification-output <verification-output-path> \
  --review-request requirements/<requirement-id>/reviews/implementation-brake-request.json \
  --review-result requirements/<requirement-id>/reviews/implementation-brake-result.json
```

The importable API is `validate_evidence_bundle(evidence_path, requirement_path, implementation_evidence_path, git_status_path, verification_output_path, review_request_path=None, review_result_path=None)`. It validates the typed request/result, recomputes all five input digests, requirement identity and semantic hash, producer/guideline hashes, verdict, and provenance coverage.

## Output Quality

Each finding must state the concrete broken or risky behavior, evidence, accepted-contract relation, scope relation, and outcome-preserving correction or evidence need. Prefer a reproducing test or direct observable proof over speculation. Reviewer agreement and severity labels do not strengthen a finding without independent evidence.

## Anti-Patterns

- Acting as an orchestrator or invoking any child Agent.
- Editing the implementation or starting a repair.
- Deciding whether an out-of-scope finding should expand the task.
- Treating this review as final completion or commit authority.
- Requiring every optional specialist lens regardless of the candidate's risk.
- Accepting prose, file presence, test count, or a single aggregate score as semantic proof.
