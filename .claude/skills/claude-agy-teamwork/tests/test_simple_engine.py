from __future__ import annotations

import os
import json
import hashlib
import subprocess
import threading
import time
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from typing import Any

import pytest

pytestmark = pytest.mark.usefixtures("semantic_process_observer")

from claude_agy_teamwork.engine import (
    AgyExecutionResult,
    EngineExecutionError,
    SimpleHarnessEngine,
)
from tests.review_fixtures import claude_findings, claude_pass
from tests.linux_known_defects import skip_linux_orphan_attribution
from claude_agy_teamwork.round_state import (
    AuditExecutionResult,
    FinishResult,
    FindingArbiterResult,
    FindingDecision,
    RepairObligation,
    RoundStateError,
    RoundStateStore,
)
from claude_agy_teamwork.security import capture_candidate_identity, seal_tree_read_only
SRC_SCOPE_DIGEST = hashlib.sha256(json.dumps(["src"], separators=(",", ":")).encode()).hexdigest()


def _write_test_closure_receipt(
    evidence_dir: Path,
    unit_id: str = "audit-exec-1",
    quiescent: bool = True,
) -> Path:
    unit_dir = evidence_dir / "execution-unit"
    unit_dir.mkdir(parents=True, exist_ok=True)
    receipt_file = unit_dir / "execution-unit-closure.json"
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


def _make_audit_result(
    evidence_dir: Path,
    finding_id: str,
    execution_id: str = "audit-exec-1",
    disposition: str = "FINDINGS",
) -> AuditExecutionResult:
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "report.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(evidence_dir, unit_id=execution_id, quiescent=True)
    ev_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest
    findings = ({
        "finding_id": finding_id,
        "description": f"Audit finding {finding_id}",
        "violated_obligation": f"Obligation {finding_id}",
        "evidence_refs": [f"test::{finding_id}"],
    },) if disposition == "FINDINGS" else ()
    return AuditExecutionResult(
        execution_id=execution_id,
        evidence_path=str(evidence_dir),
        evidence_digest=ev_digest,
        disposition=disposition,
        findings=findings,
    )


@pytest.fixture(autouse=True)
def _restore_tmp_permissions(tmp_path):
    yield
    for directory, directories, files in os.walk(tmp_path, topdown=False):
        for name in files:
            (Path(directory) / name).chmod(0o600)
        for name in directories:
            (Path(directory) / name).chmod(0o700)
    tmp_path.chmod(0o700)


def _finish() -> FinishResult:
    return FinishResult(
        "Implemented and reviewed the requested behavior.",
        ("pytest -q",),
        ("tests passed",),
        True,
        (),
    )


def _teamwork_finish_payload(**overrides: Any) -> dict[str, Any]:
    payload = {
        "work_summary": "Implemented and independently reviewed the requested behavior.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
        "teamwork": {
            "implementation_worker_ids": ["worker-1"],
            "independent_reviewer_ids": ["reviewer-1"],
            "final_reviewer_id": "reviewer-1",
            "final_reviewer_verdict": "PASS",
        },
    }
    payload.update(overrides)
    return payload


def _teamwork_event_records(
    conversation_id: str,
    transcript_root: Path,
) -> list[dict[str, Any]]:
    def event(step_index: int, role: str, child_id: str, minute: int) -> dict[str, Any]:
        transcript = (
            transcript_root / child_id / ".system_generated" / "logs" / "transcript.jsonl"
        )
        transcript.parent.mkdir(parents=True)
        started_at = f"2026-09-22T01:0{minute}:00Z"
        finished_at = f"2026-09-22T01:0{minute + 1}:00Z"
        records: list[dict[str, Any]] = [
            {
                "step_index": 0,
                "source": "USER_EXPLICIT",
                "type": "USER_INPUT",
                "status": "DONE",
                "created_at": started_at,
                "content": f"Act as the assigned {role}.",
                "truncated_fields": [],
            }
        ]
        if role == "Review Orchestrator":
            verdict = json.dumps(
                {"role": role, "verdict": "PASS", "unresolved_blockers": []},
                separators=(",", ":"),
            )
            records.extend((
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": finished_at,
                    "tool_calls": [{
                        "name": "send_message",
                        "args": {
                            "Message": json.dumps(verdict),
                            "Recipient": json.dumps(conversation_id),
                        },
                    }],
                },
                {
                    "step_index": 2,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "DONE",
                    "created_at": finished_at,
                },
            ))
        records.extend(
            [
                {
                    "step_index": 3,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": finished_at,
                    "tool_calls": [{"name": "finish", "args": {}}],
                },
                {
                    "step_index": 4,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "DONE",
                    "created_at": finished_at,
                },
            ]
        )
        transcript.write_text(
            "\n".join(json.dumps(record) for record in records) + "\n",
            encoding="utf-8",
        )
        return {
            "event": "step_update",
            "step_update": {
                "conversation_id": conversation_id,
                "step_index": step_index,
                "step_type": "subagent",
                "state": "DONE",
                "tool_name": "invoke_subagent",
                "subagent_info": {
                    "subagents": [{
                        "type_name": "self",
                        "role": role,
                        "initial_prompt": f"Act as the assigned {role}.",
                        "conversation_id": child_id,
                        "log_uri": transcript.as_uri(),
                    }]
                },
            },
        }

    return [
        event(10, "Implementation Worker", "worker-1", 0),
        event(20, "Review Orchestrator", "reviewer-1", 2),
    ]


def _replace_snapshot_root_with_symlink(snapshot: Path, replacement: Path) -> None:
    snapshot.chmod(snapshot.stat().st_mode | 0o700)
    snapshot.rename(replacement)
    snapshot.symlink_to(replacement, target_is_directory=True)


def _seed_frozen_round(
    engine: SimpleHarnessEngine,
    task_id: str,
    *,
    conversation_id: str = "agy-1",
    value: str = "candidate",
):
    config = engine._config(task_id)
    live_workspace = Path(config["canonical_workspace_path"])
    target = live_workspace / "value.txt"
    target.chmod(0o600)
    target.write_text(value, encoding="utf-8")
    store = engine._store(task_id, 1)
    scope_digest = hashlib.sha256(
        json.dumps(config["scopes"], separators=(",", ":")).encode()
    ).hexdigest()
    store.create(
        conversation_id=conversation_id,
        scope_digest=scope_digest,
        predecessor_digest=None,
    )
    snapshot_path, snapshot_digest = engine._publish_snapshot(
        live_workspace,
        engine._task_dir(task_id) / "rounds" / "round-1" / "snapshots",
        tuple(config["scopes"]),
        identity_root="candidate",
    )
    return store.freeze(
        candidate_digest=snapshot_digest,
        candidate_path=str(snapshot_path),
        conversation_id=conversation_id,
    )


def test_init_persists_scoped_requirements_path_and_includes_it_in_work_prompt(tmp_path):
    workspace = tmp_path / "workspace"
    requirement = workspace / "requirements" / "feature" / "requirements.md"
    requirement.parent.mkdir(parents=True)
    requirement.write_text("# Requirement", encoding="utf-8")
    prompts: list[str] = []

    def agy(kind: str, prompt: str, cwd: Path, conversation_id: str | None, observe):
        prompts.append(prompt)
        observe(conversation_id or "agy-1")
        return AgyExecutionResult(_finish(), conversation_id or "agy-1")

    def project(source: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        shutil.copytree(source / "requirements", destination / "requirements")
        return destination

    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    config = engine.init_task(
        "task-1",
        goal="Implement it",
        scopes=("requirements",),
        requirements_path="requirements/feature/requirements.md",
    )

    assert config["requirements_path"] == "requirements/feature/requirements.md"
    engine.run("task-1")
    assert "Authoritative requirements path: requirements/feature/requirements.md" in prompts[0]
    assert 'Task allowed paths (workspace-relative): ["requirements"]' in prompts[0]


@pytest.mark.parametrize(
    ("requirements_path", "match"),
    [
        ("../requirements.md", "relative contained path"),
        ("outside/requirements.md", "within task scope"),
        ("requirements/missing.md", "regular file"),
        ("requirements", "regular file"),
    ],
)
def test_init_rejects_invalid_requirements_path(tmp_path, requirements_path, match):
    workspace = tmp_path / "workspace"
    (workspace / "requirements").mkdir(parents=True)
    engine = SimpleHarnessEngine(workspace)
    with pytest.raises(EngineExecutionError, match=match):
        engine.init_task(
            "task-1",
            goal="Implement it",
            scopes=("requirements",),
            requirements_path=requirements_path,
        )


def test_reinit_rejects_a_different_requirements_path_but_accepts_legacy_v2(tmp_path):
    workspace = tmp_path / "workspace"
    requirements = workspace / "requirements"
    requirements.mkdir(parents=True)
    (requirements / "one.md").write_text("one", encoding="utf-8")
    (requirements / "two.md").write_text("two", encoding="utf-8")

    def project(source: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        shutil.copytree(source / "requirements", destination / "requirements")
        return destination

    engine = SimpleHarnessEngine(workspace, projector=project)
    engine.init_task(
        "task-1", goal="Implement it", scopes=("requirements",),
        requirements_path="requirements/one.md",
    )

    with pytest.raises(EngineExecutionError, match="different configuration"):
        engine.init_task(
            "task-1", goal="Implement it", scopes=("requirements",),
            requirements_path="requirements/two.md",
        )

    legacy = engine.init_task("legacy", goal="Implement it", scopes=("requirements",))
    task_path = engine._task_dir("legacy") / "task.json"
    legacy.pop("requirements_path", None)
    task_path.write_text(json.dumps(legacy), encoding="utf-8")
    assert engine.init_task("legacy", goal="Implement it", scopes=("requirements",))["task_id"] == "legacy"


@pytest.mark.parametrize(
    ("new_conversation", "failure"),
    [(False, None), (True, None), (True, "pre_init"),
     (True, "split_binding"), (True, "same_id"), (False, "unexpected_id")],
)
def test_engine_imports_one_root_review_and_reuses_agy_conversation_for_repair(
    tmp_path, new_conversation, failure
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("before", encoding="utf-8")
    agy_conversations: list[str | None] = []
    agy_prompts: list[str] = []
    claude_calls: list[str] = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("before", encoding="utf-8")
        return destination

    def agy(kind: str, prompt: str, cwd: Path, conversation_id: str | None, observe):
        agy_conversations.append(conversation_id)
        agy_prompts.append(prompt)
        if len(agy_conversations) == 2 and failure == "pre_init":
            raise RuntimeError("provider failed before init")
        observed = (
            "agy-2" if len(agy_conversations) == 2 and failure == "unexpected_id"
            else conversation_id or (
                "agy-1" if len(agy_conversations) == 1 or failure == "same_id" else "agy-2"
            )
        )
        observe(observed)
        if len(agy_conversations) == 2 and failure == "split_binding":
            raise RuntimeError("provider failed after round binding")
        if kind == "WORK":
            target = cwd / "src" / "value.txt"
            target.chmod(0o600)
            target.write_text(f"generation-{len(agy_conversations)}", encoding="utf-8")
        return AgyExecutionResult(_finish(), observed)

    def claude(candidate_path: Path, candidate_digest: str, prompt: str):
        claude_calls.append(candidate_digest)
        if len(claude_calls) == 1:
            return claude_findings({
                "finding_id": "F-1",
                "status": "NEW",
                "severity": "major",
                "description": "Reconnect loses queued rows",
                "evidence_refs": ["tests/test_reconnect.py::test_queued_rows"],
            }, candidate_digest=candidate_digest)
        return claude_pass(candidate_digest=candidate_digest)

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-1", goal="Implement it", scopes=("src",))

    first = engine.run("task-1")
    assert first.phase == "FROZEN"
    first = engine.import_review(
        "task-1", review=claude(Path(first.candidate_path or ""), first.candidate_digest or "", "")
    )
    assert first.phase == "REVIEWED"
    decision = engine.decide(
        "task-1",
        decisions=(FindingDecision(
            "F-1", "UPHOLD", True,
            rationale="The failure reproduces on the frozen candidate.",
            closure_criterion="The queued-row reconnect test passes.",
        ),),
    )
    assert decision.phase == "REPAIR_REQUIRED"

    if failure == "same_id":
        with pytest.raises(EngineExecutionError, match="reused predecessor identity"):
            engine.run("task-1", new_conversation=True)
        assert engine.status("task-1").conversation_id is None
        return
    if failure == "unexpected_id":
        with pytest.raises(RoundStateError, match="conversation binding changed"):
            engine.run("task-1")
        assert engine.status("task-1").conversation_id == "agy-1"
        return

    if failure:
        with pytest.raises(RuntimeError, match="provider failed"):
            engine.run("task-1", new_conversation=True)
        producing = engine.status("task-1")
        assert producing is not None and producing.phase == "PRODUCING"
        assert producing.conversation_id == (
            None if failure == "pre_init" else "agy-2"
        )
        if failure == "split_binding":
            task_file = workspace / ".claude-agy-teamwork" / "task-1" / "task.json"
            task_config = json.loads(task_file.read_text(encoding="utf-8"))
            task_config["conversation_id"] = "agy-1"
            task_file.write_text(json.dumps(task_config), encoding="utf-8")
        second = engine.run("task-1")
    else:
        second = engine.run("task-1", new_conversation=new_conversation)
    assert second.phase == "FROZEN"
    second = engine.import_review(
        "task-1", review=claude(Path(second.candidate_path or ""), second.candidate_digest or "", "")
    )
    assert second.phase == "REVIEWED"
    clean = engine.decide(
        "task-1",
        decisions=(
            FindingDecision("F-1", "RESOLVED", False, ("Claude PASS and tests",)),
        ),
    )
    assert clean.phase == "CLEAN"
    expected_conversations = [None, None if new_conversation else "agy-1"]
    if failure:
        expected_conversations.append(None if failure == "pre_init" else "agy-2")
    assert agy_conversations == expected_conversations
    assert second.conversation_id == ("agy-2" if new_conversation else "agy-1")
    assert len(claude_calls) == 2
    assert "Reconnect loses queued rows" in agy_prompts[1]
    assert "tests/test_reconnect.py::test_queued_rows" in agy_prompts[1]
    assert "The queued-row reconnect test passes." in agy_prompts[1]


def test_new_conversation_rejected_before_settled_repair_boundary(tmp_path):
    workspace = tmp_path / "host"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("before", encoding="utf-8")
    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("before", encoding="utf-8")
        return destination

    engine = SimpleHarnessEngine(workspace, projector=project)
    engine.init_task("task-1", goal="Implement it", scopes=("src",))
    with pytest.raises(EngineExecutionError, match="settled REPAIR_REQUIRED"):
        engine.run("task-1", new_conversation=True)
    assert engine.status("task-1") is None


def test_initial_reframe_resumes_same_conversation_without_invented_findings(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    observed = {}

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("partial", encoding="utf-8")
        return destination

    def agy(kind: str, prompt: str, cwd: Path, conversation_id: str | None, observe):
        observed.update(kind=kind, prompt=prompt, conversation=conversation_id)
        assert (cwd / "value.txt").read_text(encoding="utf-8") == "partial"
        observe("agy-sticky")
        (cwd / "value.txt").write_text("completed", encoding="utf-8")
        return AgyExecutionResult(_finish(), "agy-sticky")

    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    config = engine.init_task("task-1", goal="Original goal", scopes=("value.txt",))
    engine._bind_task_conversation("task-1", "agy-sticky")
    canonical = Path(config["canonical_workspace_path"])
    provider_root = engine._task_dir("task-1") / "provider-evidence"
    provider_root.mkdir()
    before = engine._store("task-1", 1).create(
        conversation_id="agy-sticky",
        scope_digest=hashlib.sha256(
            json.dumps(["value.txt"], separators=(",", ":")).encode()
        ).hexdigest(), predecessor_digest=None,
    )
    directive = "Finish the internal stage; retain every external acceptance obligation."
    incomplete = provider_root / "work-incomplete" / "execution-unit"
    incomplete.mkdir(parents=True)
    with pytest.raises(EngineExecutionError, match="registry is missing"):
        engine.reframe("task-1", directive=directive, finding_outcomes={})
    assert engine.status("task-1") == before
    incomplete.rmdir()
    incomplete.parent.rmdir()
    reframed = engine.reframe("task-1", directive=directive, finding_outcomes={})
    assert reframed.round_number == before.round_number == 1
    assert reframed.conversation_id == before.conversation_id
    assert reframed.predecessor_digest is None
    assert reframed.completed_review_digests == ()
    assert reframed.open_blocking_findings == ()
    assert reframed.repair_obligations == ()
    assert engine.reframe("task-1", directive=directive, finding_outcomes={}) == reframed

    frozen = engine.run("task-1")
    assert frozen.phase == "FROZEN"
    assert frozen.round_number == 1
    assert observed["kind"] == "WORK"
    assert observed["conversation"] == "agy-sticky"
    assert directive in observed["prompt"]
    assert "Required admitted finding outcomes" in observed["prompt"]


def test_reframe_supersedes_mechanism_prompt_without_changing_round_identity(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    captured: dict[str, Any] = {}

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("generation-6", encoding="utf-8")
        return destination

    def agy(kind: str, prompt: str, cwd: Path, conversation_id: str | None, observe):
        captured.update(kind=kind, prompt=prompt, cwd=cwd, conversation=conversation_id)
        assert conversation_id == "agy-sticky"
        observe(conversation_id)
        target = cwd / "value.txt"
        target.chmod(0o600)
        target.write_text("generation-7", encoding="utf-8")
        return AgyExecutionResult(_finish(), conversation_id)

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    config = engine.init_task("task-1", goal="Original goal", scopes=("value.txt",))
    engine._bind_task_conversation("task-1", "agy-sticky")
    canonical = Path(config["canonical_workspace_path"])
    predecessor = engine._candidate_digest(canonical)
    old = RepairObligation(
        finding_id="F-001",
        description="Build a public sandbox registration classifier.",
        evidence_refs=("review::F-001",),
        rationale="Old mechanism prescription.",
        closure_criterion="Run the post-PASS meta verifier.",
    )
    before = engine._store("task-1", 7).create(
        conversation_id="agy-sticky",
        scope_digest=hashlib.sha256(
            json.dumps(["value.txt"], separators=(",", ":")).encode()
        ).hexdigest(),
        predecessor_digest=predecessor,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(old,),
        completed_review_digests=(predecessor,),
    )
    directive = (
        "Use direct-reviewer-first; delete public sandbox registration and the "
        "post-PASS meta verifier."
    )
    outcomes = {
        "F-001": "Independent external smoke passes or the candidate is NON_SUCCESS."
    }

    reframed = engine.reframe(
        "task-1", directive=directive, finding_outcomes=outcomes
    )

    assert reframed.round_number == before.round_number == 7
    assert reframed.phase == "PRODUCING"
    assert reframed.conversation_id == before.conversation_id
    assert reframed.predecessor_digest == before.predecessor_digest
    assert reframed.review_generation == before.review_generation
    assert reframed.candidate_digest is None
    assert Path(config["canonical_workspace_path"]) == canonical

    reviewed = engine.run("task-1")
    assert reviewed.round_number == 7
    assert captured["kind"] == "WORK"
    assert captured["cwd"] == canonical
    assert captured["conversation"] == "agy-sticky"
    assert directive in captured["prompt"]
    assert outcomes["F-001"] in captured["prompt"]
    assert "Build a public sandbox registration classifier." not in captured["prompt"]
    assert "Old mechanism prescription." not in captured["prompt"]
    assert "Run the post-PASS meta verifier." not in captured["prompt"]


def test_reframed_partial_producer_progress_retries_same_conversation(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    prompts: list[str] = []
    conversations: list[str | None] = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("generation-6", encoding="utf-8")
        return destination

    def agy(kind: str, prompt: str, cwd: Path, conversation_id: str | None, observe):
        assert kind == "WORK"
        prompts.append(prompt)
        conversations.append(conversation_id)
        observe("agy-sticky")
        target = cwd / "value.txt"
        target.chmod(0o600)
        if len(prompts) == 1:
            target.write_text("partial-generation-7", encoding="utf-8")
            return AgyExecutionResult(None, "agy-sticky")
        assert target.read_text(encoding="utf-8") == "partial-generation-7"
        target.write_text("completed-generation-7", encoding="utf-8")
        return AgyExecutionResult(_finish(), "agy-sticky")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    config = engine.init_task("task-1", goal="Original goal", scopes=("value.txt",))
    engine._bind_task_conversation("task-1", "agy-sticky")
    canonical = Path(config["canonical_workspace_path"])
    predecessor = engine._candidate_digest(canonical)
    store = engine._store("task-1", 7)
    store.create(
        conversation_id="agy-sticky",
        scope_digest=hashlib.sha256(
            json.dumps(["value.txt"], separators=(",", ":")).encode()
        ).hexdigest(),
        predecessor_digest=predecessor,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(RepairObligation(
            "F-001", "Old mechanism", ("review::F-001",),
            "Old rationale", "Old mechanism criterion",
        ),),
        completed_review_digests=(predecessor,),
    )
    directive = "Use the direct reviewer and direct external smoke evidence."
    outcomes = {"F-001": "Direct external smoke passes or NON_SUCCESS."}
    reframed = engine.reframe(
        "task-1", directive=directive, finding_outcomes=outcomes
    )
    evidence_path = store.round_dir / reframed.production_reframe_ref.path
    evidence_before = evidence_path.read_bytes()
    ref_before = reframed.production_reframe_ref

    with pytest.raises(EngineExecutionError, match="current WORK finish"):
        engine.run("task-1")
    partial = store.load()
    assert partial.phase == "PRODUCING"
    assert partial.candidate_digest is None
    assert partial.finish is None
    assert partial.claude_review_ref is None
    assert partial.production_reframe_ref == ref_before
    assert evidence_path.read_bytes() == evidence_before
    assert engine._candidate_digest(canonical) != predecessor

    frozen = engine.run("task-1")
    assert frozen.phase == "FROZEN"
    assert frozen.round_number == 7
    assert conversations == ["agy-sticky", "agy-sticky"]
    assert all(directive in prompt for prompt in prompts)
    assert all(outcomes["F-001"] in prompt for prompt in prompts)
    assert all("Old mechanism criterion" not in prompt for prompt in prompts)
    assert evidence_path.read_bytes() == evidence_before
    assert frozen.production_reframe_ref == ref_before


def test_provider_or_canonical_workspace_cannot_invoke_reframe(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("candidate", encoding="utf-8")
        return destination

    engine = SimpleHarnessEngine(workspace, projector=project)
    config = engine.init_task("task-1", goal="Original goal", scopes=("value.txt",))
    engine._bind_task_conversation("task-1", "agy-sticky")
    canonical = Path(config["canonical_workspace_path"])
    predecessor = engine._candidate_digest(canonical)
    store = engine._store("task-1", 2)
    before = store.create(
        conversation_id="agy-sticky",
        scope_digest=hashlib.sha256(
            json.dumps(["value.txt"], separators=(",", ":")).encode()
        ).hexdigest(),
        predecessor_digest=predecessor,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(RepairObligation(
            "F-001", "Defect", ("review::F-001",), "Reason", "Outcome"
        ),),
        completed_review_digests=(predecessor,),
    )
    kwargs = {
        "directive": "Use direct evidence.",
        "finding_outcomes": {"F-001": "Independent smoke must pass."},
    }

    monkeypatch.chdir(canonical)
    with pytest.raises(EngineExecutionError, match="canonical workspace"):
        engine.reframe("task-1", **kwargs)
    assert store.load() == before

    monkeypatch.chdir(workspace)
    monkeypatch.setenv("CLAUDE_AGY_PROVIDER_CONTEXT", "1")
    with pytest.raises(EngineExecutionError, match="provider invocation"):
        engine.reframe("task-1", **kwargs)
    assert store.load() == before


@pytest.mark.usefixtures('owned_process_inventory')
def test_reframe_requires_exact_binding_for_one_unresolved_active_registry(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("candidate", encoding="utf-8")
        return destination

    engine = SimpleHarnessEngine(workspace, projector=project)
    config = engine.init_task("task-1", goal="Original goal", scopes=("value.txt",))
    engine._bind_task_conversation("task-1", "agy-sticky")
    canonical = Path(config["canonical_workspace_path"])
    predecessor = engine._candidate_digest(canonical)
    store = engine._store("task-1", 2)
    store.create(
        conversation_id="agy-sticky",
        scope_digest=hashlib.sha256(
            json.dumps(["value.txt"], separators=(",", ":")).encode()
        ).hexdigest(),
        predecessor_digest=predecessor,
        carried_blocking_findings=("F-001",),
        carried_repair_obligations=(RepairObligation(
            "F-001", "Defect", ("review::F-001",), "Reason", "Outcome"
        ),),
        completed_review_digests=(predecessor,),
    )
    provider = engine._task_dir("task-1") / "provider-evidence"

    def write_registry(name: str, unit_id: str, pid: int) -> Path:
        unit = provider / name / "execution-unit"
        unit.mkdir(parents=True)
        path = unit / "execution-unit-registry.json"
        path.write_text(json.dumps({
            "schema_version": "agy-execution-unit-registry-v1",
            "unit_id": unit_id,
            "state": "ACTIVE",
            "quarantine_path": str(canonical),
            "direct_identity": {"pid": pid, "os_start_identity": f"start-{pid}"},
            "baseline_identities": [],
            "baseline_observed_at": 1.0,
            "owned_identities": [
                {"pid": pid, "os_start_identity": f"start-{pid}", "depth": 0}
            ],
            "backend": "fake",
            "backend_version": "posix-process-observer-v1",
        }), encoding="utf-8")
        return path

    target = write_registry("work-target", "agy-target", 987654)
    target_original = target.read_bytes()
    state_original = store.state_path.read_bytes()
    kwargs = {
        "directive": "Use direct evidence.",
        "finding_outcomes": {"F-001": "Independent smoke must pass."},
    }

    with pytest.raises(EngineExecutionError, match="exact binding is required"):
        engine.reframe("task-1", **kwargs)
    assert store.state_path.read_bytes() == state_original
    assert target.read_bytes() == target_original
    assert not (target.parent / "execution-unit-abandonment.json").exists()

    unrelated = write_registry("work-unrelated", "agy-unrelated", 987655)
    unrelated_original = unrelated.read_bytes()
    binding = {
        "abandoned_registry_path": str(target),
        "abandoned_registry_digest": hashlib.sha256(target_original).hexdigest(),
        "abandoned_unit_id": "agy-target",
        "abandoned_pid": 987654,
        "abandoned_start_identity": "start-987654",
    }
    with pytest.raises(EngineExecutionError, match="multiple unresolved ACTIVE"):
        engine.reframe("task-1", **kwargs, **binding)
    assert store.state_path.read_bytes() == state_original
    assert target.read_bytes() == target_original
    assert unrelated.read_bytes() == unrelated_original
    assert not (target.parent / "execution-unit-abandonment.json").exists()
    assert not (unrelated.parent / "execution-unit-abandonment.json").exists()

    unrelated.unlink()
    reframed = engine.reframe("task-1", **kwargs, **binding)
    assert reframed.production_reframe_ref is not None
    assert target.read_bytes() == target_original
    assert (target.parent / "execution-unit-abandonment.json").is_file()
    assert engine.reframe("task-1", **kwargs, **binding) == reframed


def test_repair_reuses_sticky_conversation_workspace_and_preserves_prior_snapshot(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    first_workspace_by_conversation: dict[str, Path] = {}
    claude_calls: list[tuple[Path, str]] = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        assert kind == "WORK"
        bound = conversation_id or "agy-sticky"
        observe(bound)
        if bound in first_workspace_by_conversation:
            assert cwd == first_workspace_by_conversation[bound]
            assert (cwd / "value.txt").read_text(encoding="utf-8") == "generation-1"
            (cwd / "value.txt").write_text("generation-2", encoding="utf-8")
        else:
            first_workspace_by_conversation[bound] = cwd
            (cwd / "value.txt").write_text("generation-1", encoding="utf-8")
        return AgyExecutionResult(_finish(), bound)

    def claude(candidate_path: Path, candidate_digest: str, _prompt: str):
        claude_calls.append((candidate_path, candidate_digest))
        if len(claude_calls) == 1:
            return claude_findings({
                "finding_id": "F-1",
                "status": "NEW",
                "severity": "major",
                "description": "Repair generation one",
                "evidence_refs": ["value.txt"],
            }, candidate_digest=candidate_digest)
        return claude_pass(candidate_digest=candidate_digest)

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-sticky", goal="Implement it", scopes=("value.txt",))

    first = engine.run("task-sticky")
    first_snapshot = Path(first.candidate_path or "")
    first_digest = first.candidate_digest
    assert first_snapshot.joinpath("value.txt").read_text(encoding="utf-8") == "generation-1"
    engine.import_review(
        "task-sticky",
        review=claude(first_snapshot, first.candidate_digest or "", ""),
    )
    engine.decide(
        "task-sticky",
        decisions=(FindingDecision(
            "F-1",
            "UPHOLD",
            True,
            rationale="The first snapshot is incomplete.",
            closure_criterion="The second generation is present.",
        ),),
    )

    second = engine.run("task-sticky")

    assert Path(second.candidate_path or "") != first_snapshot
    assert second.candidate_digest != first_digest
    assert Path(second.candidate_path or "").joinpath("value.txt").read_text(
        encoding="utf-8"
    ) == "generation-2"
    assert first_snapshot.joinpath("value.txt").read_text(encoding="utf-8") == "generation-1"
    assert len(set(first_workspace_by_conversation.values())) == 1


def test_engine_retries_failed_finalize_only_without_rebuilding_candidate(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    work_calls = 0
    finalize_calls = 0

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("before", encoding="utf-8")
        return destination

    def agy(kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        nonlocal work_calls, finalize_calls
        observe(conversation_id or "agy-1")
        if kind == "WORK":
            work_calls += 1
            raise AssertionError("persisted FROZEN recovery must not dispatch WORK")
        finalize_calls += 1
        if finalize_calls == 1:
            raise RuntimeError("temporary finish transport failure")
        return AgyExecutionResult(_finish(), conversation_id or "")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-1", goal="Implement it", scopes=("value.txt",))
    _seed_frozen_round(engine, "task-1", value="finished candidate")

    with pytest.raises(RuntimeError, match="transport"):
        engine.run("task-1")
    failed = engine.status("task-1")
    assert failed.phase == "FROZEN"
    frozen_digest = failed.candidate_digest
    assert failed.active_operation.status == "FAILED"

    frozen = engine.run("task-1")
    assert frozen.phase == "FROZEN"
    assert frozen.candidate_digest == frozen_digest
    assert work_calls == 0
    assert finalize_calls == 2


def test_restart_reuses_finalize_attempt_reserved_before_provider_dispatch(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    provider_calls: list[tuple[str, str | None]] = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        provider_calls.append((kind, conversation_id))
        observe(conversation_id or "agy-1")
        if kind == "WORK":
            raise AssertionError("persisted FROZEN recovery must not dispatch WORK")
        return AgyExecutionResult(_finish(), "agy-1")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-restart", goal="Implement it", scopes=("value.txt",))
    _seed_frozen_round(engine, "task-restart")
    original_begin = RoundStateStore.begin_finalize_only
    crashed = False

    def reserve_then_die(store, **kwargs):
        nonlocal crashed
        state = original_begin(store, **kwargs)
        if not crashed:
            crashed = True
            raise SystemExit("process died after finalize reservation")
        return state

    monkeypatch.setattr(RoundStateStore, "begin_finalize_only", reserve_then_die)
    with pytest.raises(SystemExit, match="after finalize reservation"):
        engine.run("task-restart")
    reserved = engine.status("task-restart")
    reserved_attempt = reserved.active_operation.attempt_id
    assert reserved.active_operation.status == "RUNNING"
    assert provider_calls == []

    monkeypatch.setattr(RoundStateStore, "begin_finalize_only", original_begin)
    restarted = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    frozen = restarted.run("task-restart")

    assert frozen.phase == "FROZEN"
    assert frozen.active_operation is None
    assert provider_calls == [("FINALIZE", "agy-1")]
    assert reserved_attempt.startswith("finalize-")


def test_engine_never_replaces_conversation_after_finalize_only_is_exhausted(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    calls: list[tuple[str, str | None]] = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("before", encoding="utf-8")
        return destination

    def agy(kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        calls.append((kind, conversation_id))
        if kind == "WORK":
            raise AssertionError("persisted FROZEN recovery must not dispatch WORK")
        if kind == "FINALIZE":
            observe("agy-1")
            raise RuntimeError("same-conversation finalizer failed")
        raise AssertionError("fresh finalizer must never be launched")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-1", goal="Implement it", scopes=("value.txt",))
    _seed_frozen_round(engine, "task-1", value="finished candidate")

    with pytest.raises(RuntimeError, match="same-conversation"):
        engine.run("task-1")
    with pytest.raises(RuntimeError, match="same-conversation"):
        engine.run("task-1")
    with pytest.raises(Exception, match="finite retry approval"):
        engine.run("task-1")

    assert engine.status("task-1").finalize_failures == 2
    assert calls == [
        ("FINALIZE", "agy-1"),
        ("FINALIZE", "agy-1"),
    ]


def test_engine_resumes_producing_round_after_work_process_failure(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    calls = 0
    workspaces: list[Path] = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("before", encoding="utf-8")
        return destination

    def agy(_kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        nonlocal calls
        calls += 1
        workspaces.append(cwd)
        observe(conversation_id or "agy-live")
        if calls == 1:
            raise RuntimeError("producer interrupted")
        return AgyExecutionResult(_finish(), conversation_id or "agy-live")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-1", goal="Implement it", scopes=("value.txt",))

    with pytest.raises(RuntimeError, match="interrupted"):
        engine.run("task-1")
    interrupted = engine.status("task-1")
    assert interrupted.phase == "PRODUCING"
    assert interrupted.conversation_id == "agy-live"

    frozen = engine.run("task-1")
    assert frozen.phase == "FROZEN"
    assert workspaces[0] == workspaces[1]


def test_real_provider_production_stream_retries_stale_success_before_snapshot(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    executable = tmp_path / "fake-agy"
    calls_log = tmp_path / "agy-calls.jsonl"
    review_calls = 0
    finish = _teamwork_finish_payload(
        work_summary="Completed on the same-conversation retry."
    )
    finish.pop("teamwork")
    teamwork_events = _teamwork_event_records("agy-live", tmp_path / "child-logs-live")
    from tests.test_provider_runtime_simple import _record_native_parent_finish,_current_parent_finish_script
    from urllib.parse import urlparse,unquote
    parent=Path(unquote(urlparse(teamwork_events[0]["step_update"]["subagent_info"]["subagents"][0]["log_uri"]).path)).parents[3] / 'agy-live/.system_generated/logs/transcript_full.jsonl'
    _record_native_parent_finish(teamwork_events[0]['step_update']['subagent_info']['subagents'][0]['log_uri'], finish, conversation='agy-live', stamp='2026-09-22T02:00:00Z')
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        +
        "from pathlib import Path\n"
        f"log = Path({str(calls_log)!r})\n"
        "resumed = '--conversation=agy-live' in sys.argv\n"
        "with log.open('a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "Path('value.txt').write_text(\n"
        "    'completed candidate' if resumed else 'incomplete artifact churn',\n"
        "    encoding='utf-8',\n"
        ")\n"
        "print(json.dumps({'event':'init','conversation_id':'agy-live','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}), flush=True)\n"
        "if resumed:\n"
        + "".join("    "+line+"\n" for line in _current_parent_finish_script(parent).splitlines())
        +
        f"    teamwork_events = {teamwork_events!r}\n"
        "    for event in teamwork_events: print(json.dumps(event), flush=True)\n"
        "    print(json.dumps({'event':'step_update','step_update':"
        "{'conversation_id':'agy-live','step_type':'finish','state':'DONE','step_index':99}}), flush=True)\n"
        f"print(json.dumps({{'event':'result','result':{{'conversation_id':'agy-live','status':'SUCCESS','structured_output':{finish!r}}}}}), flush=True)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("before", encoding="utf-8")
        return destination

    def claude(*_args):
        nonlocal review_calls
        review_calls += 1
        return claude_pass()

    monkeypatch.setattr(
        "claude_agy_teamwork.engine.shutil.which", lambda _name: str(executable)
    )
    engine = SimpleHarnessEngine(
        workspace,
        projector=project,
    )
    engine.init_task("task-incomplete", goal="Implement it", scopes=("value.txt",))

    frozen = engine.run("task-incomplete")
    assert frozen.phase == "FROZEN"
    assert frozen.conversation_id == "agy-live"
    assert review_calls == 0
    snapshot = Path(frozen.candidate_path or "")
    assert snapshot.joinpath("value.txt").read_text(encoding="utf-8") == "completed candidate"
    calls = [json.loads(line) for line in calls_log.read_text(encoding="utf-8").splitlines()]
    assert len(calls) == 2
    assert "--conversation=agy-live" in calls[1]
    assert "--mode=accept-edits" in calls[1]
    assert "--mode=plan" not in calls[1]
    assert next(item for item in calls[0] if item.startswith("--print=")).startswith("--print=/boost ")
    assert not next(item for item in calls[1] if item.startswith("--print=")).startswith("--print=/boost ")


def test_real_provider_git_discovery_is_bound_to_canonical_workspace(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "host-repository"
    workspace.mkdir()
    (workspace / "value.txt").write_text("host source", encoding="utf-8")
    subprocess.run(("git", "init", "-q", str(workspace)), check=True)
    executable = tmp_path / "fake-agy"
    finish = _teamwork_finish_payload(
        work_summary="Verified the private workspace repository boundary.",
        tests_run=["git rev-parse --show-toplevel"],
        repair_evidence=["git discovery stayed in the canonical workspace"],
    )
    finish.pop("teamwork")
    teamwork_events = _teamwork_event_records("agy-bound", tmp_path / "child-logs-bound")
    from tests.test_provider_runtime_simple import _record_native_parent_finish,_current_parent_finish_script
    from urllib.parse import urlparse,unquote
    parent=Path(unquote(urlparse(teamwork_events[0]["step_update"]["subagent_info"]["subagents"][0]["log_uri"]).path)).parents[3] / 'agy-bound/.system_generated/logs/transcript_full.jsonl'
    _record_native_parent_finish(teamwork_events[0]['step_update']['subagent_info']['subagents'][0]['log_uri'], finish, conversation='agy-bound', stamp='2026-09-22T02:00:00Z')
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, subprocess\n"
        "from pathlib import Path\n"
        "root = subprocess.run(\n"
        "    ('git', 'rev-parse', '--show-toplevel'),\n"
        "    check=True, capture_output=True, text=True,\n"
        ").stdout.strip()\n"
        "Path('value.txt').write_text(root, encoding='utf-8')\n"
        + _current_parent_finish_script(parent)
        +
        "print(json.dumps({'event':'init','conversation_id':'agy-bound','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}), flush=True)\n"
        f"teamwork_events = {teamwork_events!r}\n"
        "for event in teamwork_events: print(json.dumps(event), flush=True)\n"
        "print(json.dumps({'event':'step_update','step_update':"
        "{'conversation_id':'agy-bound','step_type':'finish','state':'DONE','step_index':99}}), flush=True)\n"
        f"print(json.dumps({{'event':'result','result':{{'conversation_id':'agy-bound','status':'SUCCESS','structured_output':{finish!r}}}}}), flush=True)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    monkeypatch.setattr(
        "claude_agy_teamwork.engine.shutil.which", lambda _name: str(executable)
    )
    engine = SimpleHarnessEngine(
        workspace,
    )
    config = engine.init_task(
        "task-contained", goal="Implement it", scopes=("value.txt",)
    )
    canonical = Path(config["canonical_workspace_path"])
    initial_digest = capture_candidate_identity(
        canonical, root_binding=config["workspace_identity"]
    ).digest

    frozen = engine.run("task-contained")

    assert frozen.phase == "FROZEN"
    assert Path(frozen.candidate_path or "").joinpath("value.txt").read_text(
        encoding="utf-8"
    ) == str(canonical)
    assert (engine._task_dir("task-contained") / "workspace.git").is_dir()
    assert initial_digest == config["initial_workspace_digest"]
    assert not (canonical / ".git").exists()


def test_out_of_workspace_source_mutation_is_detected_before_candidate_progression(
    tmp_path,
):
    workspace = tmp_path / "host-repository"
    workspace.mkdir()
    source = workspace / "value.txt"
    source.write_text("host source", encoding="utf-8")
    subprocess.run(("git", "init", "-q", str(workspace)), check=True)
    review_calls = 0

    def agy(_kind: str, _prompt: str, cwd: Path, _conversation_id, observe):
        observe("agy-contained")
        source.write_text("illegal host overwrite", encoding="utf-8")
        (cwd / "value.txt").write_text("candidate edit", encoding="utf-8")
        return AgyExecutionResult(_finish(), "agy-contained")

    def claude(*_args):
        nonlocal review_calls
        review_calls += 1
        return claude_pass()

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
    )
    engine.init_task("task-escape", goal="Implement it", scopes=("value.txt",))

    held = engine.run("task-escape")
    assert engine._config("task-escape")["safety_warning"]["warnings"]
    assert held.phase == "PRODUCING"

    state = engine.status("task-escape")
    assert state.phase == "PRODUCING"
    assert state.candidate_path is None
    assert state.candidate_digest is None
    assert review_calls == 0
    assert (
        engine._task_dir("task-escape")
        / "rounds"
        / "round-1"
        / "snapshots"
    ).exists()


def test_engine_run_tolerates_runtime_cache_churn_in_scoped_source(tmp_path):
    workspace = tmp_path / "host-repository"
    workspace.mkdir()
    src = workspace / "src"
    src.mkdir()
    source = src / "app.py"
    source.write_text("print('hello')", encoding="utf-8")
    subprocess.run(("git", "init", "-q", str(workspace)), check=True)
    review_calls = 0

    def agy(_kind: str, _prompt: str, cwd: Path, _conversation_id, observe):
        observe("agy-contained")
        # Simulate runtime cache churn in the host workspace during monitoring/tests
        cache_dir = src / "__pycache__"
        cache_dir.mkdir(exist_ok=True)
        (cache_dir / "app.cpython-312.pyc").write_bytes(b"\x01\x02bytecode")
        pytest_cache = src / ".pytest_cache" / "v" / "cache"
        pytest_cache.mkdir(parents=True, exist_ok=True)
        (pytest_cache / "nodeids").write_text("['node1']", encoding="utf-8")
        # Legitimate candidate edit in projected cwd
        (cwd / "src").mkdir(parents=True, exist_ok=True)
        (cwd / "src" / "app.py").write_text("print('candidate edit')", encoding="utf-8")
        return AgyExecutionResult(_finish(), "agy-contained")

    def claude(*_args):
        nonlocal review_calls
        review_calls += 1
        return claude_pass()

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
    )
    engine.init_task("task-cache-churn", goal="Implement it", scopes=("src",))

    # Should run cleanly and NOT raise "outside canonical workspace"
    engine.run("task-cache-churn")

    state = engine.status("task-cache-churn")
    assert state.phase == "FROZEN"
    assert review_calls == 0


def test_engine_run_still_detects_non_cache_artifacts_outside_canonical_workspace(tmp_path):
    workspace = tmp_path / "host-repository"
    workspace.mkdir()
    src = workspace / "src"
    src.mkdir()
    source = src / "app.py"
    source.write_text("print('hello')", encoding="utf-8")
    subprocess.run(("git", "init", "-q", str(workspace)), check=True)
    review_calls = 0

    def agy(_kind: str, _prompt: str, cwd: Path, _conversation_id, observe):
        observe("agy-contained")
        # Non-cache file created in host workspace
        (src / "stray.txt").write_text("stray file", encoding="utf-8")
        (cwd / "src").mkdir(parents=True, exist_ok=True)
        (cwd / "src" / "app.py").write_text("print('candidate edit')", encoding="utf-8")
        return AgyExecutionResult(_finish(), "agy-contained")

    def claude(*_args):
        nonlocal review_calls
        review_calls += 1
        return claude_pass()

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
    )
    engine.init_task("task-noncache-escape", goal="Implement it", scopes=("src",))

    held = engine.run("task-noncache-escape")
    assert engine._config("task-noncache-escape")["safety_warning"]["warnings"]
    assert held.phase == "PRODUCING"

    state = engine.status("task-noncache-escape")
    assert state.phase == "PRODUCING"
    assert review_calls == 0


def test_engine_run_still_detects_real_source_mutation_outside_canonical_workspace(tmp_path):
    workspace = tmp_path / "host-repository"
    workspace.mkdir()
    src = workspace / "src"
    src.mkdir()
    source = src / "app.py"
    source.write_text("print('hello')", encoding="utf-8")
    subprocess.run(("git", "init", "-q", str(workspace)), check=True)
    review_calls = 0

    def agy(_kind: str, _prompt: str, cwd: Path, _conversation_id, observe):
        observe("agy-contained")
        # Real source edit illegally in host workspace
        source.write_text("print('illegal edit')", encoding="utf-8")
        (cwd / "src").mkdir(parents=True, exist_ok=True)
        (cwd / "src" / "app.py").write_text("print('candidate edit')", encoding="utf-8")
        return AgyExecutionResult(_finish(), "agy-contained")

    def claude(*_args):
        nonlocal review_calls
        review_calls += 1
        return claude_pass()

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
    )
    engine.init_task("task-real-escape", goal="Implement it", scopes=("src",))

    held = engine.run("task-real-escape")
    assert engine._config("task-real-escape")["safety_warning"]["warnings"]
    assert held.phase == "PRODUCING"

    state = engine.status("task-real-escape")
    assert state.phase == "PRODUCING"
    assert review_calls == 0


def test_repair_work_without_finish_preserves_predecessor_until_same_conversation_retry(
    tmp_path,
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    work_calls = 0
    provider_calls: list[tuple[str, str | None]] = []
    work_prompts: list[str] = []
    review_calls = 0

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(kind: str, prompt: str, cwd: Path, conversation_id: str | None, observe):
        nonlocal work_calls
        provider_calls.append((kind, conversation_id))
        if kind != "WORK":
            raise AssertionError("current WORK must not dispatch finalize-only")
        work_prompts.append(prompt)
        work_calls += 1
        bound = conversation_id or "agy-1"
        observe(bound)
        target = cwd / "value.txt"
        if work_calls == 1:
            target.write_text("candidate-one", encoding="utf-8")
            return AgyExecutionResult(_finish(), bound)
        if work_calls == 2:
            target.write_text("incomplete repair artifact", encoding="utf-8")
            return AgyExecutionResult(None, bound)
        target.write_text("completed repair", encoding="utf-8")
        return AgyExecutionResult(_finish(), bound)

    def claude(*_args):
        nonlocal review_calls
        review_calls += 1
        if review_calls == 1:
            return claude_findings({
                "finding_id": "F-1",
                "status": "NEW",
                "severity": "major",
                "description": "Repair is required",
                "evidence_refs": ["value.txt"],
            }, candidate_digest=_args[1])
        return claude_pass(candidate_digest=_args[1])

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-repair-finish", goal="Implement it", scopes=("value.txt",))
    first = engine.run("task-repair-finish")
    first = engine.import_review(
        "task-repair-finish",
        review=claude(Path(first.candidate_path or ""), first.candidate_digest or "", ""),
    )
    engine.decide(
        "task-repair-finish",
        decisions=(FindingDecision(
            "F-1",
            "UPHOLD",
            True,
            rationale="The defect reproduces.",
            closure_criterion="The repaired candidate passes review.",
        ),),
    )

    with pytest.raises(EngineExecutionError, match="current WORK finish"):
        engine.run("task-repair-finish")

    incomplete = engine.status("task-repair-finish")
    assert incomplete.round_number == 2
    assert incomplete.phase == "PRODUCING"
    assert incomplete.predecessor_digest == first.candidate_digest
    assert incomplete.review_generation == first.review_generation
    assert incomplete.candidate_digest is None
    assert incomplete.candidate_path is None
    assert not (
        engine._task_dir("task-repair-finish")
        / "rounds"
        / "round-2"
        / "snapshots"
    ).exists()
    assert review_calls == 1
    assert provider_calls == [("WORK", None), ("WORK", "agy-1")]
    assert all(
        'Task allowed paths (workspace-relative): ["value.txt"]' in prompt
        for prompt in work_prompts
    )

    repaired = engine.run("task-repair-finish")
    assert len(work_prompts) == 3
    assert 'Task allowed paths (workspace-relative): ["value.txt"]' in work_prompts[-1]
    assert repaired.phase == "FROZEN"
    repaired = engine.import_review(
        "task-repair-finish",
        review=claude(
            Path(repaired.candidate_path or ""), repaired.candidate_digest or "", ""
        ),
    )
    assert repaired.phase == "REVIEWED"
    assert repaired.review_generation == first.review_generation + 1
    assert repaired.conversation_id == "agy-1"
    assert provider_calls[-1] == ("WORK", "agy-1")
    assert review_calls == 2


def test_repair_with_predecessor_digest_submits_and_requires_fresh_review(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    work_calls = 0
    review_calls = 0

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(_kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        nonlocal work_calls
        work_calls += 1
        observe(conversation_id or "agy-1")
        if work_calls == 1:
            (cwd / "value.txt").write_text("candidate-a", encoding="utf-8")
        return AgyExecutionResult(_finish(), conversation_id or "agy-1")

    def claude(_path: Path, _digest: str, _prompt: str):
        nonlocal review_calls
        review_calls += 1
        return claude_findings({
            "finding_id": "F-1",
            "status": "NEW",
            "severity": "major",
            "description": "Repair required",
            "evidence_refs": ["value.txt"],
        }, candidate_digest=_digest)

    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    engine.init_task("task-no-progress", goal="Implement it", scopes=("value.txt",))
    frozen = engine.run("task-no-progress")
    engine.import_review(
        "task-no-progress",
        review=claude(
            Path(frozen.candidate_path or ""), frozen.candidate_digest or "", ""
        ),
    )
    engine.decide(
        "task-no-progress",
        decisions=(FindingDecision(
            "F-1", "UPHOLD", True,
            rationale="The candidate is incomplete.",
            closure_criterion="The repair changes the candidate.",
        ),),
    )

    state = engine.run("task-no-progress")
    assert state.phase == "FROZEN"
    assert state.candidate_digest == frozen.candidate_digest
    assert state.active_operation is None
    assert state.claude_review_ref is None
    assert state.review_generation == 1
    assert review_calls == 1
    assert engine._config("task-no-progress")["diagnostics"]
    reviewed = engine.import_review("task-no-progress", review=claude(Path(state.candidate_path), state.candidate_digest, ""))
    assert reviewed.phase == "REVIEWED"
    assert review_calls == 2


def test_finalize_only_rejects_mutation_of_the_live_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        observe(conversation_id or "agy-1")
        if kind == "WORK":
            raise AssertionError("persisted FROZEN recovery must not dispatch WORK")
        (cwd / "value.txt").write_text("illegal-finalize-edit", encoding="utf-8")
        return AgyExecutionResult(_finish(), "agy-1")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-finalize", goal="Implement it", scopes=("value.txt",))
    _seed_frozen_round(engine, "task-finalize")

    with pytest.raises(Exception, match="mutated the live workspace"):
        engine.run("task-finalize")

    assert engine.status("task-finalize").phase == "FROZEN"


def test_out_of_scope_edit_is_excluded_from_publication_without_blocking(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(_kind: str, _prompt: str, cwd: Path, _conversation_id, observe):
        observe("agy-1")
        (cwd / "outside.txt").write_text("not allowed", encoding="utf-8")
        return AgyExecutionResult(_finish(), "agy-1")

    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    config = engine.init_task("task-scope", goal="Implement it", scopes=("value.txt",))

    frozen = engine.run("task-scope")

    assert frozen.phase == "FROZEN" and engine._config("task-scope").get("safety_warning") is None
    assert sorted(path.name for path in Path(frozen.candidate_path).iterdir()) == ["value.txt"]
    assert any("outside.txt" in item for item in engine._config("task-scope")["diagnostics"])
    assert (Path(config["canonical_workspace_path"]) / "outside.txt").is_file()


def test_legacy_v1_task_fails_closed_without_guessing_a_workspace(tmp_path):
    workspace = tmp_path / "workspace"
    task_dir = workspace / ".claude-agy-teamwork" / "legacy"
    task_dir.mkdir(parents=True)
    (task_dir / "task.json").write_text(
        json.dumps({
            "schema_version": "claude-agy-task-v1",
            "task_id": "legacy",
            "goal": "Old task",
            "scopes": ["src"],
        }),
        encoding="utf-8",
    )
    engine = SimpleHarnessEngine(workspace)

    with pytest.raises(Exception, match="explicit workspace recovery or migration"):
        engine.run("legacy")


def test_canonical_workspace_binding_rejects_symlink_replacement(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    engine = SimpleHarnessEngine(workspace, projector=project)
    config = engine.init_task(
        "task-symlink", goal="Implement it", scopes=("value.txt",)
    )
    canonical = Path(config["canonical_workspace_path"])
    replacement = tmp_path / "replacement"
    canonical.rename(replacement)
    canonical.symlink_to(replacement, target_is_directory=True)

    with pytest.raises(Exception, match="workspace binding is invalid"):
        engine.run("task-symlink")


def test_frozen_snapshot_root_symlink_replacement_fails_closed_on_resume(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        observe(conversation_id or "agy-1")
        if kind == "WORK":
            raise AssertionError("persisted FROZEN recovery must not dispatch WORK")
        raise RuntimeError("finalize transport failed")

    engine = SimpleHarnessEngine(
        workspace, agy_executor=agy, projector=project
    )
    engine.init_task("task-snapshot-link", goal="Implement it", scopes=("value.txt",))
    _seed_frozen_round(engine, "task-snapshot-link")
    with pytest.raises(RuntimeError, match="transport"):
        engine.run("task-snapshot-link")
    frozen = engine.status("task-snapshot-link")
    snapshot = Path(frozen.candidate_path or "")
    replacement = tmp_path / "snapshot-replacement"
    _replace_snapshot_root_with_symlink(snapshot, replacement)

    with pytest.raises(Exception, match="snapshot.*plain|symlink"):
        engine.run("task-snapshot-link")


def test_frozen_snapshot_root_symlink_replacement_fails_closed_before_review_import(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(_kind: str, _prompt: str, cwd: Path, conversation_id: str | None, observe):
        observe(conversation_id or "agy-1")
        (cwd / "value.txt").write_text("candidate", encoding="utf-8")
        return AgyExecutionResult(_finish(), conversation_id or "agy-1")

    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    engine.init_task("task-review-link", goal="Implement it", scopes=("value.txt",))
    frozen = engine.run("task-review-link")
    _replace_snapshot_root_with_symlink(
        Path(frozen.candidate_path or ""), tmp_path / "review-replacement"
    )

    with pytest.raises(Exception, match="snapshot.*plain|symlink"):
        engine.import_review(
            "task-review-link",
            review=claude_pass(candidate_digest=frozen.candidate_digest),
        )


def test_frozen_snapshot_root_symlink_replacement_fails_closed_before_repair(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    work_calls = 0

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(_kind: str, _prompt: str, _cwd: Path, conversation_id: str | None, observe):
        nonlocal work_calls
        work_calls += 1
        observe(conversation_id or "agy-1")
        return AgyExecutionResult(_finish(), conversation_id or "agy-1")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-repair-link", goal="Implement it", scopes=("value.txt",))
    frozen = engine.run("task-repair-link")
    engine.import_review(
        "task-repair-link",
        review=claude_findings({
            "finding_id": "F-1",
            "status": "NEW",
            "severity": "major",
            "description": "Repair required",
            "evidence_refs": ["value.txt"],
        }, candidate_digest=frozen.candidate_digest),
    )
    engine.decide(
        "task-repair-link",
        decisions=(FindingDecision(
            "F-1", "UPHOLD", True,
            rationale="The defect reproduces.",
            closure_criterion="The focused repair passes.",
        ),),
    )
    repair = engine.status("task-repair-link")
    _replace_snapshot_root_with_symlink(
        Path(repair.candidate_path or ""), tmp_path / "repair-replacement"
    )

    with pytest.raises(Exception, match="snapshot.*plain|symlink"):
        engine.run("task-repair-link")
    assert work_calls == 1


@pytest.mark.parametrize("stage", ("resume", "import", "repair"))
def test_round_ancestor_symlink_replacement_fails_closed_at_every_snapshot_consumer(
    tmp_path, stage
):
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(kind: str, _prompt: str, _cwd: Path, conversation_id: str | None, observe):
        observe(conversation_id or "agy-1")
        if kind == "FINALIZE":
            raise RuntimeError("finalize transport failed")
        return AgyExecutionResult(
            None if stage == "resume" else _finish(), conversation_id or "agy-1"
        )

    task_id = f"task-ancestor-{stage}"
    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    engine.init_task(task_id, goal="Implement it", scopes=("value.txt",))
    if stage == "resume":
        _seed_frozen_round(engine, task_id)
        with pytest.raises(RuntimeError, match="finalize transport"):
            engine.run(task_id)
    elif stage == "import":
        frozen = engine.run(task_id)
    else:
        frozen = engine.run(task_id)
        engine.import_review(
            task_id,
            review=claude_findings({
                "finding_id": "F-1",
                "status": "NEW",
                "severity": "major",
                "description": "Repair required",
                "evidence_refs": ["value.txt"],
            }, candidate_digest=frozen.candidate_digest),
        )
        engine.decide(
            task_id,
            decisions=(FindingDecision(
                "F-1", "UPHOLD", True,
                rationale="The defect reproduces.",
                closure_criterion="The focused repair passes.",
            ),),
        )
    state = engine.status(task_id)
    round_dir = engine._store(task_id, state.round_number).round_dir
    replacement = tmp_path / f"round-replacement-{stage}"
    round_dir.rename(replacement)
    round_dir.symlink_to(replacement, target_is_directory=True)

    with pytest.raises(Exception, match="snapshot ancestor.*plain"):
        if stage == "import":
            engine.import_review(
                task_id,
                review=claude_pass(candidate_digest=state.candidate_digest),
            )
        else:
            engine.run(task_id)


def test_init_makes_only_canonical_live_projection_owner_writable(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = tmp_path / "source.txt"
    source.write_text("read only source", encoding="utf-8")
    source.chmod(0o444)

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        shutil.copy2(source, destination / "value.txt")
        return destination

    engine = SimpleHarnessEngine(workspace, projector=project)
    config = engine.init_task(
        "task-owner-write", goal="Implement it", scopes=("value.txt",)
    )
    live_file = Path(config["canonical_workspace_path"]) / "value.txt"

    assert live_file.stat().st_mode & 0o200
    assert not source.stat().st_mode & 0o200


def test_task_operation_lock_prevents_two_provider_dispatches(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    entered = threading.Event()
    release = threading.Event()
    calls = 0

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "value.txt").write_text("base", encoding="utf-8")
        return destination

    def agy(_kind: str, _prompt: str, _cwd: Path, _conversation_id, observe):
        nonlocal calls
        calls += 1
        observe("agy-1")
        entered.set()
        # Generous waits: they bound a hang on progress (fsync-heavy runs stall under host load), not a
        # promptness this test asserts.
        assert release.wait(timeout=120)
        return AgyExecutionResult(_finish(), "agy-1")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-lock", goal="Implement it", scopes=("value.txt",))

    with ThreadPoolExecutor(max_workers=2) as executor:
        started = time.monotonic()
        first = executor.submit(engine.run, "task-lock")
        while not entered.wait(timeout=0.05):
            # A run that ends before dispatching reports why instead of an unset event.
            assert not first.done(), first.result()
            assert time.monotonic() - started < 120, "first run never dispatched"
        second = executor.submit(engine.run, "task-lock")
        release.set()
        assert first.result(timeout=120).phase == "FROZEN"
        assert second.result(timeout=120).phase == "FROZEN"
    assert calls == 1


def test_generation_three_new_finding_is_decided_only_by_launched_arbiter(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    arbiter_calls = []

    def arbiter(path, digest, generation, findings, goal):
        arbiter_calls.append((path, digest, generation, findings, goal))
        decision = FindingDecision(
            "F-NEW", "UPHOLD", True,
            rationale="The frozen candidate violates the requirement.",
            closure_criterion="The focused regression passes.",
        )
        return FindingArbiterResult("actual-claude-run", digest, generation, (decision,))

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        return destination

    engine = SimpleHarnessEngine(
        workspace, arbiter_executor=arbiter, projector=project
    )
    engine.init_task("task-1", goal="Preserve reconnect rows", scopes=("src",))
    store = engine._store("task-1", 3)
    candidate = store.round_dir / "snapshots" / "snapshot-manual"
    candidate.mkdir(parents=True)
    (candidate / "value.txt").write_text("frozen", encoding="utf-8")
    digest = engine._candidate_digest(candidate)
    store.create(
        conversation_id="agy-1", scope_digest="d" * 64,
        predecessor_digest="b" * 64,
        completed_review_digests=("a" * 64, "b" * 64),
    )
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_findings({
        "finding_id": "F-NEW", "status": "NEW", "severity": "major",
        "description": "Reconnect loses rows", "evidence_refs": ["test::failure"],
    }))

    with pytest.raises(Exception, match="only by the Harness-launched Arbiter"):
        engine.decide("task-1", decisions=(FindingDecision("F-NEW", "REJECT", False),))
    decided = engine.decide("task-1", decisions=())
    assert decided.phase == "REPAIR_REQUIRED"
    assert decided.open_blocking_findings == ("F-NEW",)
    assert len(arbiter_calls) == 1


def test_engine_audit_and_reopen_lifecycle_resumes_repair(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("before", encoding="utf-8")
    agy_conversations: list[str | None] = []
    agy_prompts: list[str] = []
    claude_calls: list[str] = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("before", encoding="utf-8")
        return destination

    def agy(kind: str, prompt: str, cwd: Path, conversation_id: str | None, observe):
        agy_conversations.append(conversation_id)
        agy_prompts.append(prompt)
        observe(conversation_id or "agy-1")
        if kind == "WORK":
            target = cwd / "src" / "value.txt"
            target.chmod(0o600)
            target.write_text(f"generation-{len(agy_conversations)}", encoding="utf-8")
        return AgyExecutionResult(_finish(), conversation_id or "agy-1")

    def claude(candidate_path: Path, candidate_digest: str, prompt: str):
        claude_calls.append(candidate_digest)
        return claude_pass()

    def audit_exec(candidate_path: Path, candidate_digest: str, prompt: str) -> AuditExecutionResult:
        return _make_audit_result(tmp_path / "prov-audit-1", "AUDIT-1")


    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        audit_executor=audit_exec,
        projector=project,
    )
    engine.init_task("task-1", goal="Implement it", scopes=("src",))

    first = engine.run("task-1")
    first = engine.import_review(
        "task-1", review=claude_pass(candidate_digest=first.candidate_digest)
    )
    assert first.phase == "REVIEWED"
    clean = engine.decide("task-1", decisions=())
    assert clean.phase == "CLEAN"

    # Harness executes audit
    audited = engine.audit("task-1")
    assert audited.audit_ref is not None
    assert audited.phase == "CLEAN"

    # Audit replay is idempotent
    replayed = engine.audit("task-1")
    assert replayed.revision == audited.revision

    # Reopen admits blocking finding, transitioning CLEAN -> REPAIR_REQUIRED
    reopened = engine.reopen("task-1", decisions=(FindingDecision(
        "AUDIT-1", "UPHOLD", True,
        rationale="Accepted requirement violated",
        closure_criterion="Test passes",
    ),))
    assert reopened.phase == "REPAIR_REQUIRED"
    assert reopened.open_blocking_findings == ("AUDIT-1",)

    # Next run (repair) resumes round 2 with the same conversation and workspace
    second = engine.run("task-1")
    assert second.round_number == 2
    assert second.conversation_id == "agy-1"
    assert "Repair only these admitted blocking obligations" in agy_prompts[-1]
    second = engine.import_review(
        "task-1", review=claude_pass(candidate_digest=second.candidate_digest)
    )
    assert second.phase == "REVIEWED"
    clean_second = engine.decide("task-1", decisions=(FindingDecision(
        "AUDIT-1", "RESOLVED", False, evidence_refs=("test::audit1",),
    ),))
    assert clean_second.phase == "CLEAN"


def test_engine_reopen_generation_3_launches_finding_arbiter(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("before", encoding="utf-8")
    arbiter_calls: list[tuple[str, int, tuple[dict, ...]]] = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("before", encoding="utf-8")
        return destination

    def arbiter(candidate_path: Path, candidate_digest: str, review_generation: int,
                findings: tuple[dict, ...], goal: str, **kwargs) -> FindingArbiterResult:
        arbiter_calls.append((candidate_digest, review_generation, findings))
        import hashlib
        content_digest = hashlib.sha256(json.dumps(findings, sort_keys=True).encode("utf-8")).hexdigest()
        return FindingArbiterResult(
            "arbiter-gen3", candidate_digest, review_generation,
            (FindingDecision("AUDIT-GEN3", "UPHOLD", True,
                             rationale="Upheld by arbiter",
                             closure_criterion="Verify fix"),),
            audit_digest=kwargs.get("audit_digest"),
            finding_content_digest=content_digest,
        )

    def audit_exec(candidate_path: Path, candidate_digest: str, prompt: str) -> AuditExecutionResult:
        return _make_audit_result(tmp_path / "prov-gen3", "AUDIT-GEN3")


    engine = SimpleHarnessEngine(
        workspace,
        arbiter_executor=arbiter,
        audit_executor=audit_exec,
        projector=project,
    )
    engine.init_task("task-1", goal="Goal", scopes=("src",))
    store = engine._store("task-1", 3)
    candidate = store.round_dir / "snapshots" / "snapshot-manual"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src" / "value.txt").write_text("frozen", encoding="utf-8")
    digest = engine._candidate_digest(candidate)
    store.create(
        conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest="b" * 64,
        completed_review_digests=("a" * 64, "b" * 64, digest),
    )
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    # Sync live workspace so candidate digest matches
    (workspace / "src" / "value.txt").write_text("frozen", encoding="utf-8")
    canonical = engine._require_canonical_workspace(engine._config("task-1"))
    (canonical / "src" / "value.txt").write_text("frozen", encoding="utf-8")

    engine.audit("task-1")

    # Calling reopen in gen 3 launches arbiter automatically
    reopened = engine.reopen("task-1", decisions=())
    assert reopened.phase == "REPAIR_REQUIRED"
    assert reopened.open_blocking_findings == ("AUDIT-GEN3",)
    assert len(arbiter_calls) == 1
    assert arbiter_calls[0][1] == 3


def test_engine_audit_rejects_caller_injection_of_findings_or_provenance(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("before", encoding="utf-8")

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("before", encoding="utf-8")
        return destination

    engine = SimpleHarnessEngine(workspace, projector=project)
    engine.init_task("task-1", goal="Goal", scopes=("src",))
    store = engine._store("task-1", 1)
    store.create(conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    store.freeze(candidate_digest="a" * 64, candidate_path="candidate")
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    with pytest.raises(EngineExecutionError, match="injection is prohibited"):
        engine.audit("task-1", findings=({"finding_id": "INJECTED"},))  # type: ignore[call-arg]

    with pytest.raises(EngineExecutionError, match="injection is prohibited"):
        engine.audit("task-1", audit_file=str(tmp_path / "fake.json"))  # type: ignore[call-arg]

    with pytest.raises(EngineExecutionError, match="injection is prohibited"):
        engine.audit("task-1", execution_provenance={"claimed": "root"})  # type: ignore[call-arg]


def test_engine_reopen_generation_3_replay_does_not_redispatch_arbiter(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("before", encoding="utf-8")
    arbiter_calls = []

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("before", encoding="utf-8")
        return destination

    def arbiter(candidate_path: Path, candidate_digest: str, review_generation: int,
                findings: tuple[dict, ...], goal: str, **kwargs) -> FindingArbiterResult:
        arbiter_calls.append(len(arbiter_calls) + 1)
        import hashlib
        content_digest = hashlib.sha256(json.dumps(findings, sort_keys=True).encode("utf-8")).hexdigest()
        return FindingArbiterResult(
            f"arbiter-exec-{len(arbiter_calls)}", candidate_digest, review_generation,
            (FindingDecision("AUDIT-GEN3", "UPHOLD", True,
                             rationale="Upheld by arbiter",
                             closure_criterion="Verify fix"),),
            audit_digest=kwargs.get("audit_digest"),
            finding_content_digest=content_digest,
        )

    def audit_exec(candidate_path: Path, candidate_digest: str, prompt: str) -> AuditExecutionResult:
        return _make_audit_result(tmp_path / "prov-gen3-replay", "AUDIT-GEN3")


    engine = SimpleHarnessEngine(
        workspace,
        arbiter_executor=arbiter,
        audit_executor=audit_exec,
        projector=project,
    )
    engine.init_task("task-1", goal="Goal", scopes=("src",))
    store = engine._store("task-1", 3)
    candidate = store.round_dir / "snapshots" / "snapshot-manual"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src" / "value.txt").write_text("frozen", encoding="utf-8")
    digest = engine._candidate_digest(candidate)
    store.create(
        conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST,
        predecessor_digest="b" * 64,
        completed_review_digests=("a" * 64, "b" * 64, digest),
    )
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    (workspace / "src" / "value.txt").write_text("frozen", encoding="utf-8")
    canonical = engine._require_canonical_workspace(engine._config("task-1"))
    (canonical / "src" / "value.txt").write_text("frozen", encoding="utf-8")

    # Harness executes audit
    audited = engine.audit("task-1")
    assert audited.audit_ref is not None

    # First reopen dispatches Arbiter
    reopened = engine.reopen("task-1", decisions=())
    assert reopened.phase == "REPAIR_REQUIRED"
    assert len(arbiter_calls) == 1

    # Exact replay does not dispatch Arbiter again!
    replayed = engine.reopen("task-1", decisions=())
    assert replayed.phase == "REPAIR_REQUIRED"
    assert len(arbiter_calls) == 1


def test_engine_audit_binds_and_validates_provider_execution_evidence_and_rejects_mismatch(tmp_path):
    from claude_agy_teamwork.round_state import AuditExecutionResult
    from claude_agy_teamwork.security import capture_candidate_identity, seal_tree_read_only

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("before", encoding="utf-8")

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("before", encoding="utf-8")
        return destination

    evidence_dir = tmp_path / "provider-evidence"
    evidence_dir.mkdir()
    (evidence_dir / "audit-log.json").write_text("{}", encoding="utf-8")
    real_evidence_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest

    audit_return: dict[str, Any] | AuditExecutionResult = {}

    def audit_exec(candidate_path: Path, candidate_digest: str, prompt: str) -> Any:
        return audit_return

    engine = SimpleHarnessEngine(
        workspace,
        audit_executor=audit_exec,
        projector=project,
    )
    engine.init_task("task-1", goal="Goal", scopes=("src",))
    store = engine._store("task-1", 1)
    candidate = store.round_dir / "snapshots" / "snapshot-1"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src" / "value.txt").write_text("before", encoding="utf-8")
    cand_digest = engine._candidate_digest(candidate)

    store.create(conversation_id="agy-1", scope_digest=SRC_SCOPE_DIGEST, predecessor_digest=None)
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=cand_digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    # 1. Missing execution_id in audit executor return fails
    audit_return = AuditExecutionResult(
        execution_id="",
        evidence_path=str(evidence_dir),
        evidence_digest=real_evidence_digest,
        disposition="PASS",
        findings=(),
    )
    with pytest.raises((EngineExecutionError, RoundStateError), match="execution_id"):
        engine.audit("task-1")

    # 2. Non-existent evidence_path fails
    audit_return = AuditExecutionResult(
        execution_id="exec-1",
        evidence_path=str(tmp_path / "ghost"),
        evidence_digest=real_evidence_digest,
        disposition="PASS",
        findings=(),
    )
    with pytest.raises((EngineExecutionError, RoundStateError), match="execution evidence"):
        engine.audit("task-1")

    # 3. Mismatched evidence_digest fails
    audit_return = AuditExecutionResult(
        execution_id="exec-1",
        evidence_path=str(evidence_dir),
        evidence_digest="0" * 64,
        disposition="PASS",
        findings=(),
    )
    with pytest.raises((EngineExecutionError, RoundStateError), match="execution evidence digest mismatch"):
        engine.audit("task-1")

    # 4. Valid provider result succeeds and durable audit binds exact values
    _write_test_closure_receipt(evidence_dir, unit_id="exec-audit-attempt-42", quiescent=True)
    real_evidence_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest
    audit_return = AuditExecutionResult(
        execution_id="exec-audit-attempt-42",
        evidence_path=str(evidence_dir),
        evidence_digest=real_evidence_digest,
        disposition="PASS",
        findings=(),
    )
    audited = engine.audit("task-1")
    assert audited.audit_ref is not None
    audit_record = store.read_audit()
    assert audit_record["execution_provenance"]["execution_id"] == "exec-audit-attempt-42"
    assert audit_record["execution_provenance"]["evidence_path"] == str(evidence_dir)
    assert audit_record["execution_provenance"]["evidence_digest"] == real_evidence_digest


def test_engine_audit_and_reopen_validate_all_bindings_and_reject_drift_before_arbiter(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("base", encoding="utf-8")

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("base", encoding="utf-8")
        return destination

    evidence_dir = tmp_path / "audit-ev"
    evidence_dir.mkdir()
    (evidence_dir / "audit.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(evidence_dir, unit_id="exec-audit-1", quiescent=True)
    ev_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest

    audit_exec_result = AuditExecutionResult(
        execution_id="exec-audit-1",
        evidence_path=str(evidence_dir),
        evidence_digest=ev_digest,
        disposition="FINDINGS",
        findings=(
            {
                "finding_id": "AF-1",
                "status": "NEW",
                "severity": "major",
                "description": "Post completion defect",
                "evidence_refs": ["src/value.txt"],
                "violated_obligation": "OBL-1",
            },
        ),
    )

    arbiter_calls = 0
    def mock_arbiter(snapshot_path, candidate_digest, review_gen, findings, goal, **kwargs):
        nonlocal arbiter_calls
        arbiter_calls += 1
        return FindingArbiterResult(
            execution_id="arbiter-1",
            candidate_digest=candidate_digest,
            review_generation=review_gen,
            decisions=(
                FindingDecision(
                    "AF-1", "UPHOLD", True,
                    rationale="Arbiter confirms defect.",
                    closure_criterion="Fix defect.",
                ),
            ),
            audit_digest=kwargs.get("audit_digest"),
            finding_content_digest=kwargs.get("finding_content_digest"),
        )

    engine = SimpleHarnessEngine(
        workspace,
        audit_executor=lambda *_a, **_k: audit_exec_result,
        arbiter_executor=mock_arbiter,
        projector=project,
    )
    engine.init_task("task-drift", goal="Test drift", scopes=("src",))

    # Set up round 3 directly with review_generation=3 CLEAN
    store = engine._store("task-drift", 3)
    candidate = store.round_dir / "snapshots" / "snapshot-1"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src" / "value.txt").write_text("base", encoding="utf-8")
    cand_digest = engine._candidate_digest(candidate)

    # Sync canonical workspace to candidate digest
    (engine._task_dir("task-drift") / "workspace" / "src" / "value.txt").write_text("base", encoding="utf-8")

    digest_a = "a" * 64
    digest_b = "b" * 64
    store.create(
        conversation_id="agy-1",
        scope_digest=hashlib.sha256(json.dumps(["src"], separators=(",", ":")).encode()).hexdigest(),
        predecessor_digest=digest_b,
        completed_review_digests=(digest_a, digest_b),
    )
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=cand_digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    # Perform audit
    audited = engine.audit("task-drift")
    assert audited.audit_ref is not None

    # Audit replay is idempotent
    assert engine.audit("task-drift").audit_ref == audited.audit_ref

    # 1. Mutate workspace identity in task config -> reopen must reject drift BEFORE arbiter is called
    task_json_path = engine._task_dir("task-drift") / "task.json"
    cfg = json.loads(task_json_path.read_text(encoding="utf-8"))
    cfg["workspace_identity"] = "task://drifted/workspace"
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")

    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="workspace identity|workspace_identity"):
        engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 0

    # Also audit replay fails closed on drift
    with pytest.raises(EngineExecutionError, match="workspace identity|workspace_identity"):
        engine.audit("task-drift")

    # Deletion of canonical_workspace_path -> reopen must fail closed BEFORE arbiter is called
    del cfg["canonical_workspace_path"]
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="canonical.*workspace|canonical_workspace_path"):
        engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="canonical.*workspace|canonical_workspace_path"):
        engine.audit("task-drift")

    # Malformed canonical_workspace_path (empty and non-string)
    cfg["canonical_workspace_path"] = ""
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="canonical.*workspace|canonical_workspace_path"):
        engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="canonical.*workspace|canonical_workspace_path"):
        engine.audit("task-drift")

    cfg["canonical_workspace_path"] = 12345
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="canonical.*workspace|canonical_workspace_path"):
        engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="canonical.*workspace|canonical_workspace_path"):
        engine.audit("task-drift")
    cfg["canonical_workspace_path"] = str(engine._task_dir("task-drift") / "workspace")

    # Deletion of workspace_identity -> reopen must fail closed BEFORE arbiter is called
    del cfg["workspace_identity"]
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="workspace.*identity|workspace_identity"):
        engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="workspace.*identity|workspace_identity"):
        engine.audit("task-drift")

    # Malformed workspace_identity (empty and non-string)
    cfg["workspace_identity"] = ""
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="workspace.*identity|workspace_identity"):
        engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="workspace.*identity|workspace_identity"):
        engine.audit("task-drift")

    cfg["workspace_identity"] = 999
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="workspace.*identity|workspace_identity"):
        engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="workspace.*identity|workspace_identity"):
        engine.audit("task-drift")

    # Restore workspace identity
    cfg["workspace_identity"] = "task://task-drift/workspace"
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")

    # Mutate scope digest in round state -> reopen must reject drift BEFORE arbiter is called
    round_state_path = store.round_dir / "round-state.json"
    raw_s = json.loads(round_state_path.read_text(encoding="utf-8"))
    raw_s["scope_digest"] = "e" * 64
    round_state_path.write_text(json.dumps(raw_s), encoding="utf-8")

    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="scope digest"):
        engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 0

    # Restore scope digest
    raw_s["scope_digest"] = audited.scope_digest
    round_state_path.write_text(json.dumps(raw_s), encoding="utf-8")

    # 2. Reopen succeeds when no drift, calling Arbiter exactly once
    reopened = engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 1
    assert reopened.phase == "REPAIR_REQUIRED"
    assert reopened.open_blocking_findings == ("AF-1",)

    # 3. Idempotent replay of reopen does not call Arbiter again
    replayed = engine.reopen("task-drift", decisions=())
    assert arbiter_calls == 1
    assert replayed.revision == reopened.revision


def test_engine_audit_and_reopen_reject_reordered_or_changed_task_scopes_drift(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "code.py").write_text("code = 1", encoding="utf-8")
    (workspace / "tests").mkdir()
    (workspace / "tests" / "test_code.py").write_text("assert True", encoding="utf-8")

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "code.py").write_text("code = 1", encoding="utf-8")
        (destination / "tests").mkdir()
        (destination / "tests" / "test_code.py").write_text("assert True", encoding="utf-8")
        return destination

    evidence_dir = tmp_path / "audit-ev"
    evidence_dir.mkdir()
    (evidence_dir / "audit.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(evidence_dir, unit_id="exec-audit-scopes", quiescent=True)
    ev_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest

    audit_exec_result = AuditExecutionResult(
        execution_id="exec-audit-scopes",
        evidence_path=str(evidence_dir),
        evidence_digest=ev_digest,
        disposition="FINDINGS",
        findings=(
            {
                "finding_id": "AF-1",
                "status": "NEW",
                "severity": "major",
                "description": "Scope drift defect",
                "evidence_refs": ["src/code.py"],
                "violated_obligation": "OBL-1",
            },
        ),
    )

    arbiter_calls = 0
    def mock_arbiter(snapshot_path, candidate_digest, review_gen, findings, goal, **kwargs):
        nonlocal arbiter_calls
        arbiter_calls += 1
        return FindingArbiterResult(
            execution_id="arbiter-1",
            candidate_digest=candidate_digest,
            review_generation=review_gen,
            decisions=(
                FindingDecision(
                    "AF-1", "UPHOLD", True,
                    rationale="Arbiter confirms defect.",
                    closure_criterion="Fix defect.",
                ),
            ),
            audit_digest=kwargs.get("audit_digest"),
            finding_content_digest=kwargs.get("finding_content_digest"),
        )

    engine = SimpleHarnessEngine(
        workspace,
        audit_executor=lambda *_a, **_k: audit_exec_result,
        arbiter_executor=mock_arbiter,
        projector=project,
    )
    engine.init_task("task-scope-order", goal="Test scope ordering", scopes=("src", "tests"))

    # Set up round 1 in CLEAN state
    store = engine._store("task-scope-order", 1)
    candidate = store.round_dir / "snapshots" / "snapshot-1"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src" / "code.py").write_text("code = 1", encoding="utf-8")
    (candidate / "tests").mkdir(parents=True)
    (candidate / "tests" / "test_code.py").write_text("assert True", encoding="utf-8")
    cand_digest = engine._candidate_digest(candidate)

    # Sync canonical workspace
    canon = engine._task_dir("task-scope-order") / "workspace"
    (canon / "src" / "code.py").write_text("code = 1", encoding="utf-8")
    (canon / "tests" / "test_code.py").write_text("assert True", encoding="utf-8")

    initial_scope_digest = hashlib.sha256(
        json.dumps(["src", "tests"], separators=(",", ":")).encode()
    ).hexdigest()

    store.create(
        conversation_id="agy-1",
        scope_digest=initial_scope_digest,
        predecessor_digest=None,
    )
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=cand_digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    # Perform audit with original scopes
    audited = engine.audit("task-scope-order")
    assert audited.audit_ref is not None

    # Now reorder the scopes in task.json: ("tests", "src")
    # Workspace validation still passes because {"src", "tests"} == {"tests", "src"}
    task_json_path = engine._task_dir("task-scope-order") / "task.json"
    cfg = json.loads(task_json_path.read_text(encoding="utf-8"))
    cfg["scopes"] = ["tests", "src"]
    task_json_path.write_text(json.dumps(cfg), encoding="utf-8")

    # 1. Audit replay must fail closed when task scopes are reordered
    with pytest.raises(EngineExecutionError, match="scope"):
        engine.audit("task-scope-order")

    # 2. Reopen must fail closed when task scopes are reordered, BEFORE Arbiter dispatch
    assert arbiter_calls == 0
    with pytest.raises(EngineExecutionError, match="scope"):
        engine.reopen("task-scope-order", decisions=())
    assert arbiter_calls == 0


def test_agy_executor_five_argument_contract_and_conversation_observer_resolution(tmp_path):
    import typing
    from claude_agy_teamwork.engine import ConversationObserver, AgyExecutor, AgyExecutionResult

    # 1. Type hint resolution does not raise NameError and matches exact 5-arg contract
    hints_agy = typing.get_type_hints(SimpleHarnessEngine._execute_agy)
    assert hints_agy["kind"] is str
    assert hints_agy["prompt"] is str
    assert hints_agy["cwd"] is Path
    assert hints_agy["conversation_id"] == typing.Optional[str]
    assert hints_agy["conversation_observer"] == ConversationObserver
    assert hints_agy["return"] == AgyExecutionResult

    hints_init = typing.get_type_hints(SimpleHarnessEngine.__init__)
    assert hints_init["agy_executor"] == typing.Optional[AgyExecutor]

    # Verify AgyExecutor argument types
    args = typing.get_args(AgyExecutor)
    assert len(args) == 2
    param_types, ret_type = args
    assert list(param_types) == [str, str, Path, typing.Optional[str], ConversationObserver]
    assert ret_type == AgyExecutionResult

    # 2. Dependency-injected 5-argument executor is invoked with matching types at runtime
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("v1", encoding="utf-8")

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("v1", encoding="utf-8")
        return destination

    recorded_calls: list[tuple[str, str, Path, typing.Optional[str], bool]] = []

    def custom_agy(
        kind: str,
        prompt: str,
        cwd: Path,
        conversation_id: typing.Optional[str],
        observer: ConversationObserver,
    ) -> AgyExecutionResult:
        assert isinstance(kind, str)
        assert isinstance(prompt, str)
        assert isinstance(cwd, Path)
        assert conversation_id is None or isinstance(conversation_id, str)
        assert callable(observer)
        recorded_calls.append((kind, prompt, cwd, conversation_id, callable(observer)))
        observer("conv-123")
        return AgyExecutionResult(_finish(), "conv-123")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=custom_agy,
        projector=project,
    )
    engine.init_task("task-di", goal="Test DI contract", scopes=("src",))
    res = engine.run("task-di")
    assert res.phase == "FROZEN"
    assert len(recorded_calls) >= 1
    kind, prompt, cwd, conv_id, obs_callable = recorded_calls[0]
    assert kind == "WORK"
    assert conv_id is None
    assert obs_callable is True


def test_engine_generation_three_audit_arbiter_invoked_exactly_once_with_digests_no_typeerror_retry(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("v1", encoding="utf-8")

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("v1", encoding="utf-8")
        return destination

    evidence_dir = tmp_path / "audit-ev"
    evidence_dir.mkdir()
    (evidence_dir / "audit.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(evidence_dir, unit_id="exec-audit-exact", quiescent=True)
    ev_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest

    audit_exec_result = AuditExecutionResult(
        execution_id="exec-audit-exact",
        evidence_path=str(evidence_dir),
        evidence_digest=ev_digest,
        disposition="FINDINGS",
        findings=(
            {
                "finding_id": "AF-1",
                "status": "NEW",
                "severity": "major",
                "description": "Post completion defect",
                "evidence_refs": ["src/value.txt"],
                "violated_obligation": "OBL-1",
            },
        ),
    )

    arbiter_calls: list[dict[str, Any]] = []

    def mock_arbiter(snapshot_path, candidate_digest, review_gen, findings, goal, **kwargs):
        arbiter_calls.append({
            "snapshot_path": snapshot_path,
            "candidate_digest": candidate_digest,
            "review_gen": review_gen,
            "findings": findings,
            "goal": goal,
            "kwargs": kwargs,
        })
        return FindingArbiterResult(
            execution_id="arbiter-exact-1",
            candidate_digest=candidate_digest,
            review_generation=review_gen,
            decisions=(
                FindingDecision(
                    "AF-1", "UPHOLD", True,
                    rationale="Arbiter confirms defect.",
                    closure_criterion="Fix defect.",
                ),
            ),
            audit_digest=kwargs.get("audit_digest"),
            finding_content_digest=kwargs.get("finding_content_digest"),
        )

    engine = SimpleHarnessEngine(
        workspace,
        audit_executor=lambda *_a, **_k: audit_exec_result,
        arbiter_executor=mock_arbiter,
        projector=project,
    )
    engine.init_task("task-audit-arbiter", goal="Test audit arbiter", scopes=("src",))

    store = engine._store("task-audit-arbiter", 3)
    candidate = store.round_dir / "snapshots" / "snapshot-1"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src" / "value.txt").write_text("v1", encoding="utf-8")
    cand_digest = engine._candidate_digest(candidate)
    (engine._task_dir("task-audit-arbiter") / "workspace" / "src" / "value.txt").write_text("v1", encoding="utf-8")

    store.create(
        conversation_id="agy-1",
        scope_digest=hashlib.sha256(json.dumps(["src"], separators=(",", ":")).encode()).hexdigest(),
        predecessor_digest="b" * 64,
        completed_review_digests=("a" * 64, "b" * 64),
    )
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=cand_digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    audited = engine.audit("task-audit-arbiter")
    assert audited.audit_ref is not None

    # 1. Authority is invoked exactly once with audit_digest and finding_content_digest
    reopened = engine.reopen("task-audit-arbiter", decisions=())
    assert len(arbiter_calls) == 1
    call = arbiter_calls[0]
    assert call["kwargs"]["audit_digest"] == audited.audit_ref.digest
    assert call["kwargs"]["finding_content_digest"] is not None
    assert len(call["kwargs"]["finding_content_digest"]) == 64
    assert reopened.phase == "REPAIR_REQUIRED"


def test_engine_generation_three_audit_arbiter_internal_typeerror_propagates_without_redispatch(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("v1", encoding="utf-8")

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("v1", encoding="utf-8")
        return destination

    evidence_dir = tmp_path / "audit-ev"
    evidence_dir.mkdir()
    (evidence_dir / "audit.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(evidence_dir, unit_id="exec-audit-err", quiescent=True)
    ev_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest

    audit_exec_result = AuditExecutionResult(
        execution_id="exec-audit-err",
        evidence_path=str(evidence_dir),
        evidence_digest=ev_digest,
        disposition="FINDINGS",
        findings=(
            {
                "finding_id": "AF-1",
                "status": "NEW",
                "severity": "major",
                "description": "Post completion defect",
                "evidence_refs": ["src/value.txt"],
                "violated_obligation": "OBL-1",
            },
        ),
    )

    arbiter_call_count = 0

    def faulty_arbiter(snapshot_path, candidate_digest, review_gen, findings, goal, **kwargs):
        nonlocal arbiter_call_count
        arbiter_call_count += 1
        # Simulate an internal bug inside the arbiter authority that raises TypeError
        raise TypeError("internal arbiter arithmetic failure: unsupported operand type")

    engine = SimpleHarnessEngine(
        workspace,
        audit_executor=lambda *_a, **_k: audit_exec_result,
        arbiter_executor=faulty_arbiter,
        projector=project,
    )
    engine.init_task("task-arbiter-err", goal="Test arbiter error propagation", scopes=("src",))

    store = engine._store("task-arbiter-err", 3)
    candidate = store.round_dir / "snapshots" / "snapshot-1"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src" / "value.txt").write_text("v1", encoding="utf-8")
    cand_digest = engine._candidate_digest(candidate)
    (engine._task_dir("task-arbiter-err") / "workspace" / "src" / "value.txt").write_text("v1", encoding="utf-8")

    store.create(
        conversation_id="agy-1",
        scope_digest=hashlib.sha256(json.dumps(["src"], separators=(",", ":")).encode()).hexdigest(),
        predecessor_digest="b" * 64,
        completed_review_digests=("a" * 64, "b" * 64),
    )
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=cand_digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    audited = engine.audit("task-arbiter-err")
    assert audited.audit_ref is not None

    # Verify that internal TypeError propagates directly out and arbiter is called EXACTLY ONCE (no redispatch/retry)
    with pytest.raises(TypeError, match="internal arbiter arithmetic failure"):
        engine.reopen("task-arbiter-err", decisions=())

    assert arbiter_call_count == 1, "Arbiter authority must be called exactly once without retry on TypeError"


def test_engine_generation_three_audit_arbiter_rejects_missing_digest_parameters_without_fallback_retry(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "value.txt").write_text("v1", encoding="utf-8")

    def project(_workspace: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "src").mkdir()
        (destination / "src" / "value.txt").write_text("v1", encoding="utf-8")
        return destination

    evidence_dir = tmp_path / "audit-ev"
    evidence_dir.mkdir()
    (evidence_dir / "audit.json").write_text("{}", encoding="utf-8")
    _write_test_closure_receipt(evidence_dir, unit_id="exec-audit-legacy", quiescent=True)
    ev_digest = capture_candidate_identity(evidence_dir, root_binding="evidence").digest

    audit_exec_result = AuditExecutionResult(
        execution_id="exec-audit-legacy",
        evidence_path=str(evidence_dir),
        evidence_digest=ev_digest,
        disposition="FINDINGS",
        findings=(
            {
                "finding_id": "AF-1",
                "status": "NEW",
                "severity": "major",
                "description": "Post completion defect",
                "evidence_refs": ["src/value.txt"],
                "violated_obligation": "OBL-1",
            },
        ),
    )

    arbiter_call_count = 0

    def legacy_arbiter_without_digests(snapshot_path, candidate_digest, review_gen, findings, goal):
        nonlocal arbiter_call_count
        arbiter_call_count += 1
        return FindingArbiterResult(
            execution_id="arbiter-legacy-1",
            candidate_digest=candidate_digest,
            review_generation=review_gen,
            decisions=(
                FindingDecision(
                    "AF-1", "UPHOLD", True,
                    rationale="Legacy arbiter confirms defect.",
                    closure_criterion="Fix defect.",
                ),
            ),
        )

    engine = SimpleHarnessEngine(
        workspace,
        audit_executor=lambda *_a, **_k: audit_exec_result,
        arbiter_executor=legacy_arbiter_without_digests,
        projector=project,
    )
    engine.init_task("task-legacy-arbiter", goal="Test legacy arbiter signature rejection", scopes=("src",))

    store = engine._store("task-legacy-arbiter", 3)
    candidate = store.round_dir / "snapshots" / "snapshot-1"
    (candidate / "src").mkdir(parents=True)
    (candidate / "src" / "value.txt").write_text("v1", encoding="utf-8")
    cand_digest = engine._candidate_digest(candidate)
    (engine._task_dir("task-legacy-arbiter") / "workspace" / "src" / "value.txt").write_text("v1", encoding="utf-8")

    store.create(
        conversation_id="agy-1",
        scope_digest=hashlib.sha256(json.dumps(["src"], separators=(",", ":")).encode()).hexdigest(),
        predecessor_digest="b" * 64,
        completed_review_digests=("a" * 64, "b" * 64),
    )
    seal_tree_read_only(candidate)
    store.freeze(candidate_digest=cand_digest, candidate_path=str(candidate))
    store.record_finish(_finish())
    store.record_claude_review(claude_pass())
    store.record_finding_decision(decisions=())

    audited = engine.audit("task-legacy-arbiter")
    assert audited.audit_ref is not None

    # Under the old code, TypeError was caught and arbiter retried without keyword arguments.
    # Now, TypeError propagates immediately without redispatch.
    with pytest.raises(TypeError, match="unexpected keyword argument"):
        engine.reopen("task-legacy-arbiter", decisions=())

    assert arbiter_call_count == 0, "Call failed at signature binding without fallback retry"


def test_idle_existing_task_can_opt_in_once_and_preserves_capability_on_resume(tmp_path, monkeypatch):
    import sys
    workspace = tmp_path / 'host'; (workspace/'src').mkdir(parents=True)
    (workspace/'src'/'value.py').write_text('value = 1\n')
    def project(source, destination, scopes):
        shutil.copytree(source/'src', destination/'src'); return destination
    engine = SimpleHarnessEngine(workspace, projector=project)
    config = engine.init_task('db-task', goal='Implement it', scopes=('src',))
    # Here the observable boundary is idle opt-in persistence, not native MCP.
    monkeypatch.setattr(engine, '_assert_handoff_quiescent', lambda *args: None)
    monkeypatch.setattr(engine, '_run_locked', lambda *args, **kwargs: 'dispatch')
    assert engine.run('db-task', local_db='fixture', local_db_python=sys.executable) == 'dispatch'
    config_path = Path(config['canonical_workspace_path']).parent/'task.json'
    configured = json.loads(config_path.read_text())['local_db']
    assert configured['database'] == 'fixture' and configured['write'] is False
    assert engine.run('db-task') == 'dispatch'
    assert engine.run('db-task', local_db='fixture', local_db_python=sys.executable) == 'dispatch'
    assert json.loads(config_path.read_text())['local_db'] == configured
    with pytest.raises(EngineExecutionError, match='cannot be changed'):
        engine.run('db-task', local_db='fixture', local_db_write=True, local_db_python=sys.executable)
    assert json.loads(config_path.read_text())['local_db'] == configured


def test_local_db_write_flag_cannot_enable_access_without_named_database(tmp_path):
    engine = SimpleHarnessEngine(tmp_path)
    with pytest.raises(EngineExecutionError, match='require --local-db'):
        engine.init_task('invalid', goal='Implement it', scopes=('src',), local_db_write=True)
    assert not (tmp_path/'.claude-agy-teamwork/tasks/invalid/task.json').exists()


def _native_withdrawable_attempt(tmp_path):
    from tests.test_review_recovery import engine_attempt
    from tests.test_native_boost import _native_stream
    engine, live, evidence, _ = engine_attempt(tmp_path)
    stream = _native_stream(tmp_path / 'native')
    (evidence/'agy.stdout.ndjson').write_text(stream)
    events=[json.loads(line) for line in stream.splitlines()]
    finish_step=events[-2]['step_update']['step_index']
    outcome=json.loads((evidence/'outcome.json').read_text())
    outcome.update(execution_mode='native-boost', settled=True, task_id='task', round_number=1,
                   finish=events[-1]['result']['structured_output'])
    (evidence/'outcome.json').write_text(json.dumps(outcome))
    engine._assert_handoff_quiescent=lambda *args:None
    state=engine.status('task')
    binding=dict(provider_evidence=evidence, expected_round=1, expected_revision=state.revision,
                 conversation_id=state.conversation_id, expected_finish_step=finish_step,
                 candidate_digest=engine._candidate_digest(live))
    return engine,live,evidence,binding


def test_withdraw_finish_invalidates_old_report_without_mutating_stream(tmp_path):
    engine,live,evidence,binding=_native_withdrawable_attempt(tmp_path)
    before=(evidence/'agy.stdout.ndjson').read_bytes()
    disposition=engine.withdraw_finish('task',**binding)
    assert disposition['state']=='withdrawn'
    assert (evidence/'agy.stdout.ndjson').read_bytes()==before
    assert engine.status('task').phase=='PRODUCING'
    with pytest.raises(EngineExecutionError,match='withdrawn'):
        engine.recover_finish('task',provider_evidence=evidence)


@pytest.mark.parametrize('defect',['round','revision','conversation','finish','candidate','phase','provider'])
def test_withdraw_finish_requires_exact_idle_current_attempt(tmp_path,defect,monkeypatch):
    engine,live,evidence,binding=_native_withdrawable_attempt(tmp_path)
    if defect=='round':binding['expected_round']=2
    elif defect=='revision':binding['expected_revision']+=1
    elif defect=='conversation':binding['conversation_id']='other'
    elif defect=='finish':binding['expected_finish_step']+=1
    elif defect=='candidate':binding['candidate_digest']='wrong'
    elif defect=='phase':engine._store('task',1).freeze(candidate_digest=engine._candidate_digest(live),candidate_path=str(live))
    else:monkeypatch.setenv('CLAUDE_AGY_PROVIDER_CONTEXT','1')
    before=(evidence/'outcome.json').read_bytes()
    with pytest.raises((EngineExecutionError,ValueError)):
        engine.withdraw_finish('task',**binding)
    assert (evidence/'outcome.json').read_bytes()==before




def test_withdrawn_projection_does_not_reuse_old_finish_as_new_report(tmp_path):
    from tests.test_native_boost import _native_stream
    from claude_agy_teamwork.provider_runtime import combine_native_boost_streams,parse_agy_stream
    old=_native_stream(tmp_path/'old')
    fresh=[json.loads(line) for line in _native_stream(tmp_path/'fresh').splitlines()]
    fresh=[fresh[0],fresh[-1]]
    combined=combine_native_boost_streams([old],'\n'.join(json.dumps(record) for record in fresh),withdrawn_finish_steps={0:json.loads(old.splitlines()[-2])['step_update']['step_index']})
    with pytest.raises(ValueError,match='finish|current invocation'):
        parse_agy_stream(combined,native_boost=True)




@pytest.mark.usefixtures('semantic_process_observer')
def test_engine_finish_capture_error_fails_explicitly_without_publication(tmp_path,monkeypatch):
    from tests.test_native_boost import _native_stream
    engine,live,evidence,binding=_native_withdrawable_attempt(tmp_path)
    engine.withdraw_finish('task',**binding)
    records=[json.loads(line) for line in _native_stream(tmp_path/'new').splitlines()]
    del records[1]
    records[-2]['step_update']['step_index']=101
    stream='\n'.join(json.dumps(record) for record in records)
    executable=tmp_path/'fake-capture-error-agy'
    executable.write_text('#!/usr/bin/env python3\nprint('+repr(stream)+')\n')
    executable.chmod(0o755)
    monkeypatch.setattr('claude_agy_teamwork.engine.shutil.which',lambda _:str(executable))
    original_capture=engine._candidate_digest
    captures=[]
    def fail_capture(*args):
        captures.append(args)
        if len(captures)>1:raise RuntimeError('candidate capture failed')
        return original_capture(*args)
    monkeypatch.setattr(engine,'_candidate_digest',fail_capture)
    with pytest.raises(RuntimeError,match='provider observation failed') as error:
        engine._execute_agy('WORK','Continue',live,'conversation-1',lambda _:None)
    assert 'candidate capture failed' in str(error.value.callback_error)
    assert engine.status('task').phase=='PRODUCING'


@pytest.mark.parametrize('defect', ['candidate', 'source', 'revision'])
def test_withdrawn_finish_requires_current_binding_before_resume(tmp_path, monkeypatch, defect):
    engine, live, evidence, binding = _native_withdrawable_attempt(tmp_path)
    engine.withdraw_finish('task', **binding)
    before = (evidence / 'outcome.json').read_bytes()
    if defect == 'candidate':
        (live / 'src/value.py').write_text('value = 2\n')
    elif defect == 'source':
        monkeypatch.setattr(engine, '_source_scope_digest', lambda *args: 'changed-source')
    else:
        outcome = json.loads(before)
        outcome['finish_disposition']['revision'] += 1
        (evidence / 'outcome.json').write_text(json.dumps(outcome))
        before = (evidence / 'outcome.json').read_bytes()
    monkeypatch.setattr('claude_agy_teamwork.engine.shutil.which', lambda _: '/nonexistent/agy')
    with pytest.raises(EngineExecutionError, match='withdrawn finish.*current'):
        engine._execute_agy('WORK', 'Resume', live, binding['conversation_id'], lambda _: None)
    assert (evidence / 'outcome.json').read_bytes() == before
    assert len(list(evidence.parent.glob('work-*'))) == 1


def test_drift_before_withdrawal_binds_current_candidate_and_invalidates_old_report(tmp_path):
    engine, live, evidence, binding = _native_withdrawable_attempt(tmp_path)
    old_candidate = binding['candidate_digest']
    (live / 'src/value.py').write_text('value = 2\n')
    binding['candidate_digest'] = engine._candidate_digest(live)
    assert binding['candidate_digest'] != old_candidate
    disposition = engine.withdraw_finish('task', **binding)
    assert disposition['candidate_digest'] == binding['candidate_digest']
    with pytest.raises(EngineExecutionError, match='withdrawn'):
        engine.recover_finish('task', provider_evidence=evidence)

@pytest.mark.parametrize('decision', ['continue', 'recapture', 'recover', 'stop'])
def test_host_warning_waits_for_to_without_discarding_finish(tmp_path, decision):
    workspace = tmp_path / 'host'
    workspace.mkdir()
    (workspace / 'src').mkdir()
    (workspace / 'src' / 'value.txt').write_text('host')
    calls = []
    def project(_workspace, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'src').mkdir()
        (destination / 'src' / 'value.txt').write_text('host')
        return destination
    def agy(kind, prompt, cwd, conversation, observe):
        calls.append(kind)
        observe('current')
        (workspace / 'src' / 'value.txt').write_text('user edit')
        (cwd / 'src' / 'value.txt').write_text('candidate')
        return AgyExecutionResult(FinishResult('', (), ('',), False, ('open', 'open')), 'current')
    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    engine.init_task('warning', goal='work', scopes=('src',))
    (engine._task_dir('warning') / 'provider-evidence').mkdir()
    waiting = engine.run('warning')
    assert waiting.phase == 'PRODUCING'
    pending = engine._config('warning')['safety_warning']
    assert pending['finish']['internal_review_completed'] is False
    assert Path(pending['candidate_path']).is_dir()
    assert engine.run('warning') == waiting
    with pytest.raises(EngineExecutionError, match='TO'):
        engine.import_review('warning', review=claude_pass(candidate_digest=pending['candidate_digest']))
    if decision in ('recapture', 'recover'):
        # This injected executor supplies no original ACK/outcome. TO cannot
        # replace that missing authority; actual eligible counterparts above
        # exercise recapture/recover through the production boundary.
        with pytest.raises(EngineExecutionError, match='original finish binding'):
            engine.resolve_safety_warning('warning', decision=decision, reason='inspected host and selected candidate; writer has ended')
        assert engine.status('warning') == waiting
        assert engine._config('warning')['safety_warning'] == pending
        assert calls == ['WORK']
        assert (workspace / 'src' / 'value.txt').read_text() == 'user edit'
        return
    result = engine.resolve_safety_warning('warning', decision=decision, reason='inspected host and selected candidate; writer has ended')
    assert result.phase == ('PRODUCING' if decision == 'stop' else 'FROZEN')
    if decision != 'stop':
        assert result.finish.internal_review_completed is False
        assert result.finish.unresolved_blockers == ('open', 'open')
    assert calls == ['WORK']
    assert (workspace / 'src' / 'value.txt').read_text() == 'user edit'


def test_internal_incomplete_report_submits_without_quality_claim(tmp_path):
    workspace = tmp_path / 'host'
    workspace.mkdir()
    def project(_workspace, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('candidate')
        return destination
    def agy(kind, prompt, cwd, conversation, observe):
        observe('current')
        return AgyExecutionResult(FinishResult('', (), ('',), False, ('blocker',)), 'current')
    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    engine.init_task('report', goal='work', scopes=('value.txt',))
    result = engine.run('report')
    assert result.phase == 'FROZEN'
    assert result.finish.internal_review_completed is False
    assert result.finish.unresolved_blockers == ('blocker',)
    assert result.claude_review_ref is None

@pytest.mark.parametrize('fault', ['copy', 'readonly'])
def test_snapshot_warning_holds_and_to_continue_uses_actual_digest(tmp_path, monkeypatch, fault):
    from claude_agy_teamwork import engine as module
    workspace = tmp_path / 'host'; workspace.mkdir()
    def project(_source, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('candidate')
        return destination
    def agy(kind, prompt, cwd, conversation, observe):
        observe('current')
        return AgyExecutionResult(_finish(), 'current')
    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    engine.init_task('snapshot', goal='work', scopes=('value.txt',))
    (engine._task_dir('snapshot') / 'provider-evidence').mkdir()
    if fault == 'copy':
        original = module._copy_snapshot_file
        def changed(source, target):
            result = original(source, target)
            Path(target).write_text('copied actual candidate')
            return result
        monkeypatch.setattr(module, '_copy_snapshot_file', changed)
    else:
        monkeypatch.setattr(module, 'require_tree_read_only', lambda *_: (_ for _ in ()).throw(module.SecurityError('readonly unsupported')))
    held = engine.run('snapshot')
    assert held.phase == 'PRODUCING'
    warning = engine._config('snapshot')['safety_warning']
    assert warning['warnings']
    result = engine.resolve_safety_warning('snapshot', decision='continue', reason='inspected selected candidate and actual runtime is quiescent')
    assert result.phase == 'FROZEN'
    assert result.candidate_digest == engine._candidate_digest(Path(result.candidate_path))
    assert result.claude_review_ref is None
    reviewed = engine.import_review('snapshot', review=claude_pass(candidate_digest=result.candidate_digest))
    assert reviewed.phase == 'REVIEWED'


def test_postpublication_drift_waits_then_rebinds_and_rejects_stale_review(tmp_path):
    workspace = tmp_path / 'host'; workspace.mkdir()
    def project(_source, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('candidate')
        return destination
    def agy(kind, prompt, cwd, conversation, observe):
        observe('current'); return AgyExecutionResult(_finish(), 'current')
    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    engine.init_task('drift', goal='work', scopes=('value.txt',))
    (engine._task_dir('drift') / 'provider-evidence').mkdir()
    frozen = engine.run('drift')
    selected = Path(frozen.candidate_path)
    engine._make_owner_writable(selected)
    (selected / 'value.txt').write_text('actual changed snapshot')
    assert engine.import_review('drift', review=claude_pass(candidate_digest=frozen.candidate_digest)) == frozen
    assert engine._config('drift')['safety_warning']['candidate_digest'] != frozen.candidate_digest
    rebound = engine.resolve_safety_warning('drift', decision='continue', reason='inspected changed actual snapshot; writer ended')
    assert rebound.phase == 'FROZEN'
    assert rebound.candidate_digest == engine._candidate_digest(selected)
    with pytest.raises(EngineExecutionError, match='digest mismatch'):
        engine.import_review('drift', review=claude_pass(candidate_digest=frozen.candidate_digest))
    assert engine.import_review('drift', review=claude_pass(candidate_digest=rebound.candidate_digest)).phase == 'REVIEWED'


@pytest.mark.parametrize('failures', [2, 3])
def test_finalize_retry_approval_is_finite_and_same_candidate(tmp_path, failures):
    workspace = tmp_path / 'host'; workspace.mkdir()
    def project(_source, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('candidate')
        return destination
    calls = []
    def agy(kind, prompt, cwd, conversation, observe):
        calls.append(kind)
        observe('agy-1')
        raise RuntimeError('transport still unavailable')
    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project)
    engine.init_task('retry', goal='work', scopes=('value.txt',))
    (engine._task_dir('retry') / 'provider-evidence').mkdir()
    _seed_frozen_round(engine, 'retry')
    for _ in range(2):
        with pytest.raises(RuntimeError): engine.run('retry')
    if failures == 3:
        state = engine.status('retry')
        engine.approve_finalize_retry('retry', conversation_id='agy-1', candidate_digest=state.candidate_digest,
            additional_attempts=1, cause_resolution='transport endpoint restored and checked')
        with pytest.raises(RuntimeError): engine.run('retry')
    state = engine.status('retry')
    with pytest.raises(EngineExecutionError, match='finite retry approval'): engine.run('retry')
    approved = engine.approve_finalize_retry('retry', conversation_id='agy-1', candidate_digest=state.candidate_digest,
        additional_attempts=1, cause_resolution='transport endpoint restored and checked')
    assert approved.finalize_retry_limit == failures + 1
    with pytest.raises(RuntimeError): engine.run('retry')
    with pytest.raises(EngineExecutionError, match='finite retry approval'): engine.run('retry')
    assert calls == ['FINALIZE'] * (failures + 1)

@pytest.mark.parametrize('fault', ['snapshot', 'readonly', 'host'])
def test_finalize_valid_finish_preserves_selected_warning_and_waits_for_to(tmp_path, fault):
    workspace = tmp_path / 'host'; workspace.mkdir()
    (workspace / 'value.txt').write_text('host original')
    def project(_source, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('candidate')
        return destination
    calls = []
    engine = SimpleHarnessEngine(workspace, projector=project)
    engine.init_task('final-warning', goal='work', scopes=('value.txt',))
    (engine._task_dir('final-warning') / 'provider-evidence').mkdir()
    original = _seed_frozen_round(engine, 'final-warning')
    state = engine.status('final-warning')
    snapshot = Path(state.candidate_path)
    def finalize(kind, prompt, cwd, conversation, observe):
        calls.append(kind); observe(conversation)
        if fault == 'host':
            (workspace / 'value.txt').write_text('user host edit')
        else:
            engine._make_owner_writable(snapshot)
            if fault == 'snapshot': (snapshot / 'value.txt').write_text('actual selected snapshot')
        return AgyExecutionResult(_finish(), conversation)
    engine.agy_executor = finalize
    held = engine.run('final-warning')
    assert held.phase == 'FROZEN'
    assert held.finish == _finish()
    assert held.finalize_failures == 0
    assert held.active_operation is None
    pending = engine._config('final-warning')['safety_warning']
    assert pending['finish']['work_summary'] == _finish().work_summary
    assert pending['candidate_digest'] == engine._candidate_digest(snapshot)
    assert engine.run('final-warning') == held
    with pytest.raises(EngineExecutionError, match='TO'):
        engine.import_review('final-warning', review=claude_pass(candidate_digest=pending['candidate_digest']))
    selected = engine.resolve_safety_warning('final-warning', decision='continue',
        reason='inspected original finish and settled selected candidate')
    assert selected.finish == held.finish and selected.finalize_failures == 0
    assert selected.candidate_digest == pending['candidate_digest']
    assert calls == ['FINALIZE']
    assert engine.import_review('final-warning', review=claude_pass(candidate_digest=selected.candidate_digest)).phase == 'REVIEWED'
    if fault == 'host': assert (workspace / 'value.txt').read_text() == 'user host edit'

@pytest.mark.parametrize('consumer', ['audit', 'reopen'])
def test_clean_snapshot_warning_requires_fresh_cro_after_to_continue(tmp_path, consumer):
    workspace = tmp_path / 'host'; workspace.mkdir()
    def project(_source, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('candidate')
        return destination
    def agy(kind, prompt, cwd, conversation, observe):
        observe('current'); return AgyExecutionResult(_finish(), 'current')
    audits = []
    def auditor(path, digest, prompt):
        audits.append((path, digest))
        return _make_audit_result(tmp_path / ('audit-' + str(len(audits))), 'AUDIT-F',
            execution_id='audit-exec-' + str(len(audits)))
    engine = SimpleHarnessEngine(workspace, agy_executor=agy, projector=project, audit_executor=auditor)
    engine.init_task('clean-warning', goal='work', scopes=('value.txt',))
    (engine._task_dir('clean-warning') / 'provider-evidence').mkdir()
    frozen = engine.run('clean-warning')
    engine.import_review('clean-warning', review=claude_pass(candidate_digest=frozen.candidate_digest))
    clean = engine.decide('clean-warning', decisions=())
    assert clean.phase == 'CLEAN'
    if consumer == 'reopen': clean = engine.audit('clean-warning')
    snapshot = Path(clean.candidate_path)
    engine._make_owner_writable(snapshot)
    (snapshot / 'value.txt').write_text('changed after CLEAN')
    held = engine.audit('clean-warning') if consumer == 'audit' else engine.reopen('clean-warning', decisions=())
    assert held == clean
    assert len(audits) == (0 if consumer == 'audit' else 1)
    with pytest.raises(EngineExecutionError, match='TO'):
        engine.decide('clean-warning', decisions=())
    rebound = engine.resolve_safety_warning('clean-warning', decision='continue',
        reason='inspected changed selected snapshot; original writer has ended')
    assert rebound.phase == 'FROZEN'
    assert rebound.finish == clean.finish
    assert rebound.candidate_digest == engine._candidate_digest(snapshot) != clean.candidate_digest
    assert rebound.claude_review_ref is None
    assert rebound.audit_ref is None and rebound.audit_decision_ref is None
    assert rebound.finding_decision_ref is None and not rebound.current_checks
    with pytest.raises(EngineExecutionError, match='CLEAN'):
        engine.audit('clean-warning')
    with pytest.raises(EngineExecutionError, match='digest mismatch'):
        engine.import_review('clean-warning', review=claude_pass(candidate_digest=clean.candidate_digest))
    engine.import_review('clean-warning', review=claude_pass(candidate_digest=rebound.candidate_digest))
    assert engine.decide('clean-warning', decisions=()).phase == 'CLEAN'
    audited = engine.audit('clean-warning')
    assert audited.audit_ref is not None
    assert audits[-1] == (snapshot, rebound.candidate_digest)


def test_to_continue_unsealed_missing_finish_authorizes_only_existing_finalize(tmp_path):
    from claude_agy_teamwork import engine as module
    workspace = tmp_path / 'host'; workspace.mkdir()
    def project(_source, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('candidate')
        return destination
    calls = []
    def finalize(kind, prompt, cwd, conversation, observe):
        calls.append((kind, conversation)); observe(conversation)
        return AgyExecutionResult(_finish(), conversation)
    engine = SimpleHarnessEngine(workspace, projector=project, agy_executor=finalize)
    engine.init_task('readonly-finalize', goal='work', scopes=('value.txt',))
    (engine._task_dir('readonly-finalize') / 'provider-evidence').mkdir()
    _seed_frozen_round(engine, 'readonly-finalize')
    original = engine.status('readonly-finalize')
    engine._make_owner_writable(Path(original.candidate_path))
    held = engine.run('readonly-finalize')
    assert held == original and held.finish is None
    assert calls == []
    approved = engine.resolve_safety_warning('readonly-finalize', decision='continue',
        reason='actual same candidate and local quiescence confirmed; continue missing terminal report')
    assert approved == original and approved.finish is None
    assert calls == []
    with pytest.raises(RoundStateError):
        engine.decide('readonly-finalize', decisions=())
    finished = engine.run('readonly-finalize')
    assert finished.phase == 'FROZEN' and finished.finish == _finish()
    assert calls == [('FINALIZE', original.conversation_id)]
    assert finished.candidate_digest == original.candidate_digest
    assert finished.claude_review_ref is None

@pytest.mark.parametrize('operation_active', [False, True])
@pytest.mark.parametrize('budget_preapproved', [False, True])
def test_to_readonly_continue_preserves_failed_finalize_and_finite_retry_budget(tmp_path, operation_active, budget_preapproved):
    from dataclasses import replace
    workspace = tmp_path / 'host'; workspace.mkdir()
    def project(_source, destination, _scopes):
        destination.mkdir(parents=True)
        (destination / 'value.txt').write_text('candidate')
        return destination
    calls = []
    def finalize(kind, prompt, cwd, conversation, observe):
        calls.append((kind, conversation)); observe(conversation)
        if len(calls) <= 2: raise RuntimeError('transport unavailable')
        return AgyExecutionResult(_finish(), conversation)
    engine = SimpleHarnessEngine(workspace, projector=project, agy_executor=finalize)
    engine.init_task('retry-warning', goal='work', scopes=('value.txt',))
    (engine._task_dir('retry-warning') / 'provider-evidence').mkdir()
    _seed_frozen_round(engine, 'retry-warning')
    for _ in range(2):
        with pytest.raises(RuntimeError): engine.run('retry-warning')
    failed = engine.status('retry-warning')
    approved = engine.approve_finalize_retry('retry-warning', conversation_id=failed.conversation_id,
        candidate_digest=failed.candidate_digest, additional_attempts=1,
        cause_resolution='restored and checked the unavailable transport endpoint') if budget_preapproved else failed
    if operation_active:
        approved = engine._store('retry-warning', approved.round_number)._write_state(replace(approved,
            active_operation=replace(approved.active_operation, status='RUNNING')))
    engine._make_owner_writable(Path(approved.candidate_path))
    assert engine.run('retry-warning') == approved
    assert len(calls) == 2
    if operation_active:
        with pytest.raises(EngineExecutionError):
            engine.resolve_safety_warning('retry-warning', decision='continue', reason='candidate inspected')
        assert engine.status('retry-warning') == approved
        assert len(calls) == 2
        return
    continued = engine.resolve_safety_warning('retry-warning', decision='continue',
        reason='same actual candidate and terminal failed finalizer confirmed quiescent')
    assert continued == approved
    assert continued.finish is None
    assert continued.finalize_failures == 2 and continued.finalize_retry_limit == (3 if budget_preapproved else 2)
    assert continued.active_operation.error == failed.active_operation.error
    if not budget_preapproved:
        with pytest.raises(EngineExecutionError, match='finite retry approval'):
            engine.run('retry-warning')
        assert len(calls) == 2
        engine.approve_finalize_retry('retry-warning', conversation_id=failed.conversation_id,
            candidate_digest=failed.candidate_digest, additional_attempts=1,
            cause_resolution='restored and checked the unavailable transport endpoint')
    finished = engine.run('retry-warning')
    assert finished.finish == _finish() and finished.phase == 'FROZEN'
    assert finished.finalize_failures == 2 and finished.finalize_retry_limit == 3
    assert calls == [('FINALIZE', failed.conversation_id)] * 3
    assert finished.claude_review_ref is None










def _prepare_observed_engine_completion(tmp_path, monkeypatch, records, parent, *, provider_extra=''):
    """Actual provider only; production engine/OS/parser/store remain intact."""
    import shutil
    from tests.test_review_recovery import engine_attempt
    from tests.test_provider_runtime_simple import _current_parent_finish_script
    from claude_agy_teamwork import engine as module
    engine, live, old, _ = engine_attempt(tmp_path)
    shutil.rmtree(old)
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    executable = tmp_path / 'observed-agy'
    calls = tmp_path / 'observed-dispatches'
    executable.write_text('#!/usr/bin/env python3\nimport json,sys\nfrom pathlib import Path\n'
        + _current_parent_finish_script(parent) + provider_extra
        + f'with Path({str(calls)!r}).open("a") as f:f.write("dispatch\\n")\n'
        + 'print(' + repr('\n'.join(map(json.dumps, records))) + ',flush=True)\n')
    executable.chmod(0o755)
    monkeypatch.setattr(module.shutil, 'which', lambda _: str(executable))
    return engine, live, calls
