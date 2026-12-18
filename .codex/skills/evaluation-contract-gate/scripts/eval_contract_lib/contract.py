from __future__ import annotations

from pathlib import Path
import hashlib
import json
import re
from typing import Any

from .model import CORE_LENSES, EVALUATION_LENSES, GateResult, METRIC_TYPES
from .requirement import (
    ac_digest,
    implementation_expansion_gate_active,
    read_requirement,
    read_review_state,
    read_review_triggers,
    legacy_requirement_hash,
    requirement_hash,
)



GENERIC_PHRASES = {"tests pass", "manual review", "tbd", "todo", "n/a"}
ACCEPTED_EXPANSION_REVIEW_STATUSES = {
    "EXPANSION_GUARD_SHIP",
}
REVIEW_STATE_SCHEMA_VERSIONS = {
    "requirement_review_state_v1",
    "requirement_review_state_v2",
}
REQUIREMENT_ARTIFACT_REVALIDATION_COMMAND = (
    "python3 .codex/skills/requirement-clarifier/scripts/requirement_artifacts.py "
    "--requirements-root <requirements-root>"
)
FAST_VERIFY_COMMAND = "scripts/verify"
REGRESSION_VERIFY_COMMAND = "scripts/verify --regression"
EXTERNAL_VERIFY_COMMAND = "scripts/verify --external"
OFFICIAL_EXTERNAL_METRICS = frozenset({"EVIDENCE", "BEHAVIOR", "ANTI_GAMING"})
OFFICIAL_EXTERNAL_CRITERIA: dict[str, frozenset[str]] = {}


def review_artifact_diagnostic(requirement_dir: Path, artifact: Any) -> tuple[bool, str]:
    reference = str(artifact or "").strip()
    if not reference:
        return False, "artifact reference is missing"
    if reference in {"none", "inline-transcript"}:
        return False, f"artifact {reference!r} is not durable file evidence"
    candidate = Path(reference)
    if candidate.is_absolute():
        return False, f"artifact {reference!r} must be requirement-relative, not absolute"
    root = requirement_dir.resolve()
    resolved = (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return False, f"artifact {reference!r} resolves outside the requirement directory"
    if not resolved.is_file():
        return False, f"artifact {reference!r} is not an existing requirement-relative file"
    return True, ""


METRIC_GUIDANCE = {
    "CONTRACT": {
        "proof": "contract-preservation evidence",
        "rule": "accepted scope, non-goals, user decisions, and disallowed downgrades remain intact",
        "critical": "the delivered work narrows, replaces, or contradicts the accepted requirement",
    },
    "EVIDENCE": {
        "proof": "reproducible command output and artifact trace",
        "rule": "each completion claim names concrete files, commands, and observable results",
        "critical": "the AC is claimed complete with prose, stale output, reviewer praise, or unrelated checks",
    },
    "BEHAVIOR": {
        "proof": "real product or workflow entrypoint evidence",
        "rule": "the actual CLI, API, validator, runner, or lifecycle path behaves as required",
        "critical": "only mocks, helpers, scaffolds, or same-session substitutes demonstrate behavior",
    },
    "REGRESSION": {
        "proof": "baseline and adjacent-flow regression evidence",
        "rule": "existing public behavior, lifecycle gates, and evidence contracts remain protected",
        "critical": "an affected accepted behavior or verification path lacks regression proof",
    },
    "QUALITY": {
        "proof": "maintainability, structure, error-quality, and safety evidence",
        "rule": "the solution remains understandable, bounded, deterministic, and fit for its workflow surface",
        "critical": "the implementation is brittle, misleading, unmaintainable, unsafe, or materially incomplete",
    },
    "ANTI_GAMING": {
        "proof": "anti-bypass and anti-weakening evidence",
        "rule": "tests, validators, fixtures, prompts, and evidence cannot be weakened or cherry-picked to pass",
        "critical": "success depends on bypassed validators, weakened assertions, hardcoded fixtures, or hidden failures",
    },
    "SECURITY": {
        "proof": "security boundary, permission, authentication, and isolation evidence",
        "rule": "security invariants and attack mitigations remain enforced without unauthorized bypass",
        "critical": "security protections can be bypassed, escalations permitted, or secrets leaked",
    },
    "PERFORMANCE": {
        "proof": "latency, throughput, concurrency, and resource consumption evidence",
        "rule": "operations execute within defined time and memory budgets without regressions",
        "critical": "execution exceeds performance thresholds or introduces severe bottlenecks",
    },
    "FAILURE_PATH": {
        "proof": "error handling, fault injection, recovery, and degradation evidence",
        "rule": "failures fail closed gracefully with typed error codes and actionable recovery",
        "critical": "unhandled exceptions, data corruption, or unrecoverable states occur on failure",
    },
    "COMPATIBILITY": {
        "proof": "backward compatibility, schema migration, and interface stability evidence",
        "rule": "existing callers, storage schemas, and external contracts remain supported",
        "critical": "breaking changes or schema incompatibilities occur without migration",
    },
    "UX": {
        "proof": "user interaction, interface clarity, and feedback evidence",
        "rule": "user-facing flows provide intuitive, clear, and responsive feedback",
        "critical": "user flow is blocked, confusing, misleading, or inaccessible",
    },
    "DATA_INTEGRITY": {
        "proof": "state consistency, atomic mutation, and durability evidence",
        "rule": "all state transitions are validated, consistent, and cryptographically verified",
        "critical": "data loss, inconsistent state, race condition corruption, or hash mismatch occurs",
    },
}



def row_id(requirement_id: str, ac_id: str, metric_type: str) -> str:
    return f"{requirement_id}:{ac_id}:{metric_type}"


def evidence_producer_command(requirement_id: str, ac_id: str, metric_type: str) -> str:
    if metric_type == "REGRESSION":
        return REGRESSION_VERIFY_COMMAND
    if (
        metric_type in OFFICIAL_EXTERNAL_METRICS
        and ac_id in OFFICIAL_EXTERNAL_CRITERIA.get(requirement_id, frozenset())
    ):
        return EXTERNAL_VERIFY_COMMAND
    return FAST_VERIFY_COMMAND


def make_metric_row(requirement_dir: Path, requirement_id: str, criterion: Any, metric_type: str, req_hash: str) -> dict[str, Any]:
    digest = ac_digest(criterion)
    evidence_path = f"{requirement_dir.as_posix()}/evidence.md"
    command = evidence_producer_command(requirement_id, criterion.ac_id, metric_type)
    guidance = METRIC_GUIDANCE[metric_type]
    question = f"For {criterion.ac_id}, does the {metric_type} metric have {guidance['proof']} proving: {criterion.text}"
    return {
        "row_id": row_id(requirement_id, criterion.ac_id, metric_type),
        "acceptance_criterion_id": criterion.ac_id,
        "metric_type": metric_type,
        "required_proof": f"{metric_type} proof requires {guidance['proof']} in {evidence_path} plus `{command}` output for: {criterion.verification or criterion.text}",
        "evidence_source": evidence_path,
        "evidence_producer_command": command,
        "pass_fail_rule": f"PASS only when {guidance['rule']} for {criterion.ac_id}: {criterion.text}",
        "critical_condition": f"CRITICAL when {guidance['critical']} for {criterion.ac_id}.",
        "normalized_ac_digest": digest,
        "requirements_hash": req_hash,
        "evaluation_question": question,
    }


def render_contract(requirement_dir: Path) -> str:
    doc = read_requirement(requirement_dir)
    req_id = str(doc.frontmatter.get("requirement_id"))
    req_hash = requirement_hash(requirement_dir)
    review_triggers = read_review_triggers(requirement_dir)
    rows = [
        make_metric_row(requirement_dir, req_id, criterion, metric_type, req_hash)
        for criterion in doc.acceptance_criteria
        for metric_type in CORE_LENSES
    ]
    return (
        "---\n"
        f"requirement_id: {req_id}\n"
        "schema_version: evaluation-contract-v1\n"
        f"requirements_hash: {req_hash}\n"
        f"subagent_review_required: {str(bool(review_triggers)).lower()}\n"
        "subagent_review_triggers:\n"
        + "".join(f"  - {trigger}\n" for trigger in review_triggers)
        +
        "---\n\n"
        f"# Evaluation Contract: {req_id}\n\n"
        "## Freshness\n\n"
        f"- requirements_hash: `{req_hash}`\n"
        "- hash_rule: canonical requirement semantic payload with ready evaluation status\n\n"
        "## Metric Rubric\n\n"
        "- CONTRACT: preserves accepted requirement scope, non-goals, and user intent.\n"
        "- EVIDENCE: ties every claim to concrete reproducible artifacts.\n"
        "- BEHAVIOR: verifies the real product, CLI, API, workflow, or user path.\n"
        "- REGRESSION: protects likely affected existing behavior and evidence paths.\n"
        "- QUALITY: checks maintainability, safety, clarity, and fit for purpose.\n"
        "- ANTI_GAMING: rejects weakened tests, bypassed validators, hardcoded fixtures, and cherry-picked proof.\n\n"
        "## Metric Rows\n\n"
        "```json\n"
        + json.dumps(rows, indent=2, sort_keys=True)
        + "\n```\n"
    )


def init_contract(requirement_dir: Path, *, mark_ready: bool) -> dict[str, Any]:
    _ = mark_ready
    contract = requirement_dir / "evaluation" / "contract.md"
    contract.parent.mkdir(parents=True, exist_ok=True)
    contract.write_text(render_contract(requirement_dir), encoding="utf-8")
    result = validate_contract(requirement_dir)
    return result.to_dict()


def extract_json_block(text: str) -> list[dict[str, Any]]:
    start = text.find("```json")
    if start == -1:
        raise ValueError("missing json block")
    block_start = text.find("\n", start)
    end = text.rfind("```")
    if block_start == -1 or end <= block_start:
        raise ValueError("malformed json block")
    value = json.loads(text[block_start + 1 : end])
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError("metric rows must be a JSON array of objects")
    return value


def validate_contract(requirement_dir: Path) -> GateResult:
    doc = read_requirement(requirement_dir)
    req_id = str(doc.frontmatter.get("requirement_id"))
    failures: list[str] = []
    details: list[str] = []
    if doc.duplicate_ac_ids:
        failures.append("DUPLICATE_ACCEPTANCE_CRITERION")
        details.append(f"duplicate AC ids: {', '.join(doc.duplicate_ac_ids)}")
    if not doc.acceptance_criteria:
        failures.append("ZERO_ACCEPTANCE_CRITERIA")
        details.append("Acceptance Criteria must contain at least one canonical or legacy AC list item")
    if doc.normalization_colliding_ac_ids:
        failures.append("COLLIDING_ACCEPTANCE_CRITERION")
        details.append("normalization-colliding AC ids: " + ", ".join(doc.normalization_colliding_ac_ids))
    if doc.missing_required_sections:
        failures.append("MISSING_REQUIRED_SECTION")
        details.append(f"missing required sections: {', '.join(doc.missing_required_sections)}")
    if doc.duplicate_included_sections:
        failures.append("DUPLICATE_INCLUDED_SECTION")
        details.append(f"duplicate included sections: {', '.join(doc.duplicate_included_sections)}")
    contract = requirement_dir / "evaluation" / "contract.md"
    if not contract.exists():
        failures.append("MISSING_CONTRACT")
        return GateResult(False, failures, details, {"requirement_id": req_id, "evaluation_contract_status": "BLOCKED"})
    try:
        rows = extract_json_block(contract.read_text(encoding="utf-8"))
    except Exception as exc:
        return GateResult(False, failures + ["MALFORMED_CONTRACT"], details + [str(exc)], {"requirement_id": req_id, "evaluation_contract_status": "BLOCKED"})

    expected_hash = requirement_hash(requirement_dir)
    expected_ac_ids = {criterion.ac_id for criterion in doc.acceptance_criteria}
    contract_ac_ids = {
        str(row.get("acceptance_criterion_id", ""))
        for row in rows
        if str(row.get("acceptance_criterion_id", "")).strip()
    }

    unknown_ac_ids = sorted(contract_ac_ids - expected_ac_ids)
    if unknown_ac_ids:
        failures.append("UNKNOWN_ACCEPTANCE_CRITERIA")
        failures.append("CONFLICTS_WITH_REQUIREMENTS")
        details.append(f"unknown acceptance criteria in contract: {', '.join(unknown_ac_ids)}")

    missing_ac_ids = sorted(expected_ac_ids - contract_ac_ids)
    if missing_ac_ids:
        failures.append("MISSING_ACCEPTANCE_CRITERIA")
        failures.append("MISSING_METRIC")
        details.extend(f"missing acceptance criterion: {ac_id}" for ac_id in missing_ac_ids)

    seen_rows: set[str] = set()
    ac_digests = {criterion.ac_id: ac_digest(criterion) for criterion in doc.acceptance_criteria}
    for row in rows:
        rid = str(row.get("row_id", ""))
        if rid in seen_rows:
            failures.append("DUPLICATE_METRIC_ROW")
            details.append(f"duplicate row_id: {rid}")
        seen_rows.add(rid)
        ac_id = str(row.get("acceptance_criterion_id", ""))
        metric_type = str(row.get("metric_type", ""))
        if metric_type not in EVALUATION_LENSES:
            failures.append("INVALID_METRIC_ENUM")
            details.append(f"invalid metric enum: {metric_type}")
        else:
            if rid != row_id(req_id, ac_id, metric_type):
                failures.append("CONFLICTS_WITH_REQUIREMENTS")
                details.append(f"row id {rid} does not match requirement/ac/metric")
        if row.get("requirements_hash") != expected_hash:
            failures.append("STALE_REQUIREMENT_HASH")
        if ac_id in ac_digests and row.get("normalized_ac_digest") != ac_digests[ac_id]:
            failures.append("STALE_AC_DIGEST")
        if generic_metric_row(row):
            failures.append("GENERIC_METRIC_ROW")
            details.append(f"generic row: {rid}")

    for criterion in doc.acceptance_criteria:
        ac_rows = [row for row in rows if row.get("acceptance_criterion_id") == criterion.ac_id]
        for field in ["required_proof", "pass_fail_rule", "critical_condition"]:
            values = {row.get(field) for row in ac_rows}
            if len(values) < len(ac_rows):
                failures.append("GENERIC_METRIC_ROW")
                details.append(f"{criterion.ac_id} has non-specific {field}")

    status = "CONTRACT_VALID" if not failures else "BLOCKED"
    return GateResult(
        not failures,
        failures,
        details,
        {
            "requirement_id": req_id,
            "evaluation_contract_status": status,
            "contract_validation_status": status,
            "metric_row_count": len(rows),
            "next_action": "start-contract-review" if not failures else "repair contract and rerun validate-contract",
        },
    )


def generic_metric_row(row: dict[str, Any]) -> bool:
    required = [
        "required_proof",
        "evidence_source",
        "evidence_producer_command",
        "pass_fail_rule",
        "critical_condition",
        "evaluation_question",
    ]
    for key in required:
        value = str(row.get(key, "")).strip()
        if not value or value.lower() in GENERIC_PHRASES:
            return True
    source = str(row.get("evidence_source", ""))
    command = str(row.get("evidence_producer_command", ""))
    return not source.endswith((".md", ".json", ".txt", ".toml", ".yml", ".yaml")) or not command


def requirement_contract_readiness(requirement_dir: Path) -> GateResult:
    doc = read_requirement(requirement_dir)
    req_id = str(doc.frontmatter.get("requirement_id"))
    review_state = read_review_state(requirement_dir)
    reviews = review_state.get("reviews", {})
    review_map = reviews if isinstance(reviews, dict) else {}
    schema_version = review_state.get("schema_version")
    schema_supported = schema_version in REVIEW_STATE_SCHEMA_VERSIONS
    post_draft = review_map.get("post_draft", {})
    base_accepted = (
        doc.frontmatter.get("readiness_status") == "Ready"
        and review_state.get("requirement_id") == req_id
        and review_state.get("overall_status") == "SHIP"
        and isinstance(post_draft, dict)
        and post_draft.get("status") == "SHIP"
    )
    expansion = review_map.get("implementation_expansion", {})
    expansion_required = implementation_expansion_gate_active(review_state)
    artifact_ok, artifact_detail = review_artifact_diagnostic(
        requirement_dir,
        expansion.get("artifact") if isinstance(expansion, dict) else None,
    )
    expansion_accepted = not expansion_required or (
        isinstance(expansion, dict)
        and expansion.get("status") in ACCEPTED_EXPANSION_REVIEW_STATUSES
        and artifact_ok
    )
    failures: list[str] = []
    details: list[str] = []
    if not schema_supported:
        failures.append("REQUIREMENT_REVIEW_STATE_SCHEMA_UNSUPPORTED")
        details.append(
            "review-state schema "
            f"{schema_version if schema_version is not None else '<missing>'!r} is unsupported; "
            "expected requirement_review_state_v1 or requirement_review_state_v2"
        )
    if expansion_required and "Implementation Scope Boundaries" not in doc.sections:
        failures.append("IMPLEMENTATION_SCOPE_BOUNDARY_MISSING")
        details.append("add the exact H2 `## Implementation Scope Boundaries` to requirements.md")
    if not base_accepted:
        failures.append("REQUIREMENT_NOT_ACCEPTED")
    if not expansion_accepted:
        failures.append("IMPLEMENTATION_EXPANSION_NOT_ACCEPTED")
        if "implementation_expansion" not in review_map:
            details.append("reviews.implementation_expansion is missing")
        elif not isinstance(expansion, dict):
            details.append("reviews.implementation_expansion must be a mapping")
        elif expansion.get("status") not in ACCEPTED_EXPANSION_REVIEW_STATUSES:
            details.append(
                "reviews.implementation_expansion.status is "
                f"{expansion.get('status', '<missing>')!r}; expected EXPANSION_GUARD_SHIP"
            )
        elif not artifact_ok:
            details.append(artifact_detail)
    if {
        "REQUIREMENT_REVIEW_STATE_SCHEMA_UNSUPPORTED",
        "IMPLEMENTATION_SCOPE_BOUNDARY_MISSING",
        "IMPLEMENTATION_EXPANSION_NOT_ACCEPTED",
    }.intersection(failures):
        details.append(
            "after repair, revalidate with `"
            f"{REQUIREMENT_ARTIFACT_REVALIDATION_COMMAND}`"
        )
    if failures:
        return GateResult(False, failures, details, {"requirement_id": req_id, "evaluation_contract_status": "BLOCKED"})
    skip_result = validate_human_skip(requirement_dir)
    if skip_result is not None:
        return skip_result
    structural = validate_contract(requirement_dir)
    if not structural.ok:
        return structural
    return GateResult(False, ["CONTRACT_REVIEW_REQUIRED"], ["structural CONTRACT_VALID does not imply semantic Contract SHIP"], {
        **structural.payload,
        "next_action": "start-contract-review",
    })


plan_entry = requirement_contract_readiness


def validate_human_skip(requirement_dir: Path) -> GateResult | None:
    doc = read_requirement(requirement_dir)
    req_id = str(doc.frontmatter.get("requirement_id", requirement_dir.name))
    approval = requirement_dir / "evaluation" / "skip-approval.json"
    if not approval.exists() and not approval.is_symlink():
        return None
    if approval.is_symlink() or not approval.is_file():
        return GateResult(False, ["UNSTRUCTURED_HUMAN_SKIP"], [], {
            "requirement_id": req_id, "evaluation_contract_status": "BLOCKED"
        })
    try:
        payload = json.loads(approval.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        payload = {}
    required = {"requirement_id": req_id, "approved_by": "human"}
    exact_hashes = {requirement_hash(requirement_dir), legacy_requirement_hash(requirement_dir)}
    metadata_fields = {"approved_at", "approval_source", "quoted_approval", "scope"}
    valid_scope = payload.get("scope") == "pre-Plan evaluation-contract gate only"
    current_hash = payload.get("requirement_semantic_hash")
    if (not all(payload.get(key) == value for key, value in required.items())
            or not all(str(payload.get(key, "")).strip() for key in metadata_fields)
            or current_hash not in exact_hashes
            or not valid_scope):
        return GateResult(False, ["UNSTRUCTURED_HUMAN_SKIP"], [], {"requirement_id": req_id, "evaluation_contract_status": "BLOCKED"})
    return GateResult(True, [], [], {"requirement_id": req_id, "evaluation_contract_status": "SKIPPED_BY_HUMAN"})


def finding_key(finding: dict[str, Any]) -> str:
    required = [
        "requirement_id",
        "acceptance_criterion_id",
        "metric_row_id",
        "metric_type",
        "finding_category",
        "artifact_path",
        "blocking_condition",
        "expected_proof",
    ]
    missing = [key for key in required if not finding.get(key)]
    if missing:
        raise ValueError("missing finding identity fields: " + ", ".join(missing))
    normalized = {}
    for key in required:
        value = normalize_finding_field(key, str(finding[key]))
        value = re.sub(r"\s+", " ", value)
        if key in {"metric_type", "finding_category"}:
            value = value.lower()
        normalized[key] = value
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def normalize_finding_field(key: str, value: str) -> str:
    value = value.strip()
    if key == "artifact_path":
        value = value.replace("\\", "/")
        value = re.sub(r"^\./+", "", value)
        value = re.sub(r"/+", "/", value)
        return value
    if key in {"blocking_condition", "expected_proof"}:
        value = re.sub(r"`([^`]+)`", r"\1", value)
        value = re.sub(r"(\*\*|__)(.*?)(\*\*|__)", r"\2", value)
        value = re.sub(r"(?i)\bround\s+\d+\b", "round", value)
        value = re.sub(r"(?i)\bline\s+\d+\b", "line", value)
        value = re.sub(r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?\b", "timestamp", value)
    return value
