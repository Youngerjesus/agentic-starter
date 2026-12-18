# Debug Report Templates

Use the local template for trivial or standard debugging. The Parent Debugger uses the hierarchical packet for complex, architecture-brake, or explicitly multi-agent debugging.

## Local Debug Report

```text
Symptom:
- What failed, where, and how it surfaced

Expected:
- What should have happened

Reproduced:
- reproduced / partial / not reproduced
- Exact method or evidence explaining the current limit

Evidence:
- Current logs, traces, diffs, commands, screenshots, or working-vs-broken comparisons

Tier:
- trivial / standard
- Evidence supporting the tier

Current hypothesis:
- One falsifiable cause, or none/not ready

Root Cause Claim Gate:
- not ready / passed / blocked with reason / architecture-brake

Next step:
- One experiment or verification action

Likely category:
- implementation defect / spec mismatch / test defect / environment or config drift
- observability gap / data issue / external dependency issue / unknown
```

## Parent Debugger Return Packet

Return this packet to the Claude Session Root at success, blocked, or inconclusive termination. It is not itself a user-facing response.

```text
Packet contract:
- SYSTEMATIC_DEBUGGING_HIERARCHY_V1

Symptom:
- Exact observed failure and first surfaced boundary

Expected:
- Observable expected behavior

Reproduction status:
- reproduced / partial / not reproduced
- Commands, inputs, environment, and current result

Evidence inventory:
- For each item: claim, source/command/artifact, observation, freshness, health
- Health: usable / missing / stale / partial / contradictory / unsourced / out-of-lens

Parent revalidation:
- For every material delegated claim: direct parent command/read, result, freshness, files/boundaries

Hypothesis space:
- Candidate, supporting evidence, competing evidence, falsifier, current disposition

Causal synthesis:
- Direct cause
- Deeper enabling cause
- Causal chain
- Masked downstream result
- Alternate-path result
- Architecture-brake result

Causal review verdict:
- no_material_objection / material_objection / inconclusive
- Findings and resolution state

Root-cause gate:
- passed / blocked:<reason> / architecture-brake
- Parent-owned rationale

Mutation-authority status:
- valid / invalid:<reason> / not requested
- Typed envelope: debug id, causal-gate revision/digest, authorized behavior/files, approval state, currentness
- Produced by Claude Session Root; Parent does not interpret authority

Fix result:
- not started / passed / failed / blocked
- Typed record: producer/worker identity, exact changed files, RED commands/observations, GREEN commands/observations, focused checks, handoff id, result

Verifier verdict:
- not started / PASS / FAIL / INCONCLUSIVE
- Typed record: producer/verifier identity, consumed handoff id, independent commands/observations, path coverage, verdict
- Fix-worker identity must differ from verifier identity and handoff ids must match

Remaining gaps:
- Unknowns, unavailable live/runtime evidence, monitoring, or required next action

Terminal status:
- success / blocked / inconclusive / non-reproducing / architecture-brake
- Downstream stage states remain not-started after an early terminal boundary; parent-return-packet is completed
- Architecture-brake mutation/fix/verifier values are not-applicable
```

## Evidence Rules

- Delegated reports are evidence inputs only; the responsible parent directly revalidates every material claim.
- Agent agreement, report count, substring hints, conversation memory, and path-only artifact references are not root-cause authority.
- A non-reproducing issue cannot produce a passed root-cause gate.
- Unresolved contradictions, reviewer objections, absent mutation authority, fix failure, or verifier `FAIL`/`INCONCLUSIVE` remain visible in the terminal packet.
- Every required packet field is non-null and must match its declared string/list/stage-sentinel kind; validate terminal-transition consistency before completing the packet stage.
- Optional `debugging/<debug-id>/` context is local supporting material only. State whether it was unused, usable, partial, stale, contradictory, unsourced, out of lens, or cleaned up.
