"""
.claude/skills/claude-review/tests/test_schema_validation.py
Unit tests for Draft-07 schema validation and dual-format output (AC-004).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

from schema import (
    FindingItem,
    FindingSchemaValidator,
    ReviewFindings,
    SchemaValidationError,
)


def test_valid_findings_payload():
    fixture_path = Path(__file__).parent / "fixtures" / "sample_findings.json"
    content = fixture_path.read_text(encoding="utf-8")

    findings = FindingSchemaValidator.parse_and_validate(content)
    assert len(findings.findings) == 2
    assert findings.findings[0].finding_id == "FND-001"
    assert findings.findings[0].severity == "HIGH"
    assert findings.findings[0].category == "CONCURRENCY"
    assert findings.findings[1].finding_id == "FND-002"
    assert findings.findings[1].severity == "MEDIUM"


def test_malformed_payload_rejection():
    fixture_path = Path(__file__).parent / "fixtures" / "malformed_findings.json"
    content = fixture_path.read_text(encoding="utf-8")

    with pytest.raises(SchemaValidationError) as exc_info:
        FindingSchemaValidator.parse_and_validate(content)

    err_msg = str(exc_info.value)
    assert "missing required field" in err_msg or "severity" in err_msg


def test_invalid_enums_and_line_ranges():
    # Invalid severity
    bad_sev = {
        "summary": "Test summary",
        "findings": [
            {
                "finding_id": "FND-001",
                "file_path": "src/test.py",
                "line_range": [10, 20],
                "severity": "FATAL_ERROR",  # Invalid
                "category": "SECURITY",
                "description": "Desc",
                "suggested_fix": "Fix",
            }
        ],
    }
    is_valid, errors = FindingSchemaValidator.validate_dict(bad_sev)
    assert is_valid is False
    assert any("severity" in e for e in errors)

    # Invalid category
    bad_cat = {
        "summary": "Test summary",
        "findings": [
            {
                "finding_id": "FND-001",
                "file_path": "src/test.py",
                "line_range": [10, 20],
                "severity": "HIGH",
                "category": "INVALID_CATEGORY",  # Invalid
                "description": "Desc",
                "suggested_fix": "Fix",
            }
        ],
    }
    is_valid, errors = FindingSchemaValidator.validate_dict(bad_cat)
    assert is_valid is False
    assert any("category" in e for e in errors)

    # Invalid line range
    bad_lr = {
        "summary": "Test summary",
        "findings": [
            {
                "finding_id": "FND-001",
                "file_path": "src/test.py",
                "line_range": [-5],  # Negative
                "severity": "HIGH",
                "category": "SECURITY",
                "description": "Desc",
                "suggested_fix": "Fix",
            }
        ],
    }
    is_valid, errors = FindingSchemaValidator.validate_dict(bad_lr)
    assert is_valid is False


def test_markdown_formatting_dual_output():
    fixture_path = Path(__file__).parent / "fixtures" / "sample_findings.json"
    content = fixture_path.read_text(encoding="utf-8")

    findings = FindingSchemaValidator.parse_and_validate(content)
    md = findings.to_markdown()

    assert "# Claude Code Review Report" in md
    assert "**Total Findings**: 2" in md
    assert "### Severity Breakdown" in md
    assert "- **HIGH**: 1" in md
    assert "- **MEDIUM**: 1" in md
    assert "#### 1. [HIGH] `FND-001`: CONCURRENCY" in md
    assert "`src/execution/order_router.py:12-16`" in md
    assert "Add asyncio.Lock around order state machine." in md
