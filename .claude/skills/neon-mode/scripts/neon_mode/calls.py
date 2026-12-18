"""`neon call` and `neon wait`: one main-author step of a run, carried by agy (plan section 2).

A call holds the run's lock from start to end (the detached worker inherits it). Its attempts are of four kinds:
- first: no conversation yet in the run, a new one is opened;
- resume: `-r` the run's conversation;
- retry_after_first: a new conversation; an id the failed attempt opened is recorded as abandoned;
- retry_after_resume: agy's full record is read first; when the failed turn landed in the conversation a new one is
  opened and the owner answers and Root decisions saved in the run are put in again, else the same turn is resumed.
A retry after an AC-004 violation always opens a new conversation with those answers put in again.
A transient failure gets one retry, then the fallback; a lasting failure writes a block record and falls back at
once. The block store is read again right before every agy launch (first attempt, retry, a worker `wait` started
again), except in an owner-explicit run; a block found there means no launch and a fallback with the block's reason.
A fallback changes the run's effective mode to claude (recorded in the mode history).
A new call is refused while an earlier call of the run is unfinished (its command died): `neon wait` repairs that one
first. run.json is saved before call-state.json, and a call run.json has ended counts as ended (`wait` aligns the
call state), so a command that dies between the two writes loses nothing.
An error raised by the worker before the call's first attempt ends the call `failed`; once an attempt exists an error
is that attempt's transient failure (a lasting or violation outcome already read is kept), so the retry and fallback
rules above still hold. A call of a run that is no longer open never runs agy; `wait` reports it `failed` with the reason.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

from .agy_output import TRUNCATION_CHECKED_NONE, check_truncation, full_record
from .agy_model import CONFIRMED, check_agy_model

from . import REPO
from . import agyexec as ax
from . import snapshot
from .prompt import REPLAYED, Material, assemble
from .runtime import NeonError, Runtime, iso
from .steps import load_steps
from .store import (ABANDONED, ENDED_CALL, OPEN, add_block, block_state, call_dir, change_mode, kill_group, load_run,
                    open_lock, read_call_state, run_dir, save_call_fields, take_run_lock, try_lock, write_call_state)

FINAL = ("done", "fallback", "failed")
START_FAILURES = 2  # workers that end without making their attempt, before the call is failed


def repo_of(rt: Runtime) -> Path:
    return Path(os.path.expanduser(rt.config["repo_root"])) if rt.config.get("repo_root") else REPO


def _find(run: dict[str, Any], call_id: str) -> dict[str, Any]:
    for call in run["calls"]:
        if call["call_id"] == call_id:
            return call
    raise NeonError(f"run {run['run_id']} has no call {call_id}")


def _set_state(rt: Runtime, run: dict[str, Any], call: dict[str, Any], state: str, **more: Any) -> None:
    """Save the call's fields to run.json (the source of truth) first, then call-state.json."""
    call["state"] = state
    if state in FINAL:
        call["ended"] = iso(rt.now())
    save_call_fields(rt, run)
    current = read_call_state(rt, run["run_id"], call["call_id"]) or {"call_id": call["call_id"]}
    current.update(state=state, **more)
    if state in FINAL:
        current["ended"] = call["ended"]
    write_call_state(rt, run["run_id"], call["call_id"], current)


def _fallback(rt: Runtime, run: dict[str, Any], call: dict[str, Any], reason: str) -> dict[str, Any]:
    line = f"Neon 실패({reason}) → Claude 단독({call['step']}부터)"
    change_mode(rt, run, "claude", line, call["step"])
    run.setdefault("first_lines", []).append(line)
    call["fallback_reason"] = line
    _set_state(rt, run, call, "fallback", reason=line)
    return {"call_id": call["call_id"], "state": "fallback", "reason": line}


def _blocked_fallback(rt: Runtime, run: dict[str, Any], call: dict[str, Any], block: dict[str, Any]
                      ) -> dict[str, Any]:
    line = f"{block['reason']} → Claude 단독({call['step']}부터)"
    change_mode(rt, run, "claude", line, call["step"])
    run.setdefault("first_lines", []).append(line)
    call["fallback_reason"] = line
    _set_state(rt, run, call, "fallback", reason=line)
    return {"call_id": call["call_id"], "state": "fallback", "reason": line}


def _save_material(rt: Runtime, run: dict[str, Any], kind: str, origin: str) -> Material:
    if kind not in rt.config["material_kinds"]:
        raise NeonError(f"material kind {kind!r} is not one of {', '.join(rt.config['material_kinds'])} (AC-010)")
    if kind == "repo-path":
        return Material(kind, origin, "")
    source = Path(origin)
    if not source.is_file():
        raise NeonError(f"material {kind}:{origin} is not a file")
    try:
        source.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:  # refused before the call is recorded, else it would be stuck unfinished
        raise NeonError(f"material {kind}:{origin} is not UTF-8 text ({exc.reason} at byte {exc.start})") from exc
    folder = run_dir(rt, run["run_id"]) / "inputs"
    folder.mkdir(parents=True, exist_ok=True)
    saved = folder / f"{len(list(folder.iterdir())) + 1:03d}-{kind}-{source.name}"
    shutil.copyfile(source, saved)
    return Material(kind, origin, str(saved))


def start_call(rt: Runtime, run_id: str, step: str, actor: str | None, materials: list[str], detach: bool,
               verify_snapshot: bool) -> dict[str, Any]:
    fd = take_run_lock(rt, run_id)
    try:
        run = load_run(rt, run_id)
        if run["status"] != OPEN:
            raise NeonError(f"run {run_id} is {run['status']}", 3)
        if run["effective_mode"] != "neon":
            raise NeonError(f"run {run_id} is in Claude mode ({run['mode_history'][-1]['reason'] if run['mode_history'] else run['mode']['reason']}): no agy call", 3)
        for earlier in run["calls"]:
            if earlier["state"] not in ENDED_CALL:  # we hold the run lock, so its command is gone
                raise NeonError(f"call {earlier['call_id']} of run {run_id} is {earlier['state']}, not finished (its "
                                f"command ended first): run `neon wait --run {run_id} --call {earlier['call_id']}` to "
                                "repair it before a new call", 4)
        section = load_steps(rt.config, run["skill"], repo_of(rt)).main_author(step)
        saved = []
        for item in materials:
            kind, sep, origin = item.partition(":")
            if not sep or not origin:
                raise NeonError(f"--material {item!r}: expected KIND:PATH")
            saved.append(_save_material(rt, run, kind, origin))
        call = {"call_id": f"c{len(run['calls']) + 1:02d}", "step": step, "section": section.id,
                "actor": actor or "root", "detach": detach, "verify_snapshot": verify_snapshot,
                "materials": [m.__dict__ for m in saved], "state": "running", "started": iso(rt.now()),
                "attempts": []}
        run["calls"].append(call)
        if run["mode"]["kind"] != "owner":
            block = block_state(rt)
            if block["blocked"]:
                return _blocked_fallback(rt, run, call, block)
        if detach:
            call["spawned_at"] = 0  # attempts made when the worker started (a worker that makes none failed to start)
        save_call_fields(rt, run)
        # written before any worker starts: from then on only the worker writes this file (its pid, agy's pgid)
        write_call_state(rt, run_id, call["call_id"], {"call_id": call["call_id"], "state": "running",
                                                         "cli_pid": os.getpid(), "started": call["started"]})
        if detach:
            pid = rt.spawn(run_id, call["call_id"], fd)
            return {"call_id": call["call_id"], "state": "running", "cli_pid": pid}
        return execute_call(rt, run_id, call["call_id"])
    finally:
        os.close(fd)


# --- one call, all its attempts (the lock is held by the caller) ---------------------------------------------------

class _Interrupt:
    """What the SIGTERM handler needs while an attempt runs."""
    proc: subprocess.Popen | None = None
    record: Any = None


def _on_sigterm(signum: int, frame: Any) -> None:
    # Reaped only after SIGKILL reached the group (so the wait ends at once); without the reap the killed agy is
    # still visible as an unreaped process after the CLI exits (seen 2 in 30 runs of the SIGTERM test).
    if _Interrupt.proc is not None and kill_group(_Interrupt.proc.pid):
        _Interrupt.proc.wait()
    if _Interrupt.record is not None:
        _Interrupt.record()
    os._exit(128 + signal.SIGTERM)


def _users_in_record(home: Path, conversation: str | None) -> int | None:
    text, _ = full_record(home, conversation)
    if text is None:
        return None
    count = 0
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("type") == "USER_INPUT":
            count += 1
    return count


def _next_kind(run: dict[str, Any], call: dict[str, Any], home: Path) -> tuple[str, bool]:
    """(attempt kind, open a new conversation)."""
    if not call["attempts"]:
        return ("resume", False) if run["conversation"]["id"] else ("first", True)
    last = call["attempts"][-1]
    if last["outcome"] == ax.VIOLATION:
        return "retry_after_violation", True
    if last["conversation_in"] is None:
        return "retry_after_first", True
    users = _users_in_record(home, run["conversation"]["id"])
    landed = users is None or users > len(run["conversation"]["prompts"])
    return "retry_after_resume", landed


def _abandon(rt: Runtime, run: dict[str, Any], conversation: str, why: str) -> None:
    """Record a conversation this run will not use again (AC-003: never reused, its id kept)."""
    known = next((c for c in run["conversations"] if c["id"] == conversation), None)
    if known is None:
        run["conversations"].append({"id": conversation, "at": iso(rt.now()), "current": False, "abandoned": why})
    else:
        known.update(current=False, abandoned=why)


def _copy_transcript(rt: Runtime, run: dict[str, Any], conversation: str | None) -> str | None:
    text, _ = full_record(Path(run["home"]), conversation)
    if text is None:
        return None
    target = run_dir(rt, run["run_id"]) / "transcripts" / f"{conversation}.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", errors="surrogateescape")
    return text


def _post_checks(rt: Runtime, run: dict[str, Any], prompt: str, outcome: dict[str, Any], stdout: str,
                 record: str | None, resumed: str | None) -> dict[str, Any]:
    """Model (check_agy_model must say CONFIRMED), truncation (check_truncation over every message sent in the
    conversation, rebuilt from the saved prompt files in order) and conversation continuity."""
    conversation = outcome["conversation_id"]
    model = rt.config["model"]
    check = check_agy_model(stdout, record, model, model.rsplit("-", 1)[-1])
    outcome["model_check"] = check.__dict__
    sent = [] if resumed is None else [Path(p).read_text(encoding="utf-8")
                                       for p in run["conversation"]["prompts"]]
    truncation = check_truncation(Path(run["home"]), conversation, [*sent, prompt],
                                  int(rt.config["truncation_bytes"]))
    outcome["truncation"] = {k: truncation[k] for k in ("state", "truncated_bytes", "detail")}
    if resumed is not None and conversation != resumed:
        outcome.update(kind=ax.TRANSIENT, reason=f"대화 id가 바뀜({resumed} → {conversation})")
    elif check.state != CONFIRMED:
        outcome.update(kind=ax.TRANSIENT, reason=f"모델 확인 실패({check.state}: {check.detail})")
    elif truncation["state"] != TRUNCATION_CHECKED_NONE:
        outcome.update(kind=ax.TRANSIENT, reason=f"잘림 확인 실패({truncation['state']})")
    return outcome


def run_worker(rt: Runtime, run_id: str, call_id: str) -> dict[str, Any]:
    """The detached worker (`neon _worker`): carries the call; an error it did not handle ends the call (`failed`
    before any attempt, else a fallback), so `wait` never finds a dead worker's call still running."""
    state = read_call_state(rt, run_id, call_id) or {"call_id": call_id}
    state["cli_pid"] = os.getpid()
    write_call_state(rt, run_id, call_id, state)
    try:
        return execute_call(rt, run_id, call_id)
    except Exception as exc:  # noqa: BLE001 - recorded as the call's failure reason
        return _worker_failed(rt, run_id, call_id, f"worker error: {type(exc).__name__}: {exc}")


def _worker_failed(rt: Runtime, run_id: str, call_id: str, reason: str) -> dict[str, Any]:
    run = load_run(rt, run_id)
    call = _find(run, call_id)
    if call["state"] in ENDED_CALL:
        return {"call_id": call_id, "state": call["state"], "reason": call.get("failed_reason", "")}
    if call["attempts"]:  # an attempt was made: the error is a transient failure, so the call falls back
        if call["attempts"][-1]["outcome"] is None:
            kill_group((read_call_state(rt, run_id, call_id) or {}).get("agy_pgid"))
            call["attempts"][-1].update(outcome=ax.TRANSIENT, reason=reason, ended=iso(rt.now()))
        return _fallback(rt, run, call, reason)
    call["failed_reason"] = reason
    _set_state(rt, run, call, "failed", reason=reason)
    return {"call_id": call_id, "state": "failed", "reason": reason}


def execute_call(rt: Runtime, run_id: str, call_id: str) -> dict[str, Any]:
    run = load_run(rt, run_id)
    if run["status"] != OPEN:
        raise NeonError(f"run {run_id} is {run['status']}: its calls run no agy", 3)
    call = _find(run, call_id)
    home = Path(run["home"])
    folder = call_dir(rt, run_id, call_id)
    folder.mkdir(parents=True, exist_ok=True)
    steps = load_steps(rt.config, run["skill"], repo_of(rt))
    section = steps.main_author(call["step"])
    materials = [Material(**m) for m in call["materials"]]
    main = threading.current_thread() is threading.main_thread()
    previous = signal.signal(signal.SIGTERM, _on_sigterm) if main else None
    workdir: Path | None = None
    try:
        while True:
            if call["attempts"]:
                last = call["attempts"][-1]
                if last["outcome"] == ax.LASTING:
                    return _fallback(rt, run, call, last["reason"])
                if len(call["attempts"]) >= 2:
                    return _fallback(rt, run, call, last["reason"])
            # The slow preparation comes before the block check, so no block recorded meanwhile is missed. A snapshot
            # error is raised inside the attempt below (that attempt's failure: retry, then fallback).
            workdir = Path(tempfile.mkdtemp(prefix="neon-work-"))
            before, before_error = None, None
            if call["verify_snapshot"]:
                try:
                    before = snapshot.take(rt.config, repo_of(rt), workdir)
                except Exception as exc:  # noqa: BLE001 - raised again once the attempt is recorded
                    before_error = exc
            if run["mode"]["kind"] != "owner":  # the last gate before every agy launch: first, retry, respawned worker
                block = block_state(rt)
                if block["blocked"]:
                    return _blocked_fallback(rt, run, call, block)
            kind, new = _next_kind(run, call, home)
            if new:
                if run["conversation"]["id"]:
                    _abandon(rt, run, run["conversation"]["id"], f"{kind} ({call_id})")
                run["conversation"] = {"id": None, "prompts": [], "refs_sent": []}
            resumed = run["conversation"]["id"]
            replay = [Material(**m) for m in run["inputs"]] if resumed is None and run["inputs"] else []
            prompt, refs = assemble(steps, section, materials, repo_of(rt), resumed is None,
                                    set(run["conversation"]["refs_sent"]), replay)
            n = len(call["attempts"]) + 1
            prompt_file = folder / f"a{n}.prompt.txt"
            prompt_file.write_text(prompt, encoding="utf-8")
            size = len(prompt.encode("utf-8"))
            if size > int(rt.config["first_message_max_bytes"]):
                call["failed_reason"] = f"prompt {size} bytes over first_message_max_bytes"
                _set_state(rt, run, call, "failed", reason=f"프롬프트 {size}바이트가 상한을 넘음: 나누거나 파일로 넘긴다")
                return {"call_id": call_id, "state": "failed", "reason": call["failed_reason"]}
            argv = ax.build_argv(rt.config, prompt, resumed)
            problems = ax.check_argv(argv, rt.config, {resumed} if resumed else set())
            (folder / f"a{n}.argv.json").write_text(json.dumps([*argv[:-1], f"<{prompt_file.name}>"]) + "\n")
            if problems:
                call["failed_reason"] = "; ".join(problems)
                _set_state(rt, run, call, "failed", reason=call["failed_reason"])
                return {"call_id": call_id, "state": "failed", "reason": call["failed_reason"]}
            attempt = {"n": n, "kind": kind, "conversation_in": resumed, "prompt_file": str(prompt_file),
                       "prompt_bytes": size, "started": iso(rt.now()), "outcome": None, "actor": call["actor"]}
            call["attempts"].append(attempt)
            save_call_fields(rt, run)
            outcome = None
            try:
                if before_error is not None:
                    raise before_error

                def started(proc: subprocess.Popen) -> None:
                    _Interrupt.proc = proc
                    state = read_call_state(rt, run_id, call_id) or {"call_id": call_id}
                    state.update(state="running", attempt=n, cli_pid=os.getpid(), agy_pid=proc.pid,
                                 agy_pgid=proc.pid)
                    write_call_state(rt, run_id, call_id, state)

                def interrupted() -> None:
                    attempt.update(outcome=ax.TRANSIENT, reason="interrupted", ended=iso(rt.now()))
                    _set_state(rt, run, call, "interrupted")
                _Interrupt.record = interrupted
                try:
                    result = ax.run_agy(rt, argv, home, workdir, folder / f"a{n}", started)
                finally:
                    _Interrupt.proc = _Interrupt.record = None
                outcome = ax.classify(rt.config, result)
                attempt.update(returncode=result.returncode, timed_out=result.timed_out,
                               stdout_file=str(folder / f"a{n}.stdout"), stderr_file=str(folder / f"a{n}.stderr"))
                if before is not None:
                    after = snapshot.take(rt.config, repo_of(rt), workdir)
                    attempt["snapshot"] = snapshot.attribute(rt.config, repo_of(rt), workdir, before, after,
                                                             snapshot.am_rows(rt.config, outcome["conversation_id"]))
                record = _copy_transcript(rt, run, outcome["conversation_id"])
                if outcome["kind"] == ax.OK:
                    outcome = _post_checks(rt, run, prompt, outcome, result.stdout, record, resumed)
            except Exception as exc:  # noqa: BLE001 - an error after the attempt began is that attempt's failure
                outcome = _broken_outcome(outcome, f"{type(exc).__name__}: {exc}")
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
            conversation = outcome["conversation_id"]
            attempt.update(outcome=outcome["kind"], reason=outcome.get("attempt_reason", outcome["reason"]),
                           ended=iso(rt.now()),
                           conversation_id=conversation, tool_names=outcome.get("tool_names"),
                           denied_actions=outcome.get("denied_actions"), done_tools=outcome.get("done_tools"),
                           permission_mode=outcome.get("permission_mode"),
                           allowed_reads=len(outcome.get("allowed_reads") or ()), usage=outcome.get("usage"),
                           model_check=outcome.get("model_check"), truncation=outcome.get("truncation"))
            if outcome["kind"] == ax.OK:
                if resumed is None:
                    run["conversations"].append({"id": conversation, "at": iso(rt.now()), "current": True,
                                                 "opened_by": call["actor"], "call_id": call_id})
                run["conversation"]["id"] = conversation
                run["conversation"]["prompts"].append(str(prompt_file))
                run["conversation"]["refs_sent"] += refs
                run["inputs"] += [m.__dict__ for m in materials if m.kind in REPLAYED]
                response_file = folder / "response.txt"
                response_file.write_text(outcome["response"], encoding="utf-8")
                call["result"] = {"conversation_id": conversation, "turn": len(run["conversation"]["prompts"]),
                                  "response_file": str(response_file), "end": outcome["end"]}
                _set_state(rt, run, call, "done")
                return {"call_id": call_id, "state": "done", **call["result"], "attempts": n}
            if conversation and conversation != resumed:
                _abandon(rt, run, conversation, f"failed attempt {n} ({attempt['reason']})")
            if outcome["kind"] == ax.LASTING:
                try:
                    record_line = add_block(rt, outcome["reason"], {"run_id": run_id, "call_id": call_id,
                                                                    "skill": run["skill"], "session_id": run["session_id"]})
                    line = f"Neon 차단({outcome['reason']}, 풀리는 때 {record_line['until']})"
                except Exception as exc:  # noqa: BLE001 - the call still falls back below, with this reason shown
                    attempt["reason"] = f"{attempt['reason']}; 차단 기록을 쓰지 못함({type(exc).__name__}: {exc})"
                    line = f"Neon 차단 기록을 쓰지 못함({attempt['reason']})"
                run.setdefault("first_lines", []).append(line)
            save_call_fields(rt, run)
    finally:
        if workdir is not None:  # a return or an error before the attempt (blocked, refused prompt)
            shutil.rmtree(workdir, ignore_errors=True)
        if main:
            signal.signal(signal.SIGTERM, previous)


def _broken_outcome(outcome: dict[str, Any] | None, error: str) -> dict[str, Any]:
    """The outcome of an attempt whose processing raised: a lasting failure or a violation already read stays so,
    anything else (a successful-looking reply too) is a transient failure. `reason` stays the kept failure's own
    (a block record carries it); `attempt_reason` adds the error."""
    kept = outcome is not None and outcome["kind"] in (ax.LASTING, ax.VIOLATION)
    base = dict(outcome or {"conversation_id": None})
    base["kind"] = outcome["kind"] if kept else ax.TRANSIENT
    base["reason"] = outcome["reason"] if kept else f"처리 오류({error})"
    base["attempt_reason"] = f"{base['reason']}; 처리 오류({error})" if kept else base["reason"]
    return base


# --- wait ----------------------------------------------------------------------------------------------------------

def _record_state(rt: Runtime, run_id: str, call_id: str, state: dict[str, Any], fd: int | None
                  ) -> dict[str, Any]:
    """The call's state, taken from run.json when it has ended the call there while call-state.json lags (the
    command died between the two writes); call-state.json is then aligned under the run lock (held as `fd`, or
    taken here when it is free)."""
    if state["state"] in ENDED_CALL:
        return state
    call = _find(load_run(rt, run_id), call_id)
    if call["state"] not in ENDED_CALL:
        return state
    state = {**state, "state": call["state"], "ended": call.get("ended"),
             "reason": call.get("fallback_reason") or call.get("failed_reason") or ""}
    lock = fd if fd is not None else open_lock(run_dir(rt, run_id) / "run.lock")
    try:
        if fd is not None or try_lock(lock):
            write_call_state(rt, run_id, call_id, state)
    finally:
        if fd is None:
            os.close(lock)
    return state


def _ended(rt: Runtime, run_id: str, call_id: str, state: dict[str, Any]) -> dict[str, Any]:
    """The output for a call in an ended state; a call ended with its abandoned run is reported `failed`."""
    if state["state"] == ABANDONED:
        return {"call_id": call_id, "state": "failed",
                "reason": state.get("reason") or f"run {run_id} was abandoned"}
    call = _find(load_run(rt, run_id), call_id)
    return {"call_id": call_id, "state": state["state"], "reason": state.get("reason", ""), **call.get("result", {})}


def wait_call(rt: Runtime, run_id: str, call_id: str, max_seconds: float) -> dict[str, Any]:
    """done | running | failed | fallback. A call whose CLI is gone (its run lock is free while the call is not
    final) is reconciled: its agy group is killed, the attempt is recorded as a transient failure, and the call goes
    on (a retry in a new detached worker) or falls back. The deadline is checked after every repair too."""
    limit = min(float(max_seconds), float(rt.config["wait_max_seconds"]))
    deadline = rt.now().timestamp() + limit
    while True:
        state = read_call_state(rt, run_id, call_id)
        if state is None:
            raise NeonError(f"no call {call_id} in run {run_id}")
        state = _record_state(rt, run_id, call_id, state, None)
        if state["state"] in ENDED_CALL:
            return _ended(rt, run_id, call_id, state)
        repaired = False
        fd = open_lock(run_dir(rt, run_id) / "run.lock")
        try:
            if try_lock(fd):
                out = _reconcile(rt, run_id, call_id, state, fd)
                if out is not None:
                    return out
                repaired = True
        finally:
            os.close(fd)
        remaining = deadline - rt.now().timestamp()
        if remaining <= 0:
            return {"call_id": call_id, "state": "running"}
        if not repaired:
            rt.sleep(min(float(rt.config["wait_poll_seconds"]), remaining))


def _reconcile(rt: Runtime, run_id: str, call_id: str, state: dict[str, Any], fd: int) -> dict[str, Any] | None:
    """Repair a call whose command is gone (the caller holds the run lock). Returns the output when the call ends
    here, None when a new worker carries it on."""
    state = _record_state(rt, run_id, call_id, read_call_state(rt, run_id, call_id) or state, fd)
    if state["state"] in ENDED_CALL:  # the worker ended between the read and the lock
        return _ended(rt, run_id, call_id, state)
    run = load_run(rt, run_id)
    call = _find(run, call_id)
    if run["status"] != OPEN:  # never run agy for a closed run
        return {"call_id": call_id, "state": "failed",
                "reason": f"run {run_id} is {run['status']}: the call ended with it, no agy call"}
    kill_group(state.get("agy_pgid"))
    if call["attempts"] and call["attempts"][-1]["outcome"] is None:
        call["attempts"][-1].update(outcome=ax.TRANSIENT, reason="CLI가 끝나 있음(호출 중 죽음)", ended=iso(rt.now()))
    last = call["attempts"][-1] if call["attempts"] else None
    if last and (last["outcome"] == ax.LASTING or len(call["attempts"]) >= 2):
        return _fallback(rt, run, call, last["reason"])
    if len(call["attempts"]) == call.get("spawned_at", 0):  # its worker (or command) ended before making an attempt
        call["start_failures"] = call.get("start_failures", 0) + 1
        if call["start_failures"] >= START_FAILURES:
            reason = f"호출 시작 실패: worker가 시도 전에 {call['start_failures']}번 끝남"
            call["failed_reason"] = reason
            _set_state(rt, run, call, "failed", reason=reason)
            return {"call_id": call_id, "state": "failed", "reason": reason}
    call["spawned_at"] = len(call["attempts"])
    _set_state(rt, run, call, "running")
    rt.spawn(run_id, call_id, fd)
    return None
