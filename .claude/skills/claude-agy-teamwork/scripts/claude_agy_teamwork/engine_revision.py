"""Repair and Root reframe transitions with carried obligations."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Optional


from claude_agy_teamwork.execution_unit import (
    ExecutionUnitError,
    ProcessIdentity,
    reconcile_abandoned_provider_execution_unit,
)
from claude_agy_teamwork.round_state import EvidenceRef, RoundState, RoundStateError, RoundStateStore
from claude_agy_teamwork.current_checkpoint import predecessor_state


from claude_agy_teamwork.engine_contracts import EngineExecutionError
from claude_agy_teamwork import engine as engine_api

class RevisionOperations:
    def __init__(self, engine):
        self.engine = engine

    def prepare_repair(self, task_id: str, *, predecessor_digest: str) -> RoundState:
        """Create the idle next repair round without starting a provider."""
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("prepare-repair is forbidden from an Agy provider invocation")
        with self.engine._task_operation(task_id):
            self.engine._require_no_warning_hold(task_id)
            self.engine._guard_agy_work(task_id)
            config = self.engine._config(task_id)
            live_workspace = self.engine._require_canonical_workspace(config)
            self.engine._note_out_of_scope(task_id, live_workspace, tuple(config["scopes"]))
            self.engine._ensure_workspace_repository_boundary(config, live_workspace)
            current = self.engine._status_unchecked(task_id)
            if current is None:
                raise EngineExecutionError("prepare-repair requires REPAIR_REQUIRED")
            predecessor = current
            if current.phase == "PRODUCING" and current.round_number > 1:
                predecessor = predecessor_state(current) if current.latest_basis else self.engine._store(task_id, current.round_number - 1).load()
            if (
                predecessor.phase != "REPAIR_REQUIRED"
                or predecessor.candidate_digest != predecessor_digest
                or predecessor.active_operation is not None
                or not predecessor.open_blocking_findings
                or predecessor.conversation_id != config.get("conversation_id")
                or predecessor.conversation_id is None
            ):
                raise EngineExecutionError("prepare-repair predecessor binding is stale")
            scope_digest = hashlib.sha256(
                json.dumps(config["scopes"], separators=(",", ":")).encode()
            ).hexdigest()
            if (
                predecessor.scope_digest != scope_digest
                or not predecessor.completed_review_digests
                or predecessor.candidate_path is None
            ):
                raise EngineExecutionError("prepare-repair scope or review history drifted")
            if current.latest_basis is None:
                self.engine._validate_repair_history_lineage(task_id, predecessor)
            snapshot = Path(predecessor.candidate_path) if current.latest_basis and current.phase == 'PRODUCING' else self.engine._require_round_snapshot(
                task_id, predecessor.round_number, Path(predecessor.candidate_path)
            )
            if self.engine._observe_snapshot_warning(task_id, predecessor, snapshot):
                return current
            if self.engine._candidate_digest(live_workspace) != predecessor_digest:
                raise EngineExecutionError("repair workspace does not match its predecessor snapshot")
            if current.latest_basis is None:
                self.engine._validate_repair_obligation_binding(task_id, predecessor)
            else:
                self.engine._assert_handoff_quiescent(task_id, live_workspace)
            try:
                unresolved = engine_api.find_unresolved_active_provider_registries(
                    self.engine._task_dir(task_id) / "provider-evidence"
                )
            except ExecutionUnitError as exc:
                raise EngineExecutionError(str(exc)) from exc
            if unresolved:
                raise EngineExecutionError("prepare-repair rejects an unresolved active provider")
            if current.phase == "PRODUCING":
                expected = RoundState(
                    round_number=predecessor.round_number + 1,
                    conversation_id=predecessor.conversation_id,
                    scope_digest=predecessor.scope_digest,
                    predecessor_digest=predecessor_digest,
                    completed_review_digests=predecessor.completed_review_digests,
                    open_blocking_findings=predecessor.open_blocking_findings,
                    repair_obligations=predecessor.repair_obligations,
                    latest_basis=current.latest_basis,
                )
                if current != expected:
                    raise EngineExecutionError("prepare-repair replay requires the idle initial state")
            elif current != predecessor:
                raise EngineExecutionError("prepare-repair requires REPAIR_REQUIRED")
            store = self.engine._store(task_id, predecessor.round_number + 1)
            try:
                prepared = store.create(
                    conversation_id=predecessor.conversation_id,
                    scope_digest=predecessor.scope_digest,
                    predecessor_digest=predecessor_digest,
                    carried_blocking_findings=predecessor.open_blocking_findings,
                    carried_repair_obligations=predecessor.repair_obligations,
                    completed_review_digests=predecessor.completed_review_digests,
                    latest_basis=(current.latest_basis if current.phase == 'PRODUCING' else
                        self.engine._make_latest_basis(config, current, round_number=predecessor.round_number + 1))
                        if 'current_round' in config else None,
                )
                if 'current_round' in config:
                    self.engine._activate_current_round(task_id, prepared)
                return prepared
            except (RoundStateError, ExecutionUnitError) as exc:
                raise EngineExecutionError(str(exc)) from exc


    def reframe(
        self,
        task_id: str,
        *,
        directive: str,
        finding_outcomes: dict[str, str],
        abandoned_registry_path: Optional[str] = None,
        abandoned_registry_digest: Optional[str] = None,
        abandoned_unit_id: Optional[str] = None,
        abandoned_pid: Optional[int] = None,
        abandoned_start_identity: Optional[str] = None,
    ) -> RoundState:
        """Root-only append-only pivot for an unpublished production attempt."""
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError(
                "reframe is forbidden from an Agy provider invocation"
            )
        with self.engine._task_operation(task_id):
            config = self.engine._require_agy_owner(task_id)
            live_workspace = self.engine._require_canonical_workspace(config)
            try:
                Path.cwd().resolve().relative_to(live_workspace)
            except ValueError:
                pass
            except OSError as exc:
                raise EngineExecutionError("reframe invocation cwd is unavailable") from exc
            else:
                raise EngineExecutionError(
                    "reframe is forbidden from the canonical workspace"
                )
            self.engine._note_out_of_scope(task_id, live_workspace, tuple(config["scopes"]))
            current = self.engine._status_unchecked(task_id)
            if current is None:
                raise EngineExecutionError("reframe requires an existing round")
            if current.production_handoff is not None:
                raise EngineExecutionError("production reframe cannot be recorded after handoff")
            if (
                current.phase != "PRODUCING"
                or current.candidate_digest is not None
                or current.candidate_path is not None
                or current.finish is not None
                or current.claude_review_ref is not None
                or current.finding_decision_ref is not None
            ):
                raise EngineExecutionError(
                    "reframe requires an unpublished PRODUCING round"
                )
            if current.active_operation is not None:
                raise EngineExecutionError("reframe rejects an active round operation")
            try:
                RoundStateStore._validate_reframe_input(
                    directive=directive,
                    finding_outcomes=finding_outcomes,
                    expected_findings=current.open_blocking_findings,
                )
            except RoundStateError as exc:
                raise EngineExecutionError(str(exc)) from exc
            try:
                RoundStateStore._validate_reframe_lineage(current)
            except RoundStateError as exc:
                raise EngineExecutionError(str(exc)) from exc
            if current.round_number == 1:
                self.engine._assert_handoff_quiescent(task_id, live_workspace)
            live_digest = self.engine._candidate_digest(live_workspace)
            binding = (
                abandoned_registry_path,
                abandoned_registry_digest,
                abandoned_unit_id,
                abandoned_pid,
                abandoned_start_identity,
            )
            if any(item is not None for item in binding) and not all(
                item is not None for item in binding
            ):
                raise EngineExecutionError(
                    "abandoned provider reconciliation requires one complete exact binding"
                )
            try:
                unresolved = engine_api.find_unresolved_active_provider_registries(
                    self.engine._task_dir(task_id) / "provider-evidence"
                )
                if len(unresolved) > 1:
                    raise EngineExecutionError(
                        "multiple unresolved ACTIVE provider registries require explicit recovery"
                    )
                complete_binding = all(item is not None for item in binding)
                if len(unresolved) == 1:
                    if not complete_binding:
                        raise EngineExecutionError(
                            "one unresolved ACTIVE provider registry exists; exact binding is required"
                        )
                    detected = unresolved[0]
                    supplied_identity = ProcessIdentity(
                        abandoned_pid, abandoned_start_identity  # type: ignore[arg-type]
                    )
                    try:
                        supplied_path = str(
                            Path(abandoned_registry_path).resolve(strict=True)  # type: ignore[arg-type]
                        )
                    except OSError as exc:
                        raise EngineExecutionError(
                            "abandoned provider registry path is missing"
                        ) from exc
                    if (
                        supplied_path != detected.path
                        or abandoned_registry_digest != detected.digest
                        or abandoned_unit_id != detected.unit_id
                        or supplied_identity != detected.direct_identity
                    ):
                        raise EngineExecutionError(
                            "exact binding does not match the unresolved ACTIVE provider registry"
                        )
                abandoned_refs: tuple[EvidenceRef, ...] = ()
                if complete_binding:
                    receipt = reconcile_abandoned_provider_execution_unit(
                        self.engine._task_dir(task_id) / "provider-evidence",
                        registry_path=abandoned_registry_path,  # type: ignore[arg-type]
                        expected_registry_digest=abandoned_registry_digest,  # type: ignore[arg-type]
                        expected_unit_id=abandoned_unit_id,  # type: ignore[arg-type]
                        expected_direct_identity=ProcessIdentity(
                            abandoned_pid, abandoned_start_identity  # type: ignore[arg-type]
                        ),
                        expected_quarantine=live_workspace,
                    )
                    abandoned_refs = (
                        EvidenceRef(path=receipt.path, digest=receipt.digest),
                    )
                return self.engine._store(task_id, current.round_number).record_production_reframe(
                    task_id=task_id,
                    goal_digest=hashlib.sha256(
                        config["goal"].encode("utf-8")
                    ).hexdigest(),
                    live_workspace_digest=live_digest,
                    canonical_workspace_path=config["canonical_workspace_path"],
                    workspace_identity=config["workspace_identity"],
                    directive=directive,
                    finding_outcomes=finding_outcomes,
                    abandoned_execution_receipts=abandoned_refs,
                )
            except (ExecutionUnitError, RoundStateError, ValueError) as exc:
                raise EngineExecutionError(str(exc)) from exc
