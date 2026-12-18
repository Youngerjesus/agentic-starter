"""state audit operations."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Iterable, Optional


from claude_agy_teamwork.state_domain import (
    AuditFinding,
    FindingArbiterResult,
    FindingDecision,
    RepairObligation,
    ReproductionCase,
    RoundState,
    RoundStateError,
    _require_digest,
)

def _unbound_current_audit(store, filename: str, state: RoundState) -> bool:
    path = store.round_dir / filename
    if not path.exists():
        return False
    try:
        payload = json.loads(path.read_text())
        digest = payload.get("candidate_digest")
        _require_digest(digest)
        return digest == state.candidate_digest
    except (OSError, ValueError, AttributeError, RoundStateError):
        return True

def _validate_execution_evidence(provenance: Any) -> None:
    if not isinstance(provenance, dict):
        raise RoundStateError("execution_provenance must be an object")
    execution_id = provenance.get("execution_id")
    if not isinstance(execution_id, str) or not execution_id.strip():
        raise RoundStateError("execution_provenance execution_id is required")
    evidence_path_str = provenance.get("evidence_path")
    if not isinstance(evidence_path_str, str) or not evidence_path_str.strip():
        raise RoundStateError("execution_provenance evidence_path is required")
    evidence_digest = provenance.get("evidence_digest")
    _require_digest(evidence_digest)

    from claude_agy_teamwork.execution_unit import ExecutionUnitClosureReceipt
    from claude_agy_teamwork.security import capture_candidate_identity
    path = Path(evidence_path_str)
    if not path.exists():
        raise RoundStateError("execution evidence path does not exist")
    if path.is_dir():
        actual_digest = capture_candidate_identity(path, root_binding="evidence").digest
    elif path.is_file():
        actual_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    else:
        raise RoundStateError("execution evidence path is invalid")
    if actual_digest != evidence_digest:
        raise RoundStateError("execution evidence digest mismatch")

    receipt_path = path / "execution-unit" / "execution-unit-closure.json"
    if not receipt_path.is_file():
        receipt_path = path / "execution-unit-closure.json"
    if not receipt_path.is_file():
        raise RoundStateError("execution-unit closure receipt is missing")

    try:
        receipt_data = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt = ExecutionUnitClosureReceipt.from_dict(receipt_data)
    except Exception as exc:
        raise RoundStateError(f"execution-unit closure receipt is malformed: {exc}") from exc

    if not receipt.quiescent:
        raise RoundStateError("execution-unit closure receipt is not quiescent")

    if receipt.unit_id != execution_id:
        raise RoundStateError("execution-unit closure receipt unit_id does not match execution_id")

def _task_config_path(store) -> Path:
    direct = store.round_dir.parent.parent / "task.json"
    if direct.exists():
        return direct
    sibling = store.round_dir.parent / "task.json"
    if sibling.exists():
        return sibling
    return direct

def _require_authoritative_task_config(store) -> dict[str, Any]:
    path = store._task_config_path()
    if not path.is_file():
        raise RoundStateError("task configuration is missing: task.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RoundStateError(f"task configuration is malformed JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise RoundStateError("task configuration must be an object")

    if data.get("schema_version") != "claude-agy-task-v2":
        raise RoundStateError("task configuration schema_version must be 'claude-agy-task-v2'")

    task_id = data.get("task_id")
    if not isinstance(task_id, str) or not task_id.strip():
        raise RoundStateError("task configuration task_id must be a non-empty string")

    scopes = data.get("scopes")
    if not isinstance(scopes, (list, tuple)) or not scopes:
        raise RoundStateError("task configuration scopes must be a non-empty list of relative paths")

    for scope in scopes:
        if not isinstance(scope, str) or not scope.strip():
            raise RoundStateError("task configuration scope must be a non-empty string")
        p = Path(scope)
        if p.is_absolute() or not p.parts or ".." in p.parts:
            raise RoundStateError(f"task configuration scope must be a relative contained path: {scope!r}")
    if len(scopes) != len(set(scopes)):
        raise RoundStateError("task configuration scopes contains duplicates")

    canonical_workspace_path = data.get("canonical_workspace_path")
    if not isinstance(canonical_workspace_path, str) or not canonical_workspace_path.strip():
        raise RoundStateError("task configuration canonical_workspace_path must be a non-empty string")

    workspace_identity = data.get("workspace_identity")
    if not isinstance(workspace_identity, str) or not workspace_identity.strip():
        raise RoundStateError("task configuration workspace_identity must be a non-empty string")

    expected_workspace_identity = f"task://{task_id}/workspace"
    if workspace_identity != expected_workspace_identity:
        raise RoundStateError(
            f"task configuration workspace_identity mismatch: {workspace_identity!r} != expected {expected_workspace_identity!r}"
        )

    return data

def _authoritative_task_config(store) -> Optional[dict[str, Any]]:
    path = store._task_config_path()
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (
                isinstance(data, dict)
                and data.get("schema_version") == "claude-agy-task-v2"
                and "scopes" in data
                and isinstance(data.get("task_id"), str)
                and data.get("task_id").strip()
                and isinstance(data.get("canonical_workspace_path"), str)
                and data.get("canonical_workspace_path").strip()
                and isinstance(data.get("workspace_identity"), str)
                and data.get("workspace_identity") == f"task://{data['task_id']}/workspace"
            ):
                return data
        except Exception:
            return None
    return None

def _validate_audit_bindings(store, audit: dict[str, Any], state: RoundState, *, task_id: Optional[str]=None, canonical_workspace_path: Optional[str]=None, workspace_identity: Optional[str]=None, scope_digest: Optional[str]=None, require_task_config: bool=False) -> None:
    if not isinstance(audit, dict):
        raise RoundStateError("bound audit evidence must be an object")

    if require_task_config:
        task_config = store._require_authoritative_task_config()
    else:
        task_config = store._authoritative_task_config()

    if task_config:
        if task_id is None:
            task_id = task_config.get("task_id")
        elif task_id != task_config.get("task_id"):
            raise RoundStateError(
                f"audit task_id mismatch: authoritative {task_id!r} != task config {task_config.get('task_id')!r}"
            )
        if canonical_workspace_path is None:
            canonical_workspace_path = task_config.get("canonical_workspace_path")
        elif canonical_workspace_path != task_config.get("canonical_workspace_path"):
            raise RoundStateError(
                f"audit canonical workspace path mismatch: authoritative {canonical_workspace_path!r} != task config {task_config.get('canonical_workspace_path')!r}"
            )
        if workspace_identity is None:
            workspace_identity = task_config.get("workspace_identity")
        elif workspace_identity != task_config.get("workspace_identity"):
            raise RoundStateError(
                f"audit workspace identity mismatch: authoritative {workspace_identity!r} != task config {task_config.get('workspace_identity')!r}"
            )
        if "scopes" in task_config:
            derived_scope_digest = hashlib.sha256(
                json.dumps(task_config["scopes"], separators=(",", ":")).encode()
            ).hexdigest()
            if scope_digest is None:
                scope_digest = derived_scope_digest
            elif scope_digest != derived_scope_digest:
                raise RoundStateError(
                    f"audit scope digest mismatch: authoritative {scope_digest!r} != task config {derived_scope_digest!r}"
                )
            if state.scope_digest != derived_scope_digest:
                raise RoundStateError(
                    f"audit scope digest mismatch: state {state.scope_digest!r} != task config {derived_scope_digest!r}"
                )
            if audit.get("scope_digest") != derived_scope_digest:
                raise RoundStateError(
                    f"audit scope digest mismatch: audit {audit.get('scope_digest')!r} != task config {derived_scope_digest!r}"
                )

    # 1. task_id
    if task_id is not None and audit.get("task_id") != task_id:
        raise RoundStateError(
            f"audit task_id mismatch: recorded {audit.get('task_id')!r} != authoritative {task_id!r}"
        )
    elif not audit.get("task_id"):
        raise RoundStateError("audit task_id must be non-empty")

    # 2. round_number
    if audit.get("round_number") != store.round_number:
        raise RoundStateError(
            f"audit round_number mismatch: recorded {audit.get('round_number')} != store {store.round_number}"
        )

    # 3. round_revision relationship
    audit_round_rev = audit.get("round_revision")
    if not isinstance(audit_round_rev, int):
        raise RoundStateError("audit round_revision must be an integer")
    expected_revision = audit_round_rev + (2 if state.audit_decision_ref is not None else 1)
    if state.revision != expected_revision:
        raise RoundStateError(
            f"audit round revision relationship mismatch: state revision {state.revision} != expected {expected_revision} (audit recorded at revision {audit_round_rev})"
        )

    # 4. scope_digest
    if audit.get("scope_digest") != state.scope_digest:
        raise RoundStateError(
            f"audit scope digest mismatch: recorded {audit.get('scope_digest')!r} != state {state.scope_digest!r}"
        )
    if scope_digest is not None:
        if audit.get("scope_digest") != scope_digest:
            raise RoundStateError(
                f"audit scope digest mismatch: recorded {audit.get('scope_digest')!r} != authoritative {scope_digest!r}"
            )
        if state.scope_digest != scope_digest:
            raise RoundStateError(
                f"audit scope digest mismatch: state {state.scope_digest!r} != authoritative {scope_digest!r}"
            )

    # 5. canonical_workspace_path
    if canonical_workspace_path is not None and audit.get("canonical_workspace_path") != canonical_workspace_path:
        raise RoundStateError(
            f"audit canonical workspace path mismatch: recorded {audit.get('canonical_workspace_path')!r} != authoritative {canonical_workspace_path!r}"
        )
    elif not audit.get("canonical_workspace_path"):
        raise RoundStateError("audit canonical_workspace_path must be non-empty")

    # 6. workspace_identity
    if workspace_identity is not None and audit.get("workspace_identity") != workspace_identity:
        raise RoundStateError(
            f"audit workspace identity mismatch: recorded {audit.get('workspace_identity')!r} != authoritative {workspace_identity!r}"
        )
    elif not audit.get("workspace_identity"):
        raise RoundStateError("audit workspace_identity must be non-empty")

    # 7. conversation_id
    if audit.get("conversation_id") != state.conversation_id:
        raise RoundStateError(
            f"audit conversation binding mismatch: recorded {audit.get('conversation_id')!r} != state {state.conversation_id!r}"
        )

    # 8. candidate_digest
    if audit.get("candidate_digest") != state.candidate_digest:
        raise RoundStateError(
            f"audit candidate digest mismatch: recorded {audit.get('candidate_digest')!r} != state {state.candidate_digest!r}"
        )

    # 9. original_review_ref
    if state.claude_review_ref is None or audit.get("original_review_ref") != asdict(state.claude_review_ref):
        raise RoundStateError("audit original review ref mismatch")

    # 10. original_decision_ref
    if state.finding_decision_ref is None or audit.get("original_decision_ref") != asdict(state.finding_decision_ref):
        raise RoundStateError("audit original decision ref mismatch")

def read_audit(store, *, task_id: Optional[str]=None, canonical_workspace_path: Optional[str]=None, workspace_identity: Optional[str]=None, scope_digest: Optional[str]=None) -> dict[str, Any]:
    with store._lock():
        state = store._load_unlocked()
        if state.audit_ref is None:
            raise RoundStateError("audit requires a completed audit")
        audit = store._read_bound_evidence(state.audit_ref)
        store._validate_execution_evidence(audit.get("execution_provenance"))
        store._validate_audit_bindings(
            audit,
            state,
            task_id=task_id,
            canonical_workspace_path=canonical_workspace_path,
            workspace_identity=workspace_identity,
            scope_digest=scope_digest,
            require_task_config=True,
        )
        return audit

def audit_findings(store, *, task_id: Optional[str]=None, canonical_workspace_path: Optional[str]=None, workspace_identity: Optional[str]=None, scope_digest: Optional[str]=None) -> tuple[dict[str, Any], ...]:
    with store._lock():
        state = store._load_unlocked()
        if state.audit_ref is None:
            raise RoundStateError("audit findings require a completed audit")
        audit = store._read_bound_evidence(state.audit_ref)
        store._validate_execution_evidence(audit.get("execution_provenance"))
        store._validate_audit_bindings(
            audit,
            state,
            task_id=task_id,
            canonical_workspace_path=canonical_workspace_path,
            workspace_identity=workspace_identity,
            scope_digest=scope_digest,
            require_task_config=True,
        )
        return tuple(json.loads(json.dumps(item)) for item in audit.get("findings", []))

def record_audit(store, *, task_id: str, scope_digest: str, canonical_workspace_path: str, workspace_identity: str, conversation_id: str, candidate_digest: str, execution_provenance: dict[str, Any], findings: Iterable[dict[str, Any] | AuditFinding]) -> RoundState:
    parsed_findings: list[AuditFinding] = []
    for item in findings:
        if isinstance(item, AuditFinding):
            item.validate()
            parsed_findings.append(item)
        else:
            f = AuditFinding.from_dict(item)
            f.validate()
            parsed_findings.append(f)
    finding_ids = [item.finding_id for item in parsed_findings]
    if len(set(finding_ids)) != len(finding_ids):
        raise RoundStateError("audit findings contain duplicate finding IDs")
    store._validate_execution_evidence(execution_provenance)

    with store._lock():
        state = store._load_unlocked()
        if state.phase not in {"CLEAN", "REPAIR_REQUIRED"}:
            raise RoundStateError("audit requires a completed CLEAN round")
        if state.phase == "REPAIR_REQUIRED" and state.audit_ref is None:
            raise RoundStateError("audit requires a completed CLEAN round")
        if state.conversation_id != conversation_id:
            raise RoundStateError("conversation binding mismatch")
        if state.candidate_digest != candidate_digest:
            raise RoundStateError("candidate digest mismatch")
        if state.scope_digest != scope_digest:
            raise RoundStateError("scope digest mismatch")
        if state.claude_review_ref is None or state.finding_decision_ref is None:
            raise RoundStateError("completed round is missing review or decision ref")

        payload = {
            "schema_version": "claude-agy-audit-v1",
            "task_id": task_id,
            "round_number": store.round_number,
            "round_revision": state.revision,
            "scope_digest": scope_digest,
            "canonical_workspace_path": canonical_workspace_path,
            "workspace_identity": workspace_identity,
            "conversation_id": conversation_id,
            "candidate_digest": candidate_digest,
            "original_review_ref": asdict(state.claude_review_ref),
            "original_decision_ref": asdict(state.finding_decision_ref),
            "execution_provenance": execution_provenance,
            "findings": [f.to_dict() for f in parsed_findings],
        }
        payload = json.loads(json.dumps(payload, sort_keys=True))

        if state.audit_ref is not None:
            existing = store._read_bound_evidence(state.audit_ref)
            store._validate_execution_evidence(existing.get("execution_provenance"))
            store._validate_audit_bindings(
                existing,
                state,
                task_id=task_id,
                canonical_workspace_path=canonical_workspace_path,
                workspace_identity=workspace_identity,
                scope_digest=scope_digest,
                require_task_config=True,
            )
            check_payload = dict(payload)
            check_payload["round_revision"] = existing.get("round_revision")
            if existing == check_payload:
                return state
            raise RoundStateError("completed audit cannot be replaced or modified")

        if store._unbound_current_audit(store.AUDIT_FILENAME, state):
            raise RoundStateError("audit evidence file present without bound state")

        name = f"audit-{uuid.uuid4().hex}.json" if (store.round_dir / store.AUDIT_FILENAME).exists() else store.AUDIT_FILENAME
        evidence = store._atomic_write_json(store.round_dir / name, payload)
        return store._write_state(replace(
            state, audit_ref=evidence, revision=state.revision + 1
        ))

def record_audit_admission(store, *, decisions: Iterable[FindingDecision], arbiter_result: Optional[FindingArbiterResult]=None, task_id: Optional[str]=None, canonical_workspace_path: Optional[str]=None, workspace_identity: Optional[str]=None, scope_digest: Optional[str]=None) -> RoundState:
    rows = tuple(decisions)
    for decision in rows:
        decision.validate()
    if len({row.finding_id for row in rows}) != len(rows):
        raise RoundStateError("audit decision contains a duplicate decision")

    with store._lock():
        state = store._load_unlocked()
        if state.audit_ref is None:
            raise RoundStateError("reopen requires a completed audit")
        if state.phase not in {"CLEAN", "REPAIR_REQUIRED"}:
            raise RoundStateError("reopen requires a completed CLEAN round")
        if store._unbound_current_audit(store.AUDIT_DECISION_FILENAME, state) and state.audit_decision_ref is None:
            raise RoundStateError("audit decision evidence file present without bound state")

        audit = store._read_bound_evidence(state.audit_ref)
        store._validate_execution_evidence(audit.get("execution_provenance"))
        store._validate_audit_bindings(
            audit,
            state,
            task_id=task_id,
            canonical_workspace_path=canonical_workspace_path,
            workspace_identity=workspace_identity,
            scope_digest=scope_digest,
            require_task_config=True,
        )
        audit_findings = audit.get("findings", [])
        audit_by_id = {item["finding_id"]: item for item in audit_findings}
        content_digest = hashlib.sha256(
            json.dumps(audit_findings, sort_keys=True).encode("utf-8")
        ).hexdigest()

        if state.latest_basis is None and state.review_generation >= 3 and audit_by_id:
            if arbiter_result is None:
                raise RoundStateError(
                    "generation 3+ audit findings require a Finding Arbiter result"
                )
            arbiter_result.validate()
            if (
                arbiter_result.candidate_digest != state.candidate_digest
                or arbiter_result.review_generation != state.review_generation
            ):
                raise RoundStateError("Finding Arbiter result binding is stale")
            if arbiter_result.audit_digest != state.audit_ref.digest:
                raise RoundStateError(
                    "Finding Arbiter result audit digest does not match completed audit"
                )
            if arbiter_result.finding_content_digest != content_digest:
                raise RoundStateError(
                    "Finding Arbiter result finding content digest does not match audit findings"
                )
            arbiter_by_id = {
                item.finding_id: item for item in arbiter_result.decisions
            }
            outer_by_id = {item.finding_id: item for item in rows}
            if set(arbiter_by_id) != set(audit_by_id) or any(
                arbiter_by_id[fid] != outer_by_id.get(fid) for fid in audit_by_id
            ):
                raise RoundStateError(
                    "Finding Arbiter result must exactly cover audit findings"
                )
        elif arbiter_result is not None:
            raise RoundStateError(
                "Finding Arbiter result is allowed only for generation 3+"
            )

        for item in rows:
            if item.finding_id not in audit_by_id:
                raise RoundStateError(
                    f"decision for unknown finding {item.finding_id} is prohibited"
                )
        if {item.finding_id for item in rows} != set(audit_by_id):
            raise RoundStateError(
                "audit decisions must account for all audit findings"
            )

        open_blockers = tuple(
            item.finding_id for item in rows
            if item.blocking and item.disposition in {"UPHOLD", "CARRY"}
        )
        obligations: list[RepairObligation] = []
        for item in rows:
            if item.finding_id not in open_blockers:
                continue
            finding = audit_by_id[item.finding_id]
            obligations.append(RepairObligation(
                finding_id=item.finding_id,
                description=finding["description"],
                evidence_refs=tuple(finding.get("evidence_refs", finding.get("evidence", ()))),
                rationale=item.rationale or "",
                closure_criterion=item.closure_criterion or "",
            ))

        if state.latest_basis is not None:
            def audit_case(finding: dict[str, Any], criterion: str) -> ReproductionCase:
                refs = tuple(finding.get('evidence_refs', finding.get('evidence', ())))
                return ReproductionCase(
                    case_id=finding['finding_id'], cause=finding['description'],
                    setup_input='Audit finding; setup not separately recorded. Evidence: ' + '; '.join(refs),
                    expected_result=criterion, closure_criterion=criterion,
                )

            by_id = {item.finding_id: replace(item, cases=(
                audit_case(audit_by_id[item.finding_id], item.closure_criterion),
            )) for item in obligations}
            for decision in rows:
                if decision.disposition != 'DUPLICATE':
                    continue
                target = by_id.get(decision.duplicate_of)
                if target is None:
                    raise RoundStateError('audit duplicate target must remain open; chains/cycles are not allowed')
                if not decision.closure_criterion or not decision.closure_criterion.strip():
                    raise RoundStateError('audit duplicate requires its own case closure criterion')
                case = audit_case(audit_by_id[decision.finding_id], decision.closure_criterion)
                merged = {existing.case_id: existing for existing in target.cases}
                if case.case_id in merged and merged[case.case_id] != case:
                    raise RoundStateError('audit duplicate case identity has conflicting content')
                merged[case.case_id] = case
                by_id[target.finding_id] = replace(target, cases=tuple(merged.values()))
            obligations = [by_id[item.finding_id] for item in obligations]

        phase = "REPAIR_REQUIRED" if open_blockers else "CLEAN"
        payload = {
            "authority": {"kind": "TASK_ORCHESTRATOR" if state.latest_basis else "ROOT", "source": "CURRENT_SESSION"},
            "arbiter_result": asdict(arbiter_result) if arbiter_result else None,
            "audit_digest": state.audit_ref.digest,
            "finding_content_digest": content_digest,
            "candidate_digest": state.candidate_digest,
            "review_generation": state.review_generation,
            "audit_ref": asdict(state.audit_ref),
            "decisions": [asdict(item) for item in rows],
            "phase": phase,
        }
        payload = json.loads(json.dumps(payload, sort_keys=True))

        if state.audit_decision_ref is not None:
            existing = store._read_bound_evidence(state.audit_decision_ref)
            if existing == payload:
                return state
            raise RoundStateError("completed audit decision cannot be replaced")

        name = f"audit-decision-{uuid.uuid4().hex}.json" if (store.round_dir / store.AUDIT_DECISION_FILENAME).exists() else store.AUDIT_DECISION_FILENAME
        evidence = store._atomic_write_json(store.round_dir / name, payload)
        return store._write_state(replace(
            state,
            phase=phase,
            audit_decision_ref=evidence,
            open_blocking_findings=open_blockers,
            repair_obligations=tuple(obligations),
            revision=state.revision + 1,
        ))
