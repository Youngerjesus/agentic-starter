#!/usr/bin/env python3
"""Deterministic owner-side boundary for post-SHIP constraint-cost artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable, Mapping


TERMINAL_STATUSES = {
    "NO_MATERIAL_FINDINGS",
    "FINDINGS",
    "BLOCKED_INVALID",
    "BLOCKED_UNAVAILABLE",
}
RUNTIME_FAILURE_CAUSES = {
    "unavailable",
    "timeout",
    "interruption",
    "cancellation",
    "non_return",
}
HUMAN_OPTIONS = ["keep", "revise", "defer"]
IMPACT_RANK = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
TOP_LEVEL_FIELDS = {
    "constraint_cost_review_status",
    "requirement_id",
    "requirements_hash",
    "summary",
    "reviewed_scope",
    "no_material_findings_rationale",
    "findings",
    "truncated",
    "omitted_count",
    "human_options",
    "selected_human_option",
    "failure",
}
FINDING_FIELDS = {
    "constraint_ref",
    "origin",
    "protected_outcome",
    "cost_surface",
    "complexity_impact",
    "evidence",
    "why_potentially_unnecessary",
    "relaxation_option",
    "relaxation_risk",
    "human_decision_required",
}


class ArtifactValidationError(ValueError):
    """Raised when reviewer output violates the accepted artifact contract."""


def _require_exact_fields(value: Mapping[str, Any], expected: set[str], context: str) -> None:
    actual = set(value)
    if actual != expected:
        missing = sorted(expected - actual)
        unexpected = sorted(actual - expected)
        raise ArtifactValidationError(
            f"{context} fields mismatch; missing={missing}, unexpected={unexpected}"
        )


def _require_non_empty_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ArtifactValidationError(f"{field} must be a non-empty string")
    return value


def _require_string_list(value: Any, field: str, *, non_empty: bool) -> list[str]:
    if not isinstance(value, list) or (non_empty and not value):
        qualifier = "non-empty " if non_empty else ""
        raise ArtifactValidationError(f"{field} must be a {qualifier}list of strings")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ArtifactValidationError(f"{field} must contain only non-empty strings")
    return value


def _normalized_constraint_refs(constraint_refs: Iterable[str]) -> set[str]:
    refs: set[str] = set()
    for ref in constraint_refs:
        if not isinstance(ref, str) or not ref.strip():
            raise ArtifactValidationError("constraint_refs must contain only non-empty strings")
        refs.add(ref)
    return refs


def _validate_finding(finding: Any, *, constraint_refs: set[str], index: int) -> None:
    if not isinstance(finding, Mapping):
        raise ArtifactValidationError(f"findings[{index}] must be an object")
    _require_exact_fields(finding, FINDING_FIELDS, f"findings[{index}]")

    constraint_ref = _require_non_empty_string(
        finding["constraint_ref"], f"findings[{index}].constraint_ref"
    )
    if constraint_ref not in constraint_refs:
        raise ArtifactValidationError(
            f"findings[{index}].constraint_ref does not resolve in the supplied reference set"
        )

    for field in FINDING_FIELDS - {
        "constraint_ref",
        "complexity_impact",
        "human_decision_required",
    }:
        _require_non_empty_string(finding[field], f"findings[{index}].{field}")

    if (
        not isinstance(finding["complexity_impact"], str)
        or finding["complexity_impact"] not in IMPACT_RANK
    ):
        raise ArtifactValidationError(
            f"findings[{index}].complexity_impact must be HIGH, MEDIUM, or LOW"
        )
    if finding["human_decision_required"] is not True:
        raise ArtifactValidationError(
            f"findings[{index}].human_decision_required must be true"
        )


def validate_terminal_artifact(
    artifact: Mapping[str, Any],
    *,
    requirement_id: str,
    requirements_hash: str,
    constraint_refs: Iterable[str],
) -> dict[str, Any]:
    """Validate one terminal artifact against current owner-supplied authority."""

    if not isinstance(artifact, Mapping):
        raise ArtifactValidationError("artifact must be an object")
    _require_exact_fields(artifact, TOP_LEVEL_FIELDS, "artifact")

    _require_non_empty_string(requirement_id, "current requirement_id")
    _require_non_empty_string(requirements_hash, "current requirements_hash")

    if artifact["requirement_id"] != requirement_id:
        raise ArtifactValidationError("artifact requirement_id does not match current requirement")
    if artifact["requirements_hash"] != requirements_hash:
        raise ArtifactValidationError("artifact requirements_hash is not current")

    status = artifact["constraint_cost_review_status"]
    if not isinstance(status, str) or status not in TERMINAL_STATUSES:
        raise ArtifactValidationError("constraint_cost_review_status is not terminal")

    _require_non_empty_string(artifact["summary"], "summary")
    if artifact["human_options"] != HUMAN_OPTIONS:
        raise ArtifactValidationError("human_options must be keep, revise, defer in that order")
    if artifact["selected_human_option"] is not None:
        raise ArtifactValidationError("selected_human_option must remain null")

    findings = artifact["findings"]
    if not isinstance(findings, list):
        raise ArtifactValidationError("findings must be a list")
    if len(findings) > 5:
        raise ArtifactValidationError("findings must contain at most five items")

    refs = _normalized_constraint_refs(constraint_refs)
    for index, finding in enumerate(findings):
        _validate_finding(finding, constraint_refs=refs, index=index)

    ordering = [
        (IMPACT_RANK[finding["complexity_impact"]], finding["constraint_ref"])
        for finding in findings
    ]
    if ordering != sorted(ordering):
        raise ArtifactValidationError(
            "findings must be ordered by impact and then constraint_ref ascending"
        )

    if type(artifact["truncated"]) is not bool:
        raise ArtifactValidationError("truncated must be a boolean")
    omitted_count = artifact["omitted_count"]
    if type(omitted_count) is not int or omitted_count < 0:
        raise ArtifactValidationError("omitted_count must be a non-negative integer")
    if artifact["truncated"]:
        if status != "FINDINGS" or len(findings) != 5 or omitted_count < 1:
            raise ArtifactValidationError(
                "truncated output requires FINDINGS, five returned findings, and positive omitted_count"
            )
    elif omitted_count != 0:
        raise ArtifactValidationError("non-truncated output must set omitted_count to zero")

    rationale = artifact["no_material_findings_rationale"]
    failure = artifact["failure"]
    if status == "FINDINGS":
        if not findings:
            raise ArtifactValidationError("FINDINGS requires at least one finding")
        if rationale is not None or failure is not None:
            raise ArtifactValidationError("FINDINGS cannot contain no-finding rationale or failure")
        _require_string_list(artifact["reviewed_scope"], "reviewed_scope", non_empty=True)
    elif status == "NO_MATERIAL_FINDINGS":
        if findings or artifact["truncated"] or omitted_count:
            raise ArtifactValidationError("NO_MATERIAL_FINDINGS requires an empty complete result")
        _require_string_list(artifact["reviewed_scope"], "reviewed_scope", non_empty=True)
        _require_non_empty_string(rationale, "no_material_findings_rationale")
        if failure is not None:
            raise ArtifactValidationError("NO_MATERIAL_FINDINGS cannot contain failure")
    else:
        if findings or artifact["truncated"] or omitted_count:
            raise ArtifactValidationError("blocked output cannot contain findings or truncation")
        _require_string_list(artifact["reviewed_scope"], "reviewed_scope", non_empty=False)
        if rationale is not None:
            raise ArtifactValidationError("blocked output cannot contain no-finding rationale")
        if not isinstance(failure, Mapping):
            raise ArtifactValidationError("blocked output requires failure details")
        _require_exact_fields(failure, {"cause", "detail"}, "failure")
        _require_non_empty_string(failure["detail"], "failure.detail")
        if (
            status == "BLOCKED_UNAVAILABLE"
            and (
                not isinstance(failure["cause"], str)
                or failure["cause"] not in RUNTIME_FAILURE_CAUSES
            )
        ):
            raise ArtifactValidationError("BLOCKED_UNAVAILABLE has an unsupported cause")
        if status == "BLOCKED_INVALID" and failure["cause"] != "invalid_output":
            raise ArtifactValidationError("BLOCKED_INVALID cause must be invalid_output")

    return dict(artifact)


def _blocked_artifact(
    *,
    status: str,
    requirement_id: str,
    requirements_hash: str,
    cause: str,
    detail: str,
) -> dict[str, Any]:
    _require_non_empty_string(detail, "detail")
    return {
        "constraint_cost_review_status": status,
        "requirement_id": requirement_id,
        "requirements_hash": requirements_hash,
        "summary": f"Post-SHIP constraint-cost review ended with {status}: {cause}.",
        "reviewed_scope": [],
        "no_material_findings_rationale": None,
        "findings": [],
        "truncated": False,
        "omitted_count": 0,
        "human_options": list(HUMAN_OPTIONS),
        "selected_human_option": None,
        "failure": {"cause": cause, "detail": detail},
    }


def classify_runtime_failure(
    *,
    requirement_id: str,
    requirements_hash: str,
    cause: str,
    detail: str,
) -> dict[str, Any]:
    """Map an observed invocation failure to visible non-blocking advisory state."""

    if not isinstance(cause, str) or cause not in RUNTIME_FAILURE_CAUSES:
        raise ValueError(f"unsupported runtime failure cause: {cause}")
    return _blocked_artifact(
        status="BLOCKED_UNAVAILABLE",
        requirement_id=requirement_id,
        requirements_hash=requirements_hash,
        cause=cause,
        detail=detail,
    )


def classify_reviewer_output(
    output: str | Mapping[str, Any],
    *,
    requirement_id: str,
    requirements_hash: str,
    constraint_refs: Iterable[str],
) -> dict[str, Any]:
    """Return valid output or a current-hash BLOCKED_INVALID artifact."""

    try:
        artifact = json.loads(output) if isinstance(output, str) else output
        return validate_terminal_artifact(
            artifact,
            requirement_id=requirement_id,
            requirements_hash=requirements_hash,
            constraint_refs=constraint_refs,
        )
    except (ArtifactValidationError, json.JSONDecodeError, TypeError) as exc:
        return _blocked_artifact(
            status="BLOCKED_INVALID",
            requirement_id=requirement_id,
            requirements_hash=requirements_hash,
            cause="invalid_output",
            detail=str(exc) or exc.__class__.__name__,
        )


def persist_terminal_artifact(
    requirements_root: Path | str,
    artifact: Mapping[str, Any],
    *,
    requirement_id: str,
    requirements_hash: str,
    constraint_refs: Iterable[str],
) -> str:
    """Validate and persist the one canonical requirement-relative JSON artifact."""

    if Path(requirement_id).name != requirement_id or requirement_id in {".", ".."}:
        raise ArtifactValidationError("requirement_id must be one safe path segment")
    validated = validate_terminal_artifact(
        artifact,
        requirement_id=requirement_id,
        requirements_hash=requirements_hash,
        constraint_refs=constraint_refs,
    )
    relative_path = Path("requirements") / requirement_id / "reviews/post-ship-constraint-cost.json"
    destination = Path(requirements_root) / requirement_id / "reviews/post-ship-constraint-cost.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(validated, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return relative_path.as_posix()


def render_handoff_envelope(
    artifact: Mapping[str, Any],
    *,
    artifact_path: str,
    requirement_ship_status: str,
) -> dict[str, Any]:
    """Expose terminal advisory evidence without changing SHIP or handoff eligibility."""

    if requirement_ship_status != "SHIP":
        raise ValueError("post-SHIP advisory handoff requires existing SHIP status")
    if not isinstance(artifact, Mapping):
        raise ArtifactValidationError("handoff artifact must be an object")
    status = artifact.get("constraint_cost_review_status")
    if not isinstance(status, str) or status not in TERMINAL_STATUSES:
        raise ArtifactValidationError("handoff artifact status is not terminal")
    summary = _require_non_empty_string(artifact.get("summary"), "summary")
    path = _require_non_empty_string(artifact_path, "artifact_path")
    return {
        "requirement_ship_status": requirement_ship_status,
        "handoff_eligible": True,
        "constraint_cost_advisory": {
            "status": status,
            "summary": summary,
            "artifact_path": path,
        },
    }
