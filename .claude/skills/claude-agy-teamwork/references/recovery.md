# Recovery

Moved from `SKILL.md` (2026-11-14 guideline compaction). Read only when `SKILL.md` points here.


## Finalize-only recovery

When a FROZEN candidate lacks finish after a legacy/interrupted transition:

1. Inspect the actual selected candidate, current digest and any warnings.
2. Resume the same bound Agy conversation in plan mode without writes or new Boost.
3. Require the current reserved attempt's actual finish and completed acknowledgement,
   with its parseable report; stream or bound original transcript may supply it.
4. Check actual candidate identity and parent-owned background-task settlement and local process quiescence. A valid acknowledged
   FINALIZE report is stored in FROZEN before subsequent host/snapshot warnings hold
   progression; those warnings preserve finish and do not consume a failed-finalizer
   attempt. Wait for Task Orchestrator's continue/recapture/recover/stop decision.
5. Inspect the resolution result. With retained finish and selected candidate confirmed,
   proceed to current checks and fresh independent CRO review. Do not redispatch FINALIZE
   or call `recover-finish` merely because a completed FINALIZE produced a warning.

Finalize-only does not create a round, workspace, conversation or review generation.
Two or more historical failures alone do not permanently exhaust recovery. Task
Orchestrator can authorize a finite additional attempt budget after verifying quiescence,
unchanged target conversation/attempt binding, the selected candidate and resolution of
the previous cause. Unresolved causes, active work, uncertain targets or exhausted extra
budget block retry. Repeated same-cause/state automatic retry is forbidden. A new finalizer
conversation is forbidden. Original reports/errors and the convergence/outer-round counts
remain unchanged by this recovery decision.

```bash
scripts/claude-agy-teamwork approve-finalize-retry --task-id TASK \
  --conversation-id CONVERSATION --candidate-digest SHA256 \
  --additional-attempts N --cause-resolution "<resolved cause and observed safety>"
scripts/claude-agy-teamwork resume --task-id TASK
```

The positive finite `N` is the additional budget for this explicit recovery decision;
it is not a new fixed product retry threshold. Approval itself performs no provider
dispatch, changes no report and supplies no success.


## Task Orchestrator operational recovery

The provider owns complete parent structured record delivery. Consume only the current
parent's authoritative `transcript_full.jsonl` when original-record recovery is needed;
`transcript.jsonl` is a display export and cannot replace original call/ACK identity.
The Harness and Watchdog never inspect child or descendant execution records, including
historical custom-teamwork reviewer reports. Internal report normalization and child
verdict/candidate interpretation are not recovery requirements.

`recover-finish` reparses the existing settled parent invocation, checks current
task/conversation/epoch, actual parent finish acknowledgement, parent-owned background
tasks and local execution-unit quiescence, and routes host/snapshot warnings to TO before
publishing the selected current candidate and returning FROZEN for independent CRO review.
The provider outcome records the completed in-scope source identity as well as full
candidate identity, so relocating only out-of-scope generated artifacts does not
invalidate that binding. Every submitted candidate still receives fresh outer
independent CRO review. Do not rerun implementation merely to repair parent formatting.

Provider settlement is recorded before strict candidate capture. If capture rejects a generated link, `outcome.json` retains the actual finish/conversation and capture diagnostics, with unavailable identities explicitly null. Capture failure still blocks publication; it does not authorize following links or accepting source changes.

Agy stdout persistence decodes each valid physical JSON record, applies the existing secret guard to string values, and reencodes JSON. Keys, arrays, scalars, record ordering and newline framing are retained; escaped quotes and backslashes cannot be consumed from serialized record syntax by redaction. Live acceptance still parses the original in-memory provider stream. Blank physical lines and unknown informational native events do not block completion. Non-native protocol contracts retain their applicable validation, and malformed records persist as explicitly malformed redacted diagnostics rather than repaired protocol events. `provider_runtime.redact_agy_stream(text, guard)` is the same narrowly scoped serializer available for Root's in-memory sanitization.

After Root-authorized generated-artifact relocation, Root may explicitly recover an unavailable or changed historical candidate binding with `recover-finish --task-id TASK --provider-evidence WORK_ATTEMPT --root-recovery-exception --current-candidate-review REPORT.json`. REPORT uses the existing Claude review bundle schema, binds the exact current candidate, and supplies `current_confirmation` for the current round and existing accepted-requirements digest with `full_requirements_review: true`. Empty check IDs are permitted for an unpublished first round. Root must obtain actual independent full accepted-stage inspection; the flag is not permission to invent a review or an old reviewer identity. The original provider outcome remains untouched. The original parent stream must still pass its current invocation/epoch, current finish/own ACK protocol in the exact task/conversation, and the current workspace must satisfy canonical scope, actual selected candidate identity and quiescence checks; host/snapshot warnings follow TO judgment before progression. Provider invocations cannot use recovery. Later substantive work affects candidate currentness and review, not preservation of the acknowledged report.

The exception accepts completed PASS or FINDINGS reviews and always imports the supplied report. Publication, finish and review become one atomic round-state transition; exact replay preserves the same snapshot and findings after an interruption. FINDINGS proceed through normal finding admission and repair, and REVIEWED or FROZEN alone does not mean task completion. Normal historical-binding recovery retains its unpublished PRODUCING boundary, canonical scope and current candidate binding; host/snapshot diagnostics follow the same warning/TO decision policy.

For a specifically authorized legacy redaction-corrupted record, Root may derive a sanitized stream in memory from the exact uniquely identified authoritative Output, first proving that applying the old redactor reproduces the damaged record byte for byte. Preserve the original evidence and never write raw secret-bearing reconstruction. With the explicit current-review exception, `--provider-stream /absolute/WORK_ATTEMPT/agy.sanitized.ndjson` selects only a plain nonsymlink direct file inside that exact provider-evidence directory. The default remains `agy.stdout.ndjson`. The override does not fabricate fields or bypass conversation, parent invocation, independent CRO, actual finish/ACK, canonical scope, selected-candidate/current-review or quiescence checks; ambiguous authoritative content remains blocked.

Task Orchestrator may use `recover-generated --task-id TASK --expected-round ROUND --expected-revision REVISION --path RELATIVE_PATH --provider-generated-confirmed` for known caches, temporary probes, reports, or provider state. Inspect actual contents and provider activity to establish generated ownership; a filename alone is insufficient. After quiescence the command preserves nominated artifacts intact under the task's `recovered-generated` directory, outside the candidate, and keeps source-scope guards. This host recovery boundary resolves provider sandbox deletion denials without widening provider host access. Repeat `--path` for additional confirmed items. User files, source edits, unclear ownership, symlinks, and special entries require Root judgment. Routine confirmed generated cleanup needs no repeated Root approval.

For exact generated entries that routine guards reject, Root may explicitly add `--root-recovery-exception` after inspecting the nominated tree and confirming generated ownership with `--provider-generated-confirmed`. This permits source-scope descendants, source-like generated files, and link entries, including links to external or missing targets. The command relocates link entries intact and never reads or follows their targets. It reconstructs the original host projection under the task's original identity algorithm and reports host drift for TO judgment; initial projected files and validated predecessor inputs remain protected. Scope roots, overlapping nominations, linked ancestors, special entries, mixed unsafe batches, stale or active state, and cross-volume moves are rejected before relocation. Source-scope cleanup changes the reviewed source identity, so Root supplies a fresh independent current-candidate review through the explicit `recover-finish` exception. This does not authorize moving or scanning external regular files.
