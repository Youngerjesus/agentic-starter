"""
.claude/skills/claude-review/scripts/schema.py
Draft-07 finding schema validation, data structures, and dual-output formatting (AC-004).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple, Union

ALLOWED_SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "NIT"}
ALLOWED_CATEGORIES = {
    "SECURITY",
    "CONCURRENCY",
    "NUMERICAL_PRECISION",
    "PERFORMANCE",
    "ARCHITECTURE",
    "STYLE",
}


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    NIT = "NIT"


class FindingCategory(str, Enum):
    SECURITY = "SECURITY"
    CONCURRENCY = "CONCURRENCY"
    NUMERICAL_PRECISION = "NUMERICAL_PRECISION"
    PERFORMANCE = "PERFORMANCE"
    ARCHITECTURE = "ARCHITECTURE"
    STYLE = "STYLE"


class SchemaValidationError(Exception):
    """Raised when review findings payload fails schema validation."""
    pass


@dataclass
class FindingItem:
    finding_id: str
    file_path: str
    line_range: List[int]
    severity: str
    category: str
    description: str
    suggested_fix: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ReviewFindings:
    summary: str
    findings: List[FindingItem] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary,
            "findings": [f.to_dict() for f in self.findings],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def to_markdown(self) -> str:
        """Format findings into human-readable Markdown representation."""
        lines = [
            "# Claude Code Review Report",
            "",
            f"**Summary**: {self.summary}",
            "",
            f"**Total Findings**: {len(self.findings)}",
            "",
        ]

        if not self.findings:
            lines.append("No critical issues or warnings identified. Code looks ready.")
            return "\n".join(lines)

        # Count by severity
        sev_counts: Dict[str, int] = {}
        for f in self.findings:
            sev_counts[f.severity] = sev_counts.get(f.severity, 0) + 1

        lines.append("### Severity Breakdown")
        for sev in ["CRITICAL", "HIGH", "MEDIUM", "LOW", "NIT"]:
            if sev in sev_counts:
                lines.append(f"- **{sev}**: {sev_counts[sev]}")
        lines.append("")

        lines.append("### Findings Details")
        lines.append("")

        for i, item in enumerate(self.findings, 1):
            lr_str = "-".join(str(n) for n in item.line_range)
            lines.extend([
                f"#### {i}. [{item.severity}] `{item.finding_id}`: {item.category}",
                f"- **Location**: `{item.file_path}:{lr_str}`",
                f"- **Description**: {item.description}",
                f"- **Suggested Fix**:",
                "```text",
                item.suggested_fix,
                "```",
                "",
            ])

        return "\n".join(lines)


class FindingSchemaValidator:
    """Validator for Draft-07 review findings payload."""

    @classmethod
    def get_schema_path(cls) -> Path:
        p1 = Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json"
        if p1.exists():
            return p1
        p2 = Path(__file__).parent / "finding_schema.json"
        if p2.exists():
            return p2
        return p1

    @classmethod
    def load_schema(cls) -> Dict[str, Any]:
        schema_path = cls.get_schema_path()
        with open(schema_path, "r", encoding="utf-8") as f:
            return json.load(f)

    @classmethod
    def validate_dict(cls, data: Any) -> Tuple[bool, List[str]]:
        """
        Validate dictionary against Draft-07 review findings requirements.
        Returns (is_valid, list_of_errors).
        """
        errors: List[str] = []

        if not isinstance(data, dict):
            return False, ["Payload must be a JSON object"]

        # Check required top-level fields
        if "summary" not in data:
            errors.append("Missing required property 'summary'")
        elif not isinstance(data["summary"], str) or not data["summary"].strip():
            errors.append("Property 'summary' must be a non-empty string")

        if "findings" not in data:
            errors.append("Missing required property 'findings'")
        elif not isinstance(data["findings"], list):
            errors.append("Property 'findings' must be an array")
        else:
            # Validate each finding object
            for idx, item in enumerate(data["findings"]):
                if not isinstance(item, dict):
                    errors.append(f"findings[{idx}]: item must be an object")
                    continue

                # Required fields
                req_fields = [
                    "finding_id",
                    "file_path",
                    "line_range",
                    "severity",
                    "category",
                    "description",
                    "suggested_fix",
                ]
                for f_name in req_fields:
                    if f_name not in item:
                        errors.append(f"findings[{idx}]: missing required field '{f_name}'")

                # Check additional properties
                for key in item:
                    if key not in req_fields:
                        errors.append(f"findings[{idx}]: unexpected property '{key}'")

                # Field type validations
                if "finding_id" in item:
                    fid = item["finding_id"]
                    if not isinstance(fid, str) or not re.match(r"^[A-Za-z0-9_-]+$", fid):
                        errors.append(
                            f"findings[{idx}].finding_id: '{fid}' must match pattern ^[A-Za-z0-9_-]+$"
                        )

                if "file_path" in item:
                    if not isinstance(item["file_path"], str) or not item["file_path"].strip():
                        errors.append(f"findings[{idx}].file_path must be a non-empty string")

                if "line_range" in item:
                    lr = item["line_range"]
                    if not isinstance(lr, list) or len(lr) < 1 or len(lr) > 2:
                        errors.append(
                            f"findings[{idx}].line_range must be an array with 1 or 2 positive integers"
                        )
                    else:
                        for num in lr:
                            if not isinstance(num, int) or num < 1:
                                errors.append(
                                    f"findings[{idx}].line_range elements must be positive integers"
                                )

                if "severity" in item:
                    sev = str(item["severity"]).upper()
                    if sev not in ALLOWED_SEVERITIES:
                        errors.append(
                            f"findings[{idx}].severity '{item['severity']}' must be one of {sorted(ALLOWED_SEVERITIES)}"
                        )

                if "category" in item:
                    cat = str(item["category"]).upper()
                    if cat not in ALLOWED_CATEGORIES:
                        errors.append(
                            f"findings[{idx}].category '{item['category']}' must be one of {sorted(ALLOWED_CATEGORIES)}"
                        )

                if "description" in item:
                    if not isinstance(item["description"], str) or not item["description"].strip():
                        errors.append(f"findings[{idx}].description must be a non-empty string")

                if "suggested_fix" in item:
                    if not isinstance(item["suggested_fix"], str):
                        errors.append(f"findings[{idx}].suggested_fix must be a string")

        # Top-level additional properties
        for key in data:
            if key not in ("summary", "findings"):
                errors.append(f"Unexpected top-level property '{key}'")

        return len(errors) == 0, errors

    @classmethod
    def parse_and_validate(cls, json_str_or_dict: Union[str, Dict[str, Any]]) -> ReviewFindings:
        """Parse and strictly validate review findings."""
        if isinstance(json_str_or_dict, str):
            try:
                data = json.loads(json_str_or_dict)
            except json.JSONDecodeError as exc:
                raise SchemaValidationError(f"Invalid JSON: {exc}") from exc
        elif isinstance(json_str_or_dict, dict):
            data = json_str_or_dict
        else:
            raise SchemaValidationError(f"Expected str or dict, got {type(json_str_or_dict)}")

        is_valid, errors = cls.validate_dict(data)
        if not is_valid:
            raise SchemaValidationError(f"Schema validation failed: {'; '.join(errors)}")

        items: List[FindingItem] = []
        for f in data.get("findings", []):
            items.append(
                FindingItem(
                    finding_id=str(f["finding_id"]),
                    file_path=str(f["file_path"]),
                    line_range=[int(n) for n in f["line_range"]],
                    severity=str(f["severity"]).upper(),
                    category=str(f["category"]).upper(),
                    description=str(f["description"]),
                    suggested_fix=str(f["suggested_fix"]),
                )
            )

        return ReviewFindings(summary=str(data["summary"]), findings=items)
