# Agy finish contract internals

Moved from `SKILL.md` (2026-11-14 guideline compaction). Read only when `SKILL.md` points here.


### Current finish evidence and invocation binding

Register a readable report when this task/conversation/invocation's own actual finish has
its successful acknowledgement. Missing, rejected, failed, stale, withdrawn or other-conversation
finish is insufficient. Preserve current finish identity and ACK status/reason in errors. Only
this finish's acknowledgement connection is required: unrelated sibling or historical receipts,
ordinal arithmetic, argument equality and extra-field equality are not completion gates.
Historical INVALID argument rejection and ERROR do not negate a later acknowledged finish.
Execution-critical arguments are validated at execution boundaries; ordinary history, optional,
extra and display arguments are not rescreened at completion.

Unknown informational events, result placement, truncated ACTIVE/delegation lifecycles,
child lists/log URIs, metadata variations and exact output sentences or system-message
envelopes are informational. The Harness and Watchdog never open descendant transcripts.
No sentence/regex/presence matching establishes semantic completion or settlement.
Native Boost activation and current invocation binding retain their execution contracts.

### Completion registration and actual process quiescence

Completion registration is separate from execution-unit shutdown, candidate freeze and
independent review. Preserve an acknowledged finish and its report even if owned execution
is live/unknown, cleanup fails, host-source warnings arise or task documents need refresh.
Logs or errors after result cannot discard received completion. Do not dispatch another Agy
attempt because registration or cleanup failed. Actual execution-unit process quiescence
remains mandatory before freezing a candidate or granting Claude writes; ambiguous live
state blocks those operations. Registration never fabricates shutdown or candidate correctness.

### Selected task sources and settled refresh

`init --requirements-path` selects the configured requirements plus optional same-directory
`User Intent.md` and `root-dispatch.md`, including Git-ignored files. Use `--user-intent-path`
and `--root-dispatch-path` for explicit alternate workspace-relative companions. Explicitly
requested missing files fail before execution; absent undisclosed optional files are fine.
All selected files must be regular contained nonsymlink files within task scope. Copy only
selected ignored files, never an ignored sibling directory. Paths and direct-reading instructions
reach WORK/resume/repair/handoff/Claude fallback/CRO. Preserve User Intent objectives, strict
targets, non-goals and exceptions; report source conflicts explicitly. Inputs cannot widen scope.

At an idle, proven quiescent boundary, `refresh-task-sources --task-id TASK` (or matching
READY `init`) provisions missing selected files without replacing existing candidate documents,
rewriting original finish/ACK, forcing a fresh Agy run or withdrawing an old report. Existing
completion remains historical evidence. Newly supplied sources require fresh independent
current full-source review through the current-candidate recovery boundary before acceptance;
old candidate/review results do not prove conformity. Prompt construction tests prove input
delivery only, never actual model reading or live compliance.

### Output collection and acquired-result errors

Pipe readers drain stdout/stderr independently and enqueue records. Conversation and
finish observation run synchronously on the main thread within the original invocation
deadline, including original-transcript fallback. Unsupported main-thread/signal contexts
hold before provider launch. Readers never execute callbacks, and no callback writer may
remain after the invocation boundary. Deadline interruption unwinds callback finally
blocks. EOF, read/decode failure, callback failure and timeout remain distinct diagnostics.

Execution-unit cleanup runs before pipe-quiescence admission. Secure stdout/stderr writes
are attempted independently; acquisition or closure faults preserve an actual parsed
finish and the safely redacted stream projection in the existing outcome path for recovery.
A failed stream serializer can retain a projection only through the existing successful
SecurityGuard primitive. If safe projection is unavailable, record the missing scope and
safe diagnostics; never persist raw finish or stdout. Recover still requires original
ACK/current candidate identity and actual process/capability termination. Collection errors
do not certify settlement. The first original termination exception from observation, collection, closure, redaction
or secure persistence is retained in actual catch order through independent safe preservation and cleanup,
then rethrown after engine persistence. An unavailable security primitive never permits
raw stdout or finish fallback.
Capability teardown and independent persistence faults preserve safely writable actual
completion facts for recover-finish. Recovery checks the same current ACK/candidate and
observed stopped execution. A live DB/SDK connection holds even if cleanup returned
normally; harmless remaining directories alone do not. An identical general replay
preserves its already-bound review result.

### Host and snapshot warnings

Host source changes outside the canonical workspace; source-before/source-after/copied
digest mismatch; sealing or post-publication snapshot changes; and failed read-only
protection are warnings. Preserve existing finish, provider evidence, candidate and state,
then wait before any new submission or next review for Task Orchestrator's decision:
continue, recapture, recover or stop. Silence neither approves continuation nor turns a
valid finish into failure. Existing evidence may supply changed paths, diff, observation
time, current files/digests, impact and uncertainty. Missing historical diff does not add
a finish gate or require a new source-history store. Never automatically overwrite or
roll back user changes.

Task Orchestrator directly inspects the actual candidate, available parent-operation
evidence and local process observations. A continue decision binds FROZEN/review to the selected candidate_path and
current digest, including when read-only protection failed. Describe the observed
mutability honestly. Completed historical writes that explain mismatch do not imply a
current ACTIVE writer; actual concurrent writing still blocks. Candidate absence, unknown
identity or canonical scope violation remains unresolved. Changes after review require
fresh checks/review on the changed candidate; an old review cannot certify CLEAN.

Use `resolve-safety-warning --task-id TASK --decision continue|recapture|recover|stop
--reason "<observed basis>"` for the TO disposition, then inspect the returned state.
When the held WORK already has a valid retained finish and candidate, continue completes
submission itself and returns FROZEN. Proceed to current checks and independent CRO;
`recover-finish` is not a next step for that FROZEN result. For an idle bound FROZEN
candidate awaiting FINALIZE with `finish=None`, continue may clear a read-only warning
on that same selected candidate while preserving `finish=None`. Then `resume` must run
the same-conversation bounded FINALIZE and obtain current actual finish/ACK before
completion or CLEAN; the TO decision creates no finish. An incomplete or recover-held
unpublished PRODUCING result requires explicit recovery of its retained settled provider
evidence before submission; use `recover-finish` only at that recovery boundary, without
replaying WORK merely to clear a warning. Recapture selects current content; recover
follows explicit in-scope operational recovery; stop preserves the held state. Each
decision still requires actual candidate binding and quiescence; it never fabricates
finish or a passing review.

These principles apply to WORK, continuation, reactivation, recover-finish, finalize-only
and applicable legacy recovery. No parser bypass may discard current parent original ACK or local runtime
checks. Warnings use ordinary outcome/status/stderr evidence and TO authority; no separate
attestation, persistent verification ledger or monitoring service is required.

Prevent host warnings instead of resolving them mid-round. Freeze requirements, spec
and GOAL before `init`. During `PRODUCING`, do not edit host-scope files: queue the
change, or record a `reframe` on an idle round (see `references/root-production-admin.md`, Root production reframe). Do not
override `--agy-timeout-seconds` below its default. A deadline kill combined with a host
change during the round is a dead end with no resume path: administratively close the
task, then start a fresh task or a Claude takeover.

### Withdrawal and recovery boundaries

For idle unpublished PRODUCING with a report needing substantive repair, Task Orchestrator
uses `withdraw-finish --task-id TASK --provider-evidence WORK_ATTEMPT --expected-round ROUND
--expected-revision REVISION --conversation-id CONVERSATION --expected-finish-step STEP
--candidate-digest CURRENT_DIGEST`. Exact task, revision, parent conversation, settled
attempt, actual finish and current candidate must match. Preserve original streams and
transcripts; store withdrawal only in the existing outcome. An old withdrawn report cannot
be published. Explicit run/resume continues the same parent with a plain prompt and a
fresh production epoch/finish. Providers cannot withdraw reports. Published candidates
retain their review-to-repair/reopen route. Current binding and quiescence must be checked
before a recovery action; stale advice never authorizes dispatch.
