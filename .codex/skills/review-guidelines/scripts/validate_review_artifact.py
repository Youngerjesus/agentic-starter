#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


sys.dont_write_bytecode = True
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
GUIDELINE = re.compile(r"^\.codex/skills/[a-z0-9-]+/SKILL\.md$")
VERDICTS = {"PASS", "CHANGES_REQUIRED", "NEEDS_CONTEXT"}
AUTHORITIES = {"META_AGENT", "TASK_ORCHESTRATOR"}
PROVENANCE_CLASSES = {
    "USER_AUTHORITY",
    "ACCEPTED_REQUIREMENT",
    "META_DELEGATION",
    "REPOSITORY_EVIDENCE",
    "CANDIDATE_EVIDENCE",
    "UNKNOWN",
}
AUTHORITY_LEVELS = {
    "SCOPE_AUTHORITY",
    "CONTRACT_EVIDENCE",
    "CANDIDATE_OBSERVATION",
    "NONE",
}
SCOPE_AUTHORITY = {
    ("USER_AUTHORITY", "SCOPE_AUTHORITY"),
    ("ACCEPTED_REQUIREMENT", "SCOPE_AUTHORITY"),
    ("META_DELEGATION", "SCOPE_AUTHORITY"),
}

REQUEST_KEYS = {
    "schema_version",
    "request_id",
    "target",
    "caller_binding",
    "objective",
    "accepted_scope",
    "affected_contracts",
    "evidence_hints",
    "requested_guideline",
}
TARGET_KEYS = {"kind", "identity", "candidate_digest"}
BINDING_KEYS = {
    "actor_id",
    "authority",
    "topology_id",
    "topology_version",
    "delegation_id",
    "delegation_version",
}
RESULT_KEYS = {
    "schema_version",
    "request_id",
    "target_digest",
    "caller_binding",
    "consumer_binding",
    "reviewer_binding",
    "guideline_binding",
    "provenance",
    "scope_authority_claim_ids",
    "material_claim_ids",
    "findings",
    "residual_risks",
    "verdict",
    "created_at",
}
REVIEWER_KEYS = {"registered_role", "agent_config_path", "agent_sha256"}
GUIDELINE_KEYS = {"path", "sha256"}
PROVENANCE_KEYS = {
    "claim_id",
    "evidence_ref",
    "provenance_class",
    "authority_level",
    "observed_or_issued_at",
    "lineage_id",
    "precedes_candidate",
}
FINDING_KEYS = {
    "finding_id",
    "title",
    "description",
    "severity",
    "scope_relation",
    "evidence_claim_ids",
    "recommended_action",
}


def _object(value: Any, name: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    actual = set(value)
    if actual != keys:
        raise ValueError(f"{name} keys must be exactly {sorted(keys)}; got {sorted(actual)}")
    return value


def _string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _optional_string(value: Any, name: str) -> None:
    if value is not None:
        _string(value, name)


def _strings(value: Any, name: str, *, optional: bool = False) -> list[str] | None:
    if optional and value is None:
        return None
    if not isinstance(value, list):
        raise ValueError(f"{name} must be an array")
    for index, item in enumerate(value):
        _string(item, f"{name}[{index}]")
    if len(set(value)) != len(value):
        raise ValueError(f"{name} contains duplicates")
    return value


def _digest(value: Any, name: str) -> None:
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError(f"{name} must be sha256:<64 lowercase hex>")


def _date(value: Any, name: str) -> None:
    text = _string(value, name)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{name} must be an ISO-8601 datetime") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{name} must include a timezone")


def _validate_binding(value: Any, name: str) -> dict[str, Any]:
    binding = _object(value, name, BINDING_KEYS)
    _string(binding["actor_id"], f"{name}.actor_id")
    if binding["authority"] not in AUTHORITIES:
        raise ValueError(f"{name}.authority is not a supported caller-binding shape")
    _string(binding["topology_id"], f"{name}.topology_id")
    if not isinstance(binding["topology_version"], int) or isinstance(binding["topology_version"], bool) or binding["topology_version"] < 1:
        raise ValueError(f"{name}.topology_version must be a positive integer")
    if binding["authority"] == "META_AGENT":
        if binding["delegation_id"] is not None or binding["delegation_version"] is not None:
            raise ValueError("Meta Agent binding must not claim a delegation")
    else:
        _string(binding["delegation_id"], f"{name}.delegation_id")
        if not isinstance(binding["delegation_version"], int) or isinstance(binding["delegation_version"], bool) or binding["delegation_version"] < 1:
            raise ValueError(f"{name}.delegation_version must be a positive integer")
    return binding


def validate_request(payload: Any) -> None:
    request = _object(payload, "request", REQUEST_KEYS)
    if request["schema_version"] != "review-request-v1":
        raise ValueError("request.schema_version must be review-request-v1")
    _string(request["request_id"], "request.request_id")
    target = _object(request["target"], "request.target", TARGET_KEYS)
    if target["kind"] not in {"working_tree", "commit", "artifact", "runtime"}:
        raise ValueError("request.target.kind is invalid")
    _string(target["identity"], "request.target.identity")
    _digest(target["candidate_digest"], "request.target.candidate_digest")
    _validate_binding(request["caller_binding"], "request.caller_binding")
    _optional_string(request["objective"], "request.objective")
    _strings(request["accepted_scope"], "request.accepted_scope", optional=True)
    _strings(request["affected_contracts"], "request.affected_contracts", optional=True)
    _strings(request["evidence_hints"], "request.evidence_hints")
    guideline = _string(request["requested_guideline"], "request.requested_guideline")
    if not GUIDELINE.fullmatch(guideline) or guideline.endswith("/review-orchestrator/SKILL.md"):
        raise ValueError("request.requested_guideline must name an active skill guideline")


def validate_result(payload: Any, request_payload: Any) -> None:
    validate_request(request_payload)
    request = request_payload
    result = _object(payload, "result", RESULT_KEYS)
    if result["schema_version"] != "review-result-v1":
        raise ValueError("result.schema_version must be review-result-v1")
    if result["request_id"] != request["request_id"]:
        raise ValueError("result.request_id does not match request")
    _digest(result["target_digest"], "result.target_digest")
    if result["target_digest"] != request["target"]["candidate_digest"]:
        raise ValueError("result.target_digest does not match request target")
    caller = _validate_binding(result["caller_binding"], "result.caller_binding")
    consumer = _validate_binding(result["consumer_binding"], "result.consumer_binding")
    if caller != request["caller_binding"] or consumer != caller:
        raise ValueError("result caller and consumer must bind the request caller")

    reviewer = _object(result["reviewer_binding"], "result.reviewer_binding", REVIEWER_KEYS)
    if reviewer["registered_role"] != "reviewer" or reviewer["agent_config_path"] != ".codex/agents/reviewer.toml":
        raise ValueError("result producer must be the registered reviewer")
    _digest(reviewer["agent_sha256"], "result.reviewer_binding.agent_sha256")
    guideline = _object(result["guideline_binding"], "result.guideline_binding", GUIDELINE_KEYS)
    if guideline["path"] != request["requested_guideline"]:
        raise ValueError("result guideline does not match request")
    _digest(guideline["sha256"], "result.guideline_binding.sha256")

    if not isinstance(result["provenance"], list):
        raise ValueError("result.provenance must be an array")
    claims: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(result["provenance"]):
        item = _object(raw, f"result.provenance[{index}]", PROVENANCE_KEYS)
        claim_id = _string(item["claim_id"], f"result.provenance[{index}].claim_id")
        if claim_id in claims:
            raise ValueError(f"duplicate provenance claim: {claim_id}")
        _string(item["evidence_ref"], f"result.provenance[{index}].evidence_ref")
        if item["provenance_class"] not in PROVENANCE_CLASSES:
            raise ValueError(f"invalid provenance_class for {claim_id}")
        if item["authority_level"] not in AUTHORITY_LEVELS:
            raise ValueError(f"invalid authority_level for {claim_id}")
        _date(item["observed_or_issued_at"], f"result.provenance[{index}].observed_or_issued_at")
        _string(item["lineage_id"], f"result.provenance[{index}].lineage_id")
        if not isinstance(item["precedes_candidate"], bool):
            raise ValueError(f"precedes_candidate for {claim_id} must be boolean")
        claims[claim_id] = item

    scope_ids = _strings(result["scope_authority_claim_ids"], "result.scope_authority_claim_ids") or []
    material_ids = _strings(result["material_claim_ids"], "result.material_claim_ids") or []
    missing = set(material_ids) - set(claims)
    if missing:
        raise ValueError(f"material claims lack provenance: {sorted(missing)}")
    if set(scope_ids) - set(claims):
        raise ValueError("scope authority claim lacks provenance")

    if not isinstance(result["findings"], list):
        raise ValueError("result.findings must be an array")
    finding_ids: set[str] = set()
    for index, raw in enumerate(result["findings"]):
        finding = _object(raw, f"result.findings[{index}]", FINDING_KEYS)
        finding_id = _string(finding["finding_id"], f"result.findings[{index}].finding_id")
        if finding_id in finding_ids:
            raise ValueError(f"duplicate finding: {finding_id}")
        finding_ids.add(finding_id)
        for field in ("title", "description", "recommended_action"):
            _string(finding[field], f"result.findings[{index}].{field}")
        if finding["severity"] not in {"critical", "warning", "info"}:
            raise ValueError(f"invalid finding severity for {finding_id}")
        if finding["scope_relation"] not in {"in_scope", "out_of_scope", "ambiguous"}:
            raise ValueError(f"invalid finding scope relation for {finding_id}")
        evidence_ids = _strings(finding["evidence_claim_ids"], f"result.findings[{index}].evidence_claim_ids") or []
        if not evidence_ids or set(evidence_ids) - set(claims):
            raise ValueError(f"finding {finding_id} lacks provenance-bound evidence")
        if not set(evidence_ids).issubset(set(material_ids)):
            raise ValueError(f"finding {finding_id} evidence is not covered as material")

    _strings(result["residual_risks"], "result.residual_risks")
    verdict = result["verdict"]
    if verdict not in VERDICTS:
        raise ValueError("result.verdict is invalid")
    _date(result["created_at"], "result.created_at")

    scope_is_authoritative = bool(scope_ids)
    for claim_id in scope_ids:
        claim = claims[claim_id]
        if (claim["provenance_class"], claim["authority_level"]) not in SCOPE_AUTHORITY or not claim["precedes_candidate"]:
            scope_is_authoritative = False
    if request["accepted_scope"] is None and not scope_is_authoritative and verdict != "NEEDS_CONTEXT":
        raise ValueError("missing independent accepted-scope authority requires NEEDS_CONTEXT")
    if scope_ids and not scope_is_authoritative and verdict != "NEEDS_CONTEXT":
        raise ValueError("candidate/diff/inferred scope authority requires NEEDS_CONTEXT")
    if verdict == "PASS" and finding_ids:
        raise ValueError("PASS cannot contain findings")
    if verdict == "CHANGES_REQUIRED" and not finding_ids:
        raise ValueError("CHANGES_REQUIRED requires at least one finding")


def _regular_file(path: Path, name: str) -> Path:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"{name} must be a regular file")
    return path.resolve()


def _file_digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def validate_result_bundle(
    *,
    result_path: Path,
    request_path: Path,
    requirement_dir: Path,
    target_path: Path,
    guideline_path: Path,
) -> None:
    """Validate the canonical requirement-local result and its current files.

    ``review-result-v1`` intentionally has no requirement identifier or time
    cutoff.  This bundle boundary therefore proves requirement ownership from
    canonical paths and content freshness from current file digests; it does
    not claim timestamp-cutoff freshness.
    """

    requirement_dir = requirement_dir.resolve()
    canonical_request = requirement_dir / "reviews" / "review-guidelines-request.json"
    canonical_result = requirement_dir / "reviews" / "review-guidelines-result.json"
    if request_path.resolve() != canonical_request.resolve():
        raise ValueError("review request is not at its canonical requirement-local path")
    if result_path.resolve() != canonical_result.resolve():
        raise ValueError("review result is not at its canonical requirement-local path")

    _regular_file(request_path, "review request")
    _regular_file(result_path, "review result")
    target = _regular_file(target_path, "review target")
    guideline = _regular_file(guideline_path, "review guideline")
    request_payload = _read(request_path)
    result_payload = _read(result_path)
    validate_result(result_payload, request_payload)

    target_binding = request_payload["target"]
    if target_binding["kind"] != "artifact":
        raise ValueError("review target must be an artifact")
    identity = Path(target_binding["identity"])
    if not identity.is_absolute():
        identity = requirement_dir.parents[1] / identity
    if identity.resolve() != target:
        raise ValueError("review target does not bind the current artifact")
    if target_binding["candidate_digest"] != _file_digest(target):
        raise ValueError("review target digest is stale")

    guideline_binding = result_payload["guideline_binding"]
    if request_payload["requested_guideline"] != guideline_binding["path"]:
        raise ValueError("review guideline binding does not match request")
    expected_guideline = Path(guideline_binding["path"])
    if expected_guideline.is_absolute():
        raise ValueError("review guideline path must be repository-relative")
    if (requirement_dir.parents[1] / expected_guideline).resolve() != guideline:
        raise ValueError("review guideline does not bind the current repository artifact")
    if guideline_binding["sha256"] != _file_digest(guideline):
        raise ValueError("review guideline digest is stale")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate closed review request/result artifacts")
    sub = parser.add_subparsers(dest="kind", required=True)
    request_parser = sub.add_parser("request")
    request_parser.add_argument("--artifact", required=True, type=Path)
    result_parser = sub.add_parser("result")
    result_parser.add_argument("--artifact", required=True, type=Path)
    result_parser.add_argument("--request", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.kind == "request":
            validate_request(_read(args.artifact))
        else:
            validate_result(_read(args.artifact), _read(args.request))
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"status": "INVALID", "error": str(exc)}, sort_keys=True))
        return 1
    print(json.dumps({"status": "VALID", "schema": f"review-{args.kind}-v1"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
