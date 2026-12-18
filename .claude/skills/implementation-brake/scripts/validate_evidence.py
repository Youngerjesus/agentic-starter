#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[4]
REVIEW_VALIDATOR_PATH = ROOT / ".claude/skills/review-guidelines/scripts/validate_review_artifact.py"
REVIEWER_CONFIG_PATH = ROOT / ".claude/agents/reviewer.md"
GUIDELINE_PATH = ROOT / ".claude/skills/implementation-brake/SKILL.md"
EVAL_SCRIPTS_PATH = ROOT / ".claude/skills/evaluation-contract-gate/scripts"

DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
TOP_KEYS = {
    "schema",
    "requirement_id",
    "requirement_semantic_hash",
    "producer",
    "input_digests",
    "verdict",
    "verification_status",
    "provenance_claim_ids",
    "open_blockers",
    "created_at",
}
PRODUCER_KEYS = {
    "registered_role",
    "agent_config_path",
    "agent_sha256",
    "guideline_path",
    "guideline_sha256",
}
INPUT_KEYS = {
    "implementation_evidence",
    "git_status",
    "verification_output",
    "review_request",
    "review_result",
}


def _closed_object(value: Any, name: str, keys: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be an object")
    actual = set(value)
    if actual != keys:
        raise ValueError(f"{name} keys must be exactly {sorted(keys)}; got {sorted(actual)}")
    return value


def _nonempty(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _digest(value: Any, name: str) -> None:
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError(f"{name} must be sha256:<64 lowercase hex>")


def _string_list(value: Any, name: str, *, nonempty: bool) -> list[str]:
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"{name} must be {'a non-empty ' if nonempty else 'an '}array")
    for index, item in enumerate(value):
        _nonempty(item, f"{name}[{index}]")
    if len(set(value)) != len(value):
        raise ValueError(f"{name} contains duplicates")
    return value


def file_digest(path: Path) -> str:
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise ValueError(f"cannot read evidence input {path}: {exc}") from exc
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _load_json(path: Path, name: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {name} JSON at {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a JSON object")
    return value


def _load_review_validator():
    spec = importlib.util.spec_from_file_location("implementation_brake_review_validator", REVIEW_VALIDATOR_PATH)
    if spec is None or spec.loader is None:
        raise ValueError("review artifact validator is unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_requirement_module():
    if str(EVAL_SCRIPTS_PATH) not in sys.path:
        sys.path.insert(0, str(EVAL_SCRIPTS_PATH))
    try:
        from eval_contract_lib import requirement as requirement_module
    except (ImportError, OSError) as exc:
        raise ValueError(f"canonical requirement semantic hash implementation is unavailable: {exc}") from exc
    return requirement_module


def requirement_semantic_hash(requirement_path: Path) -> str:
    if requirement_path.name != "requirements.md":
        raise ValueError("requirement_path must name requirements.md")
    module = _load_requirement_module()
    try:
        value = module.requirement_hash(requirement_path.parent)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"cannot compute requirement semantic hash: {exc}") from exc
    return "sha256:" + value.removeprefix("sha256:")


def _requirement_id(requirement_path: Path) -> str:
    module = _load_requirement_module()
    try:
        value = module.read_requirement(requirement_path.parent).frontmatter.get("requirement_id")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"cannot read requirement identity: {exc}") from exc
    return _nonempty(value, "requirements.frontmatter.requirement_id")


def validate_evidence_structure(payload: Any) -> None:
    evidence = _closed_object(payload, "evidence", TOP_KEYS)
    if evidence["schema"] != "implementation-brake-evidence-v2":
        raise ValueError("evidence.schema must be implementation-brake-evidence-v2")
    _nonempty(evidence["requirement_id"], "evidence.requirement_id")
    _digest(evidence["requirement_semantic_hash"], "evidence.requirement_semantic_hash")

    producer = _closed_object(evidence["producer"], "evidence.producer", PRODUCER_KEYS)
    if producer["registered_role"] != "reviewer":
        raise ValueError("evidence producer must use registered_role reviewer")
    if producer["agent_config_path"] != ".claude/agents/reviewer.md":
        raise ValueError("evidence producer agent path is invalid")
    if producer["guideline_path"] != ".claude/skills/implementation-brake/SKILL.md":
        raise ValueError("evidence producer guideline path is invalid")
    _digest(producer["agent_sha256"], "evidence.producer.agent_sha256")
    _digest(producer["guideline_sha256"], "evidence.producer.guideline_sha256")

    inputs = _closed_object(evidence["input_digests"], "evidence.input_digests", INPUT_KEYS)
    for name, value in inputs.items():
        _digest(value, f"evidence.input_digests.{name}")

    verdict = evidence["verdict"]
    if verdict not in {"PASS", "CHANGES_REQUIRED", "NEEDS_CONTEXT"}:
        raise ValueError("evidence.verdict is invalid")
    if evidence["verification_status"] not in {"PASS", "FAIL", "UNAVAILABLE"}:
        raise ValueError("evidence.verification_status is invalid")
    _string_list(evidence["provenance_claim_ids"], "evidence.provenance_claim_ids", nonempty=True)
    blockers = _string_list(evidence["open_blockers"], "evidence.open_blockers", nonempty=False)
    if verdict == "PASS" and blockers:
        raise ValueError("PASS evidence cannot contain open blockers")
    if verdict == "PASS" and evidence["verification_status"] != "PASS":
        raise ValueError("PASS evidence requires PASS verification")
    if verdict != "PASS" and not blockers:
        raise ValueError("non-PASS evidence must identify at least one open blocker")
    created_at = _nonempty(evidence["created_at"], "evidence.created_at")
    try:
        parsed = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("evidence.created_at must be an ISO-8601 datetime") from exc
    if parsed.tzinfo is None:
        raise ValueError("evidence.created_at must include a timezone")


def validate_evidence_bundle(
    evidence_path: Path,
    requirement_path: Path,
    implementation_evidence_path: Path,
    git_status_path: Path,
    verification_output_path: Path,
    review_request_path: Path | None = None,
    review_result_path: Path | None = None,
) -> None:
    """Validate the complete current implementation-review evidence bundle."""
    evidence = _load_json(evidence_path, "implementation-brake evidence")
    validate_evidence_structure(evidence)

    reviews_dir = requirement_path.parent / "reviews"
    expected_evidence = reviews_dir / "implementation-brake.json"
    request_path = review_request_path or reviews_dir / "implementation-brake-request.json"
    result_path = review_result_path or reviews_dir / "implementation-brake-result.json"
    if evidence_path.resolve() != expected_evidence.resolve():
        raise ValueError(f"evidence_path must be canonical: {expected_evidence}")
    if request_path.resolve() != (reviews_dir / "implementation-brake-request.json").resolve():
        raise ValueError("review_request_path must use the canonical requirement-local filename")
    if result_path.resolve() != (reviews_dir / "implementation-brake-result.json").resolve():
        raise ValueError("review_result_path must use the canonical requirement-local filename")

    request = _load_json(request_path, "review request")
    result = _load_json(result_path, "review result")
    review_validator = _load_review_validator()
    review_validator.validate_request(request)
    review_validator.validate_result(result, request)

    requirement_id = _requirement_id(requirement_path)
    if evidence["requirement_id"] != requirement_id:
        raise ValueError("evidence requirement_id does not match requirements.md")
    if evidence["requirement_semantic_hash"] != requirement_semantic_hash(requirement_path):
        raise ValueError("evidence requirement semantic hash is stale or mismatched")

    producer = evidence["producer"]
    if producer["agent_sha256"] != file_digest(REVIEWER_CONFIG_PATH):
        raise ValueError("evidence producer agent hash is stale or mismatched")
    if producer["guideline_sha256"] != file_digest(GUIDELINE_PATH):
        raise ValueError("evidence producer guideline hash is stale or mismatched")
    if result["reviewer_binding"] != {
        "registered_role": producer["registered_role"],
        "agent_config_path": producer["agent_config_path"],
        "agent_sha256": producer["agent_sha256"],
    }:
        raise ValueError("evidence producer does not match review-result producer")
    if result["guideline_binding"] != {
        "path": producer["guideline_path"],
        "sha256": producer["guideline_sha256"],
    }:
        raise ValueError("evidence producer does not match review-result guideline")

    actual_digests = {
        "implementation_evidence": file_digest(implementation_evidence_path),
        "git_status": file_digest(git_status_path),
        "verification_output": file_digest(verification_output_path),
        "review_request": file_digest(request_path),
        "review_result": file_digest(result_path),
    }
    if evidence["input_digests"] != actual_digests:
        raise ValueError("one or more evidence input digests are stale or mismatched")
    if evidence["verdict"] != result["verdict"]:
        raise ValueError("evidence verdict does not match review result")
    if set(evidence["provenance_claim_ids"]) != set(result["material_claim_ids"]):
        raise ValueError("evidence provenance claims do not cover the review result material claims")


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate an implementation-brake evidence v2 bundle")
    parser.add_argument("--artifact", required=True, type=Path, dest="evidence_path")
    parser.add_argument("--requirements", required=True, type=Path, dest="requirement_path")
    parser.add_argument("--implementation-evidence", required=True, type=Path, dest="implementation_evidence_path")
    parser.add_argument("--git-status", required=True, type=Path, dest="git_status_path")
    parser.add_argument("--verification-output", required=True, type=Path, dest="verification_output_path")
    parser.add_argument("--review-request", type=Path, dest="review_request_path")
    parser.add_argument("--review-result", type=Path, dest="review_result_path")
    args = parser.parse_args()
    try:
        validate_evidence_bundle(**vars(args))
    except ValueError as exc:
        print(json.dumps({"status": "INVALID", "error": str(exc)}, sort_keys=True))
        return 1
    print(json.dumps({"status": "VALID", "schema": "implementation-brake-evidence-v2"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
