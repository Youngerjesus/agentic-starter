from __future__ import annotations

import json
from pathlib import Path

import pytest

from claude_agy_teamwork.engine import AgyExecutionResult, EngineExecutionError
from tests.test_prepare_repair import _repair_ready
from tests.test_simple_engine import _finish


def _prepared(tmp_path):
    engine, config, prior, calls = _repair_ready(tmp_path, finding_ids=tuple(f"F-{n}" for n in range(54)))
    prepared = engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)
    engine.reframe("task", directive="Repair the complete accepted outcome", finding_outcomes={fid: f"Outcome {fid}" for fid in prepared.open_blocking_findings})
    live = Path(config["canonical_workspace_path"])
    (live / "value.txt").write_text("partial failed work")
    state = engine.status("task")
    return engine, config, prior, state, calls


def _bindings(engine, state):
    return dict(expected_round=state.round_number, expected_revision=state.revision,
                expected_conversation=state.conversation_id, predecessor_digest=state.predecessor_digest,
                live_workspace_digest=engine._candidate_digest(Path(engine._config("task")["canonical_workspace_path"])))


def test_prepare_handoff_preserves_reframe_and_obligations_and_resumes_new_work(tmp_path, monkeypatch):
    engine, config, prior, state, calls = _prepared(tmp_path)
    # Provider inventory has its own real-record tests; this fixture uses a fake executor.
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None, raising=False)
    store = engine._store("task", state.round_number)
    reframe_path = store.round_dir / "production-reframe.json"
    reframe_bytes = reframe_path.read_bytes()
    prior_bytes = engine._store("task", prior.round_number).state_path.read_bytes()
    prepared = engine.prepare_handoff("task", **_bindings(engine, state))
    assert prepared.phase == "PRODUCING"
    assert prepared.round_number == state.round_number
    assert prepared.conversation_id is None
    assert prepared.handoff_from_conversation_id == state.conversation_id
    assert prepared.repair_obligations == state.repair_obligations
    assert prepared.completed_review_digests == state.completed_review_digests
    assert prepared.production_reframe_ref == state.production_reframe_ref
    assert calls == ["WORK"]
    assert reframe_path.read_bytes() == reframe_bytes
    assert engine._store("task", prior.round_number).state_path.read_bytes() == prior_bytes

    def successor(kind, prompt, cwd, conversation_id, observe):
        assert kind == "WORK" and conversation_id is None
        assert "native Boost workflow" in prompt
        assert "Repair the complete accepted outcome" in prompt
        for fid in state.open_blocking_findings:
            assert f"Outcome {fid}" in prompt
        observe("agy-successor")
        (cwd / "value.txt").write_text("repaired by successor")
        return AgyExecutionResult(_finish(), "agy-successor")

    engine.agy_executor = successor
    frozen = engine.run("task")
    assert frozen.phase == "FROZEN" and frozen.conversation_id == "agy-successor"
    assert frozen.repair_obligations == state.repair_obligations
    assert engine._config("task")["conversation_id"] == "agy-successor"
    assert reframe_path.read_bytes() == reframe_bytes


@pytest.mark.parametrize("field,value", [
    ("expected_round", 99), ("expected_revision", 99),
    ("expected_conversation", "stale"), ("predecessor_digest", "e" * 64),
    ("live_workspace_digest", "e" * 64),
])
def test_handoff_rejects_stale_input_without_mutation(tmp_path, monkeypatch, field, value):
    engine, _, _, state, calls = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    store = engine._store("task", state.round_number)
    before = store.state_path.read_bytes()
    args = _bindings(engine, state)
    args[field] = value
    with pytest.raises(EngineExecutionError):
        engine.prepare_handoff("task", **args)
    assert store.state_path.read_bytes() == before
    assert calls == ["WORK"]


@pytest.mark.parametrize("mutation", ["history", "obligation", "task_conversation", "goal", "scope", "snapshot", "active"])
def test_handoff_rejects_lineage_drift(tmp_path, monkeypatch, mutation):
    engine, _, prior, state, calls = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    args = _bindings(engine, state)
    store = engine._store("task", state.round_number)
    path = store.state_path
    if mutation in {"task_conversation", "goal", "scope"}:
        path = engine._task_dir("task") / "task.json"
    data = json.loads(path.read_text())
    if mutation == "history": data["completed_review_digests"] = ["e" * 64]
    elif mutation == "obligation": data["repair_obligations"][0]["closure_criterion"] = "weakened"
    elif mutation == "task_conversation": data["conversation_id"] = "unrelated"
    elif mutation == "goal": data["goal"] = "different outcome"
    elif mutation == "scope": data["scopes"] = ["other.txt"]
    elif mutation == "active": data["active_operation"] = dict(kind="WORK", status="RUNNING", attempt_id="live", error=None)
    elif mutation == "snapshot":
        target = Path(prior.candidate_path) / "value.txt"
        target.chmod(0o644)
        target.write_text("changed snapshot")
    if mutation != "snapshot": path.write_text(json.dumps(data))
    before = store.state_path.read_bytes()
    from claude_agy_teamwork.round_state import RoundStateError
    with pytest.raises((EngineExecutionError, RoundStateError)):
        engine.prepare_handoff("task", **args)
    assert store.state_path.read_bytes() == before
    assert calls == ["WORK"]


@pytest.mark.parametrize("artifact", ["claude-review.json", "finding-decision.json", "snapshots"])
def test_handoff_rejects_unbound_partial_publication(tmp_path, monkeypatch, artifact):
    engine, _, _, state, _ = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    path = engine._store("task", state.round_number).round_dir / artifact
    if artifact == "snapshots": path.mkdir()
    else: path.write_text("{}")
    with pytest.raises(EngineExecutionError, match="partial publication"):
        engine.prepare_handoff("task", **_bindings(engine, state))


def test_prepare_replay_and_successor_init_failure_resume_exact_conversation(tmp_path, monkeypatch):
    engine, _, _, state, _ = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    args = _bindings(engine, state)
    first = engine.prepare_handoff("task", **args)
    assert engine.prepare_handoff("task", **args) == first
    seen = []

    def interrupted(kind, prompt, cwd, conversation_id, observe):
        seen.append(conversation_id)
        observe("agy-new")
        (cwd / "value.txt").write_text("more partial work")
        raise RuntimeError("provider interrupted after init")

    engine.agy_executor = interrupted
    with pytest.raises(RuntimeError): engine.run("task")
    bound = engine.status("task")
    assert bound.conversation_id == "agy-new" and bound.active_operation is None
    assert engine.prepare_handoff("task", **args) == bound
    with pytest.raises(EngineExecutionError, match="stale"):
        engine.prepare_handoff("task", **_bindings(engine, bound))
    with pytest.raises(RuntimeError): engine.run("task")
    assert seen == [None, "agy-new"]


def test_unknown_pre_init_dispatch_is_reserved_and_not_retried(tmp_path, monkeypatch):
    engine, _, _, state, _ = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    args = _bindings(engine, state)
    engine.prepare_handoff("task", **args)
    calls = []
    def interrupted(*_):
        calls.append("WORK")
        raise RuntimeError("lost init")
    engine.agy_executor = interrupted
    with pytest.raises(RuntimeError): engine.run("task")
    assert engine.status("task").active_operation.kind == "HANDOFF_START"
    with pytest.raises(EngineExecutionError, match="unknown"): engine.run("task")
    with pytest.raises(EngineExecutionError): engine.prepare_handoff("task", **args)
    assert calls == ["WORK"]


def test_old_conversation_is_rejected_before_snapshot(tmp_path, monkeypatch):
    engine, _, _, state, _ = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    engine.prepare_handoff("task", **_bindings(engine, state))
    def stale(kind, prompt, cwd, conversation_id, observe):
        observe(state.conversation_id)
    engine.agy_executor = stale
    with pytest.raises(EngineExecutionError, match="reused predecessor"): engine.run("task")
    assert engine.status("task").candidate_digest is None


@pytest.mark.parametrize("moment", ["prepare", "resume"])
def test_live_provider_blocks_handoff_or_dispatch(tmp_path, monkeypatch, moment):
    engine, _, _, state, calls = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    args = _bindings(engine, state)
    if moment == "resume": engine.prepare_handoff("task", **args)
    def live(*_): raise EngineExecutionError("provider still live")
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", live)
    with pytest.raises(EngineExecutionError, match="still live"):
        if moment == "prepare": engine.prepare_handoff("task", **args)
        else: engine.run("task")
    assert calls == ["WORK"]


def test_legacy_reframe_is_kept_and_validated_in_original_revision(tmp_path, monkeypatch):
    import hashlib
    engine, _, _, state, _ = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    store = engine._store("task", state.round_number)
    reframe = store.round_dir / "production-reframe.json"
    data = json.loads(reframe.read_text())
    del data["goal_digest"]
    del data["review_history_digest"]
    reframe.write_text(json.dumps(data))
    payload = json.loads(store.state_path.read_text())
    payload["production_reframe_ref"]["digest"] = hashlib.sha256(reframe.read_bytes()).hexdigest()
    store.state_path.write_text(json.dumps(payload))
    state = engine.status("task")
    before = reframe.read_bytes()
    engine.prepare_handoff("task", **_bindings(engine, state))
    def successor(kind, prompt, cwd, conversation_id, observe):
        observe("new")
        raise RuntimeError("after init")
    engine.agy_executor = successor
    with pytest.raises(RuntimeError): engine.run("task")
    with pytest.raises(RuntimeError): engine.run("task")
    assert reframe.read_bytes() == before


def test_handoff_cli_requires_all_expected_bindings():
    from claude_agy_teamwork.cli import build_parser
    parser = build_parser()
    with pytest.raises(SystemExit): parser.parse_args(["prepare-handoff", "--task-id", "task"])
    args = parser.parse_args(["prepare-handoff", "--task-id", "task", "--expected-round", "15",
        "--expected-revision", "2", "--expected-conversation", "old", "--predecessor-digest", "a" * 64,
        "--live-workspace-digest", "b" * 64])
    assert args.expected_round == 15 and args.expected_revision == 2


def test_handoff_full_round_remains_valid_predecessor_for_next_repair(tmp_path, monkeypatch):
    from tests.review_fixtures import claude_pass
    from claude_agy_teamwork.round_state import FindingDecision
    engine, _, _, state, _ = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    engine.prepare_handoff("task", **_bindings(engine, state))
    def successor(kind, prompt, cwd, conversation_id, observe):
        observe("agy-new")
        (cwd / "value.txt").write_text("candidate by new conversation")
        return AgyExecutionResult(_finish(), "agy-new")
    engine.agy_executor = successor
    frozen = engine.run("task")
    engine.import_review("task", review=claude_pass(candidate_digest=frozen.candidate_digest))
    settled = engine.decide("task", decisions=tuple(
        FindingDecision(fid, "CARRY", True) for fid in state.open_blocking_findings))
    assert settled.phase == "REPAIR_REQUIRED"
    next_round = engine.prepare_repair("task", predecessor_digest=settled.candidate_digest)
    assert next_round.round_number == state.round_number + 1
    assert next_round.conversation_id == "agy-new"
    assert next_round.production_handoff is None
    assert next_round.repair_obligations == state.repair_obligations


def test_handoff_engine_checks_real_bound_receipts(tmp_path, monkeypatch):
    from tests.test_handoff_quiescence import attempt
    from claude_agy_teamwork import execution_unit
    engine, config, _, state, _ = _prepared(tmp_path)
    root = engine._task_dir("task") / "provider-evidence"
    root.mkdir()
    attempt((root, Path(config["canonical_workspace_path"])))
    monkeypatch.setattr(execution_unit.PosixProcessObserver, "snapshot", lambda *_a, **_kw: ())
    engine.prepare_handoff("task", **_bindings(engine, state))
    assert engine.status("task").conversation_id is None


def test_handoff_rejects_provider_authority_and_canonical_cwd(tmp_path, monkeypatch):
    engine, config, _, state, _ = _prepared(tmp_path)
    args = _bindings(engine, state)
    monkeypatch.setenv("CLAUDE_AGY_PROVIDER_CONTEXT", "1")
    with pytest.raises(EngineExecutionError, match="provider invocation"):
        engine.prepare_handoff("task", **args)
    monkeypatch.delenv("CLAUDE_AGY_PROVIDER_CONTEXT")
    monkeypatch.chdir(config["canonical_workspace_path"])
    with pytest.raises(EngineExecutionError, match="canonical workspace"):
        engine.prepare_handoff("task", **args)


def test_pending_workspace_drift_blocks_dispatch(tmp_path, monkeypatch):
    engine, config, _, state, calls = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    engine.prepare_handoff("task", **_bindings(engine, state))
    (Path(config["canonical_workspace_path"]) / "value.txt").write_text("unexplained edit")
    with pytest.raises(EngineExecutionError, match="live workspace drifted"):
        engine.run("task")
    assert calls == ["WORK"]


def test_task_binding_crash_resumes_durable_successor(tmp_path, monkeypatch):
    engine, _, _, state, _ = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    engine.prepare_handoff("task", **_bindings(engine, state))
    bind = engine._bind_task_conversation
    def crash(*_a, **_kw): raise RuntimeError("task binding write interrupted")
    monkeypatch.setattr(engine, "_bind_task_conversation", crash)
    def successor(kind, prompt, cwd, conversation_id, observe):
        observe("agy-new")
        raise RuntimeError("work failed")
    engine.agy_executor = successor
    with pytest.raises(RuntimeError, match="task binding"): engine.run("task")
    assert engine.status("task").conversation_id == "agy-new"
    assert engine._config("task")["conversation_id"] == state.conversation_id
    monkeypatch.setattr(engine, "_bind_task_conversation", bind)
    with pytest.raises(RuntimeError, match="work failed"): engine.run("task")
    assert engine._config("task")["conversation_id"] == "agy-new"


def test_partial_publication_after_prepare_blocks_resume(tmp_path, monkeypatch):
    engine, _, _, state, calls = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    engine.prepare_handoff("task", **_bindings(engine, state))
    store = engine._store("task", state.round_number)
    (store.round_dir / "claude-review.json").write_text("{}")
    with pytest.raises(EngineExecutionError, match="partial publication"):
        engine.run("task")
    assert calls == ["WORK"]


def test_reframe_after_handoff_cannot_create_unbound_evidence(tmp_path, monkeypatch):
    engine, config, prior, _ = _repair_ready(tmp_path)
    state = engine.prepare_repair("task", predecessor_digest=prior.candidate_digest)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    engine.prepare_handoff("task", **_bindings(engine, state))
    def init_only(kind, prompt, cwd, conversation_id, observe):
        observe("agy-new")
        raise RuntimeError("failed work")
    engine.agy_executor = init_only
    with pytest.raises(RuntimeError): engine.run("task")
    with pytest.raises(EngineExecutionError, match="handoff"):
        engine.reframe("task", directive="changed", finding_outcomes={"F-1": "new outcome"})
    store = engine._store("task", state.round_number)
    assert not (store.round_dir / "production-reframe.json").exists()


def test_successor_same_candidate_submits_without_premature_progress(tmp_path, monkeypatch):
    engine, config, prior, state, _ = _prepared(tmp_path)
    monkeypatch.setattr(engine, "_assert_handoff_quiescent", lambda *_: None)
    engine.prepare_handoff("task", **_bindings(engine, state))
    seen = []
    def successor(kind, prompt, cwd, conversation_id, observe):
        seen.append(conversation_id)
        observe("new")
        (cwd / "value.txt").write_text("first" if len(seen) == 1 else "fixed")
        return AgyExecutionResult(_finish(), "new")
    engine.agy_executor = successor
    frozen = engine.run("task")
    assert seen == [None] and frozen.phase == "FROZEN"
    assert frozen.candidate_digest == prior.candidate_digest
    assert frozen.claude_review_ref is None
    assert frozen.review_generation == state.review_generation
    assert frozen.active_operation is None
    assert engine._config("task")["diagnostics"]
