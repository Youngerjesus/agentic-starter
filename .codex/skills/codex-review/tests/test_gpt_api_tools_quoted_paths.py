"""Git-quoted secret names and the string-level diff/stat/status filters (split from test_gpt_api_tools.py)."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

import gpt_api_tools  # noqa: E402
from gpt_api_tools import ReadOnlyWorkspace  # noqa: E402
from test_gpt_api_tools import git, workspace  # noqa: E402,F401  (shared helper and fixture)


# Names git C-quotes (non-ASCII, tab, double quote) that are secret names once decoded and case-folded:
# 'ſ' folds to 's', the Kelvin sign folds to 'k'.
QUOTED_SECRET_NAMES = ["\u017fecret.txt", "server.\u212aey", "id_r\u017fa", "a\tsecret.txt", 'my"secret.txt',
                       "caf\u00e9/\u017fecret.txt"]


@pytest.fixture(scope="module")
def quoted_repo(tmp_path_factory) -> Path:
    """Tracked quoted secret names with distinct bodies in HEAD~1, HEAD, the index and the working tree.

    diff.noprefix and diff.mnemonicPrefix are on; git_diff's fixed prefixes must make them irrelevant."""
    root = tmp_path_factory.mktemp("quotedrepo")
    git(root, "init", "-q")
    git(root, "config", "diff.noprefix", "true")
    git(root, "config", "diff.mnemonicPrefix", "true")

    def write_all(tag: str) -> None:
        for index, name in enumerate(QUOTED_SECRET_NAMES):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(f"LEAK-{index}-{tag}\n", encoding="utf-8")
        (root / "README.md").write_text(f"readme {tag}\n", encoding="utf-8")

    write_all("one")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "one")
    write_all("two")
    git(root, "commit", "-q", "-am", "two")
    write_all("staged")
    git(root, "add", "-A")
    write_all("worktree")
    (root / "\u017fecret-new.txt").write_text("LEAK-untracked\n", encoding="utf-8")
    return root


@pytest.mark.parametrize("arguments", [{}, {"staged": True}, {"revision": "HEAD~1"}])
def test_git_diff_drops_secret_names_that_git_quotes(quoted_repo: Path, arguments: dict) -> None:
    status, output = ReadOnlyWorkspace(quoted_repo).call("git_diff", arguments)
    assert status == "ok"
    assert "LEAK" not in output and "readme" in output
    assert f"filtered out {len(QUOTED_SECRET_NAMES)}" in output
    status, stat = ReadOnlyWorkspace(quoted_repo).call("git_diff", {**arguments, "stat_only": True})
    assert status == "ok"
    assert [line.split("|")[0].strip() for line in stat.splitlines() if "|" in line] == ["README.md"]


def test_git_status_drops_secret_names_that_git_quotes(quoted_repo: Path) -> None:
    assert ReadOnlyWorkspace(quoted_repo).call("git_status", {}) == ("ok", "MM README.md")


def test_git_log_refuses_a_quoted_secret_path(workspace: Path) -> None:
    assert ReadOnlyWorkspace(workspace).call("git_log", {"path": "\u017fecret.txt"})[0] == "refused"


@pytest.mark.parametrize("header", [
    'diff --git "a/unterminated b/x\n',
    'diff --git "a/bad\\q" "b/bad\\q"\n',
    'diff --git "a/\\377" "b/\\377"\n',  # not UTF-8
])
def test_diff_filter_drops_sections_whose_quoted_header_cannot_be_decoded(header: str) -> None:
    kept, dropped = gpt_api_tools.filter_protected_diff(header + "@@ -0,0 +1 @@\n+LEAK\n")
    assert dropped == 1 and "LEAK" not in kept


def test_stat_filter_reads_the_whole_name_before_the_last_bar() -> None:
    stat, dropped = gpt_api_tools.filter_protected_stat(" x|y/.env | 2 +-\n README.md | 1 +\n")
    assert dropped == 1 and stat == " README.md | 1 +"


@pytest.mark.parametrize("separator", ["\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", " ", " "])
def test_diff_filters_split_on_newline_only(separator: str) -> None:
    diff = f"diff --git a/.env b/.env\n@@ -0,0 +1,2 @@\n+x{separator}diff --git a/ok b/ok\n+LEAK\n"
    kept, dropped = gpt_api_tools.filter_protected_diff(diff)
    assert dropped == 1 and kept == ""
    stat, dropped = gpt_api_tools.filter_protected_stat(f" .env{separator}ok | 2 +-\n README.md | 1 +\n")
    assert dropped == 1 and stat == " README.md | 1 +"
    status = f"?? .env{separator}ok\n M README.md\n"
    tools = ReadOnlyWorkspace(Path("."), git_runner=lambda args, cwd, timeout: (0, status, ""))
    assert tools.call("git_status", {}) == ("ok", " M README.md")


@pytest.mark.parametrize("header", ["diff --cc .env", "diff --combined conf/server.pem", 'diff --cc "\\305\\277ecret"'])
def test_combined_headers_without_file_lines_are_checked(header: str) -> None:
    kept, dropped = gpt_api_tools.filter_protected_diff(f"{header}\nindex 1,2..3\n@@@ -1 -1 +1 @@@\n+LEAK\n")
    assert dropped == 1 and kept == ""


def test_unmerged_path_lines_naming_secrets_are_dropped() -> None:
    diff = ("* Unmerged path .env\n* Unmerged path src/ok.py\ndiff --git a/ok b/ok\n@@ -0,0 +1 @@\n+fine\n"
            "* Unmerged path conf/Server.PEM\n* Unmerged path .git/x\n* Unmerged path a\"b\n")
    kept, dropped = gpt_api_tools.filter_protected_diff(diff)
    assert dropped == 4
    assert kept == "* Unmerged path src/ok.py\ndiff --git a/ok b/ok\n@@ -0,0 +1 @@\n+fine\n"
