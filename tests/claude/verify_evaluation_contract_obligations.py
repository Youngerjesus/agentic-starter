#!/usr/bin/env python3
from __future__ import annotations

import copy
import json
import sys
import tempfile
import textwrap
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".claude/skills/evaluation-contract-gate/scripts"))

from eval_contract_lib.preplan_review import _obligations
from eval_contract_lib.requirement import requirement_hash


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")


def sample_requirement(tmp: Path) -> Path:
    requirement_id = "999-obligation-authority"
    requirement_dir = tmp / "requirements" / requirement_id
    write(
        requirement_dir / "requirements.md",
        f"""
        ---
        requirement_id: {requirement_id}
        feature_name: Obligation Authority
        updated_at: "2026-08-04"
        readiness_status: Ready
        review_state_ref: review-state.yml
        ---

        # Obligation Authority

        ## User Story

        As a maintainer, I want review routes to cite accepted requirements.

        ## Problem / Intent / Outcome

        The routing projection must not invent source authority.

        ## Acceptance Criteria

        - **AC-001 — Source authority:** Every source reference resolves to an accepted AC or section.
          - Verification: invalid references fail deterministic validation.
        - AC-002: Evaluation-only trigger lists cannot create review obligations.
          - Verification: injected trigger references fail deterministic validation.

        ## Out of Scope / Avoid

        Do not infer semantic authority from substrings.

        ## Success Metrics

        Every accepted source reference resolves exactly.

        ## Failure Condition

        An invented source reference is accepted.

        ## Edge Cases

        AC identifiers with a valid identifier as a prefix.

        ## Constraints

        Use the parsed requirement model.

        ## Contract Preservation

        The accepted requirement remains semantic authority.
        """,
    )
    write(
        requirement_dir / "review-state.yml",
        f"""
        schema_version: requirement_review_state_v1
        requirement_id: {requirement_id}
        overall_status: SHIP
        reviews:
          stress:
            status: APPLIED
            artifact: none
          post_draft:
            status: SHIP
            artifact: none
        """,
    )
    return requirement_dir


def base_obligations(requirement_dir: Path) -> dict:
    return {
        "schema_version": "review-obligations-v1",
        "requirement_id": requirement_dir.name,
        "requirement_semantic_hash": requirement_hash(requirement_dir),
        "decisions": {
            "security": {
                "decision": "not_required",
                "source_refs": ["Acceptance Criteria#AC-001"],
                "rationale_evidence": "No accepted security obligation.",
                "registered_role": "none",
            },
            "performance": {
                "decision": "not_required",
                "source_refs": ["Problem / Intent / Outcome"],
                "rationale_evidence": "No accepted performance obligation.",
                "registered_role": "none",
            },
            "ux": {
                "decision": "not_required",
                "source_refs": ["User Story"],
                "rationale_evidence": "No accepted user-facing task flow.",
                "registered_role": "none",
            },
            "devex": {
                "decision": "not_required",
                "source_refs": ["AC-002", "Acceptance Criteria"],
                "rationale_evidence": "No accepted developer-facing surface.",
                "registered_role": "none",
            },
        },
    }


def write_obligations(requirement_dir: Path, value: dict) -> None:
    path = requirement_dir / "evaluation" / "review-obligations.yml"
    write(path, json.dumps(value, indent=2))


def test_source_refs_resolve_to_parsed_requirement_authority(tmp: Path) -> None:
    requirement_dir = sample_requirement(tmp)
    valid = base_obligations(requirement_dir)
    write_obligations(requirement_dir, valid)
    assert _obligations(requirement_dir)[1] == []

    invalid_refs = (
        "Acceptance Criteria#AC-999",
        "Acceptance Criteria#AC-001-extra",
        "Invented Requirement Section",
        "evaluation/review-triggers.yml#claude_invocation_boundary",
    )
    for invalid_ref in invalid_refs:
        invalid = copy.deepcopy(valid)
        invalid["decisions"]["security"]["source_refs"] = [invalid_ref]
        write_obligations(requirement_dir, invalid)
        try:
            _obligations(requirement_dir)
        except ValueError as exc:
            assert "REVIEW_OBLIGATIONS_INVALID_SOURCE_REF" in str(exc), (invalid_ref, exc)
        else:
            raise AssertionError(f"invented source reference was accepted: {invalid_ref}")


def test_hand_authored_trigger_fields_are_rejected(tmp: Path) -> None:
    requirement_dir = sample_requirement(tmp)
    valid = base_obligations(requirement_dir)
    injections = []
    top_level = copy.deepcopy(valid)
    top_level["triggers"] = ["claude_invocation_boundary"]
    injections.append(top_level)
    decision_level = copy.deepcopy(valid)
    decision_level["decisions"]["security"]["triggers"] = ["claude_invocation_boundary"]
    injections.append(decision_level)

    for injected in injections:
        write_obligations(requirement_dir, injected)
        try:
            _obligations(requirement_dir)
        except ValueError as exc:
            assert "REVIEW_OBLIGATIONS_MALFORMED" in str(exc), exc
        else:
            raise AssertionError("hand-authored evaluation trigger field was accepted")


def main() -> None:
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        test_source_refs_resolve_to_parsed_requirement_authority(tmp / "source-refs")
        test_hand_authored_trigger_fields_are_rejected(tmp / "trigger-injection")
    print("evaluation contract obligation authority tests passed")


if __name__ == "__main__":
    main()
