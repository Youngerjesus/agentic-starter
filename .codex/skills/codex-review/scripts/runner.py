#!/usr/bin/env python3
"""
.codex/skills/codex-review/scripts/runner.py
CLI entrypoint for running Codex programmatic code review.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import sys
from typing import Any, Optional

# Ensure scripts dir is in python path
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

try:
    from .diagnostic_report import compact_diagnostic_report, diagnostic_detail
    from .supervisor import CodexSupervisor, TimerConfig, resolve_bundled_schema_path
except ImportError:
    from diagnostic_report import compact_diagnostic_report, diagnostic_detail
    from supervisor import CodexSupervisor, TimerConfig, resolve_bundled_schema_path

ENGINES = ("codex", "gpt-api")
ENGINE_ENV = "CODEX_REVIEW_ENGINE"
GPT_API_ONLY_FLAGS = ("model", "max_usd", "dry_run")


def default_engine() -> str:
    value = os.environ.get(ENGINE_ENV, "").strip()
    return value if value in ENGINES else "codex"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="External headless Codex review adapter",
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
        default="codex-review",
        help="Target task name under .teamwork/",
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
        default=1200.0,
        help="Absolute execution timeout in seconds",
    )
    parser.add_argument(
        "--schema",
        type=str,
        help="Opt in to bundled findings-schema compatibility output",
    )
    parser.add_argument(
        "--engine",
        choices=ENGINES,
        default=default_engine(),
        help=f"Review backend; the {ENGINE_ENV} environment variable sets the default",
    )
    parser.add_argument("--model", help="gpt-api only: model id (default gpt-6.2-sol)")
    parser.add_argument("--max-usd", type=float, help="gpt-api only: cost cap in USD (default 2.0)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="gpt-api only: save the first request body in the bundle without calling the API",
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

    if args.engine == "gpt-api":
        if args.max_usd is not None and not (math.isfinite(args.max_usd) and args.max_usd > 0):
            print("Error: --max-usd must be a finite number greater than 0", file=sys.stderr)
            return 2
        metadata, findings, bundle_dir = run_gpt_api(args, review_request, diff_content, schema_path)
        return emit_result(args, metadata, findings, bundle_dir)
    misplaced = [name for name in GPT_API_ONLY_FLAGS if getattr(args, name) not in (None, False)]
    if misplaced:
        flags = ", ".join("--" + name.replace("_", "-") for name in misplaced)
        print(f"Error: {flags} require --engine gpt-api", file=sys.stderr)
        return 2

    # Execution via the optional contained headless backend.
    timer_cfg = TimerConfig(
        startup_timeout=(
            max(90.0, min(180.0, args.timeout * 0.25))
            if args.timeout >= 120.0
            else (min(90.0, max(30.0, args.timeout * 0.75)) if args.timeout > 30.0 else 30.0)
        ),
        absolute_timeout=args.timeout,
        activity_timeout=max(120.0, args.timeout / 2) if args.timeout >= 120.0 else 60.0,
        progress_timeout=max(180.0, args.timeout * 0.6) if args.timeout >= 180.0 else 120.0,
    )
    supervisor = CodexSupervisor(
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

    return emit_result(args, metadata, findings, bundle_dir)


def run_gpt_api(args: argparse.Namespace, review_request: str, diff_content: Optional[str], schema_path: Any) -> Any:
    try:
        from .gpt_api_backend import GptApiReviewer
    except ImportError:
        from gpt_api_backend import GptApiReviewer
    reviewer = GptApiReviewer(
        task_name=args.task_name,
        output_base_dir=args.output_dir,
        timeout=args.timeout,
        model=args.model,
        max_usd=args.max_usd,
        dry_run=args.dry_run,
    )
    return reviewer.run_review(
        review_request=review_request,
        diff_content=diff_content,
        ignore_file=args.ignore_file if Path(args.ignore_file).exists() else None,
        schema_path=schema_path,
    )


def emit_result(args: argparse.Namespace, metadata: Any, findings: Any, bundle_dir: Path) -> int:
    succeeded = metadata.supervisor_status in ("COMPLETED", "DRY_RUN")
    diagnostic_path = bundle_dir / "diagnostics.json"
    try:
        diagnostics = json.loads(diagnostic_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # absent, or partly written after a bundle-write failure
        diagnostics = {"available": False, "reason": "This bundle has no diagnostic projection",
                       "bundle_dir": str(bundle_dir)}

    diagnostics = compact_diagnostic_report(diagnostics)
    warning = getattr(metadata, "inspection_warning", None)
    if warning:
        print(f"WARNING: {warning}", file=sys.stderr)

    # 4. Output Results
    if args.json:
        result_payload = {
            "engine": args.engine,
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
        if metadata.supervisor_status == "DRY_RUN":
            print(f"Dry run: first request body saved to {bundle_dir / 'request_body.json'}")
        elif not succeeded:
            reason = metadata.supervisor_failure_reason or "unspecified failure"
            print(
                f"Review failed: status={metadata.supervisor_status} reason={reason}",
                file=sys.stderr,
            )

    return 0 if succeeded else 1


if __name__ == "__main__":
    sys.exit(main())
