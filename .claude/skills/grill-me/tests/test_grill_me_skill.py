#!/usr/bin/env python3
from __future__ import annotations

import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[4]
AGENTS_DIR = ROOT / ".claude/agents"
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}


def read_agent(role: str) -> dict:
    """Parse .claude/agents/<role>.md: YAML frontmatter plus the prompt body."""
    path = AGENTS_DIR / f"{role}.md"
    text = path.read_text(encoding="utf-8")
    header, separator, body = text.removeprefix("---\n").partition("\n---\n")
    if not text.startswith("---\n") or not separator:
        raise AssertionError(f"{path} must start with a closed YAML frontmatter block")
    agent = yaml.safe_load(header)
    agent["prompt"] = body.strip()
    return agent


def is_read_only(agent: dict) -> bool:
    if "tools" in agent:
        return not WRITE_TOOLS & {tool.strip() for tool in agent["tools"].split(",")}
    disallowed = {tool.strip() for tool in agent.get("disallowedTools", "").split(",")}
    return WRITE_TOOLS <= disallowed


class GrillMeSkillTest(unittest.TestCase):
    """Verifies that grill-me registers its read-only example generator."""

    def test_example_generator_registration_and_execution_boundary(self) -> None:
        """Parse the dedicated subagent file and its execution settings."""
        role_path = AGENTS_DIR / "grill-me-example-generator.md"
        self.assertTrue(role_path.is_file(), f"Missing {role_path}")
        role = read_agent("grill-me-example-generator")
        self.assertEqual(role["name"], "grill-me-example-generator")
        self.assertEqual(role["model"], "opus")
        self.assertEqual(role["effort"], "medium")
        self.assertTrue(is_read_only(role))
        self.assertTrue(role["prompt"])


if __name__ == "__main__":
    unittest.main()
