from __future__ import annotations

import json
from pathlib import Path

import pytest

from claude_agy_teamwork.engine import AgyExecutionResult, EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.round_state import FindingDecision, RoundStateError
from tests.review_fixtures import claude_findings
from tests.test_simple_engine import _finish


def _repair_ready(tmp_path: Path, *, finding_ids: tuple[str, ...] = ("F-1",), handoff: bool = False):
    host = tmp_path / "host"
    host.mkdir()
    calls: list[str] = []

    def project(_host, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(kind, _prompt, cwd, conversation_id, observe):
        calls.append(kind)
        bound = conversation_id or ("agy-two" if handoff and len(calls) > 1 else "agy-one")
        observe(bound)
        (cwd / "value.txt").write_text("first" if len(calls) % 2 else "second", encoding="utf-8")
        return AgyExecutionResult(_finish(), bound)

    engine = SimpleHarnessEngine(host, agy_executor=agy, projector=project)
    config = engine.init_task("task", goal="Repair value", scopes=("value.txt",))
    frozen = engine.run("task")
    reviewed = engine.import_review("task", review=claude_findings(*({
        "finding_id": finding_id, "status": "NEW", "severity": "major",
        "description": f"{finding_id} needs repair", "evidence_refs": ["value.txt"],
    } for finding_id in finding_ids), candidate_digest=frozen.candidate_digest or ""))
    ready = engine.decide("task", decisions=tuple(FindingDecision(
        finding_id, "UPHOLD", True, rationale=f"{finding_id} is wrong",
        closure_criterion=f"{finding_id} is corrected",
    ) for finding_id in finding_ids))
    assert reviewed.phase == "REVIEWED" and ready.phase == "REPAIR_REQUIRED"
    return engine, config, ready, calls


def test_prepare_repair_accepts_reviewed_settled_conversation_handoff(tmp_path):
    engine, config, first, calls = _repair_ready(tmp_path, handoff=True)
    second = engine.run("task", new_conversation=True)
    assert second.conversation_id == "agy-two"
    assert second.handoff_from_conversation_id == first.conversation_id
    assert second.predecessor_digest == first.candidate_digest
    assert engine._config("task")["conversation_id"] == "agy-two"
    engine.import_review("task", review=claude_findings({
        "finding_id": "F-2", "status": "NEW", "severity": "major",
        "description": "Second value needs repair", "evidence_refs": ["value.txt"],
    }, candidate_digest=second.candidate_digest or ""))
    prior = engine.decide("task", decisions=(
        FindingDecision("F-1", "CARRY", True),
        FindingDecision("F-2", "UPHOLD", True, rationale="Second value is wrong",
                        closure_criterion="Third value is present"),
    ))
    assert prior.completed_review_digests == (first.candidate_digest, second.candidate_digest)

    prepared = engine.prepare_repair("task", predecessor_digest=second.candidate_digest)
    assert prepared.phase == "PRODUCING" and prepared.round_number == 3
    assert prepared.conversation_id == "agy-two"
    assert prepared.handoff_from_conversation_id is None
    assert prepared.completed_review_digests == prior.completed_review_digests
    assert calls == ["WORK", "WORK"]


def test_prepare_repair_handoff_rejects_tampered_historical_conversation(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path, handoff=True)
    second = engine.run("task", new_conversation=True)
    engine.import_review("task", review=claude_findings({
        "finding_id": "F-2", "status": "NEW", "severity": "major",
        "description": "Second value needs repair", "evidence_refs": ["value.txt"],
    }, candidate_digest=second.candidate_digest or ""))
    engine.decide("task", decisions=(
        FindingDecision("F-1", "CARRY", True),
        FindingDecision("F-2", "UPHOLD", True, rationale="Second value is wrong",
                        closure_criterion="Third value is present"),
    ))
    path = engine._store("task", 1).state_path
    data = json.loads(path.read_text(encoding="utf-8"))
    data["conversation_id"] = "tampered-first-conversation"
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(EngineExecutionError, match="handoff"):
        engine.prepare_repair("task", predecessor_digest=second.candidate_digest)
    assert engine._round_numbers("task") == [1, 2]


@pytest.mark.parametrize("marker", ("wrong-predecessor", "agy-two"))
def test_prepare_repair_handoff_rejects_marker_drift(tmp_path, marker):
    engine, _, _, _ = _repair_ready(tmp_path, handoff=True)
    second = engine.run("task", new_conversation=True)
    engine.import_review("task", review=claude_findings({
        "finding_id": "F-2", "status": "NEW", "severity": "major",
        "description": "Second value needs repair", "evidence_refs": ["value.txt"],
    }, candidate_digest=second.candidate_digest or ""))
    engine.decide("task", decisions=(
        FindingDecision("F-1", "CARRY", True),
        FindingDecision("F-2", "UPHOLD", True, rationale="Second value is wrong",
                        closure_criterion="Third value is present"),
    ))
    path = engine._store("task", 2).state_path
    data = json.loads(path.read_text(encoding="utf-8"))
    data["handoff_from_conversation_id"] = marker
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises((EngineExecutionError, RoundStateError), match="handoff"):
        engine.prepare_repair("task", predecessor_digest=second.candidate_digest)
    assert engine._round_numbers("task") == [1, 2]


def test_interrupted_handoff_rejects_unrelated_task_conversation(tmp_path):
    engine, _, _, _ = _repair_ready(tmp_path, handoff=True)

    def interrupted(_kind, _prompt, _cwd, _conversation_id, observe):
        observe("agy-two")
        raise RuntimeError("provider interrupted")

    engine.agy_executor = interrupted
    with pytest.raises(RuntimeError, match="provider interrupted"):
        engine.run("task", new_conversation=True)
    path = engine._task_dir("task") / "task.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["conversation_id"] = "unrelated-conversation"
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(EngineExecutionError, match="handoff predecessor binding drifted"):
        engine.run("task")


@pytest.mark.parametrize("mutation", ("predecessor", "current_conversation", "review_history"))
def test_prepare_repair_handoff_rejects_lineage_drift(tmp_path, mutation):
    engine, _, first, _ = _repair_ready(tmp_path, handoff=True)
    second = engine.run("task", new_conversation=True)
    engine.import_review("task", review=claude_findings({
        "finding_id": "F-2", "status": "NEW", "severity": "major",
        "description": "Second value needs repair", "evidence_refs": ["value.txt"],
    }, candidate_digest=second.candidate_digest or ""))
    engine.decide("task", decisions=(
        FindingDecision("F-1", "CARRY", True),
        FindingDecision("F-2", "UPHOLD", True, rationale="Second value is wrong",
                        closure_criterion="Third value is present"),
    ))
    path = engine._store("task", 2).state_path
    data = json.loads(path.read_text(encoding="utf-8"))
    if mutation == "predecessor":
        data["predecessor_digest"] = "e" * 64
    elif mutation == "current_conversation":
        data["conversation_id"] = first.conversation_id
    else:
        data["completed_review_digests"] = [second.candidate_digest, first.candidate_digest]
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(EngineExecutionError):
        engine.prepare_repair("task", predecessor_digest=second.candidate_digest)
    assert engine._round_numbers("task") == [1, 2]


def test_prepare_repair_is_idle_exact_and_replayable(tmp_path):
    engine, config, prior, calls = _repair_ready(tmp_path)
    before = len(calls)
    prepared = engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)
    replay = engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)

    assert replay == prepared
    assert prepared.phase == "PRODUCING" and prepared.round_number == 2
    assert prepared.revision == 1 and prepared.active_operation is None
    assert prepared.candidate_digest is None and prepared.candidate_path is None
    assert prepared.finish is None and prepared.claude_review_ref is None
    assert prepared.conversation_id == prior.conversation_id == engine._config("task")["conversation_id"]
    assert prepared.predecessor_digest == prior.candidate_digest
    assert prepared.scope_digest == prior.scope_digest
    assert prepared.completed_review_digests == prior.completed_review_digests
    assert prepared.open_blocking_findings == prior.open_blocking_findings
    assert prepared.repair_obligations == prior.repair_obligations
    assert len(calls) == before
    assert not (engine._task_dir("task") / "rounds" / "round-2" / "snapshots").exists()
    frozen = engine.run("task")
    assert frozen.phase == "FROZEN" and frozen.round_number == prepared.round_number
    assert frozen.conversation_id == prepared.conversation_id
    assert calls == ["WORK", "WORK"]


@pytest.mark.parametrize("mutation", ("stale", "live-drift", "conversation", "scope", "history", "obligation"))
def test_prepare_repair_fails_closed_on_binding_drift(tmp_path, mutation):
    engine, config, prior, calls = _repair_ready(tmp_path)
    predecessor = prior.candidate_digest
    if mutation == "stale":
        predecessor = "0" * 64
    elif mutation == "live-drift":
        (Path(config["canonical_workspace_path"]) / "value.txt").write_text("drift", encoding="utf-8")
    elif mutation == "conversation":
        path = engine._task_dir("task") / "task.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["conversation_id"] = "other"
        path.write_text(json.dumps(data), encoding="utf-8")
    else:
        path = engine._store("task", 1).state_path
        data = json.loads(path.read_text(encoding="utf-8"))
        if mutation == "scope":
            data["scope_digest"] = "f" * 64
        elif mutation == "history":
            data["completed_review_digests"] = ["e" * 64]
        else:
            data["repair_obligations"][0]["closure_criterion"] = "tampered"
        path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(EngineExecutionError):
        engine.prepare_repair("task", predecessor_digest=predecessor)
    assert engine._round_numbers("task") == [1]
    assert calls == ["WORK"]


def test_prepare_repair_rejects_dropped_blocking_decision(tmp_path):
    engine, _, prior, _ = _repair_ready(tmp_path, finding_ids=("F-1", "F-2"))
    path = engine._store("task", 1).state_path
    data = json.loads(path.read_text(encoding="utf-8"))
    data["open_blocking_findings"] = ["F-1"]
    data["repair_obligations"] = data["repair_obligations"][:1]
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(EngineExecutionError, match="repair obligation decision binding"):
        engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)
    assert engine._round_numbers("task") == [1]


@pytest.mark.parametrize("mutation", ("reverse", "prefix"))
def test_prepare_repair_rejects_review_history_lineage_drift(tmp_path, mutation):
    engine, _, first, _ = _repair_ready(tmp_path)
    second = engine.run("task")
    engine.import_review("task", review=claude_findings({
        "finding_id": "F-2", "status": "NEW", "severity": "major",
        "description": "Second value needs repair", "evidence_refs": ["value.txt"],
    }, candidate_digest=second.candidate_digest or ""))
    prior = engine.decide("task", decisions=(
        FindingDecision("F-1", "CARRY", True),
        FindingDecision("F-2", "UPHOLD", True, rationale="Second value is wrong",
                        closure_criterion="Third value is present"),
    ))
    assert prior.completed_review_digests == (first.candidate_digest, second.candidate_digest)
    path = engine._store("task", 2).state_path
    data = json.loads(path.read_text(encoding="utf-8"))
    if mutation == "reverse":
        data["completed_review_digests"].reverse()
    else:
        data["completed_review_digests"][0] = "e" * 64
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(EngineExecutionError, match="review history"):
        engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)
    assert engine._round_numbers("task") == [1, 2]


def test_prepare_repair_accepts_reviewed_digest_reuse_without_new_generation(tmp_path):
    engine, _, first, _ = _repair_ready(tmp_path)
    second = engine.run("task")
    engine.import_review("task", review=claude_findings({
        "finding_id": "F-2", "status": "NEW", "severity": "major",
        "description": "Second value needs repair", "evidence_refs": ["value.txt"],
    }, candidate_digest=second.candidate_digest or ""))
    engine.decide("task", decisions=(
        FindingDecision("F-1", "CARRY", True),
        FindingDecision("F-2", "UPHOLD", True, rationale="Second value is wrong",
                        closure_criterion="Third value is present"),
    ))
    third = engine.run("task")
    assert third.candidate_digest == first.candidate_digest
    engine.import_review("task", review=claude_findings({
        "finding_id": "F-3", "status": "NEW", "severity": "major",
        "description": "Third value needs repair", "evidence_refs": ["value.txt"],
    }, candidate_digest=third.candidate_digest or ""))
    prior = engine.decide("task", decisions=(
        FindingDecision("F-1", "CARRY", True),
        FindingDecision("F-2", "CARRY", True),
        FindingDecision("F-3", "UPHOLD", True, rationale="Third value is wrong",
                        closure_criterion="Fourth value is present"),
    ))
    assert prior.completed_review_digests == (first.candidate_digest, second.candidate_digest)
    prepared = engine.prepare_repair("task", predecessor_digest=third.candidate_digest)
    assert prepared.round_number == 4
    assert prepared.completed_review_digests == prior.completed_review_digests


def test_prepare_repair_rejects_nonrepair_phase(tmp_path):
    host = tmp_path / "host"
    host.mkdir()
    def project(_host, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination
    engine = SimpleHarnessEngine(host, projector=project)
    engine.init_task("task", goal="Repair value", scopes=("value.txt",))
    with pytest.raises(EngineExecutionError, match="REPAIR_REQUIRED"):
        engine.prepare_repair("task", predecessor_digest="a" * 64)
    assert engine._round_numbers("task") == []


def test_prepare_repair_rejects_unresolved_provider(tmp_path, monkeypatch):
    engine, _, prior, calls = _repair_ready(tmp_path)
    monkeypatch.setattr(
        "claude_agy_teamwork.engine.find_unresolved_active_provider_registries",
        lambda _path: [object()],
    )
    with pytest.raises(EngineExecutionError, match="active provider"):
        engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)
    assert engine._round_numbers("task") == [1]
    assert calls == ["WORK"]


def test_prepare_repair_reframe_resume_uses_same_round(tmp_path):
    engine, _, prior, calls = _repair_ready(tmp_path)
    prepared = engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)
    reframed = engine.reframe("task", directive="Use a corrected value", finding_outcomes={
        "F-1": "Second value is present",
    })
    assert reframed.round_number == prepared.round_number
    with pytest.raises(EngineExecutionError):
        engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)
    assert calls == ["WORK"]
    frozen = engine.run("task")
    assert frozen.phase == "FROZEN" and frozen.round_number == prepared.round_number
    assert frozen.conversation_id == prior.conversation_id
    assert calls == ["WORK", "WORK"]
