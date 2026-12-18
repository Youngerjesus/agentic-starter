# requirements.md body template

Read from `SKILL.md` section 7 (Finalization) before drafting or updating any `requirements/<requirement-id>/requirements.md`. The front matter (exactly five keys) stays in `SKILL.md`; the document body below it follows this template in this order; which sections are required is set by `SKILL.md` §2 Required fields and the Requirement Quality Gate.

```markdown
# <Feature Name>

## Readiness Status

Ready | Risky but usable | Blocked

## User Story

<As a [specific user], I want [capability] so that [benefit]; one story per distinct user or job. The benefit names the outcome, not the feature.>

## Problem / Intent / Outcome

## Alternatives Considered

- Ultimate goal: <owner's words quoted, or `hypothesis:` when inferred>
- Requested mechanism: <what the owner asked for>
- Alternatives: <each alternative mechanism with a one-line tradeoff; include reuse of existing capabilities when feasible>
- Recommendation: <KEEP_REQUESTED | ASK_OWNER | ESCALATE_PSF, with one-line reason | none (skipped or unavailable)>
- Owner choice: <choice and date | `no owner question` (KEEP_REQUESTED) | `skipped: <reason>` | `step-back unavailable: <reason>`>
- Raw output: <reviews/goal-stepback.md | none (skipped or unavailable)>

## Acceptance Criteria

- **AC-001 — <Name>**:
  - <Actor, trigger, input, precondition, observable outcome, and concrete artifact/threshold produced (How-agnostic)>
  - Verification: <Reproducible test command or verification method>

## Out of Scope / Avoid

### Avoid (Anti-goals / Absolute No-Go)
- <Forbidden shortcuts, architectural anti-patterns, unacceptable side-effects, or behavioral compromises>

### Non-goals (Out of Scope)
- <Excluded features, future enhancements, or out-of-scope deliverables>

## Success Metrics

<If this requirement is meant to move a `VISION.md` success metric, name that product metric. No product metric value, leading or lagging, is a criterion here; its movement is reviewed after launch by `metrics-review`. At requirement level only the correctness of the metric's recording may be judged, through the OAC "Product metric recording" observation.>

### Success Metrics Architecture
| Metric Name / State or Quality Criterion | Type (Hard Gate / Diagnostic) | Target Threshold / Expected Condition | Causal Link to Objective | Anti-Gaming & Verification Artifact |
| :--- | :--- | :--- | :--- | :--- |
| <Metric or state/quality criterion 1> | Hard Gate | <Threshold or explicit condition> | <Why this observation causally proves objective> | <Anti-gaming rule & inspectable evidence> |
| <Metric or state/quality criterion 2> | Diagnostic | <Threshold or explicit condition> | <How this observation indicates progress or quality> | <Independent verification method> |

## Failure Condition

## Edge Cases

## Constraints

## Implementation Scope Boundaries

- Every planned or implemented change must map to an accepted Acceptance Criterion, a Contract Preservation obligation, or a documented necessary implementation dependency.
- Changes that do not map to one of those authorities remain outside the current implementation unless the user explicitly approves the expansion.
- Accepted requirement-specific expansion guardrails:
  - <Specific guardrail or "No requirement-specific guardrail needed beyond the baseline mapping rule">
- Allowed implementation discretion preserved by those guardrails (Search Freely):
  - <Explicitly preserve agent's freedom over problem decomposition, tool usage, algorithm exploration, internal refactoring, and code structuring as long as outcome thresholds and Avoid boundaries are honored>


## Contract Preservation

- Original user intent:
- Interpreted requirement:
- Narrowing risk:
- Confirmed interpretation changes:
- Strict targets:
- Flexible clauses:
- Priority rule:
- Allowed deviations:
- Disallowed downgrades:
- Requested behavior / artifact:
- Execution boundary:
- Required evidence level:
- Known capability gaps:
- Allowed substitutions:
- Disallowed substitutions:
- Downgrade approval rule:

### Decision trace

One row per owner decision; see the skill's Decision Trace section. Re-read against the owner's words before the first review and after the last review's fixes.

| Owner's words, quoted (and decision id) | Behavior the owner gets | ACs / OAC / constraints |
|---|---|---|
|  |  |  |

## Decomposition Decision

- Status: not_proposed | awaiting_human_decision | returned_for_revision | revised_pending | approved_split | approved_unsplit
- Proposed slices and boundaries:
- Preserved strict targets:
- Human decision evidence:
- Residual handoff risk:

## Iteration Policy

State `Not applicable: single-pass requirement` when this requirement is not intended for a long-running Codex goal.

### Continue when

### Stop when

### Ask user when

### Checkpoint cadence

## Decision Boundaries

Sorted by the skill's Owner Approval Test.

### Agent may decide

- <Root default: choice — reason every test question is no>

### User must confirm

## Verification Method

- Apply the Whole-Artifact Domain Behavioral Lens: record domain role/purpose, realistic whole-artifact execution scenarios and scope, justified observable invariants with applicability conditions, and observation/pass-fail methods, or explain why no meaningful behavioral invariant applies. Distinguish scenario-specific expected activity from invariants and state substituted external boundaries and verification limits. This is a verification plan, not a claim of completed execution.

### Operational Acceptance Contract (OAC)

- Applicability by requirement/AC: applicable runtime outcomes, or justified non-applicability and the appropriate direct checks.
- Requirement → Observable → Metric/State/Quality Criterion → Accepted Target/Invariant → Runtime Evidence → Verdict mapping, referencing authoritative `Success Metrics` definitions and confirmed targets.
- Scenarios and execution: purpose, initial state/inputs, environment, actual paths/exposure, window/workload, minimum samples, termination, substitutions and limits.
- Observations: applicable/excluded input, process, output, quality, failure, recovery, and invariants with reasons; Positive Expectation / Negative Invariant / Quality Boundary; Hard Gate / Diagnostic; relevant quantitative measurement definitions or direct state/semantic assessment criteria, and exercised paths.
- Future execution/report obligation: agreed destination, execution conditions, each observation's requirement/purpose, accepted expectation, actual result, original evidence, verdict and limits; relevant units/samples/denominators/statistics, all applicable areas, anomalies and overall runtime verdict. Missing evidence, required sample shortfall and unexecuted paths cannot PASS.
- Independent verification handoff: implementer executes/observes/compares/reports; verification owner invokes OAC Verifier `runtime_review` / `post_implementation` for direct execution or original-evidence reconciliation. Contract review is `NOT_RUN` for runtime and proves no execution.

## Evidence Reviewed

- Record each source-backed claim as a structured evidence row:
  - source_type:
  - location_or_reference:
  - extracted_fact:
  - confidence:
- If evidence is missing or unavailable, mark it as `insufficient` with the exact gap and what would change without it.

## Artifact Handoff Contract

Include this section when requirements cross agent/runtime boundaries.

- producer role:
- consumer role:
- artifact path or path-producing rule:
- artifact purpose:
- failure classification:
- verification method:

## Ambiguity / Readiness Summary

- Not applicable: deep-interview gate not used.
- Depth used:
- Final ambiguity:
- Target ambiguity:
- Unresolved readiness gaps used to score ambiguity:
- Mandatory gates:
  - Non-goals explicit:
  - Decision boundaries explicit:
  - Pressure pass completed:
  - Closure audit passed:
- Residual risk:

## Assumptions

## Recommended Next Step

- design-consultation | architecture | direct implementation plan | problem-solution-fit | solution-refiner | scenario-brake | grill-me
- Reason:

## Planning Handoff

When `requirements/<requirement-id>/architecture.md` exists with `Status: Confirmed by owner`, the plan and the implementation read it and keep its "What the plan inherits" section.

Before writing the final Codex plan or starting implementation, read this requirements document and treat it as the product requirements source of truth only when this document was created or updated in the current planning session, or when the user explicitly selected this exact document for reuse. If the implementation plan conflicts with these requirements, pause and reconcile the conflict before editing code.

Preserve the handoff bridge:

- Do not repeat already-satisfied requirement discovery by default.
- Do preserve intent, non-goals, decision boundaries, acceptance criteria, verification method, and residual risk.
- Do preserve accepted OAC metrics/invariants, execution/sample conditions, reporting and independent runtime review as completion obligations; do not replace them with component tests or a code-complete claim.
- Do preserve `Implementation Scope Boundaries`; proposed plan or implementation work that cannot be mapped to an AC, Contract Preservation obligation, or documented necessary dependency requires user approval before inclusion.
- Do not let the next planning or implementation agent silently turn an assumption into a product decision.
- If residual risk is non-trivial, the next skill must either reduce it or carry it explicitly into its own plan/review artifact.

## Open Questions
```
