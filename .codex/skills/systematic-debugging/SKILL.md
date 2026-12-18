---
name: systematic-debugging
description: Use when encountering any bug, test failure, or unexpected behavior, before proposing fixes
---

# Systematic Debugging

reference @./references/orchestration-contract.toml
reference @./references/phase-gates.md
reference @./references/test-layer-selection.md
reference @./references/runtime-debugger.md
reference @./references/debug-report-template.md
reference @./root-cause-tracing.md
reference @./defense-in-depth.md
reference @./condition-based-waiting.md

Find and prove the deeper cause before attempting a fix. A crash site, consensus among agents, or a plausible patch is not a root cause.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. For a nontrivial local investigation, Root launches `investigation` while tracing evidence. In the hierarchical path the Parent Debugger owns companion scope and dispatch, with `investigation` alongside native explorers, `causal-review` alongside the causal reviewer, and `verification` alongside the native verifier (use a revision suffix for a changed candidate). The Session Root launches the command for the Parent if needed. The companion never replaces the causal gate, mutation approval, or verifier. Reuse the investigation for an approved cross-review.

## Iron Law

```text
NO FIXES WITHOUT ROOT CAUSE INVESTIGATION FIRST
```

## Route the Debugging Tier

Classify from observed evidence and reclassify when evidence changes:

- `trivial`: one singular, obvious syntax, import, or wiring error with no mixed or cross-boundary signal
- `standard`: one bounded component or test failure that can be investigated locally
- `complex`: multiple plausible causes, cross-boundary/state/recovery behavior, flaky or unclear reproduction, protected boundaries, or an explicit request for delegated investigation
- `architecture-brake`: repeated fixes, hidden dependencies, shared state, layer movement, or recurring same-class failure indicate design instability

Trivial and standard routes remain local to the Codex Session Root. Complex, architecture-brake, and explicitly multi-agent routes must use `SYSTEMATIC_DEBUGGING_HIERARCHY_V1` in `references/orchestration-contract.toml`: the Session Root creates exactly one task-scoped `debug-parent-orchestrator`, and that parent owns all task-local child agents. Do not flatten its children under the Session Root.

Choose investigation fan-out from the unresolved work, not the number of available roles. Small local tasks stay with Root, with a companion where a nontrivial cause needs independent analysis. In hierarchical tasks the Parent selects only useful independent investigation slices, covers the remaining causal lenses directly, and expands only for a named unresolved question within a task-sized stopping bound. Independent causal review and post-fix verification remain required; see the sizing guidance in `references/phase-gates.md`.

If the issue does not reproduce or already passes on rerun, preserve the current evidence and report the next reproduction or monitoring step. Do not claim root cause or open the fix gate.

## Ownership Boundary

The Codex Session Root exclusively owns:

- user-facing communication and the final response
- interpretation of explicit user mutation authority
- progress updates at milestones or meaningful state changes; on debugging longer than an hour, also the hourly progress report in `docs/rules/reporting.md`
- creation of exactly one Parent Debugger for each hierarchical debugging task

The read-only Parent Debugger exclusively owns:

- the task-local hypothesis space and child lifecycle
- parallel investigation assignment and evidence synthesis
- direct revalidation of every material delegated claim
- causal-review routing, root-cause gate, retries, stopping decisions, and the structured return packet

By workflow instruction, investigation children, causal reviewer, fix worker, and verifier must not spawn subagents; only the Parent Debugger owns task-local child lifecycle. This is an instruction-enforced policy, not a runtime capability denial. Investigation children, causal reviewer, and verifier are read-only. Only `debug-fix-worker` may write, and only after both a passed parent-owned root-cause gate and a current typed authorization envelope relayed by the Session Root.

## Workflow

For trivial and standard routes, use the local four-phase workflow:

1. Investigate: read the complete failure, reproduce it, locate the first divergent boundary, and trace backward.
2. Analyze patterns: compare working and broken paths across code, inputs, config, environment, and execution order.
3. Test one hypothesis: state the cause and falsifying experiment before running the smallest decisive check.
4. Implement only after the Root Cause Claim Gate passes: create a failing reproduction, apply one root-cause fix, then rerun focused and broader verification.

Use `tdd-workflow` when an automated failing test can honestly prove the behavior. If a hypothesis fails, return to investigation instead of stacking changes.

## Runtime Debugger

When a causal hypothesis needs live execution state, read `references/runtime-debugger.md` and use the Microsoft DebugMCP standalone tools for an authorized local reproduction. The Root (local route) or one Parent-designated owner (hierarchical route) controls the session; other agents must not interfere. Observe the first divergence with breakpoints and stepping, select the actual project interpreter/working directory, and stop the session before handing off. Runtime observation supplements the existing causal and approval gates.

## Hierarchical Workflow

For hierarchical routes, follow the typed stage order and fail-closed outcomes in `references/orchestration-contract.toml`. Detailed gate semantics and child lifecycle are in `references/phase-gates.md`.

The required order is:

```text
investigation
-> parent synthesis and direct evidence revalidation
-> independent causal review
-> parent-owned Root Cause Claim Gate
-> Session Root mutation-authority check
-> one debug fix worker
-> independent debug verifier
-> Parent Debugger return packet
```

Only the investigation lenses may fan out in parallel. The causal reviewer challenges the synthesis but cannot approve implementation or declare the final root cause. Mutation authorization is bound to the debug id, current causal-gate revision and digest, authorized behavior, and authorized files. The fix worker and verifier exchange typed evidence records through a handoff id; their identities must differ. The verifier returns `PASS`, `FAIL`, or `INCONCLUSIVE` without requiring `spec.md` or `contracts.md`.

Missing stage inputs normalize to the typed `missing` state rather than raising or skipping a gate. Missing, stale, partial, contradictory, unsourced, or out-of-lens material evidence; unresolved reviewer objections; absent mutation authority; fix failure; verifier failure; and non-reproduction all fail closed at their typed boundary.

## Root Cause Claim Gate

Before reporting root cause or implementing, prove:

- `direct vs deeper cause`: why the immediate failure became possible
- `masked downstream failure`: whether the first failure hides the next failing boundary
- `path coverage`: whether alternate actors, states, configs, entry, retry, or resume paths share the defect
- `architecture-brake`: whether the evidence calls for design reclassification instead of another patch
- `evidence quality`: current direct source/runtime evidence revalidated by the responsible parent

Delegated reports are inputs only. The responsible parent must directly revalidate material evidence; report count and agreement never substitute for proof.

## Output

Use `references/debug-report-template.md`. For hierarchical routes, the Parent Debugger returns every required field defined by the typed contract to the Session Root for `success`, `blocked`, `inconclusive`, `non-reproducing`, and `architecture-brake`. At an early terminal boundary, later work stages remain `not-started` while the return-packet stage completes. The Session Root translates that packet into user-facing progress and the final response.

Optional `debugging/<debug-id>/` material remains ignored, local-only supporting context. It is never an SSOT, policy clearance, mutation authority, progress truth, or root-cause evidence by path alone. Parent-owned summaries must record current claim, evidence, command or artifact, result, freshness, and affected files.

## Stop Conditions

Stop and return to investigation when you are guessing, changing several variables at once, relying on stale or delegated evidence, or proposing a patch you cannot causally justify. Stop local patching and reclassify when architecture-brake signals persist.

## Anti-Patterns

- Session Root flat fan-out for a hierarchical debugging task
- Child-agent consensus treated as causal proof
- Causal review, mutation, or verification started out of order
- Mutation authority inferred by the Parent Debugger or supplied by a reviewer
- Scalar approval, fix PASS, or verifier PASS without bound typed records and non-empty command evidence
- Multiple speculative writers or a verifier that repairs its own findings
- Root-cause or completion claims after a blocked, failed, or inconclusive gate
