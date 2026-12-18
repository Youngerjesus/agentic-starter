"""
.claude/skills/claude-review/tests/test_preflight_sanitizer_lenient.py
Plain ---/+++ sections inside git chunks without counted hunks, raw ESC bytes in plain diffs, 8-bit C1 escapes (AC-001).
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

from sanitizer import PreflightSanitizer

PLAIN_SECRET = "--- /dev/null\n+++ .env.local\t2026-11-10 10:00:00\n@@ -0,0 +1 @@\n+K=LEAKNEW\n"
KEPT = "diff --git a/ok.py b/ok.py\n--- a/ok.py\n+++ b/ok.py\n@@ -1 +1 @@\n-a\n+kept\n"


@pytest.mark.parametrize("git_chunk", [
    # combined (merge) diff: @@@ hunk headers carry no two-way counts
    "diff --cc foo\nindex 1,2..3\n--- a/foo\n+++ b/foo\n@@@ -1,1 -1,1 +1,1 @@@\n- a\n -b\n++c\n",
    # word diff: content lines carry no +/-/space marker
    "diff --git a/foo b/foo\n--- a/foo\n+++ b/foo\n@@ -1 +1 @@\nx [-a-]{+b+}\n",
    # miscounted hunk
    "diff --git a/foo b/foo\n--- a/foo\n+++ b/foo\n@@ -1,3 +1,3 @@\n-a\n+b\n",
    # mode-only chunk: the plain pair sits where git's own ---/+++ lines would be
    "diff --git a/foo b/foo\nold mode 100644\nnew mode 100755\n",
])
@pytest.mark.parametrize("secret", [PLAIN_SECRET, PLAIN_SECRET.replace(".env.local", "key.pem")])
def test_plain_section_inside_a_git_chunk_without_counted_hunks_is_path_checked(git_chunk, secret):
    res = PreflightSanitizer().sanitize(git_chunk + secret + KEPT)
    assert "LEAK" not in res.sanitized_diff and res.sanitized_diff == KEPT
    assert res.included_files == ["ok.py"] and res.excluded_files == ["foo"]


def test_unparseable_plain_pair_inside_a_lenient_git_chunk_excludes_it():
    diff = "diff --git a/foo b/foo\n@@ -1 +1 @@\nx [-a-]{+b+}\n--- \"a/bad\n+++ b/x\n+LEAK\n" + KEPT
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and res.included_files == ["ok.py"]


def test_word_diff_of_a_secret_file_cannot_forge_a_section_under_another_name():
    # The secret file's own content forges an empty hunk and a ---/+++ pair after a word-diff line.
    diff = ("diff --git a/.env b/.env\n--- a/.env\n+++ b/.env\n@@ -1,3 +1,3 @@\nK=[-x-]{+y+}\n"
            "@@ -0,0 +0,0 @@\n--- a/ok2.py\n+++ b/ok2.py\n@@ -0,0 +1 @@\n+LEAKNEW\n" + KEPT)
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and res.sanitized_diff == KEPT
    assert res.included_files == ["ok.py"] and res.excluded_files == [".env"]


def test_c1_csi_prefixed_headers_are_recognized():
    diff = (KEPT + "\x9b1mdiff --git a/.env b/.env\x9bm\n\x9b1m--- a/.env\x9bm\n\x9b1m+++ b/.env\x9bm\n"
            "@@ -0,0 +1 @@\n\x9b32m+LEAKNEW\x9bm\n")
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and res.sanitized_diff == KEPT
    assert res.excluded_files == [".env"]


def test_raw_escape_bytes_in_a_plain_diff_are_kept_byte_identical():
    diff = ("diff --git a/t.txt b/t.txt\n--- a/t.txt\n+++ b/t.txt\n@@ -0,0 +2 @@\n"
            "+\x1b[31mred\x1b[0m\n+c1 \x9b1m \x85 \x1b]8;;x\n")
    res = PreflightSanitizer().sanitize(diff)
    assert res.sanitized_diff == diff and res.included_files == ["t.txt"]


def test_real_no_color_git_diff_with_escape_bytes_is_byte_identical(tmp_path):
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True,
                              text=True).stdout

    git("init", "-q")
    (tmp_path / "esc.txt").write_text("plain\n")
    (tmp_path / ".env").write_text("TOKEN=1\n")
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1")
    (tmp_path / "esc.txt").write_text("\x1b[31mred\x1b[0m\n\x1b]8;;unterminated\n")
    (tmp_path / ".env").write_text("TOKEN=2\n")
    full = git("diff", "--no-color")
    env_start = full.index("diff --git a/.env b/.env\n")
    env_end = full.index("diff --git ", env_start + 1)
    res = PreflightSanitizer().sanitize(full)
    assert res.sanitized_diff == full[:env_start] + full[env_end:] and "\x1b[31m" in res.sanitized_diff
    assert res.excluded_files == [".env"] and res.included_files == ["esc.txt"]


def _git_new_file(name):
    return (f"diff --git a/{name} b/{name}\nnew file mode 100644\nindex 0000000..1111111\n--- /dev/null\n"
            f"+++ b/{name}\n@@ -0,0 +1 @@\n+K=LEAKNEW\n")


@pytest.mark.parametrize("secret", [
    # core.quotePath=false keeps C1 bytes raw in names: stripping them must not hide the real name
    _git_new_file("\x9b.pem"),
    _git_new_file("x\x9b credentials.txt"),
    _git_new_file("dir/\x9b.key"),
    "--- /dev/null\n+++ b/\x9b.pem\n@@ -0,0 +1 @@\n+K=LEAKNEW\n",
    # the raw reading of a name line cannot be parsed (stray quote hidden by a C1 sequence): fail closed
    'diff --git a/x b/x\nnew file mode 100644\n--- /dev/null\n+++ b/x\x9b"y\n@@ -0,0 +1 @@\n+K=LEAKNEW\n',
])
def test_names_with_raw_c1_bytes_are_path_checked_as_written(secret):
    res = PreflightSanitizer().sanitize(secret + KEPT)
    assert "LEAK" not in res.sanitized_diff and res.sanitized_diff == KEPT
    assert res.included_files == ["ok.py"]


FIXTURES = Path(__file__).resolve().parent / "fixtures"
B, R = "\x1b[1m", "\x1b[m"


def test_real_colored_git_diff_of_a_name_with_a_raw_c1_byte_is_path_checked():
    # git -c core.quotePath=false diff --color=always of the new file 'x\x9b.pem'
    diff = (FIXTURES / "color_c1_name.diff").read_text(encoding="utf-8")
    res = PreflightSanitizer().sanitize(diff + KEPT)
    assert "LEAK" not in res.sanitized_diff and res.included_files == ["ok.py"]


def _colored_new_file(name):
    return (f"{B}diff --git a/{name} b/{name}{R}\n{B}new file mode 100644{R}\n{B}index 0000000..1111111{R}\n"
            f"{B}--- /dev/null{R}\n{B}+++ b/{name}{R}\n\x1b[36m@@ -0,0 +1 @@{R}\n\x1b[32m+K=LEAKNEW{R}\n")


def _prefixed_new_file(name, esc):
    return (f"{esc}diff --git a/{name} b/{name}\nnew file mode 100644\nindex 0000000..1111111\n"
            f"{esc}--- /dev/null\n{esc}+++ b/{name}\n@@ -0,0 +1 @@\n+K=LEAKNEW\n")


def _rename(name, esc):
    return (f"diff --git a/x b/y\nsimilarity index 90%\n{esc}rename from {name}\n{esc}rename to {name}\n"
            "@@ -1 +1 @@\n-a\n+K=LEAKNEW\n")


@pytest.mark.parametrize("name", ["\x9b.pem", "x\x9b credentials.txt", "a\x9d.pem"])
@pytest.mark.parametrize("build", [
    _colored_new_file,  # every name line wrapped in a color code and a trailing reset
    lambda name: _prefixed_new_file(name, R),  # 7-bit escape before the keyword
    lambda name: _prefixed_new_file(name, "\x9bm"),  # C1 escape before the keyword
    lambda name: f"{R}--- /dev/null\n{R}+++ b/{name}\n@@ -0,0 +1 @@\n+K=LEAKNEW\n",  # plain ---/+++ pair
    lambda name: _rename(name, R),  # escape-prefixed rename lines
    lambda name: _rename(name, "\x9bm"),
    lambda name: (f"diff --git a/{name} b/{name}{R}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}{R}\n"
                  "@@ -0,0 +1 @@\n+K=LEAKNEW\n"),  # trailing reset only
])
def test_escape_wrapped_name_lines_are_path_checked_in_every_reading(build, name):
    res = PreflightSanitizer().sanitize(build(name) + KEPT)
    assert "LEAK" not in res.sanitized_diff and res.included_files == ["ok.py"]


def test_name_line_whose_keyword_is_split_by_an_escape_fails_closed():
    diff = f"{B}diff --git a/x b/x{R}\n{B}--- /dev/null{R}\n+{R}++ b/\x9b.pem\n@@ -0,0 +1 @@\n+K=LEAKNEW\n"
    res = PreflightSanitizer().sanitize(diff + KEPT)
    assert "LEAK" not in res.sanitized_diff and res.included_files == ["ok.py"]


def test_colored_diff_of_quoted_and_plain_names_is_still_included():
    diff = (f'{B}diff --git "a/\\303\\251 x.py" "b/\\303\\251 x.py"{R}\n{B}index 1..2 100644{R}\n'
            f'{B}--- "a/\\303\\251 x.py"{R}\n{B}+++ "b/\\303\\251 x.py"{R}\n\x1b[36m@@ -1 +1 @@{R}\n'
            f"\x1b[31m-a{R}\n\x1b[32m+b{R}\n"
            f"{B}diff --git a/old.py b/new.py{R}\n{B}similarity index 90%{R}\n{B}rename from old.py{R}\n"
            f"{B}rename to new.py{R}\n{B}--- a/old.py{R}\n{B}+++ b/new.py{R}\n\x1b[36m@@ -1 +1 @@{R}\n"
            f"\x1b[31m-a{R}\n\x1b[32m+b{R}\n")
    res = PreflightSanitizer().sanitize(diff)
    assert res.included_files == ["é x.py", "new.py"] and res.excluded_files == []
    assert "\x1b" not in res.sanitized_diff and "+b\n" in res.sanitized_diff
