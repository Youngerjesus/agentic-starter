"""
.claude/skills/claude-review/tests/test_supervisor_events.py
Unit tests for ClaudeSupervisor stream-json (NDJSON) event parsing and metadata tracking (AC-002).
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
    ClaudeSupervisor,
    ExecutionMetadata,
    StallStateMachine,
    TimerConfig,
)


def test_parse_event_stream():
    supervisor = ClaudeSupervisor()
    metadata = ExecutionMetadata(run_id="run_test_01")
    stall_machine = StallStateMachine()

    events_fixture = Path(__file__).parent / "fixtures" / "sample_events.jsonl"
    lines = events_fixture.read_text(encoding="utf-8").splitlines()

    parsed_events, final_payload = supervisor.process_event_stream(lines, metadata, stall_machine)

    assert len(parsed_events) == 5
    assert metadata.supervisor_status == "COMPLETED"
    assert metadata.claude_terminal_status == "completed"
    assert metadata.last_activity_at is not None
    assert metadata.last_progress_at is not None

    assert final_payload is not None
    assert "findings" in final_payload
    assert len(final_payload["findings"]) == 1
    assert final_payload["findings"][0]["finding_id"] == "FND-001"
    dispatches = [d for e in parsed_events for d in supervisor.subagent_dispatches(e)]
    assert [d["input"]["subagent_type"] for d in dispatches] == ["reviewer"]
    assert supervisor.extract_agent_message_text(parsed_events[-1]) == "Synthesis complete."


def test_subagent_text_is_not_taken_as_root_review_response():
    supervisor = ClaudeSupervisor()
    child = {
        "type": "assistant",
        "parent_tool_use_id": "toolu_1",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "child evidence"}]},
    }
    root = dict(child, parent_tool_use_id=None)
    assert supervisor.extract_agent_message_text(child) is None
    assert supervisor.extract_agent_message_text(root) == "child evidence"


@pytest.mark.parametrize(
    ("result_event", "reason"),
    [
        ({"type": "result", "subtype": "error_during_execution", "is_error": True}, "CLAUDE_TURN_FAILED"),
        ({"type": "result", "subtype": "error_max_turns", "is_error": True}, "CLAUDE_TURN_FAILED"),
        ({"type": "result", "subtype": "success", "is_error": True, "result": "API Error"}, "CLAUDE_TURN_FAILED"),
        ({"type": "result", "subtype": "error_max_structured_output_retries", "is_error": True}, "CLAUDE_OUTPUT_INVALID"),
    ],
)
def test_failed_terminal_result_is_explicit(result_event, reason):
    supervisor = ClaudeSupervisor()
    metadata = ExecutionMetadata(run_id="run_failed")
    supervisor.process_event_stream([json.dumps(result_event)], metadata, StallStateMachine())
    assert metadata.supervisor_status == "FAILED"
    assert metadata.claude_terminal_status == "failed"
    assert metadata.supervisor_failure_reason == reason


def test_authentication_error_is_reported_as_auth_failure():
    supervisor = ClaudeSupervisor()
    metadata = ExecutionMetadata(run_id="run_auth")
    lines = [
        json.dumps({"type": "assistant", "error": "authentication_failed", "parent_tool_use_id": None,
                    "message": {"role": "assistant", "content": [{"type": "text", "text": "Invalid API key"}]}}),
        json.dumps({"type": "result", "subtype": "success", "is_error": True, "result": "Invalid API key"}),
    ]
    supervisor.process_event_stream(lines, metadata, StallStateMachine())
    assert metadata.supervisor_status == "FAILED"
    assert metadata.supervisor_failure_reason == "CLAUDE_AUTH_FAILED"


def test_save_attempt_bundle():
    with tempfile.TemporaryDirectory() as tmpdir:
        supervisor = ClaudeSupervisor(output_base_dir=tmpdir)
        run_id = "run_test_bundle_01"
        metadata = ExecutionMetadata(
            run_id=run_id,
            pid=1234,
            pgid=1234,
            supervisor_status="COMPLETED",
            exit_code=0,
        )
        events = [{"type": "result", "subtype": "success", "is_error": False, "result": "All clean"}]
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
        supervisor = ClaudeSupervisor(output_base_dir=tmpdir)
        diff_fixture = Path(__file__).parent / "fixtures" / "sample_diff.patch"
        diff_text = diff_fixture.read_text(encoding="utf-8")

        # Mock `claude -p --output-format stream-json` using a python command that outputs sample_events.jsonl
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
