"""Focused tests for Agy Stop hook and controls directory lifecycle."""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.provider_runtime import (
    STOP_HOOK_REASON,
    build_agy_argv,
    ensure_controls_directory,
    evaluate_stop_payload,
)
from claude_agy_teamwork.round_state import RoundStateStore
from claude_agy_teamwork.security import capture_candidate_identity


def test_build_agy_argv_wires_add_dir_for_work_and_finalize(tmp_path):
    controls_dir = tmp_path / "controls"
    controls_dir.mkdir()
    resolved = str(controls_dir.resolve())

    # 1. New conversation (WORK)
    argv_new = build_agy_argv(
        executable="agy",
        prompt="Do the work",
        timeout_seconds=300,
        conversation_id=None,
        finalize_only=False,
        add_dir=controls_dir,
    )
    assert f"--add-dir={resolved}" in argv_new
    assert "--new-project" in argv_new
    assert "--mode=accept-edits" in argv_new

    # 2. Resumed conversation (WORK)
    argv_resumed = build_agy_argv(
        executable="agy",
        prompt="Repair findings",
        timeout_seconds=300,
        conversation_id="conv-resumed-42",
        finalize_only=False,
        add_dir=controls_dir,
    )
    assert f"--add-dir={resolved}" in argv_resumed
    assert "--conversation=conv-resumed-42" in argv_resumed
    assert "--mode=accept-edits" in argv_resumed

    # 3. Finalize-only
    argv_finalize = build_agy_argv(
        executable="agy",
        prompt="Finalize only",
        timeout_seconds=300,
        conversation_id="conv-resumed-42",
        finalize_only=True,
        add_dir=controls_dir,
    )
    assert f"--add-dir={resolved}" in argv_finalize
    assert "--conversation=conv-resumed-42" in argv_finalize
    assert "--mode=plan" in argv_finalize

    # 4. Omitting add_dir leaves it out of argv
    argv_no_controls = build_agy_argv(
        executable="agy",
        prompt="No controls",
        timeout_seconds=300,
    )
    assert not any(arg.startswith("--add-dir=") for arg in argv_no_controls)


def test_stop_hook_evaluates_fully_idle_decisions():
    # fullyIdle == False -> continue
    res_false = evaluate_stop_payload({"fullyIdle": False, "conversationId": "c1"})
    assert res_false["decision"] == "continue"
    assert res_false["reason"] == STOP_HOOK_REASON
    assert "Poll the existing" in res_false["reason"]

    # fullyIdle == True -> stop
    res_true = evaluate_stop_payload({"fullyIdle": True, "conversationId": "c1"})
    assert res_true == {"decision": "stop"}

    # String "false" and "true" are NOT boolean True -> fail-closed continue
    res_str_false = evaluate_stop_payload({"fullyIdle": "false", "conversationId": "c1"})
    assert res_str_false == {"decision": "continue", "reason": STOP_HOOK_REASON}
    res_str_true = evaluate_stop_payload({"fullyIdle": "true", "conversationId": "c1"})
    assert res_str_true == {"decision": "continue", "reason": STOP_HOOK_REASON}

    # Missing, null, integer or malformed types -> fail-closed continue
    assert evaluate_stop_payload({}) == {"decision": "continue", "reason": STOP_HOOK_REASON}
    assert evaluate_stop_payload({"fullyIdle": None}) == {"decision": "continue", "reason": STOP_HOOK_REASON}
    assert evaluate_stop_payload({"fullyIdle": 0}) == {"decision": "continue", "reason": STOP_HOOK_REASON}
    assert evaluate_stop_payload({"fullyIdle": 1}) == {"decision": "continue", "reason": STOP_HOOK_REASON}
    assert evaluate_stop_payload("not a dict") == {"decision": "continue", "reason": STOP_HOOK_REASON}


def test_stop_hook_script_execution_via_stdin(tmp_path):
    controls_dir = tmp_path / "controls"
    ensure_controls_directory(controls_dir)

    script_path = controls_dir / ".agents" / "stop_hook.py"
    assert script_path.is_file()
    assert os.access(script_path, os.X_OK)

    def run_hook(stdin_text: str) -> dict[str, Any]:
        proc = subprocess.run(
            [sys.executable, str(script_path)],
            input=stdin_text,
            capture_output=True,
            text=True,
            cwd=str(script_path.parent),
            check=True,
        )
        return json.loads(proc.stdout.strip())

    # Case 1: active task -> fullyIdle is false -> continue
    payload_active = json.dumps({"fullyIdle": False, "executionNum": 0})
    out_active = run_hook(payload_active)
    assert out_active["decision"] == "continue"
    assert out_active["reason"] == STOP_HOOK_REASON

    # Case 2: fully idle -> stop
    payload_idle = json.dumps({"fullyIdle": True, "executionNum": 1})
    out_idle = run_hook(payload_idle)
    assert out_idle == {"decision": "stop"}

    # Case 3: string "false" or "true" -> continue (fail-closed)
    payload_str_false = json.dumps({"fullyIdle": "false"})
    assert run_hook(payload_str_false) == {"decision": "continue", "reason": STOP_HOOK_REASON}
    payload_str_true = json.dumps({"fullyIdle": "true"})
    assert run_hook(payload_str_true) == {"decision": "continue", "reason": STOP_HOOK_REASON}

    # Case 4: empty or invalid JSON -> continue (fail-closed)
    assert run_hook("") == {"decision": "continue", "reason": STOP_HOOK_REASON}
    assert run_hook("not json") == {"decision": "continue", "reason": STOP_HOOK_REASON}
    assert run_hook("{}") == {"decision": "continue", "reason": STOP_HOOK_REASON}
    assert run_hook(json.dumps({"fullyIdle": 0})) == {"decision": "continue", "reason": STOP_HOOK_REASON}
    assert run_hook(json.dumps({"fullyIdle": None})) == {"decision": "continue", "reason": STOP_HOOK_REASON}


def test_controls_directory_excluded_from_candidate_digest(tmp_path):
    task_dir = tmp_path / "task-1"
    task_dir.mkdir(parents=True)
    workspace = task_dir / "workspace"
    workspace.mkdir()
    (workspace / "impl.py").write_text("def work(): return 1\n", encoding="utf-8")

    ident_before = capture_candidate_identity(workspace, root_binding="candidate")

    # Populate controls directory beside workspace
    controls_dir = task_dir / "controls"
    ensure_controls_directory(controls_dir)
    assert (controls_dir / ".agents" / "hooks.json").is_file()

    # Candidate digest must be 100% identical and independent of controls
    ident_after = capture_candidate_identity(workspace, root_binding="candidate")
    assert ident_before.digest == ident_after.digest

    # Mutating controls must not affect candidate digest
    (controls_dir / "extra.txt").write_text("arbitrary controls data", encoding="utf-8")
    ident_mutated_controls = capture_candidate_identity(workspace, root_binding="candidate")
    assert ident_before.digest == ident_mutated_controls.digest


def test_agy_work_missing_finish_fails_closed(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "code.py").write_text("initial = 1\n", encoding="utf-8")

    def project(_ws: Path, destination: Path, _scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True)
        (destination / "code.py").write_text("initial = 1\n", encoding="utf-8")
        return destination

    engine = SimpleHarnessEngine(workspace=workspace, projector=project)
    task_config = engine.init_task(
        task_id="missing-finish-task",
        goal="Produce valid code",
        scopes=("code.py",),
    )

    controls_dir = workspace / ".claude-agy-teamwork" / "missing-finish-task" / "controls"
    assert controls_dir.is_dir()
    assert (controls_dir / ".agents" / "hooks.json").is_file()

    from claude_agy_teamwork.engine import AgyExecutionResult

    # Mock agy executor that returns finish=None (failed/exhausted/interrupted before finish)
    def mock_incomplete_agy(kind, prompt, cwd, conv_id, observer):
        return AgyExecutionResult(finish=None, conversation_id="conv-incomplete")

    engine.agy_executor = mock_incomplete_agy

    # Executing run must fail closed with EngineExecutionError
    with pytest.raises(EngineExecutionError, match="current WORK finish is required"):
        engine.run("missing-finish-task")

    # Task state must remain PRODUCING and candidate must not be frozen/advanced
    state = engine.status("missing-finish-task")
    assert state is not None
    assert state.phase == "PRODUCING"
    assert state.candidate_path is None
    assert state.candidate_digest is None


def _installed_agy() -> str | None:
    found = shutil.which("agy")
    if found and Path(found).is_file() and os.access(found, os.X_OK):
        return found
    return None


@pytest.mark.live_external
@pytest.mark.skipif(
    _installed_agy() is None,
    reason="installed agy binary unavailable; required for the AGY-STOP-HOOK-001 live canary",
)
def test_installed_agy_stop_hook_canary(tmp_path):
    agy_bin = _installed_agy()
    assert agy_bin is not None

    controls_dir = tmp_path / "controls"
    ensure_controls_directory(controls_dir)

    # Verify hooks.json is parseable and uses python3 ./stop_hook.py
    hooks_path = controls_dir / ".agents" / "hooks.json"
    hooks_data = json.loads(hooks_path.read_text(encoding="utf-8"))
    assert "harness-stop-guard" in hooks_data
    assert hooks_data["harness-stop-guard"]["Stop"][0]["command"] == "python3 ./stop_hook.py"

    # Verify that the relative hook command resolves and executes from the hook cwd (the .agents dir)
    proc = subprocess.run(
        hooks_data["harness-stop-guard"]["Stop"][0]["command"],
        shell=True,
        cwd=str(hooks_path.parent),
        input=json.dumps({"fullyIdle": True}),
        capture_output=True,
        text=True,
        check=True,
    )
    res = json.loads(proc.stdout.strip())
    assert res == {"decision": "stop"}

    # Verify fail-closed active continuation through relative execution
    proc_active = subprocess.run(
        hooks_data["harness-stop-guard"]["Stop"][0]["command"],
        shell=True,
        cwd=str(hooks_path.parent),
        input=json.dumps({"fullyIdle": False}),
        capture_output=True,
        text=True,
        check=True,
    )
    res_active = json.loads(proc_active.stdout.strip())
    assert res_active["decision"] == "continue"
    assert res_active["reason"] == STOP_HOOK_REASON

    # Mandatory installed-Agy live canary execution
    ws = tmp_path / "ws"
    ws.mkdir()
    release_pipe = tmp_path / "background-release"
    started_receipt = tmp_path / "background-started"
    completed_receipt = tmp_path / "background-completed"
    os.mkfifo(release_pipe)
    wait_for_release = ws / "wait_for_release.py"
    wait_for_release.write_text(
        "from pathlib import Path\n"
        f"Path({str(started_receipt)!r}).write_text('started')\n"
        f"with open({str(release_pipe)!r}, 'rb', buffering=0) as release:\n"
        "    assert release.read(7) == b'release'\n"
        f"Path({str(completed_receipt)!r}).write_text('completed')\n"
        "print(456)\n",
        encoding="utf-8",
    )
    release_background = ws / "release_background.py"
    release_background.write_text(
        f"with open({str(release_pipe)!r}, 'wb', buffering=0) as release:\n"
        "    release.write(b'release')\n",
        encoding="utf-8",
    )
    wait_command = f"python3 {shlex.quote(str(wait_for_release))}"
    release_command = f"python3 {shlex.quote(str(release_background))}"
    prompt = (
        f"Run exactly this command using run_command with WaitMsBeforeAsync=1000: {wait_command}. "
        'Once it becomes a background task, do not poll it in the same model response; end your turn saying you will wait. '
        f"If the runtime continues you, run exactly this command using run_command: {release_command}. "
        'Then inspect the original background task to completion and finish with exactly 456.'
    )
    cmd = [
        str(agy_bin),
        f"--add-dir={controls_dir.resolve()}",
        f"--print={prompt}",
        "--mode=accept-edits",
        "--print-timeout=60s",
    ]
    res = subprocess.run(cmd, cwd=ws, capture_output=True, text=True, timeout=90)
    combined_output = (res.stdout or "") + "\n" + (res.stderr or "")
    assert res.returncode == 0, f"agy canary failed with returncode {res.returncode}:\n{combined_output}"
    assert "456" in combined_output, f"expected '456' in agy output:\n{combined_output}"
    assert started_receipt.read_text(encoding="utf-8") == "started"
    assert completed_receipt.read_text(encoding="utf-8") == "completed"

    events_path = controls_dir / ".agents" / "stop-events.ndjson"
    assert events_path.exists(), "stop-events.ndjson was not created by stop hook"
    events = [json.loads(line) for line in events_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(events) >= 2, f"expected at least 2 stop events (continuation then idle), got {len(events)}: {events}"

    # Assert ordered fullyIdle=false before terminal completion and final fullyIdle=true/stop
    false_indices = [i for i, ev in enumerate(events) if ev.get("fullyIdle") is False]
    true_indices = [i for i, ev in enumerate(events) if ev.get("fullyIdle") is True]
    assert false_indices, f"expected at least one fullyIdle=false event, got: {events}"
    assert true_indices, f"expected at least one fullyIdle=true event, got: {events}"
    assert false_indices[0] < true_indices[-1], (
        f"ordered failure: fullyIdle=false (index {false_indices[0]}) did not precede "
        f"final fullyIdle=true/stop (index {true_indices[-1]})"
    )
    assert events[-1].get("fullyIdle") is True, f"final event must have fullyIdle=True, got: {events[-1]}"
