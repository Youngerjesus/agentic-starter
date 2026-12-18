"""Compatible round store surface composed from responsibility-owned state services."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional
from claude_agy_teamwork.state_domain import (
    RoundStateError,
    _require_digest,
    _require_strings,
    FinishResult,
    AuditFinding,
    FindingDecision,
    EvidenceRef,
    ReproductionCase,
    RepairObligation,
    obligation_cases,
    obligation_packet,
    FindingArbiterResult,
    AuditExecutionResult,
    OperationState,
    ProductionHandoff,
    RoundState,
    SCHEMA_VERSION,
    PHASES,
    DECISIONS,
)
from claude_agy_teamwork import state_persistence
from claude_agy_teamwork import state_checkpoint
from claude_agy_teamwork import state_production
from claude_agy_teamwork import state_submission
from claude_agy_teamwork import state_review
from claude_agy_teamwork import state_audit

class RoundStateStore:
    """Locked, atomic persistence for one round's single source of truth."""

    STATE_FILENAME = "round-state.json"
    REVIEW_FILENAME = "claude-review.json"
    DECISION_FILENAME = "finding-decision.json"
    AUDIT_FILENAME = "audit.json"
    AUDIT_DECISION_FILENAME = "audit-decision.json"
    PRODUCTION_REFRAME_FILENAME = "production-reframe.json"

    def __init__(self, round_dir: Path, *, round_number: int) -> None:
        if isinstance(round_number, bool) or round_number < 1:
            raise RoundStateError("round_number must be positive")
        self.round_dir = Path(round_dir)
        self.round_number = round_number
        self.state_path = self.round_dir / self.STATE_FILENAME
        self.lock_path = self.round_dir / ".round.lock"

    def _lock(self) -> Iterator[None]:
        return state_persistence._lock(self)

    @staticmethod
    def _finish_from(value: Optional[dict[str, Any]]) -> Optional[FinishResult]:
        return state_persistence._finish_from(value)

    @staticmethod
    def _evidence_from(value: Optional[dict[str, Any]]) -> Optional[EvidenceRef]:
        return state_persistence._evidence_from(value)

    @staticmethod
    def _operation_from(value: Optional[dict[str, Any]]) -> Optional[OperationState]:
        return state_persistence._operation_from(value)

    @staticmethod
    def _obligations_from(values: list[dict[str, Any]]) -> tuple[RepairObligation, ...]:
        return state_persistence._obligations_from(values)

    @classmethod
    def _handoff_from(cls, value: Optional[dict[str, Any]]) -> Optional[ProductionHandoff]:
        return state_persistence._handoff_from(cls, value)

    def _decode(self, value: dict[str, Any]) -> RoundState:
        return state_persistence._decode(self, value)

    def _validate_state(self, state: RoundState) -> None:
        return state_persistence._validate_state(self, state)

    def _atomic_write_json(self, path: Path, value: dict[str, Any]) -> EvidenceRef:
        return state_persistence._atomic_write_json(self, path, value)

    def _write_state(self, state: RoundState) -> RoundState:
        return state_persistence._write_state(self, state)

    def _load_unlocked(self) -> RoundState:
        return state_persistence._load_unlocked(self)

    def create(self, *, conversation_id: Optional[str], scope_digest: str, predecessor_digest: Optional[str], carried_blocking_findings: Iterable[str]=(), carried_repair_obligations: Iterable[RepairObligation]=(), completed_review_digests: Iterable[str]=(), handoff_from_conversation_id: Optional[str]=None, latest_basis: Optional[dict[str, Any]]=None) -> RoundState:
        return state_persistence.create(self, conversation_id=conversation_id, scope_digest=scope_digest, predecessor_digest=predecessor_digest, carried_blocking_findings=carried_blocking_findings, carried_repair_obligations=carried_repair_obligations, completed_review_digests=completed_review_digests, handoff_from_conversation_id=handoff_from_conversation_id, latest_basis=latest_basis)

    def load(self) -> RoundState:
        return state_persistence.load(self)

    def install_latest_basis(self, expected, basis):
        return state_checkpoint.install_latest_basis(self, expected, basis)

    def reserve_check(self, check_id):
        return state_checkpoint.reserve_check(self, check_id)

    def complete_check(self, check_id, record):
        return state_checkpoint.complete_check(self, check_id, record)

    def mark_check_launch_failed(self, check_id):
        return state_checkpoint.mark_check_launch_failed(self, check_id)

    def abandon_check(self, *, expected_revision, expected_attempt, expected_candidate_digest, external_quiescence_confirmed=False):
        return state_checkpoint.abandon_check(self, expected_revision=expected_revision, expected_attempt=expected_attempt, expected_candidate_digest=expected_candidate_digest, external_quiescence_confirmed=external_quiescence_confirmed)

    @staticmethod
    def _confirm_closure(state, review, case_ids, *, final=False):
        return state_checkpoint._confirm_closure(state, review, case_ids, final=final)

    @staticmethod
    def _repair_obligations_digest(obligations: tuple[RepairObligation, ...]) -> str:
        return state_production._repair_obligations_digest(obligations)

    @staticmethod
    def _review_history_digest(completed_review_digests: tuple[str, ...]) -> str:
        return state_production._review_history_digest(completed_review_digests)

    @staticmethod
    def _validate_reframe_input(*, directive: str, finding_outcomes: dict[str, str], expected_findings: tuple[str, ...]) -> dict[str, str]:
        return state_production._validate_reframe_input(directive=directive, finding_outcomes=finding_outcomes, expected_findings=expected_findings)

    @staticmethod
    def _validate_reframe_lineage(state: RoundState) -> None:
        return state_production._validate_reframe_lineage(state)

    def record_production_reframe(self, *, task_id: str, goal_digest: str, live_workspace_digest: str, canonical_workspace_path: str, workspace_identity: str, directive: str, finding_outcomes: dict[str, str], abandoned_execution_receipts: tuple[EvidenceRef, ...]) -> RoundState:
        return state_production.record_production_reframe(self, task_id=task_id, goal_digest=goal_digest, live_workspace_digest=live_workspace_digest, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity, directive=directive, finding_outcomes=finding_outcomes, abandoned_execution_receipts=abandoned_execution_receipts)

    def _validate_reframe_bindings(self, evidence: dict[str, Any], state: RoundState, *, task_id: str, goal_digest: str, live_workspace_digest: Optional[str], canonical_workspace_path: str, workspace_identity: str) -> None:
        return state_production._validate_reframe_bindings(self, evidence, state, task_id=task_id, goal_digest=goal_digest, live_workspace_digest=live_workspace_digest, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity)

    def read_production_reframe(self, *, task_id: str, goal_digest: str, live_workspace_digest: str, canonical_workspace_path: str, workspace_identity: str) -> Optional[dict[str, Any]]:
        return state_production.read_production_reframe(self, task_id=task_id, goal_digest=goal_digest, live_workspace_digest=live_workspace_digest, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity)

    def read_production_reframe_for_producer(self, *, task_id: str, goal_digest: str, canonical_workspace_path: str, workspace_identity: str) -> Optional[dict[str, Any]]:
        return state_production.read_production_reframe_for_producer(self, task_id=task_id, goal_digest=goal_digest, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity)

    def _production_reframe_context(self, state: RoundState, *, task_id: str, goal_digest: str, canonical_workspace_path: str, workspace_identity: str) -> RoundState:
        return state_production._production_reframe_context(self, state, task_id=task_id, goal_digest=goal_digest, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity)

    def prepare_production_handoff(self, *, expected_state: RoundState, handoff: ProductionHandoff) -> RoundState:
        return state_production.prepare_production_handoff(self, expected_state=expected_state, handoff=handoff)

    def reserve_handoff_start(self) -> RoundState:
        return state_production.reserve_handoff_start(self)

    def bind_producing_conversation(self, conversation_id: str) -> RoundState:
        return state_production.bind_producing_conversation(self, conversation_id)

    def transition_observed_binding(self, conversation_id, receipt, task_owner, *, restore=False):
        return state_production.transition_observed_binding(self, conversation_id, receipt, task_owner, restore=restore)

    def freeze(self, *, candidate_digest: str, candidate_path: str, conversation_id: Optional[str]=None) -> RoundState:
        return state_submission.freeze(self, candidate_digest=candidate_digest, candidate_path=candidate_path, conversation_id=conversation_id)

    def record_finish(self, finish: FinishResult) -> RoundState:
        return state_submission.record_finish(self, finish)

    def recover_submission(self, *, candidate_digest: str, candidate_path: str, conversation_id: str, finish: FinishResult, review: Optional[dict]=None) -> RoundState:
        return state_submission.recover_submission(self, candidate_digest=candidate_digest, candidate_path=candidate_path, conversation_id=conversation_id, finish=finish, review=review)

    def approve_finalize_retry(self, *, conversation_id: str, candidate_digest: str, additional_attempts: int, cause_resolution: str) -> RoundState:
        return state_submission.approve_finalize_retry(self, conversation_id=conversation_id, candidate_digest=candidate_digest, additional_attempts=additional_attempts, cause_resolution=cause_resolution)

    def begin_finalize_only(self, *, conversation_id: str, candidate_digest: str, attempt_id: str) -> RoundState:
        return state_submission.begin_finalize_only(self, conversation_id=conversation_id, candidate_digest=candidate_digest, attempt_id=attempt_id)

    def fail_finalize_only(self, *, attempt_id: str, error: str) -> RoundState:
        return state_submission.fail_finalize_only(self, attempt_id=attempt_id, error=error)

    def complete_finalize_only(self, *, conversation_id: str, candidate_digest: str, finish: FinishResult, attempt_id: str) -> RoundState:
        return state_submission.complete_finalize_only(self, conversation_id=conversation_id, candidate_digest=candidate_digest, finish=finish, attempt_id=attempt_id)

    def _unbound_current_audit(self, filename: str, state: RoundState) -> bool:
        return state_audit._unbound_current_audit(self, filename, state)

    def rebind_snapshot(self, *, candidate_digest: str, candidate_path: str) -> RoundState:
        return state_submission.rebind_snapshot(self, candidate_digest=candidate_digest, candidate_path=candidate_path)

    def record_claude_review(self, review: dict[str, Any]) -> RoundState:
        return state_review.record_claude_review(self, review)

    def _read_bound_evidence(self, evidence: EvidenceRef) -> dict[str, Any]:
        return state_persistence._read_bound_evidence(self, evidence)

    def review_findings(self) -> tuple[dict[str, Any], ...]:
        return state_review.review_findings(self)

    def record_finding_decision(self, *, decisions: Iterable[FindingDecision], arbiter_result: Optional[FindingArbiterResult]=None) -> RoundState:
        return state_review.record_finding_decision(self, decisions=decisions, arbiter_result=arbiter_result)

    @staticmethod
    def _validate_execution_evidence(provenance: Any) -> None:
        return state_audit._validate_execution_evidence(provenance)

    def _task_config_path(self) -> Path:
        return state_audit._task_config_path(self)

    def _require_authoritative_task_config(self) -> dict[str, Any]:
        return state_audit._require_authoritative_task_config(self)

    def _authoritative_task_config(self) -> Optional[dict[str, Any]]:
        return state_audit._authoritative_task_config(self)

    def _validate_audit_bindings(self, audit: dict[str, Any], state: RoundState, *, task_id: Optional[str]=None, canonical_workspace_path: Optional[str]=None, workspace_identity: Optional[str]=None, scope_digest: Optional[str]=None, require_task_config: bool=False) -> None:
        return state_audit._validate_audit_bindings(self, audit, state, task_id=task_id, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity, scope_digest=scope_digest, require_task_config=require_task_config)

    def read_audit(self, *, task_id: Optional[str]=None, canonical_workspace_path: Optional[str]=None, workspace_identity: Optional[str]=None, scope_digest: Optional[str]=None) -> dict[str, Any]:
        return state_audit.read_audit(self, task_id=task_id, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity, scope_digest=scope_digest)

    def audit_findings(self, *, task_id: Optional[str]=None, canonical_workspace_path: Optional[str]=None, workspace_identity: Optional[str]=None, scope_digest: Optional[str]=None) -> tuple[dict[str, Any], ...]:
        return state_audit.audit_findings(self, task_id=task_id, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity, scope_digest=scope_digest)

    def record_audit(self, *, task_id: str, scope_digest: str, canonical_workspace_path: str, workspace_identity: str, conversation_id: str, candidate_digest: str, execution_provenance: dict[str, Any], findings: Iterable[dict[str, Any] | AuditFinding]) -> RoundState:
        return state_audit.record_audit(self, task_id=task_id, scope_digest=scope_digest, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity, conversation_id=conversation_id, candidate_digest=candidate_digest, execution_provenance=execution_provenance, findings=findings)

    def record_audit_admission(self, *, decisions: Iterable[FindingDecision], arbiter_result: Optional[FindingArbiterResult]=None, task_id: Optional[str]=None, canonical_workspace_path: Optional[str]=None, workspace_identity: Optional[str]=None, scope_digest: Optional[str]=None) -> RoundState:
        return state_audit.record_audit_admission(self, decisions=decisions, arbiter_result=arbiter_result, task_id=task_id, canonical_workspace_path=canonical_workspace_path, workspace_identity=workspace_identity, scope_digest=scope_digest)


    def freeze_and_record_finish(self, *, candidate_digest: str, candidate_path: str, finish: FinishResult, conversation_id: Optional[str] = None) -> RoundState:
        return state_submission.freeze_and_record_finish(self, candidate_digest=candidate_digest, candidate_path=candidate_path, finish=finish, conversation_id=conversation_id)
