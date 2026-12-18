#!/usr/bin/env python3
"""`.agents/skills` is a real folder holding only relative links
to the skills that exist only in `.codex/skills`, and `.agents/skills.json` points agy at `../.claude/skills`.
agy then sees the `.claude` version of every shared skill plus the `.codex`-only skills; Codex (which reads
`.agents/skills` and `.codex/skills`) gets the same `.codex` directory via either path. Static checks only (no secrets, no
model calls, no clock).

The expected set is computed here from `.claude/skills` and `.codex/skills`, not taken from the generator, so a new
`.codex`-only skill without a link (or a stale link) fails this test until `scripts/dev/sync_agents_skills.py` runs.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / ".agents/skills"
SCRIPT = ROOT / "scripts/dev/sync_agents_skills.py"


def _load_generator():
    spec = importlib.util.spec_from_file_location("sync_agents_skills", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _skill_names(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir() if p.is_dir() and (p / "SKILL.md").is_file()}


class AgentsSkillsLinksTest(unittest.TestCase):
    def test_folder_is_real_and_holds_only_relative_links_that_resolve(self) -> None:
        self.assertFalse(AGENTS.is_symlink(), ".agents/skills must be a real folder, not a symlink")
        self.assertTrue(AGENTS.is_dir())
        for entry in AGENTS.iterdir():
            self.assertTrue(entry.is_symlink(), f"{entry.name} is not a symlink")
            target = os.readlink(entry)
            self.assertFalse(os.path.isabs(target), f"{entry.name} -> {target} is not relative")
            self.assertTrue(entry.resolve().is_dir(), f"{entry.name} -> {target} does not resolve to a folder")

    def test_link_set_is_exactly_the_codex_only_skills(self) -> None:
        codex = ROOT / ".codex/skills"
        codex_only = _skill_names(codex) - _skill_names(ROOT / ".claude/skills")
        self.assertIn("codex-review", codex_only)
        self.assertIn("codex-agy-teamwork", codex_only)
        links = {p.name: p for p in AGENTS.iterdir()}
        self.assertEqual(set(links), codex_only)
        for name in codex_only:
            self.assertEqual(links[name].resolve(), (codex / name).resolve(), f"{name} must be the .codex version")

    def test_skills_json_points_at_claude_skills(self) -> None:
        data = json.loads((ROOT / ".agents/skills.json").read_text(encoding="utf-8"))
        self.assertEqual(data, {"entries": [{"path": "../.claude/skills"}]})

    def test_generator_reports_this_checkout_in_sync(self) -> None:
        self.assertEqual(_load_generator().sync(ROOT, check=True), 0)


class GeneratorBehaviourTest(unittest.TestCase):
    """The generator on a throwaway tree: legacy symlink replaced, stale links removed, idempotent, refuses real files."""

    def setUp(self) -> None:
        self.gen = _load_generator()
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for tree, name in [(".claude", "a"), (".claude", "b"), (".codex", "a"), (".codex", "only")]:
            (self.root / tree / "skills" / name).mkdir(parents=True)
            (self.root / tree / "skills" / name / "SKILL.md").write_text("x", encoding="utf-8")
        (self.root / ".claude/skills/_shared").mkdir()
        (self.root / ".codex/skills/_shared").mkdir()
        (self.root / ".claude/skills/notes.md").write_text("x", encoding="utf-8")
        (self.root / ".codex/skills/no-skill-md").mkdir()
        (self.root / ".agents").mkdir()
        (self.root / ".agents/skills").symlink_to("../.codex/skills")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _links(self) -> dict[str, str]:
        folder = self.root / ".agents/skills"
        return {p.name: os.readlink(p) for p in folder.iterdir()}

    def test_replaces_legacy_symlink_and_is_idempotent(self) -> None:
        self.assertEqual(self.gen.sync(self.root, check=True), 1)
        self.assertEqual(self.gen.sync(self.root, check=False), 0)
        expected = {"only": "../../.codex/skills/only"}
        self.assertFalse((self.root / ".agents/skills").is_symlink())
        self.assertEqual(self._links(), expected)
        self.assertEqual(self.gen.sync(self.root, check=True), 0)
        self.assertEqual(self.gen.sync(self.root, check=False), 0)
        self.assertEqual(self._links(), expected)

    def test_removes_earlier_claude_links_and_stale_or_wrong_links(self) -> None:
        folder = self.root / ".agents/skills"
        folder.unlink()
        folder.mkdir()
        # The earlier layout: one link per .claude skill and _shared, plus the .codex-only skills.
        for name, target in [
            ("a", "../../.claude/skills/a"),
            ("b", "../../.claude/skills/b"),
            ("_shared", "../../.claude/skills/_shared"),
            ("only", "../../.claude/skills/only"),
            ("gone", "../../.codex/skills/gone"),
        ]:
            (folder / name).symlink_to(target)
        self.assertEqual(self.gen.sync(self.root, check=True), 1)
        self.assertEqual(self.gen.sync(self.root, check=False), 0)
        self.assertEqual(self._links(), {"only": "../../.codex/skills/only"})

    def test_refuses_to_delete_real_content(self) -> None:
        self.gen.sync(self.root, check=False)
        real = self.root / ".agents/skills/local"
        real.mkdir()
        self.assertEqual(self.gen.sync(self.root, check=False), 1)
        self.assertTrue(real.is_dir())


if __name__ == "__main__":
    result = unittest.main(exit=False, verbosity=1).result
    sys.exit(0 if result.wasSuccessful() else 1)
