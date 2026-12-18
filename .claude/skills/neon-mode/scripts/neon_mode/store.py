"""The run records and the block store, both under the machine-wide state folder.

- `runs/<run id>/run.json`: the one source of truth of a run (mode, its basis, the effective mode and its history,
  the conversation, the HOME, the prompts sent, every call and attempt, the notes). Written whole and atomically.
- `runs/<run id>/run.lock`: held (fcntl.flock) for the whole of a call, so two calls of one run never overlap.
- `runs/<run id>/record.lock`: held only around one load-change-save of run.json, so a `note` or `finish` made while
  a call runs is never lost. A call saves only the fields it owns (`CALL_FIELDS`) over the record on disk.
- `block/failures.jsonl`: one line appended per lasting failure, under `block/block.lock`. "Blocked" is decided from
  all the lines; a store that cannot be read whole means Claude mode with a visible reason (AC-006).
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import signal
import stat
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from .runtime import NeonError, Runtime, end_of_kst_day, iso, parse_iso

OPEN, FINISHED, ABANDONED = "open", "finished", "abandoned"
# The fields of run.json a call changes (one call at a time, under the run lock); `note`, `finish` and the sweep
# change the others.
CALL_FIELDS = ("calls", "conversation", "conversations", "inputs", "effective_mode", "mode_history", "first_lines")


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=1)
        out.write("\n")
    os.replace(tmp, path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# --- runs ---------------------------------------------------------------------------------------------------------

def runs_dir(rt: Runtime) -> Path:
    return rt.state_dir / "runs"


def run_dir(rt: Runtime, run_id: str) -> Path:
    if not run_id or "/" in run_id or run_id in (".", ".."):
        raise NeonError(f"bad run id: {run_id!r}")
    return runs_dir(rt) / run_id


def new_run_id(rt: Runtime) -> str:
    return f"{rt.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}"


def load_run(rt: Runtime, run_id: str) -> dict[str, Any]:
    path = run_dir(rt, run_id) / "run.json"
    if not path.is_file():
        raise NeonError(f"no run record {run_id} under {runs_dir(rt)}")
    return read_json(path)


def save_run(rt: Runtime, run: dict[str, Any]) -> None:
    run["updated"] = iso(rt.now())
    write_json(run_dir(rt, run["run_id"]) / "run.json", run)


@contextlib.contextmanager
def record_lock(rt: Runtime, run_id: str) -> Iterator[None]:
    """The short lock around one load-change-save of a run's run.json (never held while agy runs)."""
    if not (run_dir(rt, run_id) / "run.json").is_file():
        raise NeonError(f"no run record {run_id} under {runs_dir(rt)}")
    fd = open_lock(run_dir(rt, run_id) / "record.lock")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def save_call_fields(rt: Runtime, run: dict[str, Any]) -> None:
    """Save a call's view of the run: only `CALL_FIELDS` are written over the record on disk."""
    with record_lock(rt, run["run_id"]):
        disk = load_run(rt, run["run_id"])
        disk.update({key: run[key] for key in CALL_FIELDS})
        save_run(rt, disk)
    run["updated"] = disk["updated"]


def all_runs(rt: Runtime) -> list[dict[str, Any]]:
    out = []
    root = runs_dir(rt)
    for path in sorted(root.glob("*/run.json")) if root.is_dir() else []:
        with contextlib.suppress(OSError, ValueError):
            record = read_json(path)
            if isinstance(record, dict):
                out.append(record)
    return out


def open_lock(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    return os.open(path, os.O_RDWR | os.O_CREAT, 0o600)


def try_lock(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def run_lock_path(rt: Runtime, run_id: str) -> Path:
    return run_dir(rt, run_id) / "run.lock"


def take_run_lock(rt: Runtime, run_id: str) -> int:
    """The run's lock, taken without waiting; NeonError when another call of the run holds it."""
    fd = open_lock(run_lock_path(rt, run_id))
    if not try_lock(fd):
        os.close(fd)
        raise NeonError(f"run {run_id} is busy: another call of this run is running (one call at a time)", 4)
    return fd


def change_mode(rt: Runtime, run: dict[str, Any], mode: str, reason: str, step: str | None) -> None:
    """Record a change of the run's effective mode (a fallback or a block during the run)."""
    run["mode_history"].append({"at": iso(rt.now()), "from": run["effective_mode"], "to": mode, "reason": reason,
                                "step": step})
    run["effective_mode"] = mode


def remove_home(run: dict[str, Any]) -> None:
    """Remove the run's throwaway HOME (its sign-in link is unlinked, never followed)."""
    home = run.get("home")
    if home and Path(home).exists():
        shutil.rmtree(home, ignore_errors=True)
    run["home_removed"] = True


ENDED_CALL = ("done", "fallback", "failed", ABANDONED)


def _abandon_run(rt: Runtime, run: dict[str, Any]) -> list[dict[str, Any]]:
    """Mark the run and its unfinished calls abandoned; returns the call states to write once run.json is saved."""
    now = iso(rt.now())
    states = []
    for call in run.get("calls", []):
        if call.get("state") in ENDED_CALL:
            continue
        state = read_call_state(rt, run["run_id"], call["call_id"]) or {"call_id": call["call_id"]}
        kill_group(state.get("agy_pgid"))
        for attempt in call.get("attempts", []):
            if attempt.get("outcome") is None:
                attempt.update(outcome="transient", reason="실행이 정리됨(abandoned)", ended=now)
        call.update(state=ABANDONED, ended=now)
        state.update(state=ABANDONED, ended=now, reason=f"run {run['run_id']} was abandoned (stale, swept)")
        states.append(state)
    run["status"] = ABANDONED
    run["ended"] = now
    remove_home(run)
    return states


def sweep_stale(rt: Runtime) -> list[str]:
    """Mark abandoned every open run that holds no lock and has not changed for `stale_run_seconds`, kill a call it
    left unfinished and mark that call abandoned (a final state), and remove its HOME. Returns the swept run ids."""
    swept = []
    limit = timedelta(seconds=float(rt.config["stale_run_seconds"]))

    def stale(record: dict[str, Any]) -> bool:
        return record.get("status") == OPEN and rt.now() - parse_iso(record["updated"]) >= limit
    for run in all_runs(rt):
        if not stale(run):
            continue
        fd = open_lock(run_lock_path(rt, run["run_id"]))
        try:
            if not try_lock(fd):
                continue
            with record_lock(rt, run["run_id"]):
                fresh = load_run(rt, run["run_id"])
                if not stale(fresh):  # a call or a note changed it after the first read
                    continue
                states = _abandon_run(rt, fresh)
                save_run(rt, fresh)
            for state in states:  # run.json first, as everywhere: it is the source of truth
                write_call_state(rt, run["run_id"], state["call_id"], state)
            swept.append(run["run_id"])
        finally:
            os.close(fd)
    return swept


# --- call state ----------------------------------------------------------------------------------------------------

def call_dir(rt: Runtime, run_id: str, call_id: str) -> Path:
    return run_dir(rt, run_id) / "calls" / call_id


def read_call_state(rt: Runtime, run_id: str, call_id: str) -> dict[str, Any] | None:
    path = call_dir(rt, run_id, call_id) / "call-state.json"
    try:
        return read_json(path)
    except (OSError, ValueError):
        return None


def write_call_state(rt: Runtime, run_id: str, call_id: str, state: dict[str, Any]) -> None:
    write_json(call_dir(rt, run_id, call_id) / "call-state.json", state)


def kill_group(pgid: Any) -> bool:
    """SIGKILL a process group; True when it was alive."""
    if not isinstance(pgid, int) or pgid <= 1:
        return False
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return False
    return True


# --- block store ---------------------------------------------------------------------------------------------------

def block_dir(rt: Runtime) -> Path:
    return rt.state_dir / "block"


def _open_block_lock(path: Path, shared: bool) -> int:
    if shared:
        try:
            # A read-only host can still take LOCK_SH. Do not wait for a writer if the path is a FIFO.
            return os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except FileNotFoundError:
            pass  # A store without its lock still needs the usual creation path.
    return open_lock(path)


@contextlib.contextmanager
def _block_lock(rt: Runtime, shared: bool) -> Iterator[None]:
    """NeonError(code 5) when block.lock cannot be opened or locked (AC-006: Claude mode with the reason shown)."""
    path = block_dir(rt) / "block.lock"
    try:
        fd = _open_block_lock(path, shared)
    except OSError as exc:
        raise NeonError(f"the block lock {path} cannot be opened: {exc}", 5) from exc
    try:
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise NeonError(f"the block lock {path} is not a regular file", 5)
            fcntl.flock(fd, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        except OSError as exc:
            raise NeonError(f"the block lock {path} cannot be locked: {exc}", 5) from exc
        yield
    finally:
        os.close(fd)


def store_fingerprint(rt: Runtime) -> str | None:
    """sha256 of the block store's bytes, None when they cannot be read (kept with an unreadable-store basis, so
    the audit can tell a store that reads fine now with the same bytes)."""
    try:
        return hashlib.sha256((block_dir(rt) / "failures.jsonl").read_bytes()).hexdigest()
    except OSError:
        return None


BLOCK_FIELDS = ("at", "until", "reason")


def block_records(rt: Runtime) -> list[dict[str, Any]]:
    """Every block record; NeonError(code 5) naming the first bad line when the store cannot be read whole."""
    path = block_dir(rt) / "failures.jsonl"
    try:
        path.stat()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise NeonError(f"the block store {path} cannot be inspected: {exc}", 5) from exc
    with _block_lock(rt, shared=True):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise NeonError(f"the block store {path} cannot be read: {exc}", 5) from exc
    records = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            parse_iso(record["at"]), parse_iso(record["until"])
            if not all(isinstance(record.get(k), str) for k in BLOCK_FIELDS):
                raise ValueError("a field is not text")
        except (ValueError, KeyError, TypeError) as exc:
            raise NeonError(f"the block store {path} line {number} is unreadable ({exc})", 5) from exc
        records.append(record)
    return records


def block_state(rt: Runtime, at: datetime | None = None) -> dict[str, Any]:
    """{"blocked": bool, "reason": text shown to the owner, "record": the active record or None,
    "unreadable": bool}. An unreadable store counts as blocked (Claude mode, reason line visible)."""
    try:
        records = block_records(rt)
        at = at or rt.now()  # after the read: a record another session wrote meanwhile is not in the future
    except NeonError as exc:
        return {"blocked": True, "unreadable": True, "record": None, "fingerprint": store_fingerprint(rt),
                "reason": f"Neon 차단 기록을 읽지 못함 → Claude ({exc})"}
    active = [r for r in records if parse_iso(r["at"]) <= at < parse_iso(r["until"])]
    if not active:
        return {"blocked": False, "unreadable": False, "record": None, "reason": ""}
    last = max(active, key=lambda r: parse_iso(r["until"]))
    left = _quota_left_now(rt, active)
    if left is not None:
        return {"blocked": False, "unreadable": False, "record": None, "rechecked": last,
                "reason": f"Neon 차단 기록({last['reason']})이 있으나 agy 사용량이 {left:.0%} 남아 무시함"}
    return {"blocked": True, "unreadable": False, "record": last,
            "reason": f"Neon 차단({last['reason']}, 풀리는 때 {last['until']})"}


def _quota_left_now(rt: Runtime, active: list[dict[str, Any]]) -> float | None:
    """The quota fraction agy reports now, when that makes every active block stale; else None (the block stands).

    Only blocks whose reason is in `block_recheck.reasons` (the usage limit) can be stale this way: the record does
    not say which account hit the limit, so a new sign-in or a reset window is seen only by asking agy. A block for
    any other reason, a switched-off recheck, an unknown answer or too little quota left all keep the block."""
    settings = rt.config.get("block_recheck") or {}
    if rt.quota_left is None or not settings.get("enabled"):
        return None
    if any(r["reason"] not in settings["reasons"] for r in active):
        return None
    left = rt.quota_left()
    if left is None or left < float(settings["min_remaining_fraction"]):
        return None
    return left


def add_block(rt: Runtime, reason: str, detail: dict[str, Any]) -> dict[str, Any]:
    """Append one lasting-failure record; it blocks until now + block_seconds, never past the end of the KST day."""
    at = rt.now()
    until = min(at + timedelta(seconds=float(rt.config["block_seconds"])), end_of_kst_day(at))
    record = {"at": iso(at), "until": iso(until), "reason": reason, **detail}
    block_dir(rt).mkdir(parents=True, exist_ok=True)
    with _block_lock(rt, shared=False):
        with open(block_dir(rt) / "failures.jsonl", "a", encoding="utf-8") as out:
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
            out.flush()
            os.fsync(out.fileno())
    return record
