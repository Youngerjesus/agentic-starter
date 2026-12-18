# Systematic Debugging Gates

`orchestration-contract.toml` is the machine-readable authority for hierarchical role ownership, stage order, permissions, and fail-closed outcomes. This document explains how to execute that contract.

## Local Route Gates

Trivial and standard debugging remain local to the Codex Session Root.

### Investigation

Advance only when the exact symptom and expected behavior are captured, the issue reproduces, and current evidence locates the first meaningful divergent boundary. A non-reproducing issue remains open for reproduction or monitoring; it cannot produce a root-cause claim.

### Pattern Analysis

Advance only after comparing broken and working paths across relevant code, input, state, configuration, environment, dependency behavior, and order. Do not assume every issue is an implementation defect; test, contract, environment, data, observability, and external-dependency causes remain viable until evidence eliminates them.

### Hypothesis Test

State one falsifiable hypothesis, the minimum experiment, and the expected observation before running it. If the result is ambiguous or rejects the hypothesis, return to investigation. Do not modify production behavior as an experiment.

### Root Cause Claim

Advance only when the evidence explains the deeper enabling condition, checks the next masked boundary, covers meaningful alternate paths, rules on architecture-brake signals, and is current and directly validated by the responsible agent.

## Hierarchical Route Entry

Use the hierarchical route for `complex`, `architecture-brake`, or explicitly multi-agent debugging.

The Codex Session Root creates exactly one task-scoped `debug-parent-orchestrator`. The Session Root does not separately spawn that parent's investigation, review, fix, or verification children. With the Session Root at depth 0, the Parent Debugger at depth 1, and its children at depth 2, the route fits the configured `agents.max_depth = 3`.

The Session Root retains all user communication. It reports milestones or meaningful changes such as investigation completion, a blocked causal gate, mutation start, or verifier result. It does not promise updates on a timer.

## Stage 1: Investigation

The Parent Debugger defines the task-local hypothesis space before delegation and chooses the smallest useful fan-out. `child_roles` in the contract lists eligible roles, not agents that must all launch. Size work by unresolved hypotheses, independent boundaries, risk and evidence gaps; account for duplicate reads and coordination cost. Parallelize only independent questions. Keep dependent tracing sequential and reuse an existing child for a related follow-up.

Choose among the read-only `debug-direct-cause-explorer`, `debug-deeper-cause-explorer`, `debug-masked-failure-explorer`, and `debug-path-coverage-explorer` roles only for useful work within their declared lens. The Parent directly covers lenses that do not need a dedicated child. Invoke `debug-architecture-brake-reviewer` only when repeated fixes, hidden dependencies, shared state, moving layers, or recurring same-class failures make design instability plausible.

Coverage is mandatory; a separate agent for every lens is not. Before causal review, the Parent must have current evidence for direct/deeper cause, masked downstream failure, meaningful alternate paths and architecture-brake assessment, from its own work or selected children. Unassigned lenses cannot silently become omitted checks. Selecting fewer investigators never removes the single Parent, independent causal reviewer, mutation-authority check, sole fix worker, or independent post-fix verifier.

### Sizing and bounded expansion

Counts below illustrate useful work division, not minimums, quotas, or fixed teams:

- An obvious import error or one reproducible component failure stays with the Session Root; there are no investigation children.
- A hierarchical task with one uncertain boundary may need only one focused investigator while the Parent traces the causal chain and checks the other lenses. If direct Parent investigation resolves the questions, no investigation child is necessary; independent causal review still follows synthesis.
- A broader state/retry failure may justify two independent slices, such as upstream ordering and alternate retry entry paths. Add masked-failure or architecture investigation only when evidence gives it a distinct question.
- A large multi-boundary incident can use more investigators when each owns a separable hypothesis or boundary; available roles and concurrency are not reasons to fill slots.

Before adding a child or retry round, name the unresolved question, the decisive evidence sought, and a finite stopping bound appropriate to the task (for example, one targeted experiment, a limited number of follow-ups, or a time budget). Use the existing hypothesis space and return packet; do not create a new tracking artifact. Expand only if the expected evidence can resolve that question. Stop expanding when questions are resolved, attempts yield no new evidence, or the bound is exhausted. Return remaining gaps as blocked or inconclusive when required evidence is still absent; do not bypass the gate or launch every role by default.

Each child returns its lens, claim, observations, inspected sources/commands, competing explanation or falsifier, freshness, blockers, and evidence health. Health is evaluated per material evidence item; `usable` requires declared `current` freshness, while stale/invalid freshness and any stale, partial, contradictory, unsourced, or out-of-lens material item block the aggregate. A child does not declare root cause or authorize a fix.

Fail closed when reproduction is unavailable or material evidence is missing, stale, partial, contradictory, unsourced, or out of lens. The Parent may retry a bounded child check or request the smallest resolving experiment; it must not soften evidence health to advance.

## Stage 2: Parent Synthesis

The Parent Debugger normalizes child results as agreement, complement, conflict, or unsupported. It then directly reruns or rereads the material source/runtime evidence supporting every surviving causal claim.

Advance only when:

- material delegated evidence has current parent-owned revalidation
- competing explanations are eliminated or bounded by explicit evidence
- contradictions are resolved rather than averaged or decided by vote
- direct cause and deeper enabling cause form one coherent causal chain

If these conditions fail, return to investigation or produce a blocked return packet.

## Stage 3: Causal Review

After synthesis, the Parent invokes `debug-causal-synthesis-reviewer`. The reviewer attacks:

- direct cause presented as deeper cause
- viable competing explanations
- masked downstream failure
- alternate entry, actor, state, config, retry, resume, or re-entry gaps
- stale or merely delegated evidence
- ignored architecture-brake signals

The reviewer returns `no_material_objection`, `material_objection`, or `inconclusive`. This is a challenge verdict, not implementation approval and not a final root-cause declaration. A material objection or inconclusive result blocks the next gate until resolved with new parent-revalidated evidence and a fresh review when material.

## Stage 4: Parent-Owned Root Cause Claim Gate

The Parent alone decides the gate after considering the independent review. `passed` requires a current causal chain that explains why the direct failure became possible, covers masked and alternate paths, and does not hide a design instability.

Typical blocked outcomes include:

- `blocked:direct-cause-only`
- `blocked:masked-downstream-risk`
- `blocked:path-coverage-gap`
- `blocked:stale-or-delegated-evidence`
- `blocked:causal-review-rejected`
- `architecture-brake`

Do not report `root cause found` when this gate is blocked.

## Stage 5: Mutation-Authority Check

The Parent requests a typed mutation-authorization envelope from the Codex Session Root. Only the Session Root interprets the user's request. The envelope binds approval to the debug id, current causal-gate revision and digest, authorized behavior, authorized files, approval state, and currentness.

The fix worker validates the envelope and comparison context before writing: ids/digests are non-empty strings, gate revision is an integer but not a boolean, scopes are lists of non-empty strings, approval is exactly `approved`, and currentness is the boolean `true`. Scalar, malformed, absent, ambiguous, stale, mismatched, out-of-scope, inferred, or reviewer-supplied authority returns `blocked:mutation-not-authorized`. The Parent returns the causal findings and waits; it does not spawn a writer.

## Stage 6: One Fix Worker

After both gates pass, the Parent spawns `debug-fix-worker`. It is the only write-capable role in this topology and the only child allowed to change the bounded implementation/test files.

The worker must:

1. confirm the passed causal gate and validate the bound authorization envelope
2. create and observe a failing reproduction at the right layer
3. implement one minimum root-cause fix
4. rerun the reproduction and focused checks
5. return the typed fix record: non-empty string producer/worker identity and handoff id; list-of-non-empty-string changed files, RED/GREEN commands and observations, and focused checks; and result

Failure to reproduce before mutation, scope conflict, write conflict, or failed focused verification returns a blocked fix result. Do not launch speculative additional fix workers.

## Stage 7: Independent Verification

After a successful fix, the Parent spawns `debug-verifier`, which must have a different identity from the fix worker and consume the exact fix handoff id. The verifier does not require `spec.md` or `contracts.md`; it uses the original symptom/expected behavior, causal synthesis, typed fix record, changed code, reproduction, and relevant runtime/test evidence.

It independently reruns:

- the original reproduction
- focused regression checks
- relevant alternate-path evidence

It returns:

- `PASS`: reproduction and required focused/path checks pass with sufficient current evidence
- `FAIL`: the original failure remains, a regression is evidenced, or the fix contradicts the causal contract
- `INCONCLUSIVE`: required proof is unavailable, stale, partial, or contradictory

Its typed verifier record includes non-empty string producer/verifier identity and consumed handoff id, plus list-of-non-empty-string independent commands/observations and path coverage. A failed or blocked fix cannot hand off to PASS. Scalar-only `PASS`, malformed collections, identical worker/verifier identities, handoff mismatch, or missing evidence cannot pass. Only a validated `PASS` record permits a successful return packet. The verifier never edits failures.

## Stage 8: Parent Return Packet

The Parent returns the typed packet defined in `orchestration-contract.toml` for every terminal outcome: `success`, `blocked`, `inconclusive`, `non-reproducing`, and `architecture-brake`. Absent stage fields normalize to `missing`. At a blocking boundary, downstream investigation/review/fix/verification stages remain `not-started`, but the return-packet stage completes. The packet must contain every required field and its terminal status must exactly match the triggering transition.

The Session Root owns the final user response and progress narration. A return packet is internal evidence, not a user-facing message by itself.

## Fail-Closed Summary

| Condition | Boundary | Outcome |
|---|---|---|
| Non-reproducing issue | Investigation | Block root-cause claim and fix |
| Missing/stale/partial/unsourced evidence | Investigation or synthesis | Reinvestigate or blocked packet |
| Unresolved contradiction | Parent synthesis | Block causal review advancement |
| Material reviewer objection | Causal review | Resolve and re-review |
| Root-cause gate failure | Root-cause gate | No fix |
| Absent explicit mutation approval | Authority check | No writer spawned |
| Fix/reproduction failure | Fix worker | No verifier success claim |
| Verifier `FAIL` or `INCONCLUSIVE` | Verification | No completion claim |
