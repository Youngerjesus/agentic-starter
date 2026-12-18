"""Task Orchestrator warning decisions and legacy attestation recovery."""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from claude_agy_teamwork.capability_session import active_capabilities

from claude_agy_teamwork.round_state import FinishResult, RoundState
from claude_agy_teamwork.security import SecurityError
from claude_agy_teamwork.workflow import build_finalize_only_prompt


from claude_agy_teamwork.engine_contracts import EngineExecutionError

class SafetyDecisions:
    def __init__(self, engine):
        self.engine = engine

    @staticmethod
    def _restore_finish(payload: dict) -> FinishResult:
        data = dict(payload)
        for name in ("tests_run", "repair_evidence", "unresolved_blockers"):
            data[name] = tuple(data[name])
        finish = FinishResult(**data)
        finish.validate()
        return finish


    def _append_diagnostic(self, task_id: str, message: str) -> None:
        config = self.engine._config(task_id)
        config.setdefault("diagnostics", []).append(message)
        self.engine._atomic_json(self.engine._task_dir(task_id) / "task.json", config)


    def _record_warning(self, task_id: str, warnings: list[str], state: RoundState, *,
                        candidate_path: Optional[Path] = None,
                        candidate_digest: Optional[str] = None,
                        finish: Optional[FinishResult] = None) -> None:
        config = self.engine._config(task_id)
        config["safety_warning"] = {
            "warnings": warnings, "round_number": state.round_number,
            "conversation_id": state.conversation_id,
            "candidate_path": str(candidate_path) if candidate_path else state.candidate_path,
            "candidate_digest": candidate_digest or state.candidate_digest,
            "finish": asdict(finish or state.finish) if (finish or state.finish) else None,
            "decision": None,
        }
        self.engine._atomic_json(self.engine._task_dir(task_id) / "task.json", config)


    @staticmethod
    def _selected_candidate_approved(config: dict, state: RoundState) -> bool:
        return any(row.get("selected_candidate_path") == state.candidate_path
            and row.get("selected_candidate_digest") == state.candidate_digest
            and row.get("decision") in {"continue", "recapture", "recover"}
            for row in config.get("safety_decisions", []))


    def _require_no_warning_hold(self, task_id: str) -> None:
        if self.engine._config(task_id).get("safety_warning") is not None:
            raise EngineExecutionError("TO safety warning decision required before submission or review")


    def resolve_safety_warning(self, task_id: str, *, decision: str, reason: str) -> RoundState:
        """Resume a preserved candidate after TO inspection; never rerun WORK."""
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("TO safety decisions are forbidden from a provider")
        if decision not in {"continue", "recapture", "recover", "stop"} or not isinstance(reason, str) or not reason.strip():
            raise EngineExecutionError("TO decision requires continue/recapture/recover/stop and reason")
        with self.engine._task_operation(task_id):
            config = self.engine._require_agy_owner(task_id)
            pending = config.get("safety_warning")
            state = self.engine._status_unchecked(task_id)
            if not isinstance(pending, dict) or state is None or pending.get("round_number") != state.round_number:
                raise EngineExecutionError("no current TO safety warning")
            if pending.get("conversation_id") != state.conversation_id:
                raise EngineExecutionError("TO warning conversation binding changed")
            if decision == "stop":
                pending["decision"] = decision
                pending["reason"] = reason
                self.engine._atomic_json(self.engine._task_dir(task_id) / "task.json", config)
                return state
            live = self.engine._require_canonical_workspace(config)
            residual = active_capabilities(config, live.parent)
            if residual:
                raise EngineExecutionError("capability cleanup is unresolved: " + "; ".join(residual))
            self.engine._assert_handoff_quiescent(task_id, live)
            self.engine._note_out_of_scope(task_id, live, tuple(config["scopes"]))
            operation = state.active_operation
            settled_finalize = operation is None or (
                operation.kind == "FINALIZE_ONLY" and operation.status == "FAILED"
            )
            missing_finish_finalize = (
                decision == "continue" and state.phase == "FROZEN" and state.finish is None
                and settled_finalize and pending.get("finish") is None
                and pending.get("candidate_path") == state.candidate_path
                and pending.get("candidate_digest") == state.candidate_digest
            )
            if (pending.get("finish") is None or pending.get("candidate_path") is None) and not missing_finish_finalize:
                if decision == "recover":
                    pending["decision"] = decision
                    pending["reason"] = reason
                    self.engine._atomic_json(self.engine._task_dir(task_id) / "task.json", config)
                    return state
                raise EngineExecutionError("TO warning lacks actual finish/candidate; recover settled evidence first")
            selected = self.engine._require_round_snapshot(task_id, state.round_number, Path(pending["candidate_path"]))
            self.engine._validate_workspace_scope(selected, tuple(config["scopes"]))
            observed = self.engine._candidate_digest(selected)
            if observed != pending["candidate_digest"]:
                # A new observation needs a new human/TO decision, not an old approval.
                pending["warnings"].append("selected snapshot changed while awaiting TO decision")
                pending["candidate_digest"] = observed
                self.engine._atomic_json(self.engine._task_dir(task_id) / "task.json", config)
                return state
            if decision in {"recapture", "recover"}:
                self.engine.recovery.require_warning_finish_current(task_id, state, pending, live, config)
                # Recover rebuilds the task-owned snapshot; it does not roll back
                # host/user files. Recapture takes the actual canonical candidate.
                warnings = []
                selected, observed = self.engine._publish_snapshot(live,
                    self.engine._store(task_id, state.round_number).round_dir / "snapshots",
                    tuple(config["scopes"]), identity_root="candidate", warnings=warnings)
                if warnings:
                    self._record_warning(task_id, warnings, state, candidate_path=selected,
                        candidate_digest=observed, finish=self._restore_finish(pending["finish"]))
                    return state
            finish = self._restore_finish(pending["finish"]) if pending.get("finish") is not None else None
            store = self.engine._store(task_id, state.round_number)
            if state.phase == "PRODUCING":
                result = store.recover_submission(candidate_path=str(selected), candidate_digest=observed,
                    conversation_id=state.conversation_id, finish=finish)
            elif observed != state.candidate_digest or str(selected) != state.candidate_path:
                result = store.rebind_snapshot(candidate_digest=observed, candidate_path=str(selected))
            else:
                result = state
            config = self.engine._config(task_id)
            config.setdefault("safety_decisions", []).append({**pending, "decision": decision, "reason": reason,
                "selected_candidate_path": str(selected), "selected_candidate_digest": observed})
            config.pop("safety_warning", None)
            self.engine._atomic_json(self.engine._task_dir(task_id) / "task.json", config)
            return result


    def approve_finalize_retry(self, task_id: str, *, conversation_id: str,
                               candidate_digest: str, additional_attempts: int,
                               cause_resolution: str) -> RoundState:
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("TO retry approval forbidden from a provider")
        with self.engine._task_operation(task_id):
            config = self.engine._require_agy_owner(task_id)
            self._require_no_warning_hold(task_id)
            state = self.engine._status_unchecked(task_id)
            if state is None or state.candidate_path is None:
                raise EngineExecutionError("finalize retry has no frozen candidate")
            live = self.engine._require_canonical_workspace(config)
            self.engine._assert_handoff_quiescent(task_id, live)
            candidate = self.engine._require_round_snapshot(task_id, state.round_number, Path(state.candidate_path))
            if (state.conversation_id != conversation_id or state.candidate_digest != candidate_digest
                or self.engine._candidate_digest(candidate) != candidate_digest
                or self.engine._candidate_digest(live) != candidate_digest):
                raise EngineExecutionError("finalize retry current target binding changed")
            return self.engine._store(task_id, state.round_number).approve_finalize_retry(
                conversation_id=conversation_id, candidate_digest=candidate_digest,
                additional_attempts=additional_attempts, cause_resolution=cause_resolution)


    def _observe_snapshot_warning(self, task_id: str, state: RoundState, candidate: Path) -> bool:
        warnings = []
        try:
            self.engine._require_tree_read_only(candidate)
        except (SecurityError, OSError) as exc:
            warnings.append("snapshot read-only guarantee unavailable: " + str(exc))
        digest = self.engine._candidate_digest(candidate)
        if digest != state.candidate_digest:
            warnings.append("published snapshot digest changed: recorded=" + str(state.candidate_digest) + "; current=" + digest)
        decisions = self.engine._config(task_id).get("safety_decisions", [])
        readonly_accepted = any(row.get("selected_candidate_path") == str(candidate)
            and row.get("selected_candidate_digest") == digest and row.get("decision") == "continue"
            for row in decisions)
        if warnings and (digest != state.candidate_digest or not readonly_accepted):
            self._record_warning(task_id, warnings, state, candidate_path=candidate, candidate_digest=digest)
            return True
        return False


    def _resume_frozen(self, config: dict, state: RoundState) -> RoundState:
        self.engine._require_agy_owner(config["task_id"])
        store = self.engine._store(config["task_id"], state.round_number)
        if (
            state.candidate_path is None
            or state.candidate_digest is None
            or state.conversation_id is None
        ):
            raise EngineExecutionError("frozen candidate binding is incomplete")
        candidate_path = self.engine._require_round_snapshot(
            config["task_id"], state.round_number, Path(state.candidate_path)
        )
        if self.engine._observe_snapshot_warning(config["task_id"], state, candidate_path):
            return state
        if state.finish is None:
            candidates = []
            for outcome_path in (self.engine._task_dir(config['task_id']) / 'provider-evidence').glob('work-*/outcome.json'):
                outcome = json.loads(outcome_path.read_text())
                if (outcome.get('task_id', config['task_id']) == config['task_id']
                    and outcome.get('round_number', state.round_number) == state.round_number
                    and outcome.get('conversation_id') == state.conversation_id
                    and outcome.get('finish_disposition', {}).get('state') != 'withdrawn'
                    and (outcome.get('finish') is not None or outcome.get('finish_observation'))):
                    candidates.append(outcome_path.parent)
            if candidates:
                if len(candidates) != 1:
                    raise EngineExecutionError('frozen completion has ambiguous preserved WORK evidence')
                return self.engine.recovery._recover_finish_locked(config['task_id'], provider_evidence=candidates[0])
            if state.finalize_failures >= state.finalize_retry_limit:
                raise EngineExecutionError("terminal attestation recovery requires explicit finite retry approval")
            operation = state.active_operation
            attempt_id = (
                operation.attempt_id
                if operation is not None
                and operation.kind == "FINALIZE_ONLY"
                and operation.status == "RUNNING"
                else f"finalize-{uuid.uuid4().hex}"
            )
            store.begin_finalize_only(
                conversation_id=state.conversation_id,
                candidate_digest=state.candidate_digest,
                attempt_id=attempt_id,
            )
            finalized = False
            try:
                before = self.engine._candidate_digest(candidate_path)
                if before != state.candidate_digest:
                    raise EngineExecutionError("frozen candidate changed before finalize-only")
                live_workspace = self.engine._require_canonical_workspace(config)
                if self.engine._candidate_digest(live_workspace) != state.candidate_digest:
                    raise EngineExecutionError("live workspace diverged before finalize-only")
                source_before = self.engine._source_scope_digest(self.engine.workspace, tuple(config["scopes"]))
                result = self.engine.agy_executor(
                    "FINALIZE",
                    build_finalize_only_prompt(state.candidate_digest),
                    live_workspace,
                    state.conversation_id,
                    lambda observed: self.engine._require_conversation(
                        observed, state.conversation_id
                    ),
                )
                if self.engine._candidate_digest(live_workspace) != state.candidate_digest:
                    raise EngineExecutionError("finalize-only mutated the live workspace")
                if result.finish is None or result.conversation_id != state.conversation_id:
                    raise EngineExecutionError("finalize-only did not return a valid finish")
                state = store.complete_finalize_only(
                    conversation_id=result.conversation_id,
                    candidate_digest=state.candidate_digest,
                    finish=result.finish,
                    attempt_id=attempt_id,
                )
                finalized = True
                # A valid terminal report settles FINALIZE. Snapshot/host
                # observations are TO decisions, not failed finalizer attempts.
                self.engine._observe_snapshot_warning(config["task_id"], state, candidate_path)
                source_after = self.engine._source_scope_digest(self.engine.workspace, tuple(config["scopes"]))
                if source_after != source_before:
                    existing = self.engine._config(config["task_id"]).get("safety_warning")
                    warnings = list(existing["warnings"]) if existing else []
                    warnings.append("host source changed outside canonical workspace during finalize-only: "
                        + str(self.engine.workspace) + "; before=" + source_before + "; current=" + source_after
                        + "; historical diff unavailable; user files preserved")
                    self._record_warning(config["task_id"], warnings, state, candidate_path=candidate_path,
                        candidate_digest=self.engine._candidate_digest(candidate_path), finish=result.finish)
            except Exception as exc:
                if not finalized:
                    store.fail_finalize_only(attempt_id=attempt_id, error=str(exc))
                raise

        return state
