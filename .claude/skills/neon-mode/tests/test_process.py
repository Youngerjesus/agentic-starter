"""Hung agy, the time limit, SIGTERM to the CLI, a CLI that died, `--detach` + `wait`, the stale-run sweep (plan
section 3 U1 tests "멈춘 agy ... SIGTERM", "기록 수명"). No real clock: the time limit fires when the fake agy says
it is ready (a FIFO), and `wait` blocks on the run lock, never on a sleep."""
from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from neon_mode.store import read_call_state, run_lock_path


def ready_fifo(env, monkeypatch) -> Path:
    fifo = env.tmp / "ready.fifo"
    os.mkfifo(fifo)
    return fifo


def read_pid(fifo: Path) -> int:
    with open(fifo) as fh:
        return int(fh.read().strip())


def reap_killed(pid: int) -> None:
    """The fake agy (a child of this test process) was killed by SIGKILL. When subprocess's own clean-up already
    reaped it, it simply no longer exists."""
    try:
        _, status = os.waitpid(pid, 0)
    except ChildProcessError:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        return
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL


def test_a_hung_fake_agy_ends_when_its_test_ends_without_repairing_it(env, monkeypatch):
    """A test that fails between a CLI death and its `wait` leaves the fake in its own session: nobody kills it (three
    were left running on 2026-11-25). The fixture's teardown ends it, whatever the test did."""
    fifo = ready_fifo(env, monkeypatch)
    pids = []

    def die(proc, timeout):
        pids.append(read_pid(fifo))
        raise CliDied()
    env.plan(["hang"])
    run_id = env.start()["run_id"]
    with pytest.raises(CliDied):
        env.neon("call", "--run", run_id, "--step", "draft", rt=env.runtime(wait_agy=die))
    os.kill(pids[0], 0)  # still running
    env.end_fakes()      # what the fixture does after every test
    try:
        _, status = os.waitpid(pids[0], 0)
    except ChildProcessError:  # subprocess's own clean-up reaped it first
        status = 0
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0
    with pytest.raises(ProcessLookupError):
        os.kill(pids[0], 0)


def test_time_limit_kills_the_group_and_is_a_transient_failure(env, monkeypatch):
    fifo = ready_fifo(env, monkeypatch)
    seen = []

    def limit_passes(proc, timeout):  # the time limit fires once the fake is running
        seen.append(read_pid(fifo))
        return None
    env.rt = env.runtime(wait_agy=limit_passes)
    env.plan(["hang", "hang"])
    run_id = env.start()["run_id"]
    code, out = env.neon("call", "--run", run_id, "--step", "draft")
    assert out["state"] == "fallback" and "시간 초과" in out["reason"]
    attempts = env.run(run_id)["calls"][0]["attempts"]
    assert [a["reason"] for a in attempts] == ["시간 초과", "시간 초과"] and all(a["timed_out"] for a in attempts)
    for pid in seen:  # killed and reaped by the CLI
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_sigterm_to_the_cli_kills_the_agy_group_and_records_interrupted(env, monkeypatch):
    fifo = ready_fifo(env, monkeypatch)
    env.plan(["hang"])
    run_id = env.start()["run_id"]
    cli = subprocess.Popen([sys.executable, "-m", "neon_mode", "call", "--run", run_id, "--step", "draft"],
                           env=env.subprocess_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    agy_pid = read_pid(fifo)
    cli.send_signal(signal.SIGTERM)
    cli.communicate()
    assert cli.returncode == 128 + signal.SIGTERM
    with pytest.raises(ProcessLookupError):
        os.kill(agy_pid, 0)
    run = env.run(run_id)
    assert run["calls"][0]["state"] == "interrupted"
    assert run["calls"][0]["attempts"][0]["reason"] == "interrupted"
    # the next wait treats it as the transient failure it is: one retry, here successful
    env.plan(["hang", "ok"])
    code, out = env.neon("wait", "--run", run_id, "--call", "c01")
    assert out["state"] == "done"
    assert [a["kind"] for a in env.run(run_id)["calls"][0]["attempts"]] == ["first", "retry_after_first"]


class CliDied(BaseException):  # a death, not an error the code handles
    pass


def test_wait_reconciles_a_cli_that_died_kills_the_live_group_and_retries(env, monkeypatch):
    fifo = ready_fifo(env, monkeypatch)
    pids = []

    def die(proc, timeout):  # the CLI dies while agy runs: nothing is recorded, the group stays alive
        pids.append(read_pid(fifo))
        raise CliDied()
    env.rt = env.runtime(wait_agy=die)
    env.plan(["hang", "ok"])
    run_id = env.start()["run_id"]
    with pytest.raises(CliDied):
        env.neon("call", "--run", run_id, "--step", "draft")
    state = read_call_state(env.rt, run_id, "c01")
    assert state["state"] == "running" and state["agy_pgid"] == pids[0]
    assert env.run(run_id)["calls"][0]["attempts"][0]["outcome"] is None
    env.rt = env.runtime()
    code, out = env.neon("wait", "--run", run_id, "--call", "c01")
    reap_killed(pids[0])
    assert out["state"] == "done"
    attempts = env.run(run_id)["calls"][0]["attempts"]
    assert attempts[0]["outcome"] == "transient" and "CLI" in attempts[0]["reason"]
    assert attempts[1]["kind"] == "retry_after_first" and attempts[1]["outcome"] == "ok"


def test_wait_after_a_second_dead_attempt_falls_back(env, monkeypatch):
    fifo = ready_fifo(env, monkeypatch)
    pids = []

    def die(proc, timeout):
        pids.append(read_pid(fifo))
        raise CliDied()
    env.rt = env.runtime(wait_agy=die)  # its inline worker dies the same way
    env.plan(["hang", "hang"])
    run_id = env.start()["run_id"]
    with pytest.raises(CliDied):
        env.neon("call", "--run", run_id, "--step", "draft")
    with pytest.raises(CliDied):  # wait reconciles attempt 1 and starts the retry, whose worker dies too
        env.neon("wait", "--run", run_id, "--call", "c01")
    reap_killed(pids[0])
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", rt=env.runtime())
    reap_killed(pids[1])
    assert out["state"] == "fallback" and env.run(run_id)["effective_mode"] == "claude"
    assert [a["outcome"] for a in env.run(run_id)["calls"][0]["attempts"]] == ["transient", "transient"]


def test_detached_call_outlives_its_command_and_wait_returns_done(env):
    """`call --detach` returns at once with the call id; the real detached worker holds the run lock; `wait`
    blocks on that lock (the injected wait) instead of sleeping, then reads done."""
    from neon_mode.runtime import spawn_worker
    env.plan(["ok"])
    rt = env.runtime()
    rt.spawn = lambda run_id, call_id, fd: spawn_worker(str(env.config_path), run_id, call_id, fd,
                                                        env.tmp / "worker.log")
    run_id = env.start(rt=rt)["run_id"]
    code, out = env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    assert code == 0 and out["state"] == "running" and out["call_id"] == "c01"
    lock_path = run_lock_path(rt, run_id)

    def until_the_worker_lets_go(seconds):
        fd = os.open(lock_path, os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.close(fd)
    waiter = env.runtime(sleep=until_the_worker_lets_go)
    code, done = env.neon("wait", "--run", run_id, "--call", "c01", "--max-seconds", "540", rt=waiter)
    os.waitpid(out["cli_pid"], 0)
    assert done["state"] == "done" and done["turn"] == 1, (env.tmp / "worker.log").read_text()
    assert read_call_state(rt, run_id, "c01")["cli_pid"] == out["cli_pid"]


def test_wait_returns_running_while_the_cli_holds_the_lock(env):
    env.plan(["ok"])
    run_id = env.start()["run_id"]
    rt = env.runtime()
    rt.spawn = lambda run_id, call_id, fd: 4242  # a worker that is (pretend) still running ...
    env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    fd = os.open(run_lock_path(rt, run_id), os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)  # ... and holds the run lock

    def tick(seconds):
        env.clock.advance(seconds=seconds)
    try:
        code, out = env.neon("wait", "--run", run_id, "--call", "c01", "--max-seconds", "30",
                             rt=env.runtime(sleep=tick))
    finally:
        os.close(fd)
    assert out["state"] == "running" and env.agy_calls() == []


def test_stale_open_run_is_swept_as_abandoned_and_its_home_removed(env):
    env.plan(["ok"])
    old = env.start()["run_id"]
    env.neon("call", "--run", old, "--step", "draft")
    home = Path(env.run(old)["home"])
    assert home.is_dir()
    fresh = env.start()["run_id"]
    env.clock.advance(hours=25)
    swept = env.start()["swept"]
    assert set(swept) == {old, fresh}
    assert env.run(old)["status"] == "abandoned" and not home.exists()
    assert Path(env.overrides["state_dir"], "runs", old, "transcripts").is_dir()  # the evidence stays
    code, summary = env.neon("session-summary")
    assert summary["abandoned"] == [old, fresh] or set(summary["abandoned"]) == {old, fresh}


def test_locked_run_is_not_swept(env):
    run_id = env.start()["run_id"]
    fd = os.open(run_lock_path(env.rt, run_id), os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    env.clock.advance(days=2)
    try:
        assert run_id not in env.start()["swept"]
    finally:
        os.close(fd)
    assert json.loads(Path(env.overrides["state_dir"], "runs", run_id, "run.json").read_text())["status"] == "open"
