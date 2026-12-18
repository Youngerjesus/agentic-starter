"""Native handoff lineage and interrupted production authority."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional


from claude_agy_teamwork.execution_unit import (
    ExecutionUnitError,
    ProcessIdentity,
    find_abandoned_provider_attempts,
    find_unresolved_active_provider_registries,
    provider_stream_available,
    reconcile_abandoned_provider_execution_unit,
    reconcile_dead_provider_attempts,
)
from claude_agy_teamwork.round_state import ProductionHandoff, RoundState, RoundStateError
from claude_agy_teamwork.security import CANDIDATE_V1, capture_candidate_identity, require_tree_read_only
from claude_agy_teamwork.input_isolation import InputIsolationError, validate_read_only_root
from claude_agy_teamwork.current_checkpoint import predecessor_state


from claude_agy_teamwork.engine_contracts import EngineExecutionError


RECOVERY_CLAIM_FILENAME = "recovery-continuation.json"
# Written only by dead-harness reconciliation: Root's explicit abandon-provider
# or reframe abandonment never earns an automatic recovery continuation.
DEAD_HARNESS_MARKER_FILENAME = "dead-harness-reconciliation.json"
RECOVERY_CONTINUATION_PROMPT = (
    "RECOVERY CONTINUATION: The previous WORK invocation of this round was interrupted "
    "externally before it finished, and its provider history was not preserved. Inspect "
    "the current canonical workspace, which retains any partial work, against the accepted "
    "goal and obligations. Complete the remaining work and verification, then emit the "
    "normal acknowledged parent finish. This is the single automatic recovery attempt.\n\n"
)


@dataclass(frozen=True)
class AbandonProviderResult:
    """Abandonment receipt plus workspace entries left for an explicit TO decision."""
    path: str
    digest: str
    out_of_scope_entries: tuple[str, ...]


def _idle_unpublished_producing(state: Optional[RoundState]) -> bool:
    return (
        state is not None and state.phase == "PRODUCING" and state.active_operation is None
        and state.candidate_digest is None and state.candidate_path is None
        and state.finish is None and state.claude_review_ref is None
        and state.finding_decision_ref is None and state.production_handoff is None
    )


class ProductionHandoffOperations:
    def __init__(self, engine):
        self.engine = engine

    def recover_generated(
        self, task_id: str, *, paths: tuple[str, ...], expected_round: int,
        expected_revision: int, provider_generated_confirmed: bool,
        root_recovery_exception: bool = False,
    ) -> dict[str, Any]:
        """TO relocates inspected generated artifacts at a quiescent boundary."""
        from claude_agy_teamwork.generated_recovery import recover_generated, GeneratedRecoveryError
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("generated recovery is forbidden from a provider invocation")
        with self.engine._task_operation(task_id):
            config = self.engine._config(task_id)
            workspace = self.engine._require_canonical_workspace(config)
            state = self.engine._status_unchecked(task_id)
            if state is None or (state.round_number, state.revision) != (expected_round, expected_revision):
                raise EngineExecutionError("generated recovery expected state is stale")
            self._validate_handoff_unpublished(task_id, state)
            self.engine._assert_handoff_quiescent(task_id, workspace)
            protected_paths: tuple[str, ...] = ()
            protected_directories: tuple[str, ...] = ()
            if root_recovery_exception:
                protected_paths, protected_directories = self._recovery_protected_inputs(task_id, config, state)
            destination = self.engine._task_dir(task_id) / "recovered-generated" / uuid.uuid4().hex
            try:
                moved = recover_generated(workspace, destination, tuple(config["scopes"]),
                    paths=paths, provider_generated_confirmed=provider_generated_confirmed,
                    root_recovery_exception=root_recovery_exception,
                    protected_paths=protected_paths,
                    protected_directories=protected_directories)
            except GeneratedRecoveryError as exc:
                raise EngineExecutionError(str(exc)) from exc
            return {"recovered_paths": moved, "destination": str(destination)}


    def _recovery_protected_inputs(self, task_id: str, config: dict,
                                   state: RoundState) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Recreate and bind the initial projection before identifying immutable inputs."""
        scopes = tuple(config['scopes'])
        source = Path(self.engine.workspace)
        # A custom projector can read arbitrary scoped entries; conservatively
        # reject linked/special entries before invoking it. The built-in Git
        # projector checks only the exact selected inputs, so ignored host cache
        # links cannot block a valid reconstruction.
        if self.engine.projector is not self.engine._project_workspace:
            for scope in scopes:
                current = source
                for part in Path(scope).parts:
                    current = current / part
                    if os.path.lexists(current) and stat.S_ISLNK(current.lstat().st_mode):
                        raise EngineExecutionError('host source projection has linked ancestor')
                if not os.path.lexists(current):
                    continue
                pending = [current]
                while pending:
                    entry = pending.pop()
                    mode = entry.lstat().st_mode
                    if stat.S_ISLNK(mode):
                        raise EngineExecutionError('host source projection has linked entry')
                    if stat.S_ISDIR(mode):
                        pending.extend(entry / name for name in os.listdir(entry))
                    elif not stat.S_ISREG(mode):
                        raise EngineExecutionError('host source projection has special entry')
        algorithm = config.get('candidate_identity_algorithm', CANDIDATE_V1)
        with tempfile.TemporaryDirectory(prefix='recovery-projection-', dir=self.engine._task_dir(task_id)) as directory:
            projected = Path(directory) / 'workspace'
            materialized = self.engine.projector(source, projected, scopes)
            if materialized != projected:
                raise EngineExecutionError('projector changed recovery projection target')
            self.engine._validate_workspace_scope(projected, scopes)
            from claude_agy_teamwork.task_sources import source_paths
            for selected in source_paths(config):
                self.engine._project_requirements_file(projected, selected)
            self.engine._make_owner_writable(projected)
            initial = capture_candidate_identity(projected, config['workspace_identity'], algorithm=algorithm)
            if initial.digest != config.get('initial_workspace_digest'):
                raise EngineExecutionError('host source projection drifted from initial workspace')
            protected = {entry.path for entry in initial.entries if entry.kind == 'regular_file'}
            protected_dirs = {entry.path for entry in initial.entries if entry.kind == 'directory'}
        if state.predecessor_digest is not None:
            if state.latest_basis:
                self.engine._validate_latest_basis(config, state)
            previous = predecessor_state(state) if state.latest_basis else self.engine._store(task_id, state.round_number - 1).load()
            if previous.candidate_path is None or previous.candidate_digest != state.predecessor_digest:
                raise EngineExecutionError('predecessor input binding is invalid')
            snapshot = self.engine._require_round_snapshot(
                task_id, state.round_number if state.latest_basis else previous.round_number,
                Path(previous.candidate_path), area='basis' if state.latest_basis else 'snapshots')
            require_tree_read_only(snapshot)
            identity = capture_candidate_identity(snapshot, 'candidate', algorithm=algorithm)
            if identity.digest != state.predecessor_digest:
                raise EngineExecutionError('predecessor input snapshot drifted')
            protected.update(entry.path for entry in identity.entries if entry.kind == 'regular_file')
            protected_dirs.update(entry.path for entry in identity.entries if entry.kind == 'directory')
        return tuple(sorted(protected)), tuple(sorted(protected_dirs))


    def _assert_handoff_quiescent(self, task_id: str, workspace: Path) -> None:
        from claude_agy_teamwork.execution_unit import assert_provider_handoff_quiescent
        try:
            assert_provider_handoff_quiescent(
                self.engine._task_dir(task_id) / "provider-evidence", expected_quarantine=workspace,
            )
        except ExecutionUnitError as exc:
            raise EngineExecutionError(str(exc)) from exc


    def _validate_interrupted_continuation(
        self, task_id: str, config: dict, state: Optional[RoundState], workspace: Path,
        attempt: str, expected_round: Optional[int], expected_revision: Optional[int],
        expected_conversation: Optional[str],
    ) -> datetime:
        if (state is None or state.phase != "PRODUCING" or state.finish is not None
            or state.active_operation is not None or isinstance(expected_round, bool)
            or isinstance(expected_revision, bool) or not isinstance(expected_round, int)
            or not isinstance(expected_revision, int) or not isinstance(expected_conversation, str)
            or (state.round_number, state.revision, state.conversation_id) !=
               (expected_round, expected_revision, expected_conversation)
            or config.get("conversation_id") != expected_conversation):
            raise EngineExecutionError("interrupted continuation task/round/revision/conversation binding changed")
        if (not isinstance(attempt, str) or not attempt.startswith("work-")
            or len(attempt) != 37 or any(char not in "0123456789abcdef" for char in attempt[5:])):
            raise EngineExecutionError("interrupted continuation attempt identity is invalid")
        evidence = self.engine._task_dir(task_id) / "provider-evidence" / attempt
        outcome_path = evidence / "outcome.json"
        stream_path = evidence / "agy.stdout.ndjson"
        if (evidence.is_symlink() or outcome_path.is_symlink() or stream_path.is_symlink()
            or not outcome_path.is_file() or not stream_path.is_file()):
            raise EngineExecutionError("interrupted continuation evidence is missing or aliased")
        try:
            outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
            if (outcome.get("task_id") != task_id or outcome.get("round_number") != expected_round
                or outcome.get("conversation_id") not in {None, expected_conversation}
                or outcome.get("execution_mode") != "native-boost" or outcome.get("settled") is not False
                or outcome.get("finish") is not None or outcome.get("native_prior_refs") != []):
                raise ValueError("interrupted continuation original outcome binding changed")
            stream = stream_path.read_text(encoding="utf-8")
            from claude_agy_teamwork.provider_runtime import require_interrupted_native_boost_stop
            stopped_at = require_interrupted_native_boost_stop(stream, expected_conversation)
            from claude_agy_teamwork.provider_transcript import _stream_records
            if _stream_records(stream)[-1].get('event') != 'result':
                registry = evidence / 'execution-unit/execution-unit-registry.json'
                if (registry.is_symlink() or not registry.is_file()
                    or json.loads(registry.read_text()).get('state') != 'CLOSED'):
                    raise ValueError('partial continuation requires an exact CLOSED execution unit')
            dead = self.dead_streamless_attempts(task_id)
            for other in (evidence.parent).glob("work-*/outcome.json"):
                if other != outcome_path and other.parent.resolve() not in dead:
                    prior = json.loads(other.read_text(encoding="utf-8"))
                    if prior.get("execution_mode") == "native-boost" and prior.get("settled") is not True:
                        raise ValueError("interrupted continuation has another pending native attempt")
            for root in (Path(raw) for raw in config.get("external_read_only_dirs", [])):
                validate_read_only_root(root)
            self.engine._assert_handoff_quiescent(task_id, workspace)
        except (OSError, KeyError, TypeError, ValueError, InputIsolationError, ExecutionUnitError) as exc:
            raise EngineExecutionError(str(exc)) from exc
        return stopped_at


    def _validate_handoff_unpublished(
        self, task_id: str, state: RoundState,
    ) -> None:
        store = self.engine._store(task_id, state.round_number)
        if (state.phase != "PRODUCING"
            or state.active_operation is not None
            or any(value is not None for value in (
                state.candidate_digest, state.candidate_path, state.finish,
                state.claude_review_ref, state.finding_decision_ref,
                state.audit_ref, state.audit_decision_ref))):
            raise EngineExecutionError("prepare-handoff requires idle unpublished PRODUCING")
        # An interrupted publication is not an unpublished recovery boundary.
        for name in (store.REVIEW_FILENAME, store.DECISION_FILENAME,
                     store.AUDIT_FILENAME, store.AUDIT_DECISION_FILENAME, "snapshots"):
            if (store.round_dir / name).exists() or (store.round_dir / name).is_symlink():
                raise EngineExecutionError("prepare-handoff rejects partial publication evidence")
        if ((store.round_dir / store.PRODUCTION_REFRAME_FILENAME).exists()
            and state.production_reframe_ref is None):
            raise EngineExecutionError("prepare-handoff rejects unbound reframe evidence")


    def _validate_production_handoff_lineage(
        self, task_id: str, config: dict, state: RoundState,
    ) -> None:
        self._validate_handoff_unpublished(task_id, state)
        scope_digest = hashlib.sha256(
            json.dumps(config["scopes"], separators=(",", ":")).encode()
        ).hexdigest()
        if state.round_number <= 1 or state.scope_digest != scope_digest:
            raise EngineExecutionError("production handoff requires exact repair scope lineage")
        prior = predecessor_state(state) if state.latest_basis else self.engine._store(task_id, state.round_number - 1).load()
        origin = (state.production_handoff.original_conversation_id
                  if state.production_handoff else state.conversation_id)
        if (
            prior.phase != "REPAIR_REQUIRED" or prior.active_operation is not None
            or prior.candidate_digest != state.predecessor_digest
            or prior.conversation_id != origin or not origin
            or prior.scope_digest != state.scope_digest
            or prior.repair_obligations != state.repair_obligations
            or prior.open_blocking_findings != state.open_blocking_findings
            or prior.completed_review_digests != state.completed_review_digests
            or not state.repair_obligations or prior.candidate_path is None
            or config.get("conversation_id") not in {origin, state.conversation_id}
            or config.get("conversation_id") is None
        ):
            raise EngineExecutionError("production handoff predecessor or task lineage drifted")
        if state.latest_basis is None:
            self._validate_repair_history_lineage(task_id, prior)
            self._validate_repair_obligation_binding(task_id, prior)
        snapshot = Path(prior.candidate_path) if state.latest_basis else self.engine._require_round_snapshot(task_id, prior.round_number, Path(prior.candidate_path))
        if self.engine._candidate_digest(snapshot) != state.predecessor_digest:
            raise EngineExecutionError("production handoff predecessor snapshot drifted")
        store = self.engine._store(task_id, state.round_number)
        store._production_reframe_context(
            state, task_id=task_id,
            goal_digest=hashlib.sha256(config["goal"].encode("utf-8")).hexdigest(),
            canonical_workspace_path=config["canonical_workspace_path"],
            workspace_identity=config["workspace_identity"],
        )


    def prepare_handoff(
        self, task_id: str, *, expected_round: int, expected_revision: int,
        expected_conversation: str, predecessor_digest: str, live_workspace_digest: str,
    ) -> RoundState:
        """Root prepares one same-round handoff; this operation never invokes Agy."""
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("prepare-handoff is forbidden from an Agy provider invocation")
        with self.engine._task_operation(task_id):
            config = self.engine._require_agy_owner(task_id)
            workspace = self.engine._require_canonical_workspace(config)
            if Path.cwd().resolve().is_relative_to(workspace):
                raise EngineExecutionError("prepare-handoff is forbidden from the canonical workspace")
            self.engine._note_out_of_scope(task_id, workspace, tuple(config["scopes"]))
            state = self.engine._status_unchecked(task_id)
            if state is None:
                raise EngineExecutionError("prepare-handoff requires an existing repair round")
            store = self.engine._store(task_id, state.round_number)
            handoff = state.production_handoff
            original_revision = handoff.original_revision if handoff else state.revision
            origin = handoff.original_conversation_id if handoff else state.conversation_id
            if (
                expected_round != state.round_number or expected_revision != original_revision
                or expected_conversation != origin or predecessor_digest != state.predecessor_digest
                or (handoff is None and state.handoff_from_conversation_id is not None)
                or (handoff is not None and live_workspace_digest != handoff.live_workspace_digest)
            ):
                raise EngineExecutionError("prepare-handoff expected state is stale")
            self._validate_production_handoff_lineage(task_id, config, state)
            store.read_production_reframe_for_producer(
                task_id=task_id,
                goal_digest=hashlib.sha256(config["goal"].encode("utf-8")).hexdigest(),
                canonical_workspace_path=config["canonical_workspace_path"],
                workspace_identity=config["workspace_identity"],
            )
            self.engine._assert_handoff_quiescent(task_id, workspace)
            if handoff is not None:
                # Replay cannot reset an already observed successor.
                if state.conversation_id is None and self.engine._candidate_digest(workspace) != live_workspace_digest:
                    raise EngineExecutionError("pending handoff live workspace drifted")
                return state
            if self.engine._candidate_digest(workspace) != live_workspace_digest:
                raise EngineExecutionError("prepare-handoff live workspace digest is stale")
            return store.prepare_production_handoff(
                expected_state=state,
                handoff=ProductionHandoff(
                    task_id=task_id, original_revision=state.revision,
                    original_conversation_id=expected_conversation,
                    goal_digest=hashlib.sha256(config["goal"].encode("utf-8")).hexdigest(),
                    canonical_workspace_path=config["canonical_workspace_path"],
                    workspace_identity=config["workspace_identity"],
                    live_workspace_digest=live_workspace_digest,
                    scope_digest=state.scope_digest, predecessor_digest=predecessor_digest,
                    repair_obligations_digest=store._repair_obligations_digest(state.repair_obligations),
                    review_history_digest=store._review_history_digest(state.completed_review_digests),
                    production_reframe_ref=state.production_reframe_ref,
                ),
            )


    def _validate_repair_history_lineage(self, task_id: str, state: RoundState) -> None:
        """Rebuild review history from each prior reviewed round in order."""
        history: tuple[str, ...] = ()
        prior: Optional[RoundState] = None
        for round_number in range(1, state.round_number + 1):
            store = self.engine._store(task_id, round_number)
            reviewed = store.load()
            if (
                reviewed.phase != "REPAIR_REQUIRED"
                or reviewed.scope_digest != state.scope_digest
                or reviewed.predecessor_digest != (
                    prior.candidate_digest if prior is not None else None
                )
                or reviewed.claude_review_ref is None
                or reviewed.candidate_digest is None
            ):
                raise EngineExecutionError("prepare-repair cross-round lineage drifted")
            if prior is None:
                if reviewed.handoff_from_conversation_id is not None:
                    raise EngineExecutionError("prepare-repair unexpected initial handoff")
            elif reviewed.conversation_id == prior.conversation_id:
                if reviewed.handoff_from_conversation_id is not None:
                    raise EngineExecutionError("prepare-repair unexpected handoff marker")
            # Legacy handoffs changed conversation without persisting this marker.
            # The chained predecessor digest and bound review still establish lineage.
            elif reviewed.handoff_from_conversation_id not in {None, prior.conversation_id}:
                raise EngineExecutionError("prepare-repair handoff lineage drifted")
            review = store._read_bound_evidence(reviewed.claude_review_ref)
            if (
                review.get("candidate_digest") != reviewed.candidate_digest
                or review.get("disposition") not in {"PASS", "FINDINGS"}
            ):
                raise EngineExecutionError("prepare-repair review history evidence drifted")
            if reviewed.candidate_digest not in history:
                history += (reviewed.candidate_digest,)
            if reviewed.completed_review_digests != history:
                raise EngineExecutionError("prepare-repair review history lineage drifted")
            prior = reviewed


    def _validate_repair_obligation_binding(self, task_id: str, state: RoundState) -> None:
        """Check carried obligations against their durable decision and finding source."""
        store = self.engine._store(task_id, state.round_number)
        audit_decision = state.audit_decision_ref is not None
        decision_ref = state.audit_decision_ref if audit_decision else state.finding_decision_ref
        if decision_ref is None:
            raise EngineExecutionError("repair decision evidence is missing")
        decision = store._read_bound_evidence(decision_ref)
        finding_ref = state.audit_ref if audit_decision else state.claude_review_ref
        if finding_ref is None:
            raise EngineExecutionError("repair finding evidence is missing")
        finding_evidence = store._read_bound_evidence(finding_ref)
        if (
            decision.get("candidate_digest") != state.candidate_digest
            or decision.get("review_generation") != state.review_generation
            or decision.get("phase") != "REPAIR_REQUIRED"
            or (
                not audit_decision
                and finding_evidence.get("candidate_digest") != state.candidate_digest
            )
        ):
            raise EngineExecutionError("repair review or decision history binding drifted")
        findings = finding_evidence.get("findings", ())
        by_id = {item["finding_id"]: item for item in findings}
        decision_rows = decision.get("decisions", ())
        blocking_ids = tuple(
            item["finding_id"] for item in decision_rows
            if item.get("blocking") and item.get("disposition") in {"UPHOLD", "CARRY"}
        )
        if (
            blocking_ids != state.open_blocking_findings
            or blocking_ids != tuple(item.finding_id for item in state.repair_obligations)
        ):
            raise EngineExecutionError("repair obligation decision binding drifted")
        rows = {item["finding_id"]: item for item in decision_rows}
        prior_obligations = {}
        if state.round_number > 1:
            prior = self.engine._store(task_id, state.round_number - 1).load()
            prior_obligations = {item.finding_id: item for item in prior.repair_obligations}
        for obligation in state.repair_obligations:
            row = rows.get(obligation.finding_id)
            if row is None or not row.get("blocking") or row.get("disposition") not in {"UPHOLD", "CARRY"}:
                raise EngineExecutionError("repair obligation decision binding drifted")
            if row["disposition"] == "CARRY" and not audit_decision:
                if obligation != prior_obligations.get(obligation.finding_id):
                    raise EngineExecutionError("carried repair obligation binding drifted")
                continue
            finding = by_id.get(obligation.finding_id)
            if finding is None or (
                obligation.description != finding.get("description")
                or obligation.evidence_refs != tuple(finding.get("evidence_refs", finding.get("evidence", ())))
                or obligation.rationale != (row.get("rationale") or "")
                or obligation.closure_criterion != (row.get("closure_criterion") or "")
            ):
                raise EngineExecutionError("repair obligation evidence binding drifted")


    def abandon_provider(
        self, task_id: str, *, expected_round: int, expected_revision: int,
        expected_conversation: str, abandoned_registry_path: str,
        abandoned_registry_digest: str, abandoned_unit_id: str,
        abandoned_pid: int, abandoned_start_identity: str,
    ):
        """Root-only exact abandonment of one idle unpublished producer attempt.

        The non-quiescent receipt is historical evidence only. Resume must prove
        full current quiescence again and perform a fresh WORK invocation.
        """
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("abandon-provider is forbidden from an Agy provider invocation")
        with self.engine._task_operation(task_id):
            try:
                config = self.engine._config(task_id)
                workspace = self.engine._require_canonical_workspace(config)
                try:
                    Path.cwd().resolve().relative_to(workspace)
                except ValueError:
                    pass
                else:
                    raise EngineExecutionError("abandon-provider is forbidden from the canonical workspace")
                current = self.engine._status_unchecked(task_id)
                scope_digest = hashlib.sha256(json.dumps(config["scopes"], separators=(",", ":")).encode()).hexdigest()
                if (
                    current is None
                    or isinstance(expected_round, bool) or not isinstance(expected_round, int)
                    or isinstance(expected_revision, bool) or not isinstance(expected_revision, int)
                    or current.round_number != expected_round
                    or current.revision != expected_revision
                    or not isinstance(expected_conversation, str) or not expected_conversation.strip()
                    or current.conversation_id != expected_conversation
                    or config.get("conversation_id") != expected_conversation
                    or current.scope_digest != scope_digest
                ):
                    raise EngineExecutionError("abandon-provider task/round/revision/conversation/scope binding changed")
                if not _idle_unpublished_producing(current):
                    raise EngineExecutionError("abandon-provider requires an idle unpublished PRODUCING round")
                root = self.engine._task_dir(task_id) / "provider-evidence"
                unresolved = find_unresolved_active_provider_registries(root)
                selected = str(Path(abandoned_registry_path).resolve(strict=True))
                identity = ProcessIdentity(abandoned_pid, abandoned_start_identity)
                # Inventory detects ambiguity, but never chooses authority.
                if len(unresolved) > 1 or any(row.path != selected for row in unresolved):
                    raise EngineExecutionError("other unresolved ACTIVE provider registries require explicit recovery")
                if unresolved:
                    detected = unresolved[0]
                    if (detected.digest != abandoned_registry_digest
                        or detected.unit_id != abandoned_unit_id or detected.direct_identity != identity):
                        raise EngineExecutionError("exact binding does not match unresolved ACTIVE provider registry")
                receipt = reconcile_abandoned_provider_execution_unit(
                    root, registry_path=selected,
                    expected_registry_digest=abandoned_registry_digest,
                    expected_unit_id=abandoned_unit_id, expected_direct_identity=identity,
                    expected_quarantine=workspace,
                )
                # Out-of-scope entries never block abandonment; the orchestrator
                # decides whether to recover-generated or leave them.
                return AbandonProviderResult(receipt.path, receipt.digest,
                    self.engine._out_of_scope_entries(workspace, tuple(config["scopes"])))
            except (ExecutionUnitError, RoundStateError, OSError, ValueError, TypeError) as exc:
                raise EngineExecutionError(str(exc)) from exc


    def reconcile_dead_provider(self, task_id: str) -> dict[str, Any]:
        """Explicit Root/TO reconciliation of WORK attempts whose harness parent died.

        It settles a RECOVER_FINISHED attempt through recover-finish but never
        dispatches WORK: a RECOVER_CONTINUED continuation runs at the next
        run/resume/repair dispatch.
        """
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("reconcile-dead-provider is forbidden from an Agy provider invocation")
        with self.engine._task_operation(task_id):
            config = self.engine._config(task_id)
            workspace = self.engine._require_canonical_workspace(config)
            if Path.cwd().resolve().is_relative_to(workspace):
                raise EngineExecutionError("reconcile-dead-provider is forbidden from the canonical workspace")
            state = self.engine._status_unchecked(task_id)
            if not _idle_unpublished_producing(state):
                raise EngineExecutionError("reconcile-dead-provider requires an idle unpublished PRODUCING round")
            attempts = self._reconcile_dead_providers(task_id, config, workspace, state)
            result: dict[str, Any] = {
                "attempts": list(attempts),
                "out_of_scope_entries": list(self.engine._out_of_scope_entries(
                    workspace, tuple(config["scopes"]))),
            }
            finished = self._single_recover_finished(attempts)
            if finished is not None:
                result["recovered_phase"] = self.engine.recovery._recover_finish_locked(
                    task_id, provider_evidence=finished).phase
            return result


    def reconcile_dead_providers_before_dispatch(self, task_id: str) -> Optional[Path]:
        """Automatic WORK-dispatch reconciliation; the caller holds the task lock.

        Returns a RECOVER_FINISHED attempt for the caller to settle through
        recover-finish. Only an idle unpublished PRODUCING round is eligible;
        otherwise nothing is written and existing checks keep failing closed.
        """
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            return None
        config = self.engine._config(task_id)
        if config.get("safety_warning") is not None:
            return None
        state = self.engine._status_unchecked(task_id)
        if not _idle_unpublished_producing(state):
            return None
        workspace = self.engine._require_canonical_workspace(config)
        return self._single_recover_finished(
            self._reconcile_dead_providers(task_id, config, workspace, state))


    @staticmethod
    def _single_recover_finished(rows) -> Optional[Path]:
        finished = [Path(row["attempt"]) for row in rows if row["classification"] == "RECOVER_FINISHED"]
        if len(finished) > 1:
            raise EngineExecutionError(
                "several dead provider attempts carry recoverable finishes; explicit Root recovery required")
        return finished[0] if finished else None


    def _reconcile_dead_providers(self, task_id: str, config: dict, workspace: Path,
                                  state: RoundState) -> tuple[dict, ...]:
        scopes = tuple(config["scopes"])
        try:
            rows = reconcile_dead_provider_attempts(
                self.engine._task_dir(task_id) / "provider-evidence",
                expected_quarantine=workspace,
                current_digests=lambda: (self.engine._candidate_digest(workspace),
                                         self.engine._source_scope_digest(workspace, scopes)),
            )
        except (ExecutionUnitError, OSError, ValueError, TypeError) as exc:
            raise EngineExecutionError(str(exc)) from exc
        for row in rows:
            if row["classification"] == "ABANDONED" and row.get("receipt_digest"):
                self._mark_dead_harness(Path(row["attempt"]), row)
        dead = self.dead_streamless_attempts(task_id)
        pending, escalations = self.recovery_continuation_plan(task_id, state.round_number)
        classified = []
        for row in rows:
            attempt = Path(row["attempt"])
            if row["classification"] == "RECOVER_FINISHED" or attempt not in dead:
                classified.append(row)
                continue
            if attempt in pending:
                row = row | {"classification": "RECOVER_CONTINUED",
                             "continuation": "pending-next-dispatch"}
            elif attempt in escalations:
                row = row | {"classification": "ABANDONED", "continuation": "none",
                             "escalate": "automatic recovery continuation also stopped; Claude fallback"}
            else:
                consumed = (attempt / RECOVERY_CLAIM_FILENAME).is_file()
                row = row | {"classification": "ABANDONED",
                             "continuation": "consumed" if consumed else "none"}
            classified.append(row)
        return tuple(classified)


    def dead_streamless_attempts(self, task_id: str) -> dict[Path, dict]:
        """Unsettled native attempts that can never settle from their own evidence.

        Either the ACTIVE unit carries an exactly bound abandonment receipt, or
        the unit was closed quiescent (for example by a failed recover-finish)
        while no redacted stream was ever persisted.
        """
        root = self.engine._task_dir(task_id) / "provider-evidence"
        if not root.is_dir():
            return {}
        try:
            abandoned = find_abandoned_provider_attempts(root)
        except ExecutionUnitError as exc:
            raise EngineExecutionError(str(exc)) from exc
        dead: dict[Path, dict] = {}
        for outcome_path in sorted(root.glob("work-*/outcome.json")):
            attempt = outcome_path.parent.resolve()
            try:
                outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise EngineExecutionError("provider outcome is invalid") from exc
            if (not isinstance(outcome, dict) or outcome.get("execution_mode") != "native-boost"
                    or outcome.get("settled") is True or outcome.get("finish") is not None):
                continue
            if attempt in abandoned:
                dead[attempt] = outcome
                continue
            unit = attempt / "execution-unit"
            registry = unit / "execution-unit-registry.json"
            closure = unit / "execution-unit-closure.json"
            if (registry.is_symlink() or closure.is_symlink() or not registry.is_file()
                    or not closure.is_file() or provider_stream_available(attempt, outcome)):
                continue
            try:
                closed = (json.loads(registry.read_bytes()).get("state") == "CLOSED"
                          and json.loads(closure.read_bytes()).get("quiescent") is True)
            except (OSError, ValueError) as exc:
                raise EngineExecutionError("provider execution-unit evidence is invalid") from exc
            if closed:
                dead[attempt] = outcome
        return dead


    @staticmethod
    def _mark_dead_harness(attempt: Path, row: dict) -> None:
        payload = (json.dumps({
            "schema_version": "agy-dead-harness-reconciliation-v1",
            "attempt": str(attempt), "reason": row.get("reason"),
            "abandonment_receipt_digest": row["receipt_digest"],
        }, sort_keys=True) + "\n").encode("utf-8")
        try:
            with open(attempt / DEAD_HARNESS_MARKER_FILENAME, "xb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
        except FileExistsError:
            pass


    def recovery_continuation_plan(self, task_id: str, round_number: int
                                   ) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
        """Current-round dead attempts owed one continuation, and dead continuations.

        Only dead-harness attempts qualify: one reconciled by this harness (its
        marker) or one left CLOSED but unsettled without a stream. An attempt
        Root abandoned explicitly is history only.
        """
        pending, escalations = [], []
        for attempt, outcome in self.dead_streamless_attempts(task_id).items():
            if outcome.get("task_id") != task_id or outcome.get("round_number") != round_number:
                continue
            explicit = ((attempt / "execution-unit" / "execution-unit-abandonment.json").is_file()
                        and not (attempt / DEAD_HARNESS_MARKER_FILENAME).is_file())
            if explicit:
                continue
            if outcome.get("recovery_of"):
                escalations.append(attempt)
            elif not (attempt / RECOVERY_CLAIM_FILENAME).exists():
                pending.append(attempt)
        return tuple(pending), tuple(escalations)


    def claim_recovery_continuation(self, task_id: str, attempts: tuple[str, ...],
                                    state: RoundState) -> None:
        """Durably consume the single automatic continuation of each dead attempt."""
        for raw in attempts:
            attempt = Path(raw)
            receipt = attempt / "execution-unit" / "execution-unit-abandonment.json"
            payload = (json.dumps({
                "schema_version": "agy-recovery-continuation-v1", "task_id": task_id,
                "round_number": state.round_number, "revision": state.revision,
                "dead_attempt": str(attempt),
                "abandonment_receipt_digest": hashlib.sha256(receipt.read_bytes()).hexdigest()
                    if receipt.is_file() else None,
                "claimed_at": datetime.now(timezone.utc).isoformat(),
            }, sort_keys=True) + "\n").encode("utf-8")
            try:
                with open(attempt / RECOVERY_CLAIM_FILENAME, "xb") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
            except FileExistsError as exc:
                raise EngineExecutionError("recovery continuation was already consumed") from exc
