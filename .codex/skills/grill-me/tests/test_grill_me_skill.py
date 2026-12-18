#!/usr/bin/env python3
from __future__ import annotations

import unittest
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]


class GrillMeSkillTest(unittest.TestCase):
    """Verifies that grill-me registers its read-only example generator and that Codex sees one grill-me copy."""

    def setUp(self) -> None:
        self.codex_skill_path = ROOT / ".codex/skills/grill-me/SKILL.md"
        self.agents_skill_dir = ROOT / ".agents/skills/grill-me"

    def test_example_generator_registration_and_execution_boundary(self) -> None:
        """Parse the actual registry and dedicated role's execution settings."""
        config_path = ROOT / ".codex/config.toml"
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
        registration = config["agents"]["grill-me-example-generator"]
        self.assertIsInstance(registration, dict)
        role_path = (config_path.parent / registration["config_file"]).resolve()
        self.assertEqual(
            role_path,
            (ROOT / ".codex/agents/grill-me-example-generator.toml").resolve(),
        )
        role = tomllib.loads(role_path.read_text(encoding="utf-8"))
        self.assertEqual(role["name"], "Grill Me Example Generator")
        self.assertEqual(role["model"], "gpt-6.2-sol")
        self.assertEqual(role["model_reasoning_effort"], "medium")
        self.assertEqual(role["sandbox_mode"], "read-only")
        self.assertIsInstance(role["developer_instructions"], str)
        self.assertTrue(role["developer_instructions"].strip())

    def test_codex_reads_a_single_grill_me_copy(self) -> None:
        """038 AC-008 (owner Q1): `.agents/skills` links only `.codex`-only skills, so it carries no grill-me copy."""
        self.assertTrue(self.codex_skill_path.exists(), f"Missing {self.codex_skill_path}")
        self.assertFalse(
            self.agents_skill_dir.exists() or self.agents_skill_dir.is_symlink(),
            f"{self.agents_skill_dir} must not duplicate the .codex skill",
        )


if __name__ == "__main__":
    unittest.main()
