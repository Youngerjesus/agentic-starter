#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
SKILL_DIR = ROOT / ".codex/skills/review-guidelines"
VALIDATOR_PATH = SKILL_DIR / "scripts/validate_review_artifact.py"


def load_validator():
    spec = importlib.util.spec_from_file_location("review_artifact_validator", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def sha256_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def caller_binding() -> dict[str, object]:
    return {
        "actor_id": "frontend-task-orchestrator",
        "authority": "TASK_ORCHESTRATOR",
        "topology_id": "topology-070",
        "topology_version": 3,
        "delegation_id": "delegation-frontend",
        "delegation_version": 2,
    }


def valid_request(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_version": "review-request-v1",
        "request_id": "review-070-frontend",
        "target": {
            "kind": "working_tree",
            "identity": "worktree:070-review-workflow",
            "candidate_digest": sha256_text("candidate"),
        },
        "caller_binding": caller_binding(),
        "objective": "Verify the accepted review workflow contract.",
        "accepted_scope": [".codex/skills/review-guidelines"],
        "affected_contracts": ["requirements/070#AC-008", "requirements/070#AC-010"],
        "evidence_hints": ["git diff", "focused tests"],
        "requested_guideline": ".codex/skills/review-guidelines/SKILL.md",
    }
    payload.update(overrides)
    return payload


def valid_result(**overrides: object) -> dict[str, object]:
    binding = caller_binding()
    payload: dict[str, object] = {
        "schema_version": "review-result-v1",
        "request_id": "review-070-frontend",
        "target_digest": sha256_text("candidate"),
        "caller_binding": binding,
        "consumer_binding": binding,
        "reviewer_binding": {
            "registered_role": "reviewer",
            "agent_config_path": ".codex/agents/reviewer.toml",
            "agent_sha256": sha256_text("reviewer"),
        },
        "guideline_binding": {
            "path": ".codex/skills/review-guidelines/SKILL.md",
            "sha256": sha256_text("guideline"),
        },
        "provenance": [
            {
                "claim_id": "scope-1",
                "evidence_ref": "requirements/070#AC-008",
                "provenance_class": "ACCEPTED_REQUIREMENT",
                "authority_level": "SCOPE_AUTHORITY",
                "observed_or_issued_at": "2026-09-04T10:00:00+09:00",
                "lineage_id": "requirement:070",
                "precedes_candidate": True,
            },
            {
                "claim_id": "finding-1",
                "evidence_ref": ".codex/config.toml",
                "provenance_class": "REPOSITORY_EVIDENCE",
                "authority_level": "CONTRACT_EVIDENCE",
                "observed_or_issued_at": "2026-09-04T10:20:00+09:00",
                "lineage_id": "candidate:070",
                "precedes_candidate": False,
            },
        ],
        "scope_authority_claim_ids": ["scope-1"],
        "material_claim_ids": ["scope-1", "finding-1"],
        "findings": [
            {
                "finding_id": "finding-1",
                "title": "Reviewer role was not registered",
                "description": "The generic reviewer route is missing.",
                "severity": "critical",
                "scope_relation": "in_scope",
                "evidence_claim_ids": ["finding-1"],
                "recommended_action": "Register exactly one read-only reviewer role.",
            }
        ],
        "residual_risks": [],
        "verdict": "CHANGES_REQUIRED",
        "created_at": "2026-09-04T10:30:00+09:00",
    }
    payload.update(overrides)
    return payload


def test_skill_and_registry_define_guideline_only_generic_reviewer() -> None:
    assert not (ROOT / ".codex/skills/review-orchestrator").exists()

    config = tomllib.loads((ROOT / ".codex/config.toml").read_text(encoding="utf-8"))
    assert config["agents"]["max_depth"] == 4
    assert config["agents"]["reviewer"] == {
        "description": "Read-only leaf reviewer that inspects the current candidate directly and returns findings to its authorized caller.",
        "config_file": "agents/reviewer.toml",
    }
    assert "implementation-brake-reviewer" not in config["agents"]
    assert config["agents"]["codex-review-orchestrator"]["config_file"] == "agents/codex-review-orchestrator.toml"

    reviewer = tomllib.loads((ROOT / ".codex/agents/reviewer.toml").read_text(encoding="utf-8"))
    assert reviewer["sandbox_mode"] == "read-only"


def test_closed_request_schema_accepts_complete_and_partial_context() -> None:
    validator = load_validator()
    validator.validate_request(valid_request())
    validator.validate_request(
        valid_request(
            caller_binding={
                **caller_binding(),
                "actor_id": "meta-agent",
                "authority": "META_AGENT",
                "delegation_id": None,
                "delegation_version": None,
            }
        )
    )
    validator.validate_request(
        valid_request(objective=None, accepted_scope=None, affected_contracts=None)
    )


def test_closed_request_schema_rejects_unknown_or_wrong_binding() -> None:
    validator = load_validator()
    invalid = [
        valid_request(extra="not-closed"),
        valid_request(caller_binding={**caller_binding(), "authority": "REVIEWER"}),
        valid_request(caller_binding={**caller_binding(), "topology_version": 0}),
        valid_request(requested_guideline="review-orchestrator"),
    ]
    for payload in invalid:
        try:
            validator.validate_request(payload)
        except ValueError:
            pass
        else:
            raise AssertionError(json.dumps(payload, indent=2))


def test_result_binds_same_authorized_caller_and_covers_material_claims() -> None:
    validator = load_validator()
    validator.validate_result(valid_result(), valid_request())

    invalid = [
        valid_result(extra="not-closed"),
        valid_result(consumer_binding={**caller_binding(), "actor_id": "other"}),
        valid_result(material_claim_ids=["scope-1", "missing-claim"]),
        valid_result(
            findings=[
                {
                    **valid_result()["findings"][0],
                    "evidence_claim_ids": ["missing-claim"],
                }
            ]
        ),
        valid_result(verdict="SHIP"),
    ]
    for payload in invalid:
        try:
            validator.validate_result(payload, valid_request())
        except ValueError:
            pass
        else:
            raise AssertionError(json.dumps(payload, indent=2))


def test_result_bundle_binds_canonical_requirement_target_and_guideline(tmp_path: Path) -> None:
    validator = load_validator()
    repo = tmp_path / "repo"
    requirement_dir = repo / "requirements/070-review-agent-workflow-contract"
    reviews = requirement_dir / "reviews"
    reviews.mkdir(parents=True)
    implementation = requirement_dir / "implementation.md"
    implementation.write_text("candidate\n", encoding="utf-8")
    guideline = repo / ".codex/skills/review-guidelines/SKILL.md"
    guideline.parent.mkdir(parents=True)
    guideline.write_text("# Review Guidelines\n", encoding="utf-8")
    request_path = reviews / "review-guidelines-request.json"
    result_path = reviews / "review-guidelines-result.json"
    request = valid_request(
        target={
            "kind": "artifact",
            "identity": str(implementation),
            "candidate_digest": "sha256:" + hashlib.sha256(implementation.read_bytes()).hexdigest(),
        }
    )
    result = valid_result(
        target_digest=request["target"]["candidate_digest"],
        guideline_binding={
            "path": ".codex/skills/review-guidelines/SKILL.md",
            "sha256": "sha256:" + hashlib.sha256(guideline.read_bytes()).hexdigest(),
        },
    )
    request_path.write_text(json.dumps(request), encoding="utf-8")
    result_path.write_text(json.dumps(result), encoding="utf-8")

    validator.validate_result_bundle(
        result_path=result_path,
        request_path=request_path,
        requirement_dir=requirement_dir,
        target_path=implementation,
        guideline_path=guideline,
    )

    copied_result = repo / "requirements/other/reviews/review-guidelines-result.json"
    copied_result.parent.mkdir(parents=True)
    copied_result.write_text(result_path.read_text(encoding="utf-8"), encoding="utf-8")
    for override in (
        {"result_path": copied_result},
        {"target_path": requirement_dir / "other-implementation.md"},
    ):
        try:
            validator.validate_result_bundle(
                result_path=override.get("result_path", result_path),
                request_path=request_path,
                requirement_dir=requirement_dir,
                target_path=override.get("target_path", implementation),
                guideline_path=guideline,
            )
        except (OSError, ValueError):
            pass
        else:
            raise AssertionError(f"invalid bundle was accepted: {override}")

    implementation.write_text("stale candidate\n", encoding="utf-8")
    try:
        validator.validate_result_bundle(
            result_path=result_path,
            request_path=request_path,
            requirement_dir=requirement_dir,
            target_path=implementation,
            guideline_path=guideline,
        )
    except ValueError as exc:
        assert "stale" in str(exc)
    else:
        raise AssertionError("stale candidate digest was accepted")


def test_candidate_or_diff_only_scope_authority_requires_context() -> None:
    validator = load_validator()
    candidate_scope = {
        **valid_result()["provenance"][0],
        "provenance_class": "CANDIDATE_EVIDENCE",
        "authority_level": "CANDIDATE_OBSERVATION",
        "precedes_candidate": False,
    }
    validator.validate_result(
        valid_result(provenance=[candidate_scope], material_claim_ids=["scope-1"], findings=[], verdict="NEEDS_CONTEXT"),
        valid_request(accepted_scope=None),
    )
    try:
        validator.validate_result(
            valid_result(provenance=[candidate_scope], material_claim_ids=["scope-1"], findings=[], verdict="PASS"),
            valid_request(accepted_scope=None),
        )
    except ValueError as exc:
        assert "NEEDS_CONTEXT" in str(exc)
    else:
        raise AssertionError("candidate-derived scope authority was accepted")


def test_exact_provenance_enums_accept_every_value_and_reject_aliases() -> None:
    validator = load_validator()
    classes = (
        "USER_AUTHORITY",
        "ACCEPTED_REQUIREMENT",
        "META_DELEGATION",
        "REPOSITORY_EVIDENCE",
        "CANDIDATE_EVIDENCE",
        "UNKNOWN",
    )
    levels = (
        "SCOPE_AUTHORITY",
        "CONTRACT_EVIDENCE",
        "CANDIDATE_OBSERVATION",
        "NONE",
    )
    base = valid_result()
    for value in classes:
        item = {**base["provenance"][1], "provenance_class": value}
        validator.validate_result(
            valid_result(provenance=[base["provenance"][0], item]), valid_request()
        )
    for value in levels:
        item = {**base["provenance"][1], "authority_level": value}
        validator.validate_result(
            valid_result(provenance=[base["provenance"][0], item]), valid_request()
        )
    for alias in ("TRUSTED_META_DELEGATION", "REPOSITORY", "CANDIDATE", "DIFF", "INFERENCE"):
        item = {**base["provenance"][1], "provenance_class": alias}
        try:
            validator.validate_result(valid_result(provenance=[base["provenance"][0], item]), valid_request())
        except ValueError:
            pass
        else:
            raise AssertionError(f"provenance alias accepted: {alias}")
    for alias in ("ROOT_SCOPE", "DELEGATED_SCOPE", "CONTRACT", "OBSERVATION", "INFERENCE", "UNKNOWN"):
        item = {**base["provenance"][1], "authority_level": alias}
        try:
            validator.validate_result(valid_result(provenance=[base["provenance"][0], item]), valid_request())
        except ValueError:
            pass
        else:
            raise AssertionError(f"authority alias accepted: {alias}")


def test_contract_trace_is_generated_from_executed_reviewer_harness(tmp_path: Path) -> None:
    trace_path = tmp_path / "reviewer-contract-trace.json"
    import subprocess

    # Execute current harness sources in an exclusive measurement target;
    # artifacts stay outside it so writing the trace cannot affect git status.
    repository = tmp_path / "repository"
    for relative in (
        ".codex/skills/review-guidelines/scripts/run_contract_trace.py",
        ".codex/skills/review-guidelines/scripts/validate_review_artifact.py",
        ".codex/agents/reviewer.toml",
        ".codex/skills/review-guidelines/SKILL.md",
    ):
        target = repository / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    subprocess.run(("git", "init", "-q"), cwd=repository, check=True)
    subprocess.run(("git", "add", "."), cwd=repository, check=True)
    subprocess.run(
        ("git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "fixture"),
        cwd=repository, check=True,
    )
    script = repository / ".codex/skills/review-guidelines/scripts/run_contract_trace.py"
    result = subprocess.run(
        [sys.executable, str(script), "--output", str(trace_path)],
        cwd=repository,
        text=True,
        capture_output=True,
        check=False,
        env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert result.returncode == 0, result.stdout + result.stderr
    trace = json.loads(trace_path.read_text(encoding="utf-8"))
    assert trace["schema"] == "reviewer-contract-trace-v1"
    assert trace["harness"] == ".codex/skills/review-guidelines/scripts/run_contract_trace.py"
    assert {case["case_id"] for case in trace["cases"]} == {
        "complete_context_shape_valid",
        "candidate_scope_requires_context",
        "reviewer_read_only",
    }
    for case in trace["cases"]:
        assert case["executed"] is True
        assert case["provenance"]
        assert case["mutation_count"] == 0
        assert case["tree_change_count"] == 0


def test_scope_arbitration_is_requested_only_by_authorized_orchestrators() -> None:
    contract = tomllib.loads(
        (ROOT / ".codex/skills/finding-arbitration/references/finding_arbitration_contract.toml").read_text(encoding="utf-8")
    )
    assert contract["stages"]["implementation"]["owner"] == "parent-or-task-orchestrator"
    assert "review_orchestrator" not in contract["integrations"]
    assert "implementation_brake" not in contract["integrations"]
