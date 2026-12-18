#!/usr/bin/env python3
from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]


class RequirementClarifierReviewObligationsTest(unittest.TestCase):
    """Verifies that Codex sees one requirement-clarifier SKILL.md: `.agents/skills` must not carry a second copy.

    038 AC-008 (owner Q1): agy reads the `.claude` version through `.agents/skills.json`, and `.agents/skills` links
    only the `.codex`-only skills, so Codex reads this skill from `.codex/skills` alone.
    """

    def setUp(self) -> None:
        self.codex_skill_path = ROOT / ".codex/skills/requirement-clarifier/SKILL.md"
        self.agents_skill_dir = ROOT / ".agents/skills/requirement-clarifier"

    def test_codex_reads_a_single_copy(self) -> None:
        self.assertTrue(
            self.codex_skill_path.exists(),
            f"Missing {self.codex_skill_path}",
        )
        self.assertFalse(
            self.agents_skill_dir.exists() or self.agents_skill_dir.is_symlink(),
            f"{self.agents_skill_dir} must not duplicate the .codex skill",
        )


if __name__ == "__main__":
    unittest.main()
