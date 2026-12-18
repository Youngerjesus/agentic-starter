#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
import tempfile

import yaml


ROOT = Path(__file__).resolve().parents[4]
SKILL_DIR = ROOT / ".claude/skills/implementation-brake"
VALIDATOR_PATH = SKILL_DIR / "scripts/validate_evidence.py"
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
            "agent_config_path": ".claude/agents/reviewer.md",
            "agent_sha256": digest("reviewer-agent"),
            "guideline_path": ".claude/skills/implementation-brake/SKILL.md",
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
    assert not (ROOT / ".claude/agents/implementation-brake-reviewer.md").exists()


def test_evidence_v2_schema_is_closed_and_plan_free() -> None:
    validator = load_validator()
    validator.validate_evidence_structure(valid_evidence())
    for invalid in (
        valid_evidence(schema="implementation-brake-evidence-v1"),
        valid_evidence(plan_handoff=digest("plan")),
        valid_evidence(producer={**valid_evidence()["producer"], "registered_role": "implementation-brake-reviewer"}),
        valid_evidence(producer={**valid_evidence()["producer"], "guideline_path": ".claude/skills/review-guidelines/SKILL.md"}),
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
    review_validator_path = ROOT / ".claude/skills/review-guidelines/scripts/validate_review_artifact.py"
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
            "requested_guideline": ".claude/skills/implementation-brake/SKILL.md",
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
                "agent_config_path": ".claude/agents/reviewer.md",
                "agent_sha256": validator.file_digest(ROOT / ".claude/agents/reviewer.md"),
            },
            "guideline_binding": {
                "path": ".claude/skills/implementation-brake/SKILL.md",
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
                "agent_config_path": ".claude/agents/reviewer.md",
                "agent_sha256": validator.file_digest(ROOT / ".claude/agents/reviewer.md"),
                "guideline_path": ".claude/skills/implementation-brake/SKILL.md",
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
    # Claude Code registers a subagent by the existence of .claude/agents/<name>.md.
    # The Codex-era "claude-review-orchestrator is not a registered role" check has
    # no file-existence equivalent: the CRO definition must live in .claude/agents
    # for the claude-review supervisor, which makes it a discoverable subagent.
    assert not (AGENTS_DIR / "implementation-brake-reviewer.md").exists()
    assert (AGENTS_DIR / "review-scope-arbiter.md").is_file()
    assert read_agent("review-scope-arbiter")["name"] == "review-scope-arbiter"


def test_integrated_review_uses_generic_read_only_leaf_without_retired_roles() -> None:
    agent = read_agent("reviewer")
    disallowed = agent.get("disallowedTools", [])
    if isinstance(disallowed, str):
        disallowed = [tool.strip() for tool in disallowed.split(",")]
    assert WRITE_TOOLS <= set(disallowed)
    for retired in ("code-quality-reviewer", "implementation-shortcut-bypass-reviewer", "code-reviewer"):
        assert not (AGENTS_DIR / f"{retired}.md").exists()
