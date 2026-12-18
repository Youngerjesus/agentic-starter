"""What `neon finish` checks beyond the source table (AC-001, AC-005, AC-010): the skill's main-author steps were run on
Neon or are said not to have been reached, and the final text keeps the meaning of Neon's last reply."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from .agyexec import END_LINE
from .calls import repo_of
from .runtime import Runtime, parse_iso
from .steps import Steps, load_steps
from .store import OPEN

COVERING_STATES = ("done", "fallback")  # a step marked as an AC-006 fallback is exempt (AC-001)
NOT_REACHED = re.compile(r"^\s*-\s*([A-Za-z0-9_-]+)\s*\|\s*not-reached:\s*(\S.*?)\s*$")
NOT_REACHED_MARK = re.compile(r"\|\s*not-reached\b")
SOURCE_ROW = re.compile(r"^-\s*(\S.*?)\s*\|\s*source:\s*Neon\([^()]*\)$")  # group 1 is the row's conclusion
FIDELITY = re.compile(r"^\s*FIDELITY:\s*(pass|fail)\s*$", re.MULTILINE)


def inner_runs(run: dict[str, Any], runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The runs of the same skill started inside this one (the actor's `--parent` shape)."""
    return [r for r in runs if r.get("parent") == run["run_id"] != r["run_id"] and r["skill"] == run["skill"]]


def read_text(path: str, what: str, problems: list[str]) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        problems.append(f"{what} {path} cannot be read ({type(exc).__name__})")
        return None


def not_reached_lines(steps: Steps, called: set[str], text: str) -> tuple[list[dict[str, str]], list[str]]:
    """(the `- <step> | not-reached: <reason>` lines, the problems with them)."""
    rows, problems = [], []
    for number, line in enumerate(text.splitlines(), start=1):
        if not NOT_REACHED_MARK.search(line):
            continue
        found = NOT_REACHED.match(line)
        if not found:
            problems.append(f"line {number}: a not-reached line is `- <step> | not-reached: <reason>`")
        elif found.group(1) not in steps.main_author_steps:
            problems.append(f"line {number}: {found.group(1)!r} is not a main_author step of {steps.skill}")
        elif found.group(1) in called:
            problems.append(f"line {number}: {found.group(1)} was called in this run, so it was reached")
        elif any(row["step"] == found.group(1) for row in rows):
            problems.append(f"line {number}: {found.group(1)} already has a not-reached line")
        else:
            rows.append({"step": found.group(1), "reason": found.group(2)})
    return rows, problems


def fallback_index(steps: Steps, run: dict[str, Any], calls: list[dict[str, Any]]) -> int | None:
    """Where in the steps file the run itself fell back to Claude (AC-006), None when it did not. A fallback on a step
    that was done before (called again) starts at the furthest step done by then: the steps passed on the way there
    were skipped before the fallback."""
    names = steps.main_author_steps
    points = []
    for change in run["mode_history"]:
        if change["to"] != "claude":
            continue
        at = parse_iso(change["at"])
        done = [c["step"] for c in calls if c["state"] == "done" and c["step"] in names and parse_iso(c["ended"]) <= at]
        step = change.get("step")
        point = names.index(step) if step in names else 0
        points.append(max(map(names.index, done)) if step in done else point)
    return min(points, default=None)


def _in_neon_mode(run: dict[str, Any]) -> bool:
    return run["mode"]["mode"] == "neon" and run["effective_mode"] == "neon"


def leaves_final_to_outer(run: dict[str, Any], runs: list[dict[str, Any]]) -> bool:
    """The run is an inner run that has Neon's reply to a call of its own, and its outer run (same skill and session,
    started no later, open and in Neon mode now) still has to pass the final-step rule. A missing, unreadable or
    malformed outer record, or a chain of parents that comes back to this run, is not one."""
    by_id = {r.get("run_id"): r for r in runs}
    above, current = set(), run.get("parent")
    while current in by_id and current not in above:
        above.add(current)
        current = by_id[current].get("parent")
    outer = by_id.get(run.get("parent"))
    if outer is None or run["run_id"] in above or not any(c["state"] == "done" for c in run["calls"]):
        return False
    try:
        return (outer["skill"] == run["skill"] and outer["session_id"] == run["session_id"]
                and outer["status"] == OPEN and parse_iso(outer["created"]) <= parse_iso(run["created"])
                and _in_neon_mode(outer))
    except (KeyError, TypeError, ValueError):
        return False


def _gave_result(call: dict[str, Any]) -> bool:
    return call["state"] == "done" and call["result"]["end"] == "result"


def check_steps(rt: Runtime, run: dict[str, Any], runs: list[dict[str, Any]], text: str
                ) -> tuple[list[dict[str, str]], list[str]]:
    """(the run's not-reached lines, the problems) for a run that started in Neon mode: the run itself fell back, or the
    latest of its own calls on one of `final_steps` ended `result`, and every other main_author step was called (in the
    run or an inner run of the same skill) or has a not-reached line. Exempt: the steps from the run's own fallback on
    in the steps file and its final steps, the pre-dispatch row (its own rule, `runs.pre_dispatch_problem`). An inner
    run of the same skill leaves the final output to its open outer run."""
    steps = load_steps(rt.config, run["skill"], repo_of(rt))
    calls = [c for r in (run, *inner_runs(run, runs)) for c in r["calls"]]
    covered = {c["step"] for c in calls if c["state"] in COVERING_STATES}
    rows, problems = not_reached_lines(steps, {c["step"] for c in calls}, text)
    fell = fallback_index(steps, run, calls)
    finals = [c for c in run["calls"] if c["step"] in steps.final_steps]
    final_done = bool(finals) and _gave_result(finals[-1])
    if fell is None and not final_done and not leaves_final_to_outer(run, runs):
        problems.append(f"no final step of {run['skill']} ({', '.join(steps.final_steps)}) has a Neon call of "
                        "this run that ended `NEON-END: result`: run one with `neon call` (AC-001)")
    exempt = {rt.config.get("pre_dispatch_rows", {}).get(run["skill"], {}).get("row")} | {r["step"] for r in rows}
    if fell is not None:
        exempt |= {*steps.main_author_steps[fell:], *steps.final_steps}
    missing = [s for s in steps.main_author_steps if s not in covered and s not in exempt]
    if missing:
        problems.append(f"main_author steps without a Neon call: {', '.join(missing)}. Run each reached one with "
                        "`neon call`; for one the run never reached put `- <step> | not-reached: <reason>` in the "
                        "--sources file (AC-001)")
    return rows, problems


def _lines(text: str) -> list[str]:
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def _unmarked(line: str) -> str:
    return line.strip().removeprefix("- ").strip()


def _is_reply(text: str, reply: str, report: set[str], table: str, not_reached: list[dict[str, str]]) -> bool:
    """The text is Neon's reply, every line of it in order, and nothing else but report lines: blank lines,
    `NEON-END: result`, the lines in `report` (main author, first lines, cost), the run's accepted not-reached lines
    and the Neon rows of the source table whose conclusion is itself a line of the reply. Report lines are compared
    whole, so no other text passes with them."""
    wanted = _lines(reply)
    if wanted and END_LINE.match(wanted[-1].strip()):
        wanted.pop()
    if not wanted:
        return False
    wanted[0] = wanted[0].lstrip()
    rows = {line.strip() for line in table.splitlines()}
    conclusions = {_unmarked(line) for line in wanted}

    def is_report(line: str) -> bool:
        line = line.strip()
        if line in report or line == "NEON-END: result":
            return True
        if found := NOT_REACHED.match(line):
            return {"step": found.group(1), "reason": found.group(2)} in not_reached
        found = SOURCE_ROW.match(line)
        return bool(found) and line in rows and found.group(1) in conclusions

    at = 0
    for line in _lines(text):
        if at < len(wanted) and (line if at else line.lstrip()) == wanted[at]:
            at += 1
        elif not is_report(line):
            return False
    return at == len(wanted)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fidelity_problem(run: dict[str, Any], calls: list[dict[str, Any]]) -> str:
    """'' when a Claude review recorded after the last Neon call says the final text keeps Neon's meaning."""
    last_end = max((parse_iso(c["ended"]) for c in calls if c.get("ended")), default=None)
    sent = set()
    for saved in [m["saved"] for c in calls for m in c["materials"] if m["kind"] == "review-finding"]:
        try:
            sent.add(_digest(Path(saved).read_bytes()))
        except OSError as exc:  # no review can be told apart from this one
            return f"the review-finding sent to Neon, {saved}, cannot be read ({type(exc).__name__})"
    reasons = []
    for review in run["reviews"]:
        path = Path(review["file"])
        if last_end is not None and parse_iso(review["at"]) < last_end:
            reasons.append(f"{path.name} was recorded before the last Neon call ended")
            continue
        try:
            data = path.read_bytes()
        except OSError as exc:
            reasons.append(f"{path.name} cannot be read ({type(exc).__name__})")
            continue
        verdicts = FIDELITY.findall(data.decode("utf-8", errors="replace"))
        if review.get("sha256") not in (None, _digest(data)):
            reasons.append(f"{path.name} changed after it was recorded")
        elif _digest(data) in sent:
            reasons.append(f"{path.name} is a review-finding already sent to Neon")
        elif set(verdicts) != {"pass"}:
            reasons.append(f"{path.name} has no line `FIDELITY: pass`" if "fail" not in verdicts
                           else f"{path.name} says `FIDELITY: fail`")
        else:
            return ""
    return "; ".join(reasons) or "no Claude review is recorded"


def check_output(run: dict[str, Any], runs: list[dict[str, Any]], output: str | None, report: set[str], table: str,
                 not_reached: list[dict[str, str]]) -> tuple[dict[str, str] | None, list[str]]:
    """(the output's path and sha256, the problems). Required of a run that made Neon calls and is still in Neon mode:
    the final text is the run's last Neon reply that ended `result` plus report lines only (`_is_reply`), or a Claude
    review made after the last call passed its fidelity."""
    problems: list[str] = []
    text = read_text(output, "--output", problems) if output else None
    record = None
    if output and text is not None:
        record = {"file": str(Path(output).resolve()), "sha256": _digest(Path(output).read_bytes())}
    family = [run, *inner_runs(run, runs)]
    calls = [c for r in family for c in r["calls"] if c["attempts"]]
    if run["effective_mode"] != "neon" or not calls:
        return record, problems
    if not output:
        problems.append("a run with Neon calls needs --output FILE (the final text shown to the owner, AC-010)")
    if text is None:
        return None, problems
    if not text.strip():
        problems.append(f"--output {output} is empty")
        return None, problems
    done = sorted(filter(_gave_result, run["calls"]), key=lambda c: parse_iso(c["ended"]))
    raw = read_text(done[-1]["result"]["response_file"], "the last Neon reply", problems) if done else ""
    if raw is None:  # nothing to compare the output with, by text or by review
        return None, problems
    if not _is_reply(text, raw, report, table, not_reached):
        why = _fidelity_problem(run, calls)
        if why:
            problems.append("--output is not the last Neon reply verbatim (report lines aside), and no Claude review "
                            f"recorded after the last Neon call passes its fidelity ({why}). Have a Claude reviewer compare the raw replies with the "
                            "final text, end its file with `FIDELITY: pass` or `FIDELITY: fail`, and record it with "
                            "`neon note --review` (AC-005, AC-010)")
    return record, problems
