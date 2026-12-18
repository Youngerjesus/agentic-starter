"""Bounded WORK invocation and candidate production orchestration."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import uuid
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Optional

from codex_agy_teamwork.capability_session import CapabilitySession, active_capabilities
from codex_agy_teamwork.flutter_sdk import FlutterSDKError, grants as flutter_grants

from codex_agy_teamwork.provider_runtime import (
    build_agy_argv, AGY_DEFAULT_MODEL, AGY_SONNET_MODEL,
    AGY_SONNET_MEDIUM_MODEL, AGY_SUPPORTED_MODELS,
)
from codex_agy_teamwork.round_state import RoundState, RoundStateError
from codex_agy_teamwork.input_isolation import InputIsolationError, read_only_root_rules, require_darwin_sandbox, validate_read_only_root
from codex_agy_teamwork.current_checkpoint import predecessor_state
from codex_agy_teamwork.workflow import FrozenSubmission, SafetyDecisionPending, SimpleHarnessWorkflow


from codex_agy_teamwork.finish_currentness import require_finish_candidate_current
from codex_agy_teamwork.completion_storage import CompletionRecorder
from codex_agy_teamwork.engine_contracts import EngineExecutionError, AgyExecutionResult, ConversationObserver

class ProductionRunner:
    def __init__(self, engine):
        self.engine = engine

    def _run_locked(self, task_id: str, *, new_conversation: bool = False,
                    interrupted_attempt: Optional[str] = None,
                    expected_round: Optional[int] = None,
                    expected_revision: Optional[int] = None,
                    expected_conversation: Optional[str] = None) -> RoundState:
        config = self.engine._config(task_id)
        if config.get("safety_warning") is not None:
            current = self.engine._status_unchecked(task_id)
            if current is None:
                raise EngineExecutionError("TO warning has no bound round")
            return current
        config = self.engine._guard_agy_work(task_id)
        live_workspace = self.engine._require_canonical_workspace(config)
        self.engine._note_out_of_scope(task_id, live_workspace, tuple(config["scopes"]))
        self.engine._ensure_workspace_repository_boundary(config, live_workspace)
        previous = self.engine._status_unchecked(task_id)
        if interrupted_attempt is not None:
            if new_conversation:
                raise EngineExecutionError("interrupted continuation must reuse the same conversation")
            self.engine._validate_interrupted_continuation(
                task_id, config, previous, live_workspace, interrupted_attempt,
                expected_round, expected_revision, expected_conversation)
        elif any(value is not None for value in (expected_round, expected_revision, expected_conversation)):
            raise EngineExecutionError("interrupted continuation binding requires an attempt")
        handoff_origin: Optional[str] = None
        # Historical abandonment is never proof of current quiescence. Legacy
        # tasks have no checkpoint guard, so explicitly recheck this recovery path.
        if ("current_round" not in config and previous is not None
            and previous.phase == "PRODUCING"
            and any((self.engine._task_dir(task_id) / "provider-evidence").glob(
                "work-*/execution-unit/execution-unit-abandonment.json"
            ))):
            if previous.active_operation is not None:
                raise EngineExecutionError("abandoned producer resume rejects an active operation")
            self.engine._assert_handoff_quiescent(task_id, live_workspace)
        if 'current_round' in config:
            if previous is not None and previous.active_operation is not None:
                operation = previous.active_operation
                retryable_finalize = (
                    previous.phase == "FROZEN" and previous.finish is None
                    and previous.finalize_failures < previous.finalize_retry_limit
                    and operation.kind == "FINALIZE_ONLY" and operation.status == "FAILED"
                )
                acknowledged_legacy_finalizer = (previous.phase == 'FROZEN'
                    and previous.finish is None and operation.kind == 'FINALIZE_ONLY'
                    and operation.status == 'ACKED')
                if not (retryable_finalize or acknowledged_legacy_finalizer):
                    raise EngineExecutionError('current operation is active or its outcome is unknown')
            self.engine._assert_handoff_quiescent(task_id, live_workspace)
        if previous is not None and previous.production_handoff is not None and previous.phase == "PRODUCING":
            if previous.active_operation is not None:
                raise EngineExecutionError("handoff start outcome is unknown; explicit Root recovery required")
            self.engine._validate_production_handoff_lineage(task_id, config, previous)
            self.engine._assert_handoff_quiescent(task_id, live_workspace)
            if (previous.conversation_id is None
                and self.engine._candidate_digest(live_workspace) != previous.production_handoff.live_workspace_digest):
                raise EngineExecutionError("pending handoff live workspace drifted")
        if new_conversation and (
            previous is None
            or previous.phase != "REPAIR_REQUIRED"
            or previous.conversation_id is None
            or (
                previous.active_operation is not None
                and previous.active_operation.status == "RUNNING"
            )
        ):
            raise EngineExecutionError(
                "new conversation requires a settled REPAIR_REQUIRED round"
            )
        if new_conversation:
            handoff_origin = previous.conversation_id  # type: ignore[union-attr]
        elif (
            previous is not None
            and previous.phase == "PRODUCING"
            and previous.round_number > 1
            and previous.handoff_from_conversation_id is not None
        ):
            if previous.latest_basis:
                predecessor = predecessor_state(previous)
            else:
                prior_store = self.engine._store(task_id, previous.round_number - 1)
                if not prior_store.state_path.exists():
                    raise EngineExecutionError("Agy handoff predecessor is missing")
                predecessor = prior_store.load()
            if (
                predecessor.phase != "REPAIR_REQUIRED"
                or predecessor.conversation_id != previous.handoff_from_conversation_id
                or predecessor.candidate_digest != previous.predecessor_digest
                or config.get("conversation_id") not in {
                    predecessor.conversation_id, previous.conversation_id
                }
            ):
                raise EngineExecutionError("Agy handoff predecessor binding drifted")
            handoff_origin = predecessor.conversation_id
        if previous is None and config.get("conversation_id") is not None:
            raise EngineExecutionError(
                "task conversation exists without recoverable round state"
            )
        if previous is not None and previous.conversation_id is not None and not new_conversation:
            self.engine._bind_task_conversation(
                task_id, previous.conversation_id, replace=handoff_origin is not None
            )
        if previous is not None and previous.phase == "FROZEN":
            return self.engine._resume_frozen(config, previous)
        if previous is not None and previous.phase not in {"PRODUCING", "REPAIR_REQUIRED"}:
            raise EngineExecutionError(
                f"latest round is {previous.phase}; record its decision before another run"
            )
        recovery_of: tuple[str, ...] = ()
        if interrupted_attempt is None and previous is not None and previous.phase == "PRODUCING":
            pending, escalations = self.engine.handoff.recovery_continuation_plan(
                task_id, previous.round_number)
            if escalations:
                raise EngineExecutionError(
                    "the automatic recovery continuation also stopped without settlement and stays "
                    "abandoned; it is not retried automatically: "
                    + ", ".join(str(path) for path in escalations))
            recovery_of = tuple(str(path) for path in pending)
        round_number = (
            1
            if previous is None
            else previous.round_number
            if previous.phase == "PRODUCING"
            else previous.round_number + 1
        )
        round_dir = self.engine._task_dir(task_id) / "rounds" / f"round-{round_number}"
        if previous is None:
            predecessor_digest = None
            conversation_id = None
            handoff_from_conversation_id = None
            carried = ()
            carried_obligations = ()
            completed = ()
        elif previous.phase == "PRODUCING":
            predecessor_digest = previous.predecessor_digest
            conversation_id = previous.conversation_id
            handoff_from_conversation_id = previous.handoff_from_conversation_id
            carried = previous.open_blocking_findings
            carried_obligations = previous.repair_obligations
            completed = previous.completed_review_digests
        else:
            if previous.candidate_path is None:
                raise EngineExecutionError("repair predecessor candidate is missing")
            predecessor_path = self.engine._require_round_snapshot(
                task_id, previous.round_number, Path(previous.candidate_path)
            )
            predecessor_identity = self.engine._candidate_digest(predecessor_path)
            live_identity = self.engine._candidate_digest(live_workspace)
            if predecessor_identity != previous.candidate_digest or live_identity != previous.candidate_digest:
                raise EngineExecutionError(
                    "repair workspace does not match its predecessor snapshot"
                )
            predecessor_digest = previous.candidate_digest
            conversation_id = None if new_conversation else previous.conversation_id
            handoff_from_conversation_id = handoff_origin
            carried = previous.open_blocking_findings
            carried_obligations = previous.repair_obligations
            completed = previous.completed_review_digests
        from codex_agy_teamwork.round_state import obligation_packet
        goal = config["goal"]
        if handoff_origin is not None:
            goal += (
                "\nConversation handoff: continue this task in the existing canonical "
                "workspace. Inspect its current candidate against the accepted goal and "
                "the admitted repair obligations below. Prior child verdicts do not count "
                "for this invocation; continue through the native Boost workflow."
            )
        store = self.engine._store(task_id, round_number)
        reframe = None
        if previous is not None and previous.phase == "PRODUCING":
            try:
                reframe = store.read_production_reframe_for_producer(
                    task_id=task_id,
                    goal_digest=hashlib.sha256(
                        config["goal"].encode("utf-8")
                    ).hexdigest(),
                    canonical_workspace_path=config["canonical_workspace_path"],
                    workspace_identity=config["workspace_identity"],
                )
            except RoundStateError as exc:
                raise EngineExecutionError(str(exc)) from exc
        if reframe is not None:
            goal += (
                "\nRoot production reframe directive (supersedes prior mechanism "
                "prescriptions, but does not resolve findings):\n"
                + reframe["directive"]
                + "\nRequired admitted finding outcomes (outcomes only):\n"
                + json.dumps(
                    reframe["finding_outcomes"],
                    sort_keys=True,
                    ensure_ascii=False,
                )
            )
        elif carried:
            goal += "\nRepair only these admitted blocking obligations:\n" + json.dumps(
                [obligation_packet(item) if 'current_round' in config else asdict(item) for item in carried_obligations],
                sort_keys=True,
                ensure_ascii=False,
            )

        if reframe is not None and 'current_round' in config:
            goal += "\nOpen cause groups and every reproduction case (closure criteria remain binding):\n" + json.dumps(
                [obligation_packet(item) for item in carried_obligations], ensure_ascii=False)

        def producer(prompt: str, expected_conversation: Optional[str]) -> FrozenSubmission:
            if 'current_round' in config:
                self.engine._activate_current_round(task_id, store.load())
            source_before = self.engine._source_scope_digest(
                self.engine.workspace, tuple(config["scopes"])
            )
            if (previous is not None and previous.production_handoff is not None
                and expected_conversation is None):
                store.reserve_handoff_start()
            binding_receipt = {}
            def observe_conversation(observed):
                nonlocal binding_receipt
                binding_receipt = {}
                if handoff_origin is not None:
                    self.engine._bind_handoff_observation(task_id, store, observed, handoff_origin, receipt=binding_receipt)
                else:
                    self.engine._bind_observed_conversation(task_id, store, observed, receipt=binding_receipt)
            if recovery_of:
                # The single automatic continuation is consumed before dispatch,
                # so a failed or killed continuation is never retried.
                from codex_agy_teamwork.engine_handoff import RECOVERY_CONTINUATION_PROMPT
                self.engine.handoff.claim_recovery_continuation(task_id, recovery_of, store.load())
                prompt = RECOVERY_CONTINUATION_PROMPT + prompt
            try:
                executor = self.engine._execute_agy if interrupted_attempt is not None else self.engine.agy_executor
                result = executor(
                    "WORK",
                    prompt,
                    live_workspace,
                    expected_conversation,
                    observe_conversation,
                    **({"interrupted_attempt": interrupted_attempt,
                        "interrupted_binding": (expected_round, expected_revision, expected_conversation)}
                       if interrupted_attempt is not None else {}),
                    **({"recovery_of": recovery_of} if recovery_of else {}),
                )
            except Exception as provider_failure:
                if getattr(provider_failure, 'acquisition_valid', None) is False:
                    try:
                        self.engine._restore_observed_conversation(task_id, store, binding_receipt)
                    except BaseException as reconciliation_error:
                        provider_failure.add_note('binding reconciliation failed: ' + type(reconciliation_error).__name__ + ': ' + str(reconciliation_error))
                # Preserve the original provider failure; host drift is reported
                # separately and must never rewrite the terminal outcome.
                try:
                    if self.engine._source_scope_digest(self.engine.workspace, tuple(config["scopes"])) != source_before:
                        self.engine._record_warning(task_id, ["host source changed outside canonical workspace; historical diff unavailable"], store.load())
                except Exception as diagnostic_error:
                    try:
                        self.engine._append_diagnostic(task_id, "host warning observation/storage failed: " + type(diagnostic_error).__name__)
                    except Exception:
                        pass
                raise
            warnings = []
            source_after = self.engine._source_scope_digest(self.engine.workspace, tuple(config["scopes"]))
            if source_after != source_before:
                warnings.append("host source changed outside canonical workspace: "
                    + str(self.engine.workspace) + "; before=" + source_before + "; current=" + source_after
                    + "; historical diff unavailable; user files preserved")
            if previous is not None and previous.production_handoff is not None:
                observed_state = store.load()
                if (observed_state.active_operation is not None
                    or observed_state.conversation_id != result.conversation_id):
                    raise EngineExecutionError("handoff successor init was not durably observed")
            if expected_conversation is not None and result.conversation_id != expected_conversation:
                raise EngineExecutionError("repair changed the Agy conversation")
            if handoff_origin is not None and result.conversation_id == handoff_origin:
                raise EngineExecutionError("new Agy conversation reused predecessor identity")
            if result.finish is None:
                raise EngineExecutionError(
                    "Agy current WORK finish is required before candidate publication"
                )
            try:
                result.finish.validate()
            except RoundStateError as exc:
                raise EngineExecutionError("Agy current WORK finish is invalid") from exc
            snapshot_path, snapshot_digest = self.engine._publish_snapshot(
                live_workspace, round_dir / "snapshots", tuple(config["scopes"]),
                identity_root="candidate", warnings=warnings,
            )
            if predecessor_digest is not None and snapshot_digest == predecessor_digest:
                self.engine._append_diagnostic(task_id, "candidate unchanged from predecessor; fresh CRO review required")
            if warnings:
                self.engine._record_warning(task_id, warnings, store.load(), candidate_path=snapshot_path,
                    candidate_digest=snapshot_digest, finish=result.finish)
                raise SafetyDecisionPending()
            return FrozenSubmission(
                str(snapshot_path), snapshot_digest,
                result.conversation_id, result.finish,
            )

        workflow = SimpleHarnessWorkflow(producer=producer)
        scope_digest = hashlib.sha256(
            json.dumps(config["scopes"], separators=(",", ":")).encode()
        ).hexdigest()
        return workflow.produce(
            store=self.engine._store(task_id, round_number), goal=goal,
            scope_digest=scope_digest, predecessor_digest=predecessor_digest,
            conversation_id=conversation_id, carried_blocking_findings=carried,
            carried_repair_obligations=carried_obligations,
            completed_review_digests=completed,
            requirements_path=config.get("requirements_path"),
            task_source_paths=config.get("task_source_paths"),
            scopes=tuple(config["scopes"]),
            handoff_from_conversation_id=handoff_from_conversation_id,
            latest_basis=(previous.latest_basis if previous and previous.phase == 'PRODUCING' else
                self.engine._make_latest_basis(config, previous, round_number=round_number))
                if 'current_round' in config else None,
        )


    def _completed_native_recovery_refs(self, outcomes, current, config, cwd):
        """Recognize settled restart receipts without reviving interrupted attempts."""
        completed_recovery_refs = set()
        for path, prior in outcomes.items():
            references = prior.get("native_prior_refs")
            if (prior.get("execution_mode") != "native-boost" or prior.get("settled") is not True
                or not isinstance(prior.get("finish"), dict) or prior.get("task_id") != config.get("task_id")
                or not isinstance(references, list) or len(references) != 1):
                continue
            reference = references[0]
            if not isinstance(reference, str):
                continue
            original_path = Path(reference) / "outcome.json"
            original = outcomes.get(original_path)
            if (reference != str(cwd.parent / "provider-evidence" / Path(reference).name)
                or original is None or original.get("execution_mode") != "native-boost"
                or original.get("settled") is not False or original.get("finish") is not None
                or original.get("task_id") != config.get("task_id")
                or original.get("round_number") != prior.get("round_number")
                or not isinstance(prior.get("conversation_id"), str)):
                continue
            try:
                from codex_agy_teamwork.provider_runtime import require_completed_interrupted_native_boost
                require_completed_interrupted_native_boost(
                    (original_path.parent / "agy.stdout.ndjson").read_text(encoding="utf-8"),
                    (path.parent / "agy.stdout.ndjson").read_text(encoding="utf-8"),
                    prior["conversation_id"], prior["finish"],
                    withdrawn_at=prior.get("finish_disposition", {}).get("withdrawn_at"),
                    completed_round=(current is not None and type(prior.get("round_number")) is int
                                     and prior["round_number"] < current.round_number))
            except (OSError, ValueError, TypeError, KeyError):
                continue
            completed_recovery_refs.add(reference)
        return completed_recovery_refs

    def _native_invocation_history(self, config, cwd, conversation_id, interrupted_attempt):
        """Select task-local continuation history and validate withdrawal bindings."""
        native_prior_refs = []
        native_prior_streams = []
        interrupted_prior_stream = None
        withdrawn_finish_steps = {}
        production_epoch_started_at = None
        for attempt in (cwd.parent / "provider-evidence").glob("work-*"):
            if not (attempt / "outcome.json").is_file():
                # Historical Root-approved orphan abandonment predates native
                # outcomes. The existing handoff validator verifies its exact
                # ACTIVE registry/receipt binding and fresh process absence.
                if (attempt / "execution-unit/execution-unit-abandonment.json").is_file():
                    self.engine._assert_handoff_quiescent(config["task_id"], cwd)
                else:
                    raise EngineExecutionError("interrupted Agy invocation requires explicit operational recovery before redispatch")
        current = self.engine._status_unchecked(config["task_id"]) if config.get("task_id") else None
        attempts = {}
        outcomes = {
            path: json.loads(path.read_text(encoding="utf-8"))
            for path in (cwd.parent / "provider-evidence").glob("work-*/outcome.json")
        }
        completed_recovery_refs = self._completed_native_recovery_refs(
            outcomes, current, config, cwd)
        dead = self.engine.handoff.dead_streamless_attempts(config["task_id"]) if config.get("task_id") else {}
        for path, prior in outcomes.items():
            if prior.get("execution_mode") == "native-boost" and prior.get("settled") is not True:
                if str(path.parent) in completed_recovery_refs:
                    continue
                if path.parent.resolve() in dead:
                    # An abandoned or streamless closed dead attempt is
                    # historical evidence, not a pending invocation; a fresh
                    # WORK starts after a current full quiescence proof.
                    self.engine._assert_handoff_quiescent(config["task_id"], cwd)
                    continue
                if interrupted_attempt is None or path.parent.name != interrupted_attempt:
                    raise EngineExecutionError("interrupted native Boost invocation requires explicit operational recovery before redispatch")
                interrupted_prior_stream = (path.parent / "agy.stdout.ndjson").read_text(encoding="utf-8")
                native_prior_refs.append(str(path.parent))
                native_prior_streams.append(interrupted_prior_stream)
                continue
            if (prior.get("execution_mode") == "native-boost"
                and prior.get("conversation_id") == conversation_id
                and prior.get("round_number") == (current.round_number if current else None)):
                attempts[str(path.parent)] = prior
        referenced = {reference for prior in attempts.values() for reference in prior.get("native_prior_refs", [])}
        for reference, prior in attempts.items():
            if current is not None and reference not in referenced and prior.get("finish") is not None and prior.get("finish_disposition", {}).get("state") != "withdrawn":
                raise EngineExecutionError("existing finish requires recover-finish or explicit withdraw-finish before production")
        pending = [reference for reference, prior in attempts.items() if (prior.get("finish") is None or prior.get("finish_disposition", {}).get("state") == "withdrawn") and reference not in referenced]
        if len(pending) > 1:
            raise EngineExecutionError("native Boost continuation has ambiguous pending invocation evidence")
        if pending:
            if interrupted_prior_stream is not None:
                raise EngineExecutionError("interrupted continuation has another pending native invocation")
            # Only the disposition consumed at this dispatch binds the live
            # candidate. Historical withdrawn epochs legitimately precede
            # later production and must retain their original bindings.
            resume_disposition = attempts[pending[0]].get("finish_disposition")
            if resume_disposition is not None and (
                    current is None
                    or type(resume_disposition.get("revision")) is not int
                    or resume_disposition["revision"] != current.revision
                    or resume_disposition.get("candidate_digest") != self.engine._candidate_digest(cwd)
                    or resume_disposition.get("source_scope_digest") != self.engine._source_scope_digest(cwd, tuple(config["scopes"]))):
                raise EngineExecutionError("native withdrawn finish no longer binds current revision/candidate/source")
            native_prior_refs = [*attempts[pending[0]].get("native_prior_refs", []), pending[0]]
            withdrawn_finish_steps = {int(k):v for k,v in attempts[pending[0]].get("withdrawn_finish_steps", {}).items()}
            production_epoch_started_at = attempts[pending[0]].get("production_epoch_started_at")
            for number, reference in enumerate(native_prior_refs):
                prior_outcome = json.loads((Path(reference) / "outcome.json").read_text())
                disposition = prior_outcome.get("finish_disposition")
                if disposition is not None:
                    if (disposition.get("state") != "withdrawn" or disposition.get("provider_evidence") != reference
                            or disposition.get("task_id") != config.get("task_id")
                            or disposition.get("round_number") != current.round_number
                            or disposition.get("conversation_id") != conversation_id
                            or type(disposition.get("finish_step")) is not int):
                        raise EngineExecutionError("native withdrawn finish binding is invalid")
                    withdrawn_finish_steps[number] = disposition["finish_step"]
                    production_epoch_started_at = disposition["withdrawn_at"]
                path = Path(reference)
                if path.parent != cwd.parent / "provider-evidence" or not path.name.startswith("work-"):
                    raise EngineExecutionError("native Boost continuation evidence escapes this task")
                native_prior_streams.append((path / "agy.stdout.ndjson").read_text(encoding="utf-8"))
        return (native_prior_refs, native_prior_streams, interrupted_prior_stream,
                withdrawn_finish_steps, production_epoch_started_at)

    def _execute_agy(self, kind: str, prompt: str, cwd: Path,
                     conversation_id: Optional[str],
                     conversation_observer: ConversationObserver,
                     *, interrupted_attempt: Optional[str] = None,
                     interrupted_binding: Optional[tuple[int, int, str]] = None,
                     recovery_of: tuple[str, ...] = ()) -> AgyExecutionResult:
        from codex_agy_teamwork import engine as engine_api
        if recovery_of and (kind != "WORK" or interrupted_attempt is not None):
            raise EngineExecutionError("recovery continuation requires a fresh WORK dispatch")
        executable = shutil.which("agy")
        if executable is None:
            raise EngineExecutionError("Agy executable is unavailable")
        controls_dir = self.engine._ensure_controls_dir(cwd.parent / "controls")
        config_path = cwd.parent / "task.json"
        config = json.loads(config_path.read_text())
        interrupted_stop_time = None
        if interrupted_attempt is not None:
            if kind != "WORK" or interrupted_binding is None or len(interrupted_binding) != 3:
                raise EngineExecutionError("interrupted continuation requires a bound WORK resume")
            interrupted_stop_time = self.engine._validate_interrupted_continuation(
                config["task_id"], config, self.engine._status_unchecked(config["task_id"]), cwd,
                interrupted_attempt, *interrupted_binding)
            if conversation_id != interrupted_binding[2]:
                raise EngineExecutionError("interrupted continuation parent conversation binding changed")
        elif interrupted_binding is not None:
            raise EngineExecutionError("interrupted continuation binding requires an attempt")

        native_sandbox = config.get('native_sandbox', 'on')
        if native_sandbox not in {'on', 'off'}:
            raise EngineExecutionError('task native sandbox setting is invalid')
        if config.get('flutter_sdk') is not None and kind == 'WORK':
            try:
                executable = engine_api.trusted_host_executable('agy', cwd)
            except FlutterSDKError as exc:
                raise EngineExecutionError(str(exc)) from exc
        if config.get("orchestration_owner", "AGY") != "AGY":
            raise EngineExecutionError("Codex owns this task; Agy redispatch is forbidden")
        model = config.get("agy_model", AGY_DEFAULT_MODEL)
        if model not in AGY_SUPPORTED_MODELS:
            raise EngineExecutionError("invalid persisted Agy model")
        # Missing model state is not an explicit selection. Adopt the current
        # default at the next authorized dispatch.
        external_roots = tuple(Path(raw) for raw in config.get("external_read_only_dirs", []))
        profile = None
        if external_roots:
            try:
                require_darwin_sandbox()
                for root in external_roots:
                    validate_read_only_root(root)
                profile = "(version 1)\n(allow default)\n" + read_only_root_rules(external_roots)
            except (OSError, InputIsolationError) as exc:
                raise EngineExecutionError(str(exc)) from exc
        if "agy_model" not in config:
            config["agy_model"] = model
            self.engine._atomic_json(config_path, config)
        options = config.get("local_db")
        sdk_binding = config.get('flutter_sdk') if kind == 'WORK' else None
        if native_sandbox == 'off':
            prompt += ('\nNATIVE TERMINAL SANDBOX: This task was initialized with its terminal sandbox setting OFF. '
                       'Native Boost children inherit the parent setting. Keep the same task scope and tool permission rules; '
                       'the OS will not enforce the private-file boundary for terminal commands.')
        if sdk_binding is not None:
            try:
                if engine_api.discover_flutter_sdk(cwd, executable=Path(sdk_binding['root']) / 'bin/flutter') != sdk_binding:
                    raise EngineExecutionError('bound Flutter SDK changed before WORK')
            except (FlutterSDKError, KeyError, TypeError) as exc:
                raise EngineExecutionError('bound Flutter SDK is unavailable or changed') from exc
            pub_cache = str((Path(controls_dir) / 'flutter-pub-cache').absolute())
            prompt += ("\nFLUTTER SDK CAPABILITY: The task-owned Flutter SDK runtime is " + str(cwd.parent / 'flutter-sdk-runtime')
                       + ". It retains real Git metadata from the verified host SDK. Use flutter and dart from PATH for builds and tests. "
                       "Read only this SDK tree; writes are allowed only under its bin/cache. Build outputs and .dart_tool "
                       "belong inside the canonical workspace. PUB_CACHE is task-owned at the absolute path "
                       + pub_cache + ". In every native child export exactly PUB_CACHE=" + pub_cache
                       + "; never use a relative PUB_CACHE path. "
                       "Pass this exact exception to native children. "
                       "Do not install or alter the SDK or read other host source, configuration, or credentials.")
        prompt += "\nMODEL ROUTING: Native Boost agents use Model inherit and Workspace inherit. Explicit child model overrides are prohibited. Preserve the selected parent model after continuation."
        if options is not None and kind == "WORK":
            prompt += "\nLOCAL DATABASE CAPABILITY: Use MCP ServerName mpdb_db ToolName query with only {sql: SQL}. The named database is " + options["database"] + ("; bounded writes explicitly enabled." if options["write"] else "; read only.")
            prompt += " The task MCP belongs to this native project. DB-dependent agents must have native MCP inheritance; if a native agent lacks the tool, perform the bounded DB query in the parent and pass its result, never invent access. Review queries are read only. Do not read connection configuration, credentials or execute candidate code on the host."
        native_prior_refs = []
        native_prior_streams = []
        interrupted_prior_stream = None
        withdrawn_finish_steps = {}
        production_epoch_started_at = None
        if kind == "WORK":
            (native_prior_refs, native_prior_streams, interrupted_prior_stream,
             withdrawn_finish_steps, production_epoch_started_at) = self._native_invocation_history(
                config, cwd, conversation_id, interrupted_attempt)
        continuation_instruction = (
            "Continue the EXISTING native Boost task in this same conversation. Do not invoke /boost again or start a replacement producer. "
            "Complete the accepted work using provider-managed delegation as needed. Verify the candidate and parent-owned background tasks, "
            "then submit the current structured parent finish with acknowledged completion. The Harness never inspects child execution records. "
            "If a server restart or stopped task interrupted the pipeline, report it; do not fabricate completion or revive producers automatically.\n\n"
        )
        if native_prior_streams:
            from codex_agy_teamwork.provider_runtime import combine_native_boost_streams, require_native_boost_messages_safe, _recoverable_agy_error
            if interrupted_prior_stream is None:
                prior_stream = combine_native_boost_streams(native_prior_streams[:-1], native_prior_streams[-1], withdrawn_finish_steps=withdrawn_finish_steps, production_epoch_started_at=production_epoch_started_at)
                records = [json.loads(line) for line in prior_stream.splitlines()]
                terminal = records[-1].get("result", {})
                try:
                    require_native_boost_messages_safe(prior_stream)
                    if any(record.get("step_update", {}).get("step_type") == "finish" for record in records) and not withdrawn_finish_steps:
                        raise ValueError("existing parent finish requires recovery rather than native redispatch")
                    if terminal.get("status") != "SUCCESS" and not (terminal.get("status") == "ERROR" and _recoverable_agy_error(terminal.get("error"))):
                        raise ValueError("existing native outcome is not a safe continuation")
                except (ValueError, OSError, KeyError, TypeError) as exc:
                    raise EngineExecutionError("native Boost continuation requires explicit operational recovery of the existing invocation") from exc
            else:
                prompt = (
                    "The previous provider invocation stopped before completion and was explicitly cleared for continuation. "
                    "Continue this same parent conversation without /boost. Manage native delegation as needed with Model inherit and Workspace inherit; "
                    "perform current source work, internal review and checks before the current acknowledged parent finish. "
                    "Historical parent finish or partial work cannot substitute for current completion. The Harness does not inspect child transcripts.\n\n"
                ) + prompt
            if interrupted_prior_stream is None:
                prompt = continuation_instruction + prompt
        continuation_count = 0
        while True:
            evidence_root = cwd.parent / "provider-evidence" / f"{kind.lower()}-{uuid.uuid4().hex}"
            finish_observation = {}
            def observe_finish(step_index):
                if finish_observation:
                    return
                finish_observation.update(step_index=step_index,
                    candidate_digest=self.engine._candidate_digest(cwd),
                    source_scope_digest=self.engine._source_scope_digest(cwd, tuple(config.get("scopes", ()))))
                outcome_path = evidence_root / "outcome.json"
                if outcome_path.exists():
                    pending_outcome = json.loads(outcome_path.read_text())
                    pending_outcome["finish_observation"] = dict(finish_observation)
                    self.engine._atomic_json(outcome_path, pending_outcome)
            def observe_validated_conversation(observed):
                conversation_observer(observed)
                # A killed parent must still leave the conversation that its
                # observed finish belongs to for recover-finish to bind.
                outcome_path = evidence_root / "outcome.json"
                if outcome_path.exists():
                    pending_outcome = json.loads(outcome_path.read_text())
                    if pending_outcome.get("conversation_id") is None:
                        pending_outcome["conversation_id"] = observed
                        self.engine._atomic_json(outcome_path, pending_outcome)
            provider_error = None
            recorder = CompletionRecorder(self.engine, evidence_root, cwd)
            def preserve_cleanup(primary, errors):
                if not errors and primary is None:
                    return
                outcome_path = evidence_root / 'outcome.json'
                partial = json.loads(outcome_path.read_text()) if outcome_path.exists() else {}
                partial.update(task_id=config.get('task_id'),
                    capability_cleanup_errors=[type(exc).__name__ + ': ' + str(exc) for exc in errors])
                if primary is not None:
                    if getattr(primary, 'acquisition_valid', None) is False:
                        # An acquisition later invalidated (conflicting init,
                        # malformed tail) must not keep the conversation that
                        # the early validated observation recorded.
                        partial['conversation_id'] = conversation_id
                    partial.update(provider_error=type(primary).__name__ + ': ' + str(primary),
                        provider_errors=list(getattr(primary, 'collection_errors', ())),
                        provider_stream_projection=getattr(primary, 'secured_stdout', None),
                        invocation_started_at=getattr(primary, 'invocation_started_at', partial.get('invocation_started_at')),
                        returncode=getattr(primary, 'returncode', partial.get('returncode')),
                        termination_reason=getattr(primary, 'termination_reason', partial.get('termination_reason')))
                    closure = getattr(primary, 'closure', None)
                    if is_dataclass(closure): partial['closure'] = asdict(closure)
                recorder.save(partial)
            with CapabilitySession(on_cleanup=preserve_cleanup) as stack:
                sdk_access = (stack.enter_context(engine_api.provision_flutter_sdk(
                    sdk_binding, task_id=config['task_id'], workspace=cwd, controls=controls_dir,
                    project_id=options['project_id'] if options is not None else None,
                    manage_project=options is None)) if sdk_binding is not None else None)
                project_id = (stack.enter_context(engine_api.provision(
                    options, task_dir=cwd.parent, workspace=cwd, controls=controls_dir,
                    extra_allow=flutter_grants(sdk_access.runtime_root, cwd, sdk_access.pub_cache_dir)
                    if sdk_access is not None else ()))
                    if options is not None else (sdk_access.project_id if sdk_access else None))
                if kind == "WORK":
                    current = self.engine._status_unchecked(config["task_id"]) if config.get("task_id") else None
                    self.engine._atomic_json(evidence_root / "outcome.json", {
                        "task_id": config.get("task_id"),
                        "round_number": current.round_number if current else None,
                        "conversation_id": conversation_id,
                        "execution_mode": "native-boost",
                        "settled": False,
                        "finish": None,
                        "native_prior_refs": list(native_prior_refs),
                        "withdrawn_finish_steps": withdrawn_finish_steps,
                        "production_epoch_started_at": production_epoch_started_at,
                        **({"recovery_of": list(recovery_of)} if recovery_of else {}),
                    })
                try:
                    result = engine_api.run_agy_process(
                        build_agy_argv(
                            executable, prompt, timeout_seconds=self.engine.agy_timeout_seconds,
                            conversation_id=conversation_id,
                            finalize_only=kind == "FINALIZE", add_dir=controls_dir,
                            additional_dirs=external_roots,
                            project_id=project_id, model=model,
                            flutter_cache_dir=sdk_access.cache_dir if sdk_access else None,
                            flutter_bin_dir=sdk_access.runtime_root / 'bin' if sdk_access else None,
                            flutter_workspace_dir=cwd if sdk_access else None,
                            boost_continuation=bool(native_prior_streams),
                            native_sandbox=native_sandbox == 'on',
                        ),
                        cwd=cwd, evidence_root=evidence_root,
                        hard_timeout_seconds=self.engine.agy_timeout_seconds,
                        on_conversation=None if kind == "WORK" else conversation_observer,
                        on_validated_conversation=observe_validated_conversation if kind == "WORK" else None,
                        on_finish=observe_finish,
                        repository_git_dir=cwd.parent / "workspace.git",
                        local_db_configured=options is not None,
                        sandbox_profile=profile,

                        flutter_sdk_configured=sdk_access is not None,
                        path_prepend=sdk_access.wrapper_dir if sdk_access else None,
                        pub_cache_dir=sdk_access.pub_cache_dir if sdk_access else None,
                        native_prior_streams=native_prior_streams,
                        **({"interrupted_prior_stream": interrupted_prior_stream}
                           if interrupted_prior_stream is not None else {}),
                        **({"interrupted_stop_time": interrupted_stop_time}
                           if interrupted_prior_stream is not None else {}),
                        withdrawn_finish_steps=withdrawn_finish_steps,
                        production_epoch_started_at=production_epoch_started_at,
                    )
                except Exception as exc:
                    provider_error = exc
                    result = getattr(exc, "result", None)
                    if result is None:
                        raise
                pending = json.loads((evidence_root / "outcome.json").read_text()) if (evidence_root / "outcome.json").exists() else {}
                pending.update(conversation_id=result.conversation_id,
                    finish=asdict(result.finish) if is_dataclass(result.finish) else None,
                    invocation_started_at=getattr(result, 'invocation_started_at', None),
                    returncode=getattr(result, 'returncode', None),
                    termination_reason=getattr(result, 'termination_reason', None),
                    finish_observation_source=getattr(result, 'finish_observation_source', None),
                    finish_ack_time=getattr(result, 'finish_ack_time', None),
                    finish_observation=dict(finish_observation), capability_cleanup_pending=True)
                recorder.save(pending)
                if kind == "WORK":
                    if conversation_id is not None:
                        self.engine._require_conversation(result.conversation_id, conversation_id)
                    conversation_observer(result.conversation_id)
                pending_recorder_error = recorder.errors[0] if recorder.errors else None

            if conversation_id is not None:
                self.engine._require_conversation(result.conversation_id, conversation_id)
            task_id = config.get("task_id")
            state = self.engine._status_unchecked(task_id) if task_id else None
            outcome = {
                "task_id": task_id,
                "round_number": state.round_number if state else None,
                "conversation_id": result.conversation_id,
                "settled": provider_error is None or result.finish is not None,
                "capability_cleanup_errors": [type(exc).__name__ + ": " + str(exc) for exc in stack.errors],
                "active_capabilities": list(active_capabilities(config, cwd.parent)),
                "provider_errors": list(getattr(provider_error, "collection_errors", ())),
                "provider_error": type(provider_error).__name__ + ": " + str(provider_error) if provider_error else None,
                "provider_stream_projection": getattr(provider_error, 'secured_stdout', None),
                "closure": asdict(provider_error.closure) if is_dataclass(getattr(provider_error, "closure", None)) else None,
                "finish": asdict(result.finish) if (result.finish is not None and is_dataclass(result.finish)) else None,
                "finish_error": result.finish_error,
                "warnings": list(getattr(result, "warnings", ())),
                "invocation_started_at": getattr(result, "invocation_started_at", None),
                "returncode": getattr(result, "returncode", None),
                "termination_reason": getattr(result, "termination_reason", None),
                "model": model,
                "execution_mode": "native-boost" if kind == "WORK" else "finalize-only",
                "native_prior_refs": list(native_prior_refs),
                    "withdrawn_finish_steps": withdrawn_finish_steps,
                    "production_epoch_started_at": production_epoch_started_at,
                "quota_error": result.quota_error,
                "finish_observation": dict(finish_observation),
                "finish_observation_source": getattr(result, 'finish_observation_source', None),
                "finish_ack_time": getattr(result, 'finish_ack_time', None),
                "capability_cleanup_pending": False,
                "candidate_digest": None,
                "source_scope_digest": None,
                "candidate_capture_error": "capture not completed",
                "source_scope_capture_error": "capture not completed",
            }
            recorder.save(outcome)
            capture_errors = []
            for key, capture in (
                ('candidate', lambda: self.engine._candidate_digest(cwd)),
                ('source_scope', lambda: self.engine._source_scope_digest(cwd, tuple(config.get('scopes', ())))),
            ):
                try:
                    outcome[key + '_digest'] = capture()
                    outcome[key + '_capture_error'] = None
                except Exception as exc:
                    outcome[key + '_capture_error'] = type(exc).__name__ + ': ' + str(exc)
                    capture_errors.append(exc)
                recorder.save(outcome)
            # Stream callbacks may also be delivered late behind a blocked init.
            # Keep their capture time distinct from the actual original finish ACK.
            if result.finish is not None and getattr(result, 'finish_observation_source', None) is not None:
                outcome['finish_currentness_error'] = require_finish_candidate_current(cwd, getattr(result, 'finish_ack_time', None))
                recorder.save(outcome)
            if provider_error is not None:
                # The provider carries the first chronological termination;
                # callback remains a fallback for older explicit envelopes.
                for original in (getattr(provider_error, 'termination_error', None),
                                 getattr(provider_error, 'callback_error', None)):
                    if isinstance(original, BaseException) and not isinstance(original, Exception):
                        raise original
                raise provider_error
            if pending_recorder_error is not None:
                raise pending_recorder_error
            if stack.errors:
                raise stack.errors[0]
            if outcome["active_capabilities"]:
                raise EngineExecutionError("capability cleanup is unresolved: " + "; ".join(outcome["active_capabilities"]))
            if capture_errors:
                raise capture_errors[0]
            if recorder.errors:
                raise recorder.errors[0]
            if outcome.get('finish_currentness_error'):
                raise EngineExecutionError(outcome['finish_currentness_error'])
            if interrupted_prior_stream is not None and result.quota_error is not None:
                raise EngineExecutionError("interrupted continuation quota outcome requires explicit recovery")
            if finish_observation and any(outcome[key] != finish_observation[key] for key in ("candidate_digest", "source_scope_digest")):
                outcome["finish_error"] = "candidate/source changed after observed finish; withdraw finish before production"
                recorder.save(outcome)
                raise EngineExecutionError(outcome["finish_error"])
            if result.quota_error is not None and model in {AGY_SONNET_MODEL, AGY_SONNET_MEDIUM_MODEL}:
                # Preserve current conversation changes made by the streaming observer.
                config = json.loads(config_path.read_text())
                config["agy_model"] = AGY_DEFAULT_MODEL
                config["agy_model_switch"] = {
                    "source": model, "target": AGY_DEFAULT_MODEL,
                    "reason": result.quota_error, "conversation_id": result.conversation_id,
                }
                self.engine._atomic_json(config_path, config)
                print(f"Agy model switched: {model} -> {AGY_DEFAULT_MODEL}; individual quota exhausted. Task Orchestrator: notify the user immediately.", file=sys.stderr, flush=True)
                model = AGY_DEFAULT_MODEL
                if result.finish is None:
                    if not result.retry_safe:
                        raise EngineExecutionError("Agy quota exhausted; fallback selected but parent/tool lifecycle is unresolved. Inspect settled provider evidence before resume or recover-finish; no automatic redispatch.")
                    conversation_id = result.conversation_id
                    native_prior_refs.append(str(evidence_root))
                    if (evidence_root / "agy.stdout.ndjson").is_file():
                        native_prior_streams.append((evidence_root / "agy.stdout.ndjson").read_text(encoding="utf-8"))
                    prompt = continuation_instruction + prompt
                    continue
            if kind == "WORK" and result.finish is None:
                if interrupted_prior_stream is not None:
                    raise EngineExecutionError("interrupted continuation lacks current parent finish and acknowledgement")
                stream_path = evidence_root / "agy.stdout.ndjson"
                if stream_path.is_file() and continuation_count < 3:
                    from codex_agy_teamwork.provider_runtime import combine_native_boost_streams, require_native_boost_messages_safe
                    stream = stream_path.read_text(encoding="utf-8")
                    combined = combine_native_boost_streams(native_prior_streams, stream, withdrawn_finish_steps=withdrawn_finish_steps, production_epoch_started_at=production_epoch_started_at)
                    records = [json.loads(line) for line in combined.splitlines()]
                    try:
                        require_native_boost_messages_safe(combined)
                        if any(record.get("step_update", {}).get("step_type") == "finish" for record in records):
                            raise ValueError("existing parent finish requires recovery rather than native redispatch")
                        messages_safe = True
                    except (ValueError, OSError, KeyError, TypeError):
                        messages_safe = False
                    if records[-1].get("result", {}).get("status") == "SUCCESS" and messages_safe:
                        native_prior_refs.append(str(evidence_root))
                        native_prior_streams.append(stream)
                        conversation_id = result.conversation_id
                        continuation_count += 1
                        prompt = continuation_instruction + prompt
                        continue
                raise EngineExecutionError(
                    "Agy WORK current finish was rejected; inspect provider evidence for recover-finish or substantive repair"
                )
            return AgyExecutionResult(result.finish, result.conversation_id)
