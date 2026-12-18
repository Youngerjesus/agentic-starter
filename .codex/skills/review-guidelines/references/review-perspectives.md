# Review Perspectives and OAC Handoff

Use this guidance to identify distinct questions within the accepted review
agenda. The caller or CRO owns selection, dispatch and synthesis.
Generic Reviewer and specialist children remain read-only leaves: they return
evidence and missing-perspective needs, never launch another reviewer or repair.

Availability is not applicability. CRO selects reviewers by stage:

- Per-change review (one task's change or a repair round): CRO applies
  `implementation-brake` itself; a non-trivial change adds one `reviewer`,
  a simple low-risk change gets CRO solo review.
- Requirement completion review: one `requirement-outcome-reviewer`, plus
  `oac-verifier` when an accepted OAC applies.
- Every other role below runs only when the caller's agenda explicitly asks for
  that perspective or the accepted contract requires that dedicated role.

Preserve each selected role's stage, required inputs, output schema and
independence constraints. An absent optional technique or specialist does not
itself constitute an implementation defect.

| Material question / accepted boundary | Dedicated role or guidance | Selection and limits |
| --- | --- | --- |
| Per-change implementation quality and merge safety | CRO applying `implementation-brake`, plus one `reviewer` for a non-trivial change | Default per-change review. CRO verifies a repair directly and re-calls `reviewer` only for a non-trivial repair. The `implementation-brake` complexity lens covers critical maintainability and obvious waste. |
| General correctness, regression and failure paths outside the per-change review | `reviewer`, with the caller-selected `implementation-brake` guideline when applicable | Only when the caller asks. A generic review may combine applicable lenses; do not add a second general review without a distinct question. |
| Tests may accept a meaningful wrong behavior | `testing-reviewer`; `effective-test-review.md` | Inspect oracles, boundary/failure coverage and masked behavior. A missing testing technique alone is not a trigger. |
| Accepted runtime OAC needs independent operational evidence | `oac-verifier` | Required dedicated runtime review at requirement completion for an applicable accepted OAC; follow the handoff below. General review or contract-stage approval is not a substitute. |
| A concrete changed trust/security boundary | `security-reviewer` | Identify the actor, protected asset and accepted boundary change. |
| Evidenced latency, throughput or resource risk | `performance-reviewer` | Bind to the affected path and accepted budget/environment. Preserve Diagnostic versus Hard Gate classification. |
| User-visible hierarchy, spacing, state, clipping or responsiveness | `visual-qa-reviewer` | Use direct rendered evidence when required by the accepted UI contract. Do not call it for non-UI work or claim visuals from code alone. |
| Fidelity to a selected visual reference | `reference-fidelity-reviewer` | Supply the actual reference, current rendered result and accepted differences. A general visual review does not establish reference fidelity. |
| Critical-only maintainability and obvious waste | Basic `implementation-brake` lenses | Omit below-Critical suggestions. Scale-dependent performance risk stays with `performance-reviewer`. |
| Shortcut, test-gaming or capability bypass | Basic `implementation-brake` lenses | Inspect general behavior, invariants, changed tests/fixtures and original intent; no additional role or gate. |
| Exact conformance and real intended outcome | `requirement-outcome-reviewer` | One requirement-completion invocation; separate conformance and goal judgments, per-AC/per-outcome coverage and both causal directions. Overall PASS requires both dimensions. No mandatory second outcome review; concrete uncertainty or dispute may justify a bounded independent generic review with a goal lens. |
| Accepted source/reference preservation may be omitted or narrowed | Exact conformance and core goal outcome review | Inspect the original accepted sources and preservation criteria directly. Report concrete omissions or scope narrowing; preserve accepted boundaries. |
| Material review scope change, dispute, repetition or unjustified fan-out | `review-scope-arbiter` | Conditional advisory consultation outside the review team; it is not another vote or acceptance authority. |

Requirement-clarification, design, scenario and debugging companions retain their
owning skills' stages and triggers. Review their required results when relevant;
do not add them indiscriminately to implementation review or replace one stage's
required role with a similarly named implementation reviewer.

## Implementation OAC review

This handoff runs at requirement completion review.

1. Identify the accepted OAC and runtime scope from the requirements or accepted
   task contract. Do not infer applicability or thresholds from words, technology
   names, implementation convenience, or source examples. Static/mixed work keeps
   justified exclusions and appropriate direct checks.
2. CRO invokes `oac-verifier` with `mode: runtime_review` and
   `stage: post_implementation`. Supply original intent and any applicable User
   Intent, accepted ACs/OAC and confirmed metrics, the current candidate,
   execution/report conditions, substituted boundaries, accessible original
   observations and authorized safe verification scope. The Verifier independently
   executes or reconciles evidence; the implementer's PASS is only a claim.
3. Reuse a current independent result only when direct inspection establishes the
   same candidate, accepted contract, actual observations and required coverage.
   Disclose reuse. A changed threshold, candidate, input/run boundary or required
   observation invalidates affected conclusions; request the bounded fresh review.
4. Preserve the Verifier's actual `runtime_verdict`, checked versus unexecuted
   paths, evidence, anomalies and limits in synthesis. Early `OAC_SHIP` proves only
   contract adequacy; `OAC_NOT_APPLICABLE` needs a concrete accepted-scope reason.
5. An observed Hard Gate violation remains a finding. Missing execution,
   insufficient samples, unexercised required paths, unavailable independent
   verification or `NOT_RUN`/`INCONCLUSIVE` remain unmet verification; they do not
   automatically prove an implementation bug or permit acceptance on unrelated
   passing tests. A leaf Reviewer cannot PASS this unresolved obligation: return
   `CHANGES_REQUIRED` for known defects or `NEEDS_CONTEXT` for evidence limits.
6. A contract-permitted Diagnostic WARN is nonfatal when required evidence and
   reporting are complete. Do not hide its metric, upgrade it to a Hard Gate or
   weaken a confirmed invariant. Stronger evidence beyond the accepted OAC is an
   optional/new requirement, not an automatic blocker.

Requirement and plan review assess future execution/report adequacy, using the
owning stage's contract-review route where needed; runtime remains NOT_RUN.
Never demand already-executed product evidence merely to approve a future plan.

## External adapter boundary

The external adapter launches exactly one CRO. Canonical role configuration and
absolute guidance paths make bounded perspectives available across workspaces;
they do not launch a reviewer team. CRO alone invokes roles under the stage-based
selection above, receives their evidence and owns review synthesis/stopping. The original caller
retains scope, repair, acceptance, completion and commit authority. If a required
role cannot run, disclose the unverified question; never substitute a silent solo
approval or claim a child executed without its actual result.
