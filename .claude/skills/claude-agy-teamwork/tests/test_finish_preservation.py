"""Finish registration is independent of diagnostic tails and candidate freeze."""
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from claude_agy_teamwork import provider_runtime as runtime
from claude_agy_teamwork.execution_unit import ExecutionUnitSupervisor
from tests.test_native_boost import _native_stream
from tests.test_provider_runtime_simple import _current_parent_finish_script

pytestmark = pytest.mark.usefixtures('semantic_process_observer')


@pytest.mark.parametrize('tail', [False, True])
@pytest.mark.parametrize('closure_problem', ['none', 'live', 'unknown', 'cleanup-error'])
def test_acknowledged_finish_retained_independently_of_closure(tmp_path, monkeypatch, tail, closure_problem):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    stream = _native_stream(tmp_path)
    if tail:
        stream += '\n' + json.dumps(dict(event='provider_diagnostic', message='transport bookkeeping'))
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    executable = tmp_path / 'fake-provider'
    executable.write_text('#!' + sys.executable + '\nimport sys\n'
        + _current_parent_finish_script(parent) + f'print({stream!r},flush=True)\n')
    executable.chmod(0o755)
    close = ExecutionUnitSupervisor.close
    def observed_close(self, process, **kwargs):
        receipt = close(self, process, **kwargs)
        if closure_problem == 'live':
            return replace(receipt, quiescent=False)
        if closure_problem == 'unknown':
            return replace(receipt, observer_errors=('observation unavailable',), quiescent=False)
        if closure_problem == 'cleanup-error':
            raise OSError('cleanup storage unavailable')
        return receipt
    monkeypatch.setattr(ExecutionUnitSupervisor, 'close', observed_close)
    args = dict(cwd=workspace, evidence_root=tmp_path / 'evidence', hard_timeout_seconds=5)
    argv = runtime.build_agy_argv(str(executable), 'work', timeout_seconds=5)
    if closure_problem == 'none':
        result = runtime.run_agy_process(argv, **args)
    else:
        with pytest.raises(runtime.ProviderCompletionError) as caught:
            runtime.run_agy_process(argv, **args)
        result = caught.value.result
    assert result is not None and result.finish is not None
    assert result.finish.work_summary == 'Implemented'
    assert result.finish_ack_time


@pytest.mark.parametrize('current_review', [False, True])
def test_fresh_review_can_recover_preserved_report_after_document_refresh(tmp_path, current_review):
    from tests.test_review_recovery import engine_attempt, current_review as review_for
    from claude_agy_teamwork.engine_contracts import EngineExecutionError
    engine, live, evidence, _ = engine_attempt(tmp_path)
    engine._assert_handoff_quiescent = lambda *args: None
    outcome_path = evidence / 'outcome.json'
    outcome = json.loads(outcome_path.read_text())
    outcome.update(finish_currentness_error='finish candidate changed after original ACK',
        finish_observation=dict(candidate_digest=engine._candidate_digest(live),
            source_scope_digest=engine._source_scope_digest(live, ('src',))))
    outcome_path.write_text(json.dumps(outcome))
    (live / 'src/User Intent.md').write_text('Selected new task input')
    before = outcome_path.read_bytes()
    if current_review:
        recovered = engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review_for(engine, live))
        assert recovered.phase == 'REVIEWED'
    else:
        with pytest.raises(EngineExecutionError, match='changed after original ACK'):
            engine.recover_finish('task', provider_evidence=evidence)
    assert outcome_path.read_bytes() == before


@pytest.mark.parametrize('phase', ['PRODUCING', 'FROZEN', 'REVIEWED'])
@pytest.mark.parametrize('latest', [False, True])
def test_refreshed_inputs_require_fresh_review_without_rewriting_finish(tmp_path, phase, latest):
    from tests.test_review_recovery import engine_attempt, current_review
    from claude_agy_teamwork.engine_contracts import EngineExecutionError
    from claude_agy_teamwork.provider_runtime import parse_agy_stream
    engine, live, evidence, _ = engine_attempt(tmp_path)
    engine._assert_handoff_quiescent = lambda *args: None
    if latest:
        config = engine._config('task'); config['current_round'] = 1
        engine._atomic_json(engine._task_dir('task') / 'task.json', config)
        store = engine._store('task', 1); state = store.load()
        store.install_latest_basis(state, engine._make_latest_basis(config, state, round_number=1))
    if phase != 'PRODUCING':
        engine.recover_finish('task', provider_evidence=evidence,
            **(dict(root_recovery_exception=True, current_candidate_review=current_review(engine, live))
               if phase == 'REVIEWED' else {}))
    original_report, _ = parse_agy_stream((evidence / 'agy.stdout.ndjson').read_text(), require_teamwork=True)
    before = (evidence / 'outcome.json').read_bytes()
    (live / 'src/User Intent.md').write_text('New selected task input')
    config = engine._config('task'); config['task_sources_refreshed'] = True
    config['task_source_paths'] = ['src/User Intent.md']
    engine._atomic_json(engine._task_dir('task') / 'task.json', config)
    with pytest.raises(EngineExecutionError, match='fresh independent full-source review'):
        engine.recover_finish('task', provider_evidence=evidence)
    state = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=current_review(engine, live))
    assert state.phase == 'REVIEWED' and state.finish == original_report
    assert (engine._config('task').get('task_sources_refreshed')) is None
    assert engine.status('task') == state
    assert (evidence / 'outcome.json').read_bytes() == before
    assert (Path(state.candidate_path) / 'src/User Intent.md').read_text() == 'New selected task input'


def test_completion_recorder_uses_existing_diagnostic_destination_on_storage_failure(tmp_path):
    from types import SimpleNamespace
    from claude_agy_teamwork.completion_storage import CompletionRecorder
    diagnostics = []
    def failed_write(*args):
        raise OSError('unavailable')
    engine = SimpleNamespace(_atomic_json=failed_write,
        _append_diagnostic=lambda task, message: diagnostics.append((task, message)))
    outcome = dict(task_id='task', finish=dict(work_summary='Report token=private', tests_run=['focused']))
    recorder = CompletionRecorder(engine, tmp_path / 'evidence', tmp_path)
    recorder.save(outcome)
    assert len(recorder.errors) == 1 and len(diagnostics) == 1
    saved = json.loads(diagnostics[0][1].split('; preserved completion: ', 1)[1])
    assert saved['finish']['tests_run'] == ['focused']
    assert saved['finish']['work_summary'] == 'Report token=[REDACTED]'


@pytest.mark.parametrize('failure', ['cleanup', 'live', 'storage'])
def test_failed_postfinish_registration_or_cleanup_never_dispatches_again(tmp_path, monkeypatch, failure):
    from tests.test_review_recovery import engine_attempt
    from claude_agy_teamwork import engine as module
    from claude_agy_teamwork.engine_contracts import EngineExecutionError
    engine, live, existing, _ = engine_attempt(tmp_path)
    existing.rename(existing.with_name('fixture-old'))
    stream = _native_stream(tmp_path / 'native-parent')
    finish, conversation = runtime.parse_agy_stream(stream, native_boost=True)
    calls = []
    def provider(argv, *, evidence_root, **kwargs):
        calls.append(argv)
        (evidence_root / 'agy.stdout.ndjson').write_text(stream)
        result = runtime.AgyProcessResult(conversation, finish, None)
        if failure != 'storage':
            raise runtime.ProviderCompletionError('process cleanup requires recovery', result=result,
                collection_errors=('live execution' if failure == 'live' else 'cleanup unavailable',))
        return result
    monkeypatch.setattr(module.shutil, 'which', lambda _: '/fixture/agy')
    monkeypatch.setattr(module, 'run_agy_process', provider)
    original_write = engine._atomic_json
    def write(path, value):
        if failure == 'storage' and path.name == 'outcome.json' and calls:
            raise OSError('completion storage unavailable')
        return original_write(path, value)
    monkeypatch.setattr(engine, '_atomic_json', write)
    with pytest.raises((runtime.ProviderCompletionError, OSError)):
        engine._execute_agy('WORK', 'Produce', live, 'conversation-1', lambda _: None)
    outcomes = list((live.parent / 'provider-evidence').glob('work-*/outcome.json'))
    assert len(outcomes) == 1
    if failure != 'storage':
        outcome = json.loads(outcomes[0].read_text())
        assert outcome['finish']['work_summary'] == 'Implemented' and outcome['settled']
    else:
        diagnostic = '\n'.join(engine._config('task')['diagnostics'])
        assert 'preserved completion:' in diagnostic
    with pytest.raises(EngineExecutionError):
        engine._execute_agy('WORK', 'Produce', live, 'conversation-1', lambda _: None)
    assert len(calls) == 1 and engine.status('task').phase == 'PRODUCING'


@pytest.mark.parametrize('execution', ['live', 'unknown'])
def test_preserved_finish_cannot_freeze_before_execution_quiescence(tmp_path, execution):
    from tests.test_review_recovery import engine_attempt
    from claude_agy_teamwork.engine_contracts import EngineExecutionError
    engine, live, evidence, _ = engine_attempt(tmp_path)
    before = (evidence / 'outcome.json').read_bytes()
    state = engine.status('task')
    def not_quiescent(*args):
        raise EngineExecutionError('owned execution is ' + execution)
    engine._assert_handoff_quiescent = not_quiescent
    with pytest.raises(EngineExecutionError, match='owned execution'):
        engine.recover_finish('task', provider_evidence=evidence)
    assert engine.status('task') == state
    assert (evidence / 'outcome.json').read_bytes() == before


@pytest.mark.parametrize('metadata_error', [OSError, ValueError])
def test_ack_metadata_capture_failure_cannot_erase_already_validated_finish(tmp_path, monkeypatch, metadata_error):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    stream = _native_stream(tmp_path)
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    executable = tmp_path / 'fake-provider'
    executable.write_text('#!' + sys.executable + '\nimport sys\n'
        + _current_parent_finish_script(parent) + f'print({stream!r},flush=True)\n')
    executable.chmod(0o755)
    def unavailable(*args, **kwargs):
        raise metadata_error('ACK metadata source unavailable after validation')
    monkeypatch.setattr(runtime, '_native_parent_evidence', unavailable)
    with pytest.raises(runtime.ProviderCompletionError) as caught:
        runtime.run_agy_process(runtime.build_agy_argv(str(executable), 'work', timeout_seconds=5),
            cwd=workspace, evidence_root=tmp_path / 'evidence', hard_timeout_seconds=5)
    assert caught.value.result.finish.work_summary == 'Implemented'
    assert caught.value.result.finish_ack_time is None


@pytest.mark.parametrize('streamed_finish', [True, False])
def test_later_diagnostic_result_preserves_current_finish_and_original_ack_time(tmp_path, streamed_finish):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    events = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    if not streamed_finish:
        events = [event for event in events if event.get('step_update', {}).get('step_type') != 'finish']
    events.append(dict(event='result', result=dict(conversation_id='conversation-1', status='ERROR', error='stream closed')))
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    stream = '\n'.join(map(json.dumps, events))
    executable = tmp_path / 'fake-provider'
    executable.write_text('#!' + sys.executable + '\nimport sys\n'
        + _current_parent_finish_script(parent) + f'print({stream!r},flush=True)\n')
    executable.chmod(0o755)
    observed = []
    result = runtime.run_agy_process(runtime.build_agy_argv(str(executable), 'work', timeout_seconds=5),
        cwd=workspace, evidence_root=tmp_path / 'evidence', hard_timeout_seconds=5, on_finish=observed.append)
    original = [json.loads(line) for line in parent.read_text().splitlines()]
    expected_ack = next(record['created_at'] for record in original if record['step_index'] == 99)
    assert result.finish.work_summary == 'Implemented' and result.finish_ack_time == expected_ack
    assert observed == [99] and result.finish_error is None
    closure = json.loads((tmp_path / 'evidence/execution-unit/execution-unit-closure.json').read_text())
    assert closure['quiescent'] is True


@pytest.mark.parametrize('history', [
    dict(event='step_update', conversation_id='other', step_update=dict(conversation_id='other', state='ACTIVE', step_type='tool')),
    dict(event='step_summary', conversation_id='other', step_summary=dict(conversation_id='other', display='older lifecycle')),
    dict(event='step_update', step_update='optional malformed lifecycle display'),
    dict(event='step_summary'),
])
def test_unrelated_history_does_not_discard_current_acquired_finish(tmp_path, history):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    events = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    events.insert(1, history)
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    stream = '\n'.join(map(json.dumps, events))
    executable = tmp_path / 'fake-provider'
    executable.write_text('#!' + sys.executable + '\nimport sys\n'
        + _current_parent_finish_script(parent) + f'print({stream!r},flush=True)\n')
    executable.chmod(0o755)
    result = runtime.run_agy_process(runtime.build_agy_argv(str(executable), 'work', timeout_seconds=5),
        cwd=workspace, evidence_root=tmp_path / 'evidence', hard_timeout_seconds=5)
    assert result.conversation_id == 'conversation-1' and result.finish.work_summary == 'Implemented'
    original = [json.loads(line) for line in parent.read_text().splitlines()]
    assert result.finish_ack_time == next(record['created_at'] for record in original if record['step_index'] == 99)


@pytest.mark.parametrize('identity_failure', ['current-finish', 'current-result', 'second-init', 'non-native-history'])
def test_acquisition_tolerance_preserves_current_identity_and_non_native_gates(tmp_path, identity_failure):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    events = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    if identity_failure == 'current-finish':
        events[-2]['step_update']['conversation_id'] = 'other'
    elif identity_failure == 'current-result':
        events[-1]['result']['conversation_id'] = 'other'
    elif identity_failure == 'second-init':
        events.insert(1, dict(event='init', conversation_id='other'))
    else:
        events.insert(1, dict(event='step_summary', conversation_id='other', step_summary=dict(conversation_id='other')))
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    stream = '\n'.join(map(json.dumps, events))
    executable = tmp_path / 'fake-provider'
    executable.write_text('#!' + sys.executable + '\nimport sys\n'
        + _current_parent_finish_script(parent) + f'print({stream!r},flush=True)\n')
    executable.chmod(0o755)
    argv = runtime.build_agy_argv(str(executable), 'work', timeout_seconds=5,
        **(dict(finalize_only=True, conversation_id='conversation-1') if identity_failure == 'non-native-history' else {}))
    with pytest.raises(runtime.ProviderCompletionError) as caught:
        runtime.run_agy_process(argv, cwd=workspace, evidence_root=tmp_path / 'evidence', hard_timeout_seconds=5)
    assert caught.value.result is None and caught.value.acquisition_valid is False
