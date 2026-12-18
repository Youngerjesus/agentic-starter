from __future__ import annotations

from pathlib import Path
import yaml


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise ValueError("Skill file must begin with YAML frontmatter")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise ValueError("Skill file must close YAML frontmatter")
    return dict(
        line.split(": ", 1)
        for line in text[4:end].splitlines()
        if ": " in line
    )


def load_agent(path: Path) -> dict:
    """Parse a Claude Code subagent file: YAML frontmatter plus the system-prompt body."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ValueError(f"{path} must begin with YAML frontmatter")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise ValueError(f"{path} must close YAML frontmatter")
    agent = yaml.safe_load(text[4:end])
    if not isinstance(agent, dict):
        raise ValueError(f"{path} frontmatter must be a mapping")
    agent["body"] = text[end + 5:].strip()
    return agent


def test_discoverable_metadata_and_role_registration_parse() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (repo_root / '.claude/skills/claude-agy-teamwork/SKILL.md').read_text()
    assert parse_frontmatter(skill)['name'] == 'claude-agy-teamwork'
    role = load_agent(repo_root / '.claude/agents/claude-agy-task-orchestrator.md')
    assert role['name'] == 'claude-agy-task-orchestrator'
    assert role['description']


def test_skill_owns_runtime_package_and_tests() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill_root = repo_root / ".claude" / "skills" / "claude-agy-teamwork"

    assert (skill_root / "scripts" / "claude_agy_teamwork" / "cli.py").is_file()
    assert (skill_root / "tests" / "test_skill_packaging.py").is_file()
    assert not (repo_root / "src" / "claude_agy_teamwork").exists()
    assert not (repo_root / "tests" / "claude_agy_teamwork").exists()


def test_solver_and_advisor_role_frontmatter() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    solver = load_agent(repo_root / ".claude/agents/claude-agy-solver.md")
    astra = load_agent(repo_root / ".claude/agents/astra-strategic-advisor.md")
    assert solver["name"] == "claude-agy-solver"
    assert solver["model"] == "opus"
    assert solver["effort"] == "medium"
    assert astra["model"] == "fable"
    assert astra["effort"] == "high"
    assert {"Edit", "Write", "NotebookEdit"}.isdisjoint(
        item.strip() for item in astra["tools"].split(",")
    )
    assert solver["agy_provider_dispatch_eligible"] is False


def test_no_watchdog_subagent_is_registered() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    assert not list((repo_root / ".claude" / "agents").glob("*watchdog*.md"))


def test_task_orchestrator_role_registration_is_valid_agent_frontmatter() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    role = load_agent(repo_root / '.claude/agents/claude-agy-task-orchestrator.md')
    assert role['name'] == 'claude-agy-task-orchestrator'
    assert role['model'] == 'opus'
    assert role['effort'] == 'medium'
    assert role['agy_provider_dispatch_eligible'] is False
