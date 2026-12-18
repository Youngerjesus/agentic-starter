#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import textwrap


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".claude/skills/evaluation-contract-gate/scripts"))

from eval_contract_lib.contract import init_contract
from eval_contract_lib.gate import contract_ship_status
from eval_contract_lib.contract import render_contract
from eval_contract_lib.model import CORE_LENSES, DOMAIN_LENSES
from eval_contract_lib.runner import apply_result, validate_review_result


def write(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(value).lstrip(), encoding="utf-8")


def sample_requirement(root: Path) -> Path:
    requirement_id = "999-evaluation-separation"
    requirement_dir = root / "requirements" / requirement_id
    write(
        requirement_dir / "requirements.md",
        f"""
        ---
        requirement_id: {requirement_id}
        feature_name: Evaluation Separation
        updated_at: "2026-08-04"
        readiness_status: Ready
        review_state_ref: review-state.yml
        ---

        # Evaluation Separation

        ## User Story

        As a maintainer, I want independent lifecycle gates.

        ## Problem / Intent / Outcome

        Pre-Plan approval and post-implementation evaluation stay separate.

        ## Acceptance Criteria

        - AC-001: Plan entry requires its own semantic review state.
          - Verification: call the canonical Plan-entry API with only post-implementation PASS evidence.

        ## Out of Scope / Avoid

        Do not infer one lifecycle state from another.

        ## Success Metrics

        Substitution attempts fail closed.

        ## Failure Condition

        A downstream PASS makes an unreviewed contract Plan-ready.

        ## Edge Cases

        The downstream evidence is otherwise fresh and passing.

        ## Constraints

        Use the canonical validators.

        ## Contract Preservation

        Preserve separate pre-Plan and post-implementation authorities.
        """,
    )
    write(
        requirement_dir / "review-state.yml",
        f"""
        schema_version: requirement_review_state_v1
        requirement_id: {requirement_id}
        overall_status: SHIP
        reviews:
          post_draft:
            status: SHIP
        """,
    )
    return requirement_dir


def test_post_implementation_pass_cannot_substitute_for_preplan_contract_ship() -> None:
    with tempfile.TemporaryDirectory() as directory:
        requirement_dir = sample_requirement(Path(directory))
        generated = init_contract(requirement_dir, mark_ready=True)
        assert generated["contract_validation_status"] == "CONTRACT_VALID"
        write(
            requirement_dir / "evaluation" / "runs" / "001" / "result.md",
            "# Result\n\n```json\n"
            + json.dumps(
                {
                    "verdict": "PASS",
                    "findings": [],
                    "metric_results": {
                        metric: {"status": "PASS"}
                        for metric in (
                            "CONTRACT",
                            "EVIDENCE",
                            "BEHAVIOR",
                            "REGRESSION",
                            "QUALITY",
                            "ANTI_GAMING",
                        )
                    },
                    "subagents_used": [],
                },
                indent=2,
            )
            + "\n```\n",
        )
        post_implementation = apply_result(requirement_dir, 1)
        assert post_implementation["latest_verdict"] == "BLOCKED"
        assert post_implementation["closeout_allowed"] is False
        assert "MISSING_EVALUATION_SUMMARY" in post_implementation["failure_codes"]
        assert "MISSING_IMPLEMENTATION_BRAKE_EVIDENCE" in post_implementation["failure_codes"]

        result = contract_ship_status(requirement_dir)
        assert not result.ok
        assert result.failure_codes == ["CONTRACT_REVIEW_REQUIRED"]
        assert result.payload["evaluation_contract_status"] == "CONTRACT_VALID"


def test_anti_gaming_is_a_mandatory_core_lens() -> None:
    assert "ANTI_GAMING" in CORE_LENSES
    assert "ANTI_GAMING" not in DOMAIN_LENSES
    five = ("CONTRACT", "EVIDENCE", "BEHAVIOR", "REGRESSION", "QUALITY")
    payload = {"verdict": "PASS", "findings": [], "subagents_used": []}
    payload["metric_results"] = {metric: {"status": "PASS"} for metric in five}
    assert validate_review_result(payload) == ["MISSING_METRIC"]
    payload["metric_results"]["ANTI_GAMING"] = {"status": "PASS"}
    assert validate_review_result(payload) == []
    with tempfile.TemporaryDirectory() as directory:
        rendered = render_contract(sample_requirement(Path(directory)))
        assert '"metric_type": "ANTI_GAMING"' in rendered


def main() -> None:
    test_post_implementation_pass_cannot_substitute_for_preplan_contract_ship()
    test_anti_gaming_is_a_mandatory_core_lens()
    print("evaluation gate separation verification passed")


if __name__ == "__main__":
    main()
