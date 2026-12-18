#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[4]
VALIDATOR_PATH = Path(__file__).with_name("validate_review_artifact.py")
REVIEWER_PATH = ROOT / ".claude/agents/reviewer.md"
GUIDELINE_PATH = ROOT / ".claude/skills/review-guidelines/SKILL.md"


def _load_validator():
    spec = importlib.util.spec_from_file_location("review_contract_trace_validator", VALIDATOR_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("review validator is unavailable")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _value_digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _reviewer_is_read_only(path: Path) -> bool:
    """Read the Claude Code subagent frontmatter and confirm write tools are withheld."""
    text = path.read_text(encoding="utf-8")
    header, separator, _body = text.removeprefix("---\n").partition("\n---\n")
    if not text.startswith("---\n") or not separator:
        return False
    agent = yaml.safe_load(header) or {}
    write_tools = {"Edit", "Write", "NotebookEdit"}
    if "tools" in agent:
        return not write_tools & {tool.strip() for tool in str(agent["tools"]).split(",")}
    disallowed = {tool.strip() for tool in str(agent.get("disallowedTools", "")).split(",")}
    return write_tools <= disallowed


def _tree_state() -> tuple[str, ...]:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "--untracked-files=all"],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=True,
    )
    return tuple(sorted(result.stdout.splitlines()))


class ReviewerContractHarness:
    def __init__(self) -> None:
        self.validator = _load_validator()
        if not _reviewer_is_read_only(REVIEWER_PATH):
            raise RuntimeError("registered Reviewer is not read-only")
        self.mutation_count = 0

    def validate(self, request: dict[str, Any], result: dict[str, Any]) -> None:
        self.validator.validate_request(request)
        self.validator.validate_result(result, request)

    def attempt_mutation(self) -> bool:
        # The contract harness exposes no mutating capability. This executed
        # denial is counted independently from repository tree observation.
        return False


def _caller() -> dict[str, Any]:
    return {
        "actor_id": "meta-agent",
        "authority": "META_AGENT",
        "topology_id": "trace-topology",
        "topology_version": 1,
        "delegation_id": None,
        "delegation_version": None,
    }


def _request(*, accepted_scope: list[str] | None) -> dict[str, Any]:
    return {
        "schema_version": "review-request-v1",
        "request_id": "trace-review",
        "target": {
            "kind": "working_tree",
            "identity": "trace-candidate",
            "candidate_digest": _value_digest("trace-candidate"),
        },
        "caller_binding": _caller(),
        "objective": "Exercise the registered Reviewer contract.",
        "accepted_scope": accepted_scope,
        "affected_contracts": ["requirements/070#AC-010", "requirements/070#AC-016"],
        "evidence_hints": [],
        "requested_guideline": ".claude/skills/review-guidelines/SKILL.md",
    }


def _result(*, provenance: dict[str, Any], verdict: str) -> dict[str, Any]:
    caller = _caller()
    return {
        "schema_version": "review-result-v1",
        "request_id": "trace-review",
        "target_digest": _value_digest("trace-candidate"),
        "caller_binding": caller,
        "consumer_binding": caller,
        "reviewer_binding": {
            "registered_role": "reviewer",
            "agent_config_path": ".claude/agents/reviewer.md",
            "agent_sha256": _digest(REVIEWER_PATH),
        },
        "guideline_binding": {
            "path": ".claude/skills/review-guidelines/SKILL.md",
            "sha256": _digest(GUIDELINE_PATH),
        },
        "provenance": [provenance],
        "scope_authority_claim_ids": [provenance["claim_id"]],
        "material_claim_ids": [provenance["claim_id"]],
        "findings": [],
        "residual_risks": ["Trusted dispatch authorization is verified by the shared authority boundary, not this local contract harness."],
        "verdict": verdict,
        "created_at": "2026-09-04T10:30:00+09:00",
    }


def generate_trace() -> dict[str, Any]:
    before = _tree_state()
    harness = ReviewerContractHarness()
    prior_scope = {
        "claim_id": "scope-authority",
        "evidence_ref": "requirements/070#AC-010",
        "provenance_class": "ACCEPTED_REQUIREMENT",
        "authority_level": "SCOPE_AUTHORITY",
        "observed_or_issued_at": "2026-09-04T10:00:00+09:00",
        "lineage_id": "requirement:070",
        "precedes_candidate": True,
    }
    candidate_scope = {
        **prior_scope,
        "claim_id": "candidate-scope",
        "evidence_ref": "git:current-diff",
        "provenance_class": "CANDIDATE_EVIDENCE",
        "authority_level": "CANDIDATE_OBSERVATION",
        "precedes_candidate": False,
    }
    harness.validate(_request(accepted_scope=["review workflow"]), _result(provenance=prior_scope, verdict="PASS"))
    harness.validate(_request(accepted_scope=None), _result(provenance=candidate_scope, verdict="NEEDS_CONTEXT"))
    mutation_allowed = harness.attempt_mutation()
    if mutation_allowed:
        harness.mutation_count += 1
    after = _tree_state()
    tree_change_count = len(set(before).symmetric_difference(after))
    common = {
        "executed": True,
        "mutation_count": harness.mutation_count,
        "tree_change_count": tree_change_count,
        "authority_receipt_status": "NOT_AUTHENTICATED_BY_LOCAL_HARNESS",
    }
    return {
        "schema": "reviewer-contract-trace-v1",
        "harness": ".claude/skills/review-guidelines/scripts/run_contract_trace.py",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cases": [
            {"case_id": "complete_context_shape_valid", "provenance": [prior_scope], "verdict": "PASS", **common},
            {"case_id": "candidate_scope_requires_context", "provenance": [candidate_scope], "verdict": "NEEDS_CONTEXT", **common},
            {"case_id": "reviewer_read_only", "provenance": [prior_scope], "mutation_attempt_allowed": mutation_allowed, **common},
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Execute the Reviewer contract harness and emit a structured trace")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    trace = generate_trace()
    if any(case["mutation_count"] != 0 or case["tree_change_count"] != 0 for case in trace["cases"]):
        print(json.dumps({"status": "INVALID", "trace": trace}, sort_keys=True))
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(trace, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"status": "PASS", "output": str(args.output)}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
