"""CLAUDE.md and AGENTS.md are one guidance text read by two tools, so they must stay byte-identical."""

from __future__ import annotations

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class AgentGuidanceParityTest(unittest.TestCase):
    def test_claude_and_agents_guidance_are_byte_identical(self) -> None:
        claude = (ROOT / "CLAUDE.md").read_bytes()
        agents = (ROOT / "AGENTS.md").read_bytes()
        self.assertEqual(
            claude,
            agents,
            "AGENTS.md drifted from CLAUDE.md; edit CLAUDE.md and copy it to AGENTS.md",
        )


if __name__ == "__main__":
    unittest.main()
