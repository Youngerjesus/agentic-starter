import sys
import json
import shutil
from types import SimpleNamespace

import pytest
from claude_agy_teamwork import engine, provider_runtime as runtime

SONNET = 'claude-sonnet-5-5-high'
SONNET_MEDIUM = 'claude-sonnet-5-5-medium'
GEMINI = 'gemini-4-argon-high'
GEMINI_MEDIUM = 'gemini-4-argon-medium'
GEMINI_LEGACY = 'gemini-3.8-flash-high'
QUOTA = 'API error (attempt 1): RESOURCE_EXHAUSTED (code 429): Individual quota reached.'


def test_default_and_explicit_model():
    assert f'--model={GEMINI}' in runtime.build_agy_argv('agy', 'work', timeout_seconds=2)
    assert f'--model={SONNET}' in runtime.build_agy_argv('agy', 'work', timeout_seconds=2, model=SONNET)


def test_default_argv_uses_high_effort_not_medium():
    argv = runtime.build_agy_argv('agy', 'work', timeout_seconds=2)
    assert '--effort=high' in argv and '--effort=medium' not in argv


def test_explicit_argon_medium_uses_medium_effort():
    argv = runtime.build_agy_argv('agy', 'work', timeout_seconds=2, model=GEMINI_MEDIUM)
    assert f'--model={GEMINI_MEDIUM}' in argv and '--effort=medium' in argv and '--effort=high' not in argv


@pytest.mark.parametrize('model, effort', [(GEMINI, 'high'), (GEMINI_MEDIUM, 'medium'), (GEMINI_LEGACY, 'high'), (SONNET, 'high'), (SONNET_MEDIUM, 'medium')])
def test_persisted_model_resumes_unchanged_with_selected_effort(tmp_path, monkeypatch, model, effort):
    ok = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=None, quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [ok], selected=model)
    harness._execute_agy('WORK', 'resume', cwd, 'conv', lambda _: None)
    argv = calls[0][0]
    assert f'--model={model}' in argv
    assert [arg for arg in argv if arg.startswith('--effort=')] == [f'--effort={effort}']
    assert json.loads((tmp_path / 'task.json').read_text())['agy_model'] == model


def test_init_selects_gemini(tmp_path):
    source = tmp_path / 'source'
    (source / 'src').mkdir(parents=True)
    (source / 'src' / 'value.txt').write_text('value')
    def project(workspace, destination, _scopes):
        shutil.copytree(workspace / 'src', destination / 'src')
        return destination

    harness = engine.SimpleHarnessEngine(source, projector=project)
    assert harness.init_task('new', goal='Work', scopes=('src',))['agy_model'] == GEMINI


@pytest.mark.parametrize('error', ['RESOURCE_EXHAUSTED', 'RESOURCE_EXHAUSTED: capacity', 'DEADLINE_EXCEEDED', 'API error (attempt 1): INTERNAL (code 500): Internal error encountered.'])
def test_only_individual_quota_switches(error):
    assert runtime.individual_quota_error(error) is None
    assert runtime.individual_quota_error(QUOTA) == QUOTA


def _executor(tmp_path, monkeypatch, results, *, selected=None):
    cwd = tmp_path / 'workspace'
    cwd.mkdir()
    config = {'scopes': [], 'conversation_id': 'conv'}
    if selected:
        config['agy_model'] = selected
    (tmp_path / 'task.json').write_text(json.dumps(config))
    harness = engine.SimpleHarnessEngine(tmp_path, agy_timeout_seconds=2)
    monkeypatch.setattr(engine.shutil, 'which', lambda _: '/bin/agy')
    monkeypatch.setattr(harness, '_ensure_controls_dir', lambda _: tmp_path)
    monkeypatch.setattr(harness, '_candidate_digest', lambda _: 'candidate')
    monkeypatch.setattr(harness, '_source_scope_digest', lambda *_: 'source')
    calls = []
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        kwargs['evidence_root'].mkdir(parents=True, exist_ok=True)
        result = results.pop(0)
        if type(result.finish) is object:
            from claude_agy_teamwork.round_state import FinishResult
            result.finish = FinishResult("Complete", (), (), True, ())
        return result
    monkeypatch.setattr(engine, 'run_agy_process', run)
    return harness, cwd, calls


@pytest.mark.parametrize('sonnet', [SONNET, SONNET_MEDIUM])
def test_settled_quota_retries_same_conversation_then_resume_sticks(tmp_path, monkeypatch, capsys, sonnet):
    ok = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=None, quota_error=None, retry_safe=False)
    failure = SimpleNamespace(conversation_id='conv', finish=None, finish_error='quota', quota_error=QUOTA, retry_safe=True)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [failure, ok, ok], selected=sonnet)
    harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    harness._execute_agy('WORK', 'resume', cwd, 'conv', lambda _: None)
    assert [next(x for x in argv if x.startswith('--model=')) for argv, _ in calls] == [f'--model={sonnet}', f'--model={GEMINI}', f'--model={GEMINI}']
    assert [next(x for x in argv if x.startswith('--effort=')) for argv, _ in calls] == [
        '--effort=medium' if sonnet == SONNET_MEDIUM else '--effort=high',
        '--effort=high', '--effort=high',
    ]
    assert all('--conversation=conv' in argv and kw['cwd'] == cwd for argv, kw in calls)
    assert all('Model inherit' in next(x for x in argv if x.startswith('--print=')) for argv, _ in calls)
    config = json.loads((tmp_path / 'task.json').read_text())
    assert config['agy_model_switch']['reason'] == QUOTA
    assert sonnet in capsys.readouterr().err


def test_missing_model_state_adopts_gemini_at_dispatch(tmp_path, monkeypatch):
    ok = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=None, quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [ok])
    harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    assert next(x for x in calls[0][0] if x.startswith('--model=')) == f'--model={GEMINI}'
    assert json.loads((tmp_path / 'task.json').read_text())['agy_model'] == GEMINI


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sandbox-exec input isolation")
def test_external_roots_are_granted_and_sandboxed_for_work_and_finalize(tmp_path, monkeypatch):
    ok = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=None, quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [ok, ok])
    first = tmp_path / 'raw-data'
    second = tmp_path / 'prior-results'
    for root in (first, second):
        root.mkdir()
        (root / 'item.txt').write_text('read only')
    config_path = tmp_path / 'task.json'
    config = json.loads(config_path.read_text())
    config['external_read_only_dirs'] = [str(first), str(second)]
    config_path.write_text(json.dumps(config))
    harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    harness._execute_agy('FINALIZE', 'finalize', cwd, 'conv', lambda _: None)
    assert len(calls) == 2
    for argv, kwargs in calls:
        assert [arg for arg in argv if arg.startswith('--add-dir=')] == [
            f'--add-dir={tmp_path.resolve()}', f'--add-dir={first.resolve()}',
            f'--add-dir={second.resolve()}',
        ]
        profile = kwargs['sandbox_profile']
        assert profile.count('(deny file-write* (subpath ') == 2
        assert str(first) in profile and str(second) in profile


def test_no_external_roots_keeps_existing_provider_arguments(tmp_path, monkeypatch):
    ok = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=None, quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [ok])
    harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    argv, kwargs = calls[0]
    assert [arg for arg in argv if arg.startswith('--add-dir=')] == [f'--add-dir={tmp_path.resolve()}']
    assert kwargs['sandbox_profile'] is None

def test_persisted_sandbox_off_is_used_for_work_and_finalize(tmp_path, monkeypatch):
    ok = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=None, quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [ok, ok, ok])
    config_path = tmp_path / 'task.json'
    config = json.loads(config_path.read_text())
    config['native_sandbox'] = 'off'
    config_path.write_text(json.dumps(config))
    harness._execute_agy('WORK', 'fresh', cwd, None, lambda _: None)
    harness._execute_agy('WORK', 'resume', cwd, 'conv', lambda _: None)
    harness._execute_agy('FINALIZE', 'finish', cwd, 'conv', lambda _: None)
    assert len(calls) == 3
    assert '--new-project' in calls[0][0]
    assert '--conversation=conv' in calls[1][0]
    assert all('--sandbox' not in argv for argv, _ in calls)
    assert all('--dangerously-skip-permissions' not in argv for argv, _ in calls)
    assert all('sandbox setting' in next(arg for arg in argv if arg.startswith('--print='))
               for argv, _ in calls)


@pytest.mark.parametrize('sonnet', [SONNET, SONNET_MEDIUM])
def test_persisted_sonnet_remains_selected_without_quota(tmp_path, monkeypatch, sonnet):
    ok = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=None, quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [ok], selected=sonnet)
    harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    assert next(x for x in calls[0][0] if x.startswith('--model=')) == f'--model={sonnet}'
    assert json.loads((tmp_path / 'task.json').read_text())['agy_model'] == sonnet


@pytest.mark.parametrize('sonnet', [SONNET, SONNET_MEDIUM])
def test_post_finish_quota_does_not_redispatch(tmp_path, monkeypatch, sonnet):
    finished = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=QUOTA, quota_error=QUOTA, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [finished], selected=sonnet)
    assert harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None).finish is finished.finish
    assert len(calls) == 1
    assert json.loads((tmp_path / 'task.json').read_text())['agy_model'] == GEMINI


@pytest.mark.parametrize('sonnet', [SONNET, SONNET_MEDIUM])
def test_mid_work_quota_stops_without_retry(tmp_path, monkeypatch, sonnet):
    failure = SimpleNamespace(conversation_id='conv', finish=None, finish_error='quota', quota_error=QUOTA, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [failure], selected=sonnet)
    with pytest.raises(engine.EngineExecutionError, match='lifecycle'):
        harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    assert len(calls) == 1
    config = json.loads((tmp_path / 'task.json').read_text())
    assert config['agy_model'] == GEMINI
    assert config['agy_model_switch']['source'] == sonnet


def test_gemini_quota_stops_without_switch(tmp_path, monkeypatch, capsys):
    failure = SimpleNamespace(conversation_id='conv', finish=None, finish_error='quota', quota_error=QUOTA, retry_safe=True)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [failure], selected=GEMINI)
    with pytest.raises(engine.EngineExecutionError):
        harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    assert len(calls) == 1
    assert json.loads((tmp_path / 'task.json').read_text())['agy_model'] == GEMINI
    assert capsys.readouterr().err == ''


def _quota_stream(*updates, error=QUOTA):
    return '\n'.join(json.dumps(x) for x in [
        {'event': 'init', 'conversation_id': 'conversation-1'},
        *updates,
        {'event': 'result', 'result': {'conversation_id': 'conversation-1', 'status': 'ERROR', 'error': error}},
    ]) + '\n'


@pytest.mark.usefixtures('semantic_process_observer')
@pytest.mark.parametrize('returncode', [0, 1])
def test_real_process_quota_bound_to_settled_stream(tmp_path, returncode):
    import sys
    observed = []
    result = runtime.run_agy_process(
        (sys.executable, '-c', f'import sys; print({_quota_stream()!r}, end=""); sys.exit({returncode})'),
        cwd=tmp_path, evidence_root=tmp_path / 'evidence', hard_timeout_seconds=5,
        on_conversation=observed.append,
    )
    assert result.quota_error == QUOTA and result.retry_safe
    assert result.conversation_id == 'conversation-1' and observed == ['conversation-1']
    assert result.finish is None
    assert (tmp_path / 'evidence/execution-unit/execution-unit-closure.json').is_file()


@pytest.mark.parametrize('terminal', [False, True])
def test_quota_after_parent_delegation_ignores_child_terminal(tmp_path, terminal):
    from tests.test_provider_runtime_simple import _child_transcript, _subagent_event
    uri = _child_transcript(tmp_path, 'worker', 'Implementation Worker',
                            started_at='2026-01-01T00:00:00Z', finished_at='2026-01-01T00:00:01Z', terminal=terminal)
    stream = _quota_stream(_subagent_event(1, 'Implementation Worker', 'worker', uri))
    assert runtime._quota_failure(stream) == ('conversation-1', QUOTA, True)


@pytest.mark.parametrize('update', [
    {'step_index': 1, 'state': 'ACTIVE', 'step_type': 'tool'},
    {'step_index': 1, 'state': 'ERROR', 'step_type': 'subagent', 'tool_name': 'invoke_subagent'},
    {'step_index': 1, 'state': 'DONE', 'step_type': 'finish'},
])
def test_quota_cannot_retry_unresolved_or_finish_activity(update):
    assert runtime._quota_failure(_quota_stream({'event': 'step_update', 'step_update': update}))[2] is False


@pytest.mark.parametrize('error', ['RESOURCE_EXHAUSTED', 'Your AI credits balance is too low to continue.', 'UNAVAILABLE'])
def test_generic_failure_is_not_quota(error):
    assert runtime._quota_failure(_quota_stream(error=error)) is None


def test_generic_engine_failure_does_not_switch(tmp_path, monkeypatch, capsys):
    failure = SimpleNamespace(conversation_id='conv', finish=None, finish_error='network', quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [failure])
    with pytest.raises(engine.EngineExecutionError):
        harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    assert len(calls) == 1
    assert json.loads((tmp_path / 'task.json').read_text())['agy_model'] == GEMINI
    assert capsys.readouterr().err == ''


@pytest.mark.parametrize('completion', [
    {'step_index': 1, 'state': 'DONE', 'step_type': 'subagent'},
    {'step_index': 1, 'state': 'DONE'},
    {'step_index': 1, 'state': 'ERROR'},
])
def test_invocation_identity_cannot_disappear_at_completion(completion):
    active = {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'ACTIVE', 'step_type': 'subagent', 'tool_name': 'invoke_subagent'}}
    done = {'event': 'step_update', 'step_update': completion}
    assert runtime._quota_failure(_quota_stream(active, done))[2] is False


@pytest.mark.parametrize('status', ['ACTIVE', 'RUNNING', 'UNKNOWN'])
def test_done_command_with_nonterminal_tool_status_blocks_retry(status):
    done = {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'DONE', 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'status': status, 'task_id': 'background'}}}
    assert runtime._quota_failure(_quota_stream(done))[2] is False


def test_background_identity_without_status_blocks_retry():
    done = {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'DONE', 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'task_id': 'background'}}}
    assert runtime._quota_failure(_quota_stream(done))[2] is False


def test_unknown_subagent_identity_cannot_disappear():
    active = {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'ACTIVE', 'step_type': 'subagent'}}
    done = {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'DONE'}}
    assert runtime._quota_failure(_quota_stream(active, done))[2] is False


@pytest.mark.parametrize('terminal_info, safe', [(None, False), ({'status': 'DONE', 'task_id': 'background'}, True), ({'status': 'DONE', 'task_id': 'other'}, False)])
def test_background_status_cannot_disappear_between_updates(terminal_info, safe):
    active = {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'ACTIVE', 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'status': 'RUNNING', 'task_id': 'background'}}}
    done = {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'DONE', 'step_type': 'tool', 'tool_name': 'run_command'}}
    if terminal_info is not None:
        done['step_update']['tool_info'] = terminal_info
    assert runtime._quota_failure(_quota_stream(active, done))[2] is safe


@pytest.mark.parametrize('model', [SONNET_MEDIUM, SONNET, GEMINI, GEMINI_MEDIUM, GEMINI_LEGACY])
def test_explicit_init_persists_model_and_preserves_selection_on_reinit(tmp_path, model):
    from claude_agy_teamwork import cli
    source = tmp_path / 'source'
    (source / 'src').mkdir(parents=True)
    (source / 'src/value.txt').write_text('value')
    def project(workspace, destination, _scopes):
        shutil.copytree(workspace / 'src', destination / 'src')
        return destination
    args = cli.build_parser().parse_args(['init', '--task-id', 'new', '--agy-model', model])
    harness = engine.SimpleHarnessEngine(source, projector=project)
    first = harness.init_task('new', goal='Work', scopes=('src',), agy_model=args.agy_model)
    assert first['agy_model'] == model
    assert harness.init_task('new', goal='Work', scopes=('src',), agy_model=model) == first
    assert harness.init_task('new', goal='Work', scopes=('src',)) == first
    config_path = source / '.claude-agy-teamwork/new/task.json'
    before = config_path.read_bytes()
    other = GEMINI if model != GEMINI else SONNET_MEDIUM
    with pytest.raises(engine.EngineExecutionError, match='different Agy model'):
        harness.init_task('new', goal='Work', scopes=('src',), agy_model=other)
    assert config_path.read_bytes() == before


def test_invalid_init_model_is_rejected_before_creating_task(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    harness = engine.SimpleHarnessEngine(source)
    with pytest.raises(engine.EngineExecutionError, match='unsupported Agy model'):
        harness.init_task('invalid', goal='Work', scopes=('src',), agy_model='arbitrary-model')
    assert not (source / '.claude-agy-teamwork').exists()


@pytest.mark.parametrize('error', ['RESOURCE_EXHAUSTED: capacity', 'DEADLINE_EXCEEDED', 'Your AI credits balance is too low to continue.', 'INTERNAL (code 500)'])
def test_medium_non_individual_failure_preserves_model_without_retry(tmp_path, monkeypatch, error):
    failure = SimpleNamespace(conversation_id='conv', finish=None, finish_error=error, quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [failure], selected=SONNET_MEDIUM)
    with pytest.raises(engine.EngineExecutionError):
        harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    assert len(calls) == 1
    assert json.loads((tmp_path / 'task.json').read_text())['agy_model'] == SONNET_MEDIUM


@pytest.mark.parametrize('selection, expected', [(None, GEMINI), (GEMINI_MEDIUM, GEMINI_MEDIUM), (SONNET_MEDIUM, SONNET_MEDIUM)])
def test_public_cli_init_persists_default_or_explicit_model(tmp_path, monkeypatch, capsys, selection, expected):
    from claude_agy_teamwork import cli
    source = tmp_path / 'source'
    (source / 'src').mkdir(parents=True)
    (source / 'src/value.txt').write_text('value')
    def project(workspace, destination, _scopes):
        shutil.copytree(workspace / 'src', destination / 'src')
        return destination
    harness = engine.SimpleHarnessEngine(source, projector=project)
    monkeypatch.setattr(cli, '_engine', lambda args: harness)
    args = ['init', '--task-id', 'new', '--goal', 'Work', '--scope', 'src']
    if selection is not None:
        args.extend(['--agy-model', selection])
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)['agy_model'] == expected
    config = json.loads((source / '.claude-agy-teamwork/new/task.json').read_text())
    assert config['agy_model'] == expected
    argv = runtime.build_agy_argv('agy', 'work', timeout_seconds=2, model=config['agy_model'])
    assert f'--model={expected}' in argv
    effort = 'medium' if expected.endswith('-medium') else 'high'
    assert [arg for arg in argv if arg.startswith('--effort=')] == [f'--effort={effort}']
