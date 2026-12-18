"""Packaging smoke checks only; runtime tests own semantic acceptance."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import yaml

ROOT_DIR = Path(__file__).resolve().parents[4]

CLAUDE_SKILL_PATH = ROOT_DIR / ".claude" / "skills" / "claude-review" / "SKILL.md"
RUNNER_SCRIPT_PATH = ROOT_DIR / ".claude" / "skills" / "claude-review" / "scripts" / "runner.py"
CLASSIFIER_SCRIPT_PATH = ROOT_DIR / ".claude" / "skills" / "claude-review" / "scripts" / "classifier.py"
CLASSIFIER_TEST_PATH = ROOT_DIR / ".claude" / "skills" / "claude-review" / "tests" / "test_risk_classifier.py"


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        raise ValueError("File does not start with YAML frontmatter delimiter '---'")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("File does not contain closing YAML frontmatter delimiter '---'")
    data = yaml.safe_load(parts[1])
    return data or {}


def test_skill_file_exists():
    """The Claude Code skill definition lives under .claude/skills."""
    assert CLAUDE_SKILL_PATH.is_file(), f"Missing {CLAUDE_SKILL_PATH}"


def test_yaml_frontmatter_structure():
    """Validate the YAML frontmatter name field."""
    text = CLAUDE_SKILL_PATH.read_text(encoding="utf-8")
    frontmatter = parse_frontmatter(text)

    assert frontmatter.get("name") == "claude-review", "Skill name must be 'claude-review'"
    assert frontmatter.get("description"), "Skill description must be non-empty"


def test_executable_runner_command():
    """Packaging smoke: runner exists and exposes the intended entry surface."""
    assert RUNNER_SCRIPT_PATH.is_file(), f"Missing runner script at {RUNNER_SCRIPT_PATH}"

    res = subprocess.run(
        [sys.executable, str(RUNNER_SCRIPT_PATH), "--help"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert res.returncode == 0, f"runner.py --help failed with stderr: {res.stderr}"
    assert "External headless Claude review adapter" in res.stdout
    assert "review_request" in res.stdout
    assert "--force" not in res.stdout


def test_superseded_diff_risk_classifier_is_not_packaged() -> None:
    """Packaging smoke: removed review-trigger semantics cannot be imported accidentally."""
    assert not CLASSIFIER_SCRIPT_PATH.exists()
    assert not CLASSIFIER_TEST_PATH.exists()
