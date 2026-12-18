#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "worktree_path_policy.py"


import contextlib
import io
import os
from importlib.machinery import SourceFileLoader

POLICY_MODULE = SourceFileLoader("worktree_path_policy", str(SCRIPT)).load_module()


def run_policy(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    old_cwd = Path.cwd()
    target_cwd = cwd or ROOT
    stdout = io.StringIO()
    stderr = io.StringIO()
    code = 0
    try:
        os.chdir(target_cwd)
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = POLICY_MODULE.main(list(args))
            except SystemExit as exc:
                code = exc.code if isinstance(exc.code, int) else 1
    finally:
        os.chdir(old_cwd)
    return subprocess.CompletedProcess(list(args), code, stdout.getvalue(), stderr.getvalue())


def payload(result: subprocess.CompletedProcess[str]) -> dict:
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"stdout is not JSON:\n{result.stdout}\nstderr:\n{result.stderr}") from exc


def git(cmd: list[str], cwd: Path) -> None:
    subprocess.run(["git", *cmd], cwd=cwd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


class WorktreePathPolicyTest(unittest.TestCase):
    def test_derives_claude_default_container_path_from_explicit_repo_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "claude"
            repo_root.mkdir()
            result = run_policy(
                "derive",
                "028-worktree-container-path-policy",
                "--repo-root",
                str(repo_root),
                "--format",
                "json",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            data = payload(result)
            self.assertEqual(data["status"], "ok")
            self.assertEqual(data["project_id"], "claude")
            self.assertEqual(data["selected_by"], "agent_default_policy")
            self.assertFalse(data["user_confirmation_required"])
            self.assertFalse(data["deviation_record_required"])
            self.assertEqual(data["path_state"], "default_container")
            self.assertEqual(
                Path(data["container_path"]),
                (repo_root.parent / "claude-worktree").resolve(),
            )
            self.assertEqual(
                Path(data["task_worktree_path"]),
                (repo_root.parent / "claude-worktree" / "028-worktree-container-path-policy").resolve(),
            )

    def test_create_container_creates_only_container_not_sequence_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "sample"
            repo_root.mkdir()
            result = run_policy(
                "derive",
                "sequence-a",
                "--repo-root",
                str(repo_root),
                "--create-container",
                "--format",
                "json",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            data = payload(result)
            self.assertTrue(data["container_created"])
            self.assertTrue((repo_root.parent / "sample-worktree").is_dir())
            self.assertFalse((repo_root.parent / "sample-worktree" / "sequence-a").exists())

    def test_derivation_is_stable_from_external_cwd_and_subdir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "demo"
            subdir = repo_root / "nested"
            subdir.mkdir(parents=True)
            subprocess.run(["git", "init", "-b", "main"], cwd=repo_root, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            external_cwd = Path(tmp) / "elsewhere"
            external_cwd.mkdir()
            result = run_policy(
                "derive",
                "sequence-a",
                "--repo-root",
                str(repo_root),
                "--format",
                "json",
                cwd=external_cwd,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(payload(result)["task_worktree_path"]), (repo_root.parent / "demo-worktree" / "sequence-a").resolve())
            subdir_result = run_policy(
                "derive",
                "sequence-a",
                "--repo-root",
                str(subdir),
                "--format",
                "json",
            )
            self.assertEqual(subdir_result.returncode, 0, subdir_result.stderr)
            self.assertEqual(Path(payload(subdir_result)["task_worktree_path"]), (repo_root.parent / "demo-worktree" / "sequence-a").resolve())

    def test_ambiguous_repo_already_inside_worktree_container_stops(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "demo-worktree" / "sequence-a"
            repo_root.mkdir(parents=True)
            result = run_policy(
                "derive",
                "task-b",
                "--repo-root",
                str(repo_root),
                "--format",
                "json",
            )
            self.assertNotEqual(result.returncode, 0)
            data = payload(result)
            self.assertEqual(data["status"], "stop")
            self.assertEqual(data["path_state"], "ambiguous_container_root")
            self.assertEqual(data["action"], "provide_explicit_path")

    def test_linked_worktree_uses_primary_worktree_from_git_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "demo"
            linked = Path(tmp) / "demo-worktree" / "existing-sequence"
            repo_root.mkdir()
            git(["init", "-b", "main"], repo_root)
            git(["config", "user.email", "test@example.com"], repo_root)
            git(["config", "user.name", "Test User"], repo_root)
            git(["commit", "--allow-empty", "-m", "initial"], repo_root)
            git(["worktree", "add", "-b", "claude/existing-sequence", str(linked)], repo_root)
            result = run_policy(
                "derive",
                "next-sequence",
                "--repo-root",
                str(linked),
                "--format",
                "json",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            data = payload(result)
            self.assertEqual(data["project_id"], "demo")
            self.assertEqual(Path(data["repo_root"]), repo_root.resolve())
            self.assertEqual(Path(data["task_worktree_path"]), (repo_root.parent / "demo-worktree" / "next-sequence").resolve())

    def test_existing_sequence_path_returns_collision_action(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "demo"
            existing = Path(tmp) / "demo-worktree" / "sequence-a"
            existing.mkdir(parents=True)
            repo_root.mkdir()
            result = run_policy(
                "derive",
                "sequence-a",
                "--repo-root",
                str(repo_root),
                "--format",
                "json",
            )
            self.assertNotEqual(result.returncode, 0)
            data = payload(result)
            self.assertEqual(data["status"], "stop")
            self.assertEqual(data["path_state"], "target_exists")
            self.assertEqual(data["action"], "choose_unique_name_or_block")

    def test_classifies_direct_parent_sibling_as_agent_deviation_but_user_path_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "demo"
            repo_root.mkdir()
            direct_sibling = repo_root.parent / "sequence-a"
            agent_result = run_policy(
                "classify",
                str(direct_sibling),
                "--repo-root",
                str(repo_root),
                "--selected-by",
                "agent_default_policy",
                "--format",
                "json",
            )
            self.assertEqual(agent_result.returncode, 2, agent_result.stderr)
            agent_data = payload(agent_result)
            self.assertEqual(agent_data["status"], "deviation")
            self.assertEqual(agent_data["path_state"], "direct_parent_sibling")
            self.assertEqual(agent_data["action"], "ask_user_and_record_deviation")
            self.assertTrue(agent_data["user_confirmation_required"])

            user_result = run_policy(
                "classify",
                str(direct_sibling),
                "--repo-root",
                str(repo_root),
                "--selected-by",
                "user_provided",
                "--format",
                "json",
            )
            self.assertEqual(user_result.returncode, 0, user_result.stderr)
            user_data = payload(user_result)
            self.assertEqual(user_data["status"], "ok")
            self.assertEqual(user_data["path_state"], "direct_parent_sibling")
            self.assertFalse(user_data["user_confirmation_required"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
