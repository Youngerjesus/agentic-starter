"""`neon start`, `handoff`, `note`, `finish` and `session-summary` (plan section 2)."""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path
from typing import Any

from .agy_home import make_plain_home

from .completion import COVERING_STATES, NOT_REACHED_MARK, check_output, check_steps, inner_runs, read_text
from .runtime import NeonError, Runtime, expand, iso, parse_iso
from .store import (ENDED_CALL, FINISHED, OPEN, all_runs, block_state, load_run, new_run_id, record_lock,
                    remove_home, run_dir, save_run, sweep_stale)

NOT_YET = "아직 없음"
BLOCK_KINDS = ("block", "block-unreadable")  # an inner run started in Claude mode by a block could make no agy call


def decide_mode(rt: Runtime, owner: str | None, parent: dict[str, Any] | None) -> dict[str, Any]:
    """Owner's explicit word > block > (inner run: the outer run's effective mode) > the configured default.
    An inner run inherits the outer run's effective mode, but the block is looked at first."""
    if owner:
        return {"mode": owner, "kind": "owner", "reason": f"소유자 지정({owner})"}
    block = block_state(rt)
    if block["blocked"]:
        if block["unreadable"]:
            return {"mode": "claude", "kind": "block-unreadable", "reason": block["reason"],
                    "block_record": None, "store_fingerprint": block["fingerprint"]}
        return {"mode": "claude", "kind": "block", "reason": block["reason"], "block_record": block["record"]}
    if parent is not None:
        return {"mode": parent["effective_mode"], "kind": "inherited",
                "reason": f"바깥 실행 {parent['run_id']}에서 물려받음({parent['effective_mode']})"}
    default = rt.config["default_mode"]
    if default not in ("neon", "claude"):
        raise NeonError(f"default_mode must be neon or claude, not {default!r}")
    return {"mode": default, "kind": "default", "reason": f"설정 기본값({default})"}


def start(rt: Runtime, skill: str, owner: str | None, owner_quote: str | None, owner_turn: int | None,
          parent_id: str | None) -> dict[str, Any]:
    if owner and not owner_quote:
        raise NeonError("--owner needs --owner-quote (the owner's words) so the basis can be checked (AC-009)")
    swept = sweep_stale(rt)
    parent = load_run(rt, parent_id) if parent_id else None
    mode = decide_mode(rt, owner, parent)
    if owner:
        mode.update(owner_quote=owner_quote, owner_turn=owner_turn)
    run_id = new_run_id(rt)
    folder = run_dir(rt, run_id)
    folder.mkdir(parents=True)
    home = ""
    if mode["mode"] == "neon":
        login = rt.config.get("login_home")
        home = str(make_plain_home(folder, str(expand(login)) if login else None))
    now = iso(rt.now())
    run = {"run_id": run_id, "skill": skill, "session_id": rt.session_id, "parent": parent_id, "status": OPEN,
           "created": now, "updated": now, "ended": None, "mode": mode, "effective_mode": mode["mode"],
           "mode_history": [], "config_default_mode": rt.config["default_mode"], "model": rt.config["model"],
           "home": home, "conversation": {"id": None, "prompts": [], "refs_sent": []}, "conversations": [],
           "inputs": [], "calls": [], "helpers": [], "reviews": [], "sendbacks": 0, "disagreements": 0,
           "shown_questions": [], "defect_cases": [], "first_lines": []}
    if mode["kind"].startswith("block"):
        run["first_lines"].append(mode["reason"])
    save_run(rt, run)
    return {"run_id": run_id, "mode": mode["mode"], "reason": mode["reason"], "record": str(folder / "run.json"),
            "swept": swept}


def handoff(rt: Runtime, run_id: str) -> dict[str, Any]:
    """The packet Root hands a hierarchical actor (AC-001): mode, basis, conversation id, record path."""
    run = load_run(rt, run_id)
    reason = run["mode_history"][-1]["reason"] if run["mode_history"] else run["mode"]["reason"]
    return {"run_id": run_id, "mode": run["effective_mode"], "reason": reason,
            "conversation_id": run["conversation"]["id"] or NOT_YET,
            "record": str(run_dir(rt, run_id) / "run.json"),
            "rule": "Use this run id with `neon call --actor <you>`; never raise the mode to neon; claude means no agy call."}


def note(rt: Runtime, run_id: str, helper: list[str], review: list[str], sendback: int | None,
         disagreement: int | None, shown_question: str | None, neon_turn: int | None,
         defect_case: list[str]) -> dict[str, Any]:
    with record_lock(rt, run_id):  # a call of the run may be saving at the same time
        return _note(rt, load_run(rt, run_id), helper, review, sendback, disagreement, shown_question, neon_turn,
                     defect_case)


def _note(rt: Runtime, run: dict[str, Any], helper: list[str], review: list[str], sendback: int | None,
          disagreement: int | None, shown_question: str | None, neon_turn: int | None,
          defect_case: list[str]) -> dict[str, Any]:
    run_id = run["run_id"]
    if bool(shown_question) != (neon_turn is not None):
        raise NeonError("--shown-question and --neon-turn go together")
    for path in [*review, *([shown_question] if shown_question else [])]:
        if not Path(path).is_file():
            raise NeonError(f"{path} is not a file")
    if sendback is not None and sendback not in (0, 1):
        raise NeonError("--sendback is 0 or 1 (AC-005: one send-back)")
    run["helpers"] += helper
    run["reviews"] += [{"file": str(Path(p).resolve()), "at": iso(rt.now()),
                        "sha256": hashlib.sha256(Path(p).read_bytes()).hexdigest()} for p in review]
    if sendback is not None:
        run["sendbacks"] = sendback
    if disagreement is not None:
        run["disagreements"] = disagreement
    if shown_question:
        saved = run_dir(rt, run_id) / "shown-questions" / f"{len(run['shown_questions']) + 1:02d}.txt"
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(shown_question, saved)
        run["shown_questions"].append({"file": str(saved), "neon_turn": neon_turn,
                                       "conversation_id": run["conversation"]["id"]})
    run["defect_cases"] += defect_case
    save_run(rt, run)
    return {"run_id": run_id, "helpers": run["helpers"], "reviews": len(run["reviews"]),
            "sendbacks": run["sendbacks"], "disagreements": run["disagreements"],
            "shown_questions": len(run["shown_questions"]), "defect_cases": len(run["defect_cases"])}


# --- finish --------------------------------------------------------------------------------------------------------

SOURCE_LINE = re.compile(r"source:\s*(.+?)\s*$")
NEON_SOURCE = re.compile(r"^Neon\(\s*([^,\s)]+)\s*,\s*([0-9]+)\s*\)$")
ROOT_SOURCE = re.compile(r"^Root 추가\(\s*([a-z-]+)\s*:\s*(.+)\)$")


def neon_calls(run: dict[str, Any]) -> list[dict[str, Any]]:
    return [a for c in run["calls"] for a in c["attempts"]]


def conversation_turns(run: dict[str, Any]) -> dict[str, int]:
    turns: dict[str, int] = {}
    for call in run["calls"]:
        result = call.get("result")
        if result:
            turns[result["conversation_id"]] = max(turns.get(result["conversation_id"], 0), result["turn"])
    return turns


def check_sources(rt: Runtime, run: dict[str, Any], text: str) -> list[str]:
    """AC-010: every row of the source table names Neon(conversation, turn) of this run, or one of the allowed
    `Root 추가(kind: reason)`; claude-only only where the run has a marked Claude-only step."""
    problems, rows = [], 0
    turns = conversation_turns(run)
    allowed = rt.config["root_source_kinds"]
    for number, line in enumerate(text.splitlines(), start=1):
        found = SOURCE_LINE.search(line)
        if not found or NOT_REACHED_MARK.search(line):
            continue
        rows += 1
        source = found.group(1)
        neon, root = NEON_SOURCE.match(source), ROOT_SOURCE.match(source)
        if neon:
            conversation, turn = neon.group(1), int(neon.group(2))
            if conversation not in turns:
                problems.append(f"line {number}: {conversation} is not a conversation of this run")
            elif not 1 <= turn <= turns[conversation]:
                problems.append(f"line {number}: turn {turn} is outside 1..{turns[conversation]}")
        elif root:
            kind = root.group(1)
            if kind not in allowed:
                problems.append(f"line {number}: Root 추가 kind {kind!r} is not allowed ({', '.join(allowed)})")
            elif kind == "claude-only" and not run["mode_history"]:
                problems.append(f"line {number}: claude-only but the run has no marked Claude-only step")
        else:
            problems.append(f"line {number}: source {source!r} is neither Neon(conversation, turn) nor Root 추가(kind: reason)")
    if rows == 0:
        problems.append("the source table has no 'source:' rows")
    return problems


def main_author_line(run: dict[str, Any]) -> str:
    conversations = [c["id"] for c in run["conversations"] if not c.get("abandoned")]
    if run["mode"]["mode"] == "claude":
        if run["mode"]["kind"].startswith("block"):
            return "주 작성자: Claude(Neon 차단 중)"
        return f"주 작성자: Claude({run['mode']['reason']})"
    line = f"주 작성자: Neon high(대화 {', '.join(conversations) or '없음'})"
    if run["effective_mode"] == "claude" and run["mode_history"]:
        line += f" → {run['mode_history'][-1]['reason']}"
    return line


def cost_line(run: dict[str, Any]) -> str | None:
    """AC-011, only for a run with at least one Neon call. The owner wait is the time between a reply that ended
    with a question and the next call of the run."""
    attempts = neon_calls(run)
    if not attempts:
        return None
    seconds = sum((parse_iso(a["ended"]) - parse_iso(a["started"])).total_seconds() for a in attempts if a.get("ended"))
    troubles = sum(1 for a in attempts if a.get("outcome") not in (None, "ok")) + len(run["mode_history"])
    waits = 0.0
    calls = run["calls"]
    for before, after in zip(calls, calls[1:]):
        if before.get("result", {}).get("end") == "question" and before.get("ended"):
            waits += max(0.0, (parse_iso(after["started"]) - parse_iso(before["ended"])).total_seconds())
    return (f"Neon 호출 {len(attempts)}회, Neon 시간 합 {seconds / 60:.1f}분, 재시도·대체·차단 {troubles}, "
            f"Claude 검토 엇갈림 {run['disagreements']}·되돌림 {run['sendbacks']}, 소유자 대기 {waits / 60:.1f}분")


def pre_dispatch_problem(rt: Runtime, run: dict[str, Any], runs: list[dict[str, Any]]) -> str:
    """'' unless a Neon-mode run of a skill in `pre_dispatch_rows` has no Neon call on its pre-dispatch row and the
    skill's hierarchical actor has none on the confirming row, in this run or an inner run of the same skill (AC-001:
    on a hierarchical route Root makes no Neon call before dispatch). An inner run of the same skill that started in
    Claude mode because of a block is exempt like a fallback call (AC-006). A local run has no actor calls: no
    waiver."""
    mapping = rt.config.get("pre_dispatch_rows", {}).get(run["skill"])
    if not mapping or run["mode"]["mode"] != "neon":
        return ""
    actor = next((a for a, skill in rt.config["audit"]["actors"].items() if skill == run["skill"]), None)
    inner = inner_runs(run, runs)

    def called(found: list[dict[str, Any]], step: str, by: str | None = None) -> bool:
        return any(c["step"] == step and c["state"] in COVERING_STATES and by in (None, c["actor"]) for c in found)

    if called(run["calls"], mapping["row"]):
        return ""
    if actor and called([c for r in (run, *inner) for c in r["calls"]], mapping["confirmed_by"], actor):
        return ""
    if actor and any(r["mode"]["kind"] in BLOCK_KINDS for r in inner):
        return ""
    return (f"{mapping['row']} has no Neon call and the hierarchical actor {actor} has none on "
            f"{mapping['confirmed_by']} (AC-001)")


def finish(rt: Runtime, run_id: str, sources: str | None, output: str | None) -> dict[str, Any]:
    with record_lock(rt, run_id):
        return _finish(rt, load_run(rt, run_id), sources, output)


def _finish(rt: Runtime, run: dict[str, Any], sources: str | None, output: str | None) -> dict[str, Any]:
    run_id = run["run_id"]
    if run["status"] != OPEN:
        raise NeonError(f"run {run_id} is already {run['status']}", 3)
    problems = []
    for c in run["calls"]:
        if c["state"] not in ENDED_CALL:
            problems.append(f"call {c['call_id']} of the run is {c['state']}, not finished: `neon wait --run {run_id} "
                            f"--call {c['call_id']}` first")
    runs = all_runs(rt)
    pre_dispatch = pre_dispatch_problem(rt, run, runs)
    if pre_dispatch:
        problems.append(pre_dispatch)
    table = read_text(sources, "--sources", problems) if sources else None
    not_reached: list[dict[str, str]] = []
    if run["mode"]["mode"] == "neon":
        not_reached, found = check_steps(rt, run, runs, table or "")
        problems += found
    if neon_calls(run):
        if not sources:
            problems.append("a run with Neon calls needs --sources FILE (the source table, AC-010)")
        elif table is not None:
            problems += check_sources(rt, run, table)
        if not run["reviews"]:
            problems.append("no Claude review result recorded (`neon note --review FILE`, AC-005)")
    report = {main_author_line(run), cost_line(run) or "", *run["first_lines"]}
    final_text, found = check_output(run, runs, output, report, table or "", not_reached)
    problems += found
    if problems:
        return {"run_id": run_id, "state": "not_finished", "problems": problems}
    run["status"] = FINISHED
    run["ended"] = iso(rt.now())
    run["not_reached"] = not_reached
    run["output"] = final_text
    remove_home(run)
    save_run(rt, run)
    out = {"run_id": run_id, "state": "finished", "main_author": main_author_line(run),
           "first_lines": run["first_lines"], "not_reached": not_reached}
    line = cost_line(run)
    if line:
        out["cost"] = line
    return out


def session_summary(rt: Runtime, session: str | None) -> dict[str, Any]:
    swept = sweep_stale(rt)
    runs = all_runs(rt)
    session = session or rt.session_id
    mine = [r for r in runs if r.get("session_id") == session]
    changed = sum(1 for r in mine if r["mode_history"] or r["mode"]["kind"].startswith("block"))
    seconds = sum((parse_iso(a["ended"]) - parse_iso(a["started"])).total_seconds()
                  for r in mine for a in neon_calls(r) if a.get("ended"))
    cases = sum(len(r.get("defect_cases", [])) for r in runs)
    line = (f"세션 실행 {len(mine)}건, 대체·차단 {changed}/{len(mine)}, Neon 시간 합 {seconds / 60:.1f}분, "
            f"사례 {cases}건 쌓임")
    return {"session_id": session, "line": line, "swept": swept,
            "abandoned": [r["run_id"] for r in mine if r["status"] == "abandoned"]}
