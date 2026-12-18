from pathlib import Path
import subprocess

import pytest

from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.security import capture_candidate_identity

REQUIREMENT = 'requirements/feature/requirements.md'


def ignored_repo(tmp_path):
    repo = tmp_path / 'repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    (repo / '.gitignore').write_text('requirements/\n')
    requirement = repo / REQUIREMENT
    requirement.parent.mkdir(parents=True)
    requirement.write_text('# Accepted requirement\nPreserve the complete source.\n')
    (requirement.parent / 'private-data.json').write_text('do not project')
    return repo, requirement


@pytest.mark.parametrize('interrupted', [False, True])
def test_explicit_ignored_requirement_is_projected_and_bound_on_init_and_retry(tmp_path, interrupted):
    repo, requirement = ignored_repo(tmp_path)
    engine = SimpleHarnessEngine(repo)
    if interrupted:
        task_dir = engine._task_dir('ignored-source')
        workspace = task_dir / 'workspace'
        workspace.mkdir(parents=True)
        # Exact state left by old init after projection but before READY.
        (workspace / 'requirements').mkdir()
        (workspace / 'requirements' / 'existing.md').write_text('preserve partial projection')
        config = {
            'schema_version': 'claude-agy-task-v2', 'task_id': 'ignored-source',
            'goal': 'test', 'scopes': ['requirements'],
            'canonical_workspace_path': str(workspace),
            'workspace_identity': 'task://ignored-source/workspace',
            'workspace_status': 'INITIALIZING', 'initial_workspace_digest': None,
            'conversation_id': None, 'requirements_path': REQUIREMENT,
        }
        engine._atomic_json(task_dir / 'task.json', config)
    config = engine.init_task('ignored-source', goal='test', scopes=('requirements',), requirements_path=REQUIREMENT)
    workspace = Path(config['canonical_workspace_path'])
    assert (workspace / REQUIREMENT).read_bytes() == requirement.read_bytes()
    assert not (workspace / 'requirements/feature/private-data.json').exists()
    assert config['workspace_status'] == 'READY'
    assert capture_candidate_identity(workspace, config['workspace_identity']).digest == config['initial_workspace_digest']
    if interrupted:
        assert (workspace / 'requirements/existing.md').read_text() == 'preserve partial projection'
    initial = config['initial_workspace_digest']
    (workspace / REQUIREMENT).write_text('changed source')
    assert capture_candidate_identity(workspace, config['workspace_identity']).digest != initial


@pytest.mark.parametrize('link_parent', [False, True])
def test_ignored_authoritative_source_rejects_symlink_components(tmp_path, link_parent):
    repo, requirement = ignored_repo(tmp_path)
    target = repo / 'real-source.md'
    target.write_text('source')
    if link_parent:
        requirement.unlink()
        (requirement.parent / 'private-data.json').unlink()
        requirement.parent.rmdir()
        directory = repo / 'real-directory'
        directory.mkdir()
        (directory / 'requirements.md').write_text('source')
        requirement.parent.symlink_to(directory, target_is_directory=True)
    else:
        requirement.unlink()
        requirement.symlink_to(target)
    with pytest.raises(EngineExecutionError, match='symlink'):
        SimpleHarnessEngine(repo).init_task('unsafe-source', goal='test', scopes=('requirements',), requirements_path=REQUIREMENT)


def test_ignored_sources_stay_excluded_without_explicit_requirements_path(tmp_path):
    repo, _ = ignored_repo(tmp_path)
    config = SimpleHarnessEngine(repo).init_task('ordinary-source', goal='test', scopes=('requirements',))
    assert not (Path(config['canonical_workspace_path']) / 'requirements').exists()


def test_ready_reinit_does_not_overwrite_candidate_requirement(tmp_path):
    repo, requirement = ignored_repo(tmp_path)
    engine = SimpleHarnessEngine(repo)
    kwargs = dict(goal='test', scopes=('requirements',), requirements_path=REQUIREMENT)
    config = engine.init_task('ready-source', **kwargs)
    candidate = Path(config['canonical_workspace_path']) / REQUIREMENT
    candidate.write_text('candidate edit')
    requirement.write_text('host edit')
    engine.init_task('ready-source', **kwargs)
    assert candidate.read_text() == 'candidate edit'


def test_retry_after_interrupted_source_copy_never_publishes_partial_requirement(tmp_path, monkeypatch):
    repo, requirement = ignored_repo(tmp_path)
    engine = SimpleHarnessEngine(repo)
    # Exact retry boundary: canonical workspace published but not READY.
    config_path = engine._task_dir('copy-retry') / 'task.json'
    workspace = config_path.parent / 'workspace'
    workspace.mkdir(parents=True)
    engine._atomic_json(config_path, {
        'schema_version': 'claude-agy-task-v2', 'task_id': 'copy-retry',
        'goal': 'test', 'scopes': ['requirements'],
        'canonical_workspace_path': str(workspace),
        'workspace_identity': 'task://copy-retry/workspace',
        'workspace_status': 'INITIALIZING', 'initial_workspace_digest': None,
        'conversation_id': None, 'requirements_path': REQUIREMENT,
    })
    import claude_agy_teamwork.engine as engine_module
    copy = engine_module.shutil.copy2
    def partial_copy(source, destination):
        Path(destination).write_text('Partial')
        raise OSError('interrupted copy')
    monkeypatch.setattr(engine_module.shutil, 'copy2', partial_copy)
    with pytest.raises(OSError, match='interrupted copy'):
        engine.init_task('copy-retry', goal='test', scopes=('requirements',), requirements_path=REQUIREMENT)
    monkeypatch.setattr(engine_module.shutil, 'copy2', copy)
    config = engine.init_task('copy-retry', goal='test', scopes=('requirements',), requirements_path=REQUIREMENT)
    assert config['workspace_status'] == 'READY'
    assert (workspace / REQUIREMENT).read_bytes() == requirement.read_bytes()
    assert list((workspace / REQUIREMENT).parent.iterdir()) == [workspace / REQUIREMENT]

@pytest.mark.parametrize('name', ['User Intent.md', 'root-dispatch.md'])
def test_ignored_optional_companion_is_selected_without_private_siblings(tmp_path, name):
    repo, requirement = ignored_repo(tmp_path)
    companion = requirement.parent / name
    companion.write_text('preserve objectives and boundaries')
    engine = SimpleHarnessEngine(repo)
    config = engine.init_task('companions', goal='test', scopes=('requirements',), requirements_path=REQUIREMENT)
    candidate = Path(config['canonical_workspace_path'])
    assert (candidate / companion.relative_to(repo)).read_bytes() == companion.read_bytes()
    assert not (candidate / 'requirements/feature/private-data.json').exists()


def test_explicit_companion_missing_fails_before_projection(tmp_path):
    repo, _ = ignored_repo(tmp_path)
    with pytest.raises(EngineExecutionError, match='regular file'):
        SimpleHarnessEngine(repo).init_task('missing', goal='test', scopes=('requirements',),
            requirements_path=REQUIREMENT, user_intent_path='requirements/other/intent.md')
    assert not (repo / '.runtime/claude-agy-teamwork/missing/workspace').exists()


def test_ready_reinit_refreshes_new_companion_only_at_quiescent_boundary(tmp_path, monkeypatch):
    repo, requirement = ignored_repo(tmp_path)
    engine = SimpleHarnessEngine(repo)
    kwargs = dict(goal='test', scopes=('requirements',), requirements_path=REQUIREMENT)
    config = engine.init_task('refresh', **kwargs)
    companion = requirement.parent / 'User Intent.md'
    companion.write_text('newly supplied intent')
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *a: (_ for _ in ()).throw(EngineExecutionError('live')))
    with pytest.raises(EngineExecutionError, match='live'):
        engine.init_task('refresh', **kwargs)
    assert not (Path(config['canonical_workspace_path']) / companion.relative_to(repo)).exists()
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *a: None)
    refreshed = engine.init_task('refresh', **kwargs)
    assert (Path(refreshed['canonical_workspace_path']) / companion.relative_to(repo)).read_bytes() == companion.read_bytes()


def test_explicit_alternate_companions_project_exact_scoped_files(tmp_path):
    repo, _ = ignored_repo(tmp_path)
    alternate = repo / 'requirements/other/intent.md'
    alternate.parent.mkdir()
    alternate.write_text('explicit alternate intent')
    config = SimpleHarnessEngine(repo).init_task('alternate', goal='test', scopes=('requirements',),
        requirements_path=REQUIREMENT, user_intent_path='requirements/other/intent.md')
    assert (Path(config['canonical_workspace_path']) / 'requirements/other/intent.md').read_bytes() == alternate.read_bytes()


@pytest.mark.parametrize('path', ['../intent.md', '/tmp/intent.md', 'outside/intent.md'])
def test_companions_cannot_expand_paths_or_scope(tmp_path, path):
    repo, _ = ignored_repo(tmp_path)
    with pytest.raises(EngineExecutionError, match='contained|scope'):
        SimpleHarnessEngine(repo).init_task('unsafe', goal='test', scopes=('requirements',),
            requirements_path=REQUIREMENT, user_intent_path=path)


def test_refresh_preserves_original_finish_and_requires_fresh_review(tmp_path, monkeypatch):
    from claude_agy_teamwork.round_state import FinishResult
    repo, requirement = ignored_repo(tmp_path)
    engine = SimpleHarnessEngine(repo)
    config = engine.init_task('settled', goal='test', scopes=('requirements',), requirements_path=REQUIREMENT)
    store = engine._store('settled', 1)
    import hashlib, json
    store.create(conversation_id='original', scope_digest=hashlib.sha256(json.dumps(['requirements'], separators=(',', ':')).encode()).hexdigest(), predecessor_digest=None)
    finish = FinishResult('original report', ('old tests',), (), True, ())
    original = store.freeze_and_record_finish(candidate_digest='b'*64, candidate_path='/old/snapshot', conversation_id='original', finish=finish)
    companion = requirement.parent / 'User Intent.md'
    companion.write_text('new source')
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *a: None)
    refreshed = engine.refresh_task_sources('settled')
    assert refreshed['task_sources_refreshed'] is True
    assert store.load() == original
    assert store.load().finish == finish
    packet = engine.review_context('settled')
    assert packet['source_refresh_review'] is True
    assert packet['candidate_path'] == refreshed['canonical_workspace_path']
    assert packet['task_source_paths'] == refreshed['task_source_paths']
    assert packet['current_checks'] == []
    assert store.load() == original

@pytest.mark.parametrize('phase', ['PRODUCING', 'FROZEN', 'REVIEWED'])
def test_latest_refresh_review_packet_then_recovery_preserves_original_completion(tmp_path, monkeypatch, phase):
    from tests.test_review_recovery import engine_attempt, current_review
    from tests.review_fixtures import claude_pass
    engine, live, evidence, _ = engine_attempt(tmp_path)
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *args: None)
    config = engine._config('task') | {'current_round': 1, 'conversation_id': 'conversation-1'}
    engine._atomic_json(engine._task_dir('task') / 'task.json', config)
    store = engine._store('task', 1)
    state = store.load()
    store.install_latest_basis(state, engine._make_latest_basis(config, state, round_number=1))
    if phase != 'PRODUCING':
        engine.recover_finish('task', provider_evidence=evidence,
            **(dict(root_recovery_exception=True, current_candidate_review=current_review(engine, live))
                if phase == 'REVIEWED' else {}))
    original_state = store.load()
    old_basis = original_state.latest_basis
    original_completion = (evidence / 'outcome.json').read_bytes()
    original_stream = (evidence / 'agy.stdout.ndjson').read_bytes()
    (engine.workspace / 'src/User Intent.md').write_text('Preserve accepted value behavior')
    engine.refresh_task_sources('task', user_intent_path='src/User Intent.md')
    assert store.load() == original_state
    packet = engine.review_context('task')
    assert packet['source_refresh_review'] is True
    assert packet['candidate_digest'] == engine._candidate_digest(live)
    assert packet['requirements_digest'] != old_basis['requirements_digest']
    assert packet['task_source_paths'] == ['src/User Intent.md']
    assert packet['current_checks'] == []
    assert store.load().latest_basis == old_basis
    assert (evidence / 'outcome.json').read_bytes() == original_completion
    # Synthetic independent review response bound directly to the supplied packet;
    # this verifies transport/state, not actual model inspection or compliance.
    review = claude_pass(candidate_digest=packet['candidate_digest'])
    review['current_confirmation'] = {
        'round_number': packet['round_number'], 'requirements_digest': packet['requirements_digest'],
        'check_ids': [], 'confirmed_case_ids': [], 'full_requirements_review': True}
    recovered = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review)
    assert recovered.phase == 'REVIEWED'
    assert recovered.latest_basis['requirements_digest'] == packet['requirements_digest']
    assert recovered.latest_basis['task_source_paths'] == packet['task_source_paths']
    if original_state.finish is not None:
        assert recovered.finish == original_state.finish
    assert not engine._config('task').get('task_sources_refreshed')
    assert engine.status('task') == recovered
    assert (evidence / 'outcome.json').read_bytes() == original_completion
    assert (evidence / 'agy.stdout.ndjson').read_bytes() == original_stream


@pytest.mark.parametrize('mutation', ['goal', 'scopes', 'round', 'conversation', 'symlink', 'escape', 'live', 'active', 'workspace'])
def test_pending_latest_source_review_retains_identity_scope_source_and_quiescence_guards(tmp_path, monkeypatch, mutation):
    from tests.test_review_recovery import engine_attempt
    from claude_agy_teamwork.round_state import RoundStateError
    engine, live, evidence, _ = engine_attempt(tmp_path)
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *args: None)
    config = engine._config('task') | {'current_round': 1, 'conversation_id': 'conversation-1'}
    engine._atomic_json(engine._task_dir('task') / 'task.json', config)
    store = engine._store('task', 1); state = store.load()
    store.install_latest_basis(state, engine._make_latest_basis(config, state, round_number=1))
    if mutation == 'active':
        engine.recover_finish('task', provider_evidence=evidence)
    (engine.workspace / 'src/User Intent.md').write_text('preserve source')
    engine.refresh_task_sources('task', user_intent_path='src/User Intent.md')
    before = store.load()
    config = engine._config('task')
    if mutation == 'goal':
        config['goal'] = 'unapproved replacement'
    elif mutation == 'scopes':
        config['scopes'] = ['src', 'outside']
    elif mutation == 'round':
        config['current_round'] = True
    elif mutation == 'conversation':
        config['conversation_id'] = 'other-conversation'
    elif mutation == 'symlink':
        selected = live / 'src/User Intent.md'
        selected.unlink(); selected.symlink_to(engine.workspace / 'src/User Intent.md')
    elif mutation == 'escape':
        config['task_source_paths'] = ['../outside.md']
    elif mutation == 'workspace':
        config['canonical_workspace_path'] = str(engine.workspace)
    elif mutation == 'active':
        store.reserve_check('pending-check')
        before = store.load()
    elif mutation == 'live':
        monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *args: (_ for _ in ()).throw(EngineExecutionError('live')))
    engine._atomic_json(engine._task_dir('task') / 'task.json', config)
    with pytest.raises((EngineExecutionError, RoundStateError)):
        engine.review_context('task')
    (engine.workspace / 'src/root-dispatch.md').write_text('second selected input')
    with pytest.raises((EngineExecutionError, RoundStateError)):
        engine.refresh_task_sources('task', root_dispatch_path='src/root-dispatch.md')
    assert not (live / 'src/root-dispatch.md').exists()
    assert store.load() == before


def test_sequential_latest_frozen_sources_refresh_before_one_full_review(tmp_path, monkeypatch):
    from tests.test_review_recovery import engine_attempt
    from tests.review_fixtures import claude_pass
    engine, live, evidence, _ = engine_attempt(tmp_path)
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *args: None)
    config = engine._config('task') | {'current_round': 1, 'conversation_id': 'conversation-1'}
    engine._atomic_json(engine._task_dir('task') / 'task.json', config)
    store = engine._store('task', 1); state = store.load()
    store.install_latest_basis(state, engine._make_latest_basis(config, state, round_number=1))
    engine.recover_finish('task', provider_evidence=evidence)
    original = store.load()
    completion_bytes = (evidence / 'outcome.json').read_bytes()
    stream_bytes = (evidence / 'agy.stdout.ndjson').read_bytes()
    paths = ['src/User Intent.md', 'src/root-dispatch.md']
    (engine.workspace / paths[0]).write_text('Preserve accepted behavior')
    engine.refresh_task_sources('task', user_intent_path=paths[0])
    assert store.load() == original
    (engine.workspace / paths[1]).write_text('Dispatch complete accepted sources')
    config = engine.refresh_task_sources('task', root_dispatch_path=paths[1])
    assert config['task_source_paths'] == paths
    assert all((live / path).read_bytes() == (engine.workspace / path).read_bytes() for path in paths)
    assert store.load() == original
    packet = engine.review_context('task')
    assert packet['task_source_paths'] == paths
    assert store.load().latest_basis == original.latest_basis
    review = claude_pass(candidate_digest=packet['candidate_digest'])
    review['current_confirmation'] = {
        'round_number': packet['round_number'], 'requirements_digest': packet['requirements_digest'],
        'check_ids': [], 'confirmed_case_ids': [], 'full_requirements_review': True}
    recovered = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review)
    assert recovered.phase == 'REVIEWED'
    assert recovered.finish == original.finish
    assert recovered.latest_basis['task_source_paths'] == paths
    assert engine.status('task') == recovered
    assert not engine._config('task').get('task_sources_refreshed')
    assert (evidence / 'outcome.json').read_bytes() == completion_bytes
    assert (evidence / 'agy.stdout.ndjson').read_bytes() == stream_bytes
