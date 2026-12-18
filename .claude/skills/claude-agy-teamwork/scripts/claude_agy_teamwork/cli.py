"""CLI for the single-state Claude Agy workflow."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from dataclasses import asdict
from pathlib import Path

from claude_agy_teamwork import __version__
from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.provider_runtime import AGY_SUPPORTED_MODELS
from claude_agy_teamwork.round_state import (
    FindingDecision,
    RoundStateError,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="claude-agy-teamwork")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--workspace", default=None)
    parser.add_argument("--agy-timeout-seconds", type=int, default=14460)
    parser.add_argument("--claude-timeout-seconds", type=int, default=1800)
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("preflight")

    init = commands.add_parser("init")
    init.add_argument("--task-id", required=True)
    init.add_argument("--goal", default="Default task goal")
    init.add_argument("--agy-model", choices=sorted(AGY_SUPPORTED_MODELS), default=None,
                      help="Initial Agy model; omitted selects Gemini for new tasks and preserves existing selection")
    init.add_argument("--scope", default="src,tests,requirements,scripts,pyproject.toml")
    init.add_argument("--requirements-path", default=None)
    init.add_argument("--user-intent-path", default=None)
    init.add_argument("--root-dispatch-path", default=None)
    refresh = commands.add_parser("refresh-task-sources")
    refresh.add_argument("--task-id", required=True)
    refresh.add_argument("--user-intent-path", default=None)
    refresh.add_argument("--root-dispatch-path", default=None)
    init.add_argument("--local-db", default=None, help="Opt-in named local PostgreSQL database")
    init.add_argument("--local-db-write", action="store_true", help="Explicitly permit bounded DB writes")
    init.add_argument("--local-db-python", default=None, help="Host interpreter with requirements-local-db.txt installed")
    init.add_argument("--flutter-sdk", action="store_true", help="Grant bounded access to the host Flutter SDK")
    init.add_argument("--native-sandbox", choices=("on", "off"), default="on",
                      help="Agy terminal sandbox for this task; off removes OS terminal file isolation")
    init.add_argument("--candidate-identity-algorithm", choices=(
        "claude-agy-candidate-v1", "claude-agy-candidate-v2-pyc"),
        default="claude-agy-candidate-v1")
    init.add_argument("--external-read-only-dir", action="append", default=[],
                      help="Existing data directory available read-only to Agy; repeat as needed")

    for name in ("run", "resume", "repair", "status"):
        command = commands.add_parser(name)
        command.add_argument("--task-id", required=True)
        if name != "status":
            command.add_argument("--new-conversation", action="store_true")
            command.add_argument("--local-db", default=None)
            command.add_argument("--local-db-write", action="store_true")
            command.add_argument("--local-db-python", default=None)
            command.add_argument("--flutter-sdk", action="store_true")
        if name == "resume":
            command.add_argument("--continue-interrupted-attempt", default=None)
            command.add_argument("--expected-round", type=int, default=None)
            command.add_argument("--expected-revision", type=int, default=None)
            command.add_argument("--expected-conversation", default=None)

    safety = commands.add_parser("resolve-safety-warning")
    safety.add_argument("--task-id", required=True)
    safety.add_argument("--decision", choices=("continue", "recapture", "recover", "stop"), required=True)
    safety.add_argument("--reason", required=True, help="TO assessment of the retained observations and selected candidate")

    retry = commands.add_parser("approve-finalize-retry")
    retry.add_argument("--task-id", required=True)
    retry.add_argument("--conversation-id", required=True)
    retry.add_argument("--candidate-digest", required=True)
    retry.add_argument("--additional-attempts", required=True, type=int)
    retry.add_argument("--cause-resolution", required=True, help="Resolved prior failure cause; current safety and target are checked before approval")

    prepare_repair = commands.add_parser("prepare-repair")
    prepare_repair.add_argument("--task-id", required=True)
    prepare_repair.add_argument("--predecessor-digest", required=True)

    handoff = commands.add_parser("prepare-handoff")
    handoff.add_argument("--task-id", required=True)
    handoff.add_argument("--expected-round", required=True, type=int)
    handoff.add_argument("--expected-revision", required=True, type=int)
    handoff.add_argument("--expected-conversation", required=True)
    handoff.add_argument("--predecessor-digest", required=True)
    handoff.add_argument("--live-workspace-digest", required=True)

    reframe = commands.add_parser("reframe")
    reframe.add_argument("--task-id", required=True)
    reframe.add_argument("--reframe-file", default="")
    reframe.add_argument("--abandoned-registry", default=None)
    reframe.add_argument("--abandoned-registry-digest", default=None)
    reframe.add_argument("--abandoned-unit-id", default=None)
    reframe.add_argument("--abandoned-pid", type=int, default=None)
    reframe.add_argument("--abandoned-start-identity", default=None)

    reconcile_dead = commands.add_parser("reconcile-dead-provider")
    reconcile_dead.add_argument("--task-id", required=True)
    provider_watch = commands.add_parser("watch",
        help="Read-only: block until the next material provider event, print it and exit")
    provider_watch.add_argument("--task-id", required=True)
    provider_watch.add_argument("--interval-seconds", type=float, default=15.0)
    provider_watch.add_argument("--no-progress-seconds", type=float, default=600.0)
    provider_watch.add_argument("--no-progress-reported", action="store_true",
        help="This no-progress episode was already reported; wait for material progress")
    provider_watch.add_argument("--start-grace-seconds", type=float, default=120.0)
    provider_watch.add_argument("--max-seconds", type=float, default=None)
    abandon_provider = commands.add_parser("abandon-provider")
    abandon_provider.add_argument("--task-id", required=True)
    abandon_provider.add_argument("--expected-round", required=True, type=int)
    abandon_provider.add_argument("--expected-revision", required=True, type=int)
    abandon_provider.add_argument("--expected-conversation", required=True)
    abandon_provider.add_argument("--abandoned-registry", required=True)
    abandon_provider.add_argument("--abandoned-registry-digest", required=True)
    abandon_provider.add_argument("--abandoned-unit-id", required=True)
    abandon_provider.add_argument("--abandoned-pid", required=True, type=int)
    abandon_provider.add_argument("--abandoned-start-identity", required=True)

    decide = commands.add_parser("decide")
    decide.add_argument("--task-id", required=True)
    decide.add_argument("--decision-file", default="")

    import_review = commands.add_parser("import-review")
    import_review.add_argument("--task-id", required=True)
    import_review.add_argument("--review-file", required=True)

    withdraw = commands.add_parser("withdraw-finish")
    withdraw.add_argument("--task-id", required=True)
    withdraw.add_argument("--provider-evidence", required=True)
    withdraw.add_argument("--expected-round", required=True, type=int)
    withdraw.add_argument("--expected-revision", required=True, type=int)
    withdraw.add_argument("--conversation-id", required=True)
    withdraw.add_argument("--expected-finish-step", required=True, type=int)
    withdraw.add_argument("--candidate-digest", required=True)

    recover_finish = commands.add_parser("recover-finish")
    recover_finish.add_argument("--task-id", required=True)
    recover_finish.add_argument("--provider-evidence", required=True)
    recover_finish.add_argument("--root-recovery-exception", action="store_true")
    recover_finish.add_argument("--current-candidate-review", default=None)
    recover_finish.add_argument("--provider-stream", default=None)

    audit = commands.add_parser("audit")
    audit.add_argument("--task-id", required=True)

    for name in ("reopen", "admit"):
        command = commands.add_parser(name)
        command.add_argument("--task-id", required=True)
        command.add_argument("--decision-file", default="")
    migration = commands.add_parser("migrate-checkpoint")
    migration.add_argument("--task-id", required=True)
    migration.add_argument("--expected-round", type=int, required=True)
    migration.add_argument("--expected-revision", type=int, required=True)
    migration.add_argument("--live-workspace-digest", required=True)
    context = commands.add_parser("review-context")
    context.add_argument("--task-id", required=True)
    detail = commands.add_parser("check-detail")
    detail.add_argument("--task-id", required=True)
    detail.add_argument("--check-id", required=True)
    detail.add_argument("--stream", choices=("stdout", "stderr"), required=True)
    check = commands.add_parser("check")
    check.add_argument("--task-id", required=True)
    check.add_argument("--argv-json", required=True)
    check.add_argument("--case-id", action="append", default=[])
    abandon = commands.add_parser("abandon-check")
    abandon.add_argument("--task-id", required=True)
    abandon.add_argument("--expected-round", type=int, required=True)
    abandon.add_argument("--expected-revision", type=int, required=True)
    abandon.add_argument("--expected-attempt", required=True)
    abandon.add_argument("--expected-candidate-digest", required=True)
    abandon.add_argument("--external-quiescence-confirmed", action="store_true")
    recover_generated = commands.add_parser("recover-generated")
    recover_generated.add_argument("--task-id", required=True)
    recover_generated.add_argument("--expected-round", type=int, required=True)
    recover_generated.add_argument("--expected-revision", type=int, required=True)
    recover_generated.add_argument("--path", action="append", required=True)
    recover_generated.add_argument("--provider-generated-confirmed", action="store_true",
        help="TO inspected contents and provider activity; user/source/ambiguous files require Root judgment")
    recover_generated.add_argument("--root-recovery-exception", action="store_true",
        help="Root confirmed the exact generated entries, including source-like or link entries")
    for name in ("record-loop", "handoff-claude"):
        command = commands.add_parser(name)
        command.add_argument("--task-id", required=True)
        command.add_argument("--expected-round", required=True, type=int)
        command.add_argument("--expected-revision", required=True, type=int)
        command.add_argument("--candidate-digest", required=True)
        if name == "record-loop":
            command.add_argument("--decision-file", required=True)
    return parser


def _engine(args: argparse.Namespace) -> SimpleHarnessEngine:
    workspace = Path(args.workspace or Path.cwd()).resolve()
    return SimpleHarnessEngine(
        workspace,
        agy_timeout_seconds=args.agy_timeout_seconds,
        claude_timeout_seconds=args.claude_timeout_seconds,
    )


def _print(value) -> None:
    if value is None:
        payload = {"phase": "NO_ROUND"}
    elif hasattr(value, "__dataclass_fields__"):
        payload = asdict(value)
        if hasattr(value, "review_generation"):
            payload["review_generation"] = value.review_generation
    else:
        payload = value
    print(json.dumps(payload, sort_keys=True, indent=2))


def _print_task_state(engine, task_id: str, state) -> None:
    """Expose pending TO observations without changing ordinary state output."""
    warning = engine._config(task_id).get("safety_warning")
    if warning is None:
        _print(state)
        return
    payload = asdict(state) if hasattr(state, "__dataclass_fields__") else state
    if hasattr(state, "review_generation"):
        payload["review_generation"] = state.review_generation
    _print({"state": payload, "safety_warning": warning})


def _decision_from(item: dict) -> FindingDecision:
    return FindingDecision(
        finding_id=item["finding_id"],
        disposition=item["disposition"],
        blocking=item["blocking"],
        evidence_refs=tuple(item.get("evidence_refs", [])),
        duplicate_of=item.get("duplicate_of"),
        rationale=item.get("rationale"),
        closure_criterion=item.get("closure_criterion"),
    )


def _load_decision(path: str) -> tuple[FindingDecision, ...]:
    if not path:
        raise EngineExecutionError("--decision-file is required")
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict) or set(value) != {"decisions"}:
        raise EngineExecutionError("decision file must contain only decisions")
    try:
        decisions = tuple(_decision_from(item) for item in value["decisions"])
    except (KeyError, TypeError) as exc:
        raise EngineExecutionError("decision rows are invalid") from exc
    return decisions


def _load_review(path: str) -> dict:
    if not path:
        raise EngineExecutionError("--review-file is required")
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise EngineExecutionError("review file must contain one review object")
    return value


def _load_reframe(path: str) -> tuple[str, dict[str, str]]:
    if not path:
        raise EngineExecutionError("--reframe-file is required")
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict) or set(value) != {"directive", "finding_outcomes"}:
        raise EngineExecutionError(
            "reframe file must contain only directive and finding_outcomes"
        )
    directive = value["directive"]
    outcomes = value["finding_outcomes"]
    if (
        not isinstance(directive, str)
        or not directive.strip()
        or not isinstance(outcomes, dict)
        or any(
            not isinstance(key, str)
            or not key.strip()
            or not isinstance(outcome, str)
            or not outcome.strip()
            for key, outcome in outcomes.items()
        )
    ):
        raise EngineExecutionError("reframe directive or finding outcomes are invalid")
    return directive.strip(), {
        key: outcomes[key].strip() for key in sorted(outcomes)
    }


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "preflight":
            result = {
                "agy": shutil.which("agy"),
                "claude_review": "ROOT_COLLABORATION",
                "external_gemini_review": False,
            }
            _print(result)
            return 0 if result["agy"] else 1
        engine = _engine(args)
        if args.command == "refresh-task-sources":
            _print(engine.refresh_task_sources(args.task_id,
                user_intent_path=args.user_intent_path, root_dispatch_path=args.root_dispatch_path))
        elif args.command == "init":
            _print(engine.init_task(
                args.task_id, goal=args.goal,
                scopes=tuple(item.strip() for item in args.scope.split(",") if item.strip()),
                requirements_path=args.requirements_path,
                user_intent_path=args.user_intent_path,
                root_dispatch_path=args.root_dispatch_path,
                latest_checkpoint=True,
                candidate_identity_algorithm=args.candidate_identity_algorithm,
                external_read_only_dirs=tuple(args.external_read_only_dir),
                local_db=args.local_db, local_db_write=args.local_db_write,
                local_db_python=args.local_db_python,
                flutter_sdk=args.flutter_sdk,
                native_sandbox=args.native_sandbox,
                agy_model=args.agy_model,
            ))
        elif args.command in {"run", "resume", "repair"}:
            _print_task_state(engine, args.task_id, engine.run(args.task_id, new_conversation=args.new_conversation,
                local_db=args.local_db, local_db_write=args.local_db_write,
                local_db_python=args.local_db_python, flutter_sdk=args.flutter_sdk,
                interrupted_attempt=getattr(args, "continue_interrupted_attempt", None),
                expected_round=getattr(args, "expected_round", None),
                expected_revision=getattr(args, "expected_revision", None),
                expected_conversation=getattr(args, "expected_conversation", None)))
        elif args.command in {"record-loop", "handoff-claude"}:
            options = dict(expected_round=args.expected_round, expected_revision=args.expected_revision,
                candidate_digest=args.candidate_digest)
            if args.command == "record-loop":
                payload = json.loads(Path(args.decision_file).read_text())
                if not isinstance(payload, dict) or set(payload) != {"failures", "progress"}:
                    raise EngineExecutionError("loop decision file must contain only failures and progress")
                _print(engine.record_loop(args.task_id, failures=payload["failures"], progress=payload["progress"], **options))
            else:
                _print(engine.handoff_claude(args.task_id, **options))
        elif args.command == "migrate-checkpoint":
            _print(engine.migrate_checkpoint(args.task_id, expected_round=args.expected_round,
                expected_revision=args.expected_revision, live_workspace_digest=args.live_workspace_digest))
        elif args.command == "review-context":
            _print(engine.review_context(args.task_id))
        elif args.command == "check-detail":
            _print(engine.check_detail(args.task_id, check_id=args.check_id, stream=args.stream))
        elif args.command == "check":
            result = engine.check(args.task_id, argv=json.loads(args.argv_json), case_ids=args.case_id)
            _print(engine.project_check(args.task_id, result.current_checks[-1]))
            return 0 if result.current_checks[-1]['returncode'] == 0 else 1
        elif args.command == "abandon-check":
            _print(engine.abandon_check(args.task_id, expected_round=args.expected_round,
                expected_revision=args.expected_revision, expected_attempt=args.expected_attempt,
                expected_candidate_digest=args.expected_candidate_digest,
                external_quiescence_confirmed=args.external_quiescence_confirmed))
        elif args.command == "recover-generated":
            _print(engine.recover_generated(args.task_id, paths=tuple(args.path),
                expected_round=args.expected_round, expected_revision=args.expected_revision,
                provider_generated_confirmed=args.provider_generated_confirmed,
                root_recovery_exception=args.root_recovery_exception))
        elif args.command == "resolve-safety-warning":
            _print(engine.resolve_safety_warning(args.task_id, decision=args.decision, reason=args.reason))
        elif args.command == "approve-finalize-retry":
            _print(engine.approve_finalize_retry(args.task_id,
                conversation_id=args.conversation_id, candidate_digest=args.candidate_digest,
                additional_attempts=args.additional_attempts, cause_resolution=args.cause_resolution))
        elif args.command == "prepare-repair":
            _print(engine.prepare_repair(
                args.task_id, predecessor_digest=args.predecessor_digest,
            ))
        elif args.command == "status":
            _print_task_state(engine, args.task_id, engine.status(args.task_id))
        elif args.command == "prepare-handoff":
            _print(engine.prepare_handoff(
                args.task_id, expected_round=args.expected_round,
                expected_revision=args.expected_revision,
                expected_conversation=args.expected_conversation,
                predecessor_digest=args.predecessor_digest,
                live_workspace_digest=args.live_workspace_digest,
            ))
        elif args.command == "reframe":
            directive, outcomes = _load_reframe(args.reframe_file)
            _print(engine.reframe(
                args.task_id,
                directive=directive,
                finding_outcomes=outcomes,
                abandoned_registry_path=args.abandoned_registry,
                abandoned_registry_digest=args.abandoned_registry_digest,
                abandoned_unit_id=args.abandoned_unit_id,
                abandoned_pid=args.abandoned_pid,
                abandoned_start_identity=args.abandoned_start_identity,
            ))
        elif args.command == "reconcile-dead-provider":
            _print(engine.reconcile_dead_provider(args.task_id))
        elif args.command == "watch":
            from claude_agy_teamwork.execution_unit import PosixProcessObserver
            from claude_agy_teamwork.provider_watch import watch
            _print(watch(engine, args.task_id, observer=PosixProcessObserver(),
                interval_seconds=args.interval_seconds, no_progress_seconds=args.no_progress_seconds,
                no_progress_reported=args.no_progress_reported, max_seconds=args.max_seconds,
                start_grace_seconds=args.start_grace_seconds))
        elif args.command == "abandon-provider":
            _print(engine.abandon_provider(
                args.task_id, expected_round=args.expected_round,
                expected_revision=args.expected_revision,
                expected_conversation=args.expected_conversation,
                abandoned_registry_path=args.abandoned_registry,
                abandoned_registry_digest=args.abandoned_registry_digest,
                abandoned_unit_id=args.abandoned_unit_id,
                abandoned_pid=args.abandoned_pid,
                abandoned_start_identity=args.abandoned_start_identity,
            ))
        elif args.command == "decide":
            decisions = _load_decision(args.decision_file)
            _print(engine.decide(args.task_id, decisions=decisions))
        elif args.command == "import-review":
            _print(engine.import_review(
                args.task_id,
                review=_load_review(args.review_file),
            ))
        elif args.command == "withdraw-finish":
            _print(engine.withdraw_finish(args.task_id, provider_evidence=Path(args.provider_evidence),
                expected_round=args.expected_round, expected_revision=args.expected_revision,
                conversation_id=args.conversation_id, expected_finish_step=args.expected_finish_step,
                candidate_digest=args.candidate_digest))
        elif args.command == "recover-finish":
            _print(engine.recover_finish(args.task_id,
                provider_evidence=Path(args.provider_evidence),
                root_recovery_exception=args.root_recovery_exception,
                current_candidate_review=_load_review(args.current_candidate_review) if args.current_candidate_review else None,
                provider_stream=Path(args.provider_stream) if args.provider_stream else None))
        elif args.command == "audit":
            _print(engine.audit(args.task_id))
        elif args.command in {"reopen", "admit"}:
            decisions = _load_decision(args.decision_file) if args.decision_file else ()
            _print(engine.reopen(args.task_id, decisions=decisions))
        return 0
    except (EngineExecutionError, RoundStateError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"claude-agy-teamwork: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
