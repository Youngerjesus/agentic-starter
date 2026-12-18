from __future__ import annotations

import os
from pathlib import Path

import pytest

from claude_agy_teamwork.security import (
    CandidateIdentityError,
    capture_candidate_identity,
    require_tree_read_only,
    seal_tree_read_only,
)


@pytest.fixture(autouse=True)
def _restore_tmp_permissions(tmp_path):
    yield
    for directory, directories, files in os.walk(tmp_path, topdown=False):
        for name in files:
            if not (Path(directory) / name).is_symlink():
                (Path(directory) / name).chmod(0o600)
        for name in directories:
            if not (Path(directory) / name).is_symlink():
                (Path(directory) / name).chmod(0o700)
    tmp_path.chmod(0o700)


def test_sealing_snapshot_is_immutable_and_content_identical(tmp_path):
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "value.txt").write_text("value", encoding="utf-8")
    expected = capture_candidate_identity(snapshot, "candidate")

    seal_tree_read_only(snapshot)

    require_tree_read_only(snapshot)
    assert capture_candidate_identity(snapshot, "candidate").digest == expected.digest


def test_candidate_identity_and_read_only_checks_reject_symlink_root(tmp_path):
    target = tmp_path / "target"
    target.mkdir()
    (target / "value.txt").write_text("value", encoding="utf-8")
    link = tmp_path / "snapshot-link"
    link.symlink_to(target, target_is_directory=True)

    with pytest.raises(CandidateIdentityError, match="plain directory"):
        capture_candidate_identity(link)
    with pytest.raises(CandidateIdentityError, match="plain directory"):
        require_tree_read_only(link)
    with pytest.raises(CandidateIdentityError, match="plain directory"):
        seal_tree_read_only(link)


def test_candidate_v2_ignores_only_regular_pyc_under_pycache_and_keeps_report(tmp_path):
    root = tmp_path / 'candidate'
    root.mkdir()
    (root / 'src').mkdir()
    runtime = root / '.runtime' / 'smoke_live_test'
    runtime.mkdir(parents=True)
    report = runtime / 'smoke_report.json'
    report.write_bytes(b'{"endpoint":"old"}')
    v1 = capture_candidate_identity(root, 'candidate').digest
    v2 = capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest
    cache = root / 'src' / '__pycache__'
    cache.mkdir(parents=True)
    pyc = cache / 'module.cpython-312.pyc'
    pyc.write_bytes(b'first')
    assert capture_candidate_identity(root, 'candidate').digest != v1
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest == v2
    pyc.write_bytes(b'second')
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest == v2
    pyc.unlink()
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest == v2
    pyc.write_bytes(b'third')
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest == v2
    (root / 'loose.pyc').write_bytes(b'not cache')
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest != v2
    (root / 'loose.pyc').unlink()
    (cache / 'material.json').write_bytes(b'keep')
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest != v2
    (cache / 'material.json').unlink()
    nested = cache / 'otherdir'
    nested.mkdir()
    (nested / 'nested.pyc').write_bytes(b'material')
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest != v2
    (nested / 'nested.pyc').unlink()
    nested.rmdir()
    pytest_cache = root / '.pytest_cache'
    pytest_cache.mkdir()
    (pytest_cache / 'state').write_bytes(b'keep')
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest != v2
    (pytest_cache / 'state').unlink()
    pytest_cache.rmdir()
    report.write_bytes(b'{"endpoint":"new"}')
    assert capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc').digest != v2


def test_candidate_v2_rejects_special_entry_named_pyc(tmp_path):
    root = tmp_path / 'candidate'
    cache = root / '__pycache__'
    cache.mkdir(parents=True)
    os.mkfifo(cache / 'module.pyc')
    with pytest.raises(CandidateIdentityError, match='special'):
        capture_candidate_identity(root, 'candidate', algorithm='claude-agy-candidate-v2-pyc')


def test_engine_candidate_policy_is_explicit_per_task_and_legacy_stays_v1(tmp_path):
    from claude_agy_teamwork.engine import SimpleHarnessEngine
    host = tmp_path / 'host'
    host.mkdir()
    def project(_host, destination, _scopes):
        destination.mkdir()
        (destination / 'src').mkdir()
        report = destination / '.runtime' / 'smoke_live_test'
        report.mkdir(parents=True)
        (report / 'smoke_report.json').write_bytes(b'first')
        return destination
    engine = SimpleHarnessEngine(host, projector=project)
    legacy = engine.init_task('legacy', goal='keep v1', scopes=('src', '.runtime'))
    future = engine.init_task('future', goal='explicit v2', scopes=('src', '.runtime'),
        candidate_identity_algorithm='claude-agy-candidate-v2-pyc')
    legacy_root = Path(legacy['canonical_workspace_path'])
    future_root = Path(future['canonical_workspace_path'])
    legacy_digest = engine._candidate_digest(legacy_root)
    future_digest = engine._candidate_digest(future_root)
    assert legacy.get('candidate_identity_algorithm') is None
    assert future['candidate_identity_algorithm'] == 'claude-agy-candidate-v2-pyc'
    for root in (legacy_root, future_root):
        cache = root / 'src' / '__pycache__'
        cache.mkdir()
        (cache / 'module.pyc').write_bytes(b'bytecode')
    assert engine._candidate_digest(legacy_root) != legacy_digest
    assert engine._candidate_digest(future_root) == future_digest
    (future_root / '.runtime' / 'smoke_live_test' / 'smoke_report.json').write_bytes(b'second')
    assert engine._candidate_digest(future_root) != future_digest


def test_is_runtime_cache_artifact_predicate():
    from claude_agy_teamwork.security import is_runtime_cache_artifact

    # Ignored cache directories and contents
    assert is_runtime_cache_artifact("__pycache__")
    assert is_runtime_cache_artifact("src/__pycache__")
    assert is_runtime_cache_artifact("src/__pycache__/module.cpython-312.pyc")
    assert is_runtime_cache_artifact(Path("a/b/__pycache__/sub/deep.pyc"))
    assert is_runtime_cache_artifact(".pytest_cache")
    assert is_runtime_cache_artifact("tests/.pytest_cache")
    assert is_runtime_cache_artifact("tests/.pytest_cache/v/cache/nodeids")
    assert is_runtime_cache_artifact(Path(".pytest_cache/v/cache/stepwise"))

    # Ignored bytecode extensions
    assert is_runtime_cache_artifact("foo.pyc")
    assert is_runtime_cache_artifact("dir/foo.pyc")
    assert is_runtime_cache_artifact("foo.pyo")
    assert is_runtime_cache_artifact("foo.pyd")
    assert is_runtime_cache_artifact(Path("nested/path/artifact.PYC"))

    # Non-cache files and directories must NOT be ignored
    assert not is_runtime_cache_artifact("foo.py")
    assert not is_runtime_cache_artifact("src/module.py")
    assert not is_runtime_cache_artifact("tests/test_foo.py")
    assert not is_runtime_cache_artifact("output.json")
    assert not is_runtime_cache_artifact("run.log")
    assert not is_runtime_cache_artifact("evidence.txt")
    assert not is_runtime_cache_artifact("build")
    assert not is_runtime_cache_artifact("build/temp.o")
    assert not is_runtime_cache_artifact("dist/package.whl")
    assert not is_runtime_cache_artifact(".cache")
    assert not is_runtime_cache_artifact(".cache/other")


def test_source_scope_digest_ignores_runtime_cache_churn_while_detecting_real_mutations(tmp_path):
    from claude_agy_teamwork.engine import SimpleHarnessEngine

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    src = workspace / "src"
    src.mkdir()
    app = src / "app.py"
    app.write_text("print('hello')", encoding="utf-8")

    # 1. Baseline digest
    d0 = SimpleHarnessEngine._source_scope_digest(workspace, ("src",))

    # 2. Cache creation: __pycache__ and bytecode
    pycache = src / "__pycache__"
    pycache.mkdir()
    pyc_file = pycache / "app.cpython-312.pyc"
    pyc_file.write_bytes(b"\x00\x01bytecode-content")
    assert SimpleHarnessEngine._source_scope_digest(workspace, ("src",)) == d0
    # 3. Cache churn: mutate bytecode and add .pytest_cache
    pyc_file.write_bytes(b"\x02\x03new-bytecode-churn")
    pytest_cache = src / ".pytest_cache" / "v" / "cache"
    pytest_cache.mkdir(parents=True)
    (pytest_cache / "nodeids").write_text("['test1']", encoding="utf-8")
    assert SimpleHarnessEngine._source_scope_digest(workspace, ("src",)) == d0

    # 4. Loose .pyc bytecode file churn in scope
    loose_pyc = src / "loose.pyc"
    loose_pyc.write_bytes(b"loose-bytecode")
    assert SimpleHarnessEngine._source_scope_digest(workspace, ("src",)) == d0
    loose_pyc.unlink()

    # 5. Real source edit MUST change the digest
    app.write_text("print('hello modified')", encoding="utf-8")
    d_modified = SimpleHarnessEngine._source_scope_digest(workspace, ("src",))
    assert d_modified != d0

    # Restore app.py: digest returns to d0
    app.write_text("print('hello')", encoding="utf-8")
    assert SimpleHarnessEngine._source_scope_digest(workspace, ("src",)) == d0

    # 6. Non-cache artifact creation MUST change the digest
    log_file = src / "app.log"
    log_file.write_text("log output", encoding="utf-8")
    d_with_log = SimpleHarnessEngine._source_scope_digest(workspace, ("src",))
    assert d_with_log != d0
    log_file.unlink()
    assert SimpleHarnessEngine._source_scope_digest(workspace, ("src",)) == d0

    json_file = src / "data.json"
    json_file.write_text("{}", encoding="utf-8")
    d_with_json = SimpleHarnessEngine._source_scope_digest(workspace, ("src",))
    assert d_with_json != d0
    json_file.unlink()
    assert SimpleHarnessEngine._source_scope_digest(workspace, ("src",)) == d0

    # 7. Non-cache directory creation MUST change the digest
    build_dir = src / "build"
    build_dir.mkdir()
    d_with_build = SimpleHarnessEngine._source_scope_digest(workspace, ("src",))
    assert d_with_build != d0
    build_dir.rmdir()
    assert SimpleHarnessEngine._source_scope_digest(workspace, ("src",)) == d0
