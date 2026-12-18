from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from claude_agy_teamwork.engine import (
    AgyExecutionResult,
    EngineExecutionError,
    SimpleHarnessEngine,
)
from claude_agy_teamwork.round_state import FinishResult
from tests.review_fixtures import claude_pass


def _finish() -> FinishResult:
    return FinishResult(
        work_summary="candidate complete",
        tests_run=("pytest -q",),
        repair_evidence=(),
        internal_review_completed=True,
        unresolved_blockers=(),
    )


def _frozen_engine(tmp_path: Path, *, source="VALUE = 1\n", filename="value.py") -> tuple[SimpleHarnessEngine, object]:
    workspace = tmp_path / "repo"
    (workspace / "src").mkdir(parents=True)
    (workspace / "src" / filename).write_text(source, encoding="utf-8")

    def agy(_kind, _prompt, _cwd, conversation_id, observe):
        bound = conversation_id or "agy-conversation-1"
        observe(bound)
        return AgyExecutionResult(_finish(), bound)

    def project(source, destination, scopes):
        destination.mkdir(parents=True)
        for scope in scopes:
            source_path = source / scope
            target_path = destination / scope
            if source_path.is_dir():
                shutil.copytree(source_path, target_path)
            else:
                target_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_path, target_path)
        return destination

    engine = SimpleHarnessEngine(
        workspace,
        agy_executor=agy,
        projector=project,
    )
    engine.init_task("task-1", goal="VALUE must equal 1", scopes=("src",))
    frozen = engine.run("task-1")
    assert frozen.phase == "FROZEN"
    return engine, frozen


def test_freeze_then_root_imports_external_cro_bundle_to_reviewed(tmp_path):
    engine, frozen = _frozen_engine(tmp_path)
    bundle = claude_pass(candidate_digest=frozen.candidate_digest)

    reviewed = engine.import_review("task-1", review=bundle)

    assert reviewed.phase == "REVIEWED"
    assert reviewed.candidate_digest == frozen.candidate_digest
    assert reviewed.claude_review_ref is not None


def test_external_cro_import_rejects_candidate_digest_mismatch(tmp_path):
    engine, frozen = _frozen_engine(tmp_path)
    bundle = claude_pass(candidate_digest="f" * 64)

    with pytest.raises(EngineExecutionError, match="candidate digest mismatch"):
        engine.import_review("task-1", review=bundle)

    assert engine.status("task-1").phase == "FROZEN"
    assert engine.status("task-1").candidate_digest == frozen.candidate_digest


def test_external_cro_import_rejects_invalid_schema(tmp_path):
    engine, frozen = _frozen_engine(tmp_path)

    with pytest.raises(EngineExecutionError, match="schema|mandatory"):
        engine.import_review(
            "task-1",
            review={
                "candidate_digest": frozen.candidate_digest,
                "disposition": "PASS",
                "findings": [],
            },
        )

    assert engine.status("task-1").phase == "FROZEN"


def test_unavailable_external_smoke_is_persisted_without_candidate_failure(tmp_path):
    engine, frozen = _frozen_engine(tmp_path)
    bundle = claude_pass(
        candidate_digest=frozen.candidate_digest,
        external_smoke={
            "applicable": True,
            "executed": False,
            "status": "UNAVAILABLE",
            "blocking_gap": True,
            "details": "Contained CRO could not reach the integration; Root may delegate Terra.",
            "evidence_refs": [],
        },
    )

    reviewed = engine.import_review("task-1", review=bundle)

    assert reviewed.phase == "REVIEWED"
    persisted = engine._store("task-1", reviewed.round_number)._read_bound_evidence(
        reviewed.claude_review_ref
    )
    assert persisted["disposition"] == "PASS"
    assert persisted["external_smoke"]["status"] == "UNAVAILABLE"
