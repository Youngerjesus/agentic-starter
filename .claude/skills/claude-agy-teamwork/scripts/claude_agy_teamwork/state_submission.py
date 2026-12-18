"""state submission operations."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import replace
from typing import Optional


from claude_agy_teamwork.state_domain import (
    EvidenceRef,
    FinishResult,
    OperationState,
    RoundState,
    RoundStateError,
    _require_digest,
)

def freeze(store, *, candidate_digest: str, candidate_path: str, conversation_id: Optional[str]=None) -> RoundState:
    _require_digest(candidate_digest)
    if not isinstance(candidate_path, str) or not candidate_path.strip():
        raise RoundStateError("candidate_path is required")
    with store._lock():
        state = store._load_unlocked()
        bound_conversation = state.conversation_id or conversation_id
        if (
            state.conversation_id is not None
            and conversation_id is not None
            and state.conversation_id != conversation_id
        ):
            raise RoundStateError("candidate conversation binding changed")
        if bound_conversation is None:
            raise RoundStateError("freezing requires a conversation_id")
        if state.phase == "FROZEN" and (
            state.candidate_digest,
            state.candidate_path,
            state.conversation_id,
        ) == (candidate_digest, candidate_path, bound_conversation):
            return state
        if state.phase != "PRODUCING":
            raise RoundStateError("only a producing round can be frozen")
        from claude_agy_teamwork.provider_runtime import (
            CURRENT_CANDIDATE_DIGEST,
            CURRENT_ROUND_DIR,
        )
        CURRENT_CANDIDATE_DIGEST.set(candidate_digest)
        CURRENT_ROUND_DIR.set(store.round_dir)
        return store._write_state(replace(
            state, phase="FROZEN", candidate_digest=candidate_digest,
            candidate_path=candidate_path, conversation_id=bound_conversation,
            revision=state.revision + 1,
        ))

def record_finish(store, finish: FinishResult) -> RoundState:
    finish.validate()
    with store._lock():
        state = store._load_unlocked()
        if state.finish == finish:
            return state
        if state.phase != "FROZEN" or state.finish is not None:
            raise RoundStateError("finish may be recorded once on a frozen candidate")
        return store._write_state(replace(state, finish=finish, revision=state.revision + 1))

def recover_submission(store, *, candidate_digest: str, candidate_path: str, conversation_id: str, finish: FinishResult, review: Optional[dict]=None, source_refresh: bool=False, refreshed_basis: Optional[dict]=None) -> RoundState:
    """Publish recovered finish and any current review in one state write.

    An interruption before that write leaves PRODUCING retryable. A replay
    after it must match the exact snapshot, finish and imported findings.
    """
    from claude_agy_teamwork.provider_runtime import (
        validate_review_bundle_structure, CURRENT_CANDIDATE_DIGEST, CURRENT_ROUND_DIR,
    )
    _require_digest(candidate_digest)
    finish.validate()
    if not isinstance(candidate_path, str) or not candidate_path.strip() or not conversation_id:
        raise RoundStateError('recovered candidate binding is incomplete')
    if review is not None:
        try:
            validate_review_bundle_structure(review, candidate_digest=candidate_digest)
        except ValueError as exc:
            raise RoundStateError(str(exc)) from exc
        if review['disposition'] not in ('PASS', 'FINDINGS'):
            raise RoundStateError('recovery requires a completed current review')
    if source_refresh and review is None:
        raise RoundStateError('source refresh requires current independent review')
    with store._lock():
        state = store._load_unlocked()
        legacy_ack = (state.phase == 'FROZEN' and state.finish is None
            and state.active_operation is not None
            and state.active_operation.kind == 'FINALIZE_ONLY'
            and state.active_operation.status == 'ACKED')
        if (state.active_operation is not None and not legacy_ack) or state.conversation_id != conversation_id:
            raise RoundStateError('recovered provider binding changed or operation is active')
        if state.phase != 'PRODUCING':
            if (state.phase not in ('FROZEN', 'REVIEWED', 'CLEAN', 'REPAIR_REQUIRED')
                or (not source_refresh and (state.candidate_digest, state.candidate_path) != (candidate_digest, candidate_path))
                or state.finish not in (None, finish)):
                raise RoundStateError('recovered submission replay does not match')
            if source_refresh and state.claude_review_ref and (state.candidate_digest, state.candidate_path) == (candidate_digest, candidate_path):
                saved_review = store._read_bound_evidence(state.claude_review_ref)
                if saved_review == review and (refreshed_basis is None or state.latest_basis == refreshed_basis):
                    return state
            if state.claude_review_ref and not source_refresh:
                saved_review = store._read_bound_evidence(state.claude_review_ref)
                if review is not None and saved_review != review:
                    raise RoundStateError('recovered review replay does not match')
                return state
            if state.finish == finish and review is None:
                return state
        elif any(value is not None for value in (state.candidate_digest, state.candidate_path,
                state.finish, state.claude_review_ref, state.finding_decision_ref)):
            raise RoundStateError('recovery requires an unpublished candidate')
        reference = None
        completed = state.completed_review_digests
        if review is not None:
            retained = []
            for path in store.round_dir.glob('claude-review*.json'):
                value = json.loads(path.read_text())
                if source_refresh and (not isinstance(value, dict) or value.get('candidate_digest') != candidate_digest):
                    continue
                if (not state.latest_basis and not source_refresh) or (
                    isinstance(value, dict)
                    and value.get('current_confirmation', {}).get('round_number') == review['current_confirmation']['round_number']
                    and value.get('current_confirmation', {}).get('requirements_digest') == review['current_confirmation']['requirements_digest']
                ):
                    retained.append((path, value))
            if retained:
                if len(retained) != 1 or retained[0][1] != review:
                    raise RoundStateError('retained recovery review differs; findings must be preserved')
                path = retained[0][0]
                reference = EvidenceRef(path.name, hashlib.sha256(path.read_bytes()).hexdigest())
            else:
                name = f'claude-review-{uuid.uuid4().hex}.json' if (source_refresh or state.latest_basis or (store.round_dir / store.REVIEW_FILENAME).exists() and state.claude_review_ref is None) else store.REVIEW_FILENAME
                reference = store._atomic_write_json(store.round_dir / name, review)
            if candidate_digest not in completed:
                completed = completed + (candidate_digest,)
        CURRENT_CANDIDATE_DIGEST.set(candidate_digest)
        CURRENT_ROUND_DIR.set(store.round_dir)
        return store._write_state(replace(state,
            phase='REVIEWED' if review is not None else 'FROZEN',
            candidate_digest=candidate_digest, candidate_path=candidate_path,
            conversation_id=conversation_id, finish=finish, active_operation=None,
            claude_review_ref=reference, completed_review_digests=completed,
            latest_basis=refreshed_basis if refreshed_basis is not None else state.latest_basis,
            finding_decision_ref=None if source_refresh else state.finding_decision_ref,
            revision=state.revision + 1))

def approve_finalize_retry(store, *, conversation_id: str, candidate_digest: str, additional_attempts: int, cause_resolution: str) -> RoundState:
    """Record TO's finite allowance after engine confirms quiescence and cause repair."""
    _require_digest(candidate_digest)
    if isinstance(additional_attempts, bool) or not isinstance(additional_attempts, int) or additional_attempts <= 0:
        raise RoundStateError("additional attempts must be a positive integer")
    if not isinstance(cause_resolution, str) or not cause_resolution.strip():
        raise RoundStateError("finalize retry requires cause resolution")
    with store._lock():
        state = store._load_unlocked()
        if (state.phase != "FROZEN" or state.finish is not None
            or state.conversation_id != conversation_id or state.candidate_digest != candidate_digest):
            raise RoundStateError("retry approval must match the frozen candidate and conversation")
        operation = state.active_operation
        if operation is None or operation.kind != "FINALIZE_ONLY" or operation.status != "FAILED":
            raise RoundStateError("retry approval requires a failed finalize operation")
        return store._write_state(replace(state,
            finalize_retry_limit=state.finalize_failures + additional_attempts,
            finalize_retry_resolution=cause_resolution.strip(), revision=state.revision + 1))

def begin_finalize_only(store, *, conversation_id: str, candidate_digest: str, attempt_id: str) -> RoundState:
    """Reserve a summary-only retry without reopening the frozen workspace."""
    with store._lock():
        state = store._load_unlocked()
        if (
            state.phase != "FROZEN"
            or state.finish is not None
            or state.conversation_id != conversation_id
            or state.candidate_digest != candidate_digest
        ):
            raise RoundStateError("finalize-only must match the frozen candidate and conversation")
        if state.finalize_failures >= state.finalize_retry_limit:
            raise RoundStateError("same-conversation finalizer retry limit reached")
        operation_kind = "FINALIZE_ONLY"
        if state.active_operation is not None:
            operation = state.active_operation
            if (
                operation.kind == operation_kind
                and operation.attempt_id == attempt_id
                and operation.status == "RUNNING"
            ):
                return state
            if operation.kind != "FINALIZE_ONLY" or operation.status != "FAILED":
                raise RoundStateError("another round operation is already active")
        operation = OperationState(
            kind=operation_kind, status="RUNNING", attempt_id=attempt_id
        )
        return store._write_state(replace(
            state, active_operation=operation, revision=state.revision + 1
        ))

def fail_finalize_only(store, *, attempt_id: str, error: str) -> RoundState:
    if not isinstance(error, str) or not error.strip():
        raise RoundStateError("finalize-only failure requires an error")
    with store._lock():
        state = store._load_unlocked()
        operation = state.active_operation
        if (
            state.phase != "FROZEN"
            or state.finish is not None
            or operation is None
            or operation.kind != "FINALIZE_ONLY"
            or operation.status != "RUNNING"
            or operation.attempt_id != attempt_id
        ):
            raise RoundStateError("no matching finalize-only attempt is running")
        failed = replace(operation, status="FAILED", error=error.strip())
        return store._write_state(replace(
            state, active_operation=failed,
            finalize_failures=state.finalize_failures + 1,
            revision=state.revision + 1,
        ))

def complete_finalize_only(store, *, conversation_id: str, candidate_digest: str, finish: FinishResult, attempt_id: str) -> RoundState:
    finish.validate()
    with store._lock():
        state = store._load_unlocked()
        operation = state.active_operation
        if (
            state.phase != "FROZEN"
            or state.finish is not None
            or state.candidate_digest != candidate_digest
            or operation is None
            or operation.kind != "FINALIZE_ONLY"
            or operation.status != "RUNNING"
            or operation.attempt_id != attempt_id
        ):
            raise RoundStateError("finalize-only must match the frozen candidate and conversation")
        if state.conversation_id != conversation_id:
            raise RoundStateError("finalize-only must match the frozen candidate and conversation")
        return store._write_state(replace(
            state, finish=finish, active_operation=None,
            revision=state.revision + 1,
        ))

def rebind_snapshot(store, *, candidate_digest: str, candidate_path: str) -> RoundState:
    """Bind TO's selected current snapshot and discard authority of stale checks."""
    _require_digest(candidate_digest)
    if not isinstance(candidate_path, str) or not candidate_path.strip():
        raise RoundStateError("snapshot candidate path is required")
    with store._lock():
        state = store._load_unlocked()
        if (state.phase not in ("FROZEN", "REVIEWED", "CLEAN", "REPAIR_REQUIRED")
            or state.active_operation is not None or state.finish is None
            or state.candidate_digest is None or state.candidate_path is None):
            raise RoundStateError("snapshot rebind requires an idle submitted candidate with valid finish")
        if (state.candidate_digest, state.candidate_path) == (candidate_digest, candidate_path):
            return state
        from claude_agy_teamwork.provider_runtime import CURRENT_CANDIDATE_DIGEST
        CURRENT_CANDIDATE_DIGEST.set(candidate_digest)
        return store._write_state(replace(state, phase="FROZEN",
            candidate_digest=candidate_digest, candidate_path=candidate_path,
            claude_review_ref=None, finding_decision_ref=None, audit_ref=None,
            audit_decision_ref=None, current_checks=(), revision=state.revision + 1))


def freeze_and_record_finish(store, *, candidate_digest: str, candidate_path: str,
                             finish: FinishResult, conversation_id: Optional[str] = None) -> RoundState:
    """Commit the verified WORK report and its candidate in the same atomic state write.

    The producer owns actual invocation/ACK verification. This boundary only
    checks the persisted conversation and candidate transition; it cannot grant
    authority to a report independently of the producer.
    """
    _require_digest(candidate_digest)
    finish.validate()
    if not isinstance(candidate_path, str) or not candidate_path.strip():
        raise RoundStateError('candidate_path is required')
    with store._lock():
        state = store._load_unlocked()
        bound_conversation = state.conversation_id or conversation_id
        if state.conversation_id is not None and conversation_id is not None and state.conversation_id != conversation_id:
            raise RoundStateError('candidate conversation binding changed')
        if bound_conversation is None:
            raise RoundStateError('freezing requires a conversation_id')
        if state.phase == 'FROZEN' and (state.candidate_digest, state.candidate_path, state.conversation_id) == (candidate_digest, candidate_path, bound_conversation):
            if state.finish == finish:
                return state
            if state.finish is not None or state.active_operation is not None:
                raise RoundStateError('finish may be recorded once on an idle frozen candidate')
        elif state.phase != 'PRODUCING' or state.active_operation is not None:
            raise RoundStateError('only an idle producing round can be frozen')
        from claude_agy_teamwork.provider_runtime import CURRENT_CANDIDATE_DIGEST, CURRENT_ROUND_DIR
        result = store._write_state(replace(state, phase='FROZEN',
            candidate_digest=candidate_digest, candidate_path=candidate_path,
            conversation_id=bound_conversation, finish=finish, revision=state.revision + 1))
        CURRENT_CANDIDATE_DIGEST.set(candidate_digest)
        CURRENT_ROUND_DIR.set(store.round_dir)
        return result
