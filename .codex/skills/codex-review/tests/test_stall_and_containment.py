"""
.codex/skills/codex-review/tests/test_stall_and_containment.py
Unit tests for multi-clock timers, STALL state machine, and PGID process group containment (AC-003).
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import time
import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

from supervisor import (
    CodexSupervisor,
    ExecutionMetadata,
    FAIL_ABSOLUTE_TIMEOUT,
    FAIL_STARTUP,
    FAIL_STALL_CONFIRMED,
    FAIL_TRANSPORT_CLOSED,
    ProcessContainment,
    StallStateMachine,
    TimerConfig,
)


# Real-process tests re-check the group and the IO loop every 10 ms; defaults are 0.1 s / 0.2 s.
FAST_POLL = {"io_poll_interval": 0.01, "cleanup_poll_interval": 0.01}


class MockClock:
    """Deterministic mock time provider."""

    def __init__(self, start_time: float = 1000.0) -> None:
        self.current_time = start_time

    def time(self) -> float:
        return self.current_time

    def advance(self, seconds: float) -> None:
        self.current_time += seconds


def test_module_has_unique_top_level_function_definitions() -> None:
    """Hardlink aliases must not cause the same helper patch to be applied twice."""
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"), filename=__file__)
    function_names = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    duplicates = sorted({name for name in function_names if function_names.count(name) > 1})
    assert duplicates == []


def _pgid_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False


def _wait_for_file(path: Path, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            try:
                if path.stat().st_size > 0:
                    return
            except OSError:
                pass
        time.sleep(0.01)
    raise AssertionError(f"timed out waiting for {path}")


def test_startup_timeout_transition():
    clock = MockClock()
    cfg = TimerConfig(startup_timeout=30.0)
    machine = StallStateMachine(config=cfg, clock=clock.time)

    status, err = machine.evaluate_state("STARTING")
    assert status == "STARTING"
    assert err is None

    # Advance beyond startup timeout without activity
    clock.advance(31.0)
    status, err = machine.evaluate_state("STARTING")
    assert status == "FAILED"
    assert err == FAIL_STARTUP


def test_startup_window_does_not_trigger_activity_or_progress_timeout_early():
    clock = MockClock()
    cfg = TimerConfig(
        startup_timeout=180.0,
        activity_timeout=60.0,
        progress_timeout=120.0,
        stall_grace_period=30.0,
        absolute_timeout=600.0,
    )
    assert TimerConfig().startup_timeout == 90.0
    machine = StallStateMachine(config=cfg, clock=clock.time)

    # At 150s (> activity_timeout=60.0 and > progress_timeout=120.0, < startup_timeout=180.0)
    # with no startup event yet, neither activity_timeout nor progress_timeout may preempt startup.
    clock.advance(150.0)
    status, err = machine.evaluate_state("RUNNING")
    assert status == "RUNNING"
    assert err is None

    # First startup event arrives at 150s; startup time must not consume post-startup progress budget.
    machine.record_activity()
    status, err = machine.evaluate_state("RUNNING")
    assert status == "RUNNING"
    assert err is None

    # Non-progress activity 50s after startup keeps session RUNNING (50s < progress_timeout=120s).
    clock.advance(50.0)
    machine.record_activity()
    status, err = machine.evaluate_state("RUNNING")
    assert status == "RUNNING"
    assert err is None

    # Subsequent 65s of silence (> activity_timeout=60.0) triggers FAIL_TRANSPORT_CLOSED.
    clock.advance(65.0)
    status, err = machine.evaluate_state("RUNNING")
    assert status == "FAILED"
    assert err == FAIL_TRANSPORT_CLOSED


def test_stall_suspected_to_stall_confirmed_transition():
    clock = MockClock()
    cfg = TimerConfig(
        startup_timeout=30.0,
        activity_timeout=600.0,
        progress_timeout=120.0,
        stall_grace_period=30.0,
        absolute_timeout=1000.0,
    )
    machine = StallStateMachine(config=cfg, clock=clock.time)
    machine.record_activity()
    machine.record_progress()

    # Inactivity within progress timeout
    clock.advance(100.0)
    status, err = machine.evaluate_state("RUNNING")
    assert status == "RUNNING"
    assert err is None

    # Exceed progress timeout -> STALL_SUSPECTED
    clock.advance(25.0)  # Total 125s
    status, err = machine.evaluate_state("RUNNING")
    assert status == "STALL_SUSPECTED"
    assert err is None

    # Within grace period -> still STALL_SUSPECTED
    clock.advance(20.0)
    status, err = machine.evaluate_state("STALL_SUSPECTED")
    assert status == "STALL_SUSPECTED"
    assert err is None

    # Exceed grace period -> STALL_CONFIRMED
    clock.advance(15.0)  # Total 35s in grace
    status, err = machine.evaluate_state("STALL_SUSPECTED")
    assert status == "STALL_CONFIRMED"
    assert err == FAIL_STALL_CONFIRMED


def test_stall_recovery_on_forward_progress():
    clock = MockClock()
    cfg = TimerConfig(
        activity_timeout=600.0,
        progress_timeout=120.0,
        stall_grace_period=30.0,
    )
    machine = StallStateMachine(config=cfg, clock=clock.time)
    machine.record_activity()
    machine.record_progress()

    # Enter STALL_SUSPECTED
    clock.advance(125.0)
    status, _ = machine.evaluate_state("RUNNING")
    assert status == "STALL_SUSPECTED"

    # Forward progress occurs within grace period
    clock.advance(10.0)
    machine.record_progress()

    # Status returns to RUNNING
    status, err = machine.evaluate_state("STALL_SUSPECTED")
    assert status == "RUNNING"
    assert err is None


def test_absolute_timeout_transition():
    clock = MockClock()
    cfg = TimerConfig(absolute_timeout=300.0)
    machine = StallStateMachine(config=cfg, clock=clock.time)
    machine.record_activity()
    machine.record_progress()

    clock.advance(305.0)
    status, err = machine.evaluate_state("RUNNING")
    assert status == "FAILED"
    assert err == FAIL_ABSOLUTE_TIMEOUT


def test_pgid_containment_and_zero_zombie_processes():
    """
    Spawn a dummy background subprocess tree that sleeps indefinitely,
    and assert that ProcessContainment cleanly terminates the entire PGID.
    """
    preexec = ProcessContainment.create_process_group_preexec()

    # Spawn python process that spawns a child sleeper
    child_code = (
        "import subprocess, time, sys;"
        "sub = subprocess.Popen(['sleep', '100']);"
        "time.sleep(100);"
    )

    proc = subprocess.Popen(
        [sys.executable, "-c", child_code],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=preexec,
    )

    pid = proc.pid
    pgid = os.getpgid(pid) if hasattr(os, "getpgid") else pid

    assert ProcessContainment.is_alive(pid) is True

    # Terminate process group
    terminated = ProcessContainment.terminate_group_graceful(
        pgid=pgid, pid=pid, grace_seconds=1.0, poll_interval=0.01
    )
    assert terminated is True
    assert ProcessContainment.is_alive(pid) is False


def test_successful_review_reaps_lingering_descendant(tmp_path: Path):
    child_pid_file = tmp_path / "child.pid"
    child_code = (
        "import json, pathlib, subprocess, sys;"
        "child=subprocess.Popen(['sleep', '30'],"
        " stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL);"
        "pathlib.Path(sys.argv[1]).write_text(str(child.pid));"
        "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Review complete.'}}), flush=True);"
        "print(json.dumps({'type':'turn.completed'}), flush=True)"
    )
    supervisor = CodexSupervisor(
        output_base_dir=tmp_path / "runs",
        timer_config=TimerConfig(interrupt_deadline=0.2, **FAST_POLL),
    )
    metadata = None
    try:
        metadata, findings, _ = supervisor.run_review(
            review_request="Review the process-containment fixture and return a response.",
            diff_content="diff --git a/a.py b/a.py\n+changed\n",
            custom_command=[sys.executable, "-c", child_code, str(child_pid_file)],
        )
        assert metadata.supervisor_status == "COMPLETED"
        assert findings is None
        assert metadata.pgid is not None
        assert not _pgid_alive(metadata.pgid)
    finally:
        if metadata is not None and metadata.pgid is not None:
            ProcessContainment.kill_pgid(metadata.pgid, signal.SIGKILL)


def test_termination_verifies_group_after_leader_exits(tmp_path: Path):
    child_pid_file = tmp_path / "stubborn-child.pid"
    # The stubborn child ignores SIGTERM (an ignored disposition survives exec), so only
    # SIGKILL escalation after the leader exits can end it.
    stubborn_child = 'trap "" TERM; echo ready > "$1"; exec sleep 30'
    child_code = (
        "import subprocess, sys, time;"
        "subprocess.Popen(['/bin/sh', '-c', sys.argv[2], 'stubborn', sys.argv[1]]);"
        "time.sleep(30)"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", child_code, str(child_pid_file), stubborn_child],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        preexec_fn=ProcessContainment.create_process_group_preexec(),
    )
    pgid = os.getpgid(proc.pid)
    try:
        _wait_for_file(child_pid_file)
        assert ProcessContainment.terminate_group_graceful(
            pgid=pgid,
            pid=proc.pid,
            grace_seconds=0.05,
            poll_interval=0.01,
        )
        assert not _pgid_alive(pgid)
    finally:
        ProcessContainment.kill_pgid(pgid, signal.SIGKILL)
        proc.wait(timeout=2)


def test_keyboard_interrupt_still_reaps_process_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    pgid_file = tmp_path / "review.pgid"
    child_code = (
        "import os, pathlib, subprocess, sys, time;"
        "subprocess.Popen(['sleep', '30']);"
        "pathlib.Path(sys.argv[1]).write_text(str(os.getpgrp()));"
        "time.sleep(30)"
    )
    real_select = select.select

    def interrupt_after_spawn(*args, **kwargs):
        _wait_for_file(pgid_file)
        raise KeyboardInterrupt

    import supervisor as supervisor_module
    monkeypatch.setattr(supervisor_module.select, "select", interrupt_after_spawn)
    supervisor = CodexSupervisor(
        output_base_dir=tmp_path / "runs",
        timer_config=TimerConfig(interrupt_deadline=0.2, **FAST_POLL),
    )
    try:
        with pytest.raises(KeyboardInterrupt):
            supervisor.run_review(
                review_request="Review the interrupt-containment fixture and return a response.",
                diff_content="diff --git a/a.py b/a.py\n+changed\n",
                custom_command=[sys.executable, "-c", child_code, str(pgid_file)],
            )
        pgid = int(pgid_file.read_text())
        assert not _pgid_alive(pgid)
    finally:
        monkeypatch.setattr(supervisor_module.select, "select", real_select)
        if pgid_file.exists():
            text = pgid_file.read_text().strip()
            if text.isdigit():
                ProcessContainment.kill_pgid(int(text), signal.SIGKILL)


def test_inherited_pipes_do_not_delay_review_return(tmp_path: Path):
    # The grandchild outlives the review by far, so only a regression that waits for the
    # inherited pipes (>= 30 s) can exceed the bound, however loaded the host is.
    pid_file = tmp_path / "grandchild.pid"
    grandchild = ["/bin/sh", "-c", 'echo $$ > "$1"; exec sleep 30', "grandchild", str(pid_file)]
    # The child prints its completion events only after the grandchild has recorded its
    # pid, so the supervisor cannot clean up the group before the pid file exists.
    child_code = (
        "import json, os, subprocess, sys, time\n"
        f"subprocess.Popen({grandchild!r})\n"
        "deadline = time.monotonic() + 5.0\n"
        f"while not (os.path.exists({str(pid_file)!r}) and open({str(pid_file)!r}).read().endswith('\\n')):\n"
        "    if time.monotonic() > deadline:\n"
        "        sys.exit('grandchild pid file was not written within 5 s')\n"
        "    time.sleep(0.01)\n"
        "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Review complete.'}}), flush=True)\n"
        "print(json.dumps({'type':'turn.completed'}), flush=True)"
    )
    supervisor = CodexSupervisor(
        output_base_dir=tmp_path / "runs",
        timer_config=TimerConfig(interrupt_deadline=0.2, **FAST_POLL),
    )
    try:
        started = time.monotonic()
        metadata, findings, _ = supervisor.run_review(
            review_request="Review the inherited-pipe fixture and return a response.",
            diff_content="diff --git a/a.py b/a.py\n+changed\n",
            custom_command=[sys.executable, "-c", child_code],
        )
        elapsed = time.monotonic() - started
        assert metadata.supervisor_status == "COMPLETED"
        assert findings is None
        assert elapsed < 15.0
    finally:
        text = pid_file.read_text().strip() if pid_file.exists() else ""
        if text.isdigit():
            try:
                os.kill(int(text), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_multiline_jsonl_burst_does_not_starve_progress_or_clobber_timeout_status(tmp_path: Path):
    # Timing: progress_timeout + grace = 0.2 s. Each silence (0.1 s, 0.12 s) stays inside it,
    # but together they exceed it, so the run completes only if the burst resets progress.
    # 1. A burst containing item.started + item.completed (including literal
    #    U+2028, U+2029, and U+0085 inside the JSON string) in a single write
    #    must drain both lines on LF boundaries without splitting Unicode
    #    separators and reset progress timers.
    burst_progress_code = (
        "import json, sys, time;"
        "sys.stdout.write(json.dumps({'type':'thread.started'}) + '\\n');"
        "sys.stdout.flush();"
        "time.sleep(0.1);"
        "msg = 'Burst\\u2028ok\\u2029with\\x85separators.';"
        "sys.stdout.write("
        "json.dumps({'type':'item.started'}) + '\\n' + "
        "json.dumps({'type':'item.completed','item':{'type':'agent_message','text':msg}}, ensure_ascii=False) + '\\n'"
        ");"
        "sys.stdout.flush();"
        "time.sleep(0.12);"
        "sys.stdout.write(json.dumps({'type':'turn.completed'}) + '\\n');"
        "sys.stdout.flush()"
    )
    sup_progress = CodexSupervisor(
        output_base_dir=tmp_path / "burst-progress",
        timer_config=TimerConfig(
            startup_timeout=5.0,
            activity_timeout=5.0,
            progress_timeout=0.05,
            stall_grace_period=0.15,
            absolute_timeout=5.0,
            interrupt_deadline=0.2,
            **FAST_POLL,
        ),
    )
    meta_ok, _, bundle_ok = sup_progress.run_review(
        review_request="Verify multi-line burst progress handling.",
        custom_command=[sys.executable, "-c", burst_progress_code],
    )
    assert meta_ok.supervisor_status == "COMPLETED"
    assert meta_ok.supervisor_failure_reason is None
    assert (bundle_ok / "review_report.md").read_text(encoding="utf-8") == (
        "Burst\u2028ok\u2029with\x85separators."
    )

    # 2. A burst containing thread.started + turn.started followed by a timeout
    #    must remain FAILED (never overwritten to RUNNING during finally drain).
    burst_timeout_code = (
        "import json, sys, time;"
        "sys.stdout.write(json.dumps({'type':'thread.started'}) + '\\n' + json.dumps({'type':'turn.started'}) + '\\n');"
        "sys.stdout.flush();"
        "time.sleep(10)"
    )
    sup_timeout = CodexSupervisor(
        output_base_dir=tmp_path / "burst-timeout",
        timer_config=TimerConfig(
            startup_timeout=5.0,
            activity_timeout=5.0,
            progress_timeout=5.0,
            absolute_timeout=0.1,
            interrupt_deadline=0.2,
            **FAST_POLL,
        ),
    )
    meta_timeout, _, _ = sup_timeout.run_review(
        review_request="Verify timeout status is preserved after draining buffered events.",
        custom_command=[sys.executable, "-c", burst_timeout_code],
    )
    assert meta_timeout.supervisor_status == "FAILED"
    assert meta_timeout.supervisor_failure_reason == FAIL_ABSOLUTE_TIMEOUT


def test_first_non_progress_startup_event_anchors_metadata_last_progress_at():
    supervisor = CodexSupervisor()
    metadata = ExecutionMetadata(
        run_id="run_startup_anchor",
        started_at="2026-01-01T00:00:00+00:00",
        last_activity_at="2026-01-01T00:00:00+00:00",
        last_progress_at="2026-01-01T00:00:00+00:00",
    )
    machine = StallStateMachine()
    supervisor.handle_event({"type": "thread.started"}, metadata, machine)
    assert metadata.last_progress_at != "2026-01-01T00:00:00+00:00"
    assert metadata.last_progress_at == metadata.last_activity_at
