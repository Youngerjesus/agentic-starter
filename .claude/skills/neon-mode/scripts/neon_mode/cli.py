"""The `neon` command line (plan section 2). Every subcommand prints one JSON object on one line.
Exit codes: 0 ok, 1 a check failed (finish, audit) or the call fell back / failed, 2 usage or local problem,
3 refused (Claude mode, closed run), 4 the run is busy, 5 the block store is unreadable."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any

from . import audit as audit_mod
from . import calls, quota, runs
from .runtime import CONFIG_ENV, NeonError, Runtime, load_config, spawn_worker


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="neon", description="Neon mode runs")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("companion", help="one independent agy opinion for a native skill stage")
    s.add_argument("--skill", required=True)
    s.add_argument("--stage", required=True)
    s.add_argument("--run-dir", type=Path, required=True)
    s.add_argument("--brief", type=Path, required=True)
    s = sub.add_parser("start", help="decide the mode and write the run's start line")
    s.add_argument("--skill", required=True)
    s.add_argument("--owner", choices=("neon", "claude"))
    s.add_argument("--owner-quote")
    s.add_argument("--owner-turn", type=int)
    s.add_argument("--parent")
    s = sub.add_parser("handoff", help="the packet for a hierarchical actor")
    s.add_argument("--run", required=True)
    s = sub.add_parser("call", help="one main-author step on agy")
    s.add_argument("--run", required=True)
    s.add_argument("--step", required=True)
    s.add_argument("--actor")
    s.add_argument("--material", action="append", default=[], metavar="KIND:PATH")
    s.add_argument("--detach", action="store_true")
    s.add_argument("--verify-snapshot", action="store_true")
    s = sub.add_parser("wait", help="wait for a detached call")
    s.add_argument("--run", required=True)
    s.add_argument("--call", required=True)
    s.add_argument("--max-seconds", type=float, default=540.0)
    s = sub.add_parser("note", help="record helpers, reviews, send-backs, shown questions, defect cases")
    s.add_argument("--run", required=True)
    s.add_argument("--helper", action="append", default=[])
    s.add_argument("--review", action="append", default=[], help="a Claude review result file; a review of the final "
                   "output made after the last Neon call carries a line 'FIDELITY: pass' or 'FIDELITY: fail'")
    s.add_argument("--sendback", type=int)
    s.add_argument("--disagreement", type=int)
    s.add_argument("--shown-question")
    s.add_argument("--neon-turn", type=int)
    s.add_argument("--defect-case", action="append", default=[])
    s = sub.add_parser("finish", help="check the run, print the main-author and cost lines, remove the HOME")
    s.add_argument("--run", required=True)
    s.add_argument("--sources", help="the final output's source table (rows with 'source: ...') plus one line "
                   "'- <step> | not-reached: <reason>' per main-author step of the skill the run never called")
    s.add_argument("--output", help="the final text shown to the owner (required with Neon calls): the run's "
                   "last Neon reply that ended 'result' and nothing else but report lines (main author, first lines, "
                   "cost, source and not-reached lines), or any text when a Claude review noted after the last Neon "
                   "call has a line 'FIDELITY: pass'")
    s = sub.add_parser("audit", help="AC-009: every target skill invocation of a session has a run record")
    s.add_argument("--session", required=True)
    s = sub.add_parser("session-summary", help="the session's one-line total")
    s.add_argument("--session")
    s = sub.add_parser("_worker", help=argparse.SUPPRESS)
    s.add_argument("--run", required=True)
    s.add_argument("--call", required=True)
    s.add_argument("--lock-fd", type=int, required=True)
    return p


def default_runtime() -> Runtime:
    config = load_config()
    config_path = os.environ.get(CONFIG_ENV)
    rt = Runtime(config)
    rt.quota_left = lambda: quota.quota_left(config)
    rt.spawn = lambda run_id, call_id, fd: spawn_worker(
        config_path, run_id, call_id, fd, rt.state_dir / "runs" / run_id / "calls" / call_id / "worker.log")
    return rt


def dispatch(rt: Runtime, args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    if args.command == "companion":
        from .companion import companion
        out = companion(rt, args.skill, args.stage, args.run_dir, args.brief)
        return (0 if out["state"] == "done" else 1), out
    if args.command == "start":
        return 0, runs.start(rt, args.skill, args.owner, args.owner_quote, args.owner_turn, args.parent)
    if args.command == "handoff":
        return 0, runs.handoff(rt, args.run)
    if args.command == "call":
        out = calls.start_call(rt, args.run, args.step, args.actor, args.material, args.detach, args.verify_snapshot)
        return (0 if out["state"] in ("done", "running") else 1), out
    if args.command == "wait":
        out = calls.wait_call(rt, args.run, args.call, args.max_seconds)
        return (0 if out["state"] in ("done", "running") else 1), out
    if args.command == "note":
        return 0, runs.note(rt, args.run, args.helper, args.review, args.sendback, args.disagreement,
                            args.shown_question, args.neon_turn, args.defect_case)
    if args.command == "finish":
        out = runs.finish(rt, args.run, args.sources, args.output)
        return (0 if out["state"] == "finished" else 1), out
    if args.command == "audit":
        out = audit_mod.audit(rt, args.session)
        return (0 if out["verdict"] == "pass" else 1), out
    if args.command == "session-summary":
        return 0, runs.session_summary(rt, args.session)
    if args.command == "_worker":
        try:
            out = calls.run_worker(rt, args.run, args.call)
        finally:
            os.close(args.lock_fd)
        return 0, out
    raise NeonError(f"unknown command {args.command}")


def main(argv: list[str] | None = None, rt: Runtime | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        code, out = dispatch(rt or default_runtime(), args)
    except NeonError as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        print(f"neon: {exc}", file=sys.stderr)
        return exc.code
    print(json.dumps(out, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
