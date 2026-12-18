---
name: closeout
description: Final hygiene and a local commit, only after current implementation review and evaluation have passed.
---

# Closeout

Use this skill when the parent agent has integrated the workstreams, the current implementation review is `PASS`, the latest post-implementation evaluation is fresh and `PASS`, and the user-authorized task is ready for local closure.

This skill does not review implementation quality, repair findings, expand scope, or create commit authority. Review verdicts and evaluation results are evidence; the parent agent accepts the integrated result, and the commit happens only within what the user authorized.

## Entry Conditions

- The implementation review (`reviewer`, optionally with `implementation-brake`) returned `PASS` with no unresolved material context, for the current candidate.
- The latest post-implementation evaluation is a fresh `PASS` for that candidate, with no unresolved acceptance-critical finding.
- A pre-plan contract review (`CONTRACT_SHIP`) never substitutes for the post-implementation evaluation.
- The user has authorized a local commit for this task.
- A stale, missing, contradicted, or non-PASS review or evaluation blocks closeout and returns control to the parent agent.
- A Task Orchestrator local workstream commit is evidence only; it does not replace final acceptance.

## Entry Contract

Gate ordering consumed by the evaluation gate (`verify_evaluation_gate_separation.py`). Gate ids such as `meta_*` are legacy identifiers: for them the parent agent's acceptance and the user's commit authorization are the decision, with no typed-decision artifact required. The `implementation_brake_evidence` gate is satisfied by a current implementation-brake PASS; `current_evidence_v2` is accepted when supplied but not required.

```json
{
  "schema_version": "closeout-entry-v1",
  "required_gates": [
    {
      "gate": "implementation_brake_evidence",
      "phase": "post_implementation",
      "required_verdict": "PASS",
      "must_be_fresh": true,
      "selection": "current_evidence_v2",
      "must_follow": null
    },
    {
      "gate": "separated_evaluation",
      "phase": "post_implementation",
      "required_verdict": "PASS",
      "must_be_fresh": true,
      "selection": "latest_round",
      "must_follow": "implementation_brake_evidence"
    },
    {
      "gate": "meta_completion_decision",
      "phase": "post_evaluation",
      "required_verdict": "ACCEPTED",
      "must_be_fresh": true,
      "selection": "current_typed_decision",
      "must_follow": "separated_evaluation"
    },
    {
      "gate": "meta_final_commit_decision",
      "phase": "closeout",
      "required_verdict": "AUTHORIZED",
      "must_be_fresh": true,
      "selection": "current_typed_decision",
      "must_follow": "meta_completion_decision"
    }
  ],
  "rejected_substitutions": [
    {
      "source_gate": "preplan_contract_review",
      "source_verdict": "CONTRACT_SHIP",
      "target_gate": "separated_evaluation"
    }
  ]
}
```

## Workflow

1. Confirm the review and evaluation results are current for the candidate.
2. Inspect `git status` and the intended diff. Preserve unrelated user-owned changes and refuse unsafe mixed staging.
3. Use `context-sync` only when active policy, workflow, requirement, terminology, or durable operating guidance changed.
4. For code work, optionally inspect the touched area for a small behavior-preserving refactor; run targeted checks after any refactor. Do not change accepted behavior or architecture during closeout.
5. Stage only intended files, inspect the staged diff, and create one descriptive local commit. Do not push, open a PR, merge, deploy, or update remote state.
   - For gitignored deliverables (for example under `requirements/*`), add files explicitly: `find <dir> -type f ! -path '*__pycache__*' -print0 | xargs -0 git add -f`. Never use a directory plus an exclude pathspec (`git add -f <dir> ':!…'` exits 0 but stages only already-tracked files), and never run `git reset -- $(…)` with a possibly empty substitution.
   - Before committing, confirm every intended path appears in `git diff --cached --name-only`.

## Verdicts

- `[CLOSED_COMMITTED]`: the local commit was created from current passing evidence.
- `[CLOSEOUT_BLOCKED]`: evidence, authority, verification, context sync, or staging isolation was unsafe.
- `[FOLLOW_UP_ROUTED]`: the current task closed and a separable follow-up was reported without expanding this task.

## Output

Report the current review and evaluation evidence, verification performed, context synchronization, refactor result, intended staged files, commit identifier, follow-up routing, and any blocker.

## Anti-Patterns

- Treating a review verdict, evaluation result, test run, or Arbiter opinion as commit authority.
- Re-reviewing or repairing inside closeout.
- Staging unrelated changes or using destructive cleanup to force a clean tree.
