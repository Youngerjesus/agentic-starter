# Post-completion audit and admission lifecycle

Moved from `SKILL.md` (2026-11-14 guideline compaction). Read only when `SKILL.md` points here.


## Post-completion audit and admission lifecycle

A completed `CLEAN` round can undergo a minimal append-only post-completion audit and admission lifecycle while preserving the existing `CLEAN` round review and finding decision byte-for-byte:

1. **Harness-owned Read-only Audit**:
   - The Harness executes a reserved read-only audit against the frozen candidate snapshot and derives findings solely from validated provider output, returning a unique attempt/execution identity and evidence reference/digest via `AuditExecutionResult`.
   - Caller injection of findings, audit files, or execution provenance is prohibited.
   - The Harness binds exact task, round revision, scope identity, canonical workspace identity, conversation, candidate digest, original review and decision refs, execution provenance (`execution_id`, `evidence_path`, `evidence_digest`), audit digest, exact finding content, violated accepted obligations, and evidence into `audit.json`.
   - Authoritative Binding Validation: Before every audit read or admission use (`read_audit`, `audit_findings`, `record_audit` replay, and `record_audit_admission` / `reopen`), the completed audit's bindings are strictly validated against current authoritative task configuration and round state across all 10 dimensions:
     1. `task_id` (must match `task.json`)
     2. `round_number` (must match round state)
     3. `round_revision` relationship (`revision == audit_round_rev + 1` pre-admission, or `audit_round_rev + 2` post-admission)
     4. `scope_digest` (must match round state and authoritative scope digest independently derived from `task.json` scopes via `hashlib.sha256(json.dumps(config["scopes"], separators=(",", ":")).encode()).hexdigest()`; reordered or altered scopes fail closed)
     5. `canonical_workspace_path` (must match `task.json`)
     6. `workspace_identity` (must match `task.json`)
     7. `conversation_id` (must match round state)
     8. `candidate_digest` (must match round state)
     9. `original_review_ref` (must match round state `claude_review_ref`)
     10. `original_decision_ref` (must match round state `finding_decision_ref`)
   - Any mismatch or configuration/state drift fails closed before findings are returned or admission state is written.
   - Idempotent Audit Replay: Replaying the exact same audit returns the existing bound state without provider redispatch. Both pre-admission and post-admission replays validate persisted execution evidence, all authoritative bindings, and exact equality of the complete normalized audit payload (including execution provenance), allowing only the documented revision relationship difference (`audit_round_rev + 2` post-admission). Changed provenance, findings, conversation, scope, or workspace identity strictly fail closed.
   - Execution evidence validation parses and strictly validates the bound execution-unit closure receipt from the hashed evidence tree (`execution-unit/execution-unit-closure.json`), requiring `unit_id == execution_provenance.execution_id` and quiescent completion; missing, malformed, non-quiescent, or mismatched receipts fail closed during audit recording and every subsequent read/use.
   - Tampering, external finding injection, stale drift in revision/digest/scope/workspace, missing/substituted/mismatched execution evidence, and evidence-file presence without bound state all fail closed.

2. **Reopen / Admit Operation**:
   - A separate reopen/admit operation transitions `CLEAN` to `REPAIR_REQUIRED` only for blocking findings admitted from that exact completed audit.
   - It does not create a candidate, finish, workspace, conversation, or review generation.
   - Validates all 10 authoritative bindings against current task configuration and round state before admission recording or any legacy Arbiter dispatch; any drift fails closed (`EngineExecutionError`).
   - In unmigrated legacy audit flow, generations 1-2 use Root decisions; generation 3+ automatically launches the existing Finding Arbiter with exact `audit_digest` and `finding_content_digest` binding. Current checkpoint in-scope issue decisions belong to Task Orchestrator.
   - Admission replay checks durable state first before any Arbiter dispatch (zero provider redispatch on replay; changed decisions fail closed).
   - Rejected, downgraded, or out-of-scope findings leave the round in `CLEAN`.
   - Current-checkpoint audit duplicates merge every case into an open target and require a case-specific closure criterion; closing the target requires current checks and independent confirmation for all merged cases.
   - Idempotent: replaying the same admission decisions returns the existing state; changed decisions fail closed.

3. **Repair Resume**:
   - An admitted blocking finding produces repair obligations.
   - Before Claude transfer and only while the convergence and ten-round limits permit it, existing `repair` (or `run`) resumes the current Agy conversation and canonical workspace for round N+1. At this settled boundary, Task Orchestrator may pass `--new-conversation` to hand off before repair.
