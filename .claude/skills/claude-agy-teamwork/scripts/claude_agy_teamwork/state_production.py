"""state production operations."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Optional


from claude_agy_teamwork.state_domain import (
    EvidenceRef,
    OperationState,
    ProductionHandoff,
    RepairObligation,
    RoundState,
    RoundStateError,
    _require_digest,
)

def _repair_obligations_digest(obligations: tuple[RepairObligation, ...]) -> str:
    payload = json.dumps(
        [{k: v for k, v in asdict(item).items() if k != "cases" or v} for item in obligations],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()

def _review_history_digest(completed_review_digests: tuple[str, ...]) -> str:
    payload = json.dumps(
        list(completed_review_digests), separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()

def _validate_reframe_input(*, directive: str, finding_outcomes: dict[str, str], expected_findings: tuple[str, ...]) -> dict[str, str]:
    if not isinstance(directive, str) or not directive.strip():
        raise RoundStateError("production reframe directive is required")
    if not isinstance(finding_outcomes, dict) or any(
        not isinstance(key, str)
        or not key.strip()
        or not isinstance(value, str)
        or not value.strip()
        for key, value in finding_outcomes.items()
    ):
        raise RoundStateError("production reframe finding outcomes are invalid")
    if set(finding_outcomes) != set(expected_findings):
        raise RoundStateError(
            "production reframe outcomes must exactly cover open findings"
        )
    return {key: finding_outcomes[key].strip() for key in sorted(finding_outcomes)}

def _validate_reframe_lineage(state: RoundState) -> None:
    if state.conversation_id is None:
        raise RoundStateError(
            "production reframe requires an existing conversation"
        )
    if state.round_number == 1:
        if (
            state.predecessor_digest is not None
            or state.completed_review_digests
            or state.open_blocking_findings
            or state.repair_obligations
            or state.handoff_from_conversation_id is not None
        ):
            raise RoundStateError("production reframe initial round lineage is invalid")
    elif state.predecessor_digest is None:
        raise RoundStateError(
            "production reframe requires existing repair conversation and predecessor"
        )

def record_production_reframe(store, *, task_id: str, goal_digest: str, live_workspace_digest: str, canonical_workspace_path: str, workspace_identity: str, directive: str, finding_outcomes: dict[str, str], abandoned_execution_receipts: tuple[EvidenceRef, ...]) -> RoundState:
    """Append a Root-owned production pivot without rewriting repair history."""
    _require_digest(live_workspace_digest)
    _require_digest(goal_digest)
    if not isinstance(task_id, str) or not task_id.strip():
        raise RoundStateError("production reframe task_id is required")
    if (
        not isinstance(canonical_workspace_path, str)
        or not canonical_workspace_path.strip()
        or not Path(canonical_workspace_path).is_absolute()
        or not isinstance(workspace_identity, str)
        or workspace_identity != f"task://{task_id}/workspace"
    ):
        raise RoundStateError("production reframe workspace binding is invalid")
    for receipt in abandoned_execution_receipts:
        if not isinstance(receipt, EvidenceRef):
            raise RoundStateError("abandoned execution receipt reference is invalid")
        _require_digest(receipt.digest)
    with store._lock():
        state = store._load_unlocked()
        if state.production_handoff is not None:
            raise RoundStateError("production reframe cannot be recorded after handoff")
        outcomes = store._validate_reframe_input(
            directive=directive,
            finding_outcomes=finding_outcomes,
            expected_findings=state.open_blocking_findings,
        )
        if (
            state.phase != "PRODUCING"
            or state.candidate_digest is not None
            or state.candidate_path is not None
            or state.finish is not None
            or state.claude_review_ref is not None
            or state.finding_decision_ref is not None
        ):
            raise RoundStateError(
                "production reframe requires an unpublished PRODUCING round"
            )
        if state.active_operation is not None:
            raise RoundStateError("production reframe rejects an active operation")
        store._validate_reframe_lineage(state)

        path = store.round_dir / store.PRODUCTION_REFRAME_FILENAME
        if state.production_reframe_ref is not None:
            existing = store._read_bound_evidence(state.production_reframe_ref)
            expected = dict(existing)
            expected.update({
                "live_workspace_digest": live_workspace_digest,
                "directive": directive.strip(),
                "finding_outcomes": outcomes,
                "abandoned_execution_receipts": [
                    asdict(item) for item in abandoned_execution_receipts
                ],
            })
            if existing != expected:
                raise RoundStateError("production reframe cannot be replaced")
            store._validate_reframe_bindings(
                existing,
                state,
                task_id=task_id,
                goal_digest=goal_digest,
                live_workspace_digest=live_workspace_digest,
                canonical_workspace_path=canonical_workspace_path,
                workspace_identity=workspace_identity,
            )
            return state

        evidence = {
            "schema_version": "claude-agy-production-reframe-v1",
            "task_id": task_id,
            "goal_digest": goal_digest,
            "round_number": state.round_number,
            "round_revision": state.revision,
            "live_workspace_digest": live_workspace_digest,
            "predecessor_digest": state.predecessor_digest,
            "conversation_id": state.conversation_id,
            "canonical_workspace_path": canonical_workspace_path,
            "workspace_identity": workspace_identity,
            "scope_digest": state.scope_digest,
            "repair_obligations_digest": store._repair_obligations_digest(
                state.repair_obligations
            ),
            "review_history_digest": store._review_history_digest(
                state.completed_review_digests
            ),
            "directive": directive.strip(),
            "finding_outcomes": outcomes,
            "abandoned_execution_receipts": [
                asdict(item) for item in abandoned_execution_receipts
            ],
        }
        payload = json.dumps(
            evidence, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        if path.exists():
            if path.read_bytes() != payload:
                raise RoundStateError("production reframe evidence already differs")
            ref = EvidenceRef(path=path.name, digest=hashlib.sha256(payload).hexdigest())
        else:
            ref = store._atomic_write_json(path, evidence)
        return store._write_state(replace(
            state,
            production_reframe_ref=ref,
            revision=state.revision + 1,
        ))

def _validate_reframe_bindings(store, evidence: dict[str, Any], state: RoundState, *, task_id: str, goal_digest: str, live_workspace_digest: Optional[str], canonical_workspace_path: str, workspace_identity: str) -> None:
    state = store._production_reframe_context(
        state, task_id=task_id, goal_digest=goal_digest,
        canonical_workspace_path=canonical_workspace_path,
        workspace_identity=workspace_identity,
    )
    store._validate_reframe_lineage(state)
    required_fields = {
        "schema_version", "task_id", "goal_digest", "round_number",
        "round_revision", "live_workspace_digest", "predecessor_digest",
        "conversation_id", "canonical_workspace_path", "workspace_identity",
        "scope_digest", "repair_obligations_digest", "review_history_digest",
        "directive", "finding_outcomes", "abandoned_execution_receipts",
    }
    strengthened_fields = {"goal_digest", "review_history_digest"}
    present_strengthened = strengthened_fields & set(evidence)
    if present_strengthened and present_strengthened != strengthened_fields:
        raise RoundStateError(
            "production reframe strengthened digest fields must both be present or absent"
        )
    legacy = not present_strengthened
    expected_fields = required_fields - strengthened_fields if legacy else required_fields
    if set(evidence) != expected_fields:
        raise RoundStateError("production reframe evidence fields are invalid")
    bindings = {
        "schema_version": "claude-agy-production-reframe-v1",
        "task_id": task_id,
        "round_number": state.round_number,
        "predecessor_digest": state.predecessor_digest,
        "conversation_id": state.conversation_id,
        "canonical_workspace_path": canonical_workspace_path,
        "workspace_identity": workspace_identity,
        "scope_digest": state.scope_digest,
        "repair_obligations_digest": store._repair_obligations_digest(
            state.repair_obligations
        ),
    }
    if not legacy:
        bindings.update({
            "goal_digest": goal_digest,
            "review_history_digest": store._review_history_digest(
                state.completed_review_digests
            ),
        })
    _require_digest(evidence.get("live_workspace_digest"))
    _require_digest(goal_digest)
    if (
        live_workspace_digest is not None
        and evidence.get("live_workspace_digest") != live_workspace_digest
    ):
        raise RoundStateError(
            "production reframe live workspace digest binding mismatch"
        )
    for key, expected in bindings.items():
        if evidence.get(key) != expected:
            label = key.replace("_", " ")
            raise RoundStateError(f"production reframe {label} binding mismatch")
    revision = evidence.get("round_revision")
    if (
        isinstance(revision, bool)
        or not isinstance(revision, int)
        or revision < 1
        or revision >= state.revision
    ):
        raise RoundStateError("production reframe revision binding mismatch")
    if legacy and (
        state.revision != revision + 1
        or not state.completed_review_digests
        or state.completed_review_digests[-1] != state.predecessor_digest
    ):
        raise RoundStateError(
            "legacy production reframe durable lineage binding mismatch"
        )

def read_production_reframe(store, *, task_id: str, goal_digest: str, live_workspace_digest: str, canonical_workspace_path: str, workspace_identity: str) -> Optional[dict[str, Any]]:
    _require_digest(live_workspace_digest)
    with store._lock():
        state = store._load_unlocked()
        if state.production_reframe_ref is None:
            return None
        evidence = store._read_bound_evidence(state.production_reframe_ref)
        store._validate_reframe_bindings(
            evidence,
            state,
            task_id=task_id,
            goal_digest=goal_digest,
            live_workspace_digest=live_workspace_digest,
            canonical_workspace_path=canonical_workspace_path,
            workspace_identity=workspace_identity,
        )
        store._validate_reframe_input(
            directive=evidence.get("directive"),
            finding_outcomes=evidence.get("finding_outcomes"),
            expected_findings=state.open_blocking_findings,
        )
        return json.loads(json.dumps(evidence))

def read_production_reframe_for_producer(store, *, task_id: str, goal_digest: str, canonical_workspace_path: str, workspace_identity: str) -> Optional[dict[str, Any]]:
    """Read immutable reframe provenance while allowing live producer progress."""
    with store._lock():
        state = store._load_unlocked()
        if state.production_reframe_ref is None:
            return None
        if (
            state.phase != "PRODUCING"
            or state.candidate_digest is not None
            or state.candidate_path is not None
            or state.finish is not None
            or state.claude_review_ref is not None
            or state.finding_decision_ref is not None
            or state.active_operation is not None
        ):
            raise RoundStateError(
                "production reframe producer resume requires an unpublished PRODUCING round"
            )
        evidence = store._read_bound_evidence(state.production_reframe_ref)
        store._validate_reframe_bindings(
            evidence,
            state,
            task_id=task_id,
            goal_digest=goal_digest,
            live_workspace_digest=None,
            canonical_workspace_path=canonical_workspace_path,
            workspace_identity=workspace_identity,
        )
        store._validate_reframe_input(
            directive=evidence.get("directive"),
            finding_outcomes=evidence.get("finding_outcomes"),
            expected_findings=state.open_blocking_findings,
        )
        return json.loads(json.dumps(evidence))

def _production_reframe_context(store, state: RoundState, *, task_id: str, goal_digest: str, canonical_workspace_path: str, workspace_identity: str) -> RoundState:
    handoff = state.production_handoff
    if handoff is None:
        return state
    if (
        handoff.task_id != task_id
        or handoff.goal_digest != goal_digest
        or handoff.canonical_workspace_path != canonical_workspace_path
        or handoff.workspace_identity != workspace_identity
        or handoff.repair_obligations_digest != store._repair_obligations_digest(state.repair_obligations)
        or handoff.review_history_digest != store._review_history_digest(state.completed_review_digests)
    ):
        raise RoundStateError("production handoff context drifted")
    return replace(state, conversation_id=handoff.original_conversation_id,
                   revision=handoff.original_revision, production_handoff=None,
                   handoff_from_conversation_id=None)

def prepare_production_handoff(store, *, expected_state: RoundState, handoff: ProductionHandoff) -> RoundState:
    with store._lock():
        state = store._load_unlocked()
        if state != expected_state or state.production_handoff is not None:
            raise RoundStateError("production handoff state is stale")
        if (state.phase != "PRODUCING" or state.active_operation is not None
            or any(value is not None for value in (
                state.candidate_digest, state.candidate_path, state.finish,
                state.claude_review_ref, state.finding_decision_ref,
                state.audit_ref, state.audit_decision_ref))):
            raise RoundStateError("production handoff requires idle unpublished PRODUCING")
        return store._write_state(replace(
            state, conversation_id=None,
            handoff_from_conversation_id=handoff.original_conversation_id,
            production_handoff=handoff, revision=state.revision + 1,
        ))

def reserve_handoff_start(store) -> RoundState:
    """An unobserved provider init is unknown, never authority to create another."""
    with store._lock():
        state = store._load_unlocked()
        if (state.phase != "PRODUCING" or state.production_handoff is None
            or state.conversation_id is not None or state.active_operation is not None):
            raise RoundStateError("handoff start requires an unreserved pending conversation")
        return store._write_state(replace(
            state, active_operation=OperationState("HANDOFF_START", "RUNNING", uuid.uuid4().hex),
            revision=state.revision + 1,
        ))

def bind_producing_conversation(store, conversation_id: str) -> RoundState:
    if not isinstance(conversation_id, str) or not conversation_id.strip():
        raise RoundStateError("observed conversation_id is required")
    with store._lock():
        state = store._load_unlocked()
        if state.phase != "PRODUCING":
            raise RoundStateError("conversation may be bound only while producing")
        if state.conversation_id == conversation_id:
            return state
        if state.conversation_id is not None:
            raise RoundStateError("producing conversation binding changed")
        return store._write_state(replace(
            state,
            conversation_id=conversation_id,
            active_operation=(None if state.production_handoff is not None
                              and state.active_operation is not None
                              and state.active_operation.kind == "HANDOFF_START"
                              else state.active_operation),
            revision=state.revision + 1,
        ))



def _binding_fields(state):
    return {name: getattr(state, name) for name in
            ('round_number', 'revision', 'phase', 'conversation_id', 'active_operation')}


def transition_observed_binding(store, conversation_id, receipt, task_owner, *, restore=False):
    """One lock-scoped owner transition; receipt survives partial/raised writes."""
    with store._lock():
        state = store._load_unlocked()
        current = _binding_fields(state)
        if restore:
            if receipt.get('round_status') not in {'unchanged', 'committed'} or current != receipt['round_actual']:
                raise RoundStateError('observed binding owner drift or storage uncertainty')
            task_owner('check-restore')
            before = receipt['round_before']
            changed = receipt['round_status'] == 'committed'
            target = replace(state, conversation_id=before['conversation_id'],
                             active_operation=before['active_operation'], revision=state.revision + 1) if changed else state
            stage = 'round_restore'
        else:
            if not isinstance(conversation_id, str) or not conversation_id.strip():
                raise RoundStateError('observed conversation_id is required')
            if state.phase != 'PRODUCING' or state.conversation_id not in {None, conversation_id}:
                raise RoundStateError('producing conversation binding changed')
            task_owner('check-bind')
            receipt['round_before'] = current
            changed = state.conversation_id != conversation_id
            target = replace(state, conversation_id=conversation_id,
                active_operation=(None if state.production_handoff is not None and state.active_operation is not None
                    and state.active_operation.kind == 'HANDOFF_START' else state.active_operation),
                revision=state.revision + 1) if changed else state
            stage = 'round'
        intended = _binding_fields(target)
        receipt[stage + '_intended'] = intended
        primary = None
        try:
            if changed:
                store._write_state(target)
        except BaseException as exc:
            primary = exc
            raise
        finally:
            try:
                actual = _binding_fields(store._load_unlocked())
                receipt[stage + '_actual'] = actual
                receipt[stage + '_status'] = ('committed' if changed and actual == intended else
                    'unchanged' if actual == current else 'unexpected')
                if receipt[stage + '_status'] == 'unexpected':
                    raise RoundStateError('observed binding write read-back drift')
            except BaseException as diagnostic:
                receipt[stage + '_status'] = 'unreadable' if stage + '_actual' not in receipt else 'unexpected'
                if primary is None: raise
                primary.add_note('binding read-back failed: ' + type(diagnostic).__name__ + ': ' + str(diagnostic))
        task_owner('restore' if restore else 'bind')
        return store._load_unlocked()
