"""
.claude/skills/claude-review/tests/test_claude_terminal_status.py
A failure that happens after the final result event is never reported as COMPLETED:
once FAILED, the status is never downgraded and the earliest failure reason is kept.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional

import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

import runner  # noqa: E402
import supervisor as supervisor_module  # noqa: E402
from supervisor import BUNDLED_FINDING_SCHEMA, ClaudeSupervisor, ProcessContainment, TimerConfig  # noqa: E402

FAST = TimerConfig(interrupt_deadline=0.2, io_poll_interval=0.01, cleanup_poll_interval=0.01)
REQUEST = "Review the terminal-status fixture and return a response."
ROOT_TEXT = {"type": "assistant", "parent_tool_use_id": None,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "Review complete."}]}}
AUTH_ERROR = dict(ROOT_TEXT, error="authentication_failed")
SUCCESS = {"type": "result", "subtype": "success", "is_error": False, "result": "Review complete."}
TURN_FAILED = {"type": "result", "subtype": "error_during_execution", "is_error": True}


def child(events: List[Dict[str, Any]], ready: Optional[Path] = None, exit_code: Optional[int] = None) -> List[str]:
    """A stand-in `claude -p` that prints events, then signals `ready` and sleeps or exits."""
    code = "import pathlib, sys, time\n"
    code += "".join(f"print({json.dumps(json.dumps(event))}, flush=True)\n" for event in events)
    if ready is not None:
        code += f"pathlib.Path({str(ready)!r}).write_text('1')\n"
    code += "time.sleep(30)\n" if exit_code is None else f"sys.exit({exit_code})\n"
    return [sys.executable, "-c", code]


def wait_for(path: Path) -> None:
    deadline = time.monotonic() + 2.0
    while not path.exists():
        assert time.monotonic() < deadline, f"{path} was not written within 2 s"
        time.sleep(0.005)


def unread_until(ready: Path, error: Optional[BaseException] = None):
    """A select() that leaves the child's output unread until `ready`, then reports nothing or raises."""
    def fake_select(*args: Any, **kwargs: Any):
        wait_for(ready)
        if error is not None:
            raise error
        return [], [], []
    return fake_select


def recorded(bundle: Path) -> List[Dict[str, Any]]:
    return [json.loads(line) for line in (bundle / "events.jsonl").read_text(encoding="utf-8").splitlines()]


def assert_failed(metadata: Any, bundle: Path, reason: str) -> None:
    assert (metadata.supervisor_status, metadata.supervisor_failure_reason) == ("FAILED", reason)
    assert json.loads((bundle / "metadata.json").read_text(encoding="utf-8")) == metadata.to_dict()


def test_cli_reports_failed_when_a_loop_error_follows_the_final_result(tmp_path: Path, monkeypatch, capsys) -> None:
    ready = tmp_path / "ready"
    monkeypatch.setattr(supervisor_module, "build_claude_command",
                        lambda *args, **kwargs: child([ROOT_TEXT, SUCCESS], ready))
    monkeypatch.setattr(supervisor_module.select, "select", unread_until(ready, RuntimeError("poll failed")))
    monkeypatch.setattr(runner.sys, "argv", ["runner.py", REQUEST, "--json", "--output-dir", str(tmp_path / "runs")])
    monkeypatch.setattr(runner.sys, "stdin", io.StringIO(""))

    code = runner.main()

    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["status"] == "FAILED"
    assert payload["metadata"]["supervisor_failure_reason"] == "CLAUDE_TURN_FAILED"
    saved = json.loads((Path(payload["bundle_dir"]) / "metadata.json").read_text(encoding="utf-8"))
    assert saved == payload["metadata"]
    assert recorded(Path(payload["bundle_dir"]))[-1] == SUCCESS  # read during cleanup, after the error


@pytest.mark.parametrize(
    "events", [[ROOT_TEXT, SUCCESS], [TURN_FAILED], [AUTH_ERROR, SUCCESS]],
    ids=["success", "failed-result", "auth-error-read-after-the-timeout"],
)
def test_timeout_before_the_result_is_read_keeps_the_timeout(tmp_path: Path, monkeypatch, events) -> None:
    ready = tmp_path / "ready"
    monkeypatch.setattr(supervisor_module.select, "select", unread_until(ready))
    # The absolute timeout fires once the child has written its terminal event; cleanup then drains it.
    clock = lambda: time.monotonic() + (1e6 if ready.exists() else 0.0)  # noqa: E731
    supervisor = ClaudeSupervisor(output_base_dir=tmp_path / "runs", timer_config=FAST, clock=clock)

    metadata, findings, bundle = supervisor.run_review(REQUEST, custom_command=child(events, ready))

    assert findings is None
    assert recorded(bundle)[-1] == events[-1]  # read during cleanup, after the timeout
    assert_failed(metadata, bundle, "CLAUDE_ABSOLUTE_TIMEOUT")


@pytest.mark.parametrize(
    ("events", "reason"),
    [([ROOT_TEXT, SUCCESS], "CLAUDE_TURN_FAILED"), ([AUTH_ERROR, SUCCESS], "CLAUDE_AUTH_FAILED")],
    ids=["plain", "auth-error-before-result"],
)
def test_nonzero_exit_after_a_success_result_is_failed(tmp_path: Path, events, reason) -> None:
    supervisor = ClaudeSupervisor(output_base_dir=tmp_path / "runs", timer_config=FAST)

    metadata, _, bundle = supervisor.run_review(REQUEST, custom_command=child(events, exit_code=1))

    assert metadata.exit_code == 1
    assert_failed(metadata, bundle, reason)


def test_cleanup_timeout_after_a_success_result_is_failed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ProcessContainment, "terminate_group_graceful", lambda **kwargs: False)
    supervisor = ClaudeSupervisor(output_base_dir=tmp_path / "runs", timer_config=FAST)

    metadata, _, bundle = supervisor.run_review(REQUEST, custom_command=child([ROOT_TEXT, SUCCESS], exit_code=0))

    assert_failed(metadata, bundle, "CLAUDE_INTERRUPT_TIMEOUT")


@pytest.mark.parametrize("schema", [False, True], ids=["free-form", "schema"])
def test_cli_reports_failed_when_a_bundle_write_fails_after_the_final_result(
        tmp_path: Path, monkeypatch, capsys, schema) -> None:
    events = [ROOT_TEXT, dict(SUCCESS, structured_output={"summary": "No defects.", "findings": []})] if schema else [ROOT_TEXT, SUCCESS]
    monkeypatch.setattr(supervisor_module, "build_claude_command", lambda *args, **kwargs: child(events, exit_code=0))
    monkeypatch.setattr(ClaudeSupervisor, "generate_run_id", lambda self: "run_fixed")
    runs = tmp_path / "runs"
    (runs / "run_fixed" / "review_report.md").mkdir(parents=True)  # the report write fails with an OSError
    argv = ["runner.py", REQUEST, "--json", "--output-dir", str(runs)]
    if schema:
        argv += ["--schema", str(BUNDLED_FINDING_SCHEMA)]
    monkeypatch.setattr(runner.sys, "argv", argv)
    monkeypatch.setattr(runner.sys, "stdin", io.StringIO(""))

    code = runner.main()

    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert (payload["status"], payload["findings"]) == ("FAILED", None)
    assert payload["metadata"]["supervisor_failure_reason"] == "CLAUDE_BUNDLE_WRITE_FAILED"
    bundle = Path(payload["bundle_dir"])
    assert json.loads((bundle / "metadata.json").read_text(encoding="utf-8")) == payload["metadata"]
    assert "review_report.md" in (bundle / "stderr.log").read_text(encoding="utf-8")


def test_an_unwritable_metadata_file_propagates_and_never_leaves_completed(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(ClaudeSupervisor, "generate_run_id", lambda self: "run_fixed")
    (tmp_path / "runs" / "run_fixed" / "metadata.json").mkdir(parents=True)
    supervisor = ClaudeSupervisor(output_base_dir=tmp_path / "runs", timer_config=FAST)

    with pytest.raises(OSError):
        supervisor.run_review(REQUEST, custom_command=child([ROOT_TEXT, SUCCESS], exit_code=0))

    run_dir = tmp_path / "runs" / "run_fixed"
    assert (run_dir / "metadata.json").is_dir() and not (run_dir / "metadata.json.tmp").exists()


def test_cli_prints_json_when_a_failed_diagnostics_write_leaves_a_partial_file(
        tmp_path: Path, monkeypatch, capsys) -> None:
    def broken_projection(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        raise ValueError("projection failed")  # diagnostics.json is left empty
    monkeypatch.setattr(supervisor_module, "build_claude_command", lambda *args, **kwargs: child([ROOT_TEXT, SUCCESS], exit_code=0))
    monkeypatch.setattr(supervisor_module, "build_diagnostic_report", broken_projection)
    monkeypatch.setattr(runner.sys, "argv", ["runner.py", REQUEST, "--json", "--output-dir", str(tmp_path / "runs")])
    monkeypatch.setattr(runner.sys, "stdin", io.StringIO(""))

    code = runner.main()

    payload = json.loads(capsys.readouterr().out)
    assert code == 1
    assert payload["metadata"]["supervisor_failure_reason"] == "CLAUDE_BUNDLE_WRITE_FAILED"
    assert payload["diagnostics"]["available"] is False
    bundle = Path(payload["bundle_dir"])
    assert (bundle / "diagnostics.json").read_text(encoding="utf-8") == ""
    assert json.loads((bundle / "metadata.json").read_text(encoding="utf-8")) == payload["metadata"]
