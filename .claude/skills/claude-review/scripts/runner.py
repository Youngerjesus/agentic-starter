#!/usr/bin/env python3
"""
.claude/skills/claude-review/scripts/runner.py
CLI entrypoint for running Claude programmatic code review.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Optional

# Ensure scripts dir is in python path
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

try:
    from .diagnostic_report import compact_diagnostic_report, diagnostic_detail
    from .supervisor import ClaudeSupervisor, TimerConfig, resolve_bundled_schema_path
except ImportError:
    from diagnostic_report import compact_diagnostic_report, diagnostic_detail
    from supervisor import ClaudeSupervisor, TimerConfig, resolve_bundled_schema_path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="External headless Claude review adapter",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "review_request",
        nargs="?",
        help="Natural-language review agenda (primary input)",
    )
    parser.add_argument(
        "--diff-file",
        "-d",
        type=str,
        help="Optional unified diff attachment; the workspace remains reviewable without it",
    )
    parser.add_argument(
        "--task-name",
        "-t",
        type=str,
        default="claude-review",
        help="Target task name under .runtime/claude-review-runs/",
    )
    parser.add_argument(
        "--output-dir",
        "-o",
        type=str,
        help="Explicit directory to save review attempt bundle",
    )
    parser.add_argument(
        "--ignore-file",
        type=str,
        default=".gptreviewignore",
        help="Path to .gptreviewignore configuration file",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output structured JSON summary to stdout",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=argparse.SUPPRESS,
        help=f"Absolute execution timeout in seconds (default: {TimerConfig.absolute_timeout})",
    )
    parser.add_argument(
        "--schema",
        type=str,
        help="Opt in to bundled findings-schema compatibility output",
    )
    parser.add_argument("--diagnostic-bundle", help="Inspect saved diagnostics without starting another review")
    selectors = parser.add_mutually_exclusive_group()
    selectors.add_argument("--diagnostic-group", type=int, help="Inspect one diagnostic group including source locations")
    selectors.add_argument("--diagnostic-source", choices=["events.jsonl", "stderr.log"], help="Inspect diagnostic occurrences in one source order")
    return parser


def resolve_review_request(value: Optional[str], stdin: Any = None) -> str:
    if value is not None and value.strip():
        return value
    input_stream = sys.stdin if stdin is None else stdin
    if not input_stream.isatty():
        piped = input_stream.read()
        if piped.strip():
            return piped
    raise ValueError("Review Agenda is required as a positional argument or stdin input")


def main() -> int:
    parser = build_parser()

    args = parser.parse_args()
    if args.diagnostic_bundle:
        try:
            report = json.loads((Path(args.diagnostic_bundle) / "diagnostics.json").read_text(encoding="utf-8"))
            detail = diagnostic_detail(report, args.diagnostic_group, args.diagnostic_source)
        except (OSError, ValueError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(detail, ensure_ascii=False, indent=2))
        return 0
    if args.diagnostic_group is not None or args.diagnostic_source is not None:
        print("Error: Diagnostic selectors require --diagnostic-bundle", file=sys.stderr)
        return 2
    try:
        review_request = resolve_review_request(args.review_request)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    # An explicit diff is an optional attachment. The adapter never derives
    # review semantics—or the decision to run—from diff presence or risk.
    diff_content: Optional[str] = None
    if args.diff_file:
        diff_path = Path(args.diff_file)
        if not diff_path.exists():
            print(f"Error: Diff file '{args.diff_file}' not found", file=sys.stderr)
            return 2
        diff_content = diff_path.read_text(encoding="utf-8")

    try:
        schema_path = resolve_bundled_schema_path(args.schema)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    # Lengthen the default total budget while keeping the previous stall timing for
    # both default runs and callers who supply a budget explicitly.
    timeout = getattr(args, "timeout", None)
    stall_window = 300.0 if timeout is None else timeout
    timer_cfg = TimerConfig(
        absolute_timeout=TimerConfig.absolute_timeout if timeout is None else timeout,
        activity_timeout=max(120.0, stall_window / 2) if stall_window >= 120.0 else 60.0,
        progress_timeout=max(180.0, stall_window * 0.6) if stall_window >= 180.0 else 120.0,
    )
    supervisor = ClaudeSupervisor(
        timer_config=timer_cfg,
        task_name=args.task_name,
        output_base_dir=args.output_dir,
    )

    metadata, findings, bundle_dir = supervisor.run_review(
        review_request=review_request,
        diff_content=diff_content,
        ignore_file=args.ignore_file if Path(args.ignore_file).exists() else None,
        schema_path=schema_path,
    )

    diagnostic_path = bundle_dir / "diagnostics.json"
    try:
        diagnostics = json.loads(diagnostic_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # absent, or partly written after a bundle-write failure
        diagnostics = {"available": False, "reason": "This bundle has no diagnostic projection",
                       "bundle_dir": str(bundle_dir)}

    diagnostics = compact_diagnostic_report(diagnostics)

    # 4. Output Results
    if args.json:
        result_payload = {
            "status": metadata.supervisor_status,
            "run_id": metadata.run_id,
            "bundle_dir": str(bundle_dir),
            "exit_code": metadata.exit_code,
            "metadata": metadata.to_dict(),
            "findings": findings.to_dict() if findings else None,
            "diagnostics": diagnostics,
        }
        print(json.dumps(result_payload, indent=2, ensure_ascii=False))
    else:
        if findings:
            print(findings.to_markdown())
        elif (bundle_dir / "review_report.md").exists():
            print((bundle_dir / "review_report.md").read_text(encoding="utf-8"))
        print("Diagnostics: " + json.dumps(diagnostics, ensure_ascii=False))
        print(f"\nAttempt bundle saved to: {bundle_dir}")
        if metadata.supervisor_status != "COMPLETED":
            reason = metadata.supervisor_failure_reason or "unspecified failure"
            print(
                f"Review failed: status={metadata.supervisor_status} reason={reason}",
                file=sys.stderr,
            )

    return 0 if metadata.supervisor_status == "COMPLETED" else 1


if __name__ == "__main__":
    sys.exit(main())
