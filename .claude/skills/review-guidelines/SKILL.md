---
name: review-guidelines
description: Apply general read-only review guidance to a concrete target and return structured findings to the caller.
---

# Review Guidelines

Use this skill when a registered `reviewer` Agent receives a concrete review target from the parent agent or a delegated Task Orchestrator. It is a guideline package, not an Agent dispatcher, lifecycle gate, repair loop, or completion authority.

References:

- `references/effective-test-review.md` — test effectiveness guidance for the generic Reviewer and `testing-reviewer`.
- `references/data-claim-review.md` — numeric-claim checks (recompute, pitfalls, statistical caution) when the target rests on numbers.
- `references/review-perspectives.md` — risk/stage-based specialist selection for the authorized caller/CRO, OAC result handling, and missing-perspective reporting for leaf reviewers.
- `references/review-request.schema.json`
- `references/review-result.schema.json`
- `scripts/validate_review_artifact.py`

## Contract

- The Reviewer is a read-only leaf. It must not spawn an Agent, start repair, change scope, communicate as the user, accept completion, or commit.
- Caller-binding fields correlate the request and result. A direct request from the parent agent or a delegated Task Orchestrator is sufficient; no receipt or authentication proof is required.
- The request target is required. `objective`, `accepted_scope`, `affected_contracts`, and evidence hints may be omitted.
- Directly explore the current candidate: The reviewer inspects repository code, tests, and configuration directly and runs relevant test suites and validators directly on the candidate. Submitted evidence serves as an optional hint rather than a universal requirement.
- Missing context is investigated read-only from user authority, accepted requirements, current delegations, relevant code and callers, tests, interfaces, persisted data, UI, external contracts, verification results, and narrowly relevant documentation.
- Repository, candidate, diff, inference, or unknown evidence may describe observed behavior. They cannot create accepted scope or a user-reserved decision.
- Provenance is limited to historical events or unrepeatable executions; universal provenance packaging and evidence envelopes are not required for ordinary current candidate verification.
- Unknown context that can change scope, a product decision, or the verdict returns `NEEDS_CONTEXT`.
- The only verdicts are `PASS / CHANGES_REQUIRED / NEEDS_CONTEXT`.
- Findings are evidence. The caller decides whether to escalate them and owns accepting a modification, overall completion, or a repository commit.
- CRO may relay a bounded review under the original caller's authority and synthesize returned evidence. Preserve that caller binding; CRO coordination never gives a leaf dispatch authority or creates scope acceptance.

## Workflow

1. Read the review request (validate it with the optional script when a typed artifact is supplied).
2. Confirm request/result caller, consumer, task, and target correlation. Accept direct review requests from the parent agent or a delegated Task Orchestrator.
3. Read the target and supplied context. Identify missing objective, scope, contract, and verification information.
4. Directly explore the current candidate code, configuration, and tests. Run relevant tests and validators directly on the candidate; distinguish direct observations from prior authority.
5. Apply the requested guideline. Use a specialist guideline such as `implementation-brake` only when the caller selected it.
6. Report concrete findings with evidence, scope relation, recommended action, and residual risk.
7. Return the structured result to the caller without mutation or Agent dispatch.

## Review Standard

Prioritize observable correctness, contract conformance, regression, missing behavior, failure paths, and verification gaps. Add security, performance, data, UI, or developer-experience findings only when relevant to the requested target and evidenced risk. Do not turn style preferences into blockers.

When test sufficiency is material to the target, apply `references/effective-test-review.md` to assess whether tests distinguish accepted behavior from meaningful wrong behavior. Use relevant perspectives only; it adds no Agent dispatch or mutation authority and does not require every testing technique.

When the target's claim rests on numbers (an analysis, query results, a metric change, benchmark or eval figures, a chart, or a count used as completion evidence), apply `references/data-claim-review.md`: recompute a headline number, check the pitfall catalog and statistical claims, and map the outcome to the existing verdicts. Skip it when no numeric claim is material.

Apply `references/review-perspectives.md` to recognize material security, performance, visual/reference, shortcut, conformance, outcome, and accepted source-preservation questions. The caller/CRO chooses and dispatches specialists; the leaf Reviewer reports missing required perspectives without invoking agents. Do not request every registered reviewer, duplicate a covered question, or silently replace an explicitly required independent role with a general review.

For an implementation with an accepted applicable OAC, inspect its current dedicated OAC Verifier `runtime_review` result and original observations against the candidate and confirmed contract. Report actual `runtime_verdict`, evidence coverage, missing execution/samples/paths, and limits; early `OAC_SHIP`, process health, test passes or report formatting are insufficient. Required OAC review or observations that are missing, stale, unavailable, `NOT_RUN` or `INCONCLUSIVE` prevent PASS: retain known defects as `CHANGES_REQUIRED`, otherwise report the unmet verification as `NEEDS_CONTEXT`. Do not describe missing evidence alone as a demonstrated implementation defect. Contract-permitted Diagnostic WARN does not introduce a fatal gate; mandatory diagnostic reporting still applies. Static non-applicability must be justified, and requirement/plan review must not demand already-completed future runtime execution.

Mark a finding `out_of_scope` when it is real but outside the accepted task. Report it separately; do not expand the task or recommend immediate mutation without caller or user authority.

## Output

Return a structured findings result with a terminal verdict, evidence, scope relation, recommended action, and residual risk. A digest-validated JSON artifact is not required. When a caller or evaluation consumer asks for a typed `review-result-v1` object, it contains the request and target identity, caller and consumer bindings, Reviewer and guideline bindings, provenance, scope-authority and material-claim coverage, findings, residual risks, terminal verdict, and creation time.

Optional validation when a typed artifact is requested:

```bash
python3 .claude/skills/review-guidelines/scripts/validate_review_artifact.py request --artifact <request.json>
python3 .claude/skills/review-guidelines/scripts/validate_review_artifact.py result --artifact <result.json> --request <request.json>
```

Evaluation consumers use the same module's
`validate_result_bundle(result_path=..., request_path=..., requirement_dir=..., target_path=..., guideline_path=...)`
API. It requires the matching canonical requirement-local request/result pair
and rechecks current target and guideline digests. Because the generic v1
schema has no requirement identifier or time cutoff, this proves ownership by
canonical path and content freshness by digest; it does not prove a separate
timestamp-cutoff freshness claim.

Generate deterministic AC-010/AC-016 contract-harness trace evidence with:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 .claude/skills/review-guidelines/scripts/run_contract_trace.py \
  --output requirements/<requirement-id>/evaluation/reviewer-contract-trace.json
```

The generator executes the registered Reviewer request/result validators and read-only capability denial, snapshots repository tree state, and emits `reviewer-contract-trace-v1` cases with `case_id`, provenance, `mutation_count`, and `tree_change_count`.

## Anti-Patterns

- Agent dispatch or dynamic Reviewer fan-out from this skill.
- Reviewer-initiated arbitration, repair, Worker calls, or repeated review.
- Treating reviewer count, severity, or confidence as mutation authority.
- Inferring accepted scope from the implementation under review.
- Returning `PASS` when material context or provenance is missing.
- Replacing a requested behavioral or semantic proof with file presence or text matching.
