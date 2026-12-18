from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from claude_agy_teamwork.engine import AgyExecutionResult, EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.execution_unit import ProcessIdentity, ProcessRecord, ExecutionUnitError
from tests.test_simple_engine import _finish


class Observer:
    backend = 'fake'
    version = 'posix-process-observer-v1'
    records = ()
    failure = False

    def snapshot(self, *, deadline=None):
        if self.failure:
            raise ExecutionUnitError('observation failed')
        return self.records

    def identity_for_pid(self, pid, *, deadline=None):
        if self.failure:
            raise ExecutionUnitError('observation failed')
        return next((row.identity for row in self.records if row.identity.pid == pid), None)


@pytest.fixture
def orphan(tmp_path, monkeypatch):
    workspace = tmp_path / 'host'
    workspace.mkdir()
    calls = []
    def project(host, destination, scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('partial candidate')
        return destination
    def agy(kind, prompt, cwd, conversation, observe):
        calls.append((kind, prompt, cwd, conversation))
        return AgyExecutionResult(_finish(), conversation)
    engine = SimpleHarnessEngine(workspace, projector=project, agy_executor=agy)
    config = engine.init_task('task-1', goal='Implement', scopes=('value.txt',))
    engine._bind_task_conversation('task-1', 'sticky')
    canonical = Path(config['canonical_workspace_path'])
    store = engine._store('task-1', 1)
    state = store.create(conversation_id='sticky', predecessor_digest=None, scope_digest=hashlib.sha256(b'["value.txt"]').hexdigest())
    unit = engine._task_dir('task-1') / 'provider-evidence/work-orphan/execution-unit'
    unit.mkdir(parents=True)
    path = unit / 'execution-unit-registry.json'
    path.write_text(json.dumps({
        'schema_version': 'agy-execution-unit-registry-v1', 'state': 'ACTIVE',
        'unit_id': 'orphan', 'quarantine_path': str(canonical),
        'direct_identity': {'pid': 999999, 'os_start_identity': 'original'},
        'baseline_identities': [], 'baseline_observed_at': 1.0,
        'owned_identities': [{'pid': 999999, 'os_start_identity': 'original', 'depth': 0}],
        'backend': 'fake', 'backend_version': 'posix-process-observer-v1',
    }))
    observer = Observer()
    monkeypatch.setattr('claude_agy_teamwork.execution_unit.PosixProcessObserver', lambda: observer)
    kwargs = dict(expected_round=1, expected_revision=state.revision, expected_conversation='sticky',
        abandoned_registry_path=str(path), abandoned_registry_digest=hashlib.sha256(path.read_bytes()).hexdigest(),
        abandoned_unit_id='orphan', abandoned_pid=999999, abandoned_start_identity='original')
    return engine, store, canonical, path, observer, kwargs, calls


def test_abandon_initial_orphan_is_append_only_replay_and_resumes_same_work(orphan):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    original = (store.state_path.read_bytes(), path.read_bytes(), (canonical / 'value.txt').read_bytes())
    receipt = engine.abandon_provider('task-1', **kwargs)
    assert engine.abandon_provider('task-1', **kwargs) == receipt
    data = json.loads(Path(receipt.path).read_bytes())
    assert data['status'] == 'ABANDONED_UNKNOWN' and data['quiescent'] is False
    assert original == (store.state_path.read_bytes(), path.read_bytes(), (canonical / 'value.txt').read_bytes())
    assert not list(path.parent.parent.glob('*stdout*'))
    assert engine.status('task-1').finish is None
    frozen = engine.run('task-1')
    assert frozen.phase == 'FROZEN' and frozen.conversation_id == 'sticky' and frozen.round_number == 1
    assert len(calls) == 1 and calls[0][0] == 'WORK' and calls[0][3] == 'sticky'
    assert 'Implementation Worker' in calls[0][1] and 'Review Orchestrator' in calls[0][1]


@pytest.mark.parametrize('change', ['expected_round', 'expected_revision', 'expected_conversation', 'abandoned_registry_digest', 'abandoned_unit_id', 'abandoned_pid', 'abandoned_start_identity', 'abandoned_registry_path'])
def test_abandon_stale_or_changed_binding_has_no_receipt(orphan, change):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    kwargs[change] = kwargs[change] + 1 if isinstance(kwargs[change], int) else str(kwargs[change]) + '-changed'
    with pytest.raises(EngineExecutionError):
        engine.abandon_provider('task-1', **kwargs)
    assert not path.with_name('execution-unit-abandonment.json').exists()


@pytest.mark.parametrize('mode', ['direct', 'detached', 'failure', 'active-operation', 'published', 'provider', 'canonical', 'ambiguous', 'scope'])
def test_abandon_unsafe_boundary_has_no_receipt(orphan, monkeypatch, mode):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    if mode in {'direct', 'detached'}:
        observer.records = (ProcessRecord(ProcessIdentity(999999 if mode == 'direct' else 888888, 'original'), 1, 1, str(canonical), os.geteuid(), 1.0),)
    elif mode == 'failure':
        observer.failure = True
    elif mode in {'active-operation', 'published', 'scope'}:
        state = json.loads(store.state_path.read_bytes())
        state['active_operation' if mode == 'active-operation' else 'candidate_digest' if mode == 'published' else 'scope_digest'] = {'kind': 'WORK', 'status': 'RUNNING', 'attempt_id': 'live'} if mode == 'active-operation' else 'a' * 64
        store.state_path.write_text(json.dumps(state))
    elif mode == 'provider':
        monkeypatch.setenv('CLAUDE_AGY_PROVIDER_CONTEXT', '1')
    elif mode == 'canonical':
        monkeypatch.chdir(canonical)
    else:
        other = path.parent.parent.parent / 'work-other/execution-unit/execution-unit-registry.json'
        other.parent.mkdir(parents=True)
        other.write_bytes(path.read_bytes())
    with pytest.raises(EngineExecutionError):
        engine.abandon_provider('task-1', **kwargs)
    assert not path.with_name('execution-unit-abandonment.json').exists()


def test_abandon_pid_reuse_is_absent_and_receipt_tamper_rejected(orphan):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    observer.records = (ProcessRecord(ProcessIdentity(999999, 'reused'), 1, 1, '/tmp', os.geteuid(), 1.0),)
    receipt = engine.abandon_provider('task-1', **kwargs)
    value = json.loads(Path(receipt.path).read_bytes())
    value['quiescent'] = True
    Path(receipt.path).write_text(json.dumps(value))
    with pytest.raises(EngineExecutionError):
        engine.abandon_provider('task-1', **kwargs)


def test_initial_reframe_rejects_before_receipt(orphan):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    # A valid carried finding makes the missing predecessor the decisive failure.
    state = json.loads(store.state_path.read_bytes())
    state['open_blocking_findings'] = ['F-1']
    store.state_path.write_text(json.dumps(state))
    binding = {k: v for k, v in kwargs.items() if k.startswith('abandoned_')}
    with pytest.raises(EngineExecutionError):
        engine.reframe('task-1', directive='Retry', finding_outcomes={'F-1': 'Outcome'}, **binding)
    assert not path.with_name('execution-unit-abandonment.json').exists()


def test_abandon_cli_dispatches_exact_bindings(orphan, monkeypatch, capsys):
    from claude_agy_teamwork import cli
    engine, store, canonical, path, observer, kwargs, calls = orphan
    monkeypatch.setattr(cli, '_engine', lambda args: engine)
    argv = ['abandon-provider', '--task-id', 'task-1']
    for key, value in kwargs.items():
        argv.extend(['--' + key.replace('_', '-').replace('abandoned-registry-path', 'abandoned-registry'), str(value)])
    assert cli.main(argv) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert Path(receipt['path']).is_file()
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out) == receipt


@pytest.mark.parametrize('change', ['expected_revision', 'expected_conversation', 'abandoned_registry_digest', 'abandoned_unit_id'])
def test_abandon_replay_changed_bindings_reject(orphan, change):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    receipt = engine.abandon_provider('task-1', **kwargs)
    original = Path(receipt.path).read_bytes()
    kwargs[change] = kwargs[change] + 1 if isinstance(kwargs[change], int) else str(kwargs[change]) + '-changed'
    with pytest.raises(EngineExecutionError):
        engine.abandon_provider('task-1', **kwargs)
    assert Path(receipt.path).read_bytes() == original


def test_abandon_current_pointer_is_authority_and_resume_rechecks_liveness(orphan):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    # Migrate the idle initial round before restoring its active registry.
    held = path.parent.parent.rename(path.parent.parent.with_name('held-evidence'))
    migrated = engine.migrate_checkpoint('task-1', expected_round=1,
        expected_revision=kwargs['expected_revision'], live_workspace_digest=engine._candidate_digest(canonical))
    held.rename(path.parent.parent)
    kwargs['expected_revision'] = migrated.revision
    engine.abandon_provider('task-1', **kwargs)
    observer.records = (ProcessRecord(ProcessIdentity(888888, 'detached'), 1, 1, str(canonical), os.geteuid(), 1.0),)
    with pytest.raises(EngineExecutionError):
        engine.run('task-1')
    assert calls == []
    observer.records = ()
    frozen = engine.run('task-1')
    assert frozen.phase == 'FROZEN' and frozen.round_number == 1
    assert frozen.conversation_id == 'sticky' and len(calls) == 1


def test_abandon_recorded_child_outside_workspace_rejects(orphan):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    value = json.loads(path.read_bytes())
    value['owned_identities'].append({'pid': 888888, 'os_start_identity': 'child', 'depth': 1})
    path.write_text(json.dumps(value))
    kwargs['abandoned_registry_digest'] = hashlib.sha256(path.read_bytes()).hexdigest()
    observer.records = (ProcessRecord(ProcessIdentity(888888, 'child'), 1, 1, '/tmp', os.geteuid(), 1.0),)
    with pytest.raises(EngineExecutionError):
        engine.abandon_provider('task-1', **kwargs)
    assert not path.with_name('execution-unit-abandonment.json').exists()


def test_legacy_abandoned_resume_rechecks_detached_descendants(orphan):
    engine, store, canonical, path, observer, kwargs, calls = orphan
    engine.abandon_provider('task-1', **kwargs)
    observer.records = (ProcessRecord(ProcessIdentity(888888, 'late-child'), 1, 1, str(canonical), os.geteuid(), 1.0),)
    with pytest.raises(EngineExecutionError):
        engine.run('task-1')
    assert calls == []

@pytest.mark.usefixtures('semantic_process_observer')
def test_approved_historical_abandonment_reaches_real_dispatch(orphan, tmp_path, monkeypatch):
    from claude_agy_teamwork import engine as engine_module
    engine, store, canonical, registry, observer, kwargs, calls = orphan
    engine.abandon_provider('task-1', **kwargs)
    engine.agy_executor = engine._execute_agy
    executable = tmp_path / 'provider'
    call_log = tmp_path / 'dispatch.json'
    executable.write_text('#!/usr/bin/env python3\nimport json,sys\nfrom pathlib import Path\n'
                          + 'Path(' + repr(str(call_log)) + ').write_text(json.dumps(sys.argv[1:]))\n'
                          + 'print(json.dumps({"event":"init","conversation_id":"sticky"}),flush=True)\nsys.exit(1)\n')
    executable.chmod(0o755)
    original_which = engine_module.shutil.which
    monkeypatch.setattr(engine_module.shutil, 'which', lambda name: str(executable) if name == 'agy' else original_which(name))
    with pytest.raises(RuntimeError, match='did not complete successfully'):
        engine.run('task-1')
    argv = json.loads(call_log.read_text())
    assert '--conversation=sticky' in argv
    assert next(arg for arg in argv if arg.startswith('--print=')).startswith('--print=/boost ')
    assert json.loads(registry.with_name('execution-unit-abandonment.json').read_text())['status'] == 'ABANDONED_UNKNOWN'


def test_abandonment_clears_native_pending_origin_for_fresh_dispatch(orphan, monkeypatch):
    engine, store, canonical, registry, observer, kwargs, calls = orphan
    outcome = registry.parent.parent / 'outcome.json'
    outcome.write_text(json.dumps({'execution_mode': 'native-boost', 'settled': False,
                                  'conversation_id': None, 'round_number': 1,
                                  'finish': None, 'native_prior_refs': []}))
    assert not (outcome.parent / 'agy.stdout.ndjson').exists()
    engine.abandon_provider('task-1', **kwargs)
    engine.agy_executor = engine._execute_agy
    monkeypatch.setattr('claude_agy_teamwork.engine.shutil.which', lambda _: '/bin/false')
    dispatched = []
    def provider(argv, **options):
        dispatched.append(options['native_prior_streams'])
        raise RuntimeError('DISPATCHED')
    monkeypatch.setattr('claude_agy_teamwork.engine.run_agy_process', provider)
    # The exactly abandoned origin is history, never a continuation source.
    with pytest.raises(RuntimeError, match='DISPATCHED'):
        engine.run('task-1')
    assert dispatched == [[]]
