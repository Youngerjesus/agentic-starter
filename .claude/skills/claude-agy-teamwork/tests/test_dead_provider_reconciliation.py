"""Dead harness-parent provider attempts: classification, recovery and redispatch."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from claude_agy_teamwork.engine import AgyExecutionResult, EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.execution_unit import ProcessIdentity, ProcessRecord
from tests.test_abandon_provider import Observer
from tests.test_simple_engine import _finish

ATTEMPT = 'work-' + '0bb4' + 'a' * 28
PID, START = 68721, 'Tue Oct 13 22:50:13 2026'
OUT_OF_SCOPE = ('.codex-agy-teamwork', '.pytest_cache', '.ruff_cache')


@pytest.fixture
def killed(tmp_path, monkeypatch):
    """Reproduce the incident: the harness parent was killed while Agy ran."""
    workspace = tmp_path / 'host'
    workspace.mkdir()
    calls = []

    def project(host, destination, scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('partial candidate')
        return destination

    def agy(kind, prompt, cwd, conversation, observe, **kwargs):
        calls.append((kind, conversation, prompt, kwargs.get('recovery_of', ())))
        return AgyExecutionResult(_finish(), conversation)

    engine = SimpleHarnessEngine(workspace, projector=project, agy_executor=agy)
    config = engine.init_task('task-1', goal='Implement', scopes=('value.txt',))
    engine._bind_task_conversation('task-1', 'sticky')
    canonical = Path(config['canonical_workspace_path'])
    store = engine._store('task-1', 1)
    state = store.create(conversation_id='sticky', predecessor_digest=None,
                         scope_digest=hashlib.sha256(b'["value.txt"]').hexdigest())
    attempt = engine._task_dir('task-1') / 'provider-evidence' / ATTEMPT
    unit = attempt / 'execution-unit'
    unit.mkdir(parents=True)
    registry = unit / 'execution-unit-registry.json'
    registry.write_text(json.dumps({
        'schema_version': 'agy-execution-unit-registry-v1', 'state': 'ACTIVE',
        'unit_id': 'agy-67746-4576424992', 'quarantine_path': str(canonical.resolve()),
        'direct_identity': {'pid': PID, 'os_start_identity': START},
        'baseline_identities': [], 'baseline_observed_at': 1.0,
        'owned_identities': [{'pid': PID, 'os_start_identity': START, 'depth': 0}],
        'backend': 'fake', 'backend_version': 'posix-process-observer-v1',
    }))
    # The parent wrote its pending outcome before launch and never returned.
    (attempt / 'outcome.json').write_text(json.dumps({
        'task_id': 'task-1', 'round_number': 1, 'conversation_id': None,
        'execution_mode': 'native-boost', 'settled': False, 'finish': None,
        'native_prior_refs': [], 'withdrawn_finish_steps': {},
        'production_epoch_started_at': None,
    }))
    pub_cache = canonical / '.codex-agy-teamwork/task-1/controls/flutter-pub-cache/hosted'
    pub_cache.mkdir(parents=True)
    (pub_cache / 'package.txt').write_text('cache')
    for name in ('.pytest_cache', '.ruff_cache'):
        (canonical / name).mkdir()
        (canonical / name / 'CACHEDIR.TAG').write_text('cache')
    observer = Observer()
    monkeypatch.setattr('claude_agy_teamwork.execution_unit.PosixProcessObserver', lambda: observer)
    return engine, state, canonical, attempt, registry, observer, calls


def _remove_out_of_scope(canonical):
    import shutil
    for name in OUT_OF_SCOPE:
        shutil.rmtree(canonical / name)


def _work_calls(calls):
    return [(kind, conversation, tuple(recovery_of)) for kind, conversation, _, recovery_of in calls]


def test_incident_reconciliation_unblocks_recover_generated(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    original_registry = registry.read_bytes()
    # The deadlock before reconciliation: recover-generated requires quiescence.
    with pytest.raises(EngineExecutionError, match='unresolved ACTIVE'):
        engine.recover_generated('task-1', paths=OUT_OF_SCOPE, expected_round=1,
            expected_revision=state.revision, provider_generated_confirmed=True)

    result = engine.reconcile_dead_provider('task-1')

    [row] = result['attempts']
    assert row['attempt'] == str(attempt.resolve())
    # No finish was observed: the unit is abandoned and one continuation is owed.
    assert row['classification'] == 'RECOVER_CONTINUED'
    assert row['continuation'] == 'pending-next-dispatch'
    receipt = json.loads(Path(row['receipt_path']).read_text())
    assert receipt['status'] == 'ABANDONED_UNKNOWN' and receipt['quiescent'] is False
    assert receipt['registry_digest'] == hashlib.sha256(original_registry).hexdigest()
    assert receipt['direct_identity'] == {'pid': PID, 'os_start_identity': START}
    assert registry.read_bytes() == original_registry
    assert set(result['out_of_scope_entries']) == set(OUT_OF_SCOPE)
    # The explicit command never dispatches WORK.
    assert calls == []

    recovered = engine.recover_generated('task-1', paths=OUT_OF_SCOPE, expected_round=1,
        expected_revision=state.revision, provider_generated_confirmed=True)
    assert sorted(recovered['recovered_paths']) == sorted(OUT_OF_SCOPE)
    assert not any((canonical / name).exists() for name in OUT_OF_SCOPE)


def test_incident_dispatch_runs_exactly_one_recovery_continuation_with_caches_present(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed

    frozen = engine.run('task-1')

    assert frozen.phase == 'FROZEN' and frozen.conversation_id == 'sticky'
    assert _work_calls(calls) == [('WORK', 'sticky', (str(attempt.resolve()),))]
    assert 'RECOVERY CONTINUATION' in calls[0][2]
    # Partial work and generated caches stayed in the canonical workspace.
    assert (canonical / 'value.txt').read_text() == 'partial candidate'
    assert all((canonical / name).exists() for name in OUT_OF_SCOPE)
    # The caches never reach the published candidate.
    assert sorted(path.name for path in Path(frozen.candidate_path).iterdir()) == ['value.txt']
    assert frozen.candidate_digest == engine._candidate_digest(canonical)
    claim = json.loads((attempt / 'recovery-continuation.json').read_text())
    assert claim['dead_attempt'] == str(attempt.resolve()) and claim['round_number'] == 1
    assert json.loads(registry.with_name('execution-unit-abandonment.json').read_text())[
        'status'] == 'ABANDONED_UNKNOWN'
    diagnostics = json.loads((engine._task_dir('task-1') / 'task.json').read_text())['diagnostics']
    assert any('.codex-agy-teamwork' in item for item in diagnostics)


def test_recovery_continuation_reaches_real_native_dispatch_as_fresh_work(killed, monkeypatch):
    engine, state, canonical, attempt, registry, observer, calls = killed
    engine.agy_executor = engine._execute_agy
    monkeypatch.setattr('claude_agy_teamwork.engine.shutil.which', lambda _: '/bin/false')
    dispatched = []

    def provider(argv, **kwargs):
        dispatched.append((argv, kwargs['native_prior_streams'], kwargs['evidence_root']))
        raise RuntimeError('DISPATCHED')
    monkeypatch.setattr('claude_agy_teamwork.engine.run_agy_process', provider)
    with pytest.raises(RuntimeError, match='DISPATCHED'):
        engine.run('task-1')
    [(argv, prior, evidence_root)] = dispatched
    # A fresh WORK on the same conversation, never a stream continuation.
    assert prior == [] and '--conversation=sticky' in argv
    printed = next(arg for arg in argv if arg.startswith('--print='))
    assert printed.startswith('--print=/boost ') and 'RECOVERY CONTINUATION' in printed
    pending = json.loads((evidence_root / 'outcome.json').read_text())
    assert pending['recovery_of'] == [str(attempt.resolve())]


def test_reconciliation_is_replay_stable(killed):
    engine, *_ = killed
    first = engine.reconcile_dead_provider('task-1')
    receipt = Path(first['attempts'][0]['receipt_path'])
    before = receipt.read_bytes()
    second = engine.reconcile_dead_provider('task-1')
    assert [row['classification'] for row in second['attempts']] == ['RECOVER_CONTINUED']
    assert receipt.read_bytes() == before


def test_consumed_continuation_is_not_repeated(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    engine.reconcile_dead_provider('task-1')
    (attempt / 'recovery-continuation.json').write_text('{}')
    [row] = engine.reconcile_dead_provider('task-1')['attempts']
    assert row['classification'] == 'ABANDONED' and row['continuation'] == 'consumed'
    with pytest.raises(EngineExecutionError, match='already consumed'):
        engine.handoff.claim_recovery_continuation('task-1', (str(attempt.resolve()),), state)


def test_dead_recovery_continuation_is_abandoned_and_escalated_without_dispatch(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    engine.reconcile_dead_provider('task-1')
    (attempt / 'recovery-continuation.json').write_text('{}')
    # The single continuation itself lost its harness parent.
    second = engine._task_dir('task-1') / 'provider-evidence' / ('work-' + 'b' * 32)
    (second / 'execution-unit').mkdir(parents=True)
    value = json.loads(registry.read_text())
    value.update(unit_id='agy-second', direct_identity={'pid': PID + 1, 'os_start_identity': START},
                 owned_identities=[{'pid': PID + 1, 'os_start_identity': START, 'depth': 0}])
    (second / 'execution-unit/execution-unit-registry.json').write_text(json.dumps(value))
    outcome = json.loads((attempt / 'outcome.json').read_text())
    outcome['recovery_of'] = [str(attempt.resolve())]
    (second / 'outcome.json').write_text(json.dumps(outcome))

    rows = {row['attempt']: row for row in engine.reconcile_dead_provider('task-1')['attempts']}
    escalated = rows[str(second.resolve())]
    assert escalated['classification'] == 'ABANDONED' and 'escalate' in escalated
    with pytest.raises(EngineExecutionError, match='not retried automatically|Claude fallback|escalat'):
        engine.run('task-1')
    assert calls == []


def test_closed_unsettled_streamless_attempt_gets_one_continuation(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    # A failed recover-finish closed the unit but nothing was ever settled.
    value = json.loads(registry.read_text())
    value['state'] = 'CLOSED'
    registry.write_text(json.dumps(value))
    from claude_agy_teamwork.execution_unit import ExecutionUnitClosureReceipt
    import dataclasses
    fields = {field.name for field in dataclasses.fields(ExecutionUnitClosureReceipt)}
    receipt = {name: None for name in fields}
    receipt.update(quiescent=True, unit_id=value['unit_id'], quarantine_path=str(canonical.resolve()),
                   registry_path=str(registry.resolve()), direct_identity=value['direct_identity'])
    registry.with_name('execution-unit-closure.json').write_text(json.dumps(receipt))
    assert attempt.resolve() in engine.handoff.dead_streamless_attempts('task-1')
    pending, escalations = engine.handoff.recovery_continuation_plan('task-1', 1)
    assert pending == (attempt.resolve(),) and escalations == ()


def test_dead_attempt_with_current_finish_but_no_stream_takes_continuation(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    outcome = json.loads((attempt / 'outcome.json').read_text())
    outcome['conversation_id'] = 'sticky'
    outcome['finish_observation'] = {
        'step_index': 7, 'candidate_digest': engine._candidate_digest(canonical),
        'source_scope_digest': engine._source_scope_digest(canonical, ('value.txt',)),
    }
    (attempt / 'outcome.json').write_text(json.dumps(outcome))
    [row] = engine.reconcile_dead_provider('task-1')['attempts']
    assert row['classification'] == 'RECOVER_CONTINUED'
    assert 'never persisted as a stream' in row['reason']


def test_dead_attempt_with_current_finish_and_partial_stream_is_recover_finished(killed, monkeypatch):
    engine, state, canonical, attempt, registry, observer, calls = killed
    outcome = json.loads((attempt / 'outcome.json').read_text())
    outcome['conversation_id'] = 'sticky'
    outcome['finish_observation'] = {
        'step_index': 7, 'candidate_digest': engine._candidate_digest(canonical),
        'source_scope_digest': engine._source_scope_digest(canonical, ('value.txt',)),
    }
    (attempt / 'outcome.json').write_text(json.dumps(outcome))
    (attempt / 'agy.stdout.partial.ndjson').write_text('{"event": "init"}\n')
    settled = []
    monkeypatch.setattr(engine.recovery, '_recover_finish_locked',
                        lambda task_id, provider_evidence: settled.append(provider_evidence) or state)
    result = engine.reconcile_dead_provider('task-1')
    [row] = result['attempts']
    assert row['classification'] == 'RECOVER_FINISHED'
    assert settled == [attempt.resolve()]
    assert json.loads(registry.read_text())['state'] == 'CLOSED'
    assert json.loads(registry.with_name('execution-unit-closure.json').read_text())['quiescent'] is True
    assert not registry.with_name('execution-unit-abandonment.json').exists()


def test_dead_attempt_with_drifted_finish_observation_is_abandoned_with_continuation(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    outcome = json.loads((attempt / 'outcome.json').read_text())
    outcome['finish_observation'] = {'step_index': 7, 'candidate_digest': 'a' * 64,
                                     'source_scope_digest': 'b' * 64}
    (attempt / 'outcome.json').write_text(json.dumps(outcome))
    [row] = engine.reconcile_dead_provider('task-1')['attempts']
    assert row['classification'] == 'RECOVER_CONTINUED' and 'no longer binds' in row['reason']


def test_recover_finish_settles_from_partial_stream(tmp_path):
    from tests.test_review_recovery import engine_attempt
    engine, live, evidence, _ = engine_attempt(tmp_path)
    engine._assert_handoff_quiescent = lambda task, workspace: None
    (evidence / 'agy.stdout.ndjson').rename(evidence / 'agy.stdout.partial.ndjson')
    state = engine.recover_finish('task', provider_evidence=evidence)
    assert state.phase == 'FROZEN' and state.finish.internal_review_completed


@pytest.mark.parametrize('mode', ['owned', 'quarantine', 'failure'])
def test_live_or_unobservable_process_fails_closed_without_writes(killed, mode):
    engine, state, canonical, attempt, registry, observer, calls = killed
    _remove_out_of_scope(canonical)
    if mode == 'owned':
        observer.records = (ProcessRecord(ProcessIdentity(PID, START), 1, 1, '/tmp', os.geteuid(), 1.0),)
    elif mode == 'quarantine':
        observer.records = (ProcessRecord(ProcessIdentity(888888, 'detached'), 1, 1,
                                          str(canonical.resolve()), os.geteuid(), 1.0),)
    else:
        observer.failure = True
    original = registry.read_bytes()
    with pytest.raises(EngineExecutionError):
        engine.reconcile_dead_provider('task-1')
    with pytest.raises(EngineExecutionError):
        engine.run('task-1')
    assert registry.read_bytes() == original
    assert not registry.with_name('execution-unit-abandonment.json').exists()
    assert calls == []


def test_normally_closed_attempt_is_untouched_and_needs_no_observation(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    # Normal completion always writes CLOSED plus a quiescent closure receipt.
    value = json.loads(registry.read_text())
    value['state'] = 'CLOSED'
    registry.write_text(json.dumps(value))
    closure = registry.with_name('execution-unit-closure.json')
    closure.write_text('{"quiescent": true}')
    outcome = json.loads((attempt / 'outcome.json').read_text())
    outcome['settled'] = True
    (attempt / 'outcome.json').write_text(json.dumps(outcome))
    (attempt / 'agy.stdout.ndjson').write_text('{"event": "init"}\n')
    before = {path.name: path.read_bytes() for path in registry.parent.iterdir()}
    observer.failure = True  # Any process observation would now fail.
    result = engine.reconcile_dead_provider('task-1')
    assert [row['classification'] for row in result['attempts']] == ['CLOSED']
    assert {path.name: path.read_bytes() for path in registry.parent.iterdir()} == before


def test_reconcile_requires_idle_unpublished_producing(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    store = engine._store('task-1', 1)
    raw = json.loads(store.state_path.read_text())
    raw['active_operation'] = {'kind': 'WORK', 'status': 'RUNNING', 'attempt_id': 'live'}
    store.state_path.write_text(json.dumps(raw))
    with pytest.raises(EngineExecutionError, match='idle unpublished PRODUCING'):
        engine.reconcile_dead_provider('task-1')
    assert not registry.with_name('execution-unit-abandonment.json').exists()


def test_reconcile_cli_reports_json(killed, monkeypatch, capsys):
    from claude_agy_teamwork import cli
    engine, *_ = killed
    monkeypatch.setattr(cli, '_engine', lambda args: engine)
    assert cli.main(['reconcile-dead-provider', '--task-id', 'task-1']) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [row['classification'] for row in payload['attempts']] == ['RECOVER_CONTINUED']
    assert set(payload['out_of_scope_entries']) == set(OUT_OF_SCOPE)


def test_abandon_provider_succeeds_with_out_of_scope_entries(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    result = engine.abandon_provider('task-1', expected_round=1, expected_revision=state.revision,
        expected_conversation='sticky', abandoned_registry_path=str(registry),
        abandoned_registry_digest=hashlib.sha256(registry.read_bytes()).hexdigest(),
        abandoned_unit_id='agy-67746-4576424992', abandoned_pid=PID, abandoned_start_identity=START)
    assert Path(result.path).is_file()
    assert set(result.out_of_scope_entries) == set(OUT_OF_SCOPE)
    assert all((canonical / name).exists() for name in OUT_OF_SCOPE)


def test_publication_excludes_out_of_scope_entries_without_blocking(tmp_path):
    from claude_agy_teamwork.security import capture_candidate_identity
    source = tmp_path / 'live'
    clean = tmp_path / 'clean'
    for root in (source, clean):
        (root / 'src').mkdir(parents=True)
        (root / 'src/value.txt').write_text('scoped')
    (source / '.ruff_cache').mkdir()
    (source / '.ruff_cache/CACHEDIR.TAG').write_text('cache')
    (source / 'stray.txt').write_text('outside')
    engine = SimpleHarnessEngine(tmp_path)
    for warnings in ([], None):
        snapshot, digest = engine._publish_snapshot(source, tmp_path / 'snapshots', ('src',),
                                                    identity_root='candidate', warnings=warnings)
        assert sorted(path.name for path in snapshot.iterdir()) == ['src']
        assert digest == capture_candidate_identity(clean, 'candidate').digest
        assert warnings in ([], None)
    assert (source / '.ruff_cache/CACHEDIR.TAG').is_file() and (source / 'stray.txt').is_file()


def test_publication_still_rejects_special_entries(tmp_path):
    source = tmp_path / 'live'
    (source / 'src').mkdir(parents=True)
    (source / 'src/value.txt').write_text('scoped')
    os.mkfifo(source / 'pipe')
    with pytest.raises(EngineExecutionError, match='special entries'):
        SimpleHarnessEngine(tmp_path)._publish_snapshot(
            source, tmp_path / 'snapshots', ('src',), identity_root='candidate', warnings=[])


def test_work_prompt_states_absolute_pub_cache(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from types import SimpleNamespace
    from claude_agy_teamwork import engine as engine_module
    from claude_agy_teamwork.flutter_sdk import FlutterAccess
    from tests.test_agy_model_routing import _executor
    ok = SimpleNamespace(conversation_id='conv', finish=object(), finish_error=None,
                         quota_error=None, retry_safe=False)
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [ok])
    binding = {'root': str(tmp_path / 'sdk')}
    config = json.loads((tmp_path / 'task.json').read_text())
    config.update(task_id='flutter', flutter_sdk=binding)
    (tmp_path / 'task.json').write_text(json.dumps(config))
    monkeypatch.setattr(harness, '_ensure_controls_dir', lambda directory: Path(directory))
    monkeypatch.setattr(harness, '_status_unchecked', lambda _: None)
    monkeypatch.setattr(engine_module, 'trusted_host_executable', lambda *_: '/bin/agy')
    monkeypatch.setattr(engine_module, 'discover_flutter_sdk', lambda *_, **__: binding)

    @contextmanager
    def provision(*_, controls, **__):
        yield FlutterAccess('project', tmp_path / 'wrapper', tmp_path / 'runtime',
                            tmp_path / 'runtime/bin/cache', controls / 'flutter-pub-cache')
    monkeypatch.setattr(engine_module, 'provision_flutter_sdk', provision)
    harness._execute_agy('WORK', 'work', cwd, 'conv', lambda _: None)
    prompt = next(arg for arg in calls[0][0] if arg.startswith('--print='))
    expected = str((tmp_path / 'controls' / 'flutter-pub-cache').absolute())
    assert Path(expected).is_absolute()
    assert 'PUB_CACHE is task-owned at the absolute path ' + expected + '.' in prompt
    assert 'export exactly PUB_CACHE=' + expected + ';' in prompt
    assert 'never use a relative PUB_CACHE path' in prompt
    assert calls[0][1]['pub_cache_dir'] == Path(expected)


def test_explicit_root_abandonment_earns_no_automatic_continuation(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    engine.abandon_provider('task-1', expected_round=1, expected_revision=state.revision,
        expected_conversation='sticky', abandoned_registry_path=str(registry),
        abandoned_registry_digest=hashlib.sha256(registry.read_bytes()).hexdigest(),
        abandoned_unit_id='agy-67746-4576424992', abandoned_pid=PID, abandoned_start_identity=START)
    assert engine.handoff.recovery_continuation_plan('task-1', 1) == ((), ())
    frozen = engine.run('task-1')
    assert frozen.phase == 'FROZEN'
    assert _work_calls(calls) == [('WORK', 'sticky', ())]
    assert 'RECOVERY CONTINUATION' not in calls[0][2]
    assert not (attempt / 'recovery-continuation.json').exists()
