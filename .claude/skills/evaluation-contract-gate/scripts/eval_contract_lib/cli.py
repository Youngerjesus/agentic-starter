from __future__ import annotations

from pathlib import Path
import argparse
import json
import sys

from .contract import init_contract, validate_contract
from .preplan_review import apply as apply_contract_review
from .preplan_review import capture_command_baseline, persist_result, prepare, record_dispatch_start, record_invocation, recheck, resume, retry_round, status
from .review_model import _confined_regular_file, validate_live_manifest
from .runner import apply_result, run_review


def emit(payload: dict, *, ok: bool = True) -> int:
    normalized = dict(payload)
    normalized["command_ok"] = bool(ok)
    normalized.setdefault("status", "OK" if ok else "BLOCKED")
    normalized.setdefault("failure_codes", [])
    normalized.setdefault("next_action", "none" if ok else "inspect failure_codes and retry the documented recovery command")
    normalized.setdefault("artifact_refs", {
        key: value for key, value in normalized.items()
        if key.endswith("_path") and isinstance(value, str)
    })
    print(json.dumps(normalized, indent=2, sort_keys=True))
    return 0 if ok else 1


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluation contract gate")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init-contract")
    init.add_argument("--requirement-dir", required=True)
    init.add_argument("--mark-ready", action="store_true")

    validate = sub.add_parser("validate-contract")
    validate.add_argument("--requirement-dir", required=True)

    for name in ["prepare-contract-review", "record-dispatch-start", "apply-contract-review", "review-status", "requirement-recheck"]:
        command = sub.add_parser(name)
        command.add_argument("--requirement-dir", required=True)
    resume_parser = sub.add_parser("resume-contract-review")
    resume_parser.add_argument("--requirement-dir", required=True)
    resume_parser.add_argument("--authorization-file", required=True)
    persist = sub.add_parser("persist-contract-review-result")
    persist.add_argument("--requirement-dir", required=True)
    persist.add_argument("--role", required=True)
    persist.add_argument("--result-file", required=True)
    persist.add_argument("--task-id")
    persist.add_argument("--result-digest")
    invocation = sub.add_parser("record-contract-review-invocation")
    invocation.add_argument("--requirement-dir", required=True)
    invocation.add_argument("--role", required=True)
    invocation.add_argument("--task-id", required=True)
    live = sub.add_parser("validate-live-manifest")
    live.add_argument("--requirement-dir", required=True)
    live.add_argument("--manifest", required=True)
    retry = sub.add_parser("retry-contract-review")
    retry.add_argument("--requirement-dir", required=True)
    retry.add_argument("--reason", required=True)
    baseline = sub.add_parser("capture-command-baseline")
    baseline.add_argument("--requirement-dir", required=True)
    baseline.add_argument("--command-id", required=True)
    baseline.add_argument("--attribution-file", required=True)

    runner = sub.add_parser("run-review")
    runner.add_argument("--requirement-dir", required=True)
    runner.add_argument("--implementation-evidence", required=True)
    runner.add_argument("--git-status")
    runner.add_argument("--verification-output")
    runner.add_argument("--review-guidelines-evidence")
    runner.add_argument("--implementation-brake-evidence")
    runner.add_argument("--artifact-path", action="append", default=[])
    runner.add_argument("--claude-bin", required=True)
    runner.add_argument("--round", type=int, required=True)
    runner.add_argument("--timeout-ms", type=int, default=300000)
    runner.add_argument("--max-attempts", type=int, default=2)

    apply = sub.add_parser("apply-result")
    apply.add_argument("--requirement-dir", required=True)
    apply.add_argument("--round", type=int, required=True)

    args = parser.parse_args(argv)
    requirement_dir = Path(getattr(args, "requirement_dir", ".")).resolve()
    if args.command == "init-contract":
        payload = init_contract(requirement_dir, mark_ready=args.mark_ready)
        return emit(payload, ok=payload.get("ok", False))
    if args.command == "validate-contract":
        result = validate_contract(requirement_dir)
        return emit(result.to_dict(), ok=result.ok)
    if args.command == "prepare-contract-review":
        payload = prepare(requirement_dir)
        return emit(payload, ok=payload.get("status") in {"PREPARED", "SKIPPED_BY_HUMAN", "CONTRACT_SHIP"})
    if args.command == "record-dispatch-start":
        payload = record_dispatch_start(requirement_dir)
        return emit(payload, ok=payload.get("phase") == "DISPATCH_STARTED")
    if args.command == "apply-contract-review":
        payload = apply_contract_review(requirement_dir)
        return emit(payload, ok=payload.get("phase") in {"CONTRACT_SHIP", "REQUIREMENT_RECHECK_REQUIRED"})
    if args.command == "review-status":
        payload = status(requirement_dir)
        return emit(payload, ok=payload.get("ok", False))
    if args.command == "requirement-recheck":
        payload = recheck(requirement_dir)
        return emit(payload, ok=payload.get("status") == "REQUIREMENT_RECHECK_REQUIRED")
    if args.command == "resume-contract-review":
        payload = resume(requirement_dir, Path(args.authorization_file).resolve())
        return emit(payload, ok=payload.get("status") == "PREPARED")
    if args.command == "persist-contract-review-result":
        payload = persist_result(requirement_dir, args.role, Path(args.result_file).resolve(),
                                 task_id=args.task_id, external_result_digest=args.result_digest)
        return emit(payload, ok=payload.get("ok", False))
    if args.command == "record-contract-review-invocation":
        payload = record_invocation(requirement_dir, args.role, args.task_id)
        return emit(payload, ok=payload.get("ok", False))
    if args.command == "validate-live-manifest":
        path = Path(args.manifest).absolute()
        allowed_live_root = requirement_dir / "evaluation" / "live"
        try:
            if not _confined_regular_file(path, allowed_live_root):
                raise ValueError("unsafe live manifest path")
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return emit({"ok": False, "status": "BLOCKED_LIVE_MANIFEST",
                         "failure_codes": ["LIVE_MANIFEST_PATH_OUTSIDE_ROOT"], "manifest": str(path),
                         "next_action": "place the immutable manifest under this requirement's evaluation/live root"}, ok=False)
        except (OSError, json.JSONDecodeError):
            return emit({"ok": False, "status": "BLOCKED_LIVE_MANIFEST",
                         "failure_codes": ["MALFORMED_LIVE_MANIFEST"], "manifest": str(path),
                         "next_action": "provide a readable typed live manifest JSON object"}, ok=False)
        result = validate_live_manifest(
            manifest,
            allowed_live_root=allowed_live_root,
            repository_root=Path(__file__).resolve().parents[5],
        )
        payload = {"ok": result.ok, "status": "LIVE_MANIFEST_COMPLETE" if result.ok else "BLOCKED_LIVE_MANIFEST",
                   "failure_codes": sorted(result.failure_codes), "manifest": str(path),
                   "next_action": "run every immutable live case" if not result.ok else "none"}
        return emit(payload, ok=result.ok)
    if args.command == "retry-contract-review":
        payload = retry_round(requirement_dir, reason=args.reason)
        return emit(payload, ok=payload.get("status") == "PREPARED")
    if args.command == "capture-command-baseline":
        path = Path(args.attribution_file).resolve()
        try:
            attribution = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return emit({"ok": False, "status": "BLOCKED_BASELINE",
                         "failure_codes": ["BASELINE_ATTRIBUTION_INVALID"],
                         "next_action": "provide a readable typed JSON attribution file"}, ok=False)
        payload = capture_command_baseline(requirement_dir, args.command_id, attribution)
        return emit(payload, ok=payload.get("status") == "BASELINE_CAPTURED")
    if args.command == "run-review":
        payload = run_review(
            requirement_dir=requirement_dir,
            implementation_evidence=Path(args.implementation_evidence).resolve(),
            git_status=Path(args.git_status).resolve() if args.git_status else None,
            verification_output=Path(args.verification_output).resolve() if args.verification_output else None,
            review_guidelines_evidence=Path(args.review_guidelines_evidence).resolve() if args.review_guidelines_evidence else None,
            implementation_brake_evidence=Path(args.implementation_brake_evidence).resolve() if args.implementation_brake_evidence else None,
            artifact_paths=[Path(path).resolve() for path in args.artifact_path],
            claude_bin=Path(args.claude_bin).resolve(),
            round_number=args.round,
            timeout_ms=args.timeout_ms,
            max_attempts=args.max_attempts,
        )
        ok = payload.get("runner_status") == "PASS" and payload.get("evaluator_verdict") == "PASS"
        # The full fingerprint block (can exceed 1 MB) stays in summary.json; stdout carries only a compact summary.
        payload = {key: value for key, value in payload.items() if key != "freshness"}
        for key in ("claude_stderr", "claude_stdout"):
            if isinstance(payload.get(key), str) and len(payload[key]) > 2000:
                payload[key] = payload[key][-2000:]
        return emit(payload, ok=ok)
    if args.command == "apply-result":
        payload = apply_result(requirement_dir, args.round)
        return emit(payload, ok=payload.get("latest_verdict") == "PASS")
    raise AssertionError(args.command)


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        return emit({
            "ok": False,
            "status": "BLOCKED_INPUT_OR_STATE",
            "failure_codes": ["CLI_BOUNDARY_ERROR"],
            "error_type": type(exc).__name__,
            "error": str(exc),
            "next_action": "repair the named input or state artifact and retry the same command",
        }, ok=False)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
