"""
.codex/skills/codex-review/tests/test_preflight_sanitizer.py
Unit tests for PreflightSanitizer and secret scrubbing (AC-001).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

from sanitizer import (
    DEFAULT_IGNORE_PATTERNS,
    PreflightAuditLog,
    PreflightSanitizer,
    sanitize_diff_and_audit,
)


def test_ignore_path_matching():
    sanitizer = PreflightSanitizer()

    # Lockfiles & binaries
    assert sanitizer.matches_ignore("package-lock.json") is True
    assert sanitizer.matches_ignore("sub/dir/yarn.lock") is True
    assert sanitizer.matches_ignore("Cargo.lock") is True
    assert sanitizer.matches_ignore("data/chart.png") is True
    assert sanitizer.matches_ignore("src/module.so") is True
    assert sanitizer.matches_ignore("build/lib.pyc") is True

    # Sensitive files
    assert sanitizer.matches_ignore(".env") is True
    assert sanitizer.matches_ignore(".env.production") is True
    assert sanitizer.matches_ignore("config/credentials.json") is True
    assert sanitizer.matches_ignore("secrets/private.pem") is True
    assert sanitizer.matches_ignore("auth.json") is True

    # Normal files
    assert sanitizer.matches_ignore("src/execution/router.py") is False
    assert sanitizer.matches_ignore("src/strategy/alpha.rs") is False
    assert sanitizer.matches_ignore("README.md") is False


def test_custom_gptreviewignore_loading():
    with tempfile.TemporaryDirectory() as tmpdir:
        ignore_file = Path(tmpdir) / ".gptreviewignore"
        ignore_file.write_text("custom_ignore_dir/**\n# comment line\n*.secret_data\n", encoding="utf-8")

        sanitizer = PreflightSanitizer()
        rules = sanitizer.load_ignore_file(ignore_file)
        assert "custom_ignore_dir/**" in rules
        assert "*.secret_data" in rules
        assert len(rules) == 2


def test_diff_splitting_and_filtering():
    fixture_path = Path(__file__).parent / "fixtures" / "sample_secret_diff.patch"
    diff_content = fixture_path.read_text(encoding="utf-8")

    sanitizer = PreflightSanitizer()
    res = sanitizer.sanitize(diff_content)

    assert "src/auth/keys.py" in res.scanned_files
    assert "package-lock.json" in res.scanned_files
    assert "data/candles.parquet" in res.scanned_files

    # package-lock.json and data/candles.parquet must be excluded
    assert "package-lock.json" in res.excluded_files
    assert "data/candles.parquet" in res.excluded_files
    assert "package-lock.json" not in res.included_files
    assert "data/candles.parquet" not in res.included_files
    assert "src/auth/keys.py" in res.included_files


def test_secret_redaction_accuracy():
    fixture_path = Path(__file__).parent / "fixtures" / "sample_secret_diff.patch"
    diff_content = fixture_path.read_text(encoding="utf-8")

    sanitizer = PreflightSanitizer()
    res = sanitizer.sanitize(diff_content)

    # Assert 100% masking of sample service / AWS API keys and tokens
    assert "AKIAIOSFODNN7EXAMPLE" not in res.sanitized_diff
    assert "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY" not in res.sanitized_diff
    assert "ab12cd34-56ef-7890-abcd-ef1234567890" not in res.sanitized_diff
    assert "98765432-fedc-ba09-8765-43210fedcba0" not in res.sanitized_diff
    assert "doNotLeakThisJWTtokenString123" not in res.sanitized_diff

    # Assert replacement token [REDACTED_SECRET] is present
    assert "[REDACTED_SECRET]" in res.sanitized_diff
    assert res.redacted_count >= 5

    # Check audit log categories
    audit_dict = res.audit_log.to_dict()
    assert audit_dict["redacted_token_count"] >= 5
    assert "GENERIC_API_KEY" in audit_dict["redacted_categories"]
    assert "AWS_ACCESS_KEY_ID" in audit_dict["redacted_categories"]
    assert "BEARER_TOKEN" in audit_dict["redacted_categories"]


def test_sanitize_diff_and_audit_helper():
    with tempfile.TemporaryDirectory() as tmpdir:
        fixture_path = Path(__file__).parent / "fixtures" / "sample_secret_diff.patch"
        diff_content = fixture_path.read_text(encoding="utf-8")

        res = sanitize_diff_and_audit(diff_content, output_dir=tmpdir)
        audit_file = Path(tmpdir) / "preflight_audit_log.json"
        diff_file = Path(tmpdir) / "sanitized_diff.patch"

        assert audit_file.exists()
        assert diff_file.exists()

        data = json.loads(audit_file.read_text(encoding="utf-8"))
        assert data["redacted_token_count"] == res.redacted_count


def _section(header: str, body: str) -> str:
    return f"{header}\n--- x\n+++ y\n@@ -0,0 +1 @@\n+{body}\n"


def test_quoted_noprefix_and_mnemonic_headers_are_matched_against_ignore_rules():
    diff = (
        _section("diff --git a/src/app.py b/src/app.py", "kept-app")
        + _section('diff --git "a/caf\\303\\251-secret.txt" "b/caf\\303\\251-secret.txt"', "LEAK-quoted")
        + _section('diff --git a/x.txt "b/data/\\t.txt"', "LEAK-mixed")
        + _section("diff --git .env .env", "LEAK-noprefix")
        + _section("diff --git c/server.pem w/server.pem", "LEAK-mnemonic")
        + _section("diff --git a/my file.py b/my file.py", "kept-space")
    )
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff
    assert "kept-app" in res.sanitized_diff and "kept-space" in res.sanitized_diff
    assert res.included_files == ["src/app.py", "my file.py"]
    assert {"caf\u00e9-secret.txt", "data/\t.txt", ".env", "server.pem"} <= set(res.excluded_files)


@pytest.mark.parametrize("header", [
    'diff --git "a/unterminated b/x',
    'diff --git "a/bad\\q" "b/bad\\q"',
    'diff --git "a/\\377" "b/\\377"',
    "diff --git onlyonetoken",
])
def test_unparseable_diff_headers_are_excluded(header):
    res = PreflightSanitizer().sanitize(_section("diff --git a/ok.py b/ok.py", "kept") + _section(header, "LEAK"))
    assert "LEAK" not in res.sanitized_diff and "kept" in res.sanitized_diff
    assert res.included_files == ["ok.py"] and len(res.excluded_files) == 1


def test_ambiguous_unquoted_header_is_excluded_when_any_reading_is_ignored():
    # Renamed 'a b/.env' <-> 'c': the split at either ' b/' or ' ' could be the boundary.
    res = PreflightSanitizer().sanitize(_section("diff --git a/x b/.env b/y", "LEAK"))
    assert "LEAK" not in res.sanitized_diff and res.included_files == []


@pytest.mark.parametrize("header,name", [
    ('diff --git "a/\\305\\277ecret.txt" "b/\\305\\277ecret.txt"', "ſecret.txt"),
    ('diff --git "a/server.\\342\\204\\252ey" "b/server.\\342\\204\\252ey"', "server.Key"),
    ("diff --git a/SECRET.txt b/SECRET.txt", "SECRET.txt"),
    ("diff --git a/conf/Server.PEM b/conf/Server.PEM", "conf/Server.PEM"),
])
def test_builtin_secret_names_match_ignoring_case(header, name):
    res = PreflightSanitizer().sanitize(_section(header, "LEAK"))
    assert "LEAK" not in res.sanitized_diff and res.excluded_files == [name]


def test_custom_ignore_patterns_keep_their_case_semantics():
    sanitizer = PreflightSanitizer(custom_ignore_patterns=["build/*.log"])
    assert sanitizer.matches_ignore("build/x.log") is True
    assert sanitizer.matches_ignore("BUILD/x.LOG") is False


@pytest.mark.parametrize("header,name", [
    ("diff --git a/data x.py b/data x.py", "data x.py"),
    ("diff --git a/notes on data/f.md b/notes on data/f.md", "notes on data/f.md"),
    ("diff --git c/my data x.py w/my data x.py", "my data x.py"),
])
def test_symmetric_unquoted_headers_with_spaces_use_the_one_name(header, name):
    res = PreflightSanitizer().sanitize(_section(header, "kept"))
    assert "kept" in res.sanitized_diff and res.included_files == [name]


def test_symmetric_header_that_also_reads_as_a_prefixed_rename_stays_fail_closed():
    # 'a/z b/data/q a/z b/data/q' is symmetric, but also a rename z -> 'data/q a/z b/data/q' (under data/**).
    res = PreflightSanitizer().sanitize(_section("diff --git a/z b/data/q a/z b/data/q", "LEAK"))
    assert "LEAK" not in res.sanitized_diff and res.included_files == []


@pytest.mark.parametrize("separator", ["\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", " ", " "])
def test_only_newline_splits_diff_lines(separator):
    diff = f"diff --git a/.env b/.env\n@@ -0,0 +1,2 @@\n+x{separator}diff --git a/ok b/ok\n+LEAK\n"
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and res.included_files == []


def _git(repo: Path, *args: str) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def test_real_git_noprefix_rename_into_a_secret_name_is_excluded(tmp_path):
    # `w .env w` -> `.env` under diff.noprefix prints the symmetric header `diff --git w .env w .env`.
    _git(tmp_path, "init", "-q")
    (tmp_path / "w .env w").write_text("LEAK-1\nx\ny\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "1")
    _git(tmp_path, "mv", "w .env w", ".env")
    pure = _git(tmp_path, "-c", "diff.noprefix=true", "diff", "--cached", "-M")
    (tmp_path / ".env").write_text("LEAK-1\nx\ny\nLEAK-2\n")
    _git(tmp_path, "add", "-A")
    edited = _git(tmp_path, "-c", "diff.noprefix=true", "diff", "--cached", "-M")
    assert "\n+++ .env\n" in edited
    for diff in (pure, edited):
        assert diff.startswith("diff --git w .env w .env\n") and "rename to .env\n" in diff
        res = PreflightSanitizer().sanitize(_section("diff --git a/ok.py b/ok.py", "kept") + diff)
        assert "LEAK" not in res.sanitized_diff and "kept" in res.sanitized_diff
        assert res.included_files == ["ok.py"]


@pytest.mark.parametrize("header,old,new", [
    ("diff --git a/k .env b/k .env", "a/k", ".env b/k .env"),
    ("diff --git c/k .env w/k .env", "c/k", ".env w/k .env"),
])
def test_noprefix_renames_behind_symmetric_headers_are_excluded(header, old, new):
    renamed = f"{header}\nsimilarity index 100%\nrename from {old}\nrename to {new}\n"
    copied = f"{header}\nsimilarity index 100%\ncopy from {old}\ncopy to {new}\n"
    edited = f"{header}\nindex 1..2 100644\n--- {old}\n+++ {new}\t\n@@ -1 +1 @@\n-a\n+LEAK\n"
    for section in (renamed + "@@ -1 +1 @@\n-a\n+LEAK\n", copied + "@@ -1 +1 @@\n-a\n+LEAK\n", edited):
        res = PreflightSanitizer().sanitize(section)
        assert "LEAK" not in res.sanitized_diff and res.included_files == []


def test_rename_out_of_a_secret_name_is_excluded():
    diff = ("diff --git a/.env b/notes.txt\nsimilarity index 90%\nrename from .env\nrename to notes.txt\n"
            "--- a/.env\n+++ b/notes.txt\n@@ -1 +1,2 @@\n x\n+LEAK\n")
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and res.included_files == []


@pytest.mark.parametrize("line", ['rename to "bad\\q"', '+++ "b/unterminated', "rename to "])
def test_undecodable_extended_header_names_are_excluded(line):
    diff = f"diff --git a/x.py b/x.py\n{line}\n@@ -1 +1 @@\n-a\n+LEAK\n"
    res = PreflightSanitizer().sanitize(diff)
    assert "LEAK" not in res.sanitized_diff and res.included_files == []


@pytest.mark.parametrize("name", ["data x.py", "notes on data/f.md", "my file.py"])
def test_names_with_spaces_and_their_tab_terminated_file_lines_stay_included(name):
    edited = f"diff --git a/{name} b/{name}\nindex 1..2 100644\n--- a/{name}\t\n+++ b/{name}\t\n@@ -1 +1 @@\n-a\n+kept\n"
    added = f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\t\n@@ -0,0 +1 @@\n+kept\n"
    for section in (edited, added):
        res = PreflightSanitizer().sanitize(section)
        assert "kept" in res.sanitized_diff and res.included_files == [name]


def test_hunk_lines_that_look_like_file_lines_do_not_exclude():
    diff = "diff --git a/ok.py b/ok.py\n--- a/ok.py\n+++ b/ok.py\n@@ -1 +1,2 @@\n x\n+++ .env\n+kept\n"
    res = PreflightSanitizer().sanitize(diff)
    assert "kept" in res.sanitized_diff and res.included_files == ["ok.py"]
