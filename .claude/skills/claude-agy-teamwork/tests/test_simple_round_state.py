from __future__ import annotations

import json
from dataclasses import replace
import hashlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests.review_fixtures import claude_findings, claude_pass
from claude_agy_teamwork.round_state import (
    AuditFinding,
    FinishResult,
    OperationState,
    FindingArbiterResult,
    FindingDecision,
    RepairObligation,
    RoundStateError,
    RoundStateStore,
)


DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
DIGEST_C = "c" * 64
SRC_SCOPE_DIGEST = hashlib.sha256(
    json.dumps(["src"], separators=(",", ":")).encode("utf-8")
).hexdigest()
GOAL_DIGEST = hashlib.sha256(b"Test goal").hexdigest()


def _write_task_json(
    task_dir: Path,
    *,
    task_id: str = "task-1",
    scopes: tuple[str, ...] = ("src",),
    canonical_workspace_path: str = "/workspace",
    workspace_identity: str = "task://task-1/workspace",
) -> Path:
    config = {
        "schema_version": "claude-agy-task-v2",
        "task_id": task_id,
        "goal": "Test goal",
        "scopes": list(scopes),
        "canonical_workspace_path": canonical_workspace_path,
        "workspace_identity": workspace_identity,
        "workspace_status": "READY",
        "initial_workspace_digest": "0" * 64,
        "conversation_id": "agy-1",
    }
    path = task_dir / "task.json"
    path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    return path



def _finish() -> FinishResult:
    return FinishResult(
        work_summary="Implemented and internally reviewed the requested change.",
        tests_run=("pytest -q",),
        repair_evidence=("tests passed",),
        internal_review_completed=True,
        unresolved_blockers=(),
    )


def test_finish_preserves_empty_duplicate_and_long_report_information(tmp_path):
    finish = FinishResult("", ("", "x" * 1025), ("same", "same"), False,
                          ("blocker", "blocker"), extra_fields={"task_id": "untrusted"})
    finish.validate()
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate", conversation_id="agy-1")
    state = store.record_finish(finish)
    assert state.phase == "FROZEN"
    assert store.load().finish == finish
    assert not state.finish.internal_review_completed
    assert state.finish.unresolved_blockers == ("blocker", "blocker")
    with pytest.raises(RoundStateError, match="strings"):
        FinishResult("", (1,), (), True, ()).validate()


def _finding(finding_id: str, status: str = "NEW") -> dict:
    return {
        "finding_id": finding_id,
        "status": status,
        "severity": "major",
        "description": f"Actionable defect {finding_id}",
        "evidence_refs": [f"tests::{finding_id}"],
    }


def _uphold(finding_id: str) -> FindingDecision:
    return FindingDecision(
        finding_id,
        "UPHOLD",
        True,
        rationale="The current candidate violates the accepted requirement.",
        closure_criterion=f"Focused reproduction for {finding_id} passes.",
    )


def _obligation(finding_id: str) -> RepairObligation:
    return RepairObligation(
        finding_id,
        f"Actionable defect {finding_id}",
        (f"tests::{finding_id}",),
        "Previously admitted requirement violation.",
        f"Focused reproduction for {finding_id} passes.",
    )


def test_round_state_is_the_only_progression_authority(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    state = store.create(
        conversation_id="agy-conversation-1",
        scope_digest="d" * 64,
        predecessor_digest=None,
    )
    assert state.phase == "PRODUCING"

    (store.round_dir / "claude-review.json").write_text(
        json.dumps({"disposition": "PASS"}), encoding="utf-8"
    )
    assert store.load().phase == "PRODUCING"

    frozen = store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    assert frozen.phase == "FROZEN"
    assert frozen.candidate_digest == DIGEST_A


def test_minimal_round_transitions_preserve_carried_blockers(tmp_path):
    store = RoundStateStore(tmp_path / "round-2", round_number=2)
    store.create(
        conversation_id="agy-conversation-1",
        scope_digest="d" * 64,
        predecessor_digest=DIGEST_A,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(_obligation("F-001"),),
        completed_review_digests=(DIGEST_A,),
    )
    store.freeze(candidate_digest=DIGEST_B, candidate_path="candidate")
    store.record_finish(_finish())
    reviewed = store.record_claude_review(claude_pass())
    assert reviewed.phase == "REVIEWED"
    assert reviewed.review_generation == 2

    with pytest.raises(RoundStateError, match="unresolved carried blocking"):
        store.record_finding_decision(
            decisions=(),
        )

    clean = store.record_finding_decision(
        decisions=(
            FindingDecision(
                finding_id="F-001",
                disposition="RESOLVED",
                blocking=False,
                evidence_refs=("repair evidence",),
            ),
        ),
    )
    assert clean.phase == "CLEAN"
    assert clean.open_blocking_findings == ()


def test_finalize_only_preserves_candidate_conversation_and_generation(tmp_path):
    store = RoundStateStore(tmp_path / "round-3", round_number=3)
    store.create(
        conversation_id="agy-conversation-1",
        scope_digest="d" * 64,
        predecessor_digest=DIGEST_A,
        completed_review_digests=(DIGEST_A,),
    )
    store.freeze(candidate_digest=DIGEST_B, candidate_path="candidate")

    pending = store.begin_finalize_only(
        conversation_id="agy-conversation-1",
        candidate_digest=DIGEST_B,
        attempt_id="finalize-1",
    )
    assert pending.phase == "FROZEN"
    assert pending.review_generation == 1
    assert pending.active_operation.kind == "FINALIZE_ONLY"

    with pytest.raises(RoundStateError, match="frozen candidate"):
        store.complete_finalize_only(
            conversation_id="agy-conversation-1",
            candidate_digest=DIGEST_C,
            finish=_finish(),
            attempt_id="finalize-1",
        )

    complete = store.complete_finalize_only(
        conversation_id="agy-conversation-1",
        candidate_digest=DIGEST_B,
        finish=_finish(),
        attempt_id="finalize-1",
    )
    assert complete.phase == "FROZEN"
    assert complete.candidate_digest == DIGEST_B
    assert complete.review_generation == 1
    assert complete.active_operation is None


def test_production_reframe_is_bound_append_only_and_idempotent(tmp_path):
    store = RoundStateStore(tmp_path / "round-17", round_number=17)
    original = store.create(
        conversation_id="agy-sticky",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=DIGEST_A,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(_obligation("F-001"),),
        completed_review_digests=(DIGEST_A,),
    )
    outcomes = {
        "F-001": "Independent external smoke must pass or the candidate is NON_SUCCESS."
    }

    reframed = store.record_production_reframe(
        task_id="task-1",
        goal_digest=GOAL_DIGEST,
        live_workspace_digest=DIGEST_A,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        directive="Use direct reviewer execution before indirect evidence.",
        finding_outcomes=outcomes,
        abandoned_execution_receipts=(),
    )

    assert reframed.phase == "PRODUCING"
    assert reframed.round_number == original.round_number
    assert reframed.conversation_id == original.conversation_id
    assert reframed.predecessor_digest == original.predecessor_digest
    assert reframed.completed_review_digests == original.completed_review_digests
    assert reframed.open_blocking_findings == original.open_blocking_findings
    assert reframed.repair_obligations == original.repair_obligations
    assert reframed.candidate_digest is None
    assert reframed.review_generation == original.review_generation
    assert reframed.revision == original.revision + 1
    assert reframed.production_reframe_ref is not None

    evidence = store.read_production_reframe(
        task_id="task-1",
        goal_digest=GOAL_DIGEST,
        live_workspace_digest=DIGEST_A,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
    )
    assert evidence["task_id"] == "task-1"
    assert evidence["goal_digest"] == GOAL_DIGEST
    assert evidence["round_number"] == 17
    assert evidence["round_revision"] == original.revision
    assert evidence["scope_digest"] == SRC_SCOPE_DIGEST
    assert evidence["predecessor_digest"] == DIGEST_A
    assert evidence["conversation_id"] == "agy-sticky"
    assert evidence["directive"] == "Use direct reviewer execution before indirect evidence."
    assert evidence["finding_outcomes"] == outcomes
    assert len(evidence["repair_obligations_digest"]) == 64
    assert evidence["review_history_digest"] == hashlib.sha256(
        json.dumps([DIGEST_A], separators=(",", ":")).encode("utf-8")
    ).hexdigest()

    replay = store.record_production_reframe(
        task_id="task-1",
        goal_digest=GOAL_DIGEST,
        live_workspace_digest=DIGEST_A,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        directive="Use direct reviewer execution before indirect evidence.",
        finding_outcomes=outcomes,
        abandoned_execution_receipts=(),
    )
    assert replay == reframed

    with pytest.raises(RoundStateError, match="cannot be replaced"):
        store.record_production_reframe(
            task_id="task-1",
            goal_digest=GOAL_DIGEST,
            live_workspace_digest=DIGEST_A,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            directive="A changed directive.",
            finding_outcomes=outcomes,
            abandoned_execution_receipts=(),
        )
    with pytest.raises(RoundStateError, match="live workspace digest"):
        store.read_production_reframe(
            task_id="task-1",
            goal_digest=GOAL_DIGEST,
            live_workspace_digest=DIGEST_B,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
        )


def test_initial_production_reframe_preserves_empty_lineage_and_reads_for_producer(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    original = store.create(conversation_id="agy-sticky", scope_digest=SRC_SCOPE_DIGEST,
                            predecessor_digest=None)
    kwargs = dict(task_id="task-1", goal_digest=GOAL_DIGEST,
                  live_workspace_digest=DIGEST_A, canonical_workspace_path="/workspace",
                  workspace_identity="task://task-1/workspace",
                  directive="Complete the internal stage and report external obligations.",
                  finding_outcomes={}, abandoned_execution_receipts=())
    reframed = store.record_production_reframe(**kwargs)
    assert reframed.round_number == original.round_number == 1
    assert reframed.conversation_id == original.conversation_id
    assert reframed.predecessor_digest is None
    assert reframed.open_blocking_findings == original.open_blocking_findings == ()
    assert reframed.repair_obligations == original.repair_obligations == ()
    assert reframed.completed_review_digests == original.completed_review_digests == ()
    assert store.record_production_reframe(**kwargs) == reframed
    assert store.read_production_reframe_for_producer(
        task_id="task-1", goal_digest=GOAL_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace")["finding_outcomes"] == {}


def test_initial_production_reframe_rejects_carried_history(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-sticky", scope_digest=SRC_SCOPE_DIGEST,
                 predecessor_digest=None, carried_blocking_findings=("F-001",),
                 carried_repair_obligations=(_obligation("F-001"),))
    with pytest.raises(RoundStateError, match="initial round lineage"):
        store.record_production_reframe(
            task_id="task-1", goal_digest=GOAL_DIGEST,
            live_workspace_digest=DIGEST_A, canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            directive="Complete internal stage.", finding_outcomes={"F-001": "Pass"},
            abandoned_execution_receipts=())


def test_production_reframe_rejects_active_round_operation(tmp_path):
    store = RoundStateStore(tmp_path / "round-2", round_number=2)
    store.create(
        conversation_id="agy-sticky",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=DIGEST_A,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(_obligation("F-001"),),
        completed_review_digests=(DIGEST_A,),
    )
    store._write_state(replace(store.load(), active_operation=OperationState("WORK", "RUNNING", "active")))

    with pytest.raises(RoundStateError, match="active operation"):
        store.record_production_reframe(
            task_id="task-1",
            goal_digest=GOAL_DIGEST,
            live_workspace_digest=DIGEST_A,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            directive="Use direct evidence.",
            finding_outcomes={"F-001": "The externally observed outcome must pass."},
            abandoned_execution_receipts=(),
        )


def test_producer_reframe_read_allows_digest_progress_but_rejects_lineage_drift(
    tmp_path,
):
    store = RoundStateStore(tmp_path / "round-4", round_number=4)
    store.create(
        conversation_id="agy-sticky",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=DIGEST_A,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(_obligation("F-001"),),
        completed_review_digests=(DIGEST_A,),
    )
    recorded = store.record_production_reframe(
        task_id="task-1",
        goal_digest=GOAL_DIGEST,
        live_workspace_digest=DIGEST_A,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        directive="Use direct evidence.",
        finding_outcomes={"F-001": "Direct evidence must pass."},
        abandoned_execution_receipts=(),
    )
    evidence_path = store.round_dir / recorded.production_reframe_ref.path
    state_bytes = store.state_path.read_bytes()
    evidence_bytes = evidence_path.read_bytes()

    producer = store.read_production_reframe_for_producer(
        task_id="task-1",
        goal_digest=GOAL_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
    )
    assert producer["live_workspace_digest"] == DIGEST_A

    for call in (
        {
            "goal_digest": hashlib.sha256(b"changed goal").hexdigest(),
            "canonical_workspace_path": "/workspace",
            "workspace_identity": "task://task-1/workspace",
        },
        {
            "goal_digest": GOAL_DIGEST,
            "canonical_workspace_path": "/replacement",
            "workspace_identity": "task://task-1/workspace",
        },
        {
            "goal_digest": GOAL_DIGEST,
            "canonical_workspace_path": "/workspace",
            "workspace_identity": "task://task-1/replacement",
        },
    ):
        with pytest.raises(RoundStateError, match="binding mismatch"):
            store.read_production_reframe_for_producer(
                task_id="task-1", **call
            )

    state_json = json.loads(state_bytes)
    state_json["candidate_digest"] = DIGEST_B
    store.state_path.write_text(json.dumps(state_json), encoding="utf-8")
    with pytest.raises(RoundStateError, match="unpublished PRODUCING"):
        store.read_production_reframe_for_producer(
            task_id="task-1",
            goal_digest=GOAL_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
        )

    store.state_path.write_bytes(state_bytes)
    state_json = json.loads(state_bytes)
    state_json["completed_review_digests"].append(DIGEST_B)
    store.state_path.write_text(json.dumps(state_json), encoding="utf-8")
    with pytest.raises(RoundStateError, match="review history digest"):
        store.read_production_reframe_for_producer(
            task_id="task-1",
            goal_digest=GOAL_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
        )

    store.state_path.write_bytes(state_bytes)
    evidence_path.write_bytes(evidence_bytes + b" ")
    with pytest.raises(RoundStateError, match="evidence digest mismatch"):
        store.read_production_reframe_for_producer(
            task_id="task-1",
            goal_digest=GOAL_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
        )


def test_legacy_reframe_missing_both_strengthened_digests_resumes_without_rewrite(
    tmp_path,
):
    store = RoundStateStore(tmp_path / "round-17", round_number=17)
    recorded = store.create(
        conversation_id="agy-sticky",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=DIGEST_A,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(_obligation("F-001"),),
        completed_review_digests=(DIGEST_A,),
    )
    recorded = store.record_production_reframe(
        task_id="task-1",
        goal_digest=GOAL_DIGEST,
        live_workspace_digest=DIGEST_A,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        directive="Use direct evidence.",
        finding_outcomes={"F-001": "Direct evidence must pass."},
        abandoned_execution_receipts=(),
    )
    evidence_path = store.round_dir / recorded.production_reframe_ref.path
    legacy = json.loads(evidence_path.read_text(encoding="utf-8"))
    legacy.pop("goal_digest")
    legacy.pop("review_history_digest")
    legacy_bytes = json.dumps(
        legacy, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    evidence_path.write_bytes(legacy_bytes)
    state = json.loads(store.state_path.read_text(encoding="utf-8"))
    state["production_reframe_ref"]["digest"] = hashlib.sha256(
        legacy_bytes
    ).hexdigest()
    store.state_path.write_text(json.dumps(state), encoding="utf-8")
    state_before = store.state_path.read_bytes()

    read = store.read_production_reframe_for_producer(
        task_id="task-1",
        goal_digest=GOAL_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
    )
    assert read["directive"] == "Use direct evidence."
    assert "goal_digest" not in read
    assert "review_history_digest" not in read
    assert evidence_path.read_bytes() == legacy_bytes
    assert store.state_path.read_bytes() == state_before

    partial = dict(legacy)
    partial["goal_digest"] = GOAL_DIGEST
    partial_bytes = json.dumps(
        partial, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    evidence_path.write_bytes(partial_bytes)
    state["production_reframe_ref"]["digest"] = hashlib.sha256(
        partial_bytes
    ).hexdigest()
    store.state_path.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(RoundStateError, match="strengthened digest fields"):
        store.read_production_reframe_for_producer(
            task_id="task-1",
            goal_digest=GOAL_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
        )


def test_current_live_round17_legacy_reframe_read_is_non_mutating():
    repo_root = Path(__file__).resolve().parents[4]
    task_root = repo_root / ".claude-agy-teamwork" / "improve-review-orchestrator"
    state_path = task_root / "rounds" / "round-17" / "round-state.json"
    evidence_path = task_root / "rounds" / "round-17" / "production-reframe.json"
    config_path = task_root / "task.json"
    if not (state_path.is_file() and evidence_path.is_file() and config_path.is_file()):
        pytest.skip("live round17 compatibility evidence is unavailable")
    state = json.loads(state_path.read_text(encoding="utf-8"))
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    if state.get("phase") != "PRODUCING" or {
        "goal_digest", "review_history_digest"
    } & set(evidence):
        pytest.skip("live round17 is no longer the legacy PRODUCING fixture")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    state_before = state_path.read_bytes()
    evidence_before = evidence_path.read_bytes()

    read = RoundStateStore(
        state_path.parent, round_number=17
    ).read_production_reframe_for_producer(
        task_id=config["task_id"],
        goal_digest=hashlib.sha256(config["goal"].encode("utf-8")).hexdigest(),
        canonical_workspace_path=config["canonical_workspace_path"],
        workspace_identity=config["workspace_identity"],
    )

    assert read["directive"] == evidence["directive"]
    assert state_path.read_bytes() == state_before
    assert evidence_path.read_bytes() == evidence_before


def test_finalize_only_rejects_finish_from_a_stale_attempt(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1", scope_digest="d" * 64, predecessor_digest=None
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.begin_finalize_only(
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        attempt_id="current-attempt",
    )

    with pytest.raises(RoundStateError, match="frozen candidate"):
        store.complete_finalize_only(
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            finish=_finish(),
            attempt_id="stale-attempt",
        )


def test_failed_finalize_only_can_retry_same_frozen_candidate(tmp_path):
    store = RoundStateStore(tmp_path / "round-3", round_number=3)
    store.create(
        conversation_id="agy-conversation-1",
        scope_digest="d" * 64,
        predecessor_digest=DIGEST_A,
    )
    store.freeze(
        conversation_id="agy-conversation-1",
        candidate_digest=DIGEST_B,
        candidate_path="candidate",
    )
    store.begin_finalize_only(
        conversation_id="agy-conversation-1",
        candidate_digest=DIGEST_B,
        attempt_id="finalize-1",
    )
    failed = store.fail_finalize_only(attempt_id="finalize-1", error="transport failed")
    assert failed.active_operation.status == "FAILED"

    retried = store.begin_finalize_only(
        conversation_id="agy-conversation-1",
        candidate_digest=DIGEST_B,
        attempt_id="finalize-2",
    )
    assert retried.active_operation.attempt_id == "finalize-2"
    assert retried.candidate_digest == DIGEST_B


def test_producing_state_can_exist_before_initial_conversation_is_known(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    producing = store.create(
        conversation_id=None,
        scope_digest="d" * 64,
        predecessor_digest=None,
    )
    assert producing.phase == "PRODUCING"
    assert producing.conversation_id is None

    frozen = store.freeze(
        conversation_id="agy-conversation-1",
        candidate_digest=DIGEST_A,
        candidate_path="candidate",
    )
    assert frozen.conversation_id == "agy-conversation-1"


def test_review_generation_counts_unique_completed_digests_not_rounds(tmp_path):
    completed: tuple[str, ...] = ()
    for round_number, digest in enumerate((DIGEST_A, DIGEST_B, DIGEST_A), start=1):
        store = RoundStateStore(tmp_path / f"round-{round_number}", round_number=round_number)
        store.create(
            conversation_id="agy-conversation-1",
            scope_digest="d" * 64,
            predecessor_digest=None if round_number == 1 else DIGEST_A,
            completed_review_digests=completed,
        )
        store.freeze(candidate_digest=digest, candidate_path="candidate")
        store.record_finish(_finish())
        reviewed = store.record_claude_review(claude_pass())
        completed = reviewed.completed_review_digests

    assert completed == (DIGEST_A, DIGEST_B)


def test_generation_three_requires_arbiter_only_for_new_or_reopened_findings(tmp_path):
    store = RoundStateStore(tmp_path / "round-4", round_number=4)
    store.create(
        conversation_id="agy-conversation-1",
        scope_digest="d" * 64,
        predecessor_digest=DIGEST_B,
        carried_blocking_findings=("F-OLD",),
        carried_repair_obligations=(_obligation("F-OLD"),),
        completed_review_digests=(DIGEST_A, DIGEST_B),
    )
    store.freeze(candidate_digest=DIGEST_C, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_findings(_finding("F-NEW")))

    decisions = (
        FindingDecision("F-OLD", "CARRY", True),
        _uphold("F-NEW"),
    )
    with pytest.raises(RoundStateError, match="Finding Arbiter"):
        store.record_finding_decision(decisions=decisions)

    repaired = store.record_finding_decision(
        decisions=decisions,
        arbiter_result=FindingArbiterResult(
            "arbiter-task-1", DIGEST_C, 3, (_uphold("F-NEW"),)
        ),
    )
    assert repaired.phase == "REPAIR_REQUIRED"
    assert repaired.open_blocking_findings == ("F-OLD", "F-NEW")


def test_conflicting_terminal_decision_replay_is_rejected(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest="d" * 64, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_findings(_finding("F-1")))
    first = store.record_finding_decision(
        decisions=(_uphold("F-1"),),
    )
    identical = store.record_finding_decision(
        decisions=(_uphold("F-1"),),
    )
    assert identical == first

    with pytest.raises(RoundStateError, match="cannot be replaced"):
        store.record_finding_decision(
            decisions=(FindingDecision("F-1", "REJECT", False),),
        )


def test_crash_after_review_evidence_before_state_can_resume_without_generation_duplication(tmp_path, monkeypatch):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest="d" * 64, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    original = store._write_state
    monkeypatch.setattr(store, "_write_state", lambda _state: (_ for _ in ()).throw(OSError("crash")))
    with pytest.raises(OSError, match="crash"):
        store.record_claude_review(claude_pass())
    monkeypatch.setattr(store, "_write_state", original)

    assert store.load().phase == "FROZEN"
    resumed = store.record_claude_review(claude_pass())
    assert resumed.review_generation == 1


def test_review_and_decision_reject_duplicate_finding_ids(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest="d" * 64, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    with pytest.raises(RoundStateError, match="duplicate finding"):
        store.record_claude_review(claude_findings(_finding("F-1"), _finding("F-1")))

    store.record_claude_review(claude_findings(_finding("F-1")))
    with pytest.raises(RoundStateError, match="duplicate decision"):
        store.record_finding_decision(
            decisions=(
                _uphold("F-1"),
                _uphold("F-1"),
            ),
        )


def test_duplicate_disposition_must_target_another_known_finding(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest="d" * 64, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_findings(_finding("F-1")))
    with pytest.raises(RoundStateError, match="known different finding"):
        store.record_finding_decision(
            decisions=(FindingDecision("F-1", "DUPLICATE", False, duplicate_of="F-1"),),
        )


def test_concurrent_identical_decisions_converge_to_one_state(tmp_path):
    round_dir = tmp_path / "round-1"
    store = RoundStateStore(round_dir, round_number=1)
    store.create(conversation_id="agy-1", scope_digest="d" * 64, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_findings(_finding("F-1")))

    def decide():
        return RoundStateStore(round_dir, round_number=1).record_finding_decision(
            decisions=(_uphold("F-1"),),
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        states = list(executor.map(lambda _value: decide(), range(2)))
    assert states[0] == states[1]
    assert states[0].revision == store.load().revision


def test_generation_three_rejects_stale_or_mismatched_arbiter_result(tmp_path):
    store = RoundStateStore(tmp_path / "round-3", round_number=3)
    store.create(
        conversation_id="agy-1",
        scope_digest="d" * 64,
        predecessor_digest=DIGEST_B,
        completed_review_digests=(DIGEST_A, DIGEST_B),
    )
    store.freeze(candidate_digest=DIGEST_C, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_findings(_finding("F-NEW")))
    with pytest.raises(RoundStateError, match="binding is stale"):
        store.record_finding_decision(
            decisions=(_uphold("F-NEW"),),
            arbiter_result=FindingArbiterResult(
                "arbiter-1", DIGEST_B, 3, (_uphold("F-NEW"),)
            ),
        )
    with pytest.raises(RoundStateError, match="exactly cover"):
        store.record_finding_decision(
            decisions=(_uphold("F-NEW"),),
            arbiter_result=FindingArbiterResult(
                "arbiter-1", DIGEST_C, 3,
                (FindingDecision("F-NEW", "REJECT", False),),
            ),
        )


def _audit_finding(finding_id: str) -> dict:
    return {
        "finding_id": finding_id,
        "description": f"Audit finding description {finding_id}",
        "violated_obligation": f"Acceptance obligation violated for {finding_id}",
        "evidence_refs": [f"tests::audit::{finding_id}"],
    }


def _write_test_closure_receipt(
    evidence_dir: Path,
    unit_id: str = "audit-exec-1",
    quiescent: bool = True,
    corrupt_json: bool = False,
    invalid_schema: bool = False,
) -> Path:
    unit_dir = evidence_dir / "execution-unit"
    unit_dir.mkdir(parents=True, exist_ok=True)
    receipt_file = unit_dir / "execution-unit-closure.json"
    if corrupt_json:
        receipt_file.write_text("{corrupt-json", encoding="utf-8")
        return receipt_file
    if invalid_schema:
        receipt_file.write_text(json.dumps({"invalid": True}), encoding="utf-8")
        return receipt_file
    receipt_data = {
        "schema_version": "agy-execution-unit-closure-v1",
        "unit_id": unit_id,
        "quarantine_path": "/tmp/quarantine",
        "direct_identity": {"pid": 12345, "os_start_identity": "proc-tok"},
        "observed_owned_identities": [{"pid": 12345, "os_start_identity": "proc-tok"}],
        "observed_owned_count": 1,
        "signal_stages": [],
        "observer_errors": [],
        "unresolved_identities": [],
        "consecutive_empty_evidence": [
            {"ordinal": 1, "observed_at": 1.0, "live_owned_count": 0},
            {"ordinal": 2, "observed_at": 1.30, "live_owned_count": 0},
        ] if quiescent else [],
        "quiescent": quiescent,
        "backend": "test-observer",
        "backend_version": "posix-process-observer-v1",
        "registry_path": "/tmp/registry.json",
    }
    receipt_file.write_text(json.dumps(receipt_data), encoding="utf-8")
    return receipt_file


def _valid_provenance(tmp_path: Path, name: str = "audit-evidence", execution_id: str = "audit-exec-1") -> dict[str, Any]:
    from claude_agy_teamwork.security import capture_candidate_identity
    evidence_dir = tmp_path / name
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "output.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(evidence_dir, unit_id=execution_id, quiescent=True)
    digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest
    return {
        "runner": "claude-audit",
        "mode": "read-only",
        "execution_id": execution_id,
        "evidence_path": str(evidence_dir),
        "evidence_digest": digest,
    }


def test_audit_requires_completed_clean_round(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest="d" * 64,
        predecessor_digest=None,
    )
    with pytest.raises(RoundStateError, match="CLEAN"):
        store.record_audit(
            task_id="task-1",
            scope_digest="d" * 64,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance=_valid_provenance(tmp_path),
            findings=(_audit_finding("AF-1"),),
        )


def test_audit_binds_exact_properties_and_is_idempotent(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    clean = store.record_finding_decision(decisions=())
    assert clean.phase == "CLEAN"

    prov = _valid_provenance(tmp_path)
    audited = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    assert audited.audit_ref is not None
    assert (store.round_dir / "audit.json").is_file()
    audit_data = store.read_audit()
    assert audit_data["task_id"] == "task-1"
    assert audit_data["candidate_digest"] == DIGEST_A
    assert audit_data["conversation_id"] == "agy-1"
    assert audit_data["original_review_ref"]["digest"] == clean.claude_review_ref.digest
    assert audit_data["original_decision_ref"]["digest"] == clean.finding_decision_ref.digest
    assert audit_data["execution_provenance"]["execution_id"] == "audit-exec-1"
    assert audit_data["execution_provenance"]["evidence_digest"] == prov["evidence_digest"]

    # Replay is idempotent
    replayed = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    assert replayed.revision == audited.revision
    assert replayed.audit_ref == audited.audit_ref

    # Tampering / changing findings fails closed
    with pytest.raises(RoundStateError, match="cannot be replaced or modified"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance=prov,
            findings=(_audit_finding("AF-2"),),
        )


def test_audit_unbound_evidence_or_tampered_file_fails_closed(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest="d" * 64,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    # Evidence-file presence without bound state fails closed
    (store.round_dir / "audit.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RoundStateError, match="audit evidence file present without bound state"):
        store.load()

    # Remove un-bound file and record legitimate audit
    (store.round_dir / "audit.json").unlink()
    audited = store.record_audit(
        task_id="task-1",
        scope_digest="d" * 64,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=_valid_provenance(tmp_path, "legit-ev"),
        findings=(_audit_finding("AF-1"),),
    )

    # Tampering with audit.json fails closed
    (store.round_dir / "audit.json").write_text('{"tampered": true}', encoding="utf-8")
    with pytest.raises(RoundStateError, match="audit evidence digest mismatch"):
        store.load()


def test_reopen_admission_transitions_clean_to_repair_required(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())
    store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=_valid_provenance(tmp_path, "reopen-ev"),
        findings=(_audit_finding("AF-1"),),
    )

    # Reopening with unknown/injected finding fails closed
    with pytest.raises(RoundStateError, match="unknown finding"):
        store.record_audit_admission(
            decisions=(_uphold("INJECTED"),),
        )

    # Reopening with UPHOLD blocking transitions to REPAIR_REQUIRED
    reopened = store.record_audit_admission(
        decisions=(_uphold("AF-1"),),
    )
    assert reopened.phase == "REPAIR_REQUIRED"
    assert reopened.open_blocking_findings == ("AF-1",)
    assert len(reopened.repair_obligations) == 1
    assert reopened.repair_obligations[0].finding_id == "AF-1"
    assert reopened.audit_decision_ref is not None
    assert (store.round_dir / "audit-decision.json").is_file()

    # Replay is idempotent
    replayed = store.record_audit_admission(
        decisions=(_uphold("AF-1"),),
    )
    assert replayed.revision == reopened.revision
    assert replayed.phase == "REPAIR_REQUIRED"

    # Changed decisions fail closed
    with pytest.raises(RoundStateError, match="cannot be replaced"):
        store.record_audit_admission(
            decisions=(FindingDecision("AF-1", "REJECT", False),),
        )


def test_reopen_non_blocking_decisions_leave_clean(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())
    store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=_valid_provenance(tmp_path, "non-blocking-ev"),
        findings=(_audit_finding("AF-1"),),
    )

    decided = store.record_audit_admission(
        decisions=(FindingDecision("AF-1", "REJECT", False),),
    )
    assert decided.phase == "CLEAN"
    assert decided.open_blocking_findings == ()
    assert decided.repair_obligations == ()


def test_reopen_generation_3_requires_finding_arbiter(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-3", round_number=3)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=DIGEST_B,
        completed_review_digests=(DIGEST_A, DIGEST_B),
    )
    store.freeze(candidate_digest=DIGEST_C, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())
    audited = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_C,
        execution_provenance=_valid_provenance(tmp_path, "gen3-ev"),
        findings=(_audit_finding("AF-3"),),
    )
    assert store.load().review_generation == 3

    # Gen 3+ without Arbiter fails
    with pytest.raises(RoundStateError, match=r"generation 3\+ audit findings require a Finding Arbiter"):
        store.record_audit_admission(
            decisions=(_uphold("AF-3"),),
        )

    # Gen 3+ with Arbiter succeeds
    findings = store.audit_findings()
    import hashlib
    content_digest = hashlib.sha256(json.dumps(findings, sort_keys=True).encode("utf-8")).hexdigest()
    arbiter_result = FindingArbiterResult(
        execution_id="arbiter-1",
        candidate_digest=DIGEST_C,
        review_generation=3,
        decisions=(_uphold("AF-3"),),
        audit_digest=audited.audit_ref.digest,
        finding_content_digest=content_digest,
    )
    reopened = store.record_audit_admission(
        decisions=(_uphold("AF-3"),),
        arbiter_result=arbiter_result,
    )
    assert reopened.phase == "REPAIR_REQUIRED"
    assert reopened.open_blocking_findings == ("AF-3",)


def test_audit_with_zero_findings_leaves_clean_on_reopen(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=_valid_provenance(tmp_path, "zero-findings-ev"),
        findings=(),
    )
    assert store.audit_findings() == ()

    reopened = store.record_audit_admission(decisions=())
    assert reopened.phase == "CLEAN"
    assert reopened.open_blocking_findings == ()


def test_reopen_generation_3_requires_audit_content_digest_binding(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-3", round_number=3)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=DIGEST_B,
        completed_review_digests=(DIGEST_A, DIGEST_B),
    )
    store.freeze(candidate_digest=DIGEST_C, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())
    audited = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_C,
        execution_provenance=_valid_provenance(tmp_path, "gen3-binding-ev"),
        findings=(_audit_finding("AF-3"),),
    )
    audit_digest = audited.audit_ref.digest
    findings = store.audit_findings()
    import hashlib
    content_digest = hashlib.sha256(json.dumps(findings, sort_keys=True).encode("utf-8")).hexdigest()

    # Mismatched audit digest fails closed
    with pytest.raises(RoundStateError, match="audit digest"):
        store.record_audit_admission(
            decisions=(_uphold("AF-3"),),
            arbiter_result=FindingArbiterResult(
                execution_id="arbiter-1",
                candidate_digest=DIGEST_C,
                review_generation=3,
                decisions=(_uphold("AF-3"),),
                audit_digest="0" * 64,
                finding_content_digest=content_digest,
            ),
        )

    # Mismatched finding content digest fails closed
    with pytest.raises(RoundStateError, match="finding content digest"):
        store.record_audit_admission(
            decisions=(_uphold("AF-3"),),
            arbiter_result=FindingArbiterResult(
                execution_id="arbiter-1",
                candidate_digest=DIGEST_C,
                review_generation=3,
                decisions=(_uphold("AF-3"),),
                audit_digest=audit_digest,
                finding_content_digest="0" * 64,
            ),
        )


def test_audit_requires_execution_provenance_binding_evidence_identity_and_rejects_tampering_or_mismatch(tmp_path):
    from claude_agy_teamwork.round_state import AuditExecutionResult
    from claude_agy_teamwork.security import capture_candidate_identity

    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    evidence_dir = tmp_path / "prov-evidence"
    evidence_dir.mkdir()
    (evidence_dir / "report.json").write_text('{"ok": true}', encoding="utf-8")
    actual_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest

    # 1. Missing execution_id fails
    with pytest.raises(RoundStateError, match="execution_id"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "evidence_path": str(evidence_dir),
                "evidence_digest": actual_digest,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 2. Missing evidence_path fails
    with pytest.raises(RoundStateError, match="evidence_path"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "execution_id": "exec-1",
                "evidence_digest": actual_digest,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 3. Missing or invalid evidence_digest fails
    with pytest.raises(RoundStateError, match="SHA-256 digest"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "execution_id": "exec-1",
                "evidence_path": str(evidence_dir),
                "evidence_digest": "not-a-digest",
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 4. Non-existent evidence_path fails
    with pytest.raises(RoundStateError, match="execution evidence"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "execution_id": "exec-1",
                "evidence_path": str(tmp_path / "non-existent"),
                "evidence_digest": actual_digest,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 5. Mismatched evidence_digest fails
    with pytest.raises(RoundStateError, match="execution evidence digest mismatch"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "execution_id": "exec-1",
                "evidence_path": str(evidence_dir),
                "evidence_digest": "0" * 64,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 6. Valid provenance succeeds
    _write_test_closure_receipt(evidence_dir, unit_id="exec-1", quiescent=True)
    actual_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest
    audited = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance={
            "runner": "claude-audit",
            "execution_id": "exec-1",
            "evidence_path": str(evidence_dir),
            "evidence_digest": actual_digest,
        },
        findings=(_audit_finding("AF-1"),),
    )
    assert audited.audit_ref is not None
    audit = store.read_audit()
    assert audit["execution_provenance"]["execution_id"] == "exec-1"
    assert audit["execution_provenance"]["evidence_digest"] == actual_digest

    # 7. Tampering with evidence directory contents after recording fails closed
    (evidence_dir / "report.json").write_text('{"tampered": true}', encoding="utf-8")
    with pytest.raises(RoundStateError, match="execution evidence digest mismatch"):
        store.read_audit()


def test_audit_requires_quiescent_closure_receipt_matching_execution_id(tmp_path):
    from claude_agy_teamwork.security import capture_candidate_identity

    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    # 1. Missing execution-unit closure receipt in evidence tree fails closed
    ev_missing = tmp_path / "ev-missing"
    ev_missing.mkdir()
    (ev_missing / "report.json").write_text("{}", encoding="utf-8")
    digest_missing = capture_candidate_identity(ev_missing, root_binding="evidence").digest
    with pytest.raises(RoundStateError, match="execution-unit closure receipt is missing"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "runner": "claude-audit",
                "execution_id": "exec-id-1",
                "evidence_path": str(ev_missing),
                "evidence_digest": digest_missing,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 2. Corrupt JSON closure receipt fails closed
    ev_corrupt = tmp_path / "ev-corrupt"
    ev_corrupt.mkdir()
    (ev_corrupt / "report.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(ev_corrupt, unit_id="exec-id-1", corrupt_json=True)
    digest_corrupt = capture_candidate_identity(ev_corrupt, root_binding="evidence").digest
    with pytest.raises(RoundStateError, match="execution-unit closure receipt is malformed"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "runner": "claude-audit",
                "execution_id": "exec-id-1",
                "evidence_path": str(ev_corrupt),
                "evidence_digest": digest_corrupt,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 3. Invalid schema closure receipt fails closed
    ev_bad_schema = tmp_path / "ev-bad-schema"
    ev_bad_schema.mkdir()
    (ev_bad_schema / "report.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(ev_bad_schema, unit_id="exec-id-1", invalid_schema=True)
    digest_bad_schema = capture_candidate_identity(ev_bad_schema, root_binding="evidence").digest
    with pytest.raises(RoundStateError, match="execution-unit closure receipt is malformed"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "runner": "claude-audit",
                "execution_id": "exec-id-1",
                "evidence_path": str(ev_bad_schema),
                "evidence_digest": digest_bad_schema,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 4. Non-quiescent closure receipt fails closed
    ev_non_quiescent = tmp_path / "ev-non-quiescent"
    ev_non_quiescent.mkdir()
    (ev_non_quiescent / "report.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(ev_non_quiescent, unit_id="exec-id-1", quiescent=False)
    digest_non_quiescent = capture_candidate_identity(ev_non_quiescent, root_binding="evidence").digest
    with pytest.raises(RoundStateError, match="execution-unit closure receipt is not quiescent"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "runner": "claude-audit",
                "execution_id": "exec-id-1",
                "evidence_path": str(ev_non_quiescent),
                "evidence_digest": digest_non_quiescent,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 5. Genuine evidence with substituted execution_id fails closed
    ev_genuine = tmp_path / "ev-genuine"
    ev_genuine.mkdir()
    (ev_genuine / "report.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(ev_genuine, unit_id="genuine-exec-id", quiescent=True)
    digest_genuine = capture_candidate_identity(ev_genuine, root_binding="evidence").digest
    with pytest.raises(RoundStateError, match="execution-unit closure receipt unit_id does not match execution_id"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance={
                "runner": "claude-audit",
                "execution_id": "substituted-exec-id",
                "evidence_path": str(ev_genuine),
                "evidence_digest": digest_genuine,
            },
            findings=(_audit_finding("AF-1"),),
        )

    # 6. Matching provider-produced provenance succeeds
    audited = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance={
            "runner": "claude-audit",
            "execution_id": "genuine-exec-id",
            "evidence_path": str(ev_genuine),
            "evidence_digest": digest_genuine,
        },
        findings=(_audit_finding("AF-1"),),
    )
    assert audited.audit_ref is not None
    audit = store.read_audit()
    assert audit["execution_provenance"]["execution_id"] == "genuine-exec-id"
    assert audit["execution_provenance"]["evidence_digest"] == digest_genuine
    assert store.audit_findings()[0]["finding_id"] == "AF-1"
    assert store.load().audit_ref == audited.audit_ref

    # 7. Tampering with genuine evidence receipt invalidates subsequent read/use
    _write_test_closure_receipt(ev_genuine, unit_id="tampered-exec-id", quiescent=True)
    with pytest.raises(RoundStateError, match="execution evidence digest mismatch"):
        store.read_audit()
    with pytest.raises(RoundStateError, match="execution evidence digest mismatch"):
        store.audit_findings()
    with pytest.raises(RoundStateError, match="execution evidence digest mismatch"):
        store.load()
    with pytest.raises(RoundStateError, match="execution evidence digest mismatch"):
        store.record_audit_admission(
            decisions=(_uphold("AF-1"),),
        )


def test_audit_validates_all_bindings_against_authoritative_state_and_config(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    prov = _valid_provenance(tmp_path, "binding-ev")
    audited = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    audit_data = store.read_audit()
    assert audit_data["task_id"] == "task-1"
    assert store.audit_findings()[0]["finding_id"] == "AF-1"

    # 1. Unchanged replay of read_audit, audit_findings, record_audit is idempotent
    assert store.read_audit(
        task_id="task-1",
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        scope_digest=SRC_SCOPE_DIGEST,
    )["task_id"] == "task-1"
    assert len(store.audit_findings(
        task_id="task-1",
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        scope_digest=SRC_SCOPE_DIGEST,
    )) == 1
    replayed = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    assert replayed.revision == audited.revision

    # Helper to rewrite round-state.json
    def mutate_state(mutator):
        raw = json.loads((store.round_dir / "round-state.json").read_text(encoding="utf-8"))
        mutator(raw)
        (store.round_dir / "round-state.json").write_text(json.dumps(raw), encoding="utf-8")

    # Helper to rewrite audit.json and its digest in round-state.json
    def mutate_audit(mutator):
        raw_audit = json.loads((store.round_dir / "audit.json").read_text(encoding="utf-8"))
        mutator(raw_audit)
        new_bytes = json.dumps(raw_audit, sort_keys=True, separators=(",", ":")).encode("utf-8")
        (store.round_dir / "audit.json").write_bytes(new_bytes)
        new_digest = hashlib.sha256(new_bytes).hexdigest()
        mutate_state(lambda s: s["audit_ref"].update({"digest": new_digest}))

    # 2. task_id drift
    with pytest.raises(RoundStateError, match="task_id"):
        store.read_audit(task_id="drifted-task")
    with pytest.raises(RoundStateError, match="task_id"):
        store.audit_findings(task_id="drifted-task")
    with pytest.raises(RoundStateError, match="task_id"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),), task_id="drifted-task")

    # 3. canonical_workspace_path drift
    with pytest.raises(RoundStateError, match="canonical workspace path"):
        store.read_audit(canonical_workspace_path="/drifted/workspace")
    with pytest.raises(RoundStateError, match="canonical workspace path"):
        store.audit_findings(canonical_workspace_path="/drifted/workspace")
    with pytest.raises(RoundStateError, match="canonical workspace path"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),), canonical_workspace_path="/drifted/workspace")

    # 4. workspace_identity drift
    with pytest.raises(RoundStateError, match="workspace identity"):
        store.read_audit(workspace_identity="task://drifted/workspace")
    with pytest.raises(RoundStateError, match="workspace identity"):
        store.audit_findings(workspace_identity="task://drifted/workspace")
    with pytest.raises(RoundStateError, match="workspace identity"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),), workspace_identity="task://drifted/workspace")

    # 5. scope_digest drift
    with pytest.raises(RoundStateError, match="scope digest"):
        store.read_audit(scope_digest="e" * 64)
    with pytest.raises(RoundStateError, match="scope digest"):
        store.audit_findings(scope_digest="e" * 64)
    with pytest.raises(RoundStateError, match="scope digest"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),), scope_digest="e" * 64)

    # 6. round_number mismatch
    mutate_audit(lambda a: a.update({"round_number": 99}))
    with pytest.raises(RoundStateError, match="round_number"):
        store.read_audit()
    with pytest.raises(RoundStateError, match="round_number"):
        store.audit_findings()
    with pytest.raises(RoundStateError, match="round_number"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),))
    mutate_audit(lambda a: a.update({"round_number": 1}))

    # 7. round_revision relationship mismatch
    mutate_state(lambda s: s.update({"revision": 99}))
    with pytest.raises(RoundStateError, match="round revision"):
        store.read_audit()
    with pytest.raises(RoundStateError, match="round revision"):
        store.audit_findings()
    with pytest.raises(RoundStateError, match="round revision"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),))
    mutate_state(lambda s: s.update({"revision": audited.revision}))

    # 8. conversation_id mismatch
    mutate_state(lambda s: s.update({"conversation_id": "drifted-conv"}))
    with pytest.raises(RoundStateError, match="conversation"):
        store.read_audit()
    with pytest.raises(RoundStateError, match="conversation"):
        store.audit_findings()
    with pytest.raises(RoundStateError, match="conversation"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),))
    mutate_state(lambda s: s.update({"conversation_id": "agy-1"}))

    # 9. candidate_digest mismatch
    mutate_state(lambda s: s.update({"candidate_digest": DIGEST_B}))
    with pytest.raises(RoundStateError, match="candidate digest"):
        store.read_audit()
    with pytest.raises(RoundStateError, match="candidate digest"):
        store.audit_findings()
    with pytest.raises(RoundStateError, match="candidate digest"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),))
    mutate_state(lambda s: s.update({"candidate_digest": DIGEST_A}))

    # 10. original_review_ref mismatch
    mutate_state(lambda s: s["claude_review_ref"].update({"digest": "0" * 64}))
    with pytest.raises(RoundStateError, match="original review ref"):
        store.read_audit()
    with pytest.raises(RoundStateError, match="original review ref"):
        store.audit_findings()
    with pytest.raises(RoundStateError, match="original review ref"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),))
    mutate_state(lambda s: s["claude_review_ref"].update({"digest": audited.claude_review_ref.digest}))

    # 11. original_decision_ref mismatch
    mutate_state(lambda s: s["finding_decision_ref"].update({"digest": "0" * 64}))
    with pytest.raises(RoundStateError, match="original decision ref"):
        store.read_audit()
    with pytest.raises(RoundStateError, match="original decision ref"):
        store.audit_findings()
    with pytest.raises(RoundStateError, match="original decision ref"):
        store.record_audit_admission(decisions=(_uphold("AF-1"),))
    mutate_state(lambda s: s["finding_decision_ref"].update({"digest": audited.finding_decision_ref.digest}))

    # Legitimate admission works and remains idempotent
    admitted = store.record_audit_admission(
        decisions=(_uphold("AF-1"),),
        task_id="task-1",
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        scope_digest=SRC_SCOPE_DIGEST,
    )
    assert admitted.phase == "REPAIR_REQUIRED"
    assert admitted.revision == audited.revision + 1

    # Replay of admission is idempotent
    replayed_admit = store.record_audit_admission(
        decisions=(_uphold("AF-1"),),
        task_id="task-1",
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        scope_digest=SRC_SCOPE_DIGEST,
    )
    assert replayed_admit.revision == admitted.revision

    # Post-admission reads still validate the permitted revision relationship (audit revision + 2)
    assert store.read_audit()["task_id"] == "task-1"
    assert len(store.audit_findings()) == 1

    # Tampering revision post-admission fails closed
    mutate_state(lambda s: s.update({"revision": 999}))
    with pytest.raises(RoundStateError, match="round revision"):
        store.read_audit()


def test_post_admission_record_audit_replay_validates_all_bindings_and_provenance_and_rejects_changes(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(
        conversation_id="agy-1",
        scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    prov = _valid_provenance(tmp_path, "binding-ev", execution_id="audit-exec-1")
    audited = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )

    admitted = store.record_audit_admission(
        decisions=(_uphold("AF-1"),),
        task_id="task-1",
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        scope_digest=SRC_SCOPE_DIGEST,
    )
    assert admitted.phase == "REPAIR_REQUIRED"

    # 1. Unchanged post-admission replay is idempotent
    replayed = store.record_audit(
        task_id="task-1",
        scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-1/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    assert replayed.phase == "REPAIR_REQUIRED"
    assert replayed.revision == admitted.revision

    # 2. Replay with changed valid execution provenance must fail closed
    prov_different = _valid_provenance(tmp_path, "diff-ev", execution_id="audit-exec-2")
    with pytest.raises(RoundStateError, match="completed audit cannot be replaced or modified"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance=prov_different,
            findings=(_audit_finding("AF-1"),),
        )

    # 3. Replay with changed conversation_id must fail closed
    with pytest.raises(RoundStateError, match="(conversation binding mismatch|completed audit cannot be replaced or modified)"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-changed",
            candidate_digest=DIGEST_A,
            execution_provenance=prov,
            findings=(_audit_finding("AF-1"),),
        )

    # 4. Replay with changed scope_digest must fail closed
    with pytest.raises(RoundStateError, match="(scope digest mismatch|completed audit cannot be replaced or modified)"):
        store.record_audit(
            task_id="task-1",
            scope_digest="e" * 64,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance=prov,
            findings=(_audit_finding("AF-1"),),
        )

    # 5. Replay with changed workspace_identity must fail closed
    with pytest.raises(RoundStateError, match="(workspace identity|completed audit cannot be replaced or modified)"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://drifted/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance=prov,
            findings=(_audit_finding("AF-1"),),
        )

    # 6. Replay with changed canonical_workspace_path must fail closed
    with pytest.raises(RoundStateError, match="(canonical workspace path|completed audit cannot be replaced or modified)"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/drifted/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance=prov,
            findings=(_audit_finding("AF-1"),),
        )

    # 7. Replay with tampered persisted evidence fails closed
    _write_test_closure_receipt(Path(prov["evidence_path"]), unit_id="tampered-id", quiescent=True)
    with pytest.raises(RoundStateError, match="execution evidence digest mismatch"):
        store.record_audit(
            task_id="task-1",
            scope_digest=SRC_SCOPE_DIGEST,
            canonical_workspace_path="/workspace",
            workspace_identity="task://task-1/workspace",
            conversation_id="agy-1",
            candidate_digest=DIGEST_A,
            execution_provenance=prov,
            findings=(_audit_finding("AF-1"),),
        )


def test_audit_paths_require_validated_task_json_and_scope_authority_fail_closed(tmp_path):
    task_dir = tmp_path / "task-scope-test"
    task_dir.mkdir()
    round_dir = task_dir / "rounds" / "round-1"
    store = RoundStateStore(round_dir, round_number=1)

    valid_scopes = ["src", "tests"]
    valid_scope_digest = hashlib.sha256(
        json.dumps(valid_scopes, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    valid_task_config = {
        "schema_version": "claude-agy-task-v2",
        "task_id": "task-scope-test",
        "goal": "Test goal",
        "scopes": valid_scopes,
        "canonical_workspace_path": "/workspace",
        "workspace_identity": "task://task-scope-test/workspace",
        "workspace_status": "READY",
        "initial_workspace_digest": "0" * 64,
        "conversation_id": "agy-1",
    }
    task_json_path = task_dir / "task.json"
    task_json_path.write_text(json.dumps(valid_task_config), encoding="utf-8")

    store.create(
        conversation_id="agy-1",
        scope_digest=valid_scope_digest,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    prov = _valid_provenance(tmp_path, "authority-ev")
    store.record_audit(
        task_id="task-scope-test",
        scope_digest=valid_scope_digest,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-scope-test/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )

    # Base verification: valid task.json passes all 4 paths
    assert store.read_audit()["task_id"] == "task-scope-test"
    assert len(store.audit_findings()) == 1
    replayed = store.record_audit(
        task_id="task-scope-test",
        scope_digest=valid_scope_digest,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-scope-test/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    assert replayed.phase == "CLEAN"

    # Helpers to test failure across all 4 named paths
    def assert_all_paths_fail(match_pattern: str):
        # 1. read_audit
        with pytest.raises(RoundStateError, match=match_pattern):
            store.read_audit()
        # 2. audit_findings
        with pytest.raises(RoundStateError, match=match_pattern):
            store.audit_findings()
        # 3. record_audit replay
        with pytest.raises(RoundStateError, match=match_pattern):
            store.record_audit(
                task_id="task-scope-test",
                scope_digest=valid_scope_digest,
                canonical_workspace_path="/workspace",
                workspace_identity="task://task-scope-test/workspace",
                conversation_id="agy-1",
                candidate_digest=DIGEST_A,
                execution_provenance=prov,
                findings=(_audit_finding("AF-1"),),
            )
        # 4. record_audit_admission
        with pytest.raises(RoundStateError, match=match_pattern):
            store.record_audit_admission(decisions=(_uphold("AF-1"),))

    # Case 1: Missing task.json fails closed
    task_json_path.unlink()
    assert_all_paths_fail("task configuration is missing")

    # Case 2: Malformed task.json fails closed
    task_json_path.write_text("{malformed json", encoding="utf-8")
    assert_all_paths_fail("malformed")

    # Case 3: Non-object task.json fails closed
    task_json_path.write_text(json.dumps(["not", "an", "object"]), encoding="utf-8")
    assert_all_paths_fail("object")

    # Case 4: Schema-invalid task.json fails closed (bad schema_version)
    invalid_schema = dict(valid_task_config, schema_version="claude-agy-task-v1")
    task_json_path.write_text(json.dumps(invalid_schema), encoding="utf-8")
    assert_all_paths_fail("schema")

    # Case 5: Invalid-scope task.json fails closed
    # 5a: empty scopes
    task_json_path.write_text(json.dumps(dict(valid_task_config, scopes=[])), encoding="utf-8")
    assert_all_paths_fail("scope")
    # 5b: absolute path scope
    task_json_path.write_text(json.dumps(dict(valid_task_config, scopes=["/abs/path"])), encoding="utf-8")
    assert_all_paths_fail("scope")
    # 5c: escaping path scope
    task_json_path.write_text(json.dumps(dict(valid_task_config, scopes=["../escaped"])), encoding="utf-8")
    assert_all_paths_fail("scope")

    # Case 6: Scope reordering / drift in task.json fails closed
    reordered_scopes = dict(valid_task_config, scopes=["tests", "src"])
    task_json_path.write_text(json.dumps(reordered_scopes), encoding="utf-8")
    assert_all_paths_fail("scope digest mismatch")

    # Case 7: Restored valid task.json succeeds and is idempotent
    task_json_path.write_text(json.dumps(valid_task_config), encoding="utf-8")
    assert store.read_audit()["task_id"] == "task-scope-test"
    assert len(store.audit_findings()) == 1
    replayed = store.record_audit(
        task_id="task-scope-test",
        scope_digest=valid_scope_digest,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-scope-test/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    assert replayed.phase == "CLEAN"
    admitted = store.record_audit_admission(decisions=(_uphold("AF-1"),))
    assert admitted.phase == "REPAIR_REQUIRED"
    # Idempotent admission replay
    replayed_admit = store.record_audit_admission(decisions=(_uphold("AF-1"),))
    assert replayed_admit.revision == admitted.revision


def test_audit_authoritative_task_workspace_bindings_fail_closed(tmp_path):
    task_dir = tmp_path / "task-ws-test"
    task_dir.mkdir()
    round_dir = task_dir / "rounds" / "round-1"
    store = RoundStateStore(round_dir, round_number=1)

    valid_scopes = ["src", "tests"]
    valid_scope_digest = hashlib.sha256(
        json.dumps(valid_scopes, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    valid_task_config = {
        "schema_version": "claude-agy-task-v2",
        "task_id": "task-ws-test",
        "goal": "Test workspace bindings",
        "scopes": valid_scopes,
        "canonical_workspace_path": "/workspace",
        "workspace_identity": "task://task-ws-test/workspace",
        "workspace_status": "READY",
        "initial_workspace_digest": "0" * 64,
        "conversation_id": "agy-1",
    }
    task_json_path = task_dir / "task.json"
    task_json_path.write_text(json.dumps(valid_task_config), encoding="utf-8")

    store.create(
        conversation_id="agy-1",
        scope_digest=valid_scope_digest,
        predecessor_digest=None,
    )
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    prov = _valid_provenance(tmp_path, "ws-authority-ev")
    store.record_audit(
        task_id="task-ws-test",
        scope_digest=valid_scope_digest,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-ws-test/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )

    # Base verification: valid task.json passes all 4 paths
    assert store.read_audit()["task_id"] == "task-ws-test"
    assert len(store.audit_findings()) == 1
    replayed = store.record_audit(
        task_id="task-ws-test",
        scope_digest=valid_scope_digest,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-ws-test/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    assert replayed.phase == "CLEAN"

    # Helpers to test failure across all 4 named paths
    def assert_all_paths_fail(match_pattern: str, *, replay_ws_identity: str = "task://task-ws-test/workspace", replay_ws_path: str = "/workspace"):
        # 1. read_audit
        with pytest.raises(RoundStateError, match=match_pattern):
            store.read_audit()
        # 2. audit_findings
        with pytest.raises(RoundStateError, match=match_pattern):
            store.audit_findings()
        # 3. record_audit replay
        with pytest.raises(RoundStateError, match=match_pattern):
            store.record_audit(
                task_id="task-ws-test",
                scope_digest=valid_scope_digest,
                canonical_workspace_path=replay_ws_path,
                workspace_identity=replay_ws_identity,
                conversation_id="agy-1",
                candidate_digest=DIGEST_A,
                execution_provenance=prov,
                findings=(_audit_finding("AF-1"),),
            )
        # 4. record_audit_admission
        with pytest.raises(RoundStateError, match=match_pattern):
            store.record_audit_admission(decisions=(_uphold("AF-1"),))

    # 1. Deletion of canonical_workspace_path from task.json fails closed
    cfg_del_path = dict(valid_task_config)
    del cfg_del_path["canonical_workspace_path"]
    task_json_path.write_text(json.dumps(cfg_del_path), encoding="utf-8")
    assert_all_paths_fail("canonical_workspace_path")

    # 2. Malformed canonical_workspace_path: empty string fails closed
    cfg_empty_path = dict(valid_task_config, canonical_workspace_path="")
    task_json_path.write_text(json.dumps(cfg_empty_path), encoding="utf-8")
    assert_all_paths_fail("canonical_workspace_path")

    # 3. Malformed canonical_workspace_path: whitespace-only string fails closed
    cfg_ws_path = dict(valid_task_config, canonical_workspace_path="   ")
    task_json_path.write_text(json.dumps(cfg_ws_path), encoding="utf-8")
    assert_all_paths_fail("canonical_workspace_path")

    # 4. Malformed canonical_workspace_path: non-string (int/list/None) fails closed
    cfg_int_path = dict(valid_task_config, canonical_workspace_path=12345)
    task_json_path.write_text(json.dumps(cfg_int_path), encoding="utf-8")
    assert_all_paths_fail("canonical_workspace_path")

    # 5. Deletion of workspace_identity from task.json fails closed
    cfg_del_id = dict(valid_task_config)
    del cfg_del_id["workspace_identity"]
    task_json_path.write_text(json.dumps(cfg_del_id), encoding="utf-8")
    assert_all_paths_fail("workspace_identity")

    # 6. Malformed workspace_identity: empty string fails closed
    cfg_empty_id = dict(valid_task_config, workspace_identity="")
    task_json_path.write_text(json.dumps(cfg_empty_id), encoding="utf-8")
    assert_all_paths_fail("workspace_identity")

    # 7. Malformed workspace_identity: whitespace-only string fails closed
    cfg_ws_id = dict(valid_task_config, workspace_identity="   ")
    task_json_path.write_text(json.dumps(cfg_ws_id), encoding="utf-8")
    assert_all_paths_fail("workspace_identity")

    # 8. Malformed workspace_identity: non-string fails closed
    cfg_int_id = dict(valid_task_config, workspace_identity=999)
    task_json_path.write_text(json.dumps(cfg_int_id), encoding="utf-8")
    assert_all_paths_fail("workspace_identity")

    # 9. Inconsistent workspace_identity (drifted task identity) fails closed
    cfg_inconsistent_id = dict(valid_task_config, workspace_identity="task://drifted/workspace")
    task_json_path.write_text(json.dumps(cfg_inconsistent_id), encoding="utf-8")
    assert_all_paths_fail("workspace_identity")

    # 10. Matching noncanonical workspace_identity (both task.json and replay supply matching drifted identity)
    # Must STILL fail closed because _require_authoritative_task_config enforces task://{task_id}/workspace
    assert_all_paths_fail("workspace_identity", replay_ws_identity="task://drifted/workspace")

    # 11. Restored valid task.json succeeds and is idempotent across all paths
    task_json_path.write_text(json.dumps(valid_task_config), encoding="utf-8")
    assert store.read_audit()["task_id"] == "task-ws-test"
    assert len(store.audit_findings()) == 1
    replayed = store.record_audit(
        task_id="task-ws-test",
        scope_digest=valid_scope_digest,
        canonical_workspace_path="/workspace",
        workspace_identity="task://task-ws-test/workspace",
        conversation_id="agy-1",
        candidate_digest=DIGEST_A,
        execution_provenance=prov,
        findings=(_audit_finding("AF-1"),),
    )
    assert replayed.phase == "CLEAN"
    admitted = store.record_audit_admission(decisions=(_uphold("AF-1"),))
    assert admitted.phase == "REPAIR_REQUIRED"
    replayed_admit = store.record_audit_admission(decisions=(_uphold("AF-1"),))
    assert replayed_admit.revision == admitted.revision

@pytest.mark.parametrize("failures", (2, 3))
def test_finalize_retry_requires_bound_and_stops_at_approved_limit(tmp_path, failures):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate", conversation_id="agy-1")
    for number in range(failures):
        if number == 2:
            store.approve_finalize_retry(conversation_id="agy-1", candidate_digest=DIGEST_A,
                                        additional_attempts=1, cause_resolution="transport repaired")
        store.begin_finalize_only(conversation_id="agy-1", candidate_digest=DIGEST_A, attempt_id=str(number))
        store.fail_finalize_only(attempt_id=str(number), error="transport failed")
    with pytest.raises(RoundStateError, match="retry limit"):
        store.begin_finalize_only(conversation_id="agy-1", candidate_digest=DIGEST_A, attempt_id="unapproved")
    for invalid in (0, -1, True, 1.5):
        with pytest.raises(RoundStateError, match="positive integer"):
            store.approve_finalize_retry(conversation_id="agy-1", candidate_digest=DIGEST_A,
                                        additional_attempts=invalid, cause_resolution="fixed")
    with pytest.raises(RoundStateError, match="cause resolution"):
        store.approve_finalize_retry(conversation_id="agy-1", candidate_digest=DIGEST_A,
                                    additional_attempts=1, cause_resolution="")
    with pytest.raises(RoundStateError, match="frozen candidate"):
        store.approve_finalize_retry(conversation_id="stale", candidate_digest=DIGEST_A,
                                    additional_attempts=1, cause_resolution="fixed")
    approved = store.approve_finalize_retry(conversation_id="agy-1", candidate_digest=DIGEST_A,
                                            additional_attempts=1, cause_resolution="transport repaired")
    assert store.load().finalize_retry_limit == failures + 1
    assert approved.finalize_retry_resolution == "transport repaired"
    store.begin_finalize_only(conversation_id="agy-1", candidate_digest=DIGEST_A, attempt_id="additional")
    with pytest.raises(RoundStateError, match="failed finalize"):
        store.approve_finalize_retry(conversation_id="agy-1", candidate_digest=DIGEST_A,
                                    additional_attempts=1, cause_resolution="fixed")
    store.fail_finalize_only(attempt_id="additional", error="transport failed")
    with pytest.raises(RoundStateError, match="retry limit"):
        store.begin_finalize_only(conversation_id="agy-1", candidate_digest=DIGEST_A, attempt_id="over-budget")


def test_rebind_snapshot_invalidates_review_preserves_finish_and_requires_new_cro(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate", conversation_id="agy-1")
    finish = _finish()
    store.record_finish(finish)
    old_review = claude_pass()
    reviewed = store.record_claude_review(old_review)
    rebound = store.rebind_snapshot(candidate_digest=DIGEST_B, candidate_path="new-candidate")
    assert rebound.phase == "FROZEN"
    assert rebound.finish == finish
    assert rebound.conversation_id == reviewed.conversation_id
    assert rebound.claude_review_ref is None
    assert rebound.finding_decision_ref is None
    assert rebound.audit_ref is None
    assert rebound.current_checks == ()
    assert (store.round_dir / reviewed.claude_review_ref.path).exists()
    with pytest.raises(RoundStateError):
        store.record_finding_decision(decisions=())
    with pytest.raises(RoundStateError, match="digest mismatch"):
        store.record_claude_review(old_review)

    fresh = store.record_claude_review(claude_pass())
    assert fresh.claude_review_ref.path != reviewed.claude_review_ref.path
    assert json.loads((store.round_dir / reviewed.claude_review_ref.path).read_text()) == old_review


def test_saved_finish_rejects_wrong_array_type_without_coercion(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate", conversation_id="agy-1")
    store.record_finish(_finish())
    path = store.round_dir / store.STATE_FILENAME
    raw = json.loads(path.read_text())
    raw["finish"]["tests_run"] = "pytest"
    path.write_text(json.dumps(raw))
    with pytest.raises(RoundStateError, match="(invalid|array|strings)"):
        store.load()


@pytest.mark.parametrize("has_findings", (False, True))
def test_rebind_settled_candidate_removes_old_completion_authority(tmp_path, has_findings):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate", conversation_id="agy-1")
    finish = _finish()
    store.record_finish(finish)
    review = claude_findings(_finding("F-1")) if has_findings else claude_pass()
    reviewed = store.record_claude_review(review)
    decisions = (_uphold("F-1"),) if has_findings else ()
    settled = store.record_finding_decision(decisions=decisions)
    assert settled.phase == ("REPAIR_REQUIRED" if has_findings else "CLEAN")
    rebound = store.rebind_snapshot(candidate_digest=DIGEST_B, candidate_path="selected-current")
    assert rebound.phase == "FROZEN"
    assert rebound.finish == finish
    assert rebound.repair_obligations == settled.repair_obligations
    assert rebound.open_blocking_findings == settled.open_blocking_findings
    assert rebound.claude_review_ref is None
    assert rebound.finding_decision_ref is None
    assert rebound.audit_ref is None
    assert rebound.audit_decision_ref is None
    assert rebound.current_checks == ()
    assert json.loads((store.round_dir / reviewed.claude_review_ref.path).read_text()) == review
    with pytest.raises(RoundStateError):
        store.record_finding_decision(decisions=())


def test_rebound_snapshot_retains_old_audit_and_can_complete_fresh_audit(tmp_path):
    _write_task_json(tmp_path)
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST_A, candidate_path="candidate", conversation_id="agy-1")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())
    old = store.record_audit(task_id="task-1", scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace", workspace_identity="task://task-1/workspace",
        conversation_id="agy-1", candidate_digest=DIGEST_A,
        execution_provenance=_valid_provenance(tmp_path), findings=())
    old_bytes = (store.round_dir / old.audit_ref.path).read_bytes()
    store.rebind_snapshot(candidate_digest=DIGEST_B, candidate_path="selected-current")
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())
    fresh = store.record_audit(task_id="task-1", scope_digest=SRC_SCOPE_DIGEST,
        canonical_workspace_path="/workspace", workspace_identity="task://task-1/workspace",
        conversation_id="agy-1", candidate_digest=DIGEST_B,
        execution_provenance=_valid_provenance(tmp_path, name="fresh-audit", execution_id="fresh-execution"), findings=())
    assert fresh.audit_ref.path != old.audit_ref.path
    assert (store.round_dir / old.audit_ref.path).read_bytes() == old_bytes
    assert store.read_audit()["candidate_digest"] == DIGEST_B


def test_atomic_freeze_finish_has_one_durable_transition(tmp_path, monkeypatch):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    original = store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    writes = []
    write = store._write_state
    def observe(state):
        writes.append(state)
        return write(state)
    monkeypatch.setattr(store, '_write_state', observe)
    result = store.freeze_and_record_finish(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish())
    assert len(writes) == 1
    assert writes[0].phase == 'FROZEN' and writes[0].finish == _finish()
    assert result.revision == original.revision + 1
    assert store.load() == result
    assert store.freeze_and_record_finish(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish()) == result
    assert len(writes) == 1


def test_atomic_freeze_finish_failed_write_leaves_producing(tmp_path, monkeypatch):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    original = store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    def fail(state):
        raise OSError('disk write fault')
    monkeypatch.setattr(store, '_write_state', fail)
    with pytest.raises(OSError, match='disk write fault'):
        store.freeze_and_record_finish(candidate_digest=DIGEST_A, candidate_path='candidate',
            conversation_id='agy-1', finish=_finish())
    assert store.load() == original


def test_legacy_acked_finalizer_recovers_existing_finish(tmp_path):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    frozen = store.freeze(candidate_digest=DIGEST_A, candidate_path='candidate')
    store._write_state(replace(frozen, active_operation=OperationState('FINALIZE_ONLY', 'ACKED', 'old')))
    recovered = store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish())
    assert recovered.finish == _finish() and recovered.active_operation is None
    assert store.load() == recovered


def test_general_submission_replay_preserves_bound_review(tmp_path):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze_and_record_finish(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish())
    reviewed = store.record_claude_review(claude_pass())
    before = store.state_path.read_bytes()
    replay = store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish())
    assert replay == reviewed
    assert store.state_path.read_bytes() == before
    assert store.review_findings() == ()
    with pytest.raises(RoundStateError, match='replay does not match'):
        store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
            conversation_id='agy-1', finish=replace(_finish(), work_summary='conflicting'))
    assert store.state_path.read_bytes() == before


@pytest.mark.parametrize('status', ['RUNNING', 'FAILED'])
def test_submission_recovery_does_not_bypass_unfinished_finalizer(tmp_path, status):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    frozen = store.freeze(candidate_digest=DIGEST_A, candidate_path='candidate')
    original = store._write_state(replace(frozen, active_operation=OperationState('FINALIZE_ONLY', status, 'old')))
    with pytest.raises(RoundStateError, match='operation is active'):
        store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
            conversation_id='agy-1', finish=_finish())
    assert store.load() == original


def test_root_submission_replay_preserves_original_verdict_and_rejects_conflict(tmp_path):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    # Current review fixtures obtain candidate binding from the store's freeze boundary.
    store.freeze(candidate_digest=DIGEST_A, candidate_path='candidate')
    review = claude_findings(_finding('F-1'))
    reviewed = store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish(), review=review)
    state_bytes = store.state_path.read_bytes()
    review_bytes = (store.round_dir / reviewed.claude_review_ref.path).read_bytes()
    assert store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish(), review=review) == reviewed
    assert store.review_findings()[0]['finding_id'] == 'F-1'
    with pytest.raises(RoundStateError, match='review replay does not match'):
        store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
            conversation_id='agy-1', finish=_finish(), review=claude_pass())
    assert store.state_path.read_bytes() == state_bytes
    assert (store.round_dir / reviewed.claude_review_ref.path).read_bytes() == review_bytes


@pytest.mark.parametrize('crash_after_write', [False, True])
def test_atomic_submission_process_crash_never_persists_finish_gap(tmp_path, crash_after_write):
    import subprocess
    import sys
    import claude_agy_teamwork.round_state as round_module
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    original = store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    script = '''
import sys, os
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from claude_agy_teamwork.round_state import RoundStateStore, FinishResult
store = RoundStateStore(Path(sys.argv[2]), round_number=1)
write = store._write_state
def crash(state):
    if sys.argv[3] == 'after':
        write(state)
    os._exit(73)
store._write_state = crash
store.freeze_and_record_finish(candidate_digest='a'*64, candidate_path='candidate',
    conversation_id='agy-1', finish=FinishResult('original current finish', (), (), False, ()))
'''
    result = subprocess.run([sys.executable, '-c', script,
        str(Path(round_module.__file__).parent.parent), str(store.round_dir),
        'after' if crash_after_write else 'before'], capture_output=True, text=True, timeout=15)
    assert result.returncode == 73, result.stderr
    current = RoundStateStore(store.round_dir, round_number=1).load()
    if crash_after_write:
        assert current.phase == 'FROZEN'
        assert current.finish.work_summary == 'original current finish'
        assert current.candidate_digest == DIGEST_A
        assert current.revision == original.revision + 1
    else:
        assert current == original


@pytest.mark.parametrize('blocking', [False, True])
def test_terminal_current_submission_replay_preserves_decision(tmp_path, blocking):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze_and_record_finish(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish())
    store.record_claude_review(claude_findings(_finding('F-1')) if blocking else claude_pass())
    terminal = store.record_finding_decision(decisions=(_uphold('F-1'),) if blocking else ())
    before = store.state_path.read_bytes()
    assert terminal.phase == ('REPAIR_REQUIRED' if blocking else 'CLEAN')
    replay = store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish())
    assert replay == terminal
    assert store.state_path.read_bytes() == before


def test_submission_replay_still_checks_saved_reviewer_evidence(tmp_path):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    store.create(conversation_id='agy-1', scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze_and_record_finish(candidate_digest=DIGEST_A, candidate_path='candidate',
        conversation_id='agy-1', finish=_finish())
    state = store.record_claude_review(claude_pass())
    (store.round_dir / state.claude_review_ref.path).write_text('{}')
    with pytest.raises(RoundStateError, match='bound evidence digest mismatch'):
        store.recover_submission(candidate_digest=DIGEST_A, candidate_path='candidate',
            conversation_id='agy-1', finish=_finish())
