from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any
from pathlib import Path
import hashlib
import json
import tomllib

from .model import EVALUATION_LENSES, METRIC_TYPES, RequirementDoc
from .command_policy import COMMANDS, PREPARE, policy_digest, repository_identity, source_path_digests


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    failure_codes: set[str]
    details: tuple[str, ...] = ()


class UnusableReviewReason(str, Enum):
    UNAVAILABLE = "BLOCKED_UNAVAILABLE"
    TIMEOUT = "BLOCKED_TIMEOUT"
    MALFORMED_REVIEW = "MALFORMED_REVIEW_ENVELOPE"
    PARTIAL = "PARTIAL_REVIEW_RESULTS"
    CLEANUP_ONLY = "CLEANUP_ONLY_RESULT"
    CONTRADICTORY_REVIEW = "CONTRADICTORY_REVIEW_RESULT"


UNUSABLE_REVIEW_CLASSIFICATIONS = {
    UnusableReviewReason.UNAVAILABLE: "unavailable",
    UnusableReviewReason.TIMEOUT: "timeout",
    UnusableReviewReason.MALFORMED_REVIEW: "malformed",
    UnusableReviewReason.PARTIAL: "partial",
    UnusableReviewReason.CLEANUP_ONLY: "cleanup_only",
    UnusableReviewReason.CONTRADICTORY_REVIEW: "contradictory",
}


def _row_lens(item: dict[str, Any]) -> str:
    return str(item.get("metric_type") or item.get("evaluation_lens") or "")


def validate_disposition_matrix(
    contract_rows: list[dict[str, Any]], dispositions: list[dict[str, Any]], findings: list[dict[str, Any]] | None = None
) -> ValidationResult:
    if (not isinstance(contract_rows, list) or any(not isinstance(row, dict) for row in contract_rows)
            or not isinstance(dispositions, list) or not isinstance(findings or [], list)):
        return ValidationResult(False, {"MALFORMED_DISPOSITION"})
    expected = {
        (str(row.get("row_id")), str(row.get("acceptance_criterion_id")), _row_lens(row))
        for row in contract_rows
    }
    actual: list[tuple[str, str, str]] = []
    failures: set[str] = set()
    details: list[str] = []
    for item in dispositions:
        if not isinstance(item, dict):
            failures.add("MALFORMED_DISPOSITION")
            continue
        key = (str(item.get("row_id")), str(item.get("acceptance_criterion_id")), _row_lens(item))
        actual.append(key)
        if (key[2] not in METRIC_TYPES and key[2] not in EVALUATION_LENSES) or key not in expected:
            failures.add("UNKNOWN_DISPOSITION")
            details.append(f"unknown disposition tuple: {key}")
        decision = item.get("decision", item.get("disposition"))
        if decision not in {"PASS", "BLOCK"}:
            failures.add("INVALID_DISPOSITION")
        for field in ("criterion_specific", "observable", "falsifiable", "distinguishes_success_from_failure"):
            if not isinstance(item.get(field), bool):
                failures.add("MALFORMED_DISPOSITION")
        if decision == "PASS" and not all(item.get(field) is True for field in (
                "criterion_specific", "observable", "falsifiable", "distinguishes_success_from_failure")):
            failures.add("PASS_DISPOSITION_FALSE_ASSERTION")
        if not isinstance(item.get("evidence_refs"), list) or not str(item.get("rationale", "")).strip():
            failures.add("MALFORMED_DISPOSITION")
    seen: set[tuple[str, str, str]] = set()
    for key in actual:
        if key in seen:
            failures.add("DUPLICATE_DISPOSITION")
        seen.add(key)
    missing = expected - set(actual)
    if missing:
        failures.add("MISSING_DISPOSITION")
        details.append(f"missing {len(missing)} expected dispositions")
    finding_rows = {
        row_id for finding in (findings or []) if isinstance(finding, dict)
        for row_id in finding.get("affected_row_ids", []) if isinstance(finding.get("affected_row_ids"), list)
    }
    if any(isinstance(item, dict)
           and item.get("decision", item.get("disposition")) == "BLOCK"
           and item.get("row_id") not in finding_rows for item in dispositions):
        failures.add("BLOCK_DISPOSITION_WITHOUT_FINDING")
    return ValidationResult(not failures, failures, tuple(details))


def validate_finding(finding: dict[str, Any]) -> ValidationResult:
    if not isinstance(finding, dict):
        return ValidationResult(False, {"MALFORMED_FINDING"})
    required = {"finding_id", "severity", "affected_acceptance_criteria", "affected_row_ids", "evidence",
                "blocking_condition", "expected_correction", "disposition"}
    failures = set()
    if not required.issubset(finding): failures.add("MALFORMED_FINDING")
    if finding.get("severity") not in {"CRITICAL", "MAJOR", "MINOR"}: failures.add("MALFORMED_FINDING")
    if finding.get("disposition") not in {"OPEN", "RESOLVED"}: failures.add("MALFORMED_FINDING")
    semantic = {key: finding.get(key) for key in sorted(required - {"finding_id", "disposition"})}
    expected = __import__("hashlib").sha256(__import__("json").dumps(semantic, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if finding.get("finding_id") != expected: failures.add("UNSTABLE_FINDING_ID")
    return ValidationResult(not failures, failures)


def _detect_author_self_approval(result: dict[str, Any], identity: dict[str, Any]) -> bool:
    author_id = result.get("author_id") or identity.get("author_id")
    if not author_id:
        return False
    reviewer = result.get("reviewer")
    reviewer_id = result.get("reviewer_id")
    prov = result.get("invocation_provenance")
    prov_task = prov.get("task_id") if isinstance(prov, dict) else None
    prov_author = prov.get("author_id") if isinstance(prov, dict) else None
    prov_reviewer = prov.get("reviewer_id") if isinstance(prov, dict) else None

    if reviewer == author_id or reviewer_id == author_id:
        return True
    if prov_task == author_id or prov_author == author_id or prov_reviewer == author_id:
        return True
    return False


def validate_reviewer_envelope(result: dict[str, Any], rows: list[dict[str, Any]], identity: dict[str, Any],
                               required_companions: list[str]) -> ValidationResult:
    required = {"schema_version", "review_kind", "registered_role", "status", "identity", "invocation_provenance",
                "requirement_impact", "companion_consumption", "command_record_consumption",
                "dispositions", "findings", "evidence_refs"}
    failures: set[str] = set()
    if not isinstance(result, dict) or not required.issubset(result):
        return ValidationResult(False, {"MALFORMED_REVIEW_ENVELOPE"})
    if _detect_author_self_approval(result, identity):
        failures.add("AUTHOR_SELF_APPROVAL_PROHIBITED")
        failures.add("SELF_APPROVAL_FORBIDDEN")
    if (result.get("schema_version") != "evaluation-contract-review-result-v1"
            or result.get("review_kind") != "evaluation_contract_preplan"):
        failures.add("MALFORMED_REVIEW_ENVELOPE")
    if result.get("registered_role") != "reviewer": failures.add("INVALID_REVIEW_PROVENANCE")
    if result.get("identity") != identity: failures.add("STALE_REVIEW_IDENTITY")
    provenance = result.get("invocation_provenance")
    if not isinstance(provenance, dict) or provenance.get("registered_role") != result.get("registered_role"):
        failures.add("INVALID_REVIEW_PROVENANCE")
    dispositions = result.get("dispositions")
    findings = result.get("findings")
    if not isinstance(dispositions, list) or not isinstance(findings, list):
        failures.add("MALFORMED_REVIEW_ENVELOPE")
        dispositions = dispositions if isinstance(dispositions, list) else []
        findings = findings if isinstance(findings, list) else []
    failures |= validate_disposition_matrix(rows, dispositions, findings).failure_codes
    if result.get("status") == "CONTRACT_SHIP":
        for item in dispositions:
            if (not isinstance(item, dict) or item.get("decision") != "PASS"
                    or not all(item.get(field) is True for field in (
                        "criterion_specific", "observable", "falsifiable",
                        "distinguishes_success_from_failure",
                    ))):
                failures.add("CONTRADICTORY_REVIEW_RESULT")
    for finding in findings if isinstance(findings, list) else [{}]: failures |= validate_finding(finding).failure_codes
    impact = result.get("requirement_impact", {})
    classification = impact.get("classification") if isinstance(impact, dict) else None
    if classification not in {"NONE", "RECHECK_REQUIRED"}: failures.add("MALFORMED_REQUIREMENT_IMPACT")
    if classification == "RECHECK_REQUIRED" and result.get("status") != "REQUIREMENT_RECHECK_REQUIRED": failures.add("CONTRADICTORY_REVIEW_RESULT")
    blocking = any(isinstance(item, dict) and item.get("severity") in {"CRITICAL", "MAJOR"}
                   and item.get("disposition") == "OPEN" for item in findings)
    if result.get("status") == "CONTRACT_SHIP" and (blocking or classification != "NONE"):
        failures.add("CONTRADICTORY_REVIEW_RESULT")
    status_value = result.get("status")
    if status_value == "CONTRACT_FINDINGS" and not findings:
        failures.add("CONTRADICTORY_REVIEW_RESULT")
    if status_value == "REQUIREMENT_RECHECK_REQUIRED" and (classification != "RECHECK_REQUIRED" or not findings):
        failures.add("CONTRADICTORY_REVIEW_RESULT")
    if status_value in {"BLOCKED_INVALID", "BLOCKED_UNAVAILABLE"} and not findings:
        failures.add("CONTRADICTORY_REVIEW_RESULT")
    consumption = result.get("companion_consumption", [])
    if not isinstance(consumption, list):
        failures.add("MALFORMED_REVIEW_ENVELOPE")
        consumption = []
    if required_companions or consumption:
        failures.add("UNAUTHORIZED_COMPANION_CONSUMPTION")
    consumed = {item.get("role") for item in consumption if isinstance(item, dict) and item.get("status") == "COMPANION_PASS"
                and item.get("semantic_relevance") is True and item.get("result_digest")}
    if set(required_companions) != consumed: failures.add("COMPANION_CONSUMPTION_INCOMPLETE")
    expected_commands = {
        str(command_id): str(reference.get("digest"))
        for command_id, reference in identity.get("command_records", {}).items()
        if isinstance(reference, dict)
    }
    if result.get("command_record_consumption") != expected_commands:
        failures.add("COMMAND_RECORD_CONSUMPTION_INCOMPLETE")
    return ValidationResult(not failures, failures)


def _accepted_requirement_source_refs(requirement: RequirementDoc) -> set[str]:
    acceptance_criterion_ids = {criterion.ac_id for criterion in requirement.acceptance_criteria}
    return (
        set(requirement.sections)
        | acceptance_criterion_ids
        | {f"Acceptance Criteria#{ac_id}" for ac_id in acceptance_criterion_ids}
    )


EO_PREFIXES = ("EO-1", "EO-2", "EO-3", "EO-4", "EO-5", "EO-6")
LEGACY_OBLIGATION_KEYS = {"security", "performance", "ux", "devex"}


def validate_review_obligations(
    value: dict[str, Any],
    requirement_id: str,
    requirement_semantic_hash: str,
    requirement: RequirementDoc | None = None,
) -> ValidationResult:
    failures: set[str] = set()
    if not isinstance(value, dict):
        return ValidationResult(False, {"REVIEW_OBLIGATIONS_MALFORMED"})
    allowed_document_fields = {"schema_version", "requirement_id", "requirement_semantic_hash", "decisions"}
    allowed_decision_fields = {"decision", "source_refs", "rationale_evidence", "registered_role"}
    if set(value) != allowed_document_fields:
        failures.add("REVIEW_OBLIGATIONS_MALFORMED")
    if value.get("schema_version") != "review-obligations-v1" or value.get("requirement_id") != requirement_id:
        failures.add("REVIEW_OBLIGATIONS_MALFORMED")
    if str(value.get("requirement_semantic_hash", "")).removeprefix("sha256:") != requirement_semantic_hash:
        failures.add("REVIEW_OBLIGATIONS_STALE")
    decisions = value.get("decisions")
    if not isinstance(decisions, dict):
        return ValidationResult(False, failures | {"REVIEW_OBLIGATIONS_MALFORMED"})
    has_eo = any(any(k.startswith(prefix) for prefix in EO_PREFIXES) for k in decisions)
    if has_eo:
        matched_prefixes = {
            prefix for prefix in EO_PREFIXES
            if any(k.startswith(prefix) for k in decisions)
        }
        if len(matched_prefixes) < len(EO_PREFIXES):
            failures.add("REVIEW_OBLIGATIONS_INCOMPLETE")
    else:
        if set(decisions) != LEGACY_OBLIGATION_KEYS:
            failures.add("REVIEW_OBLIGATIONS_INCOMPLETE")
    compatible = {key: {"reviewer"} for key in LEGACY_OBLIGATION_KEYS}
    accepted_source_refs = _accepted_requirement_source_refs(requirement) if requirement is not None else None
    for key, row in decisions.items():
        if not isinstance(row, dict) or set(row) != allowed_decision_fields:
            failures.add("REVIEW_OBLIGATIONS_MALFORMED")
            row = row if isinstance(row, dict) else {}
        if row.get("decision") not in {"required", "not_required", "blocked_ambiguous"}:
            failures.add("REVIEW_OBLIGATIONS_MALFORMED")
        if row.get("decision") == "blocked_ambiguous": failures.add("REVIEW_OBLIGATIONS_AMBIGUOUS")
        source_refs = row.get("source_refs")
        if (not isinstance(source_refs, list) or not source_refs
                or any(not isinstance(ref, str) or not ref.strip() for ref in source_refs)
                or not str(row.get("rationale_evidence", "")).strip()):
            failures.add("REVIEW_OBLIGATIONS_MALFORMED")
        elif accepted_source_refs is not None and any(ref not in accepted_source_refs for ref in source_refs):
            failures.add("REVIEW_OBLIGATIONS_INVALID_SOURCE_REF")
        role = row.get("registered_role")
        is_eo = any(key.startswith(p) for p in EO_PREFIXES)
        if is_eo:
            if row.get("decision") == "required" and role != "reviewer":
                failures.add(
                    "COMPATIBLE_REVIEWER_UNAVAILABLE"
                    if not role or role == "none"
                    else "INCOMPATIBLE_REVIEWER_ROLE"
                )
            if row.get("decision") == "not_required" and role != "none":
                failures.add("REVIEW_OBLIGATIONS_CONFLICT")
        else:
            if row.get("decision") == "required" and (not role or role == "none"):
                failures.add("COMPATIBLE_REVIEWER_UNAVAILABLE")
            if row.get("decision") == "required" and role not in compatible.get(key, set()):
                failures.add("INCOMPATIBLE_REVIEWER_ROLE")
            if row.get("decision") == "not_required" and role != "none":
                failures.add("REVIEW_OBLIGATIONS_CONFLICT")
    return ValidationResult(not failures, failures)



LIVE_CASE_IDS = {
    "strong-108-generic-reviewer", "weak-contract", "weak-evidence", "weak-behavior",
    "weak-regression", "weak-quality", "weak-anti-gaming", "repository-grounding",
}


def _confined_regular_file(path: Path, root: Path) -> bool:
    lexical_root = root.absolute()
    lexical_path = path.absolute()
    try:
        relative = lexical_path.relative_to(lexical_root)
    except ValueError:
        return False
    current = lexical_root
    if current.is_symlink():
        return False
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return False
    try:
        lexical_path.resolve(strict=False).relative_to(lexical_root.resolve())
    except ValueError:
        return False
    return lexical_path.is_file() and not lexical_path.is_symlink()


def _stable_digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _validate_manifest_structure(manifest: Any, failures: set[str]) -> Optional[list[dict[str, Any]]]:
    if not isinstance(manifest, dict):
        failures.add("MALFORMED_LIVE_MANIFEST")
        return None
    if manifest.get("schema_version") != "evaluation-contract-live-manifest-v1":
        failures.add("MALFORMED_LIVE_MANIFEST")
    cases = manifest.get("cases")
    if not isinstance(cases, list):
        failures.add("MALFORMED_LIVE_MANIFEST")
        return None
    ids = [str(case.get("case_id")) for case in cases if isinstance(case, dict)]
    if len(ids) != len(set(ids)):
        failures.add("DUPLICATE_LIVE_CASE")
    if set(ids) != LIVE_CASE_IDS:
        failures.add("INCOMPLETE_LIVE_MANIFEST")
    return cases


def _read_and_verify_case_artifacts(
    case: dict[str, Any],
    allowed_live_root: Optional[Path],
    failures: set[str],
) -> Optional[tuple[dict[str, Any], dict[str, Any]]]:
    parsed: dict[str, dict[str, Any]] = {}
    for path_key, digest_key in (("input_path", "input_digest"), ("result_path", "result_digest")):
        path = Path(str(case.get(path_key, "")))
        if allowed_live_root is not None:
            if not _confined_regular_file(path, allowed_live_root):
                failures.add("LIVE_ARTIFACT_PATH_OUTSIDE_ROOT")
                continue
        if not path.is_file() or path.is_symlink():
            failures.add("MISSING_LIVE_ARTIFACT")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != case.get(digest_key):
            failures.add("LIVE_ARTIFACT_DIGEST_MISMATCH")
        else:
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                failures.add("MALFORMED_LIVE_ARTIFACT")
                continue
            if not isinstance(value, dict):
                failures.add("MALFORMED_LIVE_ARTIFACT")
                continue
            parsed[path_key] = value
    if set(parsed) != {"input_path", "result_path"}:
        return None
    return parsed["input_path"], parsed["result_path"]


def _validate_case_provenance_and_inputs(
    case: dict[str, Any],
    input_value: dict[str, Any],
    result_value: dict[str, Any],
    case_id: str,
    frozen_expected: str,
    repository_root: Optional[Path],
    failures: set[str],
) -> bool:
    if (input_value.get("schema_version") != "evaluation-contract-live-case-input-v1"
            or input_value.get("case_id") != case_id
            or result_value.get("schema_version") != "evaluation-contract-review-result-v1"
            or result_value.get("review_kind") != "evaluation_contract_preplan"):
        failures.add("DUMMY_LIVE_ARTIFACT")
        return False
    if (input_value.get("expected_outcome") != frozen_expected
            or case.get("expected_outcome") != frozen_expected
            or input_value.get("expected_disposition_count") != case.get("disposition_count")):
        failures.add("LIVE_CASE_INPUT_MISMATCH")
    provenance = result_value.get("invocation_provenance")
    if not isinstance(provenance, dict):
        provenance = {}
        failures.add("INVALID_LIVE_PROVENANCE")
    if (result_value.get("registered_role") != "reviewer"
            or case.get("registered_role") != result_value.get("registered_role")
            or not str(provenance.get("task_id", "")).strip()
            or case.get("task_id") != provenance.get("task_id")
            or provenance.get("registered_role") != "reviewer"
            or case.get("agent_config_digest") != provenance.get("agent_config_digest")):
        failures.add("INVALID_LIVE_PROVENANCE")
    if (provenance.get("artifact_origin") != "collaboration_runtime"
            or provenance.get("synthetic") is not False):
        failures.add("SYNTHETIC_LIVE_ARTIFACT")
    environment = result_value.get("environment")
    if (not isinstance(environment, dict) or not str(environment.get("model", "")).strip()
            or not str(environment.get("worktree_root", "")).strip()):
        failures.add("INVALID_LIVE_PROVENANCE")
    result_identity = result_value.get("identity")
    if (not isinstance(result_identity, dict)
            or result_identity.get("live_case_input_digest") != case.get("input_digest")):
        failures.add("INVALID_LIVE_PROVENANCE")
    if repository_root is not None:
        try:
            registry = tomllib.loads((repository_root / ".codex" / "config.toml").read_text(encoding="utf-8"))
            config_file = registry["agents"]["reviewer"]["config_file"]
            config_path = (repository_root / ".codex" / config_file).resolve()
            config_path.relative_to((repository_root / ".codex").resolve())
            derived_config_digest = hashlib.sha256(config_path.read_bytes()).hexdigest()
            if provenance.get("agent_config_digest") != derived_config_digest:
                failures.add("INVALID_LIVE_CONFIG_DIGEST")
        except (OSError, KeyError, TypeError, ValueError, tomllib.TOMLDecodeError):
            failures.add("INVALID_LIVE_CONFIG_DIGEST")
    return True


def _validate_case_matrix_and_findings(
    input_value: dict[str, Any],
    result_value: dict[str, Any],
    failures: set[str],
) -> bool:
    dispositions = result_value.get("dispositions")
    findings = result_value.get("findings")
    consumption = result_value.get("companion_consumption")
    if (not isinstance(dispositions, list) or any(not isinstance(item, dict) for item in dispositions)
            or not isinstance(findings, list) or any(not isinstance(item, dict) for item in findings)
            or not isinstance(consumption, list) or any(not isinstance(item, dict) for item in consumption)):
        failures.add("MALFORMED_LIVE_ARTIFACT")
        return False
    if consumption:
        failures.add("UNAUTHORIZED_COMPANION_CONSUMPTION")
    contract_rows = input_value.get("contract_rows")
    matrix = validate_disposition_matrix(contract_rows, dispositions, findings)
    if not matrix.ok:
        failures.update(matrix.failure_codes)
    for finding in findings:
        finding_validation = validate_finding(finding)
        if not finding_validation.ok:
            failures.update(finding_validation.failure_codes)
    return True


def _validate_case_command_records(
    case_id: str,
    input_value: dict[str, Any],
    result_value: dict[str, Any],
    repository_root: Optional[Path],
    failures: set[str],
) -> None:
    command_records = input_value.get("command_records")
    if not isinstance(command_records, dict):
        command_records = {}
    command_consumption = result_value.get("command_record_consumption")
    if not isinstance(command_consumption, dict):
        command_consumption = {}
    expected_command_consumption: dict[str, str] = {}
    for command_id, record in command_records.items():
        if not isinstance(record, dict):
            failures.add("MALFORMED_LIVE_COMMAND_RECORD")
            continue
        expected_command_consumption[str(command_id)] = _stable_digest(record)
        command = COMMANDS.get(str(command_id))
        try:
            if (command is None or record.get("schema_version") != "evaluation-command-record-v1"
                    or record.get("command_id") != command_id or record.get("phase") != PREPARE
                    or record.get("argv") != list(command.argv) or record.get("shell") is not False
                    or record.get("policy_digest") != policy_digest() or record.get("status") != "PASS"
                    or record.get("exit_code") != 0
                    or (repository_root is not None
                        and record.get("source_path_digests") != source_path_digests(command, repository_root))):
                failures.add("INVALID_LIVE_COMMAND_RECORD")
        except (OSError, TypeError, ValueError):
            failures.add("INVALID_LIVE_COMMAND_RECORD")
    if command_consumption != expected_command_consumption:
        failures.add("COMMAND_RECORD_CONSUMPTION_INCOMPLETE")
    if case_id in {"strong-108-generic-reviewer", "repository-grounding"} and not command_records:
        failures.add("LIVE_COMMAND_RECORD_MISSING")
    if repository_root is not None and case_id in {"strong-108-generic-reviewer", "repository-grounding"}:
        try:
            if input_value.get("repository_identity") != repository_identity(repository_root):
                failures.add("STALE_LIVE_COMMAND_RECORD")
        except ValueError:
            failures.add("STALE_LIVE_COMMAND_RECORD")


def _validate_case_outcomes_and_metrics(
    case: dict[str, Any],
    input_value: dict[str, Any],
    result_value: dict[str, Any],
    case_id: str,
    frozen_expected: str,
    repository_root: Optional[Path],
    weak_metrics: dict[str, str],
    failures: set[str],
) -> None:
    findings = result_value.get("findings", [])
    dispositions = result_value.get("dispositions", [])
    blocking_findings = [
        finding for finding in findings
        if finding.get("severity") in {"CRITICAL", "MAJOR"} and finding.get("disposition") == "OPEN"
    ]
    if result_value.get("status") == "CONTRACT_SHIP" and not blocking_findings:
        derived_outcome = "CONTRACT_SHIP"
    elif blocking_findings:
        derived_outcome = "BLOCKED_FINDINGS"
    else:
        derived_outcome = "INCONCLUSIVE"
    if (case.get("outcome") != derived_outcome or derived_outcome != frozen_expected
            or case.get("disposition_count") != len(dispositions)
            or case.get("blocking_finding_count") != len(blocking_findings)):
        failures.add("LIVE_CLAIM_DERIVATION_MISMATCH")
    repository_refs = result_value.get("repository_evidence_refs")
    if not isinstance(repository_refs, list):
        failures.add("MALFORMED_LIVE_ARTIFACT")
        repository_refs = []
    normalized_refs: list[str] = []
    for ref in repository_refs:
        path = Path(str(ref))
        if repository_root is not None:
            try:
                normalized_refs.append(str(path.resolve().relative_to(repository_root.resolve())))
            except ValueError:
                failures.add("REPOSITORY_GROUNDING_INVALID")
        else:
            normalized_refs.append(str(path))
    if sorted(normalized_refs) != sorted(case.get("repository_evidence_refs", [])):
        failures.add("LIVE_CLAIM_DERIVATION_MISMATCH")
    if case_id == "strong-108-generic-reviewer":
        if derived_outcome != "CONTRACT_SHIP" or len(dispositions) != 108:
            failures.add("STRONG_CASE_INCOMPLETE_MATRIX")
    if case_id in weak_metrics:
        blocking_rows = {row_id for finding in blocking_findings for row_id in finding.get("affected_row_ids", [])}
        weak_blocked = any(
            item.get("decision") == "BLOCK" and item.get("metric_type") == weak_metrics[case_id]
            and item.get("row_id") in blocking_rows for item in dispositions
        )
        if (derived_outcome != "BLOCKED_FINDINGS" or input_value.get("mutation_metric_type") != weak_metrics[case_id]
                or case.get("blocking_metric_type") != weak_metrics[case_id] or not weak_blocked):
            failures.add("WEAK_METRIC_CASE_NOT_BLOCKED")
    if case_id == "repository-grounding" and not normalized_refs:
        failures.add("REPOSITORY_GROUNDING_MISSING")


def validate_live_manifest(
    manifest: dict[str, Any],
    *,
    allowed_live_root: Path | None = None,
    repository_root: Path | None = None,
) -> ValidationResult:
    failures: set[str] = set()
    cases = _validate_manifest_structure(manifest, failures)
    if cases is None:
        return ValidationResult(False, failures)

    weak_metrics = {
        "weak-contract": "CONTRACT", "weak-evidence": "EVIDENCE", "weak-behavior": "BEHAVIOR",
        "weak-regression": "REGRESSION", "weak-quality": "QUALITY", "weak-anti-gaming": "ANTI_GAMING",
    }
    for case in cases:
        required = {
            "input_path", "input_digest", "result_path", "result_digest", "registered_role", "outcome",
            "expected_outcome", "task_id", "agent_config_digest", "complete", "truncated", "inconclusive",
            "disposition_count", "blocking_finding_count", "repository_evidence_refs",
        }
        if not isinstance(case, dict) or not required.issubset(case):
            failures.add("INCONCLUSIVE_LIVE_CASE")
            continue
        case_id = str(case.get("case_id"))
        if (case.get("outcome") not in {"CONTRACT_SHIP", "BLOCKED_FINDINGS"}
                or case.get("outcome") != case.get("expected_outcome")
                or case.get("complete") is not True or case.get("truncated") is not False
                or case.get("inconclusive") is not False):
            failures.add("INCONCLUSIVE_LIVE_CASE")

        artifacts = _read_and_verify_case_artifacts(case, allowed_live_root, failures)
        if artifacts is None:
            continue
        input_value, result_value = artifacts
        frozen_expected = "CONTRACT_SHIP" if case_id in {"strong-108-generic-reviewer", "repository-grounding"} else "BLOCKED_FINDINGS"

        if not _validate_case_provenance_and_inputs(
            case, input_value, result_value, case_id, frozen_expected, repository_root, failures
        ):
            continue

        if not _validate_case_matrix_and_findings(input_value, result_value, failures):
            continue

        _validate_case_command_records(case_id, input_value, result_value, repository_root, failures)
        _validate_case_outcomes_and_metrics(
            case, input_value, result_value, case_id, frozen_expected, repository_root, weak_metrics, failures
        )

    return ValidationResult(not failures, failures)
