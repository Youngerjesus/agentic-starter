from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from claude_agy_teamwork import engine as engine_module
from claude_agy_teamwork.engine import SimpleHarnessEngine
from claude_agy_teamwork.security import (
    CANDIDATE_V1, CANDIDATE_V2_PYC, CandidateIdentityError,
    capture_candidate_identity, require_tree_read_only, seal_tree_read_only,
)


@pytest.fixture
def linked_tree(tmp_path):
    outside = tmp_path / 'outside'
    outside.mkdir()
    target = outside / 'secret'
    target.write_bytes(b'external contents')
    source = tmp_path / 'source'
    source.mkdir()
    links = {'file': str(target), 'directory': str(outside),
             'dangling': '../missing', 'relative': '../outside/secret',
             'cycle': '.'}
    for name, text in links.items():
        (source / name).symlink_to(text)
    yield source, outside, links
    for directory, directories, files in os.walk(tmp_path):
        Path(directory).chmod(0o700)
        for name in directories + files:
            path = Path(directory) / name
            if not path.is_symlink():
                path.chmod(0o700 if path.is_dir() else 0o600)


@pytest.mark.parametrize('algorithm', [CANDIDATE_V1, CANDIDATE_V2_PYC])
def test_identity_binds_link_text_without_external_contents(linked_tree, algorithm):
    source, outside, links = linked_tree
    first = capture_candidate_identity(source, 'candidate', algorithm=algorithm)
    assert {entry.path for entry in first.entries} == set(links)
    assert all(entry.kind == 'symlink' for entry in first.entries)
    assert {entry.path: entry.to_dict()['target'] for entry in first.entries} == links
    (outside / 'secret').write_bytes(b'changed external contents')
    assert capture_candidate_identity(source, 'candidate', algorithm=algorithm).digest == first.digest
    (source / 'relative').unlink()
    (source / 'relative').symlink_to('../outside/./secret')
    assert capture_candidate_identity(source, 'candidate', algorithm=algorithm).digest != first.digest


def test_v2_bytecode_link_is_material(tmp_path):
    root = tmp_path / 'candidate'
    cache = root / '__pycache__'
    cache.mkdir(parents=True)
    before = capture_candidate_identity(root, 'candidate', algorithm=CANDIDATE_V2_PYC)
    (cache / 'module.pyc').symlink_to('../missing')
    after = capture_candidate_identity(root, 'candidate', algorithm=CANDIDATE_V2_PYC)
    assert after.digest != before.digest
    assert [entry.path for entry in after.entries] == ['__pycache__', '__pycache__/module.pyc']


def test_sealing_links_never_changes_external_targets(linked_tree):
    source, outside, links = linked_tree
    before = {path: path.stat().st_mode for path in [outside, outside / 'secret']}
    identity = capture_candidate_identity(source, 'candidate')
    seal_tree_read_only(source)
    require_tree_read_only(source)
    assert capture_candidate_identity(source, 'candidate').digest == identity.digest
    assert {path: path.stat().st_mode for path in before} == before
    assert (outside / 'secret').read_bytes() == b'external contents'
    assert not source.stat().st_mode & 0o222
    source.chmod(0o700)
    with pytest.raises(CandidateIdentityError, match='read-only'):
        require_tree_read_only(source)


def test_publication_preserves_links_and_scope_guards(linked_tree, tmp_path):
    source, outside, links = linked_tree
    engine = SimpleHarnessEngine(tmp_path)
    before = capture_candidate_identity(source, 'candidate').digest
    snapshot, digest = engine._publish_snapshot(source, tmp_path / 'snapshots', tuple(links), identity_root='candidate')
    assert digest == before
    assert {p.name: os.readlink(p) for p in snapshot.iterdir()} == links
    assert all(p.is_symlink() for p in snapshot.iterdir())
    require_tree_read_only(snapshot)
    with pytest.raises(engine_module.EngineExecutionError, match='out-of-scope'):
        engine._validate_workspace_scope(source, ('file',))
    assert (outside / 'secret').stat().st_mode & stat.S_IWUSR


@pytest.mark.parametrize('kind', ['file', 'directory', 'dangling'])
def test_snapshot_file_copy_preserves_link_itself(linked_tree, tmp_path, kind):
    source, outside, links = linked_tree
    destination = tmp_path / 'copied'
    assert engine_module._copy_snapshot_file(str(source / kind), str(destination)) == str(destination)
    assert destination.is_symlink()
    assert os.readlink(destination) == links[kind]


def test_git_projection_and_task_initialization_preserve_links(linked_tree, tmp_path):
    source, outside, links = linked_tree
    subprocess.run(['git', 'init', '--quiet', str(source)], check=True)
    subprocess.run(['git', '-C', str(source), 'add', 'file', 'directory'], check=True)
    engine = SimpleHarnessEngine(source)
    task = engine.init_task('links', goal='support links', scopes=tuple(links))
    canonical = Path(task['canonical_workspace_path'])
    assert {p.name: os.readlink(p) for p in canonical.iterdir()} == links
    assert (outside / 'secret').read_bytes() == b'external contents'


def test_special_entry_is_still_rejected_by_scope_and_copy(tmp_path):
    root = tmp_path / 'source'
    root.mkdir()
    fifo = root / 'pipe'
    os.mkfifo(fifo)
    engine = SimpleHarnessEngine(tmp_path)
    with pytest.raises(engine_module.EngineExecutionError, match='special'):
        engine._validate_workspace_scope(root, ('pipe',))
    with pytest.raises(engine_module.EngineExecutionError, match='special'):
        engine_module._copy_snapshot_file(str(fifo), str(tmp_path / 'copied'))


def test_disposable_current_check_preserves_links(linked_tree, tmp_path):
    from claude_agy_teamwork.current_checkpoint import _run_isolated_check
    source, outside, links = linked_tree
    # This executable substitutes only the sandbox launcher; the copy, identity,
    # subprocess execution and change diagnostics use their real code paths.
    launcher = tmp_path / 'launcher'
    launcher.write_text('#!/bin/sh\nshift 2\nexec "$@"\n')
    launcher.chmod(0o700)
    digest = capture_candidate_identity(source, 'candidate').digest
    task_dir = tmp_path / 'task'
    task_dir.mkdir()
    (task_dir / 'task.json').write_text('{}')
    result = _run_isolated_check([sys.executable, '-c',
        "import os; from pathlib import Path; assert Path('dangling').is_symlink(); assert os.readlink('cycle') == '.'; assert len(list(Path('.').iterdir())) == 5"],
        canonical=source, task_dir=task_dir, candidate_digest=digest, sandbox=str(launcher))
    assert result[0] == 0, result[2]
    assert result[6] == 0


def test_reviewer_probe_preserves_links(linked_tree):
    from claude_agy_teamwork.provider_audit import run_reviewer_probe
    source, outside, links = linked_tree
    result = run_reviewer_probe(source, [sys.executable, '-c',
        "from pathlib import Path; assert Path('dangling').is_symlink(); assert Path('directory').is_symlink(); assert Path('cycle').is_symlink()"])
    assert result['exit_status'] == 0


def test_git_projection_rejects_linked_ancestor_without_reading_referent(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    directory = source / 'src'
    directory.mkdir()
    (directory / 'value').write_bytes(b'original')
    subprocess.run(['git', 'init', '--quiet', str(source)], check=True)
    subprocess.run(['git', '-C', str(source), 'add', 'src/value'], check=True)
    (directory / 'value').unlink()
    directory.rmdir()
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'value').write_bytes(b'external')
    directory.symlink_to(outside)
    engine = SimpleHarnessEngine(source)
    with pytest.raises(engine_module.EngineExecutionError, match='linked source ancestor'):
        engine._project_workspace(source, tmp_path / 'projected', ('src',))
    # Git can enumerate the new link itself before the stale tracked child.
    # It may be preserved, but the child must never be copied through it.
    projected = tmp_path / 'projected/src'
    assert not projected.exists() or projected.is_symlink()
    assert sorted(path.name for path in outside.iterdir()) == ['value']
    assert (outside / 'value').read_bytes() == b'external'


@pytest.mark.parametrize('container', [None, '__pycache__', 'generated.pyc'])
def test_reviewer_probe_preserves_cache_named_links_and_their_containers(tmp_path, container):
    import json
    from claude_agy_teamwork.provider_audit import run_reviewer_probe
    source = tmp_path / 'source'
    source.mkdir()
    prefix = Path(container) / 'nested' if container else Path('.')
    (source / prefix).mkdir(parents=True, exist_ok=True)
    links = {(prefix / 'module.pyc').as_posix(): '../missing',
             (prefix / '__pycache__').as_posix(): '../also-missing'}
    for relative, target in links.items():
        (source / relative).symlink_to(target)
    # Existing name-based cache exclusions still apply to entries with no links.
    (source / 'ordinary.pyc').write_bytes(b'bytecode')
    cache = source / 'empty-cache' / '__pycache__'
    cache.mkdir(parents=True)
    (cache / 'ordinary.pyc').write_bytes(b'bytecode')
    if container:
        (source / prefix / 'ordinary.pyc').write_bytes(b'bytecode')
    before = capture_candidate_identity(source, 'candidate').digest
    result = run_reviewer_probe(source, [sys.executable, '-c',
        'import os,json; from pathlib import Path; links=json.loads(' + repr(json.dumps(links)) + '); '
        "assert all(Path(p).is_symlink() and os.readlink(p) == target for p,target in links.items()); "
        "assert not Path('ordinary.pyc').exists(); assert not Path('empty-cache/__pycache__').exists(); "
        'assert not Path(' + repr((prefix / 'ordinary.pyc').as_posix()) + ').exists()'])
    assert result['exit_status'] == 0, result['output']
    assert result['candidate_immutable'] is True
    assert capture_candidate_identity(source, 'candidate').digest == before
