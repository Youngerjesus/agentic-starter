import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.verification import regression_candidate
from scripts.verification.regression_candidate import snapshot


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", *args], cwd=root,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        text=True,
    ).strip()


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIFY_PYCACHE_DIR", str(tmp_path / "cache"))
    root = tmp_path / "checkout"
    root.mkdir()
    git(root, "init", "-q", "--template=")
    git(root, "config", "user.email", "tests@example.invalid")
    git(root, "config", "user.name", "Tests")
    (root / "source.py").write_text("VALUE = 1\n")
    (root / "deleted.txt").write_text("old\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "baseline")
    return root


def test_fixed_candidate_keeps_inputs_and_historical_git_for_linked_worktree(checkout, tmp_path, monkeypatch):
    queries = []
    original = regression_candidate._git

    def observe(root, *args):
        if args[0] == "rev-parse" and "--verify" not in args:
            queries.append(args)
        return original(root, *args)

    monkeypatch.setattr(regression_candidate, "_git", observe)
    base = git(checkout, "rev-parse", "HEAD")
    (checkout / "source.py").write_text("VALUE = 2\n")
    git(checkout, "commit", "-qam", "second")
    linked = tmp_path / "linked"
    git(checkout, "worktree", "add", "-q", "--detach", str(linked))
    (linked / "source.py").write_text("VALUE = 3\n")
    git(linked, "add", "source.py")
    (linked / "source.py").write_text("VALUE = 4\n")
    (linked / "deleted.txt").unlink()
    tests = linked / "requirements/new/tests"
    tests.mkdir(parents=True)
    (tests / "test_new.py").write_text("def test_new(): assert True\n")
    (linked / ".env").write_text("secret\n")
    (linked / ".env.example").write_text("placeholder\n")
    (linked / ".runtime").mkdir()
    (linked / ".runtime/test.log").touch()
    (linked / "source_alias.py").symlink_to("source.py")

    with snapshot(linked) as candidate:
        assert len(queries) == 2, queries
        assert git(candidate.root, "rev-parse", "HEAD") == candidate.commit
        assert git(candidate.root, "show", f"{base}:source.py") == "VALUE = 1"
        assert git(candidate.root, "show", ":source.py") == "VALUE = 3"
        assert (candidate.root / "source_alias.py").is_symlink()
        assert (candidate.root / "source_alias.py").read_text() == "VALUE = 4\n"
        assert (candidate.root / "requirements/new/tests/test_new.py").is_file()
        assert (candidate.root / ".env.example").is_file()
        assert not (candidate.root / ".env").exists()
        scratch = candidate.root / ".runtime/test-rig"
        assert list(scratch.iterdir()) == []
        assert not (candidate.root / ".runtime/test.log").exists()
        (scratch / "settings.yaml").write_text("run: test\n")
        assert not (linked / ".runtime/test-rig").exists()
        assert not (candidate.root / "deleted.txt").exists()
        candidate.verify()


def test_ignored_directories_do_not_hide_new_tests_or_fixtures(checkout):
    (checkout / ".gitignore").write_text("coverage/\ntemp/\n")
    files = [
        "tests/coverage/test_added.py",
        "requirements/new/tests/temp/test_added.py",
        "requirements/new/tests/temp/fixture.json",
    ]
    for name in files:
        path = checkout / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    (checkout / "tests/coverage/.env").write_text("secret")
    with snapshot(checkout) as candidate:
        for name in files:
            assert (candidate.root / name).read_text() == "{}"
        assert not (candidate.root / "tests/coverage/.env").exists()
        (checkout / files[1]).write_text("changed")
        with pytest.raises(ValueError, match=files[1]):
            candidate.verify()


def test_candidate_detects_worktree_and_snapshot_drift(checkout):
    source = checkout / "source.py"
    with snapshot(checkout) as candidate:
        source.write_text("VALUE = 8\n")
        assert (candidate.root / "source.py").read_text() == "VALUE = 1\n"
        with pytest.raises(ValueError, match="작업 트리.*source.py"):
            candidate.verify()
        source.write_text("VALUE = 1\n")
        candidate.verify()
        (candidate.root / "source.py").write_text("VALUE = 9\n")
        with pytest.raises(ValueError, match="회귀 사본.*source.py"):
            candidate.verify()


def test_candidate_detects_head_and_new_file_changes(checkout):
    with snapshot(checkout) as candidate:
        (checkout / "new.yaml").touch()
        with pytest.raises(ValueError, match="new.yaml"):
            candidate.verify()
        (checkout / "new.yaml").unlink()
        git(checkout, "commit", "--allow-empty", "-qm", "new HEAD")
        with pytest.raises(ValueError, match="작업 트리 HEAD"):
            candidate.verify()
    with snapshot(checkout) as current:
        assert current.candidate != candidate.candidate


def test_rejects_source_symlink_escape(checkout):
    (checkout / "alias.py").symlink_to("../outside.py")
    (checkout.parent / "outside.py").write_text("VALUE = 9\n")
    with pytest.raises(ValueError, match="alias.py"):
        with snapshot(checkout):
            pytest.fail("snapshot admitted a link outside the checkout")


def test_rejects_tracked_file_replaced_by_parent_symlink(checkout):
    folder = checkout / "nested"
    folder.mkdir()
    (folder / "module.py").write_text("VALUE = 1\n")
    git(checkout, "add", "nested")
    (folder / "module.py").unlink()
    folder.rmdir()
    outside = checkout.parent / "outside"
    outside.mkdir()
    (outside / "module.py").write_text("VALUE = 9\n")
    folder.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="nested"):
        with snapshot(checkout):
            pytest.fail("snapshot admitted a replaced parent directory")


def _import_value(candidate):
    env = {
        **os.environ,
        "PYTHONPYCACHEPREFIX": str(candidate.cache),
        "PYTHONPATH": str(candidate.root),
    }
    env.pop("PYTHONDONTWRITEBYTECODE", None)
    return subprocess.check_output(
        [os.sys.executable, "-c", "import source; print(source.VALUE)"],
        cwd=candidate.root, env=env, text=True,
    ).strip()


def test_concurrent_slots_and_returning_cache_reject_stale_same_size_bytecode(checkout):
    source = checkout / "source.py"
    original = source.stat()
    with snapshot(checkout) as first:
        assert _import_value(first) == "1"
        cached = list(first.cache.rglob("source.cpython-*.pyc"))
        assert len(cached) == 1
        with snapshot(checkout) as concurrent:
            assert concurrent.root != first.root
            assert concurrent.cache != first.cache
            assert concurrent.candidate == first.candidate
            concurrent.verify()
        assert first.root.exists()
        assert cached[0].exists()
    with snapshot(checkout) as repeated:
        assert repeated.root == first.root
        assert repeated.cache == first.cache
        assert cached[0].exists()
        assert _import_value(repeated) == "1"
    source.write_text("VALUE = 2\n")
    os.utime(source, ns=(original.st_atime_ns, original.st_mtime_ns))
    with snapshot(checkout) as updated:
        assert updated.cache == first.cache
        assert updated.candidate != first.candidate
        assert _import_value(updated) == "2"


@pytest.fixture
def source_tree(tmp_path, monkeypatch):
    monkeypatch.setenv("VERIFY_PYCACHE_DIR", str(tmp_path / "cache"))
    root = tmp_path / "checkout"
    root.mkdir()
    (root / "source.py").write_text("VALUE = 1\n")

    # Only Git metadata is fixed. Both trees are walked again on every verify.
    def copy_git(_root, stage, _commit):
        (stage / ".git").mkdir()

    monkeypatch.setattr(regression_candidate, "_commit", lambda root: "baseline")
    monkeypatch.setattr(regression_candidate, "_tracked", lambda root: b"")
    monkeypatch.setattr(regression_candidate, "_source_paths", regression_candidate._snapshot_paths)
    monkeypatch.setattr(regression_candidate, "_copy_git", copy_git)
    return root


def test_isolated_import_cannot_add_local_bytecode(source_tree):
    package = source_tree / "src/protocol"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("VALUE = 42\n")
    runner = source_tree / "src/tools/run.py"
    runner.parent.mkdir()
    runner.write_text(
        "import sys, pathlib\n"
        "assert sys.pycache_prefix is None and not sys.dont_write_bytecode\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).parents[1]))\n"
        "import protocol\n"
        "print(protocol.VALUE)\n"
    )
    with snapshot(source_tree) as candidate:
        root = candidate.root
        caches = {root / name / "__pycache__" for name in ("", "src/protocol", "src/tools")}
        assert set(root.rglob("__pycache__")) == caches
        for cache in caches:
            assert cache.stat().st_mode & 0o777 == 0o500
            assert not list(cache.iterdir())
            assert cache.parent.stat().st_mode & 0o200
        assert not list(source_tree.rglob("__pycache__"))
        assert subprocess.check_output(
            [os.sys.executable, "-I", "src/tools/run.py"],
            env={**os.environ, "PYTHONPYCACHEPREFIX": str(candidate.cache)},
            cwd=root, text=True,
        ).strip() == "42"
        local = root / "src/protocol/__pycache__"
        if os.access(local, os.W_OK):
            # Privileged processes can bypass mode bits. Drift must still fail.
            with pytest.raises(ValueError, match="회귀 사본.*__pycache__"):
                candidate.verify()
        else:
            assert all(not list(cache.iterdir()) for cache in caches)
            with pytest.raises(PermissionError):
                (local / "extra").touch()
            candidate.verify()
        (root / ".git/probe").touch()
    assert not root.exists()


def test_unexpected_bytecode_still_fails_and_exception_cleans_stage(source_tree):
    with pytest.raises(ValueError, match="회귀 사본.*unexpected.pyc"):
        with snapshot(source_tree) as candidate:
            root = candidate.root
            (root / "unexpected.pyc").touch()
            candidate.verify()
    assert not root.exists()


def test_stale_read_only_stage_cleanup_preserves_external_targets(source_tree):
    with snapshot(source_tree) as candidate:
        stage = candidate.root
    stale = stage / "nested"
    stale.mkdir(parents=True)
    external = source_tree / "source.py"
    source_tree.chmod(0o750)
    external.chmod(0o640)
    original = (source_tree.stat().st_mode, external.stat().st_mode)
    (stale / "alias").symlink_to(source_tree)
    (stale / "shared").hardlink_to(external)
    unreadable = source_tree.parent / "unreadable"
    unreadable.mkdir()
    (stale / "unreadable").symlink_to(unreadable)
    unreadable.chmod(0)
    stale.chmod(0o500)
    stage.chmod(0o500)
    try:
        with snapshot(source_tree) as repeated:
            assert repeated.root == stage
            assert not stale.exists()
            repeated.verify()
        assert unreadable.stat().st_mode & 0o777 == 0
    finally:
        unreadable.chmod(0o700)
    assert not stage.exists()
    stage.symlink_to(source_tree)
    with snapshot(source_tree) as recovered:
        assert recovered.root == stage and not stage.is_symlink()
        recovered.verify()
    assert (source_tree.stat().st_mode, external.stat().st_mode) == original
    assert external.read_text() == "VALUE = 1\n"


def test_partial_protection_failure_removes_stage(source_tree, monkeypatch):
    nested = source_tree / "nested"
    nested.mkdir()
    (nested / "input.py").touch()
    with snapshot(source_tree) as candidate:
        stage = candidate.root
    original = os.fchmod

    def interrupt(fd, mode):
        if mode == 0o500 and (stage / "nested/__pycache__").exists():
            assert not (stage / "__pycache__").stat().st_mode & 0o222
            raise OSError("partial protection")
        original(fd, mode)

    monkeypatch.setattr(os, "fchmod", interrupt)
    with pytest.raises(ValueError, match="partial protection"):
        with snapshot(source_tree):
            pytest.fail("incomplete protection admitted")
    assert not stage.exists()


def test_copied_data_fixture_remains_writable(source_tree, tmp_path):
    fixture = source_tree / "fixtures/settings"
    fixture.mkdir(parents=True)
    (fixture / "old.yaml").touch()
    with snapshot(source_tree) as candidate:
        copied = shutil.copytree(candidate.root / "fixtures", tmp_path / "copy")
        assert not list(copied.rglob("__pycache__"))
        for folder in (copied, copied / "settings"):
            assert folder.stat().st_mode & 0o200
            (folder / "new.yaml").touch()
            (folder / "new.yaml").unlink()
        (copied / "settings/old.yaml").unlink()
        candidate.verify()


@pytest.mark.parametrize("conflict", ["directory", "file", "link"])
def test_stage_rejects_local_cache_conflict(source_tree, monkeypatch, conflict):
    prepare = regression_candidate._prepare_cache
    original = source_tree.stat().st_mode
    stages = []

    def insert_conflict(slot, stage, cache, files):
        prepare(slot, stage, cache, files)
        stages.append(stage)
        local = stage / "__pycache__"
        if conflict == "link":
            local.symlink_to(source_tree)
        elif conflict == "directory":
            local.mkdir()
        else:
            local.touch()

    monkeypatch.setattr(regression_candidate, "_prepare_cache", insert_conflict)
    with pytest.raises(ValueError, match="__pycache__"):
        with snapshot(source_tree):
            pytest.fail("existing cache admitted")
    assert not stages[0].exists()
    assert source_tree.stat().st_mode == original


@pytest.mark.parametrize("mode", [0, 0o400, 0o600])
@pytest.mark.parametrize("stale", [False, True])
def test_inaccessible_stage_cleanup_and_reuse(source_tree, mode, stale):
    def restrict(stage):
        scratch = stage / ".runtime/test-rig"
        scratch.mkdir(parents=True, exist_ok=True)
        (scratch / "alias").symlink_to(source_tree)
        (scratch / "shared").hardlink_to(source_tree / "source.py")
        scratch.chmod(mode)
        stage.chmod(mode)

    source = source_tree / "source.py"
    source_tree.chmod(0o750)
    source.chmod(0o640)
    stage = None
    try:
        with snapshot(source_tree) as first:
            stage = first.root
            if not stale:
                restrict(stage)
        assert not stage.exists()
        if stale:
            restrict(stage)
        with snapshot(source_tree) as repeated:
            assert repeated.root == stage
            assert not list((stage / ".runtime/test-rig").iterdir())
            repeated.verify()
        assert not stage.exists()
        assert source_tree.stat().st_mode & 0o777 == 0o750
        assert source.stat().st_mode & 0o777 == 0o640
        assert source.read_text() == "VALUE = 1\n"
    finally:
        if stage is not None and stage.exists():
            stage.chmod(0o700)
            scratch = stage / ".runtime/test-rig"
            if scratch.exists():
                scratch.chmod(0o700)


@pytest.mark.parametrize("depth", [0, 1, 2])
def test_slot_links_rejected_before_creating_children(source_tree, depth):
    with snapshot(source_tree) as first:
        slot = first.root.parent
    ancestor = (slot, slot.parent, slot.parent.parent)[depth]
    shutil.rmtree(ancestor)
    ancestor.symlink_to(source_tree)
    with pytest.raises(ValueError, match="슬롯"):
        with snapshot(source_tree):
            pytest.fail("redirected slot admitted")
    assert list(source_tree.iterdir()) == [source_tree / "source.py"]


def test_local_probe_checks_private_git_copy_without_secrets(checkout):
    (checkout / ".env").write_text("excluded")
    with snapshot(checkout, local_only=True) as candidate:
        assert (candidate.root / ".git").is_dir()
        assert not (candidate.root / ".git").samefile(checkout / ".git")
        assert git(candidate.root, "show", "HEAD:source.py") == "VALUE = 1"
        assert git(candidate.root, "show", ":source.py") == "VALUE = 1"
        assert not (candidate.root / ".env").exists()
        (candidate.root / "source.py").write_text("VALUE = 2\n")
        with pytest.raises(ValueError, match="source.py"):
            candidate.verify()
    assert not candidate.root.exists()
    assert (checkout / "source.py").read_text() == "VALUE = 1\n"
