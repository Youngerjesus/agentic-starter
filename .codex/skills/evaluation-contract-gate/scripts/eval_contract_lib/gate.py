from __future__ import annotations

from pathlib import Path

from .contract import requirement_contract_readiness as requirement_and_skip_gate
from .model import GateResult
from .preplan_review import status


def classify_legacy_entry(requirement_dir: Path, *, attempting_plan: bool = True) -> dict[str, object]:
    if not attempting_plan:
        return {
            "classification": "dormant_closed_no_migration",
            "action": "none",
            "attempting_plan": False,
        }
    base = requirement_and_skip_gate(requirement_dir)
    skip_path = requirement_dir / "evaluation" / "skip-approval.json"
    if base.payload.get("evaluation_contract_status") == "SKIPPED_BY_HUMAN":
        return {"classification": "fresh_skip", "action": "none"}
    if skip_path.exists() or skip_path.is_symlink():
        return {
            "classification": "stale_skip_rejected",
            "action": "remove or renew the exact human skip, or proceed through canonical contract finalization",
        }
    if base.failure_codes == ["CONTRACT_REVIEW_REQUIRED"]:
        return {"classification": "review_in_place", "action": "prepare-contract-review"}
    return {
        "classification": "regenerate_contract",
        "action": "init-contract then prepare-contract-review",
    }


def contract_ship_status(requirement_dir: Path) -> GateResult:
    base = requirement_and_skip_gate(requirement_dir)
    legacy = classify_legacy_entry(requirement_dir, attempting_plan=True)
    if base.payload.get("evaluation_contract_status") == "SKIPPED_BY_HUMAN":
        authoritative = status(requirement_dir)
        return GateResult(base.ok, base.failure_codes, base.details, {
            **base.payload, "freshness_snapshot": authoritative.get("freshness_snapshot", {}),
            "legacy_rehydration": legacy,
        })
    review = status(requirement_dir)
    if base.ok or (base.failure_codes == ["CONTRACT_REVIEW_REQUIRED"] and review.get("ok") is True
                   and review.get("phase") == "CONTRACT_SHIP"):
        return GateResult(True, [], [], {"requirement_id": base.payload.get("requirement_id"),
            "evaluation_contract_status": "CONTRACT_SHIP",
            "review_state_digest": review.get("state_digest"),
            "freshness_snapshot": review.get("freshness_snapshot", {})})
    if base.failure_codes == ["CONTRACT_REVIEW_REQUIRED"] and review.get("failure_codes"):
        return GateResult(False, list(review["failure_codes"]), [], {"requirement_id": base.payload.get("requirement_id"),
            "evaluation_contract_status": base.payload.get("evaluation_contract_status", "BLOCKED"),
            "contract_review_status": review.get("status", "BLOCKED"),
            "next_action": review.get("next_action", "repair evaluation contract review state"),
            "legacy_rehydration": legacy})
    return GateResult(base.ok, base.failure_codes, base.details, {
        **base.payload,
        "legacy_rehydration": legacy,
        "next_action": legacy["action"] if not base.ok else base.payload.get("next_action"),
    })


plan_entry = contract_ship_status
