# Current checkpoint activation and operation

This redesign is activated per task. Integrate the reviewed skill package and its
Task Orchestrator role/config changes into the host checkout first. Do not point an
isolated implementation checkout at a live task or copy/edit its state by hand.
The patch itself does not migrate or resume any existing recovery task.

Use the existing Harness Python environment (`jsonschema` is required; check
commands may also need `pytest`). On the current pyenv host, select it before the
commands below: `export PATH="$(dirname "$(pyenv which python3)"):$PATH"`.
The launcher uses `python3` from PATH, not a `PYTHON` environment override.

## Existing fresh recovery task

1. Keep Agy held. Wait for its local provider execution unit and canonical-workspace
   processes to settle. Preserve the canonical workspace, frozen candidates, feedback, reframe and provider evidence.
   Migration refuses active/ambiguous execution and requires a fresh process
   observation using the existing quiescence gate. An unresolved registry requires
   the existing explicit Root recovery; migration does not reconcile it.
2. From the integrated **host checkout**, identify `TASK` and inspect
   `scripts/claude-agy-teamwork status --task-id TASK`. Supported legacy boundaries:
   idle unpublished `PRODUCING`, settled `REPAIR_REQUIRED`, or `FROZEN`.
   This includes an idle first-round `PRODUCING` state after failed WORK with no
   candidate or predecessor. `REVIEWED` needs its legacy decision first; `CLEAN`
   is not implicitly recertified.
3. Obtain exact arguments read-only (replace the literal task ID):

   ```bash
   PYTHONPATH=.claude/skills/claude-agy-teamwork/scripts python3 - <<'PY'
   import json
   from pathlib import Path
   from claude_agy_teamwork.engine import SimpleHarnessEngine
   engine = SimpleHarnessEngine(Path.cwd())
   task = "TASK"
   state = engine.status(task)
   config = engine._config(task)
   print(json.dumps({
       "expected_round": state.round_number,
       "expected_revision": state.revision,
       "live_workspace_digest": engine._candidate_digest(Path(config["canonical_workspace_path"])),
   }, indent=2))
   PY
   ```

4. Run with those exact values while the provider remains held:

   ```bash
   scripts/claude-agy-teamwork migrate-checkpoint --task-id TASK \
     --expected-round N --expected-revision REV --live-workspace-digest SHA256
   scripts/claude-agy-teamwork status --task-id TASK
   ```

   The migration verifies legacy bindings once, clones the confirmed input
   snapshot into the current round's `basis/` when one exists, stores `latest_basis` in the current
   round, and finally atomically writes `task.json.current_round`. Revision,
   conversation, reframe, finish and old review bytes stay intact; current checks
   start empty. A first-round `PRODUCING` task records `confirmed_candidate: null`,
   empty repair input and empty review history; it creates no baseline snapshot.
   There is no prior evidence fabrication or automatic completion.
   Exact replay is idempotent. If interrupted before the pointer, normal resume
   fails with “migration is staged”; repeat the **same** migration arguments.
   A changed expected state or live digest requires Root investigation, not reset.
   An empty unpublished staging directory is safely reused on retry; a partial nonempty basis copy fails closed for explicit recovery.
5. Start a fresh Task Orchestrator with the updated role instructions. Supply the
   task ID, accepted scope, current state, and Root's reserved decisions. Resume
   with the existing provider Watchdog lifecycle. For a prepared same-round
   handoff, use `resume` without `--new-conversation`; for a settled repair boundary,
   the existing explicit `--new-conversation` remains available.

   ```bash
   scripts/claude-agy-teamwork resume --task-id TASK
   ```

Normal resumed work reads the pointer-selected state, current basis/candidate,
accepted requirements, grouped open cases, and current checks. It does not read
prior round states/reviews/decisions. Keep the current round and its `basis/`, the
canonical workspace, and provider safety evidence available. Old rounds remain
audit records and are not automatically garbage-collected.

## Finish acceptance and warning decisions

Agy finish is an execution submission, not independent quality approval. Parse the
five existing report types and retain empty/long/repeated strings, additional report
fields, internal-review false and reported blockers. They do not replace Harness task,
conversation, scope, selected-candidate or authority bindings. A repeated predecessor
digest is submitted with a warning and fresh CRO review; digest equality alone cannot
classify progress or complete a round.

The current task/conversation/invocation needs its actual finish and successful own
acknowledgement. Missing, failed, stale or different-conversation finish is insufficient.
Unrelated historical INVALID/ERROR, sibling ACK details, ordinal arithmetic, management
argument equality and report extra-field equality are not completion blockers. Unknown
informational events, result position, truncated ACTIVE/delegation records, child metadata
and exact prose/envelopes do not reject registration. Execution-critical arguments are
checked at execution boundaries. No literal sentence/regex matching proves completion.

Register and retain the report independently of shutdown, candidate freeze and review.
Live/unknown execution, failed cleanup, host warnings or document issues still hold the
relevant freeze/write boundary but cannot erase received finish. Logs after result cannot
discard it; registration/cleanup failures do not authorize another Agy attempt. Actual
owned execution-unit quiescence remains mandatory before freeze or Claude writes.

Configured requirements select optional same-directory `User Intent.md` and `root-dispatch.md`
even when ignored. Explicit `--user-intent-path` / `--root-dispatch-path` select alternate
contained scoped files and fail when missing. Only selected files are projected. All
WORK, resume, repair, handoff, fallback and CRO contexts receive paths and direct-reading
instructions; conflicts require explicit reporting. `refresh-task-sources --task-id TASK`
provisions missing selected files at an idle, proven quiescent boundary. It preserves
original reports and ACKs, existing candidate document bytes, and requires fresh independent
current full-source review through current-candidate recovery; it grants no old-work conformity
and requires neither useless rerun nor finish withdrawal. Construction checks cannot prove
actual model reading.

Host source drift, copy/sealing/post-publication digest mismatch and failed read-only
protection warn and preserve current finish/evidence/candidate/state. No new submission
or next review proceeds until Task Orchestrator inspects the current candidate and
chooses continue, recapture, recover or stop:

```bash
scripts/claude-agy-teamwork resolve-safety-warning --task-id TASK \
  --decision continue --reason "<observed cause, selected candidate and safety>"
```

Inspect the returned state. With a retained valid finish/candidate, continue completes
submission and returns FROZEN itself: proceed to current checks and independent CRO,
without calling `recover-finish` on that FROZEN result. An idle bound FROZEN candidate
awaiting FINALIZE may instead have `finish=None`: continue clears the read-only warning
for that same selected candidate while preserving the missing finish. Use `resume` for
the same-conversation bounded FINALIZE; its current actual finish/ACK remains mandatory
before completion or CLEAN, and the TO decision fabricates no finish. Only an incomplete
or recover-held unpublished PRODUCING result needs explicit recovery of retained settled
provider evidence:

```bash
scripts/claude-agy-teamwork recover-finish --task-id TASK \
  --provider-evidence WORK_ATTEMPT
```

Do not replay WORK merely to clear a warning. Recapture selects actual current content,
recover follows explicit in-scope recovery, and stop preserves the held state. TO silence is neither
approval nor failed finish. Report available changed paths/diff/current digests/impact
and uncertainty; no historical-diff store is required. Do not overwrite user changes.
Ended historical writes do not imply a current ACTIVE writer. Continue may acknowledge
failed read-only protection but must bind the actual selected path/current digest and
fresh checks/CRO; never assert unavailable immutability or reuse old review after change.

For missing finish on an already FROZEN candidate, finalize-only remains same-conversation
plan mode with no writes/new Boost. A valid acknowledged FINALIZE report is stored in
FROZEN before a subsequent host/snapshot warning holds further progression. The warning
preserves finish and does not record a finalizer failure. After TO resolution confirms
the selected candidate and retained finish, proceed to checks/CRO; no new FINALIZE or
`recover-finish` is required just to clear that warning. After two or more actual failures,
TO can authorize an
explicit finite additional budget only after previous-cause resolution, quiescence and
current target/candidate binding:

```bash
scripts/claude-agy-teamwork approve-finalize-retry --task-id TASK \
  --conversation-id CONVERSATION --candidate-digest SHA256 \
  --additional-attempts N --cause-resolution "<resolved cause and observed safety>"
scripts/claude-agy-teamwork resume --task-id TASK
```

Approval performs no dispatch or completion. Unresolved causes, active work, ambiguous
targets and exhausted approved budget block retries; no same-state automatic loop is
allowed. Original evidence, failure reports and outer-round/convergence counts remain.
These contracts apply to WORK, continuation, reactivation, recover-finish, finalize-only
and applicable legacy paths. Focused owning tests, claude-tooling/shared-workflow checks
and independent direct requirement review verify changes. Local replay/fake-provider
results do not claim live Agy backend compatibility.

## Submission state and interrupted publication

Current WORK publishes its verified finish and frozen candidate in one locked,
atomic round-state write. A failed write leaves the previous state available;
a retry cannot publish a frozen candidate without the secured finish report.
Already persisted legacy FROZEN-without-finish and ACKED FINALIZE_ONLY records
remain readable. Recovery checks the original invocation, ACK, candidate and
quiescence before completing that same submission. Missing storage alone does
not authorize another FINALIZE call. An unfinished finalizer retains the finite,
cause-resolved public retry policy above.

An identical recovered submission preserves the existing finish, candidate and
bound reviewer verdict. Explicit conflicting finish or review input is rejected.
The round store keeps the existing schema and public call surface while value
objects, persistence, checkpoint checks, production handoff/reframe, submission,
review/admission and audit operations live in separate responsibility modules.

## Current checks and independent review

After Agy freezes, run actual relevant accepted-requirement checks with an argv
array, without shell interpolation. Tag every reproduction case the command
actually checks; the independent reviewer must verify that mapping and adequacy.
A generic successful command is not semantic proof of case closure.

Candidate identity defaults to `claude-agy-candidate-v1` for existing tasks and
new tasks unless selected explicitly at `init`. The optional
`--candidate-identity-algorithm claude-agy-candidate-v2-pyc` is bound to a new
task's configuration and checkpoint basis. V2 ignores only regular `.pyc`
files directly inside `__pycache__` (and an empty cache container after those
files are filtered). `.pytest_cache`, loose bytecode, non-pyc cache contents,
symlinks, special entries, and all `.runtime` files remain material. An
existing v1 round keeps its stored digest semantics; changing policy does not
recertify or migrate a frozen candidate. In particular,
`.runtime/smoke_live_test/smoke_report.json` remains candidate-bound evidence,
and a prior PASS in that report supplies no current-check PASS.

```bash
scripts/claude-agy-teamwork check --task-id TASK \
  --argv-json '["python3","-m","pytest","tests/test_regression.py","-q"]' \
  --case-id CASE-1 --case-id CASE-2
scripts/claude-agy-teamwork review-context --task-id TASK
```

Checks execute in a disposable separate-file copy of the frozen canonical
candidate. The Darwin process sandbox denies writes to the canonical workspace
and the entire task directory (including round state and frozen snapshots),
including writes through child processes; checks fail closed if
that boundary cannot be established. The canonical frozen workspace is
identity-checked before and after execution; `candidate_preserved` refers to
that canonical workspace. Routine Python bytecode writes are disabled in the
check environment. Changes inside the disposable copy are recorded as bounded
`scratch_changes` with before/after content digests, count and truncation flag.
A generated smoke report in that copy is diagnostic output, never promoted to
the selected candidate or accepted as saved actual-source evidence by a check
PASS. The check also retains its actual `process_returncode`, stdout, stderr,
and timeout flag. A changed canonical identity or unreadable scratch identity
records non-PASS.
Commands must be bounded foreground checks. A nonzero result or timeout
records its output and a non-PASS result, then releases the attempt.
A crash or launch failure remains UNKNOWN and blocks continuation. Root may use
`abandon-check` with the exact round, revision, attempt, and candidate digest
only after the canonical digest is restored and process quiescence is proven.
For a legacy UNKNOWN attempt without a launch-failure receipt, Root must first
establish external process quiescence and pass `--external-quiescence-confirmed`;
the engine independently checks process quiescence under the task lock;
abandonment clears prior current checks and never creates a PASS. Attempts
without quiescence proof remain blocked. A failed check cannot close a case.
Repeating the same argv and
case set supersedes its current result while preserving its output file for audit.
Checks may be rerun from REVIEWED before a decision; doing so requires new review.

`check` prints only the newly executed check, rather than the whole round state.
`review-context` includes all current checks. In both outputs, stdout/stderr stay
inline only while small (at most 200 lines and 16 KB); they are strings unless an
ordered `{"format":"exact-line-runs","runs":[{"text":"line\n","count":40}]}`
representation is smaller (each run expands in order to the original lines; only
adjacent exact repeats are aggregated). Larger output is replaced by
`{"format":"tail-excerpt","excerpt":...,"total_bytes":N,"total_lines":M,"truncated":true}`
holding the last lines within the cap. The full output is never discarded: it is
in the original check JSON at `evidence_path` and is returned losslessly by
`check-detail`. All check identity, case and execution/integrity fields remain
present; stored current checks and closure authority remain unchanged.

For targeted inspection use `check-detail --task-id TASK --check-id ID --stream stderr`
(or `stdout`). This returns the selected current stream in full (lossless), plus check
metadata and raw evidence path; stale IDs are rejected at the same frozen
checkpoint boundary as review-context. Read it by range/grep when large; a normal
review needs only the bounded excerpts and does not pull raw evidence automatically.

Send `review-context` directly to an independent CRO. Its `candidate_path` and
`original_candidate_report_path` point to the selected original candidate; any failed sealing/read-only protection remains an explicit TO warning. Caller-supplied
`case_ids`, check stdout, and regenerated scratch reports do not certify source
evidence or close a case; independent CRO confirmation must be grounded in the
original report and executed source evidence for actual-source cases. Do not add Agy's summary,
`tests_run`, repair claims, or internal verdict. CRO inspects the candidate, entire
accepted requirements, cause groups and direct check results itself. Alongside the
existing review bundle, return:

```json
{
  "current_confirmation": {
    "round_number": 2,
    "requirements_digest": "<from review-context>",
    "check_ids": ["<every current check ID, in order>"],
    "confirmed_case_ids": ["CASE-1", "CASE-2"],
    "full_requirements_review": true
  }
}
```

`confirmed_case_ids` contains only independently confirmed closures. A full review
may still return FINDINGS. Every new finding carries a nonempty `cases` array with
`case_id`, `cause`, `setup_input`, `expected_result`, and `closure_criterion`.
Case IDs are stable across merges. Conflicting case content is rejected rather
than silently overwritten. Legacy setup gaps are explicitly retained as unknown.
For a current-checkpoint audit admission, DUPLICATE requires its own nonempty
`closure_criterion`; the Harness retains that audit case in the open target group.

Import with `import-review`, then Task Orchestrator uses `decide`: CARRY, verified
RESOLVED, or DUPLICATE into an open retained/upheld group. Existing accepted groups
cannot be silently rejected or replaced. New findings may be rejected as outside
the accepted contract; material scope changes go to Root. If a partial review
cannot support CLEAN, obtain and import a full independent review on the same
unchanged candidate; old review files remain intact. CLEAN requires passing current
checks, all required case confirmations, a full requirements review, and no open
issues. Root alone decides final completion and commit.

## Boundaries

Imported CRO judgments are supplied by the authorized outer orchestration, as in
the existing Harness. JSON cannot prove that a human or model actually inspected
code; the role boundary and independent review process supply that evidence.
No reviewer-identity attestation service or historical evidence chain is added.
Requirements/goal drift is rejected and needs an explicit Root scope decision.
There is no automatic downgrade, rollback, archival, provider launch during
migration, or migration of a CLEAN task into a newly certified completion.


## Agy loop limits and Claude execution ownership

Before the next Agy dispatch, Task Orchestrator compares the completed CRO cycle with the preceding accepted candidate using the same independently executed reproduction cases and relevant new regression cases. Inspect setup/input, expected results, closure criteria, runtime comparability, current check relevance and independent CRO confirmation directly. Reuse the existing bound reviews, checks and cause groups; no ledger is added. Missing or noncomparable executed evidence requires `UNKNOWN`. Agy self-report, issue/fix counts, renamed findings and code volume are not progress evidence.

Task Orchestrator judges `NET_PROGRESS`, `STAGNATION`, `REGRESSION`, or `UNKNOWN` by severity, impact breadth/frequency, contribution to the core goal and causal resolution. `NET_PROGRESS` resets the stagnant-repair streak; `STAGNATION` increments it once per repair round; `UNKNOWN` and `REGRESSION` preserve it. Initial implementation is the baseline, excluded from stagnation. Two consecutive confirmed stagnant repair rounds cause sticky transfer. Noncritical regression is reported separately and requires approach reconsideration. Critical data-loss/security/core-contract regression is never offset as net progress: classify `REGRESSION`, immediately escalate to Root before any decision that could produce CLEAN and admit its blocking finding using the existing cause/decision workflow, which prevents `CLEAN`. The critical flag itself never triggers automatic takeover or a new clearance command.

An AGY-owned task with the old per-condition `cro_loop` starts the new policy at streak zero on its next settled `record-loop`; existing failure/case associations are reused, but old rounds never fabricate stagnation. Past rounds without comparable independent execution are `UNKNOWN`, not evidence of a reset. No per-task migration ceremony is needed. Completed round numbers and the ten-round cap remain unchanged, and already-transferred Claude ownership stays sticky.

Initial implementation and each repair followed by completed CRO review still count toward ten completed Agy outer rounds; internal loops and interrupted retries do not. Unresolved round ten transfers before round eleven, while a clean tenth round completes normally. Unavailable CRO is not a fabricated failure.

After `decide`, write a decision file with exactly `failures` and `progress`. Failures preserve fresh admitted failed-condition associations (`condition_id`, `finding_ids`, semantic `rationale`); counts do not select the progress judgment. Empty failures mean no fresh admitted failure was observed, not that carried cases were resolved. Progress contains the Task Orchestrator's independent-evidence-based judgment, comparative rationale, boolean `critical_regression`, and `comparison` (null for unavailable comparison):

```json
{
  "failures": [],
  "progress": {
    "judgment": "UNKNOWN",
    "rationale": "Current independent review lacks comparable executed reproduction results; carried cases remain open.",
    "critical_regression": false,
    "comparison": null
  }
}
```

When comparison is available, `comparison` contains exactly `before_round`, `before_candidate_digest`, `after_candidate_digest`, `before_evidence_refs`, and `after_evidence_refs`. Before binds the preceding classified candidate; after binds the current candidate. Each nonempty reference list cites existing CRO review paths, evidence references from that review/direct-reproduction findings, or current-check IDs. Audit references may be used when already bound. The Harness opens the exact referenced preceding round review, verifies its bound content and candidate identity, and checks that citations belong to each owned CRO/check artifact. It does not scan historical rounds or build a ledger. If those artifacts or execution comparisons are unavailable, use UNKNOWN with null comparison; a new critical regression can still escalate immediately without waiting for a baseline comparison.

Citing an existing source path, a review bundle, or a check ID is only an ownership/freshness binding, never proof that cases were executed or comparable. TO/CRO must directly inspect actual execution results and semantic adequacy. Review PASS plus CARRY can be stagnant when existing independently executed cases remain unresolved; a fresh finding is not required. A review with no executed comparison cannot justify stagnation or a NET_PROGRESS reset merely by citing its path or supplying rationale.

For `NET_PROGRESS`, `STAGNATION` or `REGRESSION`, the rationale explains the observed changes and why severity, impact and causal resolution support that judgment, referring to existing CRO/case/check results. This is a semantic TO decision: JSON is not an attestation of execution. Harness validation binds it to the classified round/revision/candidate, existing immutable CRO review and decision, plus audit decisions when present. Changed classification on an unchanged observation basis is rejected; exact replay does not count another repair. A new observation on the same WORK round uses that round's incoming streak rather than counting it again. `critical_regression: true` requires `REGRESSION` and a fresh admitted blocker; the result returns `root_escalation_required: true` for immediate Root reporting. `stagnant_repair_streak` and `fallback_reason` are stored in the existing compact `cro_loop` task state.

```bash
scripts/claude-agy-teamwork record-loop --task-id TASK \
  --expected-round N --expected-revision REV --candidate-digest SHA256 \
  --decision-file /absolute/loop-decision.json
```

Read current status again after recording; use its resulting current binding for
transfer rather than stale pre-record revision values:

```bash
scripts/claude-agy-teamwork handoff-claude --task-id TASK \
  --expected-round N --expected-revision CURRENT_REV --candidate-digest SHA256
```

The handoff returns `orchestration_owner: CLAUDE`, `canonical_workspace_path`,
`requirements_path`, `remaining_obligations`, and `fallback_reason`. Supply these
to Root and the Claude worker/reviewer rather than replaying old Agy rounds.
Do not edit state files by hand. Bind actions
to the observed round, revision and candidate digest. Task Orchestrator confirms
the trigger without user reapproval, but Claude workers cannot write until the local Agy
execution unit and canonical-workspace processes are actually quiescent. Ambiguous local execution requires Root recovery.
Sticky Claude execution ownership blocks all further Agy provider dispatch while
preserving the canonical workspace, original requirements, partial work and open
closure cases. Preserve the frozen original and existing checks/review boundaries.

After transfer, Task Orchestrator remains below the user-facing Root and dispatches
independent Claude workers and non-implementing reviewers. Root requests read-only
Astra advice at transfer and again on same-condition Claude recurrence, decides the
plan and approach, and retains upper-level scope and completion/commit decisions.
Unavailable advice is reported and independent investigation/review continues.
There is no inherited Claude ten-round cap. No in-scope solution path means Root
reports causes, attempts and alternatives rather than weakening requirements.

Root waits event-first for up to thirty minutes; messages and user input wake it
immediately. In the Claude phase Task Orchestrator reports major progress every
thirty minutes: resolved/unresolved issues, actual verification and next plan.
Completion, Root-owned problems and decision requests are immediate. This is not
process liveness and does not change the Agy phase's silent Watchdog rule or create
an automation service. Claude completion still requires current passing checks and
independent full-requirements review with no admitted open blockers; transfer does
not certify CLEAN.

After `handoff-claude`, the Agy engine rejects provider dispatch and candidate
freeze. Claude workers use the returned canonical workspace, while verification,
independent CRO review and Root completion occur through Claude orchestration
outside the terminated Agy flow. Do not call Agy `freeze`, `audit` or `finalize`
to certify the Claude candidate. Execute the original accepted checks and an
independent full-requirements review directly; the former Agy state's transfer
result is not the new candidate's completion verdict.


## Explicit closed first-invocation continuation

An interrupted unpublished first WORK invocation preserves its partial workspace
and original evidence. Failure diagnostics retain the genuine acquired conversation,
invocation start, returncode and deadline/signal/nonzero-exit classification; these
facts cannot establish parent finish or explain an unknown external provider crash.
Genuinely validated acquired prefix identity becomes visible in task and round while
WORK is live. Final invalid acquisition restores only this attempt's introduced
binding, preserving prior identity and the exact successor HANDOFF_START unknown
reservation. Owner drift or uncertain storage read-back fails closed. Valid no-newline
deadline acquisition binds late through the same owner; current original
finish/candidate observations remain live.
Normal resume refuses the pending attempt.

Root may authorize exactly one same-parent plain continuation using
`resume --continue-interrupted-attempt work-HEX --expected-round N
--expected-revision REV --expected-conversation UUID`. A genuine provider restart
ERROR/interrupted terminal keeps its existing restart-stop authority. A partial
invocation without a terminal instead requires exact task/round/revision/conversation
and original activation bindings, an exact CLOSED quiescent local receipt plus fresh
process absence, the current finish own acknowledgement, actual owned execution-unit
tasks and exact parent management facts settling all known provider delegations.
Known-running or unknown provider producers block a new launch even after local
closure. Acknowledged send_message recipients join the exact producer set and require
post-message parent status, including targets not created in the original stream.
No child or descendant transcripts are inspected.

Recovery preserves the original outcome/stream and partial source, reuses the
conversation/project/workspace, and launches no second `/boost`. Only fresh actual
parent finish and ACK can freeze the current candidate. Failed recovery stops with
no automatic repeat. Existing `native_prior_refs` preserve the genuine partial
activation and current completion for subsequent finish recovery, withdrawal and
later rounds; the Harness invents no prior result, finish or ACK. Historical attempts
with a last known running delegation remain blocked until real settlement is available.
