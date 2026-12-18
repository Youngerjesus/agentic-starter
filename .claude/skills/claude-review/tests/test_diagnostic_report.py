"""Exact diagnostic aggregation through persisted bundles and runner consumers."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import runner
from supervisor import ClaudeSupervisor, ExecutionMetadata


def tool_failure(uuid, text, **extra):
    """A failed tool result as `claude -p --output-format stream-json` emits it."""
    block = dict({"type": "tool_result", "tool_use_id": "toolu_x", "is_error": True, "content": text}, **extra)
    event = {"type": "user", "message": {"role": "user", "content": [block]}, "parent_tool_use_id": None}
    if uuid is not None:
        event["uuid"] = uuid
    return event


def save_bundle(tmp_path, events, stderr=""):
    metadata = ExecutionMetadata(run_id="diagnostic-test")
    metadata.supervisor_status = "FAILED"
    metadata.supervisor_failure_reason = "CLAUDE_ABSOLUTE_TIMEOUT"
    return ClaudeSupervisor(output_base_dir=tmp_path).save_attempt_bundle(
        metadata.run_id, metadata, events, stderr, "", None, None, "Review answer unchanged."
    )


@pytest.mark.parametrize("json_output", [False, True])
def test_runner_exposes_repeat_counts_distinct_messages_without_raw_reads(tmp_path, monkeypatch, capsys, json_output):
    events = [
        tool_failure("a", "권한 warning"),
        tool_failure("b", "other warning"),
        tool_failure("c", "권한 warning"),
    ]
    bundle = save_bundle(tmp_path, events, "raw warning\nraw warning\n")
    metadata = SimpleNamespace(supervisor_status="FAILED", supervisor_failure_reason="CLAUDE_ABSOLUTE_TIMEOUT", run_id="test", exit_code=1, to_dict=lambda: {"supervisor_status": "FAILED", "supervisor_failure_reason": "CLAUDE_ABSOLUTE_TIMEOUT"})
    monkeypatch.setattr(runner.ClaudeSupervisor, "run_review", lambda self, **kwargs: (metadata, None, bundle))
    monkeypatch.setattr(sys, "argv", ["runner", "Review"] + (["--json"] if json_output else []))
    read_text = Path.read_text
    def guarded_read(path, *args, **kwargs):
        assert path.name not in {"events.jsonl", "stderr.log"}, "default consumer must not dump raw logs"
        return read_text(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", guarded_read)
    assert runner.main() == 1
    captured = capsys.readouterr()
    payload = json.loads(captured.out) if json_output else None
    diagnostic = payload["diagnostics"] if payload else json.loads(captured.out.split("Diagnostics: ", 1)[1].split("\nAttempt bundle", 1)[0])
    assert diagnostic["raw_count"] == 5
    assert diagnostic["distinct_count"] == 3
    assert diagnostic["repeated_count"] == 2
    assert [g["count"] for g in diagnostic["groups"]] == [2, 1, 2]
    assert "event_order" not in diagnostic
    assert "stderr_order" not in diagnostic
    saved_detail = json.loads(read_text(bundle / "diagnostics.json"))
    assert saved_detail["event_order"] == [0, 1, 0]
    assert saved_detail["stderr_order"] == [2, 2]
    assert diagnostic["groups"][0]["payload"]["message"]["content"][0]["content"] == "권한 warning"
    assert "locations" not in diagnostic["groups"][0]
    assert saved_detail["groups"][0]["locations"] == [{"line": 1, "uuid": "a", "source": "events.jsonl"}, {"line": 3, "uuid": "c", "source": "events.jsonl"}]
    assert diagnostic["groups"][1]["payload"]["message"]["content"][0]["content"] == "other warning"
    assert diagnostic["groups"][2]["payload"] == "raw warning\n"
    if json_output:
        assert payload["metadata"]["supervisor_failure_reason"] == "CLAUDE_ABSOLUTE_TIMEOUT"
    else:
        assert "CLAUDE_ABSOLUTE_TIMEOUT" in captured.err
    assert read_text(bundle / "events.jsonl") == "".join(json.dumps(e) + "\n" for e in events)
    assert read_text(bundle / "stderr.log") == "raw warning\nraw warning\n"
    assert read_text(bundle / "review_report.md") == "Review answer unchanged."


def test_projection_keeps_unknown_failed_and_malformed_content_exactly(tmp_path):
    from diagnostic_report import build_diagnostic_report
    long = "한" * 10000
    events = [
        {"type": "system", "subtype": "init", "session_id": "s1"},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t0", "content": "Successful tool detail"}]}},
        tool_failure(None, long),
        {"type": "unknown.future", "unknown": ["value", 3]},
        {"type": "system", "subtype": "future_kind", "text": "inspect me"},
        {"type": "assistant", "message": "malformed message structure"},
        {"type": "result", "subtype": "error_during_execution", "is_error": True, "errors": ["connection failed"]},
        dict(tool_failure("error", ""), extra=["missing message"]),
    ]
    stderr = "{malformed JSON\nUnicode 경고\r\n" + long
    report = build_diagnostic_report(events, stderr, tmp_path)
    reconstructed = [report["groups"][index]["payload"] for index in report["event_order"]]
    expected = events[2:7] + [{k: v for k, v in events[7].items() if k != "uuid"}]
    assert reconstructed == expected
    assert "".join(report["groups"][index]["payload"] for index in report["stderr_order"]) == stderr
    assert report["raw_count"] == 9
    assert report["distinct_count"] == 9
    assert report["unknown_event_count"] == 3
    assert report["known_nondiagnostic_event_count"] == 2
    assert report["retained_event_count"] == 8


@pytest.mark.parametrize("stderr", ["", "\n", "\r\n", "single line", "same\nsame", "a\nb\na\n"])
def test_empty_and_line_endings_reconstruct_with_conserved_counts(tmp_path, stderr):
    from diagnostic_report import build_diagnostic_report
    report = build_diagnostic_report([], stderr, tmp_path)
    assert "".join(report["groups"][index]["payload"] for index in report["stderr_order"]) == stderr
    assert report["raw_count"] == len(stderr.splitlines(keepends=True))
    assert sum(group["count"] for group in report["groups"]) == report["raw_count"]
    assert report["distinct_count"] + report["repeated_count"] == report["raw_count"]
    assert report["event_order"] == []


def test_same_message_with_distinct_extra_details_does_not_merge(tmp_path):
    from diagnostic_report import build_diagnostic_report
    events = [dict(tool_failure(str(i), "same"), parent_tool_use_id=role) for i, role in enumerate(["solver", "reviewer", "solver"])]
    report = build_diagnostic_report(events, "", tmp_path)
    assert [g["payload"]["parent_tool_use_id"] for g in report["groups"]] == ["solver", "reviewer"]
    assert [g["count"] for g in report["groups"]] == [2, 1]
    assert report["event_order"] == [0, 1, 0]


def test_parser_discarded_material_not_claimed_as_retained(tmp_path):
    from supervisor import StallStateMachine, TimerConfig
    sup = ClaudeSupervisor(output_base_dir=tmp_path)
    metadata = ExecutionMetadata(run_id="malformed")
    events, _ = sup.process_event_stream(["malformed text", "[]", "null", '{"type":"future"}'], metadata, StallStateMachine(TimerConfig()))
    bundle = sup.save_attempt_bundle("malformed", metadata, events, "", "", None, None)
    report = json.loads((bundle / "diagnostics.json").read_text())
    assert events == [{"type": "future"}]
    assert report["retained_event_count"] == 1
    assert report["groups"][0]["payload"] == events[0]
    assert report["scope"].endswith("Non-object/malformed stdout discarded by the existing parser is not retained or recoverable here.")


def test_known_event_with_failure_fields_stays_inspectable(tmp_path):
    from diagnostic_report import build_diagnostic_report
    events = [
        {"type": "result", "subtype": "success", "error": {"unknown_shape": ["failed"]}},
        {"type": "assistant", "message": {"role": "assistant", "content": []}, "error": "server_error"},
        {"type": "system", "subtype": "init", "is_error": True, "details": "unexpected failure shape"},
    ]
    report = build_diagnostic_report(events, "", tmp_path)
    assert [report["groups"][i]["payload"] for i in report["event_order"]] == events
    assert report["raw_count"] == 3


def test_timestamped_repeats_merge_without_losing_locations(tmp_path):
    from diagnostic_report import build_diagnostic_report, compact_diagnostic_report, diagnostic_detail
    events = [tool_failure("e1", "warning /role/solver\n")]
    stderr = "2026-10-09T06:37:32.901353Z  WARN claude_agent_roles::loader: warning /role/solver\n\n2026-10-09T06:37:33.901353Z  WARN claude_agent_roles::loader: warning /role/solver\nReading additional input from stdin...\n"
    report = build_diagnostic_report(events, stderr, tmp_path)
    compact = compact_diagnostic_report(report)
    warnings = [g for g in compact["groups"] if g.get("logger") == "claude_agent_roles::loader"]
    assert len(warnings) == 1
    warning = warnings[0]
    assert warning["payload"] == {"message": "warning /role/solver"}
    assert warning["count"] == 2
    assert warning["source_counts"] == {"stderr.log": 2}
    assert warning["severity"] == "WARN"
    assert "locations" not in warning
    assert "event_order" not in compact
    assert compact["blank_line_count"] == 1
    assert compact["progress_line_count"] == 1
    detail = diagnostic_detail(report, warning["id"])
    assert [x["line"] for x in detail["locations"]] == [1, 3]
    assert [x.get("timestamp") for x in detail["locations"]] == ["2026-10-09T06:37:32.901353Z", "2026-10-09T06:37:33.901353Z"]
    event_group = diagnostic_detail(report, report["event_order"][0])
    assert event_group["locations"] == [{"line": 1, "uuid": "e1", "source": "events.jsonl"}]
    assert [x["raw"] for x in diagnostic_detail(report, source="events.jsonl")["occurrences"]] == events
    assert sum(g["count"] for g in report["groups"]) == report["raw_count"]
    assert "".join(x["raw"] for x in diagnostic_detail(report, source="stderr.log")["occurrences"]) == stderr


def test_failed_result_case_gap_is_a_default_diagnostic(tmp_path):
    from diagnostic_report import build_diagnostic_report, compact_diagnostic_report
    event = {"type": "result", "subtype": "error_during_execution", "is_error": True, "errors": ["CASE-7 uninspected: required test never ran"]}
    report = compact_diagnostic_report(build_diagnostic_report([event], "", tmp_path))
    assert report["groups"][0]["payload"] == event
    assert report["raw_count"] == 1


def test_supported_log_identity_keeps_severity_logger_path_code_and_extras_distinct(tmp_path):
    from diagnostic_report import build_diagnostic_report, compact_diagnostic_report
    events = [tool_failure("extra", "same\n", code="X")]
    stderr = "2026-10-09T06:37:32.901353Z  WARN logger::a: same\n2026-10-09T06:37:32.901353Z  WARN logger::b: same\n2026-10-09T06:37:32.901353Z ERROR logger::a: same\n2026-10-09T06:37:32.901353Z  WARN logger::a: path /x code X\n2026-10-09T06:37:32.901353Z  WARN logger::a: path /y code X\n{malformed unknown\n2026-broken WARN logger: unknown\n"
    report = compact_diagnostic_report(build_diagnostic_report(events, stderr, tmp_path))
    assert report["raw_count"] == 8
    assert report["distinct_count"] == 8
    assert report["groups"][0]["payload"]["message"]["content"][0]["code"] == "X"
    assert [g["payload"] for g in report["groups"]][-2:] == ["{malformed unknown\n", "2026-broken WARN logger: unknown\n"]


@pytest.mark.parametrize("json_output", [False, True])
@pytest.mark.parametrize("selector", [["--diagnostic-group", "0"], ["--diagnostic-source", "stderr.log"]])
def test_runner_targeted_detail_does_not_start_review_or_read_raw(tmp_path, monkeypatch, capsys, selector, json_output):
    stderr = "2026-10-09T06:37:32.901353Z  WARN logger::a: warning /path/X\n2026-10-09T06:37:33.901353Z  WARN logger::a: warning /path/X\n"
    bundle = save_bundle(tmp_path, [], stderr)
    def must_not_run(*args, **kwargs):
        raise AssertionError("saved detail must not start a review")
    monkeypatch.setattr(runner.ClaudeSupervisor, "run_review", must_not_run)
    read = Path.read_text
    def guarded(path, *args, **kwargs):
        assert path.name == "diagnostics.json"
        return read(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", guarded)
    monkeypatch.setattr(sys, "argv", ["runner", "--diagnostic-bundle", str(bundle), *selector] + (["--json"] if json_output else []))
    assert runner.main() == 0
    result = json.loads(capsys.readouterr().out)
    if selector[0] == "--diagnostic-group":
        assert result["count"] == 2
        assert [x["line"] for x in result["locations"]] == [1, 2]
        assert [x["timestamp"] for x in result["locations"]] == ["2026-10-09T06:37:32.901353Z", "2026-10-09T06:37:33.901353Z"]
    else:
        assert "".join(x["raw"] for x in result["occurrences"]) == stderr


def test_event_failure_never_attaches_to_a_stderr_logger(tmp_path):
    from diagnostic_report import build_diagnostic_report
    events = [tool_failure(None, "same\n")]
    stderr = "2026-10-09T06:37:32.901353Z  WARN logger::a: same\n2026-10-09T06:37:32.901353Z  WARN logger::b: same\n"
    report = build_diagnostic_report(events, stderr, tmp_path)
    assert report["distinct_count"] == 3
    assert [g["count"] for g in report["groups"]] == [1, 1, 1]
    assert report["groups"][0]["payload"] == events[0]


@pytest.mark.parametrize("args", [["--diagnostic-group", "0"], ["--diagnostic-bundle", "/nonexistent", "--diagnostic-group", "0"]])
def test_invalid_diagnostic_selection_fails_explicitly(args, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["runner", *args])
    assert runner.main() == 2
    assert capsys.readouterr().err.startswith("Error:")


def test_failed_result_gap_through_supervisor_and_actual_json_consumer(tmp_path, monkeypatch, capsys):
    event = {"type": "result", "subtype": "error_during_execution", "is_error": True, "errors": ["CASE-7 uninspected: mandatory observation missing"]}
    script = "import json, sys; print(json.dumps(" + repr(event) + ")); sys.exit(1)"
    metadata, findings, bundle = ClaudeSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Review case coverage", custom_command=[sys.executable, "-c", script]
    )
    assert metadata.supervisor_status == "FAILED"
    assert metadata.supervisor_failure_reason == "CLAUDE_TURN_FAILED"
    monkeypatch.setattr(runner.ClaudeSupervisor, "run_review", lambda self, **kwargs: (metadata, findings, bundle))
    monkeypatch.setattr(sys, "argv", ["runner", "Review case coverage", "--json"])
    assert runner.main() == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "FAILED"
    assert payload["metadata"]["supervisor_failure_reason"] == "CLAUDE_TURN_FAILED"
    assert payload["diagnostics"]["groups"][0]["payload"] == event
