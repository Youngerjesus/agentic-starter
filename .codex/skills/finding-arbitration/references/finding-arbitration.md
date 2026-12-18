# Finding Arbitration

The semantic contract is `finding_arbitration_contract.toml`; this document is its operator-facing projection.

Review findings are hypotheses, not mutation authority. The Reviewer returns them to its authorized caller. Only the current Meta Agent or current delegated Task Orchestrator may create the implementation-stage typed trigger input, run the trigger, and conditionally invoke an Arbiter:

```bash
python3 .codex/skills/finding-arbitration/scripts/finding_arbitration.py trigger --input <trigger-input.json>
```

Arbitration is required when any finding is reported `critical`, the owning agent proposes reject or defer, the proposal adds a component or changes the threat model or product scope, reviewers conflict, repeated reviewers lack independent evidence, repair creates another finding, or a rejected finding reappears. A clean, non-conflicting path skips arbitration with a recorded structured reason. Obvious typos and directly reproduced simple contract violations do not trigger arbitration unless another trigger applies.

When triggered, cluster semantically duplicate findings and invoke the stage role with a 10-minute deadline:

| Stage | Role | Owner that retains final authority |
| --- | --- | --- |
| requirement | `requirement-finding-arbiter` | `requirement-clarifier` |
| implementation | `implementation-finding-arbiter` | current Meta Agent or current delegated Task Orchestrator |

Supply the original finding ids and evidence, the owner's proposed acceptance/rejection/defer rationale, accepted requirement and non-goals, current threat model, current Plan or implementation evidence when applicable, checkpoint id, and an input fingerprint. Reviewer count is not independent evidence.

Validate the returned JSON before using it:

```bash
python3 .codex/skills/finding-arbitration/scripts/finding_arbitration.py validate \
  --artifact <artifact.json> \
  --stage <requirement|implementation> \
  --role <role> \
  --requirement-id <requirement-id> \
  --checkpoint-id <checkpoint-id> \
  --input-fingerprint <sha256:fingerprint>
```

Only `FIX_MINIMAL` and `FIX_WITH_JUSTIFIED_COMPLEXITY` authorize a repair, and the owner must use the arbiter's bounded next action rather than automatically accepting the reviewer's proposed solution. `FINDING_VALID_BUT_SOLUTION_REJECTED` requires a smaller proposal before mutation. `COLLECT_EVIDENCE` blocks on evidence. `ESCALATE_TO_USER` blocks on the named user decision. Reject/defer dispositions must remain recorded with authority and evidence refs.

When authoritative inputs are missing or malformed, the arbiter returns the same exact result envelope with `overall_status: "BLOCKED_INVALID"` and `finding_clusters: []`. No other status may use an empty cluster list, and `BLOCKED_INVALID` may not contain adjudicated clusters.

A missing, timed-out, stale, malformed, or unresolved triggered arbitration uses `structured_blocked`; the conflicted owner may not self-approve a fallback. Arbitration is read-only advisory evidence. It does not own requirement readiness, implementation mutation, completion acceptance, or repository commit decisions. A Reviewer and an Arbiter never invoke another Agent.
