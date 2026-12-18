"""Records written by two commands at once, workers that die before an attempt, a call started beside an orphaned
one, and calls of a swept run (review round 1 of U1). No real clock: workers are sequenced by the run lock, a FIFO
or an injected spawn; `wait` must never sleep where it is given a sleep that raises."""
from __future__ import annotations

import contextlib
import fcntl
import os
from pathlib import Path

import pytest

from test_process import CliDied, read_pid, reap_killed, ready_fifo

from neon_mode import calls, store
from neon_mode.runtime import NeonError, spawn_worker
from neon_mode.store import block_records, read_call_state, run_lock_path


class TooMany(Exception):
    pass


def no_sleep(seconds):
    raise AssertionError(f"wait slept {seconds}")


def test_a_note_made_while_the_call_runs_survives_the_calls_saves(env):
    review = env.file("review.md", "looks right")
    holder = {}

    def note_while_agy_runs(proc, timeout):
        code, out = env.neon("note", "--run", holder["run"], "--review", review, "--helper", "h1", rt=env.runtime())
        assert code == 0 and out["reviews"] == 1
        return proc.wait()
    env.rt = env.runtime(wait_agy=note_while_agy_runs)
    env.plan(["ok"])
    holder["run"] = run_id = env.start()["run_id"]
    code, out = env.neon("call", "--run", run_id, "--step", "synthesis")
    assert out["state"] == "done"
    run = env.run(run_id)
    assert len(run["reviews"]) == 1 and run["helpers"] == ["h1"]
    assert run["calls"][0]["state"] == "done" and run["calls"][0]["result"]["turn"] == 1
    sources = env.file("sources.md", f"- claim | source: Neon({out['conversation_id']}, 1)\n"
                                     "- draft | not-reached: one step was enough\n")
    code, result = env.neon("finish", "--run", run_id, "--sources", sources, "--output", out["response_file"],
                            rt=env.runtime())
    assert code == 0 and result["state"] == "finished", result


def _real_spawn(env, spawned, before=None):
    def spawn(run_id, call_id, fd):
        if len(spawned) >= 3:
            raise TooMany(f"{len(spawned)} workers started for one call")
        if before:
            before()
        pid = spawn_worker(str(env.config_path), run_id, call_id, fd, env.tmp / "worker.log")
        spawned.append(pid)
        return pid
    return spawn


def _until_the_lock_is_free(rt, run_id):
    def wait(seconds):
        fd = os.open(run_lock_path(rt, run_id), os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.close(fd)
    return wait


def _reap(pids):
    for pid in pids:
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, 0)


def test_a_detached_worker_that_fails_before_its_first_attempt_records_failed(env):
    env.plan(["ok"])
    rt = env.runtime()
    spawned: list[int] = []
    ref = env.repo / "skills/demo/ref-a.md"
    rt.spawn = _real_spawn(env, spawned, before=lambda: ref.unlink(missing_ok=True))
    run_id = env.start(rt=rt)["run_id"]
    code, out = env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    assert out["state"] == "running"
    waiter = env.runtime(sleep=_until_the_lock_is_free(rt, run_id))
    waiter.spawn = rt.spawn
    code, done = env.neon("wait", "--run", run_id, "--call", "c01", "--max-seconds", "30", rt=waiter)
    _reap(spawned)
    assert code == 1 and done["state"] == "failed" and "ref-a.md" in done["reason"], (env.tmp / "worker.log").read_text()
    assert len(spawned) == 1 and env.agy_calls() == []
    call = env.run(run_id)["calls"][0]
    assert call["state"] == "failed" and call["attempts"] == []


def test_a_worker_that_never_makes_an_attempt_is_restarted_once_then_failed(env):
    env.plan(["ok"])
    spawned: list[str] = []

    def never_runs(run_id, call_id, fd):  # the worker dies before doing anything
        if len(spawned) >= 5:
            raise TooMany(f"{len(spawned)} workers started for one call")
        spawned.append(call_id)
        return 4242
    rt = env.runtime()
    rt.spawn = never_runs
    run_id = env.start(rt=rt)["run_id"]
    env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    waiter = env.runtime(sleep=no_sleep)
    waiter.spawn = never_runs
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", "--max-seconds", "30", rt=waiter)
    assert code == 1 and out["state"] == "failed" and "시작" in out["reason"]
    assert len(spawned) == 2 and env.agy_calls() == []
    assert env.run(run_id)["calls"][0]["state"] == "failed"


def test_wait_checks_its_deadline_after_a_repair(env, monkeypatch):
    fifo = ready_fifo(env, monkeypatch)
    pids = []

    def die(proc, timeout):
        pids.append(read_pid(fifo))
        raise CliDied()
    env.rt = env.runtime(wait_agy=die)
    env.plan(["hang"])
    run_id = env.start()["run_id"]
    with pytest.raises(CliDied):
        env.neon("call", "--run", run_id, "--step", "draft")
    spawned = []

    def slow_start(run_id, call_id, fd):  # the retry's worker starts, the waiter's time runs out meanwhile
        if len(spawned) >= 3:
            raise TooMany(f"{len(spawned)} workers started for one call")
        spawned.append(call_id)
        env.clock.advance(seconds=600)
        return 4242
    waiter = env.runtime(sleep=no_sleep)
    waiter.spawn = slow_start
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", "--max-seconds", "30", rt=waiter)
    reap_killed(pids[0])
    assert code == 0 and out["state"] == "running" and len(spawned) == 1
    assert env.run(run_id)["calls"][0]["attempts"][0]["outcome"] == "transient"


def test_a_new_call_is_refused_while_an_earlier_call_of_the_run_is_unfinished(env, monkeypatch):
    fifo = ready_fifo(env, monkeypatch)
    pids = []

    def die(proc, timeout):
        pids.append(read_pid(fifo))
        raise CliDied()
    env.plan(["ok", "hang", "ok", "ok"])
    run_id = env.start()["run_id"]
    assert env.neon("call", "--run", run_id, "--step", "draft")[1]["state"] == "done"
    with pytest.raises(CliDied):
        env.neon("call", "--run", run_id, "--step", "synthesis", rt=env.runtime(wait_agy=die))
    code, out = env.neon("call", "--run", run_id, "--step", "draft", rt=env.runtime())
    assert code == 4 and "c02" in out["error"] and "neon wait" in out["error"]
    assert len(env.agy_calls()) == 2 and len(env.run(run_id)["calls"]) == 2
    os.kill(pids[0], 0)  # the orphan is still there until wait repairs the call
    code, out = env.neon("wait", "--run", run_id, "--call", "c02", rt=env.runtime())
    reap_killed(pids[0])
    assert out["state"] == "done"
    assert env.neon("call", "--run", run_id, "--step", "draft", rt=env.runtime())[1]["state"] == "done"


def test_a_swept_runs_call_is_final_and_wait_never_runs_agy_again(env, monkeypatch):
    fifo = ready_fifo(env, monkeypatch)
    pids = []

    def die(proc, timeout):
        pids.append(read_pid(fifo))
        raise CliDied()
    env.plan(["hang", "ok"])
    run_id = env.start()["run_id"]
    with pytest.raises(CliDied):
        env.neon("call", "--run", run_id, "--step", "draft", rt=env.runtime(wait_agy=die))
    env.clock.advance(hours=25)
    assert run_id in env.start()["swept"]
    reap_killed(pids[0])
    run = env.run(run_id)
    home = Path(run["home"])
    assert run["status"] == "abandoned" and run["calls"][0]["state"] == "abandoned" and not home.exists()
    assert run["calls"][0]["attempts"][0]["outcome"] == "transient"
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", rt=env.runtime(sleep=no_sleep))
    assert code == 1 and out["state"] == "failed" and "abandoned" in out["reason"]
    assert len(env.agy_calls()) == 1 and not home.exists()
    with pytest.raises(NeonError, match="abandoned"):
        calls.execute_call(env.runtime(), run_id, "c01")
    assert len(env.agy_calls()) == 1


def test_wait_on_a_closed_runs_unfinished_call_reports_failed(env):
    """A record swept before calls were marked: the call is still `running` while the run is abandoned."""
    env.plan(["ok"])
    rt = env.runtime()
    rt.spawn = lambda run_id, call_id, fd: 4242
    run_id = env.start(rt=rt)["run_id"]
    env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    path = Path(env.overrides["state_dir"], "runs", run_id, "run.json")
    record = env.run(run_id)
    record["status"] = "abandoned"
    path.write_text(__import__("json").dumps(record))
    waiter = env.runtime(sleep=no_sleep)
    waiter.spawn = lambda run_id, call_id, fd: pytest.fail("a worker was started for a closed run")
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", rt=waiter)
    assert code == 1 and out["state"] == "failed" and "abandoned" in out["reason"] and env.agy_calls() == []


def test_finish_refuses_an_interrupted_call(env):
    env.plan(["ok"])
    run_id = env.start()["run_id"]
    out = env.neon("call", "--run", run_id, "--step", "draft")[1]
    path = Path(env.overrides["state_dir"], "runs", run_id, "run.json")
    record = env.run(run_id)
    record["calls"][0]["state"] = "interrupted"
    path.write_text(__import__("json").dumps(record))
    env.neon("note", "--run", run_id, "--review", env.file("r.md", "ok"))
    sources = env.file("sources.md", f"- x | source: Neon({out['conversation_id']}, 1)\n")
    code, result = env.neon("finish", "--run", run_id, "--sources", sources)
    assert code == 1 and result["state"] == "not_finished"
    assert "interrupted" in "\n".join(result["problems"])
    assert Path(env.run(run_id)["home"]).exists()


def test_the_detaching_command_writes_no_call_state_after_starting_the_worker(env, monkeypatch):
    """The worker owns call-state.json once it runs (it writes the agy pid and pgid there)."""
    env.plan(["ok"])
    started = []
    late = []
    real_write = calls.write_call_state

    def write(rt, run_id, call_id, state):
        if started:
            late.append(dict(state))
        real_write(rt, run_id, call_id, state)
    monkeypatch.setattr(calls, "write_call_state", write)
    rt = env.runtime()

    def spawn(run_id, call_id, fd):
        started.append(call_id)
        return 4242
    rt.spawn = spawn
    run_id = env.start(rt=rt)["run_id"]
    code, out = env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    assert out == {"call_id": "c01", "state": "running", "cli_pid": 4242} and late == []


def test_a_death_between_the_record_and_the_call_state_is_repaired_by_wait(env, monkeypatch):
    """run.json says done, call-state.json still says running (the command died between the two writes)."""
    env.plan(["ok", "ok"])
    run_id = env.start()["run_id"]
    real = calls.write_call_state

    def die_at_the_final_state(rt, run, call, state):
        if state["state"] in calls.FINAL:
            raise CliDied()
        real(rt, run, call, state)
    monkeypatch.setattr(calls, "write_call_state", die_at_the_final_state)
    with pytest.raises(CliDied):
        env.neon("call", "--run", run_id, "--step", "draft")
    monkeypatch.setattr(calls, "write_call_state", real)
    waiter = env.runtime(sleep=no_sleep)
    waiter.spawn = lambda run_id, call_id, fd: pytest.fail("a worker was started for an ended call")
    fd = os.open(run_lock_path(waiter, run_id), os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)  # a poll while the lock is held (the writer alive) still reads the result
    try:
        code, out = env.neon("wait", "--run", run_id, "--call", "c01", rt=waiter)
    finally:
        os.close(fd)
    assert code == 0 and out["state"] == "done" and out["turn"] == 1 and out["conversation_id"], out
    assert Path(out["response_file"]).is_file()
    code, again = env.neon("wait", "--run", run_id, "--call", "c01", rt=waiter)
    assert again == out and read_call_state(env.rt, run_id, "c01")["state"] == "done"
    assert len(env.agy_calls()) == 1
    assert env.neon("call", "--run", run_id, "--step", "synthesis")[1]["state"] == "done"
    env.neon("note", "--run", run_id, "--review", env.file("r.md", "ok"))
    sources = env.file("sources.md", f"- x | source: Neon({out['conversation_id']}, 1)\n")
    code, result = env.neon("finish", "--run", run_id, "--sources", sources, "--output", out["response_file"])
    assert not any("not finished" in p for p in result.get("problems", [])), result
    assert code == 0 and result["state"] == "finished", result


def _inline_worker(env):
    rt = env.runtime()
    rt.spawn = lambda run_id, call_id, fd: (calls.run_worker(rt, run_id, call_id), 4242)[1]
    return rt


def _boom(*args, **kwargs):
    raise RuntimeError("copy broke")


def test_an_error_after_a_lasting_failure_still_blocks_and_falls_back(env, monkeypatch):
    env.plan(["quota"])
    rt = _inline_worker(env)
    run_id = env.start(rt=rt)["run_id"]
    monkeypatch.setattr(calls, "_copy_transcript", _boom)
    env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", rt=env.runtime(sleep=no_sleep))
    assert code == 1 and out["state"] == "fallback", out
    assert "사용량 한도" in out["reason"] and "copy broke" in out["reason"]
    run = env.run(run_id)
    assert run["effective_mode"] == "claude" and run["calls"][0]["attempts"][0]["outcome"] == "lasting"
    assert len(env.agy_calls()) == 1 and block_records(env.rt)[-1]["reason"] == "사용량 한도"


def test_a_lasting_failure_whose_block_record_cannot_be_written_still_falls_back(env, monkeypatch):
    env.plan(["quota"])
    rt = _inline_worker(env)
    run_id = env.start(rt=rt)["run_id"]

    def no_store(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(calls, "add_block", no_store)
    env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", rt=env.runtime(sleep=no_sleep))
    assert code == 1 and out["state"] == "fallback" and "disk full" in out["reason"], out
    run = env.run(run_id)
    assert run["effective_mode"] == "claude" and any("disk full" in line for line in run["first_lines"])
    assert len(env.agy_calls()) == 1


def test_an_error_after_a_successful_looking_attempt_is_transient_retried_once_then_falls_back(env, monkeypatch):
    env.plan(["ok", "ok"])
    rt = _inline_worker(env)
    run_id = env.start(rt=rt)["run_id"]
    monkeypatch.setattr(calls, "_copy_transcript", _boom)
    env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", rt=env.runtime(sleep=no_sleep))
    assert code == 1 and out["state"] == "fallback" and "copy broke" in out["reason"], out
    run = env.run(run_id)
    assert [a["outcome"] for a in run["calls"][0]["attempts"]] == ["transient", "transient"]
    assert run["effective_mode"] == "claude" and len(env.agy_calls()) == 2 and block_records(env.rt) == []


def test_a_run_changed_after_the_sweeps_first_read_is_not_swept(env, monkeypatch):
    run_id = env.start()["run_id"]
    env.clock.advance(hours=25)
    stale = [env.run(run_id)]  # what the sweep read first
    env.neon("note", "--run", run_id, "--review", env.file("r.md", "ok"))  # then the run changes
    monkeypatch.setattr(store, "all_runs", lambda rt: stale)
    assert store.sweep_stale(env.runtime()) == []
    run = env.run(run_id)
    assert run["status"] == "open" and Path(run["home"]).exists()
