"""
.claude/skills/claude-review/tests/test_preflight_sanitizer_headerless.py
Colored (ANSI) diffs, plain ---/+++ unified diffs and content outside any file section (AC-001).
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

from sanitizer import PreflightSanitizer, sanitize_diff_and_audit
from supervisor import ClaudeSupervisor

FIXTURES = Path(__file__).parent / "fixtures"
SECRET_MARKERS = ("hunter", "atat", "SECRET=")
KEPT = "--- a/ok.py\n+++ b/ok.py\n@@ -1 +1 @@\n-a\n+kept\n"


def _unattributed(excluded):
    return [name for name in excluded if name.startswith("<unattributed content")]


def test_git_color_diff_is_path_checked_and_leaks_no_secret_content(tmp_path):
    # `git diff --color=always` output: every header line opens with an ANSI escape, so no line starts with `diff --git`.
    diff = (FIXTURES / "color_rename_secret.diff").read_text(encoding="utf-8")
    res = sanitize_diff_and_audit(diff, output_dir=tmp_path)
    assert not [marker for marker in SECRET_MARKERS if marker in res.sanitized_diff]
    assert "\x1b" not in res.sanitized_diff
    # Kept: the mode-only and binary sections (no content; names are not secret names) and normal.txt.
    assert res.included_files == ["bin/w .env w", "m .env m", "normal.txt"] and "+ok2\n" in res.sanitized_diff
    assert {".env", ".env.copy", ".env@@", "k/.env"} <= set(res.excluded_files)
    uncolored = PreflightSanitizer().sanitize(re.sub(r"\x1b\[[0-9;]*m", "", diff))
    assert res.sanitized_diff == uncolored.sanitized_diff and res.excluded_files == uncolored.excluded_files
    audit = json.loads((tmp_path / "preflight_audit_log.json").read_text(encoding="utf-8"))
    assert audit["included_files"] == res.included_files and ".env" in audit["excluded_files"]


def test_ansi_stripping_never_joins_lines():
    # An unterminated OSC in kept content must not swallow the newline before the secret section's header.
    diff = ("diff --git a/ok.py b/ok.py\n@@ -0,0 +1 @@\n+x\x1b]8;;\n"
            "\x1b[1mdiff --git a/.env b/.env\x1b[m\n@@ -0,0 +1 @@\n+LEAK\n")
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and res.included_files == ["ok.py"]


@pytest.mark.parametrize("section", [
    "--- a/.env\n+++ b/.env\n@@ -1 +1 @@\n-a\n+LEAK\n",
    "--- .env\t2026-11-10 12:00:00.000000000 +0900\n+++ .env\t2026-11-10 12:00:01.000000000 +0900\n"
    "@@ -1 +1 @@\n-a\n+LEAK\n",
    "--- conf/server.pem\t2026-11-10\n+++ conf/server.pem\t2026-11-10\n@@ -1 +1 @@\n-a\n+LEAK\n",
    "--- /dev/null\n+++ b/server.key\n@@ -0,0 +1 @@\n+LEAK\n",
    "--- a/.env\n+++ /dev/null\n@@ -1 +0,0 @@\n-LEAK\n",
    "--- a/.env\n+++ b/notes.txt\n@@ -1 +1 @@\n-a\n+LEAK\n",
    '--- "a/caf\\303\\251-secret.txt"\n+++ "b/caf\\303\\251-secret.txt"\n@@ -1 +1 @@\n-a\n+LEAK\n',
    "--- a/x.pem\r\n+++ b/x.pem\r\n@@ -1 +1 @@\r\n-a\r\n+LEAK\r\n",
    "--- a/SECRET.TXT\n+++ b/SECRET.TXT\n@@ -1 +1 @@\n-a\n+LEAK\n",
    '--- "a/unterminated\n+++ b/ok2.py\n@@ -1 +1 @@\n-a\n+LEAK\n',
])
def test_plain_unified_diff_sections_are_path_checked(section):
    res = PreflightSanitizer().sanitize(KEPT + section + KEPT.replace("kept", "kept-after"))
    assert "LEAK" not in res.sanitized_diff
    assert "+kept\n" in res.sanitized_diff and "+kept-after\n" in res.sanitized_diff
    assert res.included_files == ["ok.py"] and len(res.excluded_files) == 1


def test_plain_hunk_counts_keep_file_line_lookalikes_inside_their_section():
    # '-- a/ok.py' removed and '++ b/ok.py' added inside the secret file render as a ---/+++ pair.
    diff = "--- a/.env\n+++ b/.env\n@@ -1,2 +1,2 @@\n--- a/ok.py\n-LEAK1\n+++ b/ok.py\n+LEAK2\n" + KEPT
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and res.sanitized_diff == KEPT
    assert res.included_files == ["ok.py"] and res.excluded_files == [".env"]


def test_plain_section_after_a_git_sections_hunks_is_path_checked():
    diff = ("diff --git a/ok.py b/ok.py\nindex 1..2 100644\n" + KEPT
            + "--- a/.env\n+++ b/.env\n@@ -1 +1 @@\n-a\n+LEAK\n")
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and "+kept\n" in res.sanitized_diff
    assert res.included_files == ["ok.py"] and res.excluded_files == [".env"]


def test_unparseable_plain_hunk_header_excludes_everything_up_to_the_next_git_header():
    diff = ("--- a/ok.py\n+++ b/ok.py\n@@ bogus @@\n+LEAK1\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n+LEAK2\n"
            "diff --git a/y.py b/y.py\n--- a/y.py\n+++ b/y.py\n@@ -1 +1 @@\n-a\n+kept\n")
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and "+kept\n" in res.sanitized_diff
    assert res.included_files == ["y.py"]


@pytest.mark.parametrize("diff,kept", [
    ("SECRET=LEAK\nmore LEAK\n", None),
    ("From: someone\n\nLEAK message\n---\n" + "diff --git a/ok.py b/ok.py\n" + KEPT, "+kept\n"),
    (KEPT + "LEAK after the hunk\n", "+kept\n"),
    (KEPT + "+LEAK past the hunk count\n", "+kept\n"),
    ("+++ b/ok.py\n@@ -1 +1 @@\n+LEAK lone new-side line\n", None),
])
def test_content_outside_any_file_section_is_dropped_and_audited(tmp_path, diff, kept):
    res = sanitize_diff_and_audit(diff, output_dir=tmp_path)
    assert "LEAK" not in res.sanitized_diff
    if kept is None:
        assert res.sanitized_diff == "" and res.included_files == []
    else:
        assert kept in res.sanitized_diff and res.included_files == ["ok.py"]
    assert len(_unattributed(res.excluded_files)) == 1
    audit = json.loads((tmp_path / "preflight_audit_log.json").read_text(encoding="utf-8"))
    assert _unattributed(audit["excluded_files"]) == _unattributed(res.excluded_files)
    assert _unattributed(audit["scanned_files"]) == _unattributed(res.excluded_files)


def _git(repo: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          input=stdin).stdout


def test_normal_git_diff_output_is_byte_identical(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text("one\n\n-- two\n")
    (tmp_path / "café x.py").write_text("x\n")
    (tmp_path / "old name.txt").write_text("r1\nr2\nr3\nr4\n")
    (tmp_path / "tool.sh").write_text("echo\n")
    (tmp_path / ".env").write_text("TOKEN=1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1")
    (tmp_path / "a.py").write_text("one\n\n++ two\nfour")
    (tmp_path / "café x.py").write_text("y\n")
    _git(tmp_path, "mv", "old name.txt", "new name.txt")
    (tmp_path / "tool.sh").chmod(0o755)
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02")
    (tmp_path / ".env").write_text("TOKEN=2\n")
    _git(tmp_path, "add", "-A")
    full = _git(tmp_path, "-c", "diff.suppressBlankEmpty=true", "diff", "--cached", "-M", "--binary")
    assert "\n\n--- two\n+++ two\n" in full and "\n\\ No newline at end of file\n" in full and "GIT binary patch" in full
    env_start = full.index("diff --git a/.env b/.env\n")
    env_end = full.index("diff --git ", env_start + 1)
    expected = full[:env_start] + full[env_end:]
    res = PreflightSanitizer().sanitize(full)
    assert res.sanitized_diff == expected
    assert res.excluded_files == [".env"] and not _unattributed(res.scanned_files)


def test_headerless_diff_is_fully_filtered_and_still_reviewed(tmp_path):
    events = [
        {"type": "system", "subtype": "init", "session_id": "s1"},
        {"type": "assistant", "parent_tool_use_id": None,
         "message": {"role": "assistant", "content": [{"type": "text", "text": "Reviewed."}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "Reviewed.", "session_id": "s1"},
    ]
    script = "import json\n" + "\n".join(f"print(json.dumps({event!r}))" for event in events)
    metadata, _, bundle = ClaudeSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Review the workspace.",
        diff_content="SECRET=LEAK\n",
        custom_command=[sys.executable, "-c", script],
    )
    assert metadata.supervisor_status == "COMPLETED"
    assert metadata.diff_attachment_state == "fully_filtered"
    assert (bundle / "sanitized_diff.patch").read_text(encoding="utf-8") == ""
    audit = json.loads((bundle / "preflight_audit_log.json").read_text(encoding="utf-8"))
    assert len(_unattributed(audit["excluded_files"])) == 1
