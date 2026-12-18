"""
.codex/skills/codex-review/tests/test_supervisor_events.py
Unit tests for CodexSupervisor streaming JSONL event parsing and metadata tracking (AC-002).
"""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

from schema import ReviewFindings
from supervisor import (
    CodexSupervisor,
    ExecutionMetadata,
    StallStateMachine,
    TimerConfig,
)


def test_parse_event_stream():
    supervisor = CodexSupervisor()
    metadata = ExecutionMetadata(run_id="run_test_01")
    stall_machine = StallStateMachine()

    events_fixture = Path(__file__).parent / "fixtures" / "sample_events.jsonl"
    lines = events_fixture.read_text(encoding="utf-8").splitlines()

    parsed_events, final_payload = supervisor.process_event_stream(lines, metadata, stall_machine)

    assert len(parsed_events) == 5
    assert metadata.supervisor_status == "COMPLETED"
    assert metadata.codex_terminal_status == "completed"
    assert metadata.last_activity_at is not None
    assert metadata.last_progress_at is not None

    assert final_payload is not None
    assert "findings" in final_payload
    assert len(final_payload["findings"]) == 1
    assert final_payload["findings"][0]["finding_id"] == "FND-001"


def test_save_attempt_bundle():
    with tempfile.TemporaryDirectory() as tmpdir:
        supervisor = CodexSupervisor(output_base_dir=tmpdir)
        run_id = "run_test_bundle_01"
        metadata = ExecutionMetadata(
            run_id=run_id,
            pid=1234,
            pgid=1234,
            supervisor_status="COMPLETED",
            exit_code=0,
        )
        events = [{"type": "turn.completed", "status": "completed"}]
        stderr_text = "Analysis completed without warnings.\n"
        sanitized_diff = "diff --git a/test.py b/test.py\n"
        audit_log = {"scanned_files": ["test.py"], "redacted_token_count": 0}
        findings = ReviewFindings(summary="All clean", findings=[])

        bundle_dir = supervisor.save_attempt_bundle(
            run_id=run_id,
            metadata=metadata,
            events=events,
            stderr_text=stderr_text,
            sanitized_diff=sanitized_diff,
            audit_log=audit_log,
            findings=findings,
        )

        assert bundle_dir.exists()
        assert (bundle_dir / "metadata.json").exists()
        assert (bundle_dir / "events.jsonl").exists()
        assert (bundle_dir / "stderr.log").exists()
        assert (bundle_dir / "sanitized_diff.patch").exists()
        assert (bundle_dir / "preflight_audit_log.json").exists()
        assert (bundle_dir / "review_findings.json").exists()
        assert (bundle_dir / "review_report.md").exists()

        meta_loaded = json.loads((bundle_dir / "metadata.json").read_text(encoding="utf-8"))
        assert meta_loaded["run_id"] == run_id
        assert meta_loaded["pid"] == 1234
        assert meta_loaded["supervisor_status"] == "COMPLETED"


def test_simulated_successful_run():
    with tempfile.TemporaryDirectory() as tmpdir:
        supervisor = CodexSupervisor(output_base_dir=tmpdir)
        diff_fixture = Path(__file__).parent / "fixtures" / "sample_diff.patch"
        diff_text = diff_fixture.read_text(encoding="utf-8")

        # Mock codex exec using a python command that outputs sample_events.jsonl
        events_path = Path(__file__).parent / "fixtures" / "sample_events.jsonl"
        mock_cmd = ["python3", "-c", f"import sys; sys.stdout.write(open(r'{events_path}').read())"]

        metadata, findings, bundle_dir = supervisor.run_review(
            review_request="Review the sample diff and return structured correctness findings.",
            diff_content=diff_text,
            custom_command=mock_cmd,
            schema_path=Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json",
        )

        assert metadata.supervisor_status == "COMPLETED"
        assert metadata.exit_code == 0
        assert findings is not None
        assert len(findings.findings) == 1
        assert findings.findings[0].finding_id == "FND-001"
        assert (bundle_dir / "review_findings.json").exists()
