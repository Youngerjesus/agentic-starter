"""`neon audit --session ID` (AC-009): every invocation of a target skill in a Claude session must have a run record
whose mode basis matches its source.

Read: the session's Root transcript and the transcripts of its hierarchical actors (subagents whose
`agent-*.meta.json` names agentType debug-parent-orchestrator or performance-root), through the local
`transcripts.discover` / `parse_claude`. Other subagents are not read.
Counted: Skill tool calls, slash commands the owner typed (`<command-name>/skill</command-name>` turns) and reads of a
target `.claude/skills/<skill>/SKILL.md`, by the Read tool or by a Bash command (`bashreads`).
Not counted (fixed list, reads only): a read inside an open run of the same skill; a read by a hierarchical actor
inside an open run of its skill; a read after which the session edits that SKILL.md or runs a management skill.
An unfinished run is closed at the session's last record.
Invocations and runs match one to one: a counted invocation without a run fails, and so does a run no invocation
opened. A run an excluded read opened is matched to that read: an inner run (`--parent`) for a read inside an open
run, any run for a read excluded by a later edit or management skill (a session that ends with reflect).
A run no invocation is left for is accepted as a sequential reuse of the skill text already loaded when an invocation
of the skill precedes it, every earlier run of the skill in the session is finished and ended before it started, and
the owner spoke (a real turn, `owner_turns`) between the latest of those ends and its start.
Not detected, being indistinguishable in the records: a same-skill duplicate started with `--parent <the open run
itself>` before a prompt read, and a later duplicate inner start forward-matched by a further read.
Each run of the session is also checked for its mode basis and, for a skill in `pre_dispatch_rows`, for the Neon call
on its pre-dispatch row or the hierarchical actor's confirming row (`runs.pre_dispatch_problem`, AC-001).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .transcripts import Sources, discover, parse_claude, parse_time

from .bashreads import skill_files, skill_of_path
from .runs import pre_dispatch_problem
from .runtime import NeonError, Runtime, expand, parse_iso
from .store import all_runs, block_records, store_fingerprint

COMMAND = re.compile(r"<command-name>/([A-Za-z0-9_.:-]+)</command-name>")
REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)
TAG = re.compile(r"<([A-Za-z][A-Za-z0-9_-]*)[\s>]")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
OPEN_RUN = "같은 스킬의 열린 실행 안의 읽기"
LATER_EDIT = "뒤이어 그 SKILL.md를 고치거나 관리 스킬을 돌림"


@dataclass
class Invocation:
    skill: str
    kind: str  # skill | slash | read
    at: datetime
    actor: str  # root or the hierarchical actor's agentType
    excluded: str = ""
    run_id: str = ""


def _actor_type(path: Path) -> str | None:
    meta = path.with_suffix(".meta.json")
    try:
        return json.loads(meta.read_text(encoding="utf-8")).get("agentType")
    except (OSError, ValueError, AttributeError):
        return None


def _events(path: Path) -> list[Any]:
    return parse_claude(path.read_bytes(), 0).events


def _is_owner_turn(record: Any) -> bool:
    """A turn the owner wrote: a user record of the Root thread with the owner's own text, or a message the owner sent
    while a turn ran (a `queued_command` attachment marked `humanTurn`). Not one: a tool result, a meta or
    compact-summary record, a sidechain message, a record whose `origin` is not human (peer, task notification,
    scheduled trigger), a system reminder alone, a terminal command, an interrupt mark. A record without an `origin`
    (older Claude Code) is one only when its text is not a tagged injection; a slash command is one."""
    if not isinstance(record, dict) or record.get("isSidechain"):
        return False
    if record.get("type") == "attachment":
        queued = record.get("attachment")
        return (isinstance(queued, dict) and queued.get("type") == "queued_command"
                and queued.get("humanTurn") is True and queued.get("origin") == {"kind": "human"})
    if record.get("type") != "user":
        return False
    if any(record.get(key) for key in ("isMeta", "isCompactSummary", "isVisibleInTranscriptOnly")):
        return False
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
    if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
        return False
    if any(b.get("type") == "tool_result" for b in blocks):
        return False
    text = REMINDER.sub("", "\n".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")).strip()
    image = any(b.get("type") == "image" for b in blocks)
    tag = TAG.match(text)
    if not (text or image) or text.startswith("[Request interrupted") or (tag and tag.group(1) == "bash-input"):
        return False
    origin = record.get("origin")
    if origin is not None:
        return isinstance(origin, dict) and origin.get("kind") == "human"
    return tag is None or tag.group(1) == "command-name"


def owner_turns(path: Path) -> list[datetime]:
    """When the owner spoke, from the Root transcript."""
    out = []
    for line in path.read_text(encoding="utf-8", errors="replace").split("\n"):
        try:
            record = json.loads(line)
        except ValueError:
            continue
        at = parse_time(record.get("timestamp")) if _is_owner_turn(record) else None
        if at:
            out.append(at)
    return out


def audit(rt: Runtime, session: str) -> dict[str, Any]:
    cfg = rt.config["audit"]
    targets, actors, management = set(cfg["target_skills"]), dict(cfg["actors"]), set(cfg["management_skills"])
    files = discover(Sources(expand(cfg["claude_projects_dir"]), expand(cfg.get("codex_sessions_dir", "/nonexistent"))))
    root = next((f for f in files if f.cli == "claude" and f.session_id == session and f.parent_session_id is None),
                None)
    if root is None:
        raise NeonError(f"no Claude transcript for session {session} under {cfg['claude_projects_dir']}")
    sources = [("root", root.path)]
    for child in root.children:
        kind = _actor_type(child.path)
        if kind in actors:
            sources.append((kind, child.path))
    invocations: list[Invocation] = []
    edits: list[tuple[str, datetime]] = []  # (skill whose SKILL.md was edited, or "mgmt:<skill>", time)
    user_texts: list[str] = []
    times: list[datetime] = []
    for actor, path in sources:
        for event in _events(path):
            if event.at:
                times.append(event.at)
            if actor == "root" and event.role == "user":
                user_texts.append(event.text)
                for name in COMMAND.findall(event.text):
                    if name in targets and event.at:
                        invocations.append(Invocation(name, "slash", event.at, actor))
            if event.role != "tool_call" or not event.at or not isinstance(event.tool_input, dict):
                continue
            data = event.tool_input
            if event.tool_name == "Skill":
                name = str(data.get("skill", "")).split(":")[-1]
                if name in targets:
                    invocations.append(Invocation(name, "skill", event.at, actor))
                if name in management:
                    edits.append((f"mgmt:{name}", event.at))
            elif event.tool_name == "Read":
                name = skill_of_path(data.get("file_path"))
                if name in targets:
                    invocations.append(Invocation(name, "read", event.at, actor))
            elif event.tool_name == "Bash":
                read, edited = skill_files(str(data.get("command", "")), event.cwd)
                invocations += [Invocation(name, "read", event.at, actor) for name in read if name in targets]
                edits += [(name, event.at) for name in edited]
            elif event.tool_name in EDIT_TOOLS:
                name = skill_of_path(data.get("file_path") or data.get("notebook_path"))
                if name:
                    edits.append((name, event.at))
    if not times:
        raise NeonError(f"session {session} has no timed records")
    session_end = max(times)
    every_run = all_runs(rt)
    runs = [r for r in every_run if r.get("session_id") == session]

    def span(run: dict[str, Any]) -> tuple[datetime, datetime]:
        end = parse_iso(run["ended"]) if run.get("ended") and run["status"] == "finished" else session_end
        return parse_iso(run["created"]), end

    def open_run(skill: str, at: datetime) -> bool:
        return any(r["skill"] == skill and span(r)[0] <= at <= span(r)[1] for r in runs)

    for inv in invocations:
        if inv.kind != "read":
            continue
        if open_run(inv.skill, inv.at):
            inv.excluded = OPEN_RUN
        elif inv.actor != "root" and open_run(actors[inv.actor], inv.at):
            inv.excluded = "열린 부모 실행 안의 주체 읽기"
        elif any(at > inv.at and (name == inv.skill or name.startswith("mgmt:")) for name, at in edits):
            inv.excluded = LATER_EDIT
    counted = sorted((i for i in invocations if not i.excluded), key=lambda i: i.at)
    by_start = sorted(runs, key=lambda r: parse_iso(r["created"]))
    used: set[str] = set()
    failures = []

    def take(inv: Invocation, inner_only: bool) -> dict[str, Any] | None:
        match = next((r for r in by_start if r["skill"] == inv.skill and r["run_id"] not in used
                      and parse_iso(r["created"]) >= inv.at and (r.get("parent") or not inner_only)), None)
        if match is not None:
            used.add(match["run_id"])
            inv.run_id = match["run_id"]
        return match

    parents = {r["run_id"]: r.get("parent") for r in every_run}

    def ancestors(run: dict[str, Any]) -> set[str]:
        found: set[str] = set()
        current = run.get("parent")
        while current and current not in found:
            found.add(current)
            current = parents.get(current)
        return found

    def duplicate(run: dict[str, Any]) -> bool:
        """A claimed run of the same skill overlaps this run's span and is not its ancestor. Runs that only touch
        (one ends as the other starts) are sequential."""
        start, end = span(run)
        above = ancestors(run)
        return any(r["run_id"] in used and r["skill"] == run["skill"] and r["run_id"] not in above
                   and max(start, span(r)[0]) < min(end, span(r)[1]) for r in runs)

    def take_inside(inv: Invocation) -> dict[str, Any] | None:
        """The newest unclaimed run the read lies inside (`start` ran before the skill was read), unless it is a
        duplicate start."""
        match = next((r for r in reversed(by_start) if r["skill"] == inv.skill and r["run_id"] not in used
                      and span(r)[0] <= inv.at <= span(r)[1] and not duplicate(r)), None)
        if match is not None:
            used.add(match["run_id"])
            inv.run_id = match["run_id"]
        return match

    for inv in counted:
        if take(inv, False) is None:
            failures.append(f"{inv.at.isoformat()} {inv.kind} {inv.skill} ({inv.actor}): 실행 기록이 없음")
    # one to one: a run no invocation opened fails; an excluded read may have opened one (it is not counted itself)
    for inv in sorted((i for i in invocations if i.excluded), key=lambda i: i.at):
        if inv.excluded != OPEN_RUN or take_inside(inv) is None:
            take(inv, inv.excluded != LATER_EDIT)
    turns = owner_turns(root.path)

    def sequential_reuse(run: dict[str, Any]) -> bool:
        start = span(run)[0]
        if not any(i.skill == run["skill"] and i.at <= start and (not i.excluded or i.run_id) for i in invocations):
            return False
        earlier = [r for r in runs if r["skill"] == run["skill"] and r["run_id"] != run["run_id"]
                   and span(r)[0] <= start]
        if not earlier or any(r["status"] != "finished" or span(r)[1] > start for r in earlier):
            return False
        return any(max(span(r)[1] for r in earlier) < at <= start for at in turns)

    for run in by_start:
        if run["run_id"] not in used and not sequential_reuse(run):
            failures.append(f"run {run['run_id']} ({run['skill']}): 이 실행을 연 스킬 호출이 없음")
    for run in runs:
        for problem in (check_basis(rt, run, runs, user_texts), pre_dispatch_problem(rt, run, every_run)):
            if problem:
                failures.append(f"run {run['run_id']} ({run['skill']}): {problem}")
    return {"session_id": session, "transcripts": [str(p) for _, p in sources],
            "invocations": len(invocations), "counted": len(counted), "runs": len(runs),
            "excluded": [{"skill": i.skill, "kind": i.kind, "at": i.at.isoformat(), "rule": i.excluded}
                         for i in invocations if i.excluded],
            "matched": [{"skill": i.skill, "kind": i.kind, "at": i.at.isoformat(), "run_id": i.run_id}
                        for i in sorted(invocations, key=lambda i: i.at) if i.run_id],
            "failures": failures, "verdict": "pass" if not failures else "fail"}


def check_basis(rt: Runtime, run: dict[str, Any], runs: list[dict[str, Any]], user_texts: list[str]) -> str:
    """'' when the run's mode basis matches its source, else why not (AC-009 "모드 근거는 출처와 대조한다")."""
    mode, created = run["mode"], parse_iso(run["created"])
    if mode["kind"] == "owner":
        quote, turn = mode.get("owner_quote") or "", mode.get("owner_turn")
        if turn is not None:
            if not 1 <= turn <= len(user_texts) or quote not in user_texts[turn - 1]:
                return f"소유자 지정 근거가 세션 기록 {turn}번째 소유자 차례와 맞지 않음"
        elif not quote or not any(quote in text for text in user_texts):
            return "소유자 지정 근거의 말이 세션 기록에 없음"
    elif mode["kind"] == "block":
        try:
            records = block_records(rt)
        except NeonError as exc:
            return f"차단 근거를 대조할 수 없음({exc})"
        if not any(parse_iso(r["at"]) <= created < parse_iso(r["until"]) for r in records):
            return "차단 근거: 그 시각에 기간 안의 오래가는 실패 기록이 없음"
    elif mode["kind"] == "block-unreadable":
        if mode.get("reason") not in run.get("first_lines", []):
            return "차단 기록을 읽지 못함 근거: 그 줄을 보인 기록이 없음"
        try:
            block_records(rt)
        except NeonError:
            return ""  # still unreadable
        if mode.get("store_fingerprint") and mode["store_fingerprint"] == store_fingerprint(rt):
            return "차단 기록을 읽지 못함 근거: 같은 내용의 차단 기록이 지금은 읽힘"
    elif mode["kind"] == "default":
        if run.get("config_default_mode") != mode["mode"]:
            return "기본 모드 근거가 그 실행의 설정 값과 다름"
    elif mode["kind"] == "inherited":
        parent = next((r for r in runs if r["run_id"] == run.get("parent")), None)
        if parent is None:
            return "물려받음 근거: 바깥 실행 기록이 없음"
        effective = parent["mode"]["mode"]
        for change in parent["mode_history"]:
            if parse_iso(change["at"]) <= created:
                effective = change["to"]
        if effective != mode["mode"]:
            return f"물려받음 근거: 바깥 실행은 그 시각에 {effective}"
    return ""
