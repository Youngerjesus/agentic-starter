from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.round_state import FindingDecision, RoundStateError, RoundStateStore
from tests.test_prepare_repair import _repair_ready
from tests.review_fixtures import claude_findings, claude_pass


@pytest.fixture(autouse=True)
def _skip_provider_scan_for_checkpoint_state_tests(monkeypatch):
    # Provider liveness is covered by test_handoff_quiescence; these tests
    # exercise checkpoint state transitions with a settled fake provider.
    monkeypatch.setattr(SimpleHarnessEngine, '_assert_handoff_quiescent',
        lambda self, task_id, workspace: None)


def migrate(engine, state):
    (engine._task_dir("task") / "provider-evidence").mkdir(exist_ok=True)
    migrated = engine.migrate_checkpoint('task', expected_round=state.round_number,
        expected_revision=state.revision, live_workspace_digest=engine._candidate_digest(
            Path(engine._config('task')['canonical_workspace_path'])))
    if migrated.phase == 'REPAIR_REQUIRED':
        classify_value_failures(engine, migrated)
    return migrated


def classify_value_failures(engine, state):
    # The checkpoint fixtures explicitly admit first/second value corrections.
    # Associate only fresh CRO observations; carried obligations alone are not
    # evidence of another failed repair attempt.
    store = engine._store('task', state.round_number)
    review_payload = store._read_bound_evidence(state.claude_review_ref)
    observations = [row['finding_id'] for row in review_payload['findings']
        if row.get('status') != 'RESOLVED']
    decisions = list(store._read_bound_evidence(state.finding_decision_ref)['decisions'])
    if state.audit_decision_ref is not None:
        config = engine._config('task')
        observations.extend(row['finding_id'] for row in store.audit_findings(
            task_id='task', canonical_workspace_path=config['canonical_workspace_path'],
            workspace_identity=config['workspace_identity'], scope_digest=state.scope_digest))
        decisions.extend(store._read_bound_evidence(state.audit_decision_ref)['decisions'])
    duplicate_targets = {row['finding_id']: row['duplicate_of'] for row in decisions
        if row['disposition'] == 'DUPLICATE'}
    conditions = {'F-1': 'first-value-correction', 'F-2': 'second-value-correction',
        'AUDIT-3': 'audit-accepted-condition'}
    grouped = {}
    for finding_id in observations:
        target = duplicate_targets.get(finding_id, finding_id)
        if target in state.open_blocking_findings:
            grouped.setdefault(conditions[target], []).append(finding_id)
    failures = [dict(condition_id=condition, finding_ids=ids,
        rationale='TO confirms these current observations fail the same agreed fixture condition')
        for condition, ids in grouped.items()]
    return engine.record_loop('task', expected_round=state.round_number,
        expected_revision=state.revision, candidate_digest=state.candidate_digest,
        failures=failures, progress={'judgment':'UNKNOWN',
            'rationale':'These checkpoint fixtures do not execute comparable failure reproductions',
            'critical_regression':False, 'comparison':None})


def review(engine, state, *, full=True, confirmed=()):
    payload = claude_pass(candidate_digest=state.candidate_digest)
    payload['current_confirmation'] = {
        'round_number': state.round_number,
        'requirements_digest': state.latest_basis['requirements_digest'],
        'check_ids': [x['check_id'] for x in state.current_checks],
        'confirmed_case_ids': list(confirmed),
        'full_requirements_review': full,
    }
    return engine.import_review('task', review=payload)


def check(engine, cases=()):
    return engine.check('task', argv=[sys.executable, '-c', 'assert 2 + 2 == 4'], case_ids=list(cases))


def test_migrate_idle_first_producing_round_without_candidate_or_baseline(tmp_path):
    from claude_agy_teamwork.engine import SimpleHarnessEngine, AgyExecutionResult
    from tests.test_simple_engine import _finish
    host = tmp_path / 'host'
    host.mkdir()
    def project(_host, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('base')
        return destination
    def failed_work(kind, prompt, cwd, conversation, observe):
        observe('agy-one')
        raise RuntimeError('WORK failed before candidate')
    engine = SimpleHarnessEngine(host, projector=project, agy_executor=failed_work)
    engine.init_task('task', goal='accepted goal', scopes=('value.txt',))
    with pytest.raises(RuntimeError, match='WORK failed'):
        engine.run('task')
    idle = engine.status('task')
    assert idle.round_number == 1 and idle.revision == 2
    assert idle.phase == 'PRODUCING' and idle.candidate_digest is None
    assert idle.predecessor_digest is None and idle.active_operation is None
    migrated = migrate(engine, idle)
    assert migrated.latest_basis['confirmed_candidate'] is None
    assert migrated.latest_basis['repair_input'] == []
    assert migrated.latest_basis['reviewed_digests'] == []
    assert not (engine._store('task', 1).round_dir / 'basis').exists()
    assert migrate(engine, idle) == migrated
    def finished_work(kind, prompt, cwd, conversation, observe):
        assert conversation == 'agy-one'
        observe(conversation)
        (cwd / 'value.txt').write_text('candidate')
        return AgyExecutionResult(_finish(), conversation)
    engine.agy_executor = finished_work
    assert engine.run('task').phase == 'FROZEN'


@pytest.mark.parametrize('mutation', ['pointer', 'requirements', 'basis', 'candidate'])
def test_stale_current_basis_fails_closed(tmp_path, mutation):
    engine, config, first, calls = _repair_ready(tmp_path)
    state = migrate(engine, first)
    if mutation in {'pointer', 'requirements'}:
        path = engine._task_dir('task') / 'task.json'
        data = json.loads(path.read_text())
        data['current_round' if mutation == 'pointer' else 'goal'] = 900 if mutation == 'pointer' else 'changed goal'
    else:
        path = engine._store('task', 1).state_path
        data = json.loads(path.read_text())
        if mutation == 'basis':
            data['latest_basis']['requirements_digest'] = 'f' * 64
        else:
            data['latest_basis']['confirmed_candidate']['digest'] = 'f' * 64
    path.write_text(json.dumps(data))
    with pytest.raises((EngineExecutionError, RoundStateError)):
        engine.run('task')
    assert calls == ['WORK']


def test_current_pointer_ignores_unpublished_higher_round(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path)
    migrate(engine, first)
    source = engine._store('task', 1).round_dir
    shutil.copytree(source, engine._store('task', 99).round_dir)
    assert engine.status('task').round_number == 1


@pytest.mark.parametrize('active', ['operation', 'provider', 'ambiguous'])
def test_migration_rejects_active_or_ambiguous_without_writes(tmp_path, monkeypatch, active):
    engine, _, first, _ = _repair_ready(tmp_path)
    if active == 'operation':
        path = engine._store('task', 1).state_path
        data = json.loads(path.read_text())
        data['active_operation'] = {'kind': 'WORK', 'status': 'RUNNING', 'attempt_id': 'unknown'}
        path.write_text(json.dumps(data))
    else:
        def reject(*args):
            raise EngineExecutionError('active or ambiguous provider')
        monkeypatch.setattr(engine, '_assert_handoff_quiescent', reject)
    before = (engine._task_dir('task') / 'task.json').read_bytes()
    with pytest.raises((EngineExecutionError, RoundStateError)):
        migrate(engine, first)
    assert (engine._task_dir('task') / 'task.json').read_bytes() == before
    assert engine._store('task', 1).load().latest_basis is None


def test_migration_crash_before_pointer_replays_without_prior_evidence_invention(tmp_path, monkeypatch):
    engine, _, first, calls = _repair_ready(tmp_path)
    original = engine._atomic_json
    def crash(path, value):
        if path.name == 'task.json' and 'current_round' in value:
            raise OSError('crash before pointer')
        return original(path, value)
    monkeypatch.setattr(engine, '_atomic_json', crash)
    with pytest.raises(OSError, match='crash'):
        migrate(engine, first)
    assert 'current_round' not in engine._config('task')
    with pytest.raises(EngineExecutionError, match='staged'):
        engine.run('task')
    monkeypatch.setattr(engine, '_atomic_json', original)
    state = migrate(engine, first)
    assert state.current_checks == () and state.revision == first.revision
    assert migrate(engine, first) == state and calls == ['WORK']


def test_prepare_repair_and_handoff_work_without_old_rounds(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path)
    migrate(engine, first)
    state = engine.prepare_repair('task', predecessor_digest=first.candidate_digest)
    engine._make_owner_writable(engine._store('task', 1).round_dir)
    shutil.rmtree(engine._store('task', 1).round_dir)
    assert engine.prepare_repair('task', predecessor_digest=first.candidate_digest) == state
    state = engine.prepare_handoff('task', expected_round=state.round_number,
        expected_revision=state.revision, expected_conversation=state.conversation_id,
        predecessor_digest=state.predecessor_digest,
        live_workspace_digest=engine._candidate_digest(Path(engine._config('task')['canonical_workspace_path'])))
    from claude_agy_teamwork.engine import AgyExecutionResult
    from tests.test_simple_engine import _finish
    def successor(kind, prompt, cwd, conversation, observe):
        assert conversation is None
        observe('new-conversation')
        (cwd / 'value.txt').write_text('repaired')
        return AgyExecutionResult(_finish(), 'new-conversation')
    engine.agy_executor = successor
    assert engine.run('task').conversation_id == 'new-conversation'


def test_cro_context_is_blind_to_implementer_claims(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path)
    migrate(engine, first)
    state = engine.run('task')
    packet = engine.review_context('task')
    assert packet['candidate_digest'] == state.candidate_digest
    assert packet['open_issues'][0]['cases'][0]['case_id'] == 'F-1'
    assert not {'finish', 'work_summary', 'tests_run', 'repair_evidence', 'internal_review_completed', 'history'} & packet.keys()


def test_repeat_finding_adds_case_without_dropping_prior_case(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path)
    migrate(engine, first)
    state = engine.run('task')
    finding = {'finding_id': 'F-1', 'status': 'REOPENED', 'severity': 'major',
        'description': 'Same cause, another input', 'evidence_refs': ['value.txt'],
        'cases': [{'case_id': 'F-1-extra', 'cause': 'same cause', 'setup_input': 'new input',
                   'expected_result': 'correct output', 'closure_criterion': 'new regression passes'}]}
    engine.import_review('task', review=claude_findings(finding, candidate_digest=state.candidate_digest))
    state = engine.decide('task', decisions=(FindingDecision('F-1', 'CARRY', True),))
    assert {x.case_id for x in state.repair_obligations[0].cases} == {'F-1', 'F-1-extra'}


def test_legacy_checkpoint_rejects_identity_policy_reinterpretation(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path)
    migrate(engine, first)
    engine.run('task')
    path = engine._task_dir('task') / 'task.json'
    config = json.loads(path.read_text())
    assert 'candidate_identity_algorithm' not in config
    config['candidate_identity_algorithm'] = 'claude-agy-candidate-v2-pyc'
    path.write_text(json.dumps(config))
    with pytest.raises(RoundStateError, match='basis|drift'):
        engine.status('task')


def test_missing_write_boundary_fails_before_check_reservation(tmp_path, monkeypatch):
    import claude_agy_teamwork.current_checkpoint as checkpoint
    engine, _, first, _ = _repair_ready(tmp_path)
    migrate(engine, first)
    engine.run('task')
    before = engine.status('task')
    monkeypatch.setattr(checkpoint, '_require_write_boundary',
        lambda *args: (_ for _ in ()).throw(RoundStateError('boundary unavailable')))
    with pytest.raises(RoundStateError, match='boundary unavailable'):
        check(engine)
    assert engine.status('task') == before


def test_migration_retries_after_failed_basis_copy(tmp_path, monkeypatch):
    engine, _, first, _ = _repair_ready(tmp_path)
    from claude_agy_teamwork import engine as module
    original = module._copy_snapshot_file
    def fail(*args):
        raise OSError('interrupted copy')
    monkeypatch.setattr(module, '_copy_snapshot_file', fail)
    with pytest.raises(OSError, match='interrupted copy'):
        migrate(engine, first)
    assert 'current_round' not in engine._config('task')
    monkeypatch.setattr(module, '_copy_snapshot_file', original)
    assert migrate(engine, first).latest_basis is not None


def test_current_checkpoint_same_candidate_submits_without_replaying_history(tmp_path):
    engine, _, first, calls = _repair_ready(tmp_path)
    migrate(engine, first)
    original = engine.agy_executor
    from claude_agy_teamwork.engine import AgyExecutionResult
    from tests.test_simple_engine import _finish

    def no_progress(kind, prompt, cwd, conversation, observe):
        observe(conversation)
        return AgyExecutionResult(_finish(), conversation)

    engine.agy_executor = no_progress
    frozen = engine.run('task')
    assert frozen.phase == 'FROZEN' and frozen.active_operation is None
    assert frozen.candidate_digest == first.candidate_digest
    assert frozen.claude_review_ref is None
    assert calls == ['WORK']
    assert engine._config('task')['diagnostics']


def test_current_checkpoint_retries_failed_finalize_only_within_limit(tmp_path):
    from claude_agy_teamwork.engine import SimpleHarnessEngine, AgyExecutionResult
    from tests.test_simple_engine import _finish, _seed_frozen_round
    host = tmp_path / 'host'
    host.mkdir()
    def project(_host, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('base')
        return destination
    attempts = []
    def finalize(kind, prompt, cwd, conversation, observe):
        attempts.append(kind)
        observe(conversation)
        if len(attempts) == 1:
            raise RuntimeError('transient finalize failure')
        return AgyExecutionResult(_finish(), conversation)
    engine = SimpleHarnessEngine(host, projector=project, agy_executor=finalize)
    engine.init_task('task', goal='accepted goal', scopes=('value.txt',))
    frozen = _seed_frozen_round(engine, 'task')
    migrate(engine, frozen)
    with pytest.raises(RuntimeError, match='transient'):
        engine.run('task')
    assert engine.status('task').active_operation.kind == 'FINALIZE_ONLY'
    assert engine.run('task').finish is not None
    assert attempts == ['FINALIZE', 'FINALIZE']


def test_migration_accepts_legacy_conversation_change_without_new_marker(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path, handoff=True)
    second = engine.run('task', new_conversation=True)
    engine.import_review('task', review=claude_findings({
        'finding_id': 'F-2', 'status': 'NEW', 'severity': 'major',
        'description': 'Second repair', 'evidence_refs': ['value.txt'],
    }, candidate_digest=second.candidate_digest))
    ready = engine.decide('task', decisions=(
        FindingDecision('F-1', 'CARRY', True),
        FindingDecision('F-2', 'UPHOLD', True, rationale='Still broken', closure_criterion='Repair it'),
    ))
    path = engine._store('task', 2).state_path
    data = json.loads(path.read_text())
    data['handoff_from_conversation_id'] = None  # legacy state did not store this marker
    path.write_text(json.dumps(data))
    assert migrate(engine, engine.status('task')).latest_basis is not None


def test_conflicting_case_identity_across_groups_is_rejected(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path)
    migrate(engine, first)
    state = engine.run('task')
    finding = {'finding_id': 'F-2', 'status': 'NEW', 'severity': 'major',
        'description': 'Another cause', 'evidence_refs': ['value.txt'],
        'cases': [{'case_id': 'F-1', 'cause': 'different', 'setup_input': 'other',
                   'expected_result': 'different result', 'closure_criterion': 'other check'}]}
    engine.import_review('task', review=claude_findings(finding, candidate_digest=state.candidate_digest))
    with pytest.raises(RoundStateError, match='case identity'):
        engine.decide('task', decisions=(FindingDecision('F-1', 'CARRY', True),
            FindingDecision('F-2', 'UPHOLD', True, rationale='New issue', closure_criterion='Fix it')))


@pytest.mark.parametrize('kind,status', [
    ('WORK', 'FAILED'), ('WORK', 'RUNNING'),
])
def test_checkpoint_run_rejects_live_or_unknown_operation(tmp_path, kind, status):
    engine, _, first, calls = _repair_ready(tmp_path)
    migrated = migrate(engine, first)
    path = engine._store('task', migrated.round_number).state_path
    data = json.loads(path.read_text())
    data['active_operation'] = {'kind': kind, 'status': status, 'attempt_id': 'unknown'}
    path.write_text(json.dumps(data))
    with pytest.raises(EngineExecutionError, match='active|unknown'):
        engine.run('task')
    assert calls == ['WORK']


@pytest.mark.parametrize('fault', ['copy', 'readonly'])
def test_basis_capture_warning_preserves_confirmed_source_until_to_decision(tmp_path, monkeypatch, fault):
    from claude_agy_teamwork import engine as module
    engine, config, settled, calls = _repair_ready(tmp_path)
    source = Path(settled.candidate_path)
    original_source = (source / 'value.txt').read_bytes()
    if fault == 'copy':
        original = module._copy_snapshot_file
        def wrong_copy(source_path, destination):
            result = original(source_path, destination)
            Path(destination).chmod(0o600)
            Path(destination).write_text('different copied candidate')
            return result
        monkeypatch.setattr(module, '_copy_snapshot_file', wrong_copy)
    else:
        original = module.require_tree_read_only
        monkeypatch.setattr(module, 'require_tree_read_only',
            lambda *_: (_ for _ in ()).throw(module.SecurityError('readonly unavailable')))
    held = engine.migrate_checkpoint('task', expected_round=settled.round_number,
        expected_revision=settled.revision,
        live_workspace_digest=engine._candidate_digest(Path(config['canonical_workspace_path'])))
    assert held == settled
    warning = engine._config('task')['safety_warning']
    assert warning['candidate_path'] == str(source)
    assert warning['candidate_digest'] == settled.candidate_digest
    assert warning['finish']
    before_config = engine._config('task')
    repeated = engine.migrate_checkpoint('task', expected_round=settled.round_number,
        expected_revision=settled.revision,
        live_workspace_digest=engine._candidate_digest(Path(config['canonical_workspace_path'])))
    assert repeated == held
    assert engine._config('task') == before_config
    assert calls == ['WORK']
    assert (source / 'value.txt').read_bytes() == original_source
    engine.resolve_safety_warning('task', decision='continue', reason='confirmed unchanged reviewed source; copy issue resolved')
    monkeypatch.setattr(module, '_copy_snapshot_file' if fault == 'copy' else 'require_tree_read_only', original)
    migrated = migrate(engine, settled)
    basis = migrated.latest_basis['confirmed_candidate']
    assert engine._candidate_digest(Path(basis['path'])) == basis['digest'] == settled.candidate_digest
    assert calls == ['WORK']
