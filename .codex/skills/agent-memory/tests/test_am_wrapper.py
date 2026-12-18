"""The Codex wrapper must exec the canonical .claude CLI (no copy of the package here)."""

from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
WRAPPER = HERE.parent / "scripts" / "am"
CANONICAL = HERE.parents[3] / ".claude" / "skills" / "agent-memory" / "scripts" / "am"


def test_wrapper_targets_canonical_cli():
    assert CANONICAL.is_file() and CANONICAL.stat().st_mode & 0o111
    assert WRAPPER.stat().st_mode & 0o111
    assert not (HERE.parent / "agent_memory").exists()


def test_wrapper_requires_an_explicit_installation(monkeypatch):
    monkeypatch.delenv("AGENT_MEMORY_SKILL_DIR", raising=False)
    result = subprocess.run([str(WRAPPER), "map"], capture_output=True, text=True, timeout=10)
    assert result.returncode == 69 and "AGENT_MEMORY_SKILL_DIR" in result.stderr


def test_wrapper_forwards_arguments_to_external_installation(tmp_path, monkeypatch):
    (tmp_path / "agent_memory").mkdir()
    (tmp_path / "agent_memory/__init__.py").touch()
    (tmp_path / "scripts").mkdir()
    cli = tmp_path / "scripts/am"
    cli.write_text('#!/bin/bash\nprintf "%s\\n" "$@"\n')
    cli.chmod(0o700)
    monkeypatch.setenv("AGENT_MEMORY_SKILL_DIR", str(tmp_path))
    result = subprocess.run([str(WRAPPER), "search", "two words"], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0 and result.stdout.splitlines() == ["search", "two words"]
