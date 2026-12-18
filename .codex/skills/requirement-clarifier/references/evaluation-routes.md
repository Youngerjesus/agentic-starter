# Evaluation route, review obligations and security relevance (requirement-clarifier)

Read from `SKILL.md` "Evaluation Contract Route Decisions" before the final response of every requirement-clarifier run.

## Evaluation Contract Route Decisions

Classify the selected handoff with this typed route before final response. Goal bootstrap, Goal resume, and a user-selected direct Plan handoff continue past Requirement `SHIP` through the canonical `evaluation-contract-gate`. Design, decision, and ordinary standalone clarification record the gate as not required until Plan is actually selected.

| route | gate_status |
| --- | --- |
| goal_bootstrap | required |
| goal_resume | required |
| direct_plan | required |
| design | not_required_until_plan_selected |
| decision | not_required_until_plan_selected |
| standalone | not_required_until_plan_selected |

For a required route, write `requirements/<requirement-id>/evaluation/review-obligations.yml` after relevance decisions and Requirement `SHIP`, before invoking `evaluation-contract-gate`. Bind every decision to the accepted requirement semantic hash. Do not generate the contract or approve its semantics here; the canonical gate owns generation/lifecycle validation and its registered reviewer owns semantic approval.

## Review Obligations Projection

The persisted projection uses one row for every minimum lens. Replace each decision enum with exactly one value, cite accepted AC/section sources, and provide rationale/evidence. The file is `schema_version: review-obligations-v1` with `requirement_id`, `requirement_semantic_hash` (the accepted hash, `sha256:` prefix allowed) and `decisions`, an object keyed by lens (`security`, `performance`, `ux`, `devex`) whose each value has exactly `decision`, `source_refs` (a non-empty list of accepted AC/section refs), `rationale_evidence` and `registered_role`; the `lens` column below is the key, not a field. A `required` lens names `reviewer` (the only role the validator `evaluation-contract-gate/scripts/eval_contract_lib/review_model.py` accepts; the lens goes in that reviewer's instructions) and a `not_required` lens names `none`; `blocked_ambiguous` blocks finalization rather than inventing a route. Do not add other rows: the validator rejects any extra key unless the file uses the full EO-1..EO-6 set it defines instead.

| lens | decision | source_refs | rationale_evidence | registered_role |
| --- | --- | --- | --- | --- |
| security | required \| not_required \| blocked_ambiguous | accepted AC/section refs | relevance decision evidence | reviewer \| none |
| performance | required \| not_required \| blocked_ambiguous | accepted AC/section refs | relevance decision evidence | reviewer \| none |
| ux | required \| not_required \| blocked_ambiguous | accepted AC/section refs | relevance decision evidence | reviewer \| none |
| devex | required \| not_required \| blocked_ambiguous | accepted AC/section refs | relevance decision evidence | reviewer \| none |

## Security Review Relevance

Classify the security lens as `required` only when the accepted requirement introduces or changes a concrete security boundary involving authentication or authorization; secrets, credentials, sessions, or tokens; personal, financial, or otherwise protected data; execution of untrusted input; external input reaching a security-sensitive sink; or an existing trust boundary or security invariant.

`not_required` is the normal decision when the accepted requirement does not introduce or change one of those boundaries. Use `not_required` when security appears only as a general quality attribute or best practice, the concern depends on a hypothetical future deployment model, the requested behavior lacks only optional defense in depth, or an unchanged pre-existing security behavior is merely adjacent to the work.

Do not infer `required` from security-related words, file names, technology choices, or the mere presence of external input. Classify the accepted semantic change, not substrings or surrounding implementation that the requirement leaves unchanged.

Every `required` decision must cite the affected acceptance criterion and identify the concrete security boundary, how the accepted requirement changes it, the relevant actor or untrusted input, and the protected asset or sensitive operation. General security benefit, reviewer preference, or a possible future risk is insufficient evidence.

Use `blocked_ambiguous` only when the accepted requirement leaves unresolved a user-owned decision that determines whether a concrete security boundary changes. Do not use it merely because no threat model was supplied when the accepted change does not affect a security boundary. Do not invent missing security scope to avoid a `not_required` decision.
