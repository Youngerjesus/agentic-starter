#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[4]
SKILL_DIR = ROOT / ".claude/skills/finding-arbitration"
HELPER_PATH = SKILL_DIR / "scripts/finding_arbitration.py"
CONTRACT_PATH = SKILL_DIR / "references/finding_arbitration_contract.toml"
AGENTS_DIR = ROOT / ".claude/agents"
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}


def read_agent(role: str) -> dict:
    """Parse .claude/agents/<role>.md: YAML frontmatter plus the prompt body."""
    path = AGENTS_DIR / f"{role}.md"
    text = path.read_text(encoding="utf-8")
    header, separator, body = text.removeprefix("---\n").partition("\n---\n")
    if not text.startswith("---\n") or not separator:
        raise AssertionError(f"{path} must start with a closed YAML frontmatter block")
    agent = yaml.safe_load(header)
    agent["prompt"] = body.strip()
    return agent


def is_read_only(agent: dict) -> bool:
    if "tools" in agent:
        return not WRITE_TOOLS & {tool.strip() for tool in agent["tools"].split(",")}
    disallowed = {tool.strip() for tool in agent.get("disallowedTools", "").split(",")}
    return WRITE_TOOLS <= disallowed


def load_helper():
    spec = importlib.util.spec_from_file_location("finding_arbitration", HELPER_PATH)
    if spec is None or spec.loader is None:
        raise AssertionError(f"cannot load helper at {HELPER_PATH}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def valid_finding(**overrides):
    finding = {
        "finding_id": "finding-1",
        "source_finding_ids": ["reviewer-a:finding-1"],
        "validity": "substantiated",
        "scope": "in_scope",
        "reported_severity": "critical",
        "adjudicated_severity": "critical",
        "disposition": "FIX",
        "authority_refs": ["requirements/042-example/requirements.md#AC-1"],
        "evidence_refs": ["tests/test_example.py::test_contract"],
        "rationale": "The observed behavior violates AC-1.",
        "next_action": "Repair only the failing AC-1 behavior through TDD.",
    }
    finding.update(overrides)
    return finding


def valid_result(**overrides):
    result = {
        "schema_version": "finding-arbitration-v1",
        "stage": "implementation",
        "arbiter_role": "implementation-finding-arbiter",
        "requirement_id": "042-example",
        "checkpoint_id": "checkpoint-current",
        "input_fingerprint": "sha256:current",
        "finding_clusters": [valid_finding()],
        "overall_status": "ACTION_REQUIRED",
    }
    result.update(overrides)
    return result


def assert_contract_and_registry() -> None:
    contract = tomllib.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    assert contract["schema_version"] == "finding-arbitration-v1"
    assert contract["validity"] == [
        "substantiated",
        "plausible_unproven",
        "contradicted",
        "duplicate",
        "non_actionable",
    ]
    assert contract["scope"] == [
        "in_scope",
        "ambiguous",
        "out_of_scope",
    ]
    assert contract["severity"] == ["critical", "warning", "info"]
    assert "proportionality" not in contract
    assert contract["disposition"] == [
        "FIX",
        "COLLECT_EVIDENCE",
        "DEFER",
        "REJECT_FALSE_POSITIVE",
        "REJECT_OUT_OF_SCOPE",
        "ESCALATE_TO_USER",
    ]

    expected_roles = {
        "requirement": "requirement-finding-arbiter",
        "implementation": "implementation-finding-arbiter",
    }
    for stage, role in expected_roles.items():
        assert contract["stages"][stage]["role"] == role
        role_config = read_agent(role)
        assert role_config["name"] == role
        assert role_config["model"] == "opus"
        assert role_config["effort"] == "high"
        assert is_read_only(role_config)
        assert role_config["prompt"]


def assert_trigger_contract(helper) -> None:
    clean = {
        "reported_severity": "warning",
        "main_proposed_action": "accept",
        "proposes_new_component": False,
        "changes_threat_model": False,
        "changes_product_scope": False,
        "reviewer_conflict": False,
        "repeated_without_independent_evidence": False,
        "repair_chain_new_finding": False,
        "reappeared_after_rejection": False,
    }
    decision = helper.evaluate_trigger(clean)
    assert decision == {"required": False, "reasons": []}

    for field in [
        "proposes_new_component",
        "changes_threat_model",
        "changes_product_scope",
        "reviewer_conflict",
        "repeated_without_independent_evidence",
        "repair_chain_new_finding",
        "reappeared_after_rejection",
    ]:
        event = dict(clean)
        event[field] = True
        decision = helper.evaluate_trigger(event)
        assert decision["required"] is True
        assert field in decision["reasons"]

    critical = dict(clean, reported_severity="critical")
    assert helper.evaluate_trigger(critical)["required"] is True
    rejected = dict(clean, main_proposed_action="reject")
    assert helper.evaluate_trigger(rejected)["required"] is True
    deferred = dict(clean, main_proposed_action="defer")
    assert helper.evaluate_trigger(deferred)["required"] is True

    invalid_events = [
        {key: value for key, value in clean.items() if key != "reviewer_conflict"},
        dict(clean, unexpected=True),
        dict(clean, reported_severity="urgent"),
        dict(clean, main_proposed_action="ignore"),
        dict(clean, main_proposed_action=[]),
        dict(clean, proposes_new_component="yes"),
    ]
    for event in invalid_events:
        try:
            helper.evaluate_trigger(event)
        except ValueError:
            pass
        else:
            raise AssertionError(f"invalid trigger event was accepted: {event}")


def assert_result_validation(helper) -> None:
    expected = {
        "stage": "implementation",
        "role": "implementation-finding-arbiter",
        "requirement_id": "042-example",
        "checkpoint_id": "checkpoint-current",
        "input_fingerprint": "sha256:current",
    }
    assert helper.validate_result(valid_result(), expected) == []

    invalid_cases = [
        valid_result(stage="requirement"),
        valid_result(input_fingerprint="sha256:stale"),
        valid_result(overall_status="CLEAR"),
        valid_result(
            finding_clusters=[
                valid_finding(
                    validity="plausible_unproven",
                    disposition="FIX",
                )
            ]
        ),
        valid_result(finding_clusters=[valid_finding(disposition="FIX_MINIMAL")]),
        valid_result(
            finding_clusters=[
                valid_finding(disposition="FIX_WITH_JUSTIFIED_COMPLEXITY")
            ]
        ),
        valid_result(
            finding_clusters=[
                valid_finding(disposition="FINDING_VALID_BUT_SOLUTION_REJECTED")
            ]
        ),
        valid_result(
            finding_clusters=[valid_finding(proportionality="minimal_sufficient")]
        ),
        valid_result(
            finding_clusters=[
                valid_finding(
                    validity="substantiated",
                    adjudicated_severity="warning",
                    disposition="COLLECT_EVIDENCE",
                )
            ],
            overall_status="EVIDENCE_REQUIRED",
        ),
        valid_result(
            finding_clusters=[
                valid_finding(
                    disposition="DEFER",
                    adjudicated_severity="critical",
                )
            ],
            overall_status="CLEAR",
        ),
        valid_result(
            finding_clusters=[
                valid_finding(
                    scope="out_of_scope",
                    adjudicated_severity="warning",
                    disposition="DEFER",
                )
            ],
            overall_status="CLEAR",
        ),
        valid_result(
            finding_clusters=[
                valid_finding(disposition=[])
            ],
        ),
    ]
    for payload in invalid_cases:
        errors = helper.validate_result(payload, expected)
        assert errors, json.dumps(payload, indent=2)

    evidence_needed = valid_result(
        finding_clusters=[
            valid_finding(
                validity="plausible_unproven",
                disposition="COLLECT_EVIDENCE",
                adjudicated_severity="warning",
            )
        ],
        overall_status="EVIDENCE_REQUIRED",
    )
    assert helper.validate_result(evidence_needed, expected) == []

    user_decision = valid_result(
        finding_clusters=[
            valid_finding(
                validity="substantiated",
                scope="ambiguous",
                disposition="ESCALATE_TO_USER",
            )
        ],
        overall_status="USER_DECISION_REQUIRED",
    )
    assert helper.validate_result(user_decision, expected) == []

    unknown_scope = valid_result(
        finding_clusters=[
            valid_finding(
                scope="scope_expansion",
                adjudicated_severity="warning",
                disposition="DEFER",
            )
        ],
        overall_status="CLEAR",
    )
    assert helper.validate_result(unknown_scope, expected) == [
        "finding_clusters[0].scope has invalid value 'scope_expansion'"
    ]

    blocked = valid_result(finding_clusters=[], overall_status="BLOCKED_INVALID")
    assert helper.validate_result(blocked, expected) == []
    contradictory_blocked = valid_result(overall_status="BLOCKED_INVALID")
    assert helper.validate_result(contradictory_blocked, expected)


def assert_cli_failure_contract() -> None:
    with tempfile.TemporaryDirectory() as directory:
        temporary = Path(directory)
        malformed = temporary / "malformed.json"
        malformed.write_text("{bad", encoding="utf-8")
        missing = temporary / "missing.json"
        invalid_utf8 = temporary / "invalid-utf8.json"
        invalid_utf8.write_bytes(b"\x80")
        for artifact in [malformed, missing, invalid_utf8]:
            result = subprocess.run(
                [
                    sys.executable,
                    str(HELPER_PATH),
                    "validate",
                    "--artifact",
                    str(artifact),
                    "--stage",
                    "implementation",
                    "--role",
                    "implementation-finding-arbiter",
                    "--requirement-id",
                    "042-example",
                    "--checkpoint-id",
                    "checkpoint-current",
                    "--input-fingerprint",
                    "sha256:current",
                ],
                text=True,
                capture_output=True,
                check=False,
            )
            assert result.returncode == 2
            assert result.stderr == ""
            payload = json.loads(result.stdout)
            assert payload["valid"] is False
            assert payload["errors"]

        trigger = subprocess.run(
            [sys.executable, str(HELPER_PATH), "trigger", "--input", str(invalid_utf8)],
            text=True,
            capture_output=True,
            check=False,
        )
        assert trigger.returncode == 2
        assert trigger.stderr == ""
        assert json.loads(trigger.stdout)["valid"] is False


def assert_routing_contract() -> None:
    contract = tomllib.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    expected_owners = {
        "requirement": "requirement-clarifier",
        "implementation": "parent-or-task-orchestrator",
    }
    for stage, owner in expected_owners.items():
        stage_contract = contract["stages"][stage]
        assert stage_contract["owner"] == owner
        assert stage_contract["fallback_action"] == "structured_blocked"
        assert stage_contract["clean_path"] == "skip"
        assert stage_contract["result_authority"] == "advisory_evidence"

    for integration in contract["integrations"].values():
        skill_path = ROOT / integration["skill_path"]
        assert skill_path.is_file()
        assert integration["boundary"]

    lifecycle_path = SKILL_DIR / "scripts/subagent_lifecycle.py"
    spec = importlib.util.spec_from_file_location("subagent_lifecycle", lifecycle_path)
    assert spec is not None and spec.loader is not None
    lifecycle = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = lifecycle
    spec.loader.exec_module(lifecycle)
    policies = lifecycle.fallback_policies()
    for gate in [
        "requirement-finding-arbitration",
        "implementation-finding-arbitration",
    ]:
        assert policies[gate].action == lifecycle.FallbackAction.STRUCTURED_BLOCKED


def main() -> None:
    helper = load_helper()
    assert_contract_and_registry()
    assert_trigger_contract(helper)
    assert_result_validation(helper)
    assert_cli_failure_contract()
    assert_routing_contract()
    print("finding arbitration contract checks passed")


if __name__ == "__main__":
    main()
