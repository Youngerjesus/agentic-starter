#!/usr/bin/env python3
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "init_worktree.sh"


def run(cmd: list[str], *, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        cmd,
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"command failed: {cmd}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


class InitWorktreeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not SCRIPT.exists():
            raise AssertionError(f"missing {SCRIPT.relative_to(ROOT)}")
        cls._template_tmp = tempfile.TemporaryDirectory()
        cls._template_repo = Path(cls._template_tmp.name) / "repo"
        cls._template_repo.mkdir()
        run(["git", "init", "-b", "main"], cwd=cls._template_repo)
        run(["git", "config", "user.email", "test@example.com"], cwd=cls._template_repo)
        run(["git", "config", "user.name", "Test User"], cwd=cls._template_repo)
        (cls._template_repo / "scripts").mkdir()
        shutil.copy2(SCRIPT, cls._template_repo / "scripts" / "init_worktree.sh")
        os.chmod(cls._template_repo / "scripts" / "init_worktree.sh", 0o755)
        (cls._template_repo / "scripts" / "verify").write_text(
            "#!/usr/bin/env bash\nexit 0\n",
            encoding="utf-8",
        )
        os.chmod(cls._template_repo / "scripts" / "verify", 0o755)
        run(["git", "add", "scripts"], cwd=cls._template_repo)
        run(["git", "commit", "-m", "initial"], cwd=cls._template_repo)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._template_tmp.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name) / "repo"
        shutil.copytree(self._template_repo, self.base, symlinks=True)

    def call_script(self, target: Path, *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return run(
            [str(self.base / "scripts" / "init_worktree.sh"), str(target)],
            cwd=cwd or Path(self.tmp.name),
            check=False,
        )

    def test_rejects_main_worktree_as_sequence_target(self) -> None:
        result = self.call_script(self.base)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("main worktree", result.stderr)

    def test_accepts_isolated_sequence_worktree_from_external_cwd(self) -> None:
        target = Path(self.tmp.name) / "sequence-worktree"
        run(["git", "worktree", "add", "-b", "claude/sequence-worktree", str(target)], cwd=self.base)
        result = self.call_script(target, cwd=Path(self.tmp.name))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("worktree setup ok", result.stdout)

    def test_rejects_worktree_missing_required_verify_entrypoint(self) -> None:
        run(["git", "checkout", "-b", "without-verify"], cwd=self.base)
        (self.base / "scripts" / "verify").unlink()
        run(["git", "add", "-u", "scripts/verify"], cwd=self.base)
        run(["git", "commit", "-m", "remove verify"], cwd=self.base)
        run(["git", "checkout", "main"], cwd=self.base)
        target = Path(self.tmp.name) / "missing-verify-worktree"
        run(["git", "worktree", "add", str(target), "without-verify"], cwd=self.base)
        result = self.call_script(target)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("scripts/verify", result.stderr)

    def test_rejects_worktree_with_tracked_data_symlink(self) -> None:
        run(["git", "checkout", "-b", "tracked-data-link"], cwd=self.base)
        (self.base / "data").symlink_to(self.base / "data", target_is_directory=True)
        run(["git", "add", "data"], cwd=self.base)
        run(["git", "commit", "-m", "add unsafe data link"], cwd=self.base)
        run(["git", "checkout", "main"], cwd=self.base)

        target = Path(self.tmp.name) / "tracked-data-link-worktree"
        run(["git", "worktree", "add", str(target), "tracked-data-link"], cwd=self.base)
        result = self.call_script(target)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must not track data as a symbolic link", result.stderr)

    def test_rejects_head_data_symlink_after_staged_deletion_and_preserves_real_data(self) -> None:
        run(["git", "checkout", "-b", "head-data-link"], cwd=self.base)
        (self.base / "data").symlink_to(self.base / "data", target_is_directory=True)
        run(["git", "add", "data"], cwd=self.base)
        run(["git", "commit", "-m", "add unsafe data link"], cwd=self.base)
        run(["git", "checkout", "main"], cwd=self.base)

        target = Path(self.tmp.name) / "head-data-link-worktree"
        run(["git", "worktree", "add", str(target), "head-data-link"], cwd=self.base)
        (target / "data").unlink()
        run(["git", "add", "-u", "--", "data"], cwd=target)
        sentinel = target / "data" / "historical" / "sentinel"
        sentinel.parent.mkdir(parents=True)
        sentinel.write_text("preserve me\n", encoding="utf-8")

        result = self.call_script(target)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("HEAD must not track data as a symbolic link", result.stderr)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserve me\n")

    def test_rejects_worktree_with_untracked_data_symlink(self) -> None:
        target = Path(self.tmp.name) / "untracked-data-link-worktree"
        run(["git", "worktree", "add", "-b", "claude/untracked-data-link", str(target)], cwd=self.base)
        (target / "data").symlink_to(target / "data", target_is_directory=True)

        result = self.call_script(target)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("data path must be a real directory, not a symbolic link", result.stderr)

    def test_preserves_real_data_directory_across_repeated_preflight(self) -> None:
        target = Path(self.tmp.name) / "real-data-worktree"
        run(["git", "worktree", "add", "-b", "claude/real-data", str(target)], cwd=self.base)
        sentinel = target / "data" / "historical" / "sentinel"
        sentinel.parent.mkdir(parents=True)
        sentinel.write_text("preserve me\n", encoding="utf-8")

        first = self.call_script(target)
        second = self.call_script(target)

        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertFalse((target / "data").is_symlink())
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserve me\n")

    def test_links_historical_data_directory_from_primary_worktree(self) -> None:
        primary_historical = self.base / "data" / "historical"
        primary_historical.mkdir(parents=True)
        (primary_historical / "sample.parquet").write_text("dummy", encoding="utf-8")

        target = Path(self.tmp.name) / "auto-link-worktree"
        run(["git", "worktree", "add", "-b", "claude/auto-link", str(target)], cwd=self.base)

        result = self.call_script(target)
        self.assertEqual(result.returncode, 0, result.stderr)

        target_historical = target / "data" / "historical"
        self.assertTrue(target_historical.is_symlink())
        self.assertEqual(target_historical.resolve(), primary_historical.resolve())
        self.assertEqual((target_historical / "sample.parquet").read_text(encoding="utf-8"), "dummy")

        # Verify idempotency
        second = self.call_script(target)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertTrue(target_historical.is_symlink())


def main() -> int:
    import concurrent.futures
    import sys

    InitWorktreeTest.setUpClass()
    try:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(InitWorktreeTest)
        tests = list(suite)
        failures: list[str] = []

        def run_one(test: unittest.TestCase) -> unittest.TestResult:
            result = unittest.TestResult()
            test.run(result)
            return result

        workers = min(8, max(1, os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            for test, result in zip(tests, executor.map(run_one, tests)):
                if not result.wasSuccessful():
                    for failure in result.failures + result.errors:
                        failures.append(f"{test}: {failure[1]}")
        if failures:
            for f in failures:
                print(f, file=sys.stderr)
            return 1
    finally:
        InitWorktreeTest.tearDownClass()
    print("worktree preflight verification passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
