"""Mode decision (owner > block > default, inner runs inherit), the hierarchical handoff, and the machine-wide block
store (plan section 3 U1 tests "모드 결정", "차단")."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import SCRIPTS

from neon_mode import calls, snapshot, store
from neon_mode.store import add_block, block_dir, block_records


def call(env, run_id, step="draft", *extra, rt=None):
    return env.neon("call", "--run", run_id, "--step", step, *extra, rt=rt)


def test_owner_beats_block_beats_default(env):
    assert env.start()["reason"] == "설정 기본값(neon)"
    env.save_config(default_mode="claude")
    env.rt = env.runtime()
    out = env.start()
    assert out["mode"] == "claude" and out["reason"] == "설정 기본값(claude)"
    owner = env.start("--owner", "neon", "--owner-quote", "Neon으로", "--owner-turn", "3")
    assert owner["mode"] == "neon" and env.run(owner["run_id"])["mode"]["owner_turn"] == 3
    env.save_config(default_mode="neon")
    env.rt = env.runtime()
    add_block(env.rt, "사용량 한도", {})
    blocked = env.start()
    assert blocked["mode"] == "claude" and blocked["reason"].startswith("Neon 차단(사용량 한도")
    assert env.start("--owner", "neon", "--owner-quote", "Neon으로")["mode"] == "neon"


def test_owner_needs_the_quote(env):
    code, out = env.neon("start", "--skill", "demo", "--owner", "claude")
    assert code == 2 and "--owner-quote" in out["error"]


def test_inner_run_inherits_the_effective_mode_and_checks_the_block_first(env):
    outer = env.start()["run_id"]
    inner = env.start("--parent", outer, skill="inner")
    assert inner["mode"] == "neon" and "물려받음" in inner["reason"]
    env.plan(["fail", "fail"])
    call(env, outer)  # the outer run falls back to Claude
    after = env.start("--parent", outer, skill="inner")
    assert after["mode"] == "claude" and "물려받음(claude)" in after["reason"]
    owner_outer = env.start("--owner", "neon", "--owner-quote", "Neon으로")["run_id"]
    add_block(env.rt, "모델 없음", {})
    nested = env.start("--parent", owner_outer, skill="inner")  # inherited mode never calls agy during a block
    assert nested["mode"] == "claude" and nested["reason"].startswith("Neon 차단")


def test_hierarchical_handoff_claude_means_no_agy(env):
    run_id = env.start("--owner", "claude", "--owner-quote", "Claude로", skill="systematic-debugging")["run_id"]
    code, packet = env.neon("handoff", "--run", run_id)
    assert packet["mode"] == "claude" and packet["conversation_id"] == "아직 없음"
    code, out = call(env, run_id, "draft", "--actor", "debug-parent-orchestrator")
    assert code == 3 and env.agy_calls() == []


def test_hierarchical_handoff_neon_root_and_actor_share_one_conversation(env):
    env.plan(["ok", "ok"])
    run_id = env.start(skill="systematic-debugging")["run_id"]
    code, packet = env.neon("handoff", "--run", run_id)
    assert packet["mode"] == "neon" and packet["conversation_id"] == "아직 없음"
    assert packet["record"].endswith(f"{run_id}/run.json")
    first = call(env, run_id, "draft", "--actor", "debug-parent-orchestrator")[1]  # the actor opens it
    obs = env.file("obs.txt", "test output: 3 failed")
    second = call(env, run_id, "synthesis", "--actor", "debug-parent-orchestrator",
                  "--material", f"observation:{obs}")[1]
    assert first["conversation_id"] == second["conversation_id"]
    assert env.neon("handoff", "--run", run_id)[1]["conversation_id"] == first["conversation_id"]
    run = env.run(run_id)
    assert {c["actor"] for c in run["calls"]} == {"debug-parent-orchestrator"}
    assert len(run["conversations"]) == 1


def test_block_written_during_a_run_stops_its_next_call(env):
    env.plan(["ok", "ok"])
    run_id = env.start()["run_id"]
    assert call(env, run_id)[1]["state"] == "done"
    other = env.runtime(session="S2")  # another session hits a lasting failure
    add_block(other, "사용량 한도", {"session_id": "S2"})
    code, out = call(env, run_id, "synthesis")
    assert out["state"] == "fallback" and out["reason"].startswith("Neon 차단(사용량 한도")
    assert len(env.agy_calls()) == 1
    run = env.run(run_id)
    assert run["effective_mode"] == "claude" and run["mode_history"][-1]["step"] == "synthesis"


def _detached_but_not_started(env, *start_args):
    """A detached call whose worker has not run yet (the injected spawn only records it)."""
    pending: list[str] = []
    rt = env.runtime()
    rt.spawn = lambda run_id, call_id, fd: (pending.append(call_id), 4242)[1]
    run_id = env.start(*start_args, rt=rt)["run_id"]
    code, out = env.neon("call", "--run", run_id, "--step", "draft", "--detach", rt=rt)
    assert out["state"] == "running" and pending == ["c01"]
    return run_id


def test_a_detached_worker_checks_the_block_before_its_first_attempt(env):
    """Codex review round 1 #2: session A's worker starts after session B wrote a block."""
    env.plan(["ok"])
    run_id = _detached_but_not_started(env)
    add_block(env.runtime(session="S2"), "사용량 한도", {"session_id": "S2"})
    out = calls.run_worker(env.runtime(), run_id, "c01")
    assert out["state"] == "fallback" and out["reason"].startswith("Neon 차단(사용량 한도")
    assert env.agy_calls() == []
    run = env.run(run_id)
    assert run["calls"][0]["attempts"] == [] and run["effective_mode"] == "claude"


SNAPSHOT = {"writers_version": "v-test", "roots": ["."], "skip_dirs": [], "writers": [], "am_rows_command": "echo 0"}


def _snapshot_env(env, monkeypatch, before_take):
    """A run whose `--verify-snapshot` calls `before_take(n)` at the start of the n-th snapshot; returns the folders
    the snapshots were given (agy's working folders)."""
    env.save_config(snapshot=SNAPSHOT)
    env.rt = env.runtime()
    real, workdirs = snapshot.take, []

    def take(config, repo, workdir):
        workdirs.append(workdir)
        before_take(len(workdirs))
        return real(config, repo, workdir)
    monkeypatch.setattr(snapshot, "take", take)
    return workdirs


def test_a_block_recorded_during_the_before_snapshot_stops_the_launch(env, monkeypatch):
    workdirs = _snapshot_env(env, monkeypatch, lambda n: add_block(env.runtime(session="S2"), "사용량 한도", {}))
    env.plan(["ok"])
    run_id = env.start()["run_id"]
    out = call(env, run_id, "draft", "--verify-snapshot")[1]
    assert out["state"] == "fallback" and out["reason"].startswith("Neon 차단(사용량 한도")
    assert env.agy_calls() == [] and env.run(run_id)["calls"][0]["attempts"] == []
    assert len(workdirs) == 1 and not workdirs[0].exists()


def test_a_block_recorded_during_the_retrys_before_snapshot_stops_the_retry(env, monkeypatch):
    def block_at_third(n):  # 1 and 2 are the first attempt's before and after, 3 is the retry's before
        if n == 3:
            add_block(env.runtime(session="S2"), "사용량 한도", {})
    workdirs = _snapshot_env(env, monkeypatch, block_at_third)
    env.plan(["fail", "ok"])
    run_id = env.start()["run_id"]
    out = call(env, run_id, "draft", "--verify-snapshot")[1]
    assert out["state"] == "fallback" and out["reason"].startswith("Neon 차단(사용량 한도")
    assert len(env.agy_calls()) == 1 and len(workdirs) == 3 and not any(w.exists() for w in workdirs)
    assert [a["outcome"] for a in env.run(run_id)["calls"][0]["attempts"]] == ["transient"]


def test_an_owner_explicit_run_launches_despite_a_block_recorded_during_the_snapshot(env, monkeypatch):
    workdirs = _snapshot_env(env, monkeypatch, lambda n: add_block(env.runtime(session="S2"), "모델 없음", {}))
    env.plan(["ok"])
    run_id = env.start("--owner", "neon", "--owner-quote", "Neon으로")["run_id"]
    assert call(env, run_id, "draft", "--verify-snapshot")[1]["state"] == "done"
    assert len(env.agy_calls()) == 1 and not any(w.exists() for w in workdirs)


def test_a_failing_before_snapshot_is_a_recorded_attempt_retried_once_then_falls_back(env, monkeypatch):
    def broken(n):
        raise OSError("disk gone")
    workdirs = _snapshot_env(env, monkeypatch, broken)
    run_id = env.start()["run_id"]
    out = call(env, run_id, "draft", "--verify-snapshot")[1]
    assert out["state"] == "fallback" and "disk gone" in out["reason"] and env.agy_calls() == []
    assert [a["outcome"] for a in env.run(run_id)["calls"][0]["attempts"]] == ["transient", "transient"]
    assert len(workdirs) == 2 and not any(w.exists() for w in workdirs)


def test_a_refused_prompt_leaves_no_working_folder(env, monkeypatch):
    workdirs = _snapshot_env(env, monkeypatch, lambda n: None)
    env.save_config(first_message_max_bytes=10)
    env.rt = env.runtime()
    run_id = env.start()["run_id"]
    assert call(env, run_id, "draft", "--verify-snapshot")[1]["state"] == "failed"
    assert len(workdirs) == 1 and not workdirs[0].exists()


def test_a_worker_respawned_by_wait_checks_the_block_before_its_attempt(env):
    env.plan(["ok"])
    run_id = _detached_but_not_started(env)  # its worker never ran: `wait` repairs the call with a new worker
    add_block(env.runtime(session="S2"), "모델 없음", {"session_id": "S2"})
    waiter = env.runtime()
    waiter.spawn = lambda r, c, fd: (calls.execute_call(waiter, r, c), 0)[1]
    code, out = env.neon("wait", "--run", run_id, "--call", "c01", "--max-seconds", "30", rt=waiter)
    assert out["state"] == "fallback" and out["reason"].startswith("Neon 차단(모델 없음")
    assert env.agy_calls() == []


def test_an_owner_explicit_detached_worker_still_calls_agy_during_a_block(env):
    env.plan(["ok"])
    run_id = _detached_but_not_started(env, "--owner", "neon", "--owner-quote", "Neon으로")
    add_block(env.runtime(session="S2"), "사용량 한도", {"session_id": "S2"})
    assert calls.run_worker(env.runtime(), run_id, "c01")["state"] == "done"
    assert len(env.agy_calls()) == 1


def test_owner_explicit_run_calls_agy_during_a_block_and_a_new_lasting_failure_falls_back_at_once(env):
    add_block(env.rt, "사용량 한도", {})
    run_id = env.start("--owner", "neon", "--owner-quote", "Neon으로")["run_id"]
    env.plan(["ok", "quota"])
    assert call(env, run_id)[1]["state"] == "done"
    out = call(env, run_id, "synthesis")[1]
    assert out["state"] == "fallback" and len(env.agy_calls()) == 2  # no retry
    assert len(block_records(env.rt)) == 2


def test_a_block_written_while_the_store_is_being_read_counts(env, monkeypatch):
    real = store.block_records

    def read(rt):
        env.clock.advance(milliseconds=100)
        add_block(env.runtime(session="S2"), "사용량 한도", {})
        return real(rt)

    monkeypatch.setattr(store, "block_records", read)
    assert store.block_state(env.rt)["blocked"]


def test_block_ends_after_its_time_and_never_past_the_end_of_the_kst_day(env):
    record = add_block(env.rt, "사용량 한도", {})
    assert record["until"] == "2026-11-25T14:00:00+09:00"  # 10:00 + 4 h
    env.clock.advance(hours=4)
    assert env.start()["mode"] == "neon"
    env.clock.advance(hours=8)  # 22:00
    late = add_block(env.rt, "모델 없음", {})
    assert late["until"] == "2026-11-26T00:00:00+09:00"
    env.clock.advance(hours=2)
    assert env.start()["mode"] == "neon"


def test_corrupt_block_store_means_claude_with_the_reason_shown(env):
    add_block(env.rt, "사용량 한도", {})
    env.clock.advance(days=1)
    with open(block_dir(env.rt) / "failures.jsonl", "a") as out:
        out.write("{not json\n")
    out = env.start()
    assert out["mode"] == "claude" and "Neon 차단 기록을 읽지 못함" in out["reason"] and "line 2" in out["reason"]
    assert env.run(out["run_id"])["first_lines"] == [out["reason"]]


@pytest.mark.parametrize("operation", ["stat", "read_text"])
def test_unreadable_block_store_reports_lookup_and_read_errors(env, monkeypatch, operation):
    add_block(env.rt, "사용량 한도", {})
    ledger = block_dir(env.rt) / "failures.jsonl"
    original = getattr(Path, operation)

    def denied(path, *args, **kwargs):
        if path == ledger:
            raise PermissionError("ledger access denied")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, operation, denied)
    out = env.start()
    assert out["mode"] == "claude" and "ledger access denied" in out["reason"]
    assert env.run(out["run_id"])["first_lines"] == [out["reason"]]


def _cli(env, *argv, cwd, session):
    return subprocess.Popen([sys.executable, "-m", "neon_mode", *argv], cwd=cwd, env=env.subprocess_env(session=session),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def test_block_is_shared_across_folders_and_concurrent_sessions(env):
    env.plan(["quota"])
    first = env.start()["run_id"]
    call(env, first)  # session S1 writes the block
    folders = [env.tmp / "elsewhere-a", env.tmp / "elsewhere-b"]
    for folder in folders:
        folder.mkdir()
    # two sessions in other folders start at the same time (the clock is NEON_MODE_NOW, no waiting)
    procs = [_cli(env, "start", "--skill", "demo", cwd=f, session=s) for f, s in zip(folders, ("S2", "S3"))]
    outs = [json.loads(p.communicate()[0]) for p in procs]
    assert [o["mode"] for o in outs] == ["claude", "claude"]
    for out, folder in zip(outs, folders):
        proc = _cli(env, "call", "--run", out["run_id"], "--step", "draft", cwd=folder, session="S2")
        proc.communicate()
        assert proc.returncode == 3
    assert len(env.agy_calls()) == 1  # only S1's call


def test_block_lookup_needs_only_read_access_and_still_takes_the_shared_lock(env, monkeypatch):
    import fcntl

    record = add_block(env.rt, "인증 실패", {})
    lock = block_dir(env.rt) / "block.lock"
    real_open, real_flock = os.open, fcntl.flock
    locks = []

    def read_only(path, flags, *args, **kwargs):
        if path == lock and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            raise PermissionError("read-only state folder")
        return real_open(path, flags, *args, **kwargs)

    def observe(fd, operation):
        real_flock(fd, operation)
        locks.append((os.fstat(fd).st_ino, operation))

    monkeypatch.setattr(os, "open", read_only)
    monkeypatch.setattr(fcntl, "flock", observe)
    assert store.block_state(env.rt)["record"] == record
    assert not store.block_state(env.rt, store.parse_iso(record["until"]))["blocked"]
    assert locks == [(lock.stat().st_ino, fcntl.LOCK_SH)] * 2


def test_missing_block_lock_is_created_but_a_directory_is_rejected(env):
    record = add_block(env.rt, "인증 실패", {})
    lock = block_dir(env.rt) / "block.lock"
    lock.unlink()
    assert block_records(env.rt) == [record]
    assert lock.is_file()
    lock.unlink()
    lock.mkdir()
    assert store.block_state(env.rt)["unreadable"]


def test_an_unreadable_block_lock_means_claude_with_the_reason_shown(env, monkeypatch):
    add_block(env.rt, "사용량 한도", {})
    env.clock.advance(days=1)
    lock = block_dir(env.rt) / "block.lock"
    real_open = os.open

    def denied(path, *args, **kwargs):
        if path == lock:
            raise PermissionError("lock access denied")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", denied)
    out = env.start()
    assert out["mode"] == "claude" and "Neon 차단 기록을 읽지 못함" in out["reason"]
    assert env.run(out["run_id"])["first_lines"] == [out["reason"]]


WRITER = """
import fcntl, os, sys
sys.path.insert(0, sys.argv[1])
lock_inode, signal_fd = os.stat(sys.argv[3]).st_ino, int(sys.argv[4])
real_flock = fcntl.flock

def flock(fd, op):  # tell the test this writer is at the exclusive lock of block.lock, then really take it
    if op & fcntl.LOCK_EX and os.fstat(fd).st_ino == lock_inode:
        os.write(signal_fd, b"w")
    return real_flock(fd, op)
fcntl.flock = flock
from neon_mode.runtime import Runtime, load_config
from neon_mode.store import add_block
add_block(Runtime(load_config()), sys.argv[2], {})
"""


def test_two_writers_appending_at_once_keep_both_records(env):
    """The block lock serialises the appends: the test holds it until both writers have reached their exclusive
    lock of block.lock (each says so on a pipe), sees that nothing was appended meanwhile, then lets both go."""
    import fcntl
    block_dir(env.rt).mkdir(parents=True, exist_ok=True)
    lock_path = block_dir(env.rt) / "block.lock"
    lock = os.open(lock_path, os.O_RDWR | os.O_CREAT)
    fcntl.flock(lock, fcntl.LOCK_EX)
    read_end, write_end = os.pipe()
    try:
        writers = [subprocess.Popen([sys.executable, "-c", WRITER, str(SCRIPTS), reason, str(lock_path),
                                     str(write_end)], env=env.subprocess_env(), pass_fds=(write_end,))
                   for reason in ("사용량 한도", "인증 실패")]
        os.close(write_end)
        seen = b""
        while len(seen) < 2:
            chunk = os.read(read_end, 2)
            assert chunk, "a writer ended without reaching the block lock"
            seen += chunk
        assert not (block_dir(env.rt) / "failures.jsonl").exists()  # nothing appended while the lock is held
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        os.close(lock)
        os.close(read_end)
    for w in writers:
        assert w.wait() == 0
    assert sorted(r["reason"] for r in block_records(env.rt)) == ["사용량 한도", "인증 실패"]
    assert Path(block_dir(env.rt) / "failures.jsonl").read_text().count("\n") == 2
