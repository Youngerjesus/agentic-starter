#!/usr/bin/env python3
from __future__ import annotations

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "skillpack_harvest.py"
SPEC = spec_from_file_location("skillpack_harvest", SCRIPT)
assert SPEC and SPEC.loader
MODULE = module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PrivacyLintTest(unittest.TestCase):
    def lint(self, text: str) -> list[dict[str, str]]:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            path = source / "SKILL.md"
            path.write_text(text, encoding="utf-8")
            return MODULE.lint_files([path], source)

    def test_hex_colors_are_not_channel_findings(self) -> None:
        self.assertEqual(self.lint("hero `#D67354`, shade #A9553B, short #fff, alpha #0B84F3cc"), [])

    def test_channel_after_a_hex_color_is_still_found(self) -> None:
        findings = self.lint("color #D67354, then post in #team-video")
        self.assertEqual([f["match"] for f in findings], ["#team-video"])

    def test_machine_paths_and_emails_are_found(self) -> None:
        matches = {f["match"] for f in self.lint("see /Users/someone/x and mail a@b.io")}
        self.assertEqual(matches, {"/Users/", "a@b.io"})


if __name__ == "__main__":
    unittest.main()
