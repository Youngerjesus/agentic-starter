from __future__ import annotations

import inspect

import pytest

import claude_agy_teamwork.workflow as workflow_module

from claude_agy_teamwork.round_state import (
    FinishResult,
    FindingDecision,
    RoundStateStore,
)
from claude_agy_teamwork.workflow import (
    FrozenSubmission,
    SimpleHarnessWorkflow,
    build_producer_prompt,
)
from tests.review_fixtures import claude_findings


DIGEST = "a" * 64
SCOPE = "b" * 64


def _finish() -> FinishResult:
    return FinishResult(
        work_summary="Implemented the requested behavior and completed internal review.",
        tests_run=("pytest -q",),
        repair_evidence=("focused tests passed",),
        internal_review_completed=True,
        unresolved_blockers=(),
    )


def _finding(finding_id: str) -> dict:
    return {
        "finding_id": finding_id,
        "status": "NEW",
        "severity": "major",
        "description": f"Actionable defect {finding_id}",
        "evidence_refs": [f"tests::{finding_id}"],
    }


def test_producer_prompt_requires_current_invocation_background_quiescence():
    prompt = build_producer_prompt("Implement the accepted behavior")

    assert "do not return merely" in prompt
    assert "scheduling background work" in prompt
    assert "current invocation alive" in prompt
    assert "task or command status mechanisms" in prompt
    assert "every background task is terminal" in prompt
    assert "work is quiescent" in prompt
    assert "Inspect every result" in prompt
    assert "repair any failure" in prompt
    assert "Invoke finish in this same current invocation" in prompt
    assert "canonical workspace" in prompt
    assert "Never read, write, copy, or sync files outside" in prompt
    assert "explicit task-bound Flutter SDK capability supplied by the Harness" in prompt
    assert "writing only its bin/cache" in prompt
    assert "ancestor host repository" in prompt
    assert "Root-owned follow-up" in prompt
    assert "absolute host paths" in prompt


def test_producer_prompt_uses_native_roles_and_retains_review_and_repair_contract():
    prompt = build_producer_prompt("Implement the accepted behavior")
    assert "provider-native /boost" in prompt
    assert "provider-managed roles" in prompt
    assert "every accepted open cause group and reproduction case" in prompt
    assert "description, evidence refs, rationale, and closure criterion" in prompt
    assert "same reproduction before implementation and after repair" in prompt
    assert "Do not weaken, skip, conditionally bypass" in prompt
    assert "record UNAVAILABLE" in prompt
    assert "current invocation's own acknowledged finish independently of history" in prompt
    assert "Manage native delegation using the provider's own mechanisms" in prompt
    assert "Source path: .claude/skills/review-guidelines/SKILL.md" in prompt
    assert "Source path: .claude/skills/implementation-brake/SKILL.md" in prompt


def test_producer_prompt_names_authoritative_requirements_path_when_configured():
    prompt = build_producer_prompt("Implement", requirements_path="requirements/feature/requirements.md")
    assert "Authoritative requirements path: requirements/feature/requirements.md" in prompt
    assert "Read the complete accepted requirements directly from that file before work" in prompt
    assert "Pass this workspace-relative path to native Boost agents" in prompt
    assert "Do not paste its contents into child start instructions" in prompt


def test_producer_prompt_passes_contract_and_scope_to_native_agents():
    prompt = build_producer_prompt("Implement", scopes=("src/alpha", "tests/alpha"))
    assert 'Task allowed paths (workspace-relative): ["src/alpha", "tests/alpha"]' in prompt
    assert "Give every native Boost agent the exact task allowed paths" in prompt
    assert "pass the accepted requirements in the Goal only if they are under about 8 KB" in prompt
    assert "every fresh, resumed, repair or handoff invocation" in prompt


def test_simple_workflow_exposes_no_current_work_finalizer_interface():
    parameters = inspect.signature(SimpleHarnessWorkflow).parameters

    assert "finalizer" not in parameters
    assert not hasattr(workflow_module, "Finalizer")


def test_workflow_uses_agy_internal_review_then_stops_frozen(tmp_path):
    calls: list[str] = []
    store = RoundStateStore(tmp_path / "round-1", round_number=1)

    def producer(prompt: str, conversation_id: str | None) -> FrozenSubmission:
        calls.append("agy")
        assert store.load().phase == "PRODUCING"
        assert "provider-native /boost" in prompt
        assert conversation_id is None
        return FrozenSubmission(
            candidate_path="candidate",
            candidate_digest=DIGEST,
            conversation_id="agy-1",
            finish=_finish(),
        )

    workflow = SimpleHarnessWorkflow(producer=producer)
    state = workflow.produce(
        store=store,
        goal="Implement the accepted behavior",
        scope_digest=SCOPE,
        predecessor_digest=None,
    )

    assert calls == ["agy"]
    assert state.phase == "FROZEN"


def test_current_work_without_finish_does_not_freeze_or_finalize(tmp_path):
    calls: list[tuple[str, str | None]] = []
    store = RoundStateStore(tmp_path / "round-1", round_number=1)

    def producer(prompt: str, conversation_id: str | None) -> FrozenSubmission:
        calls.append(("agy", conversation_id))
        return FrozenSubmission("candidate", DIGEST, "agy-1", None)

    workflow = SimpleHarnessWorkflow(producer=producer)
    with pytest.raises(Exception, match="current WORK finish"):
        workflow.produce(
            store=store,
            goal="Implement the accepted behavior",
            scope_digest=SCOPE,
            predecessor_digest=None,
        )

    assert calls == [("agy", None)]
    state = store.load()
    assert state.phase == "PRODUCING"
    assert state.candidate_digest is None
    assert state.review_generation == 0


def test_internal_quality_report_preserved_on_frozen_candidate(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    incomplete = FinishResult("work pending", (), (), False, ("internal blocker",))
    workflow = SimpleHarnessWorkflow(
        producer=lambda *_args: FrozenSubmission(
            "candidate", DIGEST, "agy-1", incomplete
        )
    )

    state = workflow.produce(store=store, goal="Implement the accepted behavior",
                             scope_digest=SCOPE, predecessor_digest=None)
    assert state.phase == "FROZEN"
    assert state.finish == incomplete


def test_repair_packet_contains_only_admitted_blocking_findings_and_same_conversation(tmp_path):
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    store.create(conversation_id="agy-1", scope_digest=SCOPE, predecessor_digest=None)
    store.freeze(candidate_digest=DIGEST, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(
        claude_findings(
            _finding("F-1"),
            _finding("F-2"),
        )
    )
    state = store.record_finding_decision(
        decisions=(
            FindingDecision(
                "F-1", "UPHOLD", True,
                rationale="Requirement violation confirmed.",
                closure_criterion="Focused reconnect test passes.",
            ),
            FindingDecision("F-2", "REJECT", False),
        ),
    )

    packet = SimpleHarnessWorkflow.build_repair_packet(store, state)
    assert packet.conversation_id == "agy-1"
    assert packet.predecessor_digest == DIGEST
    assert packet.finding_ids == ("F-1",)
    assert packet.obligations[0].description == "Actionable defect F-1"
    assert packet.obligations[0].evidence_refs == ("tests::F-1",)


def test_pending_safety_decision_preserves_producing_state_without_failure(tmp_path):
    from claude_agy_teamwork.workflow import SafetyDecisionPending
    store = RoundStateStore(tmp_path / "round-1", round_number=1)
    def producer(*_args):
        raise SafetyDecisionPending("snapshot observation needs TO decision")
    state = SimpleHarnessWorkflow(producer=producer).produce(
        store=store, goal="goal", scope_digest=SCOPE, predecessor_digest=None)
    assert state.phase == "PRODUCING"
    assert state.active_operation is None
    assert state.finish is None


def test_workflow_publishes_finish_in_the_first_frozen_write(tmp_path, monkeypatch):
    store = RoundStateStore(tmp_path / 'round-1', round_number=1)
    writes = []
    write = store._write_state
    def observe(state):
        writes.append(state)
        return write(state)
    monkeypatch.setattr(store, '_write_state', observe)
    workflow = SimpleHarnessWorkflow(producer=lambda *_: FrozenSubmission('candidate', DIGEST, 'agy-1', _finish()))
    state = workflow.produce(store=store, goal='Goal', scope_digest=SCOPE, predecessor_digest=None)
    assert [item.phase for item in writes] == ['PRODUCING', 'FROZEN']
    assert writes[-1].finish == _finish()
    assert store.load() == state


def test_producer_selected_source_paths_and_scope_are_delivered():
    paths = ('requirements/x/requirements.md', 'requirements/x/User Intent.md', 'requirements/x/root-dispatch.md')
    prompt = build_producer_prompt('goal', requirements_path=paths[0], task_source_paths=paths, scopes=('requirements',))
    assert all(path in prompt for path in paths)
    assert 'fresh independent current full-source review' in prompt
    assert 'Report material conflicts' in prompt
    assert 'Sources do not expand modification scopes' in prompt
