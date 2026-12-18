"""Read-only boundary of the gpt-api backend's workspace tools (no network, no real git)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

import gpt_api_tools  # noqa: E402
from gpt_api_tools import ReadOnlyWorkspace  # noqa: E402


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def handler():\n    return 'needle'\n", encoding="utf-8")
    (root / ".env").write_text("OPENAI_API_KEY=sk-live-should-never-leak-000000\n", encoding="utf-8")
    (root / "deploy.pem").write_text("needle in a pem\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[remote] url=https://token@example.com\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("needle outside\n", encoding="utf-8")
    os.symlink(outside, root / "escape.txt")
    os.symlink(tmp_path, root / "escape_dir")
    return root


def test_read_file_returns_numbered_line_range(workspace: Path) -> None:
    status, output = ReadOnlyWorkspace(workspace).call("read_file", json.dumps({"path": "src/app.py", "start_line": 2}))
    assert status == "ok"
    assert output.splitlines() == ["src/app.py (lines 2-2 of 2)", "2\t    return 'needle'"]


@pytest.mark.parametrize("path", ["../outside.txt", "escape.txt", "escape_dir/outside.txt", "/etc/hosts"])
def test_paths_outside_the_workspace_are_refused_including_symlinks(workspace: Path, path: str) -> None:
    status, output = ReadOnlyWorkspace(workspace).call("read_file", {"path": path})
    assert status == "refused"
    assert "outside the reviewed workspace" in output
    assert "needle outside" not in output


@pytest.mark.parametrize("path", [".env", "deploy.pem", ".git/config", "./src/../.env"])
def test_secret_files_and_git_internals_are_refused(workspace: Path, path: str) -> None:
    status, output = ReadOnlyWorkspace(workspace).call("read_file", {"path": path})
    assert status == "refused"
    assert "sk-live" not in output and "token@" not in output


def test_listing_and_grep_skip_secret_files_and_symlink_escapes(workspace: Path) -> None:
    tools = ReadOnlyWorkspace(workspace)
    status, listing = tools.call("list_dir", {})
    assert status == "ok"
    assert ".env" not in listing.split("\n") and "deploy.pem" not in listing and ".git/" not in listing
    status, hits = tools.call("grep", {"pattern": "needle"})
    assert status == "ok"
    assert hits.splitlines() == ["src/app.py:2:    return 'needle'"]


def test_grep_regex_and_bad_regex(workspace: Path) -> None:
    tools = ReadOnlyWorkspace(workspace)
    assert tools.call("grep", {"pattern": r"def \w+", "regex": True})[1] == "src/app.py:1:def handler():"
    status, output = tools.call("grep", {"pattern": "(", "regex": True})
    assert status == "error" and "error" in output


def test_tool_output_is_redacted_by_the_sanitizer_and_scrub(workspace: Path) -> None:
    (workspace / "config.py").write_text('API_KEY = "abcdefghijklmnopqrstuvwx"\nother = "k-123"\n', encoding="utf-8")
    tools = ReadOnlyWorkspace(workspace, scrub=lambda text: text.replace("k-123", "[SCRUBBED]"))
    status, output = tools.call("read_file", {"path": "config.py"})
    assert status == "ok"
    assert "abcdefghijklmnopqrstuvwx" not in output and "[REDACTED_SECRET]" in output
    assert "[SCRUBBED]" in output


def test_unknown_tool_and_malformed_arguments(workspace: Path) -> None:
    tools = ReadOnlyWorkspace(workspace)
    assert tools.call("write_file", {"path": "x"})[0] == "refused"
    assert tools.call("read_file", "{not json")[0] == "error"
    assert tools.call("read_file", {"path": "src/app.py", "mode": "w"})[0] == "error"


def test_git_runs_only_whitelisted_read_only_arguments(workspace: Path) -> None:
    calls: list[list[str]] = []
    secret_diff = (
        "diff --git a/.env b/.env\n--- a/.env\n+++ b/.env\n+OPENAI_API_KEY=sk-live-should-never-leak-000000\n"
        "diff --git a/src/app.py b/src/app.py\n--- a/src/app.py\n+++ b/src/app.py\n+    return 'needle'\n"
    )

    oids = {"main^{commit}": "a" * 40, "HEAD^{commit}": "b" * 40}

    def fake_git(args: list[str], cwd: str, timeout_s: float):
        calls.append(args)
        if args[0] == "status":
            return 0, " M src/app.py\n?? .env\n", ""
        if args[0] == "rev-parse":
            return 0, oids[args[-1]] + "\n", ""
        if args[0] == "cat-file":
            return 0, "commit\n", ""
        return 0, secret_diff if args[0] == "diff" else "abc123 first\n", ""

    tools = ReadOnlyWorkspace(workspace, git_runner=fake_git)
    status, output = tools.call("git_diff", {"revision": "main...HEAD", "paths": ["src/app.py"]})
    assert status == "ok"
    assert "sk-live" not in output and "src/app.py" in output and "filtered out 1" in output
    assert calls[-5:] == [
        ["rev-parse", "--verify", "--quiet", "--end-of-options", "main^{commit}"],
        ["cat-file", "-t", "a" * 40],
        ["rev-parse", "--verify", "--quiet", "--end-of-options", "HEAD^{commit}"],
        ["cat-file", "-t", "b" * 40],
        ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/",
         f"{'a' * 40}...{'b' * 40}", "--", "src/app.py"],
    ]
    assert tools.call("git_diff", {"revision": "main.."})[0] == "ok"
    assert calls[-1][6] == "a" * 40 + ".."
    assert tools.call("git_status", {}) == ("ok", " M src/app.py")
    assert tools.call("git_log", {"max_count": 999})[0] == "ok"
    assert calls[-1][:5] == ["log", "--oneline", "--no-decorate", "--no-color", "--max-count=50"]

    before = len(calls)
    for revision in ("--output=/tmp/pwned", "-c", "--ext-diff", "HEAD --output=x", "HEAD:server.pem",
                     "HEAD~1:a.pem..HEAD:README.md", "main....HEAD"):
        assert tools.call("git_diff", {"revision": revision})[0] == "refused"
    assert tools.call("git_diff", {"paths": ["../outside.txt"]})[0] == "refused"
    assert tools.call("git_diff", {"paths": "--output=x"})[0] == "refused"
    assert tools.call("git_status", {"args": ["-c", "core.pager=sh"]})[0] == "error"
    assert len(calls) == before


def test_git_failures_are_reported_without_running_anything_else(workspace: Path) -> None:
    tools = ReadOnlyWorkspace(workspace,
                              git_runner=lambda args, cwd, timeout_s: (128, "", "fatal: not a git repository"))
    status, output = tools.call("git_status", {})
    assert status == "refused" and "not a git repository" in output


@pytest.mark.parametrize("rev_parse, cat_file", [
    ((0, "c" * 40 + "\n", ""), (0, "blob\n", "")),  # resolves, but to a blob (e.g. loose reflog parsing)
    ((0, "c" * 40 + "\n", ""), (128, "", "fatal: bad object")),
    ((0, "HEAD\n", ""), (0, "commit\n", "")),  # not an object id
    ((1, "", ""), (0, "commit\n", "")),
])
def test_a_revision_that_is_not_a_verified_commit_never_reaches_git_diff(workspace: Path, rev_parse, cat_file) -> None:
    calls: list[list[str]] = []

    def fake_git(args: list[str], cwd: str, timeout_s: float):
        calls.append(args)
        return {"rev-parse": rev_parse, "cat-file": cat_file}.get(args[0], (0, "secret body", ""))

    status, output = ReadOnlyWorkspace(workspace, git_runner=fake_git).call("git_diff", {"revision": "HEAD@{1}"})
    assert status == "refused" and "is not a commit" in output and "secret body" not in output
    assert all(args[0] != "diff" for args in calls)


def test_git_timeout_is_capped_by_the_overall_deadline(workspace: Path, monkeypatch) -> None:
    timeouts: list[float] = []

    def fake_git(args: list[str], cwd: str, timeout_s: float):
        timeouts.append(timeout_s)
        return 0, "", ""

    now = [100.0]
    tools = ReadOnlyWorkspace(workspace, git_runner=fake_git, clock=lambda: now[0])
    tools.call("git_status", {})
    tools.call("git_status", {}, deadline=1000.0)
    tools.call("git_status", {}, deadline=105.0)
    tools.call("git_status", {}, deadline=100.2)
    assert timeouts == [20.0, 20.0, 5.0, 1.0]

    def expire(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(gpt_api_tools.subprocess, "run", expire)
    assert gpt_api_tools._run_git(["status"], str(workspace), 5.0) == (124, "", "git timed out after 5.0s")


def test_extra_file_and_guidance_root_are_readable(tmp_path: Path, workspace: Path) -> None:
    guidance = tmp_path / "guidance"
    guidance.mkdir()
    (guidance / "guide.md").write_text("guide\n", encoding="utf-8")
    patch = tmp_path / "bundle" / "sanitized_diff.patch"
    patch.parent.mkdir()
    patch.write_text("diff\n", encoding="utf-8")
    tools = ReadOnlyWorkspace(workspace, extra_roots=[guidance], extra_files=[patch])
    assert tools.call("read_file", {"path": str(guidance / "guide.md")})[0] == "ok"
    assert tools.call("read_file", {"path": str(patch)})[0] == "ok"
    assert tools.call("read_file", {"path": str(patch.parent / "other.txt")})[0] == "refused"


@pytest.mark.parametrize("path", [".GIT/config", ".Git/config", "DEPLOY.PEM", ".ENV"])
def test_git_and_secret_names_are_refused_in_any_case(workspace: Path, path: str) -> None:
    tools = ReadOnlyWorkspace(workspace)
    status, output = tools.call("read_file", {"path": path})
    assert status == "refused" and "token@" not in output and "sk-live" not in output
    assert tools.call("grep", {"pattern": "token", "path": ".GIT"})[0] == "refused"


def test_walks_skip_git_dirs_in_any_case(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "pkg" / ".Git").mkdir(parents=True)
    (root / "pkg" / ".Git" / "config").write_text("token@example\n", encoding="utf-8")
    (root / "pkg" / "a.txt").write_text("token here\n", encoding="utf-8")
    tools = ReadOnlyWorkspace(root)
    assert tools.call("grep", {"pattern": "token"})[1] == "pkg/a.txt:1:token here"
    assert ".Git/" not in tools.call("list_dir", {"path": "pkg"})[1]


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
                   cwd=root, check=True, capture_output=True)


@pytest.fixture()
def secret_repo(tmp_path: Path) -> Path:
    """Commit 1 adds server.pem and README.md; commit 2 renames server.pem to notes.txt and edits it."""
    root = tmp_path / "gitrepo"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "diff.noprefix", "true")
    git(root, "config", "diff.mnemonicPrefix", "true")
    body = "".join(f"PRIVATE-KEY-LINE-{i}\n" for i in range(8))
    (root / "server.pem").write_text(body, encoding="utf-8")
    (root / "README.md").write_text("readme v1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "one")
    (root / "server.pem").rename(root / "notes.txt")
    (root / "notes.txt").write_text(body + "PRIVATE-KEY-LINE-extra\n", encoding="utf-8")
    (root / "README.md").write_text("readme v2\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "two")
    return root


def test_git_diff_never_returns_secret_bodies_from_a_real_repo(secret_repo: Path) -> None:
    tools = ReadOnlyWorkspace(secret_repo)
    for revision in ("HEAD~1:server.pem..HEAD:README.md", "HEAD:server.pem", "HEAD^{tree}", "nonexistent"):
        status, output = tools.call("git_diff", {"revision": revision})
        assert status == "refused" and "PRIVATE-KEY" not in output, revision
    # noprefix + mnemonicPrefix in the repo config, and a rename whose old side is the secret name.
    status, output = tools.call("git_diff", {"revision": "HEAD~1"})
    assert status == "ok" and "PRIVATE-KEY" not in output
    assert "readme v2" in output and "filtered out 1" in output
    status, stat = tools.call("git_diff", {"revision": "HEAD~1", "stat_only": True})
    assert status == "ok" and "server.pem" not in stat and "README.md" in stat


def test_diff_filter_reads_headers_only_before_the_first_hunk() -> None:
    diff = ("diff --git a/q.sql b/q.sql\n--- a/q.sql\n+++ b/q.sql\n@@ -1 +0,0 @@\n--- secret note\n"
            "diff --git a/x b/.GIT/config\n--- a/x\n+++ b/.GIT/config\n@@ -0,0 +1 @@\n+token\n")
    kept, dropped = gpt_api_tools.filter_protected_diff(diff)
    assert dropped == 1 and "--- secret note" in kept and "token" not in kept


def test_tools_stop_at_the_overall_deadline(workspace: Path) -> None:
    now = [100.0]
    tools = ReadOnlyWorkspace(workspace, clock=lambda: now[0])
    assert tools.call("read_file", {"path": "src/app.py"}, deadline=99.0)[0] == "refused"
    assert tools.call("grep", {"pattern": "needle"}, deadline=101.0)[0] == "ok"
    assert tools.call("grep", {"pattern": "needle"}, deadline=99.0)[0] == "refused"
