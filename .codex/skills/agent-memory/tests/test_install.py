"""Exercise both hosts without a real external package, credentials, or database."""

from pathlib import Path
import subprocess

import pytest


REPO = Path(__file__).resolve().parents[4]


def run(host, *args):
    script = REPO / f".{host}/skills/agent-memory/scripts/install"
    return subprocess.run([str(script), *args], text=True, capture_output=True, timeout=10)


@pytest.fixture
def skill(tmp_path, monkeypatch):
    root = tmp_path / "external skill"
    for path in ("agent_memory/__init__.py", "agent_memory/__main__.py", "agent_memory/install.py",
                 "requirements.txt", "SKILL.md", "scripts/am"):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).touch()
    cli = root / "scripts/am"
    cli.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$AGENT_MEMORY_SKILL_DIR/calls"\nexit 17\n')
    cli.chmod(0o700)
    monkeypatch.setenv("AGENT_MEMORY_SKILL_DIR", str(root))
    monkeypatch.setenv("AGENT_MEMORY_HOME", str(tmp_path / "runtime"))
    return root


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_only_explicit_apply_executes_installer(host, skill):
    for args in ([], ["--check"], ["--help"]):
        assert run(host, *args).returncode == 0
    assert run(host, "--apply", "--check").returncode != 0
    assert run(host, "--app").returncode != 0
    assert not (skill / "calls").exists()
    assert run(host, "--apply").returncode == 17
    assert (skill / "calls").read_text().splitlines() == ["install", "--json"]


def test_rejects_incomplete_package_and_repository_paths(skill, monkeypatch):
    (skill / "requirements.txt").unlink()
    assert run("claude", "--apply").returncode == 69
    (skill / "requirements.txt").touch()
    monkeypatch.setenv("AGENT_MEMORY_HOME", str(REPO / ".runtime"))
    assert run("codex", "--apply").returncode == 69
    monkeypatch.delenv("AGENT_MEMORY_SKILL_DIR")
    assert run("claude").returncode == 69
    assert not (skill / "calls").exists()
