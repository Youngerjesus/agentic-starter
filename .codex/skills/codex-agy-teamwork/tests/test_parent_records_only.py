"""Parent authority remains usable while all descendant records are unreadable."""
import builtins
import io
import json
from pathlib import Path
from urllib.parse import urlparse

import pytest
from codex_agy_teamwork import provider_runtime as runtime
from tests.test_native_boost import (_native_stream, _interrupted_restart_stream,
                                     _interrupted_current_stream)
from tests.test_agy_model_routing import QUOTA


def _deny_descendant_reads(monkeypatch, roots):
    attempts = []
    original_builtin, original_io = builtins.open, io.open
    def guarded(original):
        def open_file(file, mode='r', *args, **kwargs):
            if isinstance(file, (str, bytes, Path)) and ('r' in mode or '+' in mode):
                path = Path(file)
                if any(path.is_relative_to(root) for root in roots):
                    attempts.append(str(path))
                    raise PermissionError('Child transcript reads forbidden by task contract')
            return original(file, mode, *args, **kwargs)
        return open_file
    monkeypatch.setattr(builtins, 'open', guarded(original_builtin))
    monkeypatch.setattr(io, 'open', guarded(original_io))
    return attempts


@pytest.mark.parametrize('consumer', ['parse', 'finish-fallback', 'settlement', 'quota', 'legacy-parse', 'legacy-quota', 'history'])
@pytest.mark.parametrize('child_state', ['valid', 'missing', 'malformed', 'unfinished'])
def test_descendant_records_never_opened(tmp_path, monkeypatch, record_property, consumer, child_state):
    stream = _native_stream(tmp_path, terminal=child_state != 'unfinished')
    records = [json.loads(line) for line in stream.splitlines()]
    child = Path(urlparse(records[1]['step_update']['subagent_info']['subagents'][0]['log_uri']).path)
    nested = child.parents[3] / 'descendant/.system_generated/logs/transcript.jsonl'
    nested.parent.mkdir(parents=True)
    nested.write_text('{broken descendant')
    if child_state == 'missing': child.unlink()
    elif child_state == 'malformed': child.write_text('{broken child')
    attempts = _deny_descendant_reads(monkeypatch, [child.parents[2], nested.parents[2]])
    try:
        if consumer == 'finish-fallback':
            del records[-2]
            result, conversation = runtime.parse_agy_stream('\n'.join(map(json.dumps, records)), native_boost=True, invocation_started_at='2026-01-01T00:00:00Z')
            assert result.internal_review_completed and conversation == 'conversation-1'
        elif consumer in {'parse', 'legacy-parse', 'history'}:
            if consumer == 'history':
                prior = [records[0], records[1], {'event':'result','result':{'conversation_id':'conversation-1','status':'ERROR','error':'transport'}}]
                stream = runtime.combine_native_boost_streams(['\n'.join(map(json.dumps, prior))], '\n'.join(map(json.dumps,[records[0],*records[2:]])))
            result, conversation = runtime.parse_agy_stream(stream, native_boost=consumer != 'legacy-parse', require_teamwork=consumer == 'legacy-parse')
            assert result.internal_review_completed and conversation == 'conversation-1'
        elif consumer == 'settlement':
            runtime.require_native_boost_settled(stream)
        else:
            records.pop(-2)
            records[-1]['result'] = {'conversation_id':'conversation-1','status':'ERROR','error':QUOTA}
            quota = runtime._quota_failure('\n'.join(map(json.dumps, records)), native_boost=consumer == 'quota')
            assert quota == ('conversation-1', QUOTA, True)
    finally:
        record_property('attempted_child_reads', len(attempts))
        assert attempts == [], f'forbidden child reads: {attempts}'


@pytest.mark.parametrize('consumer', ['interrupted-combine', 'completed-recovery'])
def test_interrupted_recovery_never_reads_children(tmp_path, monkeypatch, record_property, consumer):
    original = _interrupted_restart_stream(tmp_path)
    stopped_at = runtime.require_interrupted_native_boost_stop(original, 'conversation-1')
    current = "\n".join(map(json.dumps, _interrupted_current_stream(tmp_path)))
    attempts = _deny_descendant_reads(monkeypatch, [tmp_path/'native-child', tmp_path/'new-child', tmp_path/'fresh/native-child'])
    try:
        if consumer == 'interrupted-combine':
            result = runtime.combine_interrupted_native_boost_stream(original, current, stopped_at=stopped_at)
            assert runtime.parse_agy_stream(result, native_boost=True)[1] == 'conversation-1'
        else:
            finish = json.loads(current.splitlines()[-1])['result']['structured_output']
            runtime.require_completed_interrupted_native_boost(original, current, 'conversation-1', finish)
    finally:
        record_property('attempted_child_reads', len(attempts))
        assert attempts == []


@pytest.mark.parametrize('child_state', ['valid', 'missing', 'malformed', 'unfinished'])
@pytest.mark.usefixtures('semantic_process_observer')
def test_real_provider_endpoint_never_opens_descendants(tmp_path, monkeypatch, record_property, child_state):
    import sys
    from tests.test_provider_runtime_simple import _current_parent_finish_script
    stream = _native_stream(tmp_path, terminal=child_state != 'unfinished')
    child = tmp_path/'native-child/.system_generated/logs/transcript.jsonl'
    if child_state == 'missing': child.unlink()
    elif child_state == 'malformed': child.write_text('{bad')
    parent = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    executable = tmp_path/'fake-agy'
    executable.write_text('#!'+sys.executable+'\n'+_current_parent_finish_script(parent)+f'print({stream!r}, flush=True)\n')
    executable.chmod(0o755)
    attempts = _deny_descendant_reads(monkeypatch, [tmp_path/'native-child'])
    result = runtime.run_agy_process(runtime.build_agy_argv(str(executable),'work',timeout_seconds=10),cwd=tmp_path,evidence_root=tmp_path/'evidence',hard_timeout_seconds=10)
    assert result.finish.internal_review_completed and result.conversation_id == 'conversation-1'
    record_property('attempted_child_reads', len(attempts))
    assert attempts == []


def test_malformed_child_uri_uses_independent_parent_discovery(tmp_path, monkeypatch, record_property):
    stream = _native_stream(tmp_path)
    parent = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    canonical = tmp_path/'home/.gemini/antigravity/brain/conversation-1/.system_generated/logs/transcript_full.jsonl'
    canonical.parent.mkdir(parents=True)
    canonical.write_bytes(parent.read_bytes())
    monkeypatch.setattr(Path,'home',lambda:tmp_path/'home')
    records = [json.loads(line) for line in stream.splitlines()]
    records[1]['step_update']['subagent_info']['subagents'][0]['log_uri'] = 'not-a-file-uri'
    attempts = _deny_descendant_reads(monkeypatch, [tmp_path/'native-child'])
    assert runtime.parse_agy_stream('\n'.join(map(json.dumps,records)),native_boost=True)[1] == 'conversation-1'
    record_property('attempted_child_reads',len(attempts))
    assert attempts == []


def test_engine_finish_recovery_never_reads_descendants(tmp_path, monkeypatch, record_property):
    from tests.test_review_recovery import engine_attempt
    engine, live, evidence, _ = engine_attempt(tmp_path)
    monkeypatch.setattr(engine,'_assert_handoff_quiescent',lambda *args:None)
    attempts = _deny_descendant_reads(monkeypatch,[tmp_path/'children/worker-1',tmp_path/'children/reviewer-1'])
    state = engine.recover_finish('task',provider_evidence=evidence)
    assert state.phase == 'FROZEN' and state.finish.internal_review_completed
    assert (Path(state.candidate_path)/'src/value.py').read_text() == 'value = 1\n'
    record_property('attempted_child_reads',len(attempts))
    assert attempts == []


@pytest.mark.parametrize('defect', ['wrong-conversation', 'missing-ack', 'failed-ack', 'wrong-payload', 'stale-finish'])
def test_parent_failures_still_reject_without_child_reads(tmp_path, monkeypatch, record_property, defect):
    records = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    parent = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    raw = [json.loads(line) for line in parent.read_text().splitlines()]
    if defect == 'wrong-conversation': records[-1]['result']['conversation_id'] = 'other'
    elif defect == 'missing-ack': raw.pop()
    elif defect == 'failed-ack': raw[-1]['status'] = 'ERROR'
    elif defect == 'wrong-payload': raw[0]['tool_calls'][0]['args']['work_summary'] = 'other work'
    elif defect == 'stale-finish':
        for record in raw: record['created_at'] = '2025-01-01T00:00:00Z'
    parent.write_text('\n'.join(map(json.dumps,raw)))
    attempts = _deny_descendant_reads(monkeypatch,[tmp_path/'native-child'])
    with pytest.raises(ValueError):
        runtime.parse_agy_stream('\n'.join(map(json.dumps,records)),native_boost=True,invocation_started_at='2026-01-01T00:00:00Z')
    record_property('attempted_child_reads',len(attempts))
    assert attempts == []


@pytest.mark.usefixtures('semantic_process_observer')
def test_independent_review_endpoints_never_read_descendants(tmp_path, monkeypatch, record_property):
    from tests.test_provider_runtime_simple import test_read_only_audit_boundary_executes_and_validates
    stream = _native_stream(tmp_path)
    assert runtime.parse_agy_stream(stream,native_boost=True)[1] == 'conversation-1'
    scratch = tmp_path/'review'
    scratch.mkdir()
    attempts = _deny_descendant_reads(monkeypatch,[tmp_path/'native-child'])
    test_read_only_audit_boundary_executes_and_validates(scratch)
    record_property('attempted_child_reads',len(attempts))
    assert attempts == []


@pytest.mark.parametrize('settled',[False,True])
def test_parent_background_history_preserves_completion_registration(tmp_path, monkeypatch, record_property, settled):
    from tests.test_native_boost import _native_background_start, _native_tool_result
    records = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    parent = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    raw = [json.loads(line) for line in parent.read_text().splitlines()]
    history = _native_background_start(task='conversation-1/task-11')
    history[1]['content'] += '\nTask logs are available at: file:///parent-task.log'
    if settled:
        history += _native_tool_result('manage_task',{'Action':'list'},body='No background tasks are currently running.')
    for index, record in enumerate(history): record['step_index'] = index+10
    parent.write_text('\n'.join(map(json.dumps,[*history,*raw])))
    attempts = _deny_descendant_reads(monkeypatch,[tmp_path/'native-child'])
    assert runtime.parse_agy_stream('\n'.join(map(json.dumps,records)),native_boost=True)[1] == 'conversation-1'
    record_property('attempted_child_reads',len(attempts))
    assert attempts == []


def test_finish_withdrawal_never_reads_descendants(tmp_path, monkeypatch, record_property):
    from tests.test_simple_engine import _native_withdrawable_attempt
    engine, live, evidence, binding = _native_withdrawable_attempt(tmp_path)
    attempts = _deny_descendant_reads(monkeypatch,[tmp_path/'native/native-child',tmp_path/'children/worker-1',tmp_path/'children/reviewer-1'])
    state = engine.withdraw_finish('task',**binding)
    assert state['state'] == 'withdrawn'
    assert engine.status('task').phase == 'PRODUCING' and engine.status('task').finish is None
    record_property('attempted_child_reads',len(attempts))
    assert attempts == []


@pytest.mark.usefixtures('semantic_process_observer')
def test_bound_engine_interrupted_continuation_never_reads_descendants(tmp_path, monkeypatch, record_property):
    from tests import test_native_boost as native_tests
    from codex_agy_teamwork.engine import SimpleHarnessEngine
    original = SimpleHarnessEngine._execute_agy
    counters = []
    def execute(engine, *args, **kwargs):
        with monkeypatch.context() as observation:
            attempts = _deny_descendant_reads(observation,[tmp_path/'native-child',tmp_path/'new-child',tmp_path/'fresh/native-child'])
            counters.append(attempts)
            return original(engine,*args,**kwargs)
    monkeypatch.setattr(SimpleHarnessEngine,'_execute_agy',execute)
    native_tests.test_bound_interrupted_attempt_resumes_same_parent_without_boost(tmp_path,monkeypatch)
    assert counters, 'real engine continuation must execute current parent evidence'
    attempts = [path for counter in counters for path in counter]
    record_property('attempted_child_reads',len(attempts))
    assert attempts == []


@pytest.mark.usefixtures('semantic_process_observer')
def test_codex_takeover_uses_local_closure_without_descendant_reads(tmp_path, monkeypatch, record_property):
    from tests.test_prepare_repair import _repair_ready
    from tests.test_codex_fallback import record, repair
    engine, _, state, calls = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine)
    record(engine,state)
    state = repair(engine)
    assert record(engine,state)['fallback_reason'] == 'stagnation'
    (engine._task_dir('task')/'provider-evidence').mkdir()
    # Takeover reads local process closure; provider transcript settlement is
    # separately exercised above. This fixture's provider executor is synthetic.
    _native_stream(tmp_path/'provider-records',terminal=False)
    attempts = _deny_descendant_reads(monkeypatch,[tmp_path/'provider-records/native-child'])
    result = engine.handoff_codex('task',expected_round=state.round_number,
        expected_revision=state.revision,candidate_digest=state.candidate_digest)
    assert result['orchestration_owner'] == 'CODEX' and calls == ['WORK','WORK','WORK']
    record_property('attempted_child_reads',len(attempts))
    assert attempts == []
