"""state persistence operations."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional


from claude_agy_teamwork.state_domain import (
    EvidenceRef,
    FinishResult,
    OperationState,
    PHASES,
    ProductionHandoff,
    RepairObligation,
    ReproductionCase,
    RoundState,
    RoundStateError,
    SCHEMA_VERSION,
    _require_digest,
    _require_strings,
)

@contextlib.contextmanager
def _lock(store) -> Iterator[None]:
    store.round_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(store.lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)

def _finish_from(value: Optional[dict[str, Any]]) -> Optional[FinishResult]:
    if value is None:
        return None
    for name in ("tests_run", "repair_evidence", "unresolved_blockers"):
        if not isinstance(value.get(name), list):
            raise RoundStateError(f"finish {name} must be an array of strings")
    return FinishResult(
        work_summary=value["work_summary"],
        tests_run=tuple(value["tests_run"]),
        repair_evidence=tuple(value["repair_evidence"]),
        internal_review_completed=value["internal_review_completed"],
        unresolved_blockers=tuple(value["unresolved_blockers"]),
        extra_fields=value.get("extra_fields", {}),
    )

def _evidence_from(value: Optional[dict[str, Any]]) -> Optional[EvidenceRef]:
    return EvidenceRef(**value) if value is not None else None

def _operation_from(value: Optional[dict[str, Any]]) -> Optional[OperationState]:
    return OperationState(**value) if value is not None else None

def _obligations_from(values: list[dict[str, Any]]) -> tuple[RepairObligation, ...]:
    return tuple(
        RepairObligation(
            finding_id=value["finding_id"],
            description=value["description"],
            evidence_refs=tuple(value["evidence_refs"]),
            rationale=value["rationale"],
            closure_criterion=value["closure_criterion"],
            cases=tuple(ReproductionCase(**case) for case in value.get("cases", ())),
        )
        for value in values
    )

def _handoff_from(store, value: Optional[dict[str, Any]]) -> Optional[ProductionHandoff]:
    if value is None:
        return None
    value = dict(value)
    value["production_reframe_ref"] = store._evidence_from(value.get("production_reframe_ref"))
    return ProductionHandoff(**value)

def _decode(store, value: dict[str, Any]) -> RoundState:
    if value.get("schema_version") != SCHEMA_VERSION:
        raise RoundStateError("unsupported round-state schema")
    try:
        state = RoundState(
            round_number=value["round_number"], conversation_id=value["conversation_id"],
            scope_digest=value["scope_digest"], predecessor_digest=value["predecessor_digest"],
            phase=value["phase"], candidate_digest=value["candidate_digest"],
            candidate_path=value["candidate_path"], finish=store._finish_from(value["finish"]),
            claude_review_ref=store._evidence_from(value["claude_review_ref"]),
            finding_decision_ref=store._evidence_from(value["finding_decision_ref"]),
            completed_review_digests=tuple(value["completed_review_digests"]),
            open_blocking_findings=tuple(value["open_blocking_findings"]),
            repair_obligations=store._obligations_from(value["repair_obligations"]),
            active_operation=store._operation_from(value["active_operation"]),
            finalize_failures=value.get("finalize_failures", 0),
            finalize_retry_limit=value.get("finalize_retry_limit", 2),
            finalize_retry_resolution=value.get("finalize_retry_resolution"),
            revision=value["revision"],
            audit_ref=store._evidence_from(value.get("audit_ref")),
            audit_decision_ref=store._evidence_from(value.get("audit_decision_ref")),
            production_reframe_ref=store._evidence_from(
                value.get("production_reframe_ref")
            ),
            handoff_from_conversation_id=value.get("handoff_from_conversation_id"),
            production_handoff=store._handoff_from(value.get("production_handoff")),
            latest_basis=value.get("latest_basis"),
            current_checks=tuple(value.get("current_checks", ())),
        )
    except (KeyError, TypeError) as exc:
        raise RoundStateError("round-state.json has an invalid shape") from exc
    store._validate_state(state)
    return state

def _validate_state(store, state: RoundState) -> None:
    if state.round_number != store.round_number or state.phase not in PHASES:
        raise RoundStateError("invalid round state identity or phase")
    if (
        isinstance(state.finalize_failures, bool)
        or not isinstance(state.finalize_failures, int)
        or state.finalize_failures < 0
    ):
        raise RoundStateError("finalize_failures must be a non-negative integer")
    if (isinstance(state.finalize_retry_limit, bool) or not isinstance(state.finalize_retry_limit, int)
        or state.finalize_retry_limit < 0):
        raise RoundStateError("finalize_retry_limit must be a non-negative integer")
    if state.finalize_retry_resolution is not None and (
        not isinstance(state.finalize_retry_resolution, str) or not state.finalize_retry_resolution.strip()
    ):
        raise RoundStateError("finalize_retry_resolution must describe the resolved cause")
    if state.conversation_id is not None and (
        not isinstance(state.conversation_id, str)
        or not state.conversation_id.strip()
    ):
        raise RoundStateError("conversation_id must be a non-empty string when known")
    if state.handoff_from_conversation_id is not None:
        if (
            not isinstance(state.handoff_from_conversation_id, str)
            or not state.handoff_from_conversation_id.strip()
            or state.round_number == 1
            or state.predecessor_digest is None
            or state.handoff_from_conversation_id == state.conversation_id
        ):
            raise RoundStateError("invalid handoff predecessor conversation binding")
    handoff = state.production_handoff
    if handoff is not None:
        if (
            not isinstance(handoff.original_revision, int)
            or isinstance(handoff.original_revision, bool)
            or handoff.original_revision < 1
            or handoff.original_revision >= state.revision
            or handoff.original_conversation_id != state.handoff_from_conversation_id
            or handoff.original_conversation_id == state.conversation_id
            or handoff.scope_digest != state.scope_digest
            or handoff.predecessor_digest != state.predecessor_digest
            or handoff.production_reframe_ref != state.production_reframe_ref
        ):
            raise RoundStateError("production handoff state binding mismatch")
        for value in (handoff.task_id, handoff.original_conversation_id,
                      handoff.canonical_workspace_path, handoff.workspace_identity):
            if not isinstance(value, str) or not value.strip():
                raise RoundStateError("production handoff context is invalid")
        for digest in (handoff.goal_digest, handoff.live_workspace_digest,
                       handoff.repair_obligations_digest, handoff.review_history_digest):
            _require_digest(digest)
    _require_digest(state.scope_digest)
    _require_digest(state.predecessor_digest, nullable=True)
    for digest in state.completed_review_digests:
        _require_digest(digest)
    if len(set(state.completed_review_digests)) != len(state.completed_review_digests):
        raise RoundStateError("completed review digests must be unique")
    _require_strings(state.open_blocking_findings, field_name="open_blocking_findings")
    for obligation in state.repair_obligations:
        obligation.validate()
    if tuple(item.finding_id for item in state.repair_obligations) != state.open_blocking_findings:
        raise RoundStateError("repair obligations must exactly bind open blocking findings")
    if state.phase != "PRODUCING":
        if state.conversation_id is None:
            raise RoundStateError("frozen candidate requires a conversation_id")
        _require_digest(state.candidate_digest)
        if not state.candidate_path:
            raise RoundStateError("frozen candidate path is required")
    if state.phase in {"REVIEWED", "CLEAN", "REPAIR_REQUIRED"} and (
        state.finish is None or state.claude_review_ref is None
    ):
        raise RoundStateError("reviewed state requires finish and Claude review")
    if store._unbound_current_audit(store.AUDIT_FILENAME, state) and state.audit_ref is None:
        raise RoundStateError("audit evidence file present without bound state")
    if state.audit_ref is not None:
        _require_digest(state.audit_ref.digest)
        audit_path = store.round_dir / state.audit_ref.path
        if not audit_path.is_file():
            raise RoundStateError("bound audit evidence file is missing")
        payload = audit_path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != state.audit_ref.digest:
            raise RoundStateError("audit evidence digest mismatch")
        try:
            audit_data = json.loads(payload.decode("utf-8"))
        except Exception as exc:
            raise RoundStateError("bound audit evidence is invalid JSON") from exc
        store._validate_execution_evidence(audit_data.get("execution_provenance"))
        store._validate_audit_bindings(audit_data, state)
    if store._unbound_current_audit(store.AUDIT_DECISION_FILENAME, state) and state.audit_decision_ref is None:
        raise RoundStateError("audit decision evidence file present without bound state")
    if state.audit_decision_ref is not None:
        _require_digest(state.audit_decision_ref.digest)
        decision_path = store.round_dir / state.audit_decision_ref.path
        if not decision_path.is_file():
            raise RoundStateError("bound audit decision evidence file is missing")
        if hashlib.sha256(decision_path.read_bytes()).hexdigest() != state.audit_decision_ref.digest:
            raise RoundStateError("audit decision evidence digest mismatch")
    if state.production_reframe_ref is not None:
        _require_digest(state.production_reframe_ref.digest)
        reframe_path = store.round_dir / state.production_reframe_ref.path
        if not reframe_path.is_file():
            raise RoundStateError("bound production reframe evidence is missing")
        payload = reframe_path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != state.production_reframe_ref.digest:
            raise RoundStateError("production reframe evidence digest mismatch")
        try:
            evidence = json.loads(payload.decode("utf-8"))
        except Exception as exc:
            raise RoundStateError("production reframe evidence is invalid JSON") from exc
        if not isinstance(evidence, dict):
            raise RoundStateError("production reframe evidence must be an object")
        if (
            evidence.get("schema_version") != "claude-agy-production-reframe-v1"
            or evidence.get("round_number") != state.round_number
            or evidence.get("scope_digest") != state.scope_digest
            or evidence.get("predecessor_digest") != state.predecessor_digest
            or evidence.get("conversation_id") != (
                handoff.original_conversation_id if handoff else state.conversation_id
            )
        ):
            raise RoundStateError("production reframe state binding mismatch")

def _atomic_write_json(store, path: Path, value: dict[str, Any]) -> EvidenceRef:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with open(temp, "xb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)
    directory_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)
    return EvidenceRef(path=path.name, digest=hashlib.sha256(payload).hexdigest())

def _write_state(store, state: RoundState) -> RoundState:
    store._validate_state(state)
    store._atomic_write_json(store.state_path, asdict(state))
    return state

def _load_unlocked(store) -> RoundState:
    try:
        value = json.loads(store.state_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RoundStateError("round-state.json is missing or invalid") from exc
    if not isinstance(value, dict):
        raise RoundStateError("round-state.json must be an object")
    return store._decode(value)

def create(store, *, conversation_id: Optional[str], scope_digest: str, predecessor_digest: Optional[str], carried_blocking_findings: Iterable[str]=(), carried_repair_obligations: Iterable[RepairObligation]=(), completed_review_digests: Iterable[str]=(), handoff_from_conversation_id: Optional[str]=None, latest_basis: Optional[dict[str, Any]]=None) -> RoundState:
    carried_ids = _require_strings(
        carried_blocking_findings, field_name="carried_blocking_findings"
    )
    obligations = tuple(carried_repair_obligations)
    for obligation in obligations:
        obligation.validate()
    if tuple(item.finding_id for item in obligations) != carried_ids:
        raise RoundStateError(
            "carried repair obligations must bind every carried blocking finding"
        )
    state = RoundState(
        round_number=store.round_number, conversation_id=conversation_id,
        scope_digest=scope_digest, predecessor_digest=predecessor_digest,
        completed_review_digests=tuple(dict.fromkeys(completed_review_digests)),
        open_blocking_findings=carried_ids,
        repair_obligations=obligations,
        handoff_from_conversation_id=handoff_from_conversation_id,
        latest_basis=latest_basis,
    )
    with store._lock():
        if store.state_path.exists():
            existing = store._load_unlocked()
            if existing.phase == "PRODUCING" and (
                existing.round_number,
                existing.conversation_id,
                existing.scope_digest,
                existing.predecessor_digest,
                existing.completed_review_digests,
                existing.open_blocking_findings,
                existing.repair_obligations,
                existing.handoff_from_conversation_id,
                existing.latest_basis,
            ) == (
                state.round_number,
                state.conversation_id,
                state.scope_digest,
                state.predecessor_digest,
                state.completed_review_digests,
                state.open_blocking_findings,
                state.repair_obligations,
                state.handoff_from_conversation_id,
                state.latest_basis,
            ):
                return existing
            raise RoundStateError("round already exists")
        return store._write_state(state)

def load(store) -> RoundState:
    with store._lock():
        return store._load_unlocked()

def _read_bound_evidence(store, evidence: EvidenceRef) -> dict[str, Any]:
    payload = (store.round_dir / evidence.path).read_bytes()
    if hashlib.sha256(payload).hexdigest() != evidence.digest:
        raise RoundStateError("bound evidence digest mismatch")
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise RoundStateError("bound evidence must be an object")
    return value
