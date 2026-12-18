"""state checkpoint operations."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace


from claude_agy_teamwork.state_domain import (
    OperationState,
    RoundStateError,
    _require_digest,
)

def install_latest_basis(store, expected, basis):
    with store._lock():
        state = store._load_unlocked()
        if state != expected or state.latest_basis is not None:
            raise RoundStateError("migration current state changed")
        return store._write_state(replace(state, latest_basis=basis))

def reserve_check(store, check_id):
    with store._lock():
        state = store._load_unlocked()
        if state.active_operation is not None:
            raise RoundStateError("current check outcome is unknown or operation is active")
        return store._write_state(replace(state, revision=state.revision + 1,
            phase='FROZEN', claude_review_ref=None,
            active_operation=OperationState('CURRENT_CHECK', 'RUNNING', check_id)))

def complete_check(store, check_id, record):
    with store._lock():
        state = store._load_unlocked()
        if state.active_operation != OperationState('CURRENT_CHECK', 'RUNNING', check_id):
            raise RoundStateError("current check binding is stale")
        store._atomic_write_json(store.round_dir / f'check-{check_id}.json', record)
        return store._write_state(replace(state, revision=state.revision + 1,
            current_checks=tuple(x for x in state.current_checks
                if x['argv'] != record['argv']
                or set(x['case_ids']) != set(record['case_ids'])) + (record,),
            phase='FROZEN', claude_review_ref=None, active_operation=None))

def mark_check_launch_failed(store, check_id):
    with store._lock():
        state = store._load_unlocked()
        if state.active_operation != OperationState('CURRENT_CHECK', 'RUNNING', check_id):
            raise RoundStateError('current check launch binding is stale')
        store._atomic_write_json(store.round_dir / f'check-launch-failed-{check_id}.json',
            {'attempt_id': check_id, 'revision': state.revision})

def abandon_check(store, *, expected_revision, expected_attempt, expected_candidate_digest, external_quiescence_confirmed=False):
    """Discard only the exact UNKNOWN attempt after external quiescence/digest checks."""
    try:
        if uuid.UUID(expected_attempt).hex != expected_attempt:
            raise ValueError('attempt is not a canonical UUID')
    except (TypeError, ValueError, AttributeError) as exc:
        raise RoundStateError('current check abandonment attempt is invalid') from exc
    _require_digest(expected_candidate_digest)
    with store._lock():
        state = store._load_unlocked()
        receipt_path = store.round_dir / f'check-abandoned-{expected_attempt}.json'
        binding = {'round_number': state.round_number,
            'revision': expected_revision, 'attempt_id': expected_attempt,
            'candidate_digest': expected_candidate_digest,
            'external_quiescence_confirmed': external_quiescence_confirmed}
        if receipt_path.exists():
            if json.loads(receipt_path.read_text()) != binding:
                raise RoundStateError('current check abandonment replay is stale')
            if (state.revision == expected_revision + 1
                and state.active_operation is None and not state.current_checks
                and state.candidate_digest == expected_candidate_digest):
                return state
            if (state.revision == expected_revision
                and state.active_operation == OperationState('CURRENT_CHECK', 'RUNNING', expected_attempt)
                and state.candidate_digest == expected_candidate_digest):
                return store._write_state(replace(state, revision=state.revision + 1,
                    current_checks=(), active_operation=None, phase='FROZEN', claude_review_ref=None))
            raise RoundStateError('current check abandonment replay is stale')
        if (state.revision != expected_revision
            or state.candidate_digest != expected_candidate_digest
            or state.active_operation != OperationState('CURRENT_CHECK', 'RUNNING', expected_attempt)):
            raise RoundStateError('current check abandonment binding is stale')
        launch_failure = store.round_dir / f'check-launch-failed-{expected_attempt}.json'
        launch_proven = (launch_failure.is_file() and json.loads(launch_failure.read_text()) ==
            {'attempt_id': expected_attempt, 'revision': expected_revision})
        if not launch_proven and external_quiescence_confirmed is not True:
            raise RoundStateError('current check process quiescence is unproven')
        store._atomic_write_json(receipt_path, binding)
        return store._write_state(replace(state, revision=state.revision + 1,
            current_checks=(), active_operation=None, phase='FROZEN', claude_review_ref=None))

def _confirm_closure(state, review, case_ids, *, final=False):
    confirmation = review.get('current_confirmation')
    if not isinstance(confirmation, dict) or (
        confirmation.get('round_number') != state.round_number
        or confirmation.get('requirements_digest') != state.latest_basis['requirements_digest']
    ):
        raise RoundStateError('fresh independent review confirmation is required')
    checks = state.current_checks
    if (not checks or confirmation.get('check_ids') != [x['check_id'] for x in checks]
        or any(x['candidate_digest'] != state.candidate_digest
               or x['round_number'] != state.round_number
               or x['requirements_digest'] != state.latest_basis['requirements_digest']
               or x['returncode'] != 0
               or x.get('candidate_preserved') is not True for x in checks)):
        raise RoundStateError('fresh passing current-candidate checks are required')
    covered = {case for check in checks for case in check['case_ids']}
    if not set(case_ids) <= covered or not set(case_ids) <= set(confirmation.get('confirmed_case_ids', [])):
        raise RoundStateError('every closure case requires checks and independent confirmation')
    if final and confirmation.get('full_requirements_review') is not True:
        raise RoundStateError('final full accepted-requirements independent review is required')
