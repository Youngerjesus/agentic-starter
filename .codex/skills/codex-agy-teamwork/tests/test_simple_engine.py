from __future__ import annotations

import os
import json
import hashlib
import subprocess
import threading
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from typing import Any

import pytest

pytestmark = pytest.mark.usefixtures("semantic_process_observer")

from codex_agy_teamwork.engine import (
    AgyExecutionResult,
    EngineExecutionError,
    SimpleHarnessEngine,
)
from tests.review_fixtures import codex_findings, codex_pass
from codex_agy_teamwork.round_state import (
    AuditExecutionResult,
    FinishResult,
    FindingArbiterResult,
    FindingDecision,
    RepairObligation,
    RoundStateError,
    RoundStateStore,
)
from codex_agy_teamwork.security import capture_candidate_identity, seal_tree_read_only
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
    codex_calls: list[str] = []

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

    def codex(candidate_path: Path, candidate_digest: str, prompt: str):
        codex_calls.append(candidate_digest)
        if len(codex_calls) == 1:
            return codex_findings({
                "finding_id": "F-1",
                "status": "NEW",
                "severity": "major",
                "description": "Reconnect loses queued rows",
                "evidence_refs": ["tests/test_reconnect.py::test_queued_rows"],
            }, candidate_digest=candidate_digest)
        return codex_pass(candidate_digest=candidate_digest)

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-1", goal="Implement it", scopes=("src",))

    first = engine.run("task-1")
    assert first.phase == "FROZEN"
    first = engine.import_review(
        "task-1", review=codex(Path(first.candidate_path or ""), first.candidate_digest or "", "")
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
            task_file = workspace / ".codex-agy-teamwork" / "task-1" / "task.json"
            task_config = json.loads(task_file.read_text(encoding="utf-8"))
            task_config["conversation_id"] = "agy-1"
            task_file.write_text(json.dumps(task_config), encoding="utf-8")
        second = engine.run("task-1")
    else:
        second = engine.run("task-1", new_conversation=new_conversation)
    assert second.phase == "FROZEN"
    second = engine.import_review(
        "task-1", review=codex(Path(second.candidate_path or ""), second.candidate_digest or "", "")
    )
    assert second.phase == "REVIEWED"
    clean = engine.decide(
        "task-1",
        decisions=(
            FindingDecision("F-1", "RESOLVED", False, ("Codex PASS and tests",)),
        ),
    )
    assert clean.phase == "CLEAN"
    expected_conversations = [None, None if new_conversation else "agy-1"]
    if failure:
        expected_conversations.append(None if failure == "pre_init" else "agy-2")
    assert agy_conversations == expected_conversations
    assert second.conversation_id == ("agy-2" if new_conversation else "agy-1")
    assert len(codex_calls) == 2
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
    assert partial.codex_review_ref is None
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
    monkeypatch.setenv("CODEX_AGY_PROVIDER_CONTEXT", "1")
    with pytest.raises(EngineExecutionError, match="provider invocation"):
        engine.reframe("task-1", **kwargs)
    assert store.load() == before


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
    codex_calls: list[tuple[Path, str]] = []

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

    def codex(candidate_path: Path, candidate_digest: str, _prompt: str):
        codex_calls.append((candidate_path, candidate_digest))
        if len(codex_calls) == 1:
            return codex_findings({
                "finding_id": "F-1",
                "status": "NEW",
                "severity": "major",
                "description": "Repair generation one",
                "evidence_refs": ["value.txt"],
            }, candidate_digest=candidate_digest)
        return codex_pass(candidate_digest=candidate_digest)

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
        review=codex(first_snapshot, first.candidate_digest or "", ""),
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

    def codex(*_args):
        nonlocal review_calls
        review_calls += 1
        return codex_pass()

    monkeypatch.setattr(
        "codex_agy_teamwork.engine.shutil.which", lambda _name: str(executable)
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
        "codex_agy_teamwork.engine.shutil.which", lambda _name: str(executable)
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

    def codex(*_args):
        nonlocal review_calls
        review_calls += 1
        return codex_pass()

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

    def codex(*_args):
        nonlocal review_calls
        review_calls += 1
        return codex_pass()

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

    def codex(*_args):
        nonlocal review_calls
        review_calls += 1
        return codex_pass()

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

    def codex(*_args):
        nonlocal review_calls
        review_calls += 1
        return codex_pass()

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

    def codex(*_args):
        nonlocal review_calls
        review_calls += 1
        if review_calls == 1:
            return codex_findings({
                "finding_id": "F-1",
                "status": "NEW",
                "severity": "major",
                "description": "Repair is required",
                "evidence_refs": ["value.txt"],
            }, candidate_digest=_args[1])
        return codex_pass(candidate_digest=_args[1])

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-repair-finish", goal="Implement it", scopes=("value.txt",))
    first = engine.run("task-repair-finish")
    first = engine.import_review(
        "task-repair-finish",
        review=codex(Path(first.candidate_path or ""), first.candidate_digest or "", ""),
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
        review=codex(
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

    def codex(_path: Path, _digest: str, _prompt: str):
        nonlocal review_calls
        review_calls += 1
        return codex_findings({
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
        review=codex(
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
    assert state.codex_review_ref is None
    assert state.review_generation == 1
    assert review_calls == 1
    assert engine._config("task-no-progress")["diagnostics"]
    reviewed = engine.import_review("task-no-progress", review=codex(Path(state.candidate_path), state.candidate_digest, ""))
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
    task_dir = workspace / ".codex-agy-teamwork" / "legacy"
    task_dir.mkdir(parents=True)
    (task_dir / "task.json").write_text(
        json.dumps({
            "schema_version": "codex-agy-task-v1",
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
            review=codex_pass(candidate_digest=frozen.candidate_digest),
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
        review=codex_findings({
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
            review=codex_findings({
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
                review=codex_pass(candidate_digest=state.candidate_digest),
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
        assert release.wait(timeout=5)
        return AgyExecutionResult(_finish(), "agy-1")

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-lock", goal="Implement it", scopes=("value.txt",))

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(engine.run, "task-lock")
        assert entered.wait(timeout=5)
        second = executor.submit(engine.run, "task-lock")
        release.set()
        assert first.result(timeout=5).phase == "FROZEN"
        assert second.result(timeout=5).phase == "FROZEN"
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
        return FindingArbiterResult("actual-codex-run", digest, generation, (decision,))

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
    store.record_codex_review(codex_findings({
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
    codex_calls: list[str] = []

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

    def codex(candidate_path: Path, candidate_digest: str, prompt: str):
        codex_calls.append(candidate_digest)
        return codex_pass()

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
        "task-1", review=codex_pass(candidate_digest=first.candidate_digest)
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
        "task-1", review=codex_pass(candidate_digest=second.candidate_digest)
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
    store.record_codex_review(codex_pass())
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
    store.record_codex_review(codex_pass())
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
    store.record_codex_review(codex_pass())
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
    from codex_agy_teamwork.round_state import AuditExecutionResult
    from codex_agy_teamwork.security import capture_candidate_identity, seal_tree_read_only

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
    store.record_codex_review(codex_pass())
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
    store.record_codex_review(codex_pass())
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
    store.record_codex_review(codex_pass())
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
    from codex_agy_teamwork.engine import ConversationObserver, AgyExecutor, AgyExecutionResult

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
    store.record_codex_review(codex_pass())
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
    store.record_codex_review(codex_pass())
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
    store.record_codex_review(codex_pass())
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
    assert not (tmp_path/'.codex-agy-teamwork/tasks/invalid/task.json').exists()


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
    else:monkeypatch.setenv('CODEX_AGY_PROVIDER_CONTEXT','1')
    before=(evidence/'outcome.json').read_bytes()
    with pytest.raises((EngineExecutionError,ValueError)):
        engine.withdraw_finish('task',**binding)
    assert (evidence/'outcome.json').read_bytes()==before


@pytest.mark.lifecycle
def test_withdrawn_finish_resumes_plain_same_parent_and_requires_fresh_report(tmp_path,monkeypatch):
    from tests.test_native_boost import _native_stream
    from tests.test_review_recovery import _launched_current_completion
    engine, live, evidence, dispatches = _launched_current_completion(tmp_path, monkeypatch, publication_fault=True)
    state = engine.status('task')
    binding = dict(provider_evidence=evidence, expected_round=state.round_number,
        expected_revision=state.revision, conversation_id=state.conversation_id,
        expected_finish_step=json.loads((evidence / 'agy.stdout.ndjson').read_text().splitlines()[-2])['step_update']['step_index'],
        candidate_digest=engine._candidate_digest(live))
    engine.withdraw_finish('task',**binding)
    before=(evidence/'agy.stdout.ndjson').read_bytes()
    records=[json.loads(line) for line in _native_stream(tmp_path/'fresh').splitlines()]
    del records[1]
    records[-2]['step_update']['step_index']=99
    records[-1]['result']['structured_output']['work_summary']='Fresh corrected report'
    from tests.test_provider_runtime_simple import _record_native_parent_finish,_current_parent_finish_script
    from urllib.parse import urlparse,unquote
    old_events = [json.loads(line) for line in (evidence/'agy.stdout.ndjson').read_text().splitlines()]
    _record_native_parent_finish(old_events[1]['step_update']['subagent_info']['subagents'][0]['log_uri'], records[-1]['result']['structured_output'])
    parent=Path(unquote(urlparse(old_events[1]['step_update']['subagent_info']['subagents'][0]['log_uri']).path)).parents[3] / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    stream='\n'.join(json.dumps(record) for record in records)
    executable=tmp_path/'fake-resume-agy'
    calls=tmp_path/'calls.json'
    executable.write_text('#!/usr/bin/env python3\nimport json,sys\nfrom pathlib import Path\n'
        +_current_parent_finish_script(parent)
        +'Path('+repr(str(calls))+').write_text(json.dumps(sys.argv[1:]))\nprint('+repr(stream)+')\n')
    executable.chmod(0o755)
    monkeypatch.setattr('codex_agy_teamwork.engine.shutil.which',lambda _:str(executable))
    result=engine.run('task')
    assert result.phase == 'FROZEN'
    assert result.finish.work_summary=='Fresh corrected report'
    assert result.candidate_digest == engine._candidate_digest(live)
    argv=json.loads(calls.read_text())
    assert '--conversation=conversation-1' in argv
    assert not any(arg.startswith('--print=/boost') for arg in argv)
    assert (evidence/'agy.stdout.ndjson').read_bytes()==before
    outcomes=[json.loads(path.read_text()) for path in evidence.parent.glob('work-*/outcome.json')]
    successor=next(outcome for outcome in outcomes if outcome.get('finish',{}).get('work_summary')=='Fresh corrected report')
    assert str(evidence) in successor['native_prior_refs']


def test_withdrawn_projection_does_not_reuse_old_finish_as_new_report(tmp_path):
    from tests.test_native_boost import _native_stream
    from codex_agy_teamwork.provider_runtime import combine_native_boost_streams,parse_agy_stream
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
    monkeypatch.setattr('codex_agy_teamwork.engine.shutil.which',lambda _:str(executable))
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
    monkeypatch.setattr('codex_agy_teamwork.engine.shutil.which', lambda _: '/nonexistent/agy')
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
        engine.import_review('warning', review=codex_pass(candidate_digest=pending['candidate_digest']))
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
    assert result.codex_review_ref is None

@pytest.mark.parametrize('fault', ['copy', 'readonly'])
def test_snapshot_warning_holds_and_to_continue_uses_actual_digest(tmp_path, monkeypatch, fault):
    from codex_agy_teamwork import engine as module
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
    assert result.codex_review_ref is None
    reviewed = engine.import_review('snapshot', review=codex_pass(candidate_digest=result.candidate_digest))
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
    assert engine.import_review('drift', review=codex_pass(candidate_digest=frozen.candidate_digest)) == frozen
    assert engine._config('drift')['safety_warning']['candidate_digest'] != frozen.candidate_digest
    rebound = engine.resolve_safety_warning('drift', decision='continue', reason='inspected changed actual snapshot; writer ended')
    assert rebound.phase == 'FROZEN'
    assert rebound.candidate_digest == engine._candidate_digest(selected)
    with pytest.raises(EngineExecutionError, match='digest mismatch'):
        engine.import_review('drift', review=codex_pass(candidate_digest=frozen.candidate_digest))
    assert engine.import_review('drift', review=codex_pass(candidate_digest=rebound.candidate_digest)).phase == 'REVIEWED'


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
        engine.import_review('final-warning', review=codex_pass(candidate_digest=pending['candidate_digest']))
    selected = engine.resolve_safety_warning('final-warning', decision='continue',
        reason='inspected original finish and settled selected candidate')
    assert selected.finish == held.finish and selected.finalize_failures == 0
    assert selected.candidate_digest == pending['candidate_digest']
    assert calls == ['FINALIZE']
    assert engine.import_review('final-warning', review=codex_pass(candidate_digest=selected.candidate_digest)).phase == 'REVIEWED'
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
    engine.import_review('clean-warning', review=codex_pass(candidate_digest=frozen.candidate_digest))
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
    assert rebound.codex_review_ref is None
    assert rebound.audit_ref is None and rebound.audit_decision_ref is None
    assert rebound.finding_decision_ref is None and not rebound.current_checks
    with pytest.raises(EngineExecutionError, match='CLEAN'):
        engine.audit('clean-warning')
    with pytest.raises(EngineExecutionError, match='digest mismatch'):
        engine.import_review('clean-warning', review=codex_pass(candidate_digest=clean.candidate_digest))
    engine.import_review('clean-warning', review=codex_pass(candidate_digest=rebound.candidate_digest))
    assert engine.decide('clean-warning', decisions=()).phase == 'CLEAN'
    audited = engine.audit('clean-warning')
    assert audited.audit_ref is not None
    assert audits[-1] == (snapshot, rebound.candidate_digest)


def test_to_continue_unsealed_missing_finish_authorizes_only_existing_finalize(tmp_path):
    from codex_agy_teamwork import engine as module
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
    assert finished.codex_review_ref is None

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
    assert finished.codex_review_ref is None


@pytest.mark.lifecycle
@pytest.mark.parametrize('capability', ['db', 'sdk'])
@pytest.mark.parametrize('fault', ['teardown', 'silent-active', 'harmless', 'output+teardown', 'body+teardown', 'settled', 'settled-persistent', 'callback-base+teardown', 'stdoutwrite', 'stderrwrite', 'closure-receipt', 'closure-registry', 'redaction', 'redaction-primitive'])
def test_current_finish_survives_capability_teardown_and_recovers(tmp_path, monkeypatch, capability, fault):
    """Real WORK, collector, original ACK, store and public recovery; external cleanup faults only."""
    import contextlib
    import sys
    import time
    from types import SimpleNamespace
    from urllib.parse import unquote, urlparse
    from tests.test_native_boost import _native_stream
    from tests.test_provider_runtime_simple import _record_native_parent_finish, _current_parent_finish_script
    from codex_agy_teamwork import engine as module
    import shutil
    from tests.test_review_recovery import engine_attempt
    engine, live, old_evidence, _ = engine_attempt(tmp_path)
    shutil.rmtree(old_evidence)
    records = [json.loads(line) for line in _native_stream(tmp_path / 'fresh').splitlines()]
    records[-2]['step_update']['step_index'] = 99
    if fault in ('redaction', 'redaction-primitive'):
        records[-1]['result']['structured_output']['work_summary'] = 'secret=synthetic-private-finish-value'
    uri = next(child['log_uri'] for record in records
               for child in record.get('step_update', {}).get('subagent_info', {}).get('subagents', []))
    _record_native_parent_finish(uri, records[-1]['result']['structured_output'])
    parent = Path(unquote(urlparse(uri).path)).parents[3] / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    executable = tmp_path / 'fake-capability-agy'
    executable.write_text('#!/usr/bin/env python3\nimport json,sys\nfrom pathlib import Path\n'
        + _current_parent_finish_script(parent) + 'print(' + repr('\n'.join(map(json.dumps, records))) + ')\n')
    executable.chmod(0o755)
    monkeypatch.setattr(module.shutil, 'which', lambda _: str(executable))
    config = engine._config('task')
    @contextlib.contextmanager
    def external_capability(*args, **kwargs):
        if capability == 'db':
            yield 'fixture-project'
        else:
            yield SimpleNamespace(project_id='fixture-project', runtime_root=tmp_path / 'sdk',
                cache_dir=tmp_path / 'sdk/bin/cache', pub_cache_dir=live.parent / 'controls/flutter-pub-cache',
                wrapper_dir=live.parent / 'controls/flutter-sdk-bin')
        if fault in ('silent-active', 'harmless'):
            residual = (live.parent / 'controls/.agents/plugins/mpdb/mcp_config.json' if capability == 'db'
                        else live.parent / 'controls/flutter-sdk-bin/flutter')
            residual.parent.mkdir(parents=True, exist_ok=True)
            if fault == 'silent-active':
                if capability == 'db':
                    private = live.parent / 'local-db-private'; private.mkdir()
                    (private / 'server.py').write_text('print("task DB capability")')
                    (private / 'connection.json').write_text('{}')
                    residual.write_text(json.dumps({'mcpServers': {'db': {'command': config['local_db']['interpreter'],
                        'args': ['-I', str(private / 'server.py'), str(private / 'connection.json')], 'env': {}}}}))
                else:
                    residual.write_text('#!/bin/sh\nexit 0\n'); residual.chmod(0o500)
            else: (live.parent / 'harmless-cache').mkdir()
        if fault in ('teardown', 'output+teardown', 'body+teardown', 'callback-base+teardown'):
            raise RuntimeError(capability + ' teardown failure')
    if capability == 'db':
        config['local_db'] = dict(database='fixture', write=False, interpreter=sys.executable, project_id='fixture-project')
        monkeypatch.setattr(module, 'provision', external_capability)
    else:
        config['flutter_sdk'] = dict(root=str(tmp_path / 'sdk'), head='fixture', version='fixture')
        monkeypatch.setattr(module, 'discover_flutter_sdk', lambda *args, **kwargs: config['flutter_sdk'])
        monkeypatch.setattr(module, 'trusted_host_executable', lambda *args: str(executable))
        monkeypatch.setattr(module, 'provision_flutter_sdk', external_capability)
    engine._atomic_json(live.parent / 'task.json', config)
    if fault in ('output+teardown', 'stdoutwrite', 'stderrwrite'):
        original_write = Path.write_text
        def fail_stderr(path, *args, **kwargs):
            if path.name == ('agy.stdout.ndjson' if fault == 'stdoutwrite' else 'agy.stderr.txt'):
                raise OSError('output persistence failure')
            return original_write(path, *args, **kwargs)
        monkeypatch.setattr(Path, 'write_text', fail_stderr)
    elif fault in ('body+teardown', 'callback-base+teardown'):
        original_capture = engine._candidate_digest
        captures = []
        def fail_once(path):
            captures.append(path)
            if len(captures) == 1:
                if fault == 'callback-base+teardown': raise KeyboardInterrupt('bounded callback interruption')
                raise RuntimeError('finish observation failure')
            return original_capture(path)
        monkeypatch.setattr(engine, '_candidate_digest', fail_once)
    elif fault in ('settled', 'settled-persistent'):
        original_save = engine._atomic_json
        failed = []
        def fail_settled_once(path, value):
            if path.name == 'outcome.json' and value.get('settled') is True and (fault == 'settled-persistent' or not failed):
                failed.append(path)
                raise OSError('settled persistence failure')
            return original_save(path, value)
        monkeypatch.setattr(engine, '_atomic_json', fail_settled_once)
    if fault in ('closure-receipt', 'closure-registry'):
        from codex_agy_teamwork import execution_unit
        original_closure_save = execution_unit._atomic_json
        def fail_closure(path, value):
            selected = 'execution-unit-closure.json' if fault == 'closure-receipt' else 'execution-unit-registry.json'
            if path.name == selected and (fault == 'closure-receipt' or value.get('state') == 'CLOSED'):
                raise OSError('closure destination failure')
            return original_closure_save(path, value)
        monkeypatch.setattr(execution_unit, '_atomic_json', fail_closure)
    elif fault == 'redaction-primitive':
        from codex_agy_teamwork.security import SecurityGuard
        original_redact_primitive = SecurityGuard.redact_secrets
        monkeypatch.setattr(SecurityGuard, 'redact_secrets', lambda *args: (_ for _ in ()).throw(RuntimeError('guard redaction failure')))
    elif fault == 'redaction':
        from codex_agy_teamwork import provider_runtime
        original_redact = provider_runtime.redact_agy_stream
        monkeypatch.setattr(provider_runtime, 'redact_agy_stream', lambda *args: (_ for _ in ()).throw(RuntimeError('stream redaction failure')))
    start = time.monotonic()
    if fault == 'harmless':
        initial = engine.run('task')
        assert initial.phase == 'FROZEN'
    else:
        expected = {'teardown': capability + ' teardown failure', 'silent-active': 'capability cleanup',
                    'output+teardown': 'provider acquisition', 'body+teardown': 'provider observation',
                    'settled': 'settled persistence failure', 'settled-persistent': 'settled persistence failure', 'callback-base+teardown': 'bounded callback interruption', 'stdoutwrite': 'provider acquisition',
                    'stderrwrite': 'provider acquisition', 'closure-receipt': 'provider acquisition',
                    'closure-registry': 'provider acquisition', 'redaction': 'provider acquisition', 'redaction-primitive': 'provider acquisition'}[fault]
        with pytest.raises((KeyboardInterrupt,) if fault == 'callback-base+teardown' else (RuntimeError, OSError), match=expected):
            engine.run('task')
    invocation_ms = (time.monotonic() - start) * 1000
    evidence = next(path.parent for path in old_evidence.parent.glob('work-*/outcome.json') if path.parent != old_evidence)
    outcome = json.loads((evidence / 'outcome.json').read_text())
    if fault == 'redaction-primitive':
        assert outcome['finish'] is None and outcome['secure_persistence_error']
        assert outcome['missing_evidence']
        for persisted in evidence.rglob('*'):
            if persisted.is_file(): assert b'synthetic-private-finish-value' not in persisted.read_bytes()
        monkeypatch.setattr(SecurityGuard, 'redact_secrets', original_redact_primitive)
        start = time.monotonic()
        with pytest.raises(EngineExecutionError): engine.recover_finish('task', provider_evidence=evidence)
        recover_ms = (time.monotonic() - start) * 1000
        print(f'080 endpoint capability={capability} fault={fault} invocation_ms={invocation_ms:.3f} recover_ms={recover_ms:.3f} expected=hold')
        assert engine.status('task').phase == 'PRODUCING'
        return
    assert outcome['finish'] is not None
    assert outcome['conversation_id'] == 'conversation-1'
    if fault in ('teardown', 'output+teardown', 'body+teardown', 'callback-base+teardown'):
        assert outcome['capability_cleanup_errors']
    if fault in ('output+teardown', 'body+teardown', 'callback-base+teardown'):
        assert outcome['provider_error'] and outcome['provider_errors']
    if fault == 'closure-receipt':
        closure = outcome['closure']
    else:
        closure = json.loads((evidence / 'execution-unit/execution-unit-closure.json').read_text())
    assert closure['quiescent'] is True
    if fault in ('closure-receipt', 'closure-registry'):
        monkeypatch.setattr(execution_unit, '_atomic_json', original_closure_save)
    elif fault == 'redaction':
        monkeypatch.setattr(provider_runtime, 'redact_agy_stream', original_redact)
        assert outcome['finish']['work_summary'] == 'secret=[REDACTED]'
        for persisted in evidence.rglob('*'):
            if persisted.is_file(): assert b'synthetic-private-finish-value' not in persisted.read_bytes()
    if fault == 'silent-active':
        with pytest.raises(EngineExecutionError, match='capability cleanup'):
            engine.recover_finish('task', provider_evidence=evidence)
        residual = (live.parent / 'controls/.agents/plugins/mpdb/mcp_config.json' if capability == 'db'
                    else live.parent / 'controls/flutter-sdk-bin/flutter')
        residual.unlink()
    # External grant resolved: same secured completion reaches the existing review boundary.
    start = time.monotonic()
    recovered = engine.recover_finish('task', provider_evidence=evidence)
    recover_ms = (time.monotonic() - start) * 1000
    assert recovered.phase == 'FROZEN'
    assert recovered.finish.work_summary == ('secret=[REDACTED]' if fault == 'redaction' else records[-1]['result']['structured_output']['work_summary'])
    print(f'080 endpoint capability={capability} fault={fault} invocation_ms={invocation_ms:.3f} recover_ms={recover_ms:.3f}')


@pytest.mark.lifecycle
@pytest.mark.parametrize('mutation', ['unchanged', 'write', 'restored-mtime'])
@pytest.mark.parametrize('observation', ['original', 'queued-stream'])
def test_original_finish_fallback_binds_candidate_before_late_capture(tmp_path, monkeypatch, mutation, observation):
    import os
    import time
    from urllib.parse import unquote, urlparse
    from tests.test_native_boost import _native_stream
    from tests.test_provider_runtime_simple import _current_parent_finish_script
    from tests.test_review_recovery import engine_attempt
    from codex_agy_teamwork import engine as module
    import shutil
    engine, live, old, _ = engine_attempt(tmp_path)
    shutil.rmtree(old)
    records = [json.loads(line) for line in _native_stream(tmp_path / 'fallback').splitlines()]
    uri = next(child['log_uri'] for record in records for child in record.get('step_update', {}).get('subagent_info', {}).get('subagents', []))
    parent = Path(unquote(urlparse(uri).path)).parents[3] / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    if observation == 'original':
        records = [record for record in records if record.get('step_update', {}).get('step_type') != 'finish']
    else:
        import time
        original_bind = engine._bind_observed_conversation
        def delayed_bind(*args, **kwargs):
            time.sleep(0.15)
            return original_bind(*args, **kwargs)
        monkeypatch.setattr(engine, '_bind_observed_conversation', delayed_bind)
    executable = tmp_path / 'fallback-agy'
    change = '' if mutation == 'unchanged' else 'target=Path("src/value.py"); previous=target.stat(); target.write_text("value=late\\n")\n'
    if mutation == 'restored-mtime': change += 'os.utime(target, ns=(previous.st_atime_ns, previous.st_mtime_ns))\n'
    executable.write_text('#!/usr/bin/env python3\nimport json,sys,os,time\nfrom pathlib import Path\n'
        + ('print(' + repr(json.dumps(records[0])) + ',flush=True)\n' if observation == 'queued-stream' else '')
        + _current_parent_finish_script(parent) + 'time.sleep(0.03)\n' + change
        + 'print(' + repr('\n'.join(map(json.dumps, records[1:] if observation == 'queued-stream' else records))) + ')\n')
    executable.chmod(0o755)
    monkeypatch.setattr(module.shutil, 'which', lambda _: str(executable))
    start = time.monotonic()
    if mutation == 'unchanged':
        state = engine.run('task')
        invocation_ms = (time.monotonic() - start) * 1000
        assert state.phase == 'FROZEN' and state.finish is not None
        evidence = next((live.parent / 'provider-evidence').glob('work-*'))
        start = time.monotonic()
        assert engine.recover_finish('task', provider_evidence=evidence) == state
        recover_ms = (time.monotonic() - start) * 1000
    else:
        with pytest.raises(EngineExecutionError, match='finish.*candidate|candidate.*finish'):
            engine.run('task')
        invocation_ms = (time.monotonic() - start) * 1000
        evidence = next((live.parent / 'provider-evidence').glob('work-*'))
        outcome = json.loads((evidence / 'outcome.json').read_text())
        assert outcome['finish'] is not None
        assert outcome['finish_observation_source'] == ('stream' if observation == 'queued-stream' else 'original')
        assert outcome['finish_currentness_error']
        start = time.monotonic()
        with pytest.raises(EngineExecutionError, match='finish.*candidate|candidate.*finish'):
            engine.recover_finish('task', provider_evidence=evidence)
    if mutation != 'unchanged': recover_ms = (time.monotonic() - start) * 1000
    print(f'080 endpoint observation={observation} mutation={mutation} invocation_ms={invocation_ms:.3f} recover_ms={recover_ms:.3f}')


@pytest.mark.lifecycle
@pytest.mark.parametrize('boundary', ['init-delay', 'finish-delay', 'finish-blocked', 'closure-observer'])
def test_engine_callback_and_observer_faults_recover_original_completion(tmp_path, monkeypatch, boundary):
    import os
    import shutil
    import threading
    import time
    from urllib.parse import unquote, urlparse
    from tests.test_native_boost import _native_stream
    from tests.test_provider_runtime_simple import _current_parent_finish_script
    from tests.test_review_recovery import engine_attempt
    from codex_agy_teamwork import engine as module

    engine, live, old, _ = engine_attempt(tmp_path)
    shutil.rmtree(old)
    engine.agy_timeout_seconds = 2 if boundary == 'finish-blocked' else 10
    records = [json.loads(line) for line in _native_stream(tmp_path / 'originals').splitlines()]
    uri = next(child['log_uri'] for record in records
               for child in record.get('step_update', {}).get('subagent_info', {}).get('subagents', []))
    parent = Path(unquote(urlparse(uri).path)).parents[3] / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    executable = tmp_path / 'callback-agy'
    burst_done = tmp_path / 'burst-complete'
    callback_entered = tmp_path / 'finish-callback-entered'
    stream = '\n'.join(map(json.dumps, records[:-1] if boundary == 'finish-blocked' else records))
    executable.write_text('#!/usr/bin/env python3\nimport json,sys,time\nfrom pathlib import Path\n'
        + ('import subprocess\nsubprocess.Popen([sys.executable,"-c","import time;time.sleep(60)"])\n' if boundary == 'init-delay' else '')
        + _current_parent_finish_script(parent)
        + 'print(' + repr(stream) + ',flush=True)\n'
        + (f'while not Path({str(callback_entered)!r}).exists(): time.sleep(0.005)\n'
           + 'for i in range(256):\n    print(json.dumps({"event":"step_summary","conversation_id":"conversation-1","step_summary":{"conversation_id":"conversation-1","content":"x"*1024}}),flush=True)\n'
           + 'sys.stderr.write("y"*262144);sys.stderr.flush()\n'
           + f'Path({str(burst_done)!r}).write_text("complete")\n'
           + 'print(' + repr(json.dumps(records[-1])) + ',flush=True)\n' if boundary == 'finish-blocked' else ''))
    executable.chmod(0o755)
    monkeypatch.setattr(module.shutil, 'which', lambda _: str(executable))
    event = threading.Event()
    entered = []
    unwound = []
    late_write = tmp_path / 'forbidden-late-callback-write'
    fault_marker = tmp_path / 'ps-unavailable'
    if boundary == 'init-delay':
        original_bind = engine._bind_observed_conversation
        def delayed_init(*args, **kwargs):
            entered.append(time.monotonic())
            time.sleep(2.1)
            unwound.append(time.monotonic())
            return original_bind(*args, **kwargs)
        monkeypatch.setattr(engine, '_bind_observed_conversation', delayed_init)
    else:
        original_capture = engine._candidate_digest
        def observation_boundary(path):
            if not entered:
                entered.append(time.monotonic())
                try:
                    if boundary == 'finish-delay': time.sleep(2.1)
                    elif boundary == 'finish-blocked':
                        callback_entered.write_text('entered')
                        event.wait()
                        late_write.write_text('late callback must never resume')
                    elif boundary == 'closure-observer': fault_marker.write_text('fault')
                finally:
                    unwound.append(time.monotonic())
            return original_capture(path)
        monkeypatch.setattr(engine, '_candidate_digest', observation_boundary)
    if boundary == 'closure-observer':
        # Real observer executes a real faulty external process-table command;
        # observer/supervisor/collector and recovery implementations stay intact.
        commands = tmp_path / 'observer-commands'; commands.mkdir()
        ps = commands / 'ps'
        ps.write_text('#!/bin/sh\nif test -e ' + str(fault_marker) + '; then exit 19; fi\nexec /bin/ps "$@"\n')
        ps.chmod(0o755)
        monkeypatch.setenv('PATH', str(commands) + os.pathsep + os.environ['PATH'])
    start = time.monotonic()
    if boundary in ('init-delay', 'finish-delay'):
        first = engine.run('task')
        assert first.phase == 'FROZEN' and first.finish is not None
    else:
        from codex_agy_teamwork.provider_collection import CallbackDeadline
        with pytest.raises(CallbackDeadline if boundary == 'finish-blocked' else RuntimeError): engine.run('task')
        assert engine.status('task').phase == 'PRODUCING'
    invocation_ms = (time.monotonic() - start) * 1000
    assert entered and unwound
    if boundary in ('init-delay', 'finish-delay'):
        assert unwound[0] - entered[0] >= 2.1
    evidence = next((live.parent / 'provider-evidence').glob('work-*'))
    outcome = json.loads((evidence / 'outcome.json').read_text())
    assert outcome['finish']['work_summary'] == 'Implemented'
    if boundary == 'init-delay':
        pipe_closure = json.loads((evidence / 'execution-unit/execution-unit-closure.json').read_text())
        assert pipe_closure['quiescent'] and pipe_closure['observed_owned_count'] >= 2
        assert any(stage.get('pids') or stage.get('groups') or stage.get('targets') for stage in pipe_closure['signal_stages'])
    if boundary == 'finish-blocked':
        assert burst_done.read_text() == 'complete'
        assert (evidence / 'agy.stdout.ndjson').stat().st_size > 262144
        assert (evidence / 'agy.stderr.txt').stat().st_size == 262144
        assert invocation_ms < 10000
    if boundary == 'closure-observer':
        assert outcome['closure']['observer_errors']
        fault_marker.unlink()
    start = time.monotonic()
    recovered = engine.recover_finish('task', provider_evidence=evidence)
    recover_ms = (time.monotonic() - start) * 1000
    assert recovered.phase == 'FROZEN' and recovered.finish.work_summary == 'Implemented'
    assert len(list(evidence.parent.glob('work-*'))) == 1
    before = {path: path.read_bytes() for path in evidence.rglob('*') if path.is_file()}
    state_before = engine._store('task', 1).state_path.read_bytes()
    event.set()
    time.sleep(0.05)
    assert not late_write.exists()
    assert engine._store('task', 1).state_path.read_bytes() == state_before
    assert all(path.read_bytes() == value for path, value in before.items())
    print(f'080 endpoint boundary={boundary} invocation_ms={invocation_ms:.3f} recover_ms={recover_ms:.3f}')


@pytest.mark.lifecycle
@pytest.mark.parametrize('boundary,termination_type', [('wrapper', KeyboardInterrupt), ('primitive', KeyboardInterrupt), ('wrapper', SystemExit), ('primitive', SystemExit), ('pending-store', KeyboardInterrupt), ('wrapper-no-result', KeyboardInterrupt)])
def test_engine_acquisition_termination_preserves_safe_facts_and_original_error(tmp_path, monkeypatch, boundary, termination_type):
    import contextlib
    import shutil
    import time
    from types import SimpleNamespace
    from urllib.parse import unquote, urlparse
    from tests.test_native_boost import _native_stream
    from tests.test_provider_runtime_simple import _current_parent_finish_script, _record_native_parent_finish
    from tests.test_review_recovery import engine_attempt
    from codex_agy_teamwork import engine as module, provider_runtime
    from codex_agy_teamwork.security import SecurityGuard

    engine, live, old, _ = engine_attempt(tmp_path)
    shutil.rmtree(old)
    records = list(map(json.loads, _native_stream(tmp_path / 'originals').splitlines()))
    records[-1]['result']['structured_output']['work_summary'] = 'secret=acquired-private-termination-value'
    uri = next(child['log_uri'] for record in records
               for child in record.get('step_update', {}).get('subagent_info', {}).get('subagents', []))
    _record_native_parent_finish(uri, records[-1]['result']['structured_output'])
    parent = Path(unquote(urlparse(uri).path)).parents[3] / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    executable = tmp_path / 'termination-agy'
    executable.write_text('#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n'
        + (_current_parent_finish_script(parent) if boundary != 'wrapper-no-result' else '')
        + 'print(' + repr('\n'.join(map(json.dumps, records[:1] if boundary == 'wrapper-no-result' else records))) + ',flush=True)\n'
        + 'sys.stderr.write("healthy independent stderr\\n");sys.stderr.flush()\n'
        + ('import time;time.sleep(60)\n' if boundary == 'wrapper-no-result' else ''))
    if boundary == 'wrapper-no-result': engine.agy_timeout_seconds = 2
    executable.chmod(0o755)
    monkeypatch.setattr(module.shutil, 'which', lambda _: str(executable))
    config = engine._config('task')
    config['flutter_sdk'] = dict(root=str(tmp_path / 'sdk'), head='fixture', version='fixture')
    revoked = []
    @contextlib.contextmanager
    def capability(*args, **kwargs):
        try:
            yield SimpleNamespace(project_id='fixture-project', runtime_root=tmp_path / 'sdk',
                cache_dir=tmp_path / 'sdk/bin/cache', pub_cache_dir=live.parent / 'controls/flutter-pub-cache',
                wrapper_dir=live.parent / 'controls/flutter-sdk-bin')
        finally:
            revoked.append('revoked')
            raise (OSError('secondary capability teardown failure') if boundary == 'pending-store' else RuntimeError('secondary capability teardown failure'))
    monkeypatch.setattr(module, 'discover_flutter_sdk', lambda *args, **kwargs: config['flutter_sdk'])
    monkeypatch.setattr(module, 'trusted_host_executable', lambda *args: str(executable))
    monkeypatch.setattr(module, 'provision_flutter_sdk', capability)
    engine._atomic_json(live.parent / 'task.json', config)
    interrupted = termination_type('acquisition boundary interrupted')
    target, name = ((engine, '_atomic_json') if boundary == 'pending-store' else
                    (provider_runtime, 'redact_agy_stream') if boundary in ('wrapper', 'wrapper-no-result')
                    else (SecurityGuard, 'redact_secrets'))
    original = getattr(target, name)
    def stop_projection(*args, **kwargs):
        if boundary != 'pending-store' or (args[0].name == 'outcome.json' and args[1].get('capability_cleanup_pending') is True):
            raise interrupted
        return original(*args, **kwargs)
    monkeypatch.setattr(target, name, stop_projection)
    start = time.monotonic()
    with pytest.raises(termination_type) as caught: engine.run('task')
    invocation_ms = (time.monotonic() - start) * 1000
    assert caught.value is interrupted
    assert revoked == ['revoked']
    evidence = next((live.parent / 'provider-evidence').glob('work-*'))
    outcome = json.loads((evidence / 'outcome.json').read_text())
    assert outcome['capability_cleanup_errors']
    for path in evidence.rglob('*'):
        if path.is_file(): assert b'acquired-private-termination-value' not in path.read_bytes()
    monkeypatch.setattr(target, name, original)
    start = time.monotonic()
    if boundary in ('wrapper', 'pending-store'):
        assert outcome['finish']['work_summary'] == 'secret=[REDACTED]'
        assert (evidence / 'agy.stderr.txt').read_text() == 'healthy independent stderr\n'
        recovered = engine.recover_finish('task', provider_evidence=evidence)
        assert recovered.phase == 'FROZEN' and recovered.finish.work_summary == 'secret=[REDACTED]'
    else:
        assert outcome['finish'] is None
        with pytest.raises((EngineExecutionError, ValueError, OSError)):
            engine.recover_finish('task', provider_evidence=evidence)
        assert engine.status('task').phase == 'PRODUCING'
    recover_ms = (time.monotonic() - start) * 1000
    assert len(list(evidence.parent.glob('work-*'))) == 1
    print(f'080 endpoint termination={termination_type.__name__} boundary={boundary} invocation_ms={invocation_ms:.3f} recover_ms={recover_ms:.3f}')


def _prepare_observed_engine_completion(tmp_path, monkeypatch, records, parent, *, provider_extra=''):
    """Actual provider only; production engine/OS/parser/store remain intact."""
    import shutil
    from tests.test_review_recovery import engine_attempt
    from tests.test_provider_runtime_simple import _current_parent_finish_script
    from codex_agy_teamwork import engine as module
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


@pytest.mark.lifecycle
@pytest.mark.parametrize('family', ['same-role-prompt', 'batched-creation', 'parent-batch-read'])
def test_named_authority_positives_reach_actual_engine_frozen(tmp_path, monkeypatch, family):
    import time
    from tests.test_native_boost import (_native_stream, _two_reactivated_current_children,
        _child_transcript, _subagent_event)
    originals = tmp_path / '.gemini/antigravity/brain'
    parent = originals / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    expected_summary = 'Implemented'
    if family == 'same-role-prompt':
        records, parent, _ = _two_reactivated_current_children(originals)
        raw = list(map(json.loads, parent.read_text().splitlines()))
        declarations = raw[1]['tool_calls'][0]['args']['Subagents']
        declarations[1]['Role'] = declarations[0]['Role']
        declarations[1]['Prompt'] = declarations[0]['Prompt']
        parent.write_text('\n'.join(map(json.dumps, raw)))
        expected_summary = 'Current repair'
    elif family == 'batched-creation':
        records = list(map(json.loads, _native_stream(originals).splitlines()))
        first_uri = records[1]['step_update']['subagent_info']['subagents'][0]['log_uri']
        second_uri = _child_transcript(originals, 'second-child', 'DeepCoder', started_at='2026-01-01T00:00:00Z', finished_at='2026-01-01T00:00:01Z')
        raw = [dict(step_index=1, source='MODEL', type='PLANNER_RESPONSE', status='DONE',
                    created_at='2026-01-01T00:00:00Z', tool_calls=[dict(name='invoke_subagent', args=dict(
                        Subagents=[dict(Role='Same', Prompt='Same', Workspace='inherit', Model='inherit')])) for _ in range(2)])]
        for ordinal, (identity, uri) in enumerate([('native-child', first_uri), ('second-child', second_uri)]):
            raw.append(dict(step_index=2+ordinal, source='MODEL', type='GENERIC', status='DONE',
                created_at='2026-01-01T00:00:00Z', content='Alternate creation framing\n'+json.dumps(dict(
                    conversationId=identity, logAbsoluteUri=uri, workspaceUris=['file:///workspace']))+'\nAlternate provider footer.'))
        parent.write_text('\n'.join(map(json.dumps, raw + list(map(json.loads, parent.read_text().splitlines())))))
        records[1]['step_update']['step_index'] = 2
        records.insert(2, _subagent_event(3, 'Same', 'second-child', second_uri))
    else:
        records = list(map(json.loads, _native_stream(originals).splitlines()))
    if family.endswith('batch-read'):
        target = parent
        raw = list(map(json.loads, target.read_text().splitlines()))
        terminal = max(index for index, item in enumerate(raw) if any(call.get('name') in {'finish','send_message'} for call in item.get('tool_calls', [])))
        raw[terminal]['tool_calls'].append(dict(name='view_file', args={'AbsolutePath':'/workspace/file'}))
        raw.insert(terminal+2, dict(raw[terminal+1], step_index=raw[terminal+1]['step_index']+1))
        for item in raw[terminal+3:]: item['step_index'] += 1
        target.with_name('transcript_full.jsonl').write_text('\n'.join(map(json.dumps, raw)))
    engine, live, calls = _prepare_observed_engine_completion(tmp_path, monkeypatch, records, parent)
    start = time.monotonic()
    frozen = engine.run('task')
    invocation_ms = (time.monotonic() - start)*1000
    assert frozen.phase == 'FROZEN' and frozen.finish.work_summary == expected_summary
    assert frozen.candidate_digest == engine._candidate_digest(live) == engine._candidate_digest(Path(frozen.candidate_path))
    evidence = next((live.parent / 'provider-evidence').glob('work-*'))
    outcome = json.loads((evidence / 'outcome.json').read_text())
    assert outcome['finish']['work_summary'] == expected_summary and outcome['finish_ack_time']
    closure = json.loads((evidence / 'execution-unit/execution-unit-closure.json').read_text())
    assert closure['quiescent'] and not closure['unresolved_identities']
    start = time.monotonic()
    assert engine.recover_finish('task', provider_evidence=evidence) == frozen
    recover_ms = (time.monotonic() - start)*1000
    assert calls.read_text().splitlines() == ['dispatch']
    print(f'080 endpoint named_family={family} invocation_ms={invocation_ms:.3f} recover_ms={recover_ms:.3f}')


@pytest.mark.lifecycle
@pytest.mark.parametrize('boundary,decision', [('source','continue'), ('snapshot','continue'), ('seal','continue'), ('readonly','continue'), ('snapshot','recapture'), ('snapshot','recover')])
def test_actual_engine_warning_boundaries_wait_for_to_and_review(tmp_path, monkeypatch, boundary, decision):
    import time
    from tests.test_native_boost import _native_stream
    from tests.review_fixtures import codex_pass
    from codex_agy_teamwork import engine as module
    originals = tmp_path / '.gemini/antigravity/brain'
    records = list(map(json.loads, _native_stream(originals).splitlines()))
    parent = originals / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    extra = f'Path({str(tmp_path / "host/src/value.py")!r}).write_text("host source changed\\n")\n' if boundary == 'source' else ''
    engine, live, calls = _prepare_observed_engine_completion(tmp_path, monkeypatch, records, parent, provider_extra=extra)
    restore = None
    if boundary == 'snapshot':
        original = module._copy_snapshot_file
        def copy_drift(source, destination):
            copied = original(source, destination)
            Path(destination).write_text('actual copied snapshot drift\n')
            return copied
        monkeypatch.setattr(module, '_copy_snapshot_file', copy_drift)
        restore = lambda: monkeypatch.setattr(module, '_copy_snapshot_file', original)
    elif boundary == 'seal':
        original = module.seal_tree_read_only
        monkeypatch.setattr(module, 'seal_tree_read_only', lambda *args: (_ for _ in ()).throw(OSError('snapshot seal unavailable')))
        restore = lambda: monkeypatch.setattr(module, 'seal_tree_read_only', original)
    elif boundary == 'readonly':
        original = module.require_tree_read_only
        monkeypatch.setattr(module, 'require_tree_read_only', lambda *args: (_ for _ in ()).throw(OSError('readonly observation unavailable')))
        restore = lambda: monkeypatch.setattr(module, 'require_tree_read_only', original)
    start = time.monotonic()
    held = engine.run('task')
    invocation_ms = (time.monotonic()-start)*1000
    assert held.phase == 'PRODUCING' and held.finish is None
    warning = engine._config('task')['safety_warning']
    selected = Path(warning['candidate_path'])
    assert warning['finish']['work_summary'] == 'Implemented' and warning['warnings']
    assert warning['candidate_digest'] == engine._candidate_digest(selected)
    with pytest.raises(EngineExecutionError, match='TO'):
        engine.import_review('task', review=codex_pass(candidate_digest=warning['candidate_digest']))
    canonical_before = engine._candidate_digest(live)
    if restore: restore()
    if boundary == 'seal': module.seal_tree_read_only(selected)
    start = time.monotonic()
    resolved = engine.resolve_safety_warning('task', decision=decision, reason='TO inspected exact selected snapshot, current actual finish and stopped execution')
    resolution_ms = (time.monotonic()-start)*1000
    assert resolved.phase == 'FROZEN' and resolved.finish.work_summary == 'Implemented'
    assert engine._candidate_digest(live) == canonical_before
    if decision in ('recapture', 'recover'): assert resolved.candidate_digest == canonical_before
    assert resolved.candidate_digest == engine._candidate_digest(Path(resolved.candidate_path))
    reviewed = engine.import_review('task', review=codex_pass(candidate_digest=resolved.candidate_digest))
    assert reviewed.phase == 'REVIEWED'
    assert calls.read_text().splitlines() == ['dispatch']
    evidence = next((live.parent / 'provider-evidence').glob('work-*'))
    outcome = json.loads((evidence / 'outcome.json').read_text())
    assert outcome['finish']['work_summary'] == 'Implemented' and outcome['finish_ack_time']
    assert json.loads((evidence / 'execution-unit/execution-unit-closure.json').read_text())['quiescent']
    print(f'080 endpoint warning_boundary={boundary}:{decision} invocation_ms={invocation_ms:.3f} to_resolution_ms={resolution_ms:.3f}')


@pytest.mark.lifecycle
@pytest.mark.parametrize('decision', ['recapture', 'recover'])
def test_warning_held_changed_canonical_cannot_reuse_original_finish(tmp_path, monkeypatch, decision):
    """Read-only policy investigation control: no guard change before arbitration."""
    import time
    from tests.test_native_boost import _native_stream
    originals = tmp_path / '.gemini/antigravity/brain'
    records = list(map(json.loads, _native_stream(originals).splitlines()))
    parent = originals / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    extra = f'Path({str(tmp_path / "host/src/value.py")!r}).write_text("host warning source changed\\n")\n'
    engine, live, calls = _prepare_observed_engine_completion(tmp_path, monkeypatch, records, parent, provider_extra=extra)
    held = engine.run('task')
    warning = engine._config('task')['safety_warning']
    evidence = next((live.parent / 'provider-evidence').glob('work-*'))
    outcome = json.loads((evidence / 'outcome.json').read_text())
    (live / 'src/value.py').write_text('canonical edited after original ACK while held\n')
    changed = engine._candidate_digest(live)
    preserved_outcome = (evidence / 'outcome.json').read_bytes()
    preserved_edit = (live / 'src/value.py').read_bytes()
    assert changed != warning['candidate_digest'] and held.phase == 'PRODUCING'
    start = time.monotonic()
    try:
        resolved = engine.resolve_safety_warning('task', decision=decision, reason='bounded changed canonical negative control')
    except EngineExecutionError:
        resolved = engine.status('task')
    elapsed = (time.monotonic()-start)*1000
    print(f'080 changed canonical decision={decision} old={warning["candidate_digest"]} changed={changed} actual_ack={outcome["finish_ack_time"]} phase={resolved.phase} finish={resolved.finish} resolution_ms={elapsed:.3f} evidence={evidence}')
    assert calls.read_text().splitlines() == ['dispatch']
    assert resolved.phase == 'PRODUCING' and resolved.finish is None
    assert engine._config('task')['safety_warning'] == warning
    assert (evidence / 'outcome.json').read_bytes() == preserved_outcome
    assert (live / 'src/value.py').read_bytes() == preserved_edit


@pytest.mark.lifecycle
@pytest.mark.parametrize('termination_type,buffered_callback', [(KeyboardInterrupt,False), (SystemExit,False), (KeyboardInterrupt,True)])
def test_engine_original_closure_termination_precedes_later_storage(tmp_path, monkeypatch, termination_type, buffered_callback):
    import time
    from tests.test_native_boost import _native_stream
    from codex_agy_teamwork import provider_runtime
    originals = tmp_path / '.gemini/antigravity/brain'
    records = list(map(json.loads, _native_stream(originals).splitlines()))
    parent = originals / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    engine, live, calls = _prepare_observed_engine_completion(tmp_path, monkeypatch, records, parent)
    first = termination_type('original closure termination')
    later = (SystemExit if termination_type is KeyboardInterrupt else KeyboardInterrupt)('later projection termination')
    release = threading.Event()
    event_queues = []
    collected_results = []
    if buffered_callback:
        from types import SimpleNamespace
        from codex_agy_teamwork import provider_collection
        real_queue, real_empty = provider_collection.queue.Queue, provider_collection.queue.Empty

        class HeldReaderRecords:
            def __init__(self):
                self.queue = real_queue()
                self.lock = threading.Lock()
                self.held = []
                self.published = False
                self.exposed = ()

            def put(self, record):
                with self.lock:
                    if self.published:
                        self.queue.put(record)
                    else:
                        self.held.append(record)

            def publish(self):
                with self.lock:
                    if not self.published:
                        self.exposed = tuple(self.held)
                        for record in self.held:
                            self.queue.put(record)
                        self.held.clear()
                        self.published = True

            def get(self, *args, **kwargs):
                return self.queue.get(*args, **kwargs)

            def get_nowait(self):
                return self.queue.get_nowait()

            def empty(self):
                return self.queue.empty()

        # Independent fixture control: publication is FIFO, idempotent and
        # forwards future puts exactly once without adding a wait.
        probe = HeldReaderRecords()
        tokens = [object() for _ in range(4)]
        for token in tokens[:2]: probe.put(token)
        probe.publish()
        probe.put(tokens[2])
        probe.publish()
        probe.put(tokens[3])
        assert probe.exposed == tuple(tokens[:2])
        assert [probe.get_nowait() for _ in tokens] == tokens and probe.empty()

        def reader_queue():
            events = HeldReaderRecords()
            event_queues.append(events)
            return events
        monkeypatch.setattr(provider_collection, 'queue', SimpleNamespace(Queue=reader_queue, Empty=real_empty))
        actual_collect = provider_collection.collect_process
        def collect(*args, **kwargs):
            result = actual_collect(*args, **kwargs)
            collected_results.append(result)
            return result
        monkeypatch.setattr(provider_collection, 'collect_process', collect)
        actual_capture = engine._candidate_digest
        later_seen = []
        def callback_capture(root):
            if release.is_set() and not later_seen:
                assert first.receipt.quiescent, 'actual close must be quiet before callback'
                later_seen.append(later)
                raise later
            return actual_capture(root)
        monkeypatch.setattr(engine, '_candidate_digest', callback_capture)
    actual_close = provider_runtime.ExecutionUnitSupervisor.close
    def close(supervisor, *args, **kwargs):
        try:
            first.receipt = actual_close(supervisor, *args, **kwargs)
        finally:
            release.set()
            for events in event_queues:
                events.publish()
        raise first
    actual_redact = provider_runtime.redact_agy_stream
    monkeypatch.setattr(provider_runtime.ExecutionUnitSupervisor, 'close', close)
    monkeypatch.setattr(provider_runtime, 'redact_agy_stream', lambda *args: (_ for _ in ()).throw(later))
    start = time.monotonic()
    try:
        with pytest.raises(termination_type) as caught: engine.run('task')
    finally:
        release.set()
        for events in event_queues:
            events.publish()
    invocation_ms = (time.monotonic()-start)*1000
    assert caught.value is first
    if buffered_callback:
        assert len(event_queues) == len(collected_results) == 1
        exposed = [json.loads(line) for line in event_queues[0].exposed]
        assert any(record.get('step_update', {}).get('step_type') == 'finish'
                   and record['step_update'].get('state') == 'DONE'
                   and record['step_update'].get('step_index') == 99 for record in exposed), 'real finish DONE99 must be held before actual close publication'
        collected = collected_results[0]
        assert collected.stdout == '\n'.join(map(json.dumps, records))+'\n'
        assert collected.stdout_eof and collected.stderr_eof and collected.readers_quiescent
        assert collected.closure is first.receipt and first.receipt.quiescent
        assert collected.callback_error is later and collected.first_termination_error is first
        assert later_seen == [later]
    evidence = next((live.parent / 'provider-evidence').glob('work-*'))
    outcome = json.loads((evidence / 'outcome.json').read_text())
    assert outcome['finish']['work_summary'] == 'Implemented'
    assert first.receipt.quiescent and (evidence/'agy.stderr.txt').is_file()
    monkeypatch.setattr(provider_runtime.ExecutionUnitSupervisor, 'close', actual_close)
    monkeypatch.setattr(provider_runtime, 'redact_agy_stream', actual_redact)
    start = time.monotonic()
    frozen = engine.recover_finish('task', provider_evidence=evidence)
    recover_ms = (time.monotonic()-start)*1000
    assert frozen.phase == 'FROZEN' and frozen.finish.work_summary == 'Implemented'
    assert calls.read_text().splitlines() == ['dispatch']
    print(f'080 endpoint closure_termination={termination_type.__name__}:buffered={buffered_callback} invocation_ms={invocation_ms:.3f} recover_ms={recover_ms:.3f}')


@pytest.mark.lifecycle
@pytest.mark.parametrize('defect', ['missing-ack', 'conflicting-finish'])
def test_warning_recapture_requires_original_binding_and_preserves_hold(tmp_path, monkeypatch, defect):
    from tests.test_native_boost import _native_stream
    originals = tmp_path / '.gemini/antigravity/brain'
    records = list(map(json.loads, _native_stream(originals).splitlines()))
    parent = originals / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    extra = f'Path({str(tmp_path / "host/src/value.py")!r}).write_text("host warning source changed\\n")\n'
    engine, live, calls = _prepare_observed_engine_completion(tmp_path, monkeypatch, records, parent, provider_extra=extra)
    held = engine.run('task')
    warning = engine._config('task')['safety_warning']
    evidence = next((live.parent / 'provider-evidence').glob('work-*'))
    path = evidence / 'outcome.json'
    outcome = json.loads(path.read_text())
    if defect == 'missing-ack': outcome['finish_ack_time'] = None
    else: outcome['finish']['work_summary'] = 'Conflicting original report'
    path.write_text(json.dumps(outcome))
    before = path.read_bytes()
    for _ in range(2):
        with pytest.raises((EngineExecutionError, ValueError)):
            engine.resolve_safety_warning('task', decision='recapture', reason='TO cannot invent missing original binding')
        assert engine.status('task') == held
        assert engine._config('task')['safety_warning'] == warning
        assert path.read_bytes() == before
    assert calls.read_text().splitlines() == ['dispatch']
