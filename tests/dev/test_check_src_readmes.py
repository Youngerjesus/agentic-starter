#!/usr/bin/env python3
"""Module README check (`scripts/dev/check_src_readmes.py`, docs/rules/repo-layout.md "모듈 README"): a fake
repository in a temporary folder passes when complete and fails for each kind of gap; the real repository passes.
Static checks only (no secrets, no model calls, no clock)."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/dev/check_src_readmes.py"


def _load():
    spec = importlib.util.spec_from_file_location("check_src_readmes", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHECK = _load()


def _module_readme(name: str, sections=CHECK.SECTIONS) -> str:
    body = [f"# {name} — 시험 모듈", ""]
    for title in sections:
        body += [f"## {title}", "", f"`src/{name}/core.py`를 본다.", ""]
    return "\n".join(body)


class CheckSrcReadmesTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs").mkdir()
        (self.root / "src").mkdir()
        (self.root / "src/__pycache__").mkdir()
        (self.root / "src/.hidden").mkdir()
        (self.root / "src/.hidden/x.py").write_text("", encoding="utf-8")
        (self.root / "src/data_only").mkdir()  # no .py: not a module
        for name in ("alpha", "beta"):
            folder = self.root / "src" / name
            folder.mkdir()
            (folder / "__init__.py").write_text("", encoding="utf-8")
            (folder / "core.py").write_text("", encoding="utf-8")
            (folder / "README.md").write_text(_module_readme(name), encoding="utf-8")
        self.write_index("`src/alpha/README.md`, `src/beta/README.md`, `docs/`, `.runtime/x/y.json`, `src/<모듈>/README.md`")

    def write_index(self, text: str) -> None:
        (self.root / "src/README.md").write_text(text + "\n", encoding="utf-8")

    def run_check(self) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = CHECK.main(["--root", str(self.root)])
        return code, out.getvalue()

    def test_complete_fake_repository_passes(self) -> None:
        code, out = self.run_check()
        self.assertEqual(code, 0, out)

    def test_missing_module_readme_fails(self) -> None:
        (self.root / "src/beta/README.md").unlink()
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("src/beta/README.md: missing", out)

    def test_backtick_path_that_does_not_exist_fails(self) -> None:
        text = _module_readme("alpha") + "\n`src/alpha/gone.py:12`와 `config/none.yaml#key`\n"
        (self.root / "src/alpha/README.md").write_text(text, encoding="utf-8")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("src/alpha/README.md: path does not exist: src/alpha/gone.py", out)
        # `config` is not an entry of this fake repository root, so that text is not taken as a path.
        self.assertNotIn("config/none.yaml", out)

    def test_module_missing_from_index_fails(self) -> None:
        self.write_index("`src/alpha/README.md`")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("src/README.md: module not indexed: src/beta/README.md", out)

    def test_empty_index_reports_each_unlisted_module(self) -> None:
        (self.root / "src/README.md").write_text("", encoding="utf-8")
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertEqual(
            out.splitlines(),
            [
                "src/README.md: module not indexed: src/alpha/README.md",
                "src/README.md: module not indexed: src/beta/README.md",
            ],
        )

    def test_missing_index_reports_only_missing_index(self) -> None:
        (self.root / "src/README.md").unlink()
        code, out = self.run_check()
        self.assertEqual(code, 1, out)
        self.assertEqual(out.splitlines(), ["src/README.md: missing"])

    def test_missing_section_fails(self) -> None:
        sections = [title for title in CHECK.SECTIONS if title != "관계"]
        (self.root / "src/alpha/README.md").write_text(_module_readme("alpha", sections), encoding="utf-8")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("src/alpha/README.md: section missing: ## 관계", out)

    def test_sections_out_of_order_fail(self) -> None:
        sections = list(CHECK.SECTIONS)
        sections[0], sections[1] = sections[1], sections[0]
        (self.root / "src/alpha/README.md").write_text(_module_readme("alpha", sections), encoding="utf-8")
        code, out = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("src/alpha/README.md: section out of order", out)

    def test_real_repository_passes(self) -> None:
        problems = CHECK.check(ROOT)
        self.assertEqual(problems, [], "\n".join(problems))


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
