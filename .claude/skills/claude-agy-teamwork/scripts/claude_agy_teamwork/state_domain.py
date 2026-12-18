"""Value objects and invariants for an Agy candidate review round."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Optional


SCHEMA_VERSION = "claude-agy-round-state-v1"
PHASES = {"PRODUCING", "FROZEN", "REVIEWED", "CLEAN", "REPAIR_REQUIRED"}
DECISIONS = {"UPHOLD", "DUPLICATE", "DOWNGRADE", "OUT_OF_SCOPE", "REJECT", "RESOLVED", "CARRY"}


class RoundStateError(RuntimeError):
    """The requested transition violates the canonical round contract."""


def _require_digest(value: Optional[str], *, nullable: bool = False) -> None:
    if nullable and value is None:
        return
    if not isinstance(value, str) or len(value) != 64:
        raise RoundStateError("expected a SHA-256 digest")
    try:
        int(value, 16)
    except ValueError as exc:
        raise RoundStateError("expected a SHA-256 digest") from exc


def _require_strings(values: Iterable[str], *, field_name: str, unique: bool = True) -> tuple[str, ...]:
    result = tuple(values)
    if any(not isinstance(item, str) or not item.strip() for item in result):
        raise RoundStateError(f"{field_name} must contain non-empty strings")
    if unique and len(set(result)) != len(result):
        raise RoundStateError(f"{field_name} must not contain duplicates")
    return result


@dataclass(frozen=True)
class FinishResult:
    work_summary: str
    tests_run: tuple[str, ...]
    repair_evidence: tuple[str, ...]
    internal_review_completed: bool
    unresolved_blockers: tuple[str, ...]
    extra_fields: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if not isinstance(self.work_summary, str):
            raise RoundStateError("finish work_summary must be a string")
        for name in ("tests_run", "repair_evidence", "unresolved_blockers"):
            values = getattr(self, name)
            if not isinstance(values, (tuple, list)) or any(not isinstance(item, str) for item in values):
                raise RoundStateError(f"{name} must contain strings")
        if not isinstance(self.internal_review_completed, bool):
            raise RoundStateError("internal_review_completed must be boolean")
        if not isinstance(self.extra_fields, dict):
            raise RoundStateError("extra finish fields must be an object")


@dataclass(frozen=True)
class AuditFinding:
    finding_id: str
    description: str
    violated_obligation: str
    evidence_refs: tuple[str, ...]

    def validate(self) -> None:
        if not isinstance(self.finding_id, str) or not self.finding_id.strip():
            raise RoundStateError("audit finding requires finding_id")
        if not isinstance(self.description, str) or not self.description.strip():
            raise RoundStateError("audit finding requires description")
        if not isinstance(self.violated_obligation, str) or not self.violated_obligation.strip():
            raise RoundStateError("audit finding requires violated_obligation")
        _require_strings(self.evidence_refs, field_name="audit finding evidence_refs")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AuditFinding:
        if not isinstance(data, dict):
            raise RoundStateError("audit finding must be an object")
        finding_id = data.get("finding_id", "")
        description = data.get("description", "")
        violated = data.get("violated_accepted_obligation") or data.get("violated_obligation", "")
        evidence = data.get("evidence_refs") or data.get("evidence", ())
        return cls(
            finding_id=finding_id,
            description=description,
            violated_obligation=violated,
            evidence_refs=tuple(evidence),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "description": self.description,
            "violated_obligation": self.violated_obligation,
            "violated_accepted_obligation": self.violated_obligation,
            "evidence_refs": list(self.evidence_refs),
        }


@dataclass(frozen=True)
class FindingDecision:
    finding_id: str
    disposition: str
    blocking: bool
    evidence_refs: tuple[str, ...] = ()
    duplicate_of: Optional[str] = None
    rationale: Optional[str] = None
    closure_criterion: Optional[str] = None

    def validate(self) -> None:
        if not isinstance(self.finding_id, str) or not self.finding_id.strip():
            raise RoundStateError("finding decision requires finding_id")
        if self.disposition not in DECISIONS:
            raise RoundStateError("unsupported finding disposition")
        if not isinstance(self.blocking, bool):
            raise RoundStateError("finding decision blocking must be boolean")
        _require_strings(self.evidence_refs, field_name="evidence_refs")
        if self.disposition == "RESOLVED" and not self.evidence_refs:
            raise RoundStateError("RESOLVED requires evidence")
        if self.disposition == "DUPLICATE" and not self.duplicate_of:
            raise RoundStateError("DUPLICATE requires duplicate_of")
        if self.disposition in {"UPHOLD", "CARRY"} and not self.blocking:
            raise RoundStateError(f"{self.disposition} must remain blocking")
        if self.disposition == "UPHOLD" and (
            not isinstance(self.rationale, str)
            or not self.rationale.strip()
            or not isinstance(self.closure_criterion, str)
            or not self.closure_criterion.strip()
        ):
            raise RoundStateError("UPHOLD requires rationale and closure_criterion")
        if self.disposition == "DUPLICATE" and self.blocking:
            raise RoundStateError("DUPLICATE cannot remain blocking")
        if self.disposition in {"DOWNGRADE", "OUT_OF_SCOPE", "REJECT", "RESOLVED"} and self.blocking:
            raise RoundStateError(f"{self.disposition} cannot remain blocking")


@dataclass(frozen=True)
class EvidenceRef:
    path: str
    digest: str


@dataclass(frozen=True)
class ReproductionCase:
    case_id: str
    cause: str
    setup_input: str
    expected_result: str
    closure_criterion: str

    def validate(self):
        for key, value in asdict(self).items():
            if not isinstance(value, str) or not value.strip():
                raise RoundStateError(f"case {key} is required")


@dataclass(frozen=True)
class RepairObligation:
    finding_id: str
    description: str
    evidence_refs: tuple[str, ...]
    rationale: str
    closure_criterion: str
    cases: tuple[ReproductionCase, ...] = ()

    def validate(self) -> None:
        for field_name in (
            "finding_id", "description", "rationale", "closure_criterion"
        ):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value.strip():
                raise RoundStateError(f"repair obligation {field_name} is required")
        _require_strings(self.evidence_refs, field_name="repair obligation evidence_refs")
        for case in self.cases:
            case.validate()
        if len({case.case_id for case in self.cases}) != len(self.cases):
            raise RoundStateError("duplicate case identity")


def obligation_cases(item):
    # A legacy finding remains one case. Unknown setup is labelled explicitly;
    # existing description/refs/criterion are preserved, never invented evidence.
    return item.cases or (ReproductionCase(item.finding_id, item.description,
        "Legacy finding; setup not separately recorded. Evidence: " + "; ".join(item.evidence_refs),
        item.closure_criterion, item.closure_criterion),)


def obligation_packet(item):
    return {"issue_id": item.finding_id, "cause": item.description,
            "cases": [asdict(case) for case in obligation_cases(item)]}


@dataclass(frozen=True)
class FindingArbiterResult:
    execution_id: str
    candidate_digest: str
    review_generation: int
    decisions: tuple[FindingDecision, ...]
    audit_digest: Optional[str] = None
    finding_content_digest: Optional[str] = None

    def validate(self) -> None:
        if not isinstance(self.execution_id, str) or not self.execution_id.strip():
            raise RoundStateError("Finding Arbiter execution_id is required")
        _require_digest(self.candidate_digest)
        if isinstance(self.review_generation, bool) or self.review_generation < 3:
            raise RoundStateError("Finding Arbiter result requires generation 3+")
        for decision in self.decisions:
            decision.validate()
        if self.audit_digest is not None:
            _require_digest(self.audit_digest)
        if self.finding_content_digest is not None:
            _require_digest(self.finding_content_digest)


@dataclass(frozen=True)
class AuditExecutionResult:
    execution_id: str
    evidence_path: str
    evidence_digest: str
    disposition: str
    findings: tuple[dict[str, Any], ...] = ()

    def validate(self) -> None:
        if not isinstance(self.execution_id, str) or not self.execution_id.strip():
            raise RoundStateError("Audit execution_id is required")
        if not isinstance(self.evidence_path, str) or not self.evidence_path.strip():
            raise RoundStateError("Audit evidence_path is required")
        _require_digest(self.evidence_digest)
        if self.disposition not in {"PASS", "FINDINGS"}:
            raise RoundStateError("Audit disposition must be PASS or FINDINGS")
        if not isinstance(self.findings, (tuple, list)):
            raise RoundStateError("Audit findings must be a sequence")
        if self.disposition == "PASS" and self.findings:
            raise RoundStateError("Audit PASS cannot contain findings")
        if self.disposition == "FINDINGS" and not self.findings:
            raise RoundStateError("Audit FINDINGS requires findings")



@dataclass(frozen=True)
class OperationState:
    kind: str
    status: str
    attempt_id: str
    error: Optional[str] = None


@dataclass(frozen=True)
class ProductionHandoff:
    """Original production context, retained across one explicit conversation reset."""

    task_id: str
    original_revision: int
    original_conversation_id: str
    goal_digest: str
    canonical_workspace_path: str
    workspace_identity: str
    live_workspace_digest: str
    scope_digest: str
    predecessor_digest: str
    repair_obligations_digest: str
    review_history_digest: str
    production_reframe_ref: Optional[EvidenceRef]


@dataclass(frozen=True)
class RoundState:
    round_number: int
    conversation_id: Optional[str]
    scope_digest: str
    predecessor_digest: Optional[str]
    phase: str = "PRODUCING"
    candidate_digest: Optional[str] = None
    candidate_path: Optional[str] = None
    finish: Optional[FinishResult] = None
    claude_review_ref: Optional[EvidenceRef] = None
    finding_decision_ref: Optional[EvidenceRef] = None
    completed_review_digests: tuple[str, ...] = ()
    open_blocking_findings: tuple[str, ...] = ()
    repair_obligations: tuple[RepairObligation, ...] = ()
    active_operation: Optional[OperationState] = None
    finalize_failures: int = 0
    finalize_retry_limit: int = 2
    finalize_retry_resolution: Optional[str] = None
    revision: int = 1
    audit_ref: Optional[EvidenceRef] = None
    audit_decision_ref: Optional[EvidenceRef] = None
    production_reframe_ref: Optional[EvidenceRef] = None
    handoff_from_conversation_id: Optional[str] = None
    latest_basis: Optional[dict[str, Any]] = None
    current_checks: tuple[dict[str, Any], ...] = ()
    production_handoff: Optional[ProductionHandoff] = None
    schema_version: str = SCHEMA_VERSION

    @property
    def review_generation(self) -> int:
        return len(self.completed_review_digests)
