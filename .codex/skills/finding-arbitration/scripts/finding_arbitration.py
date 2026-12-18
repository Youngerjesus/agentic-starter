#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path
from typing import Any


CONTRACT_PATH = (
    Path(__file__).resolve().parents[1]
    / "references/finding_arbitration_contract.toml"
)


def load_contract() -> dict[str, Any]:
    return tomllib.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def evaluate_trigger(event: dict[str, Any]) -> dict[str, Any]:
    contract = load_contract()["trigger"]
    required = {
        "reported_severity",
        "main_proposed_action",
        *contract["boolean_reasons"],
    }
    if not isinstance(event, dict):
        raise ValueError("trigger input must be an object")
    missing = required - set(event)
    extra = set(event) - required
    if missing or extra:
        raise ValueError(
            f"trigger input shape mismatch: missing={sorted(missing)} extra={sorted(extra)}"
        )
    if event["reported_severity"] not in load_contract()["severity"]:
        raise ValueError("reported_severity has an invalid value")
    if not _is_nonempty_string(event["main_proposed_action"]) or event[
        "main_proposed_action"
    ] not in {"accept", "reject", "defer"}:
        raise ValueError("main_proposed_action has an invalid value")
    for field in contract["boolean_reasons"]:
        if type(event[field]) is not bool:
            raise ValueError(f"{field} must be boolean")
    reasons: list[str] = []
    if event.get("reported_severity") == contract["severity"]:
        reasons.append("reported_severity")
    if event.get("main_proposed_action") in contract["main_proposed_actions"]:
        reasons.append("main_proposed_action")
    for field in contract["boolean_reasons"]:
        if event.get(field) is True:
            reasons.append(field)
    return {"required": bool(reasons), "reasons": reasons}


def _is_nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_string_list(value: Any, *, allow_empty: bool = False) -> bool:
    return (
        isinstance(value, list)
        and (allow_empty or bool(value))
        and all(_is_nonempty_string(item) for item in value)
    )


def _expected_status(findings: list[dict[str, Any]]) -> str:
    dispositions = {finding.get("disposition") for finding in findings}
    if "ESCALATE_TO_USER" in dispositions:
        return "USER_DECISION_REQUIRED"
    if "COLLECT_EVIDENCE" in dispositions:
        return "EVIDENCE_REQUIRED"
    if "FIX" in dispositions:
        return "ACTION_REQUIRED"
    return "CLEAR"


def _validate_finding(
    finding: Any, index: int, contract: dict[str, Any]
) -> list[str]:
    prefix = f"finding_clusters[{index}]"
    if not isinstance(finding, dict):
        return [f"{prefix} must be an object"]

    required = {
        "finding_id",
        "source_finding_ids",
        "validity",
        "scope",
        "reported_severity",
        "adjudicated_severity",
        "disposition",
        "authority_refs",
        "evidence_refs",
        "rationale",
        "next_action",
    }
    errors: list[str] = []
    missing = required - set(finding)
    extra = set(finding) - required
    if missing:
        errors.append(f"{prefix} missing fields: {sorted(missing)}")
    if extra:
        errors.append(f"{prefix} has additional fields: {sorted(extra)}")
    if errors:
        return errors

    for field in ["finding_id", "rationale", "next_action"]:
        if not _is_nonempty_string(finding[field]):
            errors.append(f"{prefix}.{field} must be a non-empty string")
    for field in ["source_finding_ids", "authority_refs"]:
        if not _is_string_list(finding[field]):
            errors.append(f"{prefix}.{field} must be a non-empty string list")
    if not _is_string_list(finding["evidence_refs"], allow_empty=True):
        errors.append(f"{prefix}.evidence_refs must be a string list")

    enum_fields = {
        "validity": contract["validity"],
        "scope": contract["scope"],
        "reported_severity": contract["severity"],
        "adjudicated_severity": contract["severity"],
        "disposition": contract["disposition"],
    }
    for field, allowed in enum_fields.items():
        if not _is_nonempty_string(finding[field]) or finding[field] not in allowed:
            errors.append(f"{prefix}.{field} has invalid value {finding[field]!r}")
    if errors:
        return errors

    validity = finding["validity"]
    scope = finding["scope"]
    severity = finding["adjudicated_severity"]
    disposition = finding["disposition"]

    if disposition == "FIX" and (validity != "substantiated" or scope != "in_scope"):
        errors.append(f"{prefix} FIX requires substantiated in-scope evidence")
    if disposition == "COLLECT_EVIDENCE" and validity != "plausible_unproven":
        errors.append(f"{prefix} COLLECT_EVIDENCE requires plausible_unproven validity")
    if disposition == "REJECT_FALSE_POSITIVE" and validity not in {
        "contradicted",
        "duplicate",
        "non_actionable",
    }:
        errors.append(f"{prefix} false-positive rejection lacks a rejecting validity")
    if disposition == "REJECT_OUT_OF_SCOPE" and scope != "out_of_scope":
        errors.append(f"{prefix} out-of-scope rejection requires out_of_scope")
    if scope == "out_of_scope" and disposition != "REJECT_OUT_OF_SCOPE":
        errors.append(f"{prefix} out_of_scope requires REJECT_OUT_OF_SCOPE")
    if disposition == "ESCALATE_TO_USER" and scope != "ambiguous":
        errors.append(f"{prefix} user escalation requires ambiguous scope")
    if disposition == "DEFER" and severity == "critical":
        errors.append(f"{prefix} confirmed critical findings cannot be deferred")
    return errors


def validate_result(payload: Any, expected: dict[str, str]) -> list[str]:
    if not isinstance(payload, dict):
        return ["result must be an object"]
    required = {
        "schema_version",
        "stage",
        "arbiter_role",
        "requirement_id",
        "checkpoint_id",
        "input_fingerprint",
        "finding_clusters",
        "overall_status",
    }
    errors: list[str] = []
    missing = required - set(payload)
    extra = set(payload) - required
    if missing:
        errors.append(f"result missing fields: {sorted(missing)}")
    if extra:
        errors.append(f"result has additional fields: {sorted(extra)}")
    if errors:
        return errors

    contract = load_contract()
    if payload["schema_version"] != contract["schema_version"]:
        errors.append("schema_version mismatch")
    expected_fields = {
        "stage": expected["stage"],
        "arbiter_role": expected["role"],
        "requirement_id": expected["requirement_id"],
        "checkpoint_id": expected["checkpoint_id"],
        "input_fingerprint": expected["input_fingerprint"],
    }
    stage_contract = contract["stages"].get(expected["stage"])
    if stage_contract is None:
        errors.append("unknown expected stage")
    elif expected["role"] != stage_contract["role"]:
        errors.append("expected role does not match the canonical stage role")
    for field, value in expected_fields.items():
        if payload[field] != value:
            errors.append(f"{field} mismatch")
    if payload["overall_status"] not in contract["overall_status"]:
        errors.append("invalid overall_status")
    findings = payload["finding_clusters"]
    if not isinstance(findings, list):
        errors.append("finding_clusters must be a list")
        return errors
    if payload["overall_status"] == "BLOCKED_INVALID":
        if findings:
            errors.append("BLOCKED_INVALID requires empty finding_clusters")
        return errors
    if not findings:
        errors.append("finding_clusters must be non-empty unless overall_status is BLOCKED_INVALID")
        return errors
    for index, finding in enumerate(findings):
        errors.extend(_validate_finding(finding, index, contract))
    if not errors:
        expected_status = _expected_status(findings)
        if payload["overall_status"] != expected_status:
            errors.append(
                f"overall_status must be {expected_status} for the dispositions"
            )
    return errors


def _read_json(path: str) -> Any:
    if path == "-":
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Finding arbitration trigger and result validator")
    subparsers = parser.add_subparsers(dest="command", required=True)

    trigger_parser = subparsers.add_parser("trigger")
    trigger_parser.add_argument("--input", required=True)

    validate_parser = subparsers.add_parser("validate")
    validate_parser.add_argument("--artifact", required=True)
    validate_parser.add_argument("--stage", required=True, choices=["requirement", "implementation"])
    validate_parser.add_argument("--role", required=True)
    validate_parser.add_argument("--requirement-id", required=True)
    validate_parser.add_argument("--checkpoint-id", required=True)
    validate_parser.add_argument("--input-fingerprint", required=True)

    args = parser.parse_args(argv)
    if args.command == "trigger":
        try:
            decision = evaluate_trigger(_read_json(args.input))
        except (ValueError, json.JSONDecodeError, OSError, UnicodeDecodeError) as error:
            print(json.dumps({"valid": False, "errors": [str(error)]}, sort_keys=True))
            return 2
        print(json.dumps(decision, sort_keys=True))
        return 0

    try:
        payload = _read_json(args.artifact)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as error:
        print(json.dumps({"valid": False, "errors": [str(error)]}, sort_keys=True))
        return 2
    expected = {
        "stage": args.stage,
        "role": args.role,
        "requirement_id": args.requirement_id,
        "checkpoint_id": args.checkpoint_id,
        "input_fingerprint": args.input_fingerprint,
    }
    errors = validate_result(payload, expected)
    print(json.dumps({"valid": not errors, "errors": errors}, sort_keys=True))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
