from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


CORE_LENSES = ("CONTRACT", "EVIDENCE", "BEHAVIOR", "REGRESSION", "QUALITY", "ANTI_GAMING")
DOMAIN_LENSES = ("SECURITY", "PERFORMANCE", "FAILURE_PATH", "COMPATIBILITY", "UX", "DATA_INTEGRITY")
EVALUATION_LENSES = CORE_LENSES + DOMAIN_LENSES
METRIC_TYPES = CORE_LENSES

FAILURE_CODES = {
    "MISSING_CONTRACT",
    "MALFORMED_CONTRACT",
    "MISSING_METRIC",
    "MISSING_ACCEPTANCE_CRITERIA",
    "UNKNOWN_ACCEPTANCE_CRITERIA",
    "GENERIC_METRIC_ROW",
    "DUPLICATE_METRIC_ROW",
    "STALE_REQUIREMENT_HASH",
    "STALE_AC_DIGEST",
    "CONFLICTS_WITH_REQUIREMENTS",
    "INVALID_METRIC_ENUM",
    "DUPLICATE_ACCEPTANCE_CRITERION",
    "UNSTRUCTURED_HUMAN_SKIP",
    "REQUIREMENT_NOT_ACCEPTED",
    "MISSING_INPUT",
    "MISSING_REQUIRED_SECTION",
    "DUPLICATE_INCLUDED_SECTION",
    "MISSING_RESULT_FILE",
    "CLAUDE_NONZERO_EXIT",
    "MISSING_REVIEW_RERUN_EVIDENCE",
    "REPEATED_CRITICAL_BLOCKED",
    "CLAUDE_TIMEOUT",
    "NO_JSONL_PROGRESS",
    "MALFORMED_JSONL_LOG",
    "MISSING_JSONL_LOG",
    "MALFORMED_RESULT",
    "METRIC_RESULT_NOT_PASS",
    "SUBAGENT_REQUIRED_UNAVAILABLE",
    "MISSING_FINDING_IDENTITY",
    "UNCHANGED_JSONL_OFFSET",
    "EVALUATOR_VERDICT_BLOCKED",
    "STALE_EVALUATION_PASS",
    "REVIEW_ROUND_LIMIT_EXCEEDED",
    "FORBIDDEN_PLANNING_DEPENDENCY",
    "UNKNOWN_EVALUATION_PREREQUISITE",
    "INVALID_MAX_ATTEMPTS",
    "EVALUATOR_INVOCATION_BUDGET_EXCEEDED",
    "EVALUATOR_INVOCATION_LEDGER_INVALID",
    "INVALID_SUPPLEMENTAL_ARTIFACT",
    "STALE_SUPPLEMENTAL_ARTIFACT",
    "INVALID_REVIEW_GUIDELINES_EVIDENCE",
}


@dataclass(frozen=True)
class AcceptanceCriterion:
    ac_id: str
    text: str
    verification: str


@dataclass(frozen=True)
class RequirementDoc:
    path: Path
    frontmatter: dict[str, Any]
    sections: dict[str, str]
    acceptance_criteria: list[AcceptanceCriterion]
    duplicate_ac_ids: list[str]
    duplicate_included_sections: list[str]
    missing_required_sections: list[str]
    normalization_colliding_ac_ids: list[str]


@dataclass
class GateResult:
    ok: bool
    failure_codes: list[str]
    details: list[str]
    payload: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.payload)
        data["ok"] = self.ok
        data["failure_codes"] = sorted(set(self.failure_codes))
        data["details"] = self.details
        return data
