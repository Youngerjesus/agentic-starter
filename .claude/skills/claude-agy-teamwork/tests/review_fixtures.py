from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from claude_agy_teamwork.provider_runtime import CURRENT_CANDIDATE_DIGEST


def make_genuine_verifier_evidence(
    candidate_digest: str,
    *,
    failure_case: str = "test_catches_failure",
    target_dir: Path | None = None,
    candidate_path: Path | str | None = None,
) -> Path:
    from claude_agy_teamwork.provider_runtime import CURRENT_ROUND_DIR

    import tempfile
    fallback_dir = Path(tempfile.gettempdir()) / "claude_agy_fixtures"
    out_dir = target_dir or (
        CURRENT_ROUND_DIR.get()
        if CURRENT_ROUND_DIR.get() is not None
        else fallback_dir
    )
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    evidence_path = out_dir / "verifier-evidence.json"
    record = {
        "candidate_digest": candidate_digest,
        "failure_case": failure_case,
        "executed_failure_case": failure_case,
        "defect_caught": True,
        "exit_status": 0,
        "outcome": "DEFECT_CAUGHT",
        "command": "pytest tests/verifier.py",
        "execution_id": f"exec-verifier-{candidate_digest[:10]}",
        "verifier_output": f"Negative control {failure_case} successfully demonstrated failure catching",
        "output": f"Negative control {failure_case} successfully demonstrated failure catching",
        "details": "Verifier suite demonstrated failure-catching semantics",
        "evidence_path": str(evidence_path),
    }
    evidence_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return evidence_path


def make_genuine_smoke_evidence(
    candidate_digest: str,
    *,
    smoke_target: str = "external_sandbox_smoke",
    target_dir: Path | None = None,
    candidate_path: Path | str | None = None,
    sandbox_endpoint: str | None = None,
) -> Path:
    from claude_agy_teamwork.provider_runtime import CURRENT_ROUND_DIR

    import tempfile
    fallback_dir = Path(tempfile.gettempdir()) / "claude_agy_fixtures"
    out_dir = target_dir or (
        CURRENT_ROUND_DIR.get()
        if CURRENT_ROUND_DIR.get() is not None
        else fallback_dir
    )
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    endpoint = sandbox_endpoint or "https://api.example.com"
    evidence_path = out_dir / "smoke-execution.json"
    record = {
        "candidate_digest": candidate_digest,
        "smoke_target": endpoint,
        "target": endpoint,
        "executed": True,
        "smoke_executed": True,
        "exit_status": 0,
        "outcome": "PASSED",
        "execution_id": f"smoke-exec-{candidate_digest[:10]}",
        "command": f"python3 scripts/smoke_check.py --endpoint {endpoint}",
        "smoke_output": f"Smoke verification against {endpoint} succeeded [EXTERNAL_INTEGRATION_SMOKE_VERIFIED]",
        "output": f"Smoke verification against {endpoint} succeeded [EXTERNAL_INTEGRATION_SMOKE_VERIFIED]",
        "details": "Smoke verification passed",
        "evidence_path": str(evidence_path),
    }
    evidence_path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return evidence_path



def ensure_default_verifier_evidence(candidate_digest: str | None = None) -> str:
    digest = candidate_digest or CURRENT_CANDIDATE_DIGEST.get() or ("a" * 64)
    file_path = make_genuine_verifier_evidence(digest)
    return f"{file_path}::test_catches_failure"


def claude_pass(
    *args: Any,
    evidence_refs: tuple[str, ...] | None = None,
    external_applicable: bool = False,
    selected_leaf_reviews: list[str] | None = None,
    candidate_digest: str | None = None,
    leaf_requests: list[dict[str, Any]] | None = None,
    leaf_reviews: list[dict[str, Any]] | None = None,
    external_smoke: dict[str, Any] | None = None,
    disposition: str = "PASS",
) -> dict[str, Any]:
    if candidate_digest is None:
        if len(args) >= 2 and isinstance(args[1], str) and len(args[1]) == 64:
            candidate_digest = args[1]
        elif len(args) >= 1 and isinstance(args[0], str) and len(args[0]) == 64:
            candidate_digest = args[0]
        else:
            candidate_digest = CURRENT_CANDIDATE_DIGEST.get()
    if candidate_digest is None:
        candidate_digest = "a" * 64

    smoke: dict[str, Any]
    if external_smoke is not None:
        smoke = external_smoke
    elif external_applicable:
        smoke_file = make_genuine_smoke_evidence(candidate_digest)
        smoke = {
            "applicable": True,
            "executed": True,
            "status": "EXECUTED",
            "blocking_gap": False,
            "details": "External smoke test passed against sandbox endpoints with runtime execution evidence.",
            "evidence_refs": [str(smoke_file)],
        }
    else:
        smoke = {
            "applicable": False,
            "executed": False,
            "status": "NOT_APPLICABLE",
            "blocking_gap": False,
            "details": "No external integrations in scope.",
            "evidence_refs": [],
        }

    selected = selected_leaf_reviews if selected_leaf_reviews is not None else []
    if evidence_refs is None:
        default_ref = ensure_default_verifier_evidence(candidate_digest)
        resolved_evidence_refs = [default_ref]
    else:
        resolved_evidence_refs = list(evidence_refs)

    payload: dict[str, Any] = {
        "candidate_digest": candidate_digest,
        "disposition": disposition,
        "findings": [],
        "risk_assessment": {
            "external_integrations": "No external API or network dependencies required.",
            "data_pipelines": "Contained memory state without external pipeline flows.",
            "concurrency_reconnect": "Single-process synchronous execution without reconnects.",
            "real_artifacts_central": False,
            "evidence_needed": ["tests/unit_verification"],
        },
        "verifier_assessment": {
            "has_failure_catching_evidence": True,
            "details": "Verifier suite includes negative test cases detecting failure paths.",
            "evidence_refs": resolved_evidence_refs,
        },
        "external_smoke": smoke,
        "selected_leaf_reviews": list(selected),
    }
    if selected:
        if leaf_reviews is not None:
            payload["leaf_reviews"] = leaf_reviews
        else:
            payload["leaf_reviews"] = [
                {
                    "request_id": f"req-{role}-{idx}-{candidate_digest[:10]}",
                    "role": role,
                    "disposition": "PASS",
                    "findings": [],
                    "execution_id": f"exec-unit-{role}-{idx}-12345",
                    "candidate_digest": candidate_digest,
                    "notes": f"Leaf review for {role} completed cleanly.",
                    "evidence_refs": [f"tests/test_{role.replace('-', '_')}.py::test_catches_defect"],
                }
                for idx, role in enumerate(selected)
            ]
    payload["reason"] = None
    payload["details"] = "Candidate verified."
    return payload

def claude_findings(
    *findings: dict[str, Any],
    selected_leaf_reviews: list[str] | None = None,
    candidate_digest: str | None = None,
    leaf_requests: list[dict[str, Any]] | None = None,
    leaf_reviews: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if candidate_digest is None:
        candidate_digest = CURRENT_CANDIDATE_DIGEST.get()
    if candidate_digest is None:
        candidate_digest = "a" * 64
    selected = selected_leaf_reviews if selected_leaf_reviews is not None else []
    default_ref = ensure_default_verifier_evidence(candidate_digest)
    processed_findings = []
    for f in findings:
        item = dict(f)
        item.setdefault("leaf_reviewer", None)
        processed_findings.append(item)

    payload: dict[str, Any] = {
        "candidate_digest": candidate_digest,
        "disposition": "FINDINGS",
        "findings": processed_findings,
        "risk_assessment": {
            "external_integrations": "No external API or network dependencies required.",
            "data_pipelines": "Contained memory state without external pipeline flows.",
            "concurrency_reconnect": "Single-process synchronous execution without reconnects.",
            "real_artifacts_central": False,
            "evidence_needed": ["tests/unit_verification"],
        },
        "verifier_assessment": {
            "has_failure_catching_evidence": True,
            "details": "Verifier suite includes negative test cases detecting failure paths.",
            "evidence_refs": [default_ref],
        },
        "external_smoke": {
            "applicable": False,
            "executed": False,
            "status": "NOT_APPLICABLE",
            "blocking_gap": False,
            "details": "No external integrations in scope.",
            "evidence_refs": [],
        },
        "selected_leaf_reviews": list(selected),
    }
    if selected:
        if leaf_reviews is not None:
            payload["leaf_reviews"] = leaf_reviews
        else:
            payload["leaf_reviews"] = [
                {
                    "request_id": f"req-{role}-{idx}-{candidate_digest[:10]}",
                    "role": role,
                    "disposition": "PASS",
                    "findings": [],
                    "execution_id": f"exec-unit-{role}-{idx}-12345",
                    "candidate_digest": candidate_digest,
                    "notes": f"Leaf review for {role} completed cleanly.",
                    "evidence_refs": [f"tests/test_{role.replace('-', '_')}.py::test_catches_defect"],
                    "failed": False,
                    "status": "COMPLETED",
                    "error": None,
                }
                for idx, role in enumerate(selected)
            ]
    else:
        payload["leaf_reviews"] = []

    payload["reason"] = None
    payload["details"] = "Findings identified during candidate review."
    return payload
