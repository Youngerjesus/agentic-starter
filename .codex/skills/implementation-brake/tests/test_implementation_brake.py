#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tomllib
from pathlib import Path
import tempfile


ROOT = Path(__file__).resolve().parents[4]
SKILL_DIR = ROOT / ".codex/skills/implementation-brake"
VALIDATOR_PATH = SKILL_DIR / "scripts/validate_evidence.py"


def digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def load_validator():
    spec = importlib.util.spec_from_file_location("implementation_brake_validator", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def valid_evidence(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema": "implementation-brake-evidence-v2",
        "requirement_id": "070-review-agent-workflow-contract",
        "requirement_semantic_hash": digest("requirement-070"),
        "producer": {
            "registered_role": "reviewer",
            "agent_config_path": ".codex/agents/reviewer.toml",
            "agent_sha256": digest("reviewer-agent"),
            "guideline_path": ".codex/skills/implementation-brake/SKILL.md",
            "guideline_sha256": digest("implementation-brake"),
        },
        "input_digests": {
            "implementation_evidence": digest("implementation"),
            "git_status": digest("git-status"),
            "verification_output": digest("verification"),
            "review_request": digest("request"),
            "review_result": digest("result"),
        },
        "verdict": "PASS",
        "verification_status": "PASS",
        "provenance_claim_ids": ["scope-1", "implementation-1"],
        "open_blockers": [],
        "created_at": "2026-09-04T10:30:00+09:00",
    }
    payload.update(overrides)
    return payload


def test_implementation_brake_is_guideline_only() -> None:
    assert not (SKILL_DIR / "references/fix-handoff.md").exists()
    assert not (ROOT / ".codex/agents/implementation-brake-reviewer.toml").exists()


def test_evidence_v2_schema_is_closed_and_plan_free() -> None:
    validator = load_validator()
    validator.validate_evidence_structure(valid_evidence())
    for invalid in (
        valid_evidence(schema="implementation-brake-evidence-v1"),
        valid_evidence(plan_handoff=digest("plan")),
        valid_evidence(producer={**valid_evidence()["producer"], "registered_role": "implementation-brake-reviewer"}),
        valid_evidence(producer={**valid_evidence()["producer"], "guideline_path": ".codex/skills/review-guidelines/SKILL.md"}),
        valid_evidence(input_digests={**valid_evidence()["input_digests"], "plan_handoff": digest("plan")}),
        valid_evidence(verdict="SHIP"),
        valid_evidence(verdict="PASS", open_blockers=["blocker-1"]),
    ):
        try:
            validator.validate_evidence_structure(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(json.dumps(invalid, indent=2))


def test_evidence_bundle_recomputes_inputs_and_rejects_stale_or_mismatched_bindings() -> None:
    validator = load_validator()
    review_validator_path = ROOT / ".codex/skills/review-guidelines/scripts/validate_review_artifact.py"
    spec = importlib.util.spec_from_file_location("review_validator_for_brake_test", review_validator_path)
    assert spec is not None and spec.loader is not None
    review_validator = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = review_validator
    spec.loader.exec_module(review_validator)

    with tempfile.TemporaryDirectory() as directory:
        requirement_dir = Path(directory) / "requirements/070-review-agent-workflow-contract"
        reviews = requirement_dir / "reviews"
        reviews.mkdir(parents=True)
        requirements = requirement_dir / "requirements.md"
        requirements.write_text(
            "---\nrequirement_id: 070-review-agent-workflow-contract\nfeature_name: Review\n"
            "updated_at: \"2026-09-04\"\nreadiness_status: Ready\nreview_state_ref: review-state.yml\n---\n"
            "# Review\n\n## User Story\nReview safely.\n\n## Problem / Intent / Outcome\nSeparate authority.\n\n"
            "## Acceptance Criteria\n- AC-001: Validate evidence.\n  - Verification: Run validator.\n\n"
            "## Out of Scope / Avoid\nNo planning prerequisite.\n\n## Success Metrics\nAll digests bind.\n\n"
            "## Failure Condition\nStale evidence passes.\n\n## Edge Cases\nMissing context.\n\n"
            "## Constraints\nClosed schemas.\n\n## Contract Preservation\nPreserve caller binding.\n",
            encoding="utf-8",
        )
        request = reviews / "implementation-brake-request.json"
        result = reviews / "implementation-brake-result.json"
        implementation = requirement_dir / "implementation-evidence.json"
        git_status = requirement_dir / "git-status.txt"
        verification = requirement_dir / "verification-output.txt"
        artifact = reviews / "implementation-brake.json"

        caller = {
            "actor_id": "meta-agent",
            "authority": "META_AGENT",
            "topology_id": "topology-070",
            "topology_version": 1,
            "delegation_id": None,
            "delegation_version": None,
        }
        request_payload = {
            "schema_version": "review-request-v1",
            "request_id": "brake-070",
            "target": {"kind": "working_tree", "identity": "candidate-070", "candidate_digest": digest("candidate")},
            "caller_binding": caller,
            "objective": "Review implementation quality.",
            "accepted_scope": ["requirement-070"],
            "affected_contracts": ["AC-011"],
            "evidence_hints": [],
            "requested_guideline": ".codex/skills/implementation-brake/SKILL.md",
        }
        provenance = {
            "claim_id": "scope-1",
            "evidence_ref": "requirements.md#AC-011",
            "provenance_class": "ACCEPTED_REQUIREMENT",
            "authority_level": "SCOPE_AUTHORITY",
            "observed_or_issued_at": "2026-09-04T10:00:00+09:00",
            "lineage_id": "requirement:070",
            "precedes_candidate": True,
        }
        result_payload = {
            "schema_version": "review-result-v1",
            "request_id": "brake-070",
            "target_digest": digest("candidate"),
            "caller_binding": caller,
            "consumer_binding": caller,
            "reviewer_binding": {
                "registered_role": "reviewer",
                "agent_config_path": ".codex/agents/reviewer.toml",
                "agent_sha256": validator.file_digest(ROOT / ".codex/agents/reviewer.toml"),
            },
            "guideline_binding": {
                "path": ".codex/skills/implementation-brake/SKILL.md",
                "sha256": validator.file_digest(SKILL_DIR / "SKILL.md"),
            },
            "provenance": [provenance],
            "scope_authority_claim_ids": ["scope-1"],
            "material_claim_ids": ["scope-1"],
            "findings": [],
            "residual_risks": [],
            "verdict": "PASS",
            "created_at": "2026-09-04T10:30:00+09:00",
        }
        request.write_text(json.dumps(request_payload), encoding="utf-8")
        result.write_text(json.dumps(result_payload), encoding="utf-8")
        implementation.write_text('{"status":"implemented"}', encoding="utf-8")
        git_status.write_text("clean\n", encoding="utf-8")
        verification.write_text("PASS\n", encoding="utf-8")

        payload = valid_evidence(
            requirement_semantic_hash=validator.requirement_semantic_hash(requirements),
            producer={
                "registered_role": "reviewer",
                "agent_config_path": ".codex/agents/reviewer.toml",
                "agent_sha256": validator.file_digest(ROOT / ".codex/agents/reviewer.toml"),
                "guideline_path": ".codex/skills/implementation-brake/SKILL.md",
                "guideline_sha256": validator.file_digest(SKILL_DIR / "SKILL.md"),
            },
            input_digests={
                "implementation_evidence": validator.file_digest(implementation),
                "git_status": validator.file_digest(git_status),
                "verification_output": validator.file_digest(verification),
                "review_request": validator.file_digest(request),
                "review_result": validator.file_digest(result),
            },
            provenance_claim_ids=["scope-1"],
        )
        artifact.write_text(json.dumps(payload), encoding="utf-8")
        paths = {
            "evidence_path": artifact,
            "requirement_path": requirements,
            "review_request_path": request,
            "review_result_path": result,
            "implementation_evidence_path": implementation,
            "git_status_path": git_status,
            "verification_output_path": verification,
        }
        validator.validate_evidence_bundle(**paths)

        stale_cases = [
            {**payload, "requirement_id": "wrong"},
            {**payload, "requirement_semantic_hash": digest("stale")},
            {**payload, "producer": {**payload["producer"], "agent_sha256": digest("stale")}},
            {**payload, "producer": {**payload["producer"], "guideline_sha256": digest("stale")}},
            {**payload, "input_digests": {**payload["input_digests"], "implementation_evidence": digest("stale")}},
            {**payload, "input_digests": {**payload["input_digests"], "git_status": digest("stale")}},
            {**payload, "input_digests": {**payload["input_digests"], "verification_output": digest("stale")}},
            {**payload, "input_digests": {**payload["input_digests"], "review_request": digest("stale")}},
            {**payload, "input_digests": {**payload["input_digests"], "review_result": digest("stale")}},
            {**payload, "verdict": "NEEDS_CONTEXT", "open_blockers": ["context"]},
            {**payload, "provenance_claim_ids": ["missing"]},
        ]
        for stale in stale_cases:
            artifact.write_text(json.dumps(stale), encoding="utf-8")
            try:
                validator.validate_evidence_bundle(**paths)
            except ValueError:
                pass
            else:
                raise AssertionError(json.dumps(stale, indent=2))
        artifact.write_text(json.dumps(payload), encoding="utf-8")


def test_agent_registry_has_no_obsolete_review_roles() -> None:
    config = tomllib.loads((ROOT / ".codex/config.toml").read_text(encoding="utf-8"))
    assert "implementation-brake-reviewer" not in config["agents"]
    assert config["agents"]["codex-review-orchestrator"]["config_file"] == "agents/codex-review-orchestrator.toml"
    assert config["agents"]["review-scope-arbiter"]["config_file"] == "agents/review-scope-arbiter.toml"


def test_retained_review_role_configs_load_with_read_only_boundary() -> None:
    script = ROOT / ".codex/skills/codex-review/scripts/supervisor.py"
    import sys
    sys.path.insert(0, str(script.parent))
    from supervisor import load_read_only_role
    config = tomllib.loads((ROOT / ".codex/config.toml").read_text())
    for name in ("reviewer", "requirement-outcome-reviewer"):
        role = load_read_only_role(ROOT / ".codex" / config["agents"][name]["config_file"])
        assert role["model"] == "gpt-6.3-astra"
        assert role["sandbox_mode"] == "read-only"
