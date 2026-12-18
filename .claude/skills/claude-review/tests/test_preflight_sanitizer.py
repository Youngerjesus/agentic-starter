"""
.claude/skills/claude-review/tests/test_preflight_sanitizer.py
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
