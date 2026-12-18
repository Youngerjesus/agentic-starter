"""state review operations."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, replace
from typing import Any, Iterable, Optional


from claude_agy_teamwork.state_domain import (
    FindingArbiterResult,
    FindingDecision,
    OperationState,
    RepairObligation,
    ReproductionCase,
    RoundState,
    RoundStateError,
    obligation_cases,
)

def record_claude_review(store, review: dict[str, Any]) -> RoundState:
    from claude_agy_teamwork.provider_runtime import validate_review_bundle_structure

    with store._lock():
        state = store._load_unlocked()

        try:
            validate_review_bundle_structure(
                review,
                candidate_digest=state.candidate_digest,
            )
        except ValueError as exc:
            raise RoundStateError(str(exc)) from exc

        if state.phase == "REVIEWED" and state.claude_review_ref:
            if store._read_bound_evidence(state.claude_review_ref) == review:
                return state
            if state.latest_basis is None or state.finding_decision_ref is not None:
                raise RoundStateError("completed Claude review cannot be replaced")
        if state.latest_basis is not None and state.active_operation is not None and state.active_operation.kind == 'CURRENT_CHECK':
            raise RoundStateError('current check outcome is unknown')
        if (state.phase != "FROZEN" and not (state.latest_basis and state.phase == 'REVIEWED')) or state.finish is None:
            raise RoundStateError("Claude review requires a finalized frozen candidate")

        name = f'claude-review-{uuid.uuid4().hex}.json' if (state.latest_basis or (store.round_dir / store.REVIEW_FILENAME).exists() and state.claude_review_ref is None) else store.REVIEW_FILENAME
        evidence = store._atomic_write_json(store.round_dir / name, review)
        disposition = review.get("disposition")

        if disposition == "NON_SUCCESS":
            operation = OperationState(
                kind="CLAUDE_REVIEW",
                status="FAILED",
                attempt_id=f"review-{uuid.uuid4().hex}",
                error=review.get("details") or review.get("reason") or "review ended with NON_SUCCESS",
            )
            return store._write_state(replace(
                state,
                phase="FROZEN",
                claude_review_ref=evidence,
                active_operation=operation,
                revision=state.revision + 1,
            ))

        # Completed review generation: PASS or FINDINGS
        completed = list(state.completed_review_digests)
        assert state.candidate_digest is not None
        if state.candidate_digest not in completed:
            completed.append(state.candidate_digest)
        return store._write_state(replace(
            state,
            phase="REVIEWED",
            claude_review_ref=evidence,
            completed_review_digests=tuple(completed),
            active_operation=None,
            revision=state.revision + 1,
        ))

def review_findings(store) -> tuple[dict[str, Any], ...]:
    """Return the digest-bound current findings for host-owned admission."""
    with store._lock():
        state = store._load_unlocked()
        if state.phase not in {"REVIEWED", "CLEAN", "REPAIR_REQUIRED"}:
            raise RoundStateError("review findings require a completed Claude review")
        review = store._read_bound_evidence(state.claude_review_ref)  # type: ignore[arg-type]
        return tuple(json.loads(json.dumps(item)) for item in review["findings"])

def record_finding_decision(store, *, decisions: Iterable[FindingDecision], arbiter_result: Optional[FindingArbiterResult]=None) -> RoundState:
    rows = tuple(decisions)
    for decision in rows:
        decision.validate()
    if len({row.finding_id for row in rows}) != len(rows):
        raise RoundStateError("finding decision contains a duplicate decision")
    with store._lock():
        state = store._load_unlocked()
        if state.latest_basis and state.active_operation is not None:
            raise RoundStateError('current operation outcome is unknown')
        if state.phase not in {"REVIEWED", "CLEAN", "REPAIR_REQUIRED"}:
            raise RoundStateError("finding decision requires a completed Claude review")
        if state.latest_basis and state.finding_decision_ref:
            prior = store._read_bound_evidence(state.finding_decision_ref)
            if prior['decisions'] == json.loads(json.dumps([asdict(x) for x in rows])):
                return state
            raise RoundStateError('completed finding decision cannot be replaced')
        review = store._read_bound_evidence(state.claude_review_ref)  # type: ignore[arg-type]
        new_or_reopened = {
            item.get("finding_id")
            for item in review["findings"]
            if isinstance(item, dict)
            and item.get("status", "NEW") in {"NEW", "REOPENED"}
        }
        if state.latest_basis is None and state.review_generation >= 3 and new_or_reopened:
            if arbiter_result is None:
                raise RoundStateError(
                    "generation 3+ new or reopened findings require a Finding Arbiter result"
                )
            arbiter_result.validate()
            if (
                arbiter_result.candidate_digest != state.candidate_digest
                or arbiter_result.review_generation != state.review_generation
            ):
                raise RoundStateError("Finding Arbiter result binding is stale")
            arbiter_by_id = {
                item.finding_id: item for item in arbiter_result.decisions
            }
            outer_by_id = {item.finding_id: item for item in rows}
            if set(arbiter_by_id) != new_or_reopened or any(
                arbiter_by_id[finding_id] != outer_by_id.get(finding_id)
                for finding_id in new_or_reopened
            ):
                raise RoundStateError(
                    "Finding Arbiter result must exactly cover new or reopened decisions"
                )
        elif arbiter_result is not None:
            raise RoundStateError(
                "Finding Arbiter result is allowed only for generation 3+ new or reopened findings"
            )
        current_ids = {
            item.get("finding_id") for item in review["findings"]
            if isinstance(item, dict) and isinstance(item.get("finding_id"), str)
        }
        required = current_ids | set(state.open_blocking_findings)
        for item in rows:
            if (
                item.disposition == "DUPLICATE"
                and (item.duplicate_of == item.finding_id or item.duplicate_of not in required)
            ):
                raise RoundStateError(
                    "DUPLICATE must target a known different finding"
                )
        supplied = {item.finding_id for item in rows}
        if supplied != required:
            if (required - supplied) & set(state.open_blocking_findings):
                raise RoundStateError("unresolved carried blocking findings require an explicit decision")
            raise RoundStateError("finding decisions must account for current review findings")
        open_blockers = tuple(
            item.finding_id for item in rows
            if item.blocking and item.disposition in {"UPHOLD", "CARRY"}
        )
        review_by_id = {item["finding_id"]: item for item in review["findings"]}
        carried_by_id = {
            item.finding_id: item for item in state.repair_obligations
        }
        if state.latest_basis:
            for finding_id, original in tuple(carried_by_id.items()):
                finding = review_by_id.get(finding_id)
                if not finding or not finding.get('cases'):
                    continue
                cases = {case.case_id: case for case in obligation_cases(original)}
                for value in finding['cases']:
                    case = ReproductionCase(**value)
                    if case.case_id in cases and cases[case.case_id] != case:
                        raise RoundStateError('reported case conflicts with its accepted closure criterion')
                    cases[case.case_id] = case
                carried_by_id[finding_id] = replace(original, cases=tuple(cases.values()))
        obligations: list[RepairObligation] = []
        for item in rows:
            if item.finding_id not in open_blockers:
                continue
            if item.disposition == "CARRY":
                try:
                    obligations.append(carried_by_id[item.finding_id])
                except KeyError as exc:
                    raise RoundStateError("CARRY requires an existing repair obligation") from exc
                continue
            finding = review_by_id[item.finding_id]
            if state.latest_basis:
                if item.finding_id in carried_by_id:
                    raise RoundStateError('retain existing groups with CARRY to preserve all cases')
                if not finding.get('cases'):
                    raise RoundStateError('new issue requires reproduction cases')
            obligations.append(RepairObligation(
                finding_id=item.finding_id,
                description=finding["description"],
                evidence_refs=tuple(finding["evidence_refs"]),
                rationale=item.rationale or "",
                closure_criterion=item.closure_criterion or "",
                cases=tuple(ReproductionCase(**case) for case in finding.get('cases', ())),
            ))
        if state.latest_basis is not None:
            by_id = {x.finding_id: x for x in obligations}
            for decision in rows:
                if decision.disposition == 'RESOLVED':
                    original = carried_by_id.get(decision.finding_id)
                    if original is None:
                        raise RoundStateError('closure requires an existing open cause group')
                    store._confirm_closure(state, review,
                        [case.case_id for case in obligation_cases(original)])
                elif decision.finding_id in carried_by_id and decision.disposition not in {'CARRY', 'UPHOLD', 'DUPLICATE'}:
                    raise RoundStateError('accepted open issues require retain, duplicate merge, or verified closure')
                if decision.disposition != 'DUPLICATE':
                    continue
                target = by_id.get(decision.duplicate_of)
                if target is None:
                    raise RoundStateError('duplicate merge target must remain open; chains/cycles are not allowed')
                source = carried_by_id.get(decision.finding_id)
                if source is None:
                    finding = review_by_id[decision.finding_id]
                    cases = tuple(ReproductionCase(**case) for case in finding.get('cases', ()))
                    if not cases:
                        raise RoundStateError('duplicate finding requires reproduction cases')
                else:
                    cases = obligation_cases(source)
                merged = {case.case_id: case for case in obligation_cases(target)}
                for case in cases:
                    if case.case_id in merged and merged[case.case_id] != case:
                        raise RoundStateError('duplicate case identity has conflicting content')
                    merged[case.case_id] = case
                by_id[target.finding_id] = replace(target, cases=tuple(merged.values()))
            obligations = [by_id[x.finding_id] for x in obligations]
            case_identity: dict[str, ReproductionCase] = {}
            for group in (*carried_by_id.values(), *obligations):
                for case in obligation_cases(group):
                    existing_case = case_identity.get(case.case_id)
                    if existing_case is not None and existing_case != case:
                        raise RoundStateError('case identity conflicts across cause groups')
                    case_identity[case.case_id] = case
            if not open_blockers:
                store._confirm_closure(state, review, (), final=True)
        phase = "REPAIR_REQUIRED" if open_blockers else "CLEAN"
        payload = {
            "authority": {"kind": "TASK_ORCHESTRATOR" if state.latest_basis else "ROOT", "source": "CURRENT_SESSION"},
            "arbiter_result": asdict(arbiter_result) if arbiter_result else None,
            "candidate_digest": state.candidate_digest,
            "review_generation": state.review_generation,
            "decisions": [asdict(item) for item in rows], "phase": phase,
        }
        if state.latest_basis is not None:
            payload['repair_obligations'] = [asdict(x) for x in obligations]
        payload = json.loads(json.dumps(payload, sort_keys=True))
        if state.finding_decision_ref is not None:
            existing = store._read_bound_evidence(state.finding_decision_ref)
            if existing == payload:
                return state
            raise RoundStateError("completed finding decision cannot be replaced")
        evidence = store._atomic_write_json(store.round_dir / store.DECISION_FILENAME, payload)
        return store._write_state(replace(
            state, phase=phase, finding_decision_ref=evidence,
            open_blocking_findings=open_blockers,
            repair_obligations=tuple(obligations),
            revision=state.revision + 1,
        ))
