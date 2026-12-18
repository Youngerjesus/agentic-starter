from pathlib import Path

import pytest

from claude_agy_teamwork.generated_recovery import recover_generated, GeneratedRecoveryError


def test_relocates_inspected_provider_artifacts_preserving_bytes(tmp_path):
    workspace = tmp_path / 'candidate'
    workspace.mkdir()
    (workspace / 'src').mkdir()
    (workspace / 'src/main.py').write_text('keep source')
    cache = workspace / '.pytest_cache'
    cache.mkdir()
    (cache / 'README.md').write_text('# pytest cache directory #')
    (workspace / 'test_write.txt').write_bytes(b'test123')
    (workspace / 'trial-report.md').write_bytes(b'# Trial report\nmeasured results\n')
    vault = workspace / '.vault'
    vault.mkdir()
    (vault / 'state.json').write_bytes(b'{"temporary":true}')
    before = {str(p.relative_to(workspace)): p.read_bytes() for p in workspace.rglob('*') if p.is_file()}
    destination = tmp_path / 'recovered'
    result = recover_generated(workspace, destination, ('src',),
        paths=('.pytest_cache', 'test_write.txt', 'trial-report.md', '.vault'),
        provider_generated_confirmed=True)
    assert set(result) == {'.pytest_cache', 'test_write.txt', 'trial-report.md', '.vault'}
    for relative, content in before.items():
        if relative.startswith('src/'):
            assert (workspace / relative).read_bytes() == content
        else:
            assert (destination / relative).read_bytes() == content
            assert not (workspace / relative).exists()


@pytest.mark.parametrize('path', ['src', 'other.py', '../outside', '/absolute'])
def test_rejects_source_scope_source_files_and_escape(tmp_path, path):
    workspace = tmp_path / 'candidate'
    workspace.mkdir()
    (workspace / 'src').mkdir()
    (workspace / 'other.py').write_text('user source')
    with pytest.raises(GeneratedRecoveryError):
        recover_generated(workspace, tmp_path / 'recovered', ('src',), paths=(path,),
            provider_generated_confirmed=True)
    assert (workspace / 'other.py').read_text() == 'user source'


def test_requires_explicit_generated_ownership_inspection(tmp_path):
    workspace = tmp_path / 'candidate'
    workspace.mkdir()
    (workspace / 'test_write.txt').write_text('user-owned note')
    with pytest.raises(GeneratedRecoveryError, match='ownership'):
        recover_generated(workspace, tmp_path / 'recovered', ('src',),
            paths=('test_write.txt',), provider_generated_confirmed=False)
    assert (workspace / 'test_write.txt').read_text() == 'user-owned note'


def test_validates_whole_batch_before_moving_anything(tmp_path):
    workspace = tmp_path / 'candidate'
    workspace.mkdir()
    (workspace / 'trial-report.md').write_text('report')
    (workspace / '.vault').mkdir()
    (workspace / '.vault/link').symlink_to(tmp_path / 'outside')
    with pytest.raises(GeneratedRecoveryError, match='plain'):
        recover_generated(workspace, tmp_path / 'recovered', ('src',),
            paths=('trial-report.md', '.vault'), provider_generated_confirmed=True)
    assert (workspace / 'trial-report.md').read_text() == 'report'
    assert not (tmp_path / 'recovered').exists()


def test_rejects_symlink_ancestor_and_destination(tmp_path):
    workspace = tmp_path / 'candidate'
    workspace.mkdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'report.md').write_text('private')
    (workspace / 'reports').symlink_to(outside, target_is_directory=True)
    with pytest.raises(GeneratedRecoveryError):
        recover_generated(workspace, tmp_path / 'recovered', ('src',),
            paths=('reports/report.md',), provider_generated_confirmed=True)
    (workspace / 'report.md').write_text('report')
    (tmp_path / 'recovered').symlink_to(outside, target_is_directory=True)
    with pytest.raises(GeneratedRecoveryError):
        recover_generated(workspace, tmp_path / 'recovered', ('src',),
            paths=('report.md',), provider_generated_confirmed=True)
    assert (outside / 'report.md').read_text() == 'private'


def test_engine_recovery_checks_quiescence_before_host_moves(tmp_path, monkeypatch):
    from claude_agy_teamwork.engine import SimpleHarnessEngine, EngineExecutionError
    source = tmp_path / 'source'
    source.mkdir()
    import subprocess
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    (source / 'src').mkdir()
    (source / 'src/main.py').write_text('original')

    def failed_producer(kind, prompt, workspace, conversation, bind):
        bind('conversation-generated')
        (workspace / 'test_write.txt').write_bytes(b'test123')
        raise EngineExecutionError('format failure')

    engine = SimpleHarnessEngine(source, agy_executor=failed_producer)
    config = engine.init_task('generated-case', goal='Work', scopes=('src',))
    with pytest.raises(EngineExecutionError, match='format failure'):
        engine.run('generated-case')
    state = engine.status('generated-case')
    workspace = Path(config['canonical_workspace_path'])
    args = dict(paths=('test_write.txt',), expected_round=state.round_number,
        expected_revision=state.revision, provider_generated_confirmed=True)
    def not_quiescent(*args):
        raise EngineExecutionError('provider still active')
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', not_quiescent)
    with pytest.raises(EngineExecutionError, match='still active'):
        engine.recover_generated('generated-case', **args)
    assert (workspace / 'test_write.txt').read_bytes() == b'test123'
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *args: None)
    result = engine.recover_generated('generated-case', **args)
    assert (Path(result['destination']) / 'test_write.txt').read_bytes() == b'test123'
    engine._validate_workspace_scope(workspace, ('src',))
    assert engine.status('generated-case') == state


def test_rejects_special_entries_without_moving_valid_reports(tmp_path):
    import os
    workspace = tmp_path / 'candidate'
    workspace.mkdir()
    (workspace / 'report.md').write_bytes(b'report')
    os.mkfifo(workspace / 'test_write.txt')
    with pytest.raises(GeneratedRecoveryError, match='plain'):
        recover_generated(workspace, tmp_path / 'recovered', ('src',),
            paths=('report.md', 'test_write.txt'), provider_generated_confirmed=True)
    assert (workspace / 'report.md').read_bytes() == b'report'


def test_rejects_recovery_destination_inside_candidate(tmp_path):
    workspace = tmp_path / 'candidate'
    workspace.mkdir()
    (workspace / 'report.md').write_bytes(b'report')
    with pytest.raises(GeneratedRecoveryError, match='outside'):
        recover_generated(workspace, workspace / 'recovered', ('src',),
            paths=('report.md',), provider_generated_confirmed=True)
    assert (workspace / 'report.md').read_bytes() == b'report'


def test_root_exception_relocates_exact_source_descendant_and_link_without_dereference(tmp_path):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    (workspace / 'src').mkdir()
    (workspace / 'src' / 'main.py').write_text('user input')
    (workspace / 'src' / 'generated.sh').write_text('generated')
    external = tmp_path / 'external'; external.write_text('secret target')
    (workspace / 'src' / 'external-link').symlink_to(external)
    (workspace / 'src' / 'dangling-link').symlink_to(tmp_path / 'missing')
    destination = tmp_path / 'recovered'
    moved = recover_generated(workspace, destination, ('src',),
        paths=('src/generated.sh', 'src/external-link', 'src/dangling-link'),
        provider_generated_confirmed=True, root_recovery_exception=True,
        protected_paths=('src/main.py',))
    assert moved == ['src/generated.sh', 'src/external-link', 'src/dangling-link']
    assert (workspace / 'src/main.py').read_text() == 'user input'
    assert (destination / 'src/external-link').is_symlink()
    assert (destination / 'src/external-link').readlink() == external
    assert (destination / 'src/dangling-link').is_symlink()
    assert external.read_text() == 'secret target'


@pytest.mark.parametrize('path', ['src', 'src/main.py', 'src/nested', 'generated.sh'])
def test_root_exception_protects_initial_and_predecessor_inputs(tmp_path, path):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    (workspace / 'src/nested').mkdir(parents=True)
    (workspace / 'src/main.py').write_text('input')
    (workspace / 'src/nested/new.sh').write_text('generated')
    (workspace / 'generated.sh').write_text('old source')
    with pytest.raises(GeneratedRecoveryError):
        recover_generated(workspace, tmp_path / 'recovered', ('src',), paths=(path,),
            provider_generated_confirmed=True, root_recovery_exception=True,
            protected_paths=('src/main.py', 'src/nested/new.sh', 'generated.sh'))
    assert (workspace / 'src/main.py').read_text() == 'input'


def test_root_exception_rejects_mixed_batch_before_moves(tmp_path):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    (workspace / 'new.sh').write_text('generated')
    (workspace / 'original.py').write_text('input')
    with pytest.raises(GeneratedRecoveryError):
        recover_generated(workspace, tmp_path / 'recovered', ('src',),
            paths=('new.sh', 'original.py'), provider_generated_confirmed=True,
            root_recovery_exception=True, protected_paths=('original.py',))
    assert (workspace / 'new.sh').read_text() == 'generated'
    assert not (tmp_path / 'recovered').exists()


def test_engine_reprojection_ignores_unselected_host_cache_link(tmp_path):
    import subprocess
    from claude_agy_teamwork.engine import SimpleHarnessEngine
    source = tmp_path / 'host'; (source / 'src').mkdir(parents=True)
    subprocess.run(['git', 'init', '-q', str(source)], check=True)
    (source / '.gitignore').write_text('src/build-cache/\n')
    (source / 'src/main.py').write_text('initial input')
    engine = SimpleHarnessEngine(source)
    config = engine.init_task('cache-link', goal='Work', scopes=('src',))
    live = Path(config['canonical_workspace_path'])
    (source / 'src/build-cache').mkdir()
    (source / 'src/build-cache/sdk').symlink_to(tmp_path / 'external-sdk')
    (live / 'src/generated.sh').write_text('generated')
    store = engine._store('cache-link', 1)
    import hashlib, json
    store.create(conversation_id='conversation-1',
        scope_digest=hashlib.sha256(json.dumps(['src'], separators=(',', ':')).encode()).hexdigest(),
        predecessor_digest=None)
    engine._assert_handoff_quiescent = lambda *args: None
    state = engine.status('cache-link')
    moved = engine.recover_generated('cache-link', paths=('src/generated.sh',),
        expected_round=state.round_number, expected_revision=state.revision,
        provider_generated_confirmed=True, root_recovery_exception=True)
    assert (Path(moved['destination']) / 'src/generated.sh').read_text() == 'generated'
    assert (source / 'src/build-cache/sdk').is_symlink()
