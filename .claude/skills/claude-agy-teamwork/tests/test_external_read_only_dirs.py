"""Existing data directories remain outside candidates and read-only to children."""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

import pytest

from claude_agy_teamwork.cli import build_parser
from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.input_isolation import (
    InputIsolationError, normalize_external_roots,
    validate_read_only_root,
)
from claude_agy_teamwork.provider_runtime import build_agy_argv


@pytest.mark.skipif(platform.system() != "Darwin", reason="macOS sandbox-exec input isolation")
def test_init_binds_external_root_without_projection_or_snapshot(tmp_path):
    host = tmp_path / "host"
    (host / "src").mkdir(parents=True)
    (host / "src" / "candidate.txt").write_text("candidate")
    subprocess.run(("git", "init", "-q", str(host)), check=True)
    subprocess.run(("git", "-C", str(host), "add", "src/candidate.txt"), check=True)
    data = host / "data"
    data.mkdir()
    (data / "item.txt").write_text("original")
    engine = SimpleHarnessEngine(workspace=host)
    config = engine.init_task("task", goal="read data", scopes=("src",),
                              external_read_only_dirs=(str(data),))
    workspace = Path(config["canonical_workspace_path"])
    assert config["external_read_only_dirs"] == [str(data)]
    assert not (workspace / "data").exists()
    snapshot, _ = engine._publish_snapshot(workspace, tmp_path / "snapshots", ("src",),
                                           identity_root="candidate")
    assert not (snapshot / "data").exists()
    assert (data / "item.txt").read_text() == "original"
    assert engine.init_task("task", goal="read data", scopes=("src",),
                            external_read_only_dirs=(str(data),)) == config
    with pytest.raises(EngineExecutionError, match="different read-only data roots"):
        engine.init_task("task", goal="read data", scopes=("src",))
    with pytest.raises(EngineExecutionError, match="overlaps projected scope"):
        engine.init_task("other", goal="read data", scopes=("data",),
                         external_read_only_dirs=(str(data),))


def test_external_root_rejects_links_and_hardlinks(tmp_path):
    root = tmp_path / "data"
    root.mkdir()
    item = root / "item"
    item.write_text("one")
    alias = root / "alias"
    alias.symlink_to(item)
    with pytest.raises(InputIsolationError, match="link or special"):
        validate_read_only_root(root)
    alias.unlink()
    os.link(item, tmp_path / "outside-hardlink")
    with pytest.raises(InputIsolationError, match="hard-linked"):
        validate_read_only_root(root)


def test_init_option_is_repeatable_and_root_alias_is_rejected(tmp_path):
    parsed = build_parser().parse_args(("init", "--task-id", "task", "--external-read-only-dir",
                                        "/tmp/first", "--external-read-only-dir", "/tmp/second"))
    assert parsed.external_read_only_dir == ["/tmp/first", "/tmp/second"]
    argv = build_agy_argv("agy", "work", timeout_seconds=2,
                          additional_dirs=(Path("/tmp/first"), Path("/tmp/second")))
    assert [item for item in argv if item.startswith("--add-dir=")] == [
        f"--add-dir={Path('/tmp/first').resolve()}",
        f"--add-dir={Path('/tmp/second').resolve()}"]
    source = tmp_path / "source"
    task = source / ".claude-agy-teamwork" / "task"
    workspace = task / "workspace"
    root = source / "data"
    root.mkdir(parents=True)
    alias = source / "alias"
    alias.symlink_to(root)
    with pytest.raises(InputIsolationError, match="absolute plain directory"):
        normalize_external_roots((str(alias),), source=source, task_dir=task,
                                 canonical_workspace=workspace, scopes=("src",))


@pytest.mark.skipif(platform.system() != "Darwin", reason="macOS directory permissions")
def test_uninspectable_nested_root_fails_closed(tmp_path):
    root = tmp_path / "data"
    hidden = root / "hidden"
    hidden.mkdir(parents=True)
    (hidden / "alias").symlink_to(tmp_path / "outside")
    hidden.chmod(0)
    try:
        with pytest.raises(InputIsolationError, match="cannot inspect"):
            validate_read_only_root(root)
    finally:
        hidden.chmod(0o700)
