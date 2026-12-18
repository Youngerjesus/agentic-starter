# Root production administration

Moved from `SKILL.md` (2026-11-14 guideline compaction). Read only when `SKILL.md` points here.


### Root idle production conversation handoff

For repeated current-provider failures such as truncated parent records, Root
may run `prepare-handoff` at an idle, unpublished repair `PRODUCING` boundary.
This administrative command does not dispatch a provider or start a Watchdog.
It requires exact expected round, pre-handoff revision, conversation, predecessor
and current live workspace digest. Obtain the live digest with the Harness
candidate identity function; an arbitrary directory checksum is not equivalent.
The task lock covers validation and atomic round-state replacement.

The Harness validates the predecessor snapshot, review/decision lineage, every
carried obligation, scope, task/workspace identity, and existing reframe bindings.
All WORK execution units must have valid closure or already-bound abandonment
evidence, with a fresh read-only process observation proving no owned or canonical
workspace process remains live. Missing, partial, uncertain, stale or malformed
evidence rejects the transition. Unbound publication artifacts also reject it.
Historical attempts do not contain durable round identifiers: their logs explain
the incident but are not retrospectively asserted to belong to a particular round.
Root's exact current-state instruction authorizes this idle boundary.

One `production_handoff` context in `round-state.json` preserves the original
conversation/revision, config bindings, live digest, reframe ref, obligation and
review-history bindings. Only the current conversation becomes pending (`null`).
Prior rounds, provider evidence, reframe bytes, candidate files and all obligations
remain intact. The reframe is validated against that preserved original context,
including the narrow legacy revision rule; it is never rewritten for the successor.
No candidate, finish, review generation or finding decision is created.

This bounded transition supports one handoff per round, where the original
conversation equals the settled predecessor's conversation and the round has no
previous handoff marker. An exact prepare replay while still idle `PRODUCING` is
idempotent and never resets a successor that has already initialized. Other
conversation histories require separate Root recovery; do not edit durable state.

Then `resume` (without `--new-conversation`) launches WORK in the same canonical
workspace and requires native Boost through the
current parent finish/ACK, parent background-task and local process gates, with original transcript fallback. Quiescence and lineage are rechecked
before dispatch. A `HANDOFF_START` operation is reserved before starting a pending
successor; its observed init atomically binds the new conversation and clears that
reservation. A crash before durable init leaves an unknown operation and fails
closed rather than creating another conversation. Escalate that exact state to
Root; no automatic retry or manual state reset is supported. After durable init,
a failed WORK resumes the exact successor, preserving partial producer work.
A successor that produces the predecessor digest submits that candidate with
an unchanged-candidate warning and fresh independent CRO review. Unknown operations and interrupted publication
remain blocked. Record any Root reframe before preparing handoff; post-handoff
reframe writes are rejected before creating evidence.

```bash
scripts/claude-agy-teamwork prepare-handoff --task-id TASK \
  --expected-round N --expected-revision REV \
  --expected-conversation OLD_CONVERSATION \
  --predecessor-digest PREDECESSOR_SHA256 --live-workspace-digest LIVE_SHA256
# Task Orchestrator then runs the provider in the background with one background `watch`:
scripts/claude-agy-teamwork resume --task-id TASK
```

### Root production reframe

Host-scope edits during `PRODUCING` go through this reframe on an idle round, not
direct edits; see `references/finish-internals.md`, Host and snapshot warnings.

Root may append one `production-reframe.json` to an unpublished `PRODUCING`
round with an existing bound conversation and no active round operation. In a
repair round, the predecessor remains required and the input covers every carried
finding as before. In
round 1, the predecessor, carried findings, repair obligations, and completed
review history must all be empty; the existing provider check must establish
closed, quiescent execution before recording the reframe. The input contains only
a human directive and one outcome statement for every carried finding, so round 1
uses `"finding_outcomes": {}`. It is not a finding decision and cannot resolve or
replace historical repair obligations.

The evidence binds the task, round and pre-reframe revision, current live digest,
predecessor, conversation, canonical workspace identity, scope, prior repair-
obligation content digest, goal digest, completed-review history digest, and any
interrupted-provider abandonment receipts. The recorded live digest is immutable
provenance for the reframe moment; later partial producer edits may evolve the live
digest without replacing that evidence or blocking same-round, same-conversation
retry. Producer retry still requires an unpublished `PRODUCING` round and exact
round, conversation, workspace, predecessor, goal, scope, obligation, and history
lineage. An
exact replay is idempotent; changed input or stale bindings fail closed. Reframing
does not create a round, workspace, conversation, candidate, review, or generation.
Subsequent producer prompts use the superseding directive plus any carried finding
outcomes and omit the older mechanism-prescriptive obligation text. Round 1 resumes
the same conversation through provider-native Boost; the reframe does
not waive later external or full-requirements acceptance.

Evidence written by the immediately preceding reframe implementation may omit both
`goal_digest` and `review_history_digest`. Producer resume accepts only that exact
legacy omission, with all other fields exact, the evidence digest still bound, the
current task goal loaded from durable task configuration, and the unchanged
predecessor-ending review history at exactly the post-record revision. One missing
field, mismatched present values, extra fields, lineage drift, or byte tampering fails
closed. Compatibility reading never rewrites or migrates the historical evidence.

An interrupted provider registry is never discovered as mutation authority, deleted,
or rewritten by reframe. Root explicitly supplies exactly one registry path, its
current byte digest, unit ID, and direct PID/start identity. The Harness accepts only
that exact `ACTIVE` registry inside the task's provider evidence. Before recording
reframe, a read-only inventory counts unresolved `ACTIVE` registries: zero permits a
no-binding reframe, exactly one requires all five exact bindings, and more than one
fails closed without changing state, registries, or receipt paths. The inventory is
detection only and never selects mutation authority. The exact reconciler verifies every
recorded owned PID/start identity is absent, and appends an `ABANDONED_UNKNOWN`, non-
quiescent receipt bound to the original registry digest. PID reuse with a different
start identity counts as absence; a still-live exact identity or any observer
failure rejects the operation without writing a receipt. Other registries remain
untouched.

The provider environment is marked as non-administrative, and reframe is also
rejected when invoked from inside the canonical workspace. Agy cannot use its WORK
invocation to mutate reframe state.

`abandon-provider` exposes the exact interrupted-provider reconciliation independently
of reframe, including an initial unpublished round with no repair predecessor.
Root supplies `--task-id`, `--expected-round`, `--expected-revision`,
`--expected-conversation`, and all five `--abandoned-*` bindings shown above.
It requires an idle unpublished `PRODUCING` round and rejects provider or canonical
workspace callers, stale bindings, and other unresolved ACTIVE registries. Out-of-scope
workspace entries never block abandonment: the result lists them as
`out_of_scope_entries` so TO decides whether to `recover-generated` them or leave them.
Fresh read-only process observation must prove both every recorded exact identity
and any unrecorded process in the canonical workspace absent before appending the
existing `ABANDONED_UNKNOWN`, `quiescent:false` receipt. It changes no registry,
round, task, workspace, or conversation and never manufactures finish evidence.
Exact replay verifies the original receipt and bindings. Fresh WORK with native
Boost in the same round/conversation is permitted only for the exact historical
Root-approved missing-outcome exception described in the finish contract, after
`resume` revalidates its receipt, ACTIVE registry and fresh full process absence.
An unsettled native outcome without a finish whose attempt carries an exactly bound
abandonment receipt is historical evidence, not a pending invocation: after a fresh
full quiescence proof the next WORK is a fresh `/boost` dispatch, never a stream
continuation of the abandoned attempt (see the one-shot recovery continuation below). Missing or
interrupted stream output alone is not a finish; current original transcript evidence
can establish an actual completed finish and its acknowledgement.
Repair-round reframe additionally requires a predecessor before any receipt is written.

### Dead harness-parent reconciliation

A normal WORK run always closes its execution unit (`CLOSED` plus a quiescent closure
receipt) before persisting `agy.stdout.ndjson`. An `ACTIVE` registry with neither a
closure nor an abandonment receipt therefore means the harness parent itself was killed
mid-run. At the start of every `run`/`resume`/`repair` dispatch, inside the task lock and
before quiescence checks, and on demand through
`reconcile-dead-provider --task-id TASK`, the Harness inventories
`provider-evidence/work-*` for an idle unpublished `PRODUCING` round. An attempt is dead
only when every recorded owned identity is absent and one fresh full process snapshot
shows no live process in the canonical workspace; a live, reused-but-matching, or
unobservable process fails closed with no evidence written.

While a WORK run is in progress the Harness appends each redacted record to
`agy.stdout.partial.ndjson` with the same redaction as the final stream; the partial
file is removed once the unchanged final `agy.stdout.ndjson` is written. The pending
outcome also records the validated conversation. The JSON result classifies every attempt:
- `RECOVER_FINISHED`: the observed finish still binds the current candidate and source
  scope, its conversation was recorded and a redacted stream (final, partial or
  projection) was persisted. The unit is closed observation-only and the normal
  `recover-finish` settles that stream under its unchanged rules; dispatch returns its
  result.
- `RECOVER_CONTINUED`: every other dead attempt receives the exact `ABANDONED_UNKNOWN`
  receipt (a finish observation without any persisted stream takes this path), as does
  an attempt left `CLOSED`, unsettled and streamless by a failed `recover-finish`. The
  current round then owes exactly one automatic recovery continuation: the next
  `run`/`resume`/`repair` durably claims `recovery-continuation.json` in the dead attempt
  before dispatch and starts a fresh native WORK in the same conversation and canonical
  workspace (partial work preserved). Its prompt states the external interruption and
  asks Agy to inspect the workspace, finish the work and emit the normal finish. It is
  judged only on its own stream; no prior-stream evidence is invented. Only dead-harness
  attempts qualify: reconciliation writes `dead-harness-reconciliation.json` with the
  receipt it creates, and an attempt Root abandoned explicitly through `abandon-provider`
  or reframe is history only and never earns an automatic continuation.
- `ABANDONED`: the continuation was already consumed (`continuation: consumed`), or the
  dead attempt was itself a recovery continuation (`escalate`). A dead continuation is
  never retried automatically: dispatch fails explicitly and the Task Orchestrator
  escalates to Claude fallback.
- `CLOSED`/`NOT_ACTIVE`/`ALREADY_ABANDONED`: untouched.

The explicit `reconcile-dead-provider` command never dispatches WORK: it reports
`RECOVER_CONTINUED` as `continuation: pending-next-dispatch`, settles a
`RECOVER_FINISHED` attempt through `recover-finish`, and also reports
`out_of_scope_entries`. Reconciliation never applies the workspace scope gate.
