"""Completed native settlement stays on its own ACK path after diagnostics."""
import json
from datetime import datetime

import pytest

from claude_agy_teamwork import provider_runtime as runtime
from claude_agy_teamwork.engine import EngineExecutionError
from tests.test_native_boost import _native_stream
from tests.test_review_recovery import engine_attempt


@pytest.mark.parametrize('consumer', ['settlement', 'withdrawal'])
@pytest.mark.parametrize('current_finish', ['valid', 'failed', 'stale', 'misbound'])
def test_completed_native_diagnostic_result_keeps_current_own_ack_contract(tmp_path, consumer, current_finish):
    native = tmp_path/'native'
    stream = _native_stream(native)
    stream += '\n'+json.dumps({'event': 'result', 'result': {
        'conversation_id': 'conversation-1', 'status': 'ERROR', 'error': 'stream closed'}})
    parent = native/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records = [json.loads(line) for line in parent.read_text().splitlines()]
    if current_finish == 'failed': records[-1]['status'] = 'ERROR'
    elif current_finish == 'stale':
        for record in records: record['created_at'] = '2025-01-01T00:00:00Z'
    elif current_finish == 'misbound': records[-1]['step_index'] = 500
    parent.write_text('\n'.join(map(json.dumps, records)))
    original_parent = parent.read_bytes()
    epoch = '2026-01-01T00:00:00Z'
    if consumer == 'settlement':
        def invoke():
            return runtime.require_native_boost_settled(stream,
                production_epoch_started_at=datetime.fromisoformat(epoch.replace('Z', '+00:00')))
    else:
        engine, live, evidence, _ = engine_attempt(tmp_path/'task')
        # No provider is launched. This observes the actual disposition entry
        # path; execution-unit quiescence is independently tested elsewhere.
        quiescence_calls = []
        engine._assert_handoff_quiescent = lambda *args: quiescence_calls.append(args)
        stream_path = evidence/'agy.stdout.ndjson'
        stream_path.write_text(stream)
        state = engine.status('task')
        outcome_path = evidence/'outcome.json'
        outcome = json.loads(outcome_path.read_text())
        outcome.update(task_id='task', round_number=state.round_number,
            execution_mode='native-boost', settled=True, production_epoch_started_at=epoch)
        outcome_path.write_text(json.dumps(outcome))
        original_outcome = outcome_path.read_bytes()
        def invoke():
            return engine.withdraw_finish('task', provider_evidence=evidence,
                expected_round=state.round_number, expected_revision=state.revision,
                conversation_id=state.conversation_id, expected_finish_step=99,
                candidate_digest=engine._candidate_digest(live))
    if current_finish == 'valid':
        result = invoke()
        if consumer == 'withdrawal':
            assert result['state'] == 'withdrawn' and result['finish_step'] == 99
            stored = json.loads(outcome_path.read_text())
            assert stored.pop('finish_disposition') == result and stored == outcome
            assert engine.status('task').phase == 'PRODUCING'
    else:
        with pytest.raises(ValueError, match='current finish'):
            invoke()
        if consumer == 'withdrawal': assert outcome_path.read_bytes() == original_outcome
    assert parent.read_bytes() == original_parent
    if consumer == 'withdrawal':
        assert stream_path.read_text() == stream and len(quiescence_calls) == 1


def test_completed_native_diagnostic_result_never_bypasses_withdrawal_quiescence(tmp_path):
    engine, live, evidence, _ = engine_attempt(tmp_path/'task')
    stream = _native_stream(tmp_path/'native')+'\n'+json.dumps({
        'event': 'result', 'result': {'conversation_id': 'conversation-1', 'status': 'ERROR', 'error': 'stream closed'}})
    (evidence/'agy.stdout.ndjson').write_text(stream)
    state = engine.status('task')
    path = evidence/'outcome.json'
    outcome = json.loads(path.read_text())
    outcome.update(task_id='task', round_number=state.round_number, execution_mode='native-boost', settled=True)
    path.write_text(json.dumps(outcome))
    original = path.read_bytes()
    def active(*args): raise EngineExecutionError('active owned execution')
    engine._assert_handoff_quiescent = active
    with pytest.raises(EngineExecutionError, match='active owned execution'):
        engine.withdraw_finish('task', provider_evidence=evidence,
            expected_round=state.round_number, expected_revision=state.revision,
            conversation_id=state.conversation_id, expected_finish_step=99,
            candidate_digest=engine._candidate_digest(live))
    assert path.read_bytes() == original
