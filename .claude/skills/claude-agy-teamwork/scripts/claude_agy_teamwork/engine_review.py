"""Independent CRO review, finding decisions and terminal audit."""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import runpy
import sys
import shutil
import uuid
from pathlib import Path
from typing import Any, Optional


from claude_agy_teamwork.provider_runtime import build_claude_audit_prompt, run_finding_arbiter, run_read_only_audit
from claude_agy_teamwork.round_state import AuditExecutionResult, FindingArbiterResult, FindingDecision, RoundState, RoundStateError


from claude_agy_teamwork.engine_contracts import EngineExecutionError

def run_quality_report(*args, **kwargs):
    # Resolve the installed helper independently of the frozen reviewed snapshot.
    wrapper = Path(__file__).resolve().parents[3] / "claude-review/scripts/quality_report.py"
    return runpy.run_path(str(wrapper))["run_quality_report"](*args, **kwargs)


class ReviewOperations:
    def __init__(self, engine):
        self.engine = engine

    @staticmethod
    def _task_source_instructions(config):
        from claude_agy_teamwork.task_sources import source_paths, source_instructions
        return source_instructions(source_paths(config))

    def import_review(self, task_id: str, *, review: dict[str, Any]) -> RoundState:
        """Persist a review bundle returned by Root's direct CRO invocation."""
        with self.engine._task_operation(task_id):
            self.engine._require_no_warning_hold(task_id)
            self.engine._require_agy_owner(task_id)
            current = self.engine._status_unchecked(task_id)
            if current is None:
                raise EngineExecutionError("task has no round")
            if current.phase != "FROZEN" and not (current.latest_basis and current.phase == 'REVIEWED' and current.finding_decision_ref is None):
                raise EngineExecutionError(
                    f"review import requires a frozen round; current phase is {current.phase}"
                )
            if current.candidate_path is None or current.candidate_digest is None:
                raise EngineExecutionError("frozen candidate binding is incomplete")
            supplied_digest = review.get("candidate_digest") if isinstance(review, dict) else None
            if supplied_digest != current.candidate_digest:
                raise EngineExecutionError(
                    f"candidate digest mismatch: {supplied_digest} != {current.candidate_digest}"
                )
            candidate_path = self.engine._require_round_snapshot(
                task_id, current.round_number, Path(current.candidate_path)
            )
            if self.engine._observe_snapshot_warning(task_id, current, candidate_path):
                return current
            try:
                reviewed = self.engine._store(task_id, current.round_number).record_claude_review(review)
            except RoundStateError as exc:
                raise EngineExecutionError(str(exc)) from exc
            if self.engine._observe_snapshot_warning(task_id, reviewed, candidate_path):
                return reviewed
            if review.get("disposition") == "PASS":
                store = self.engine._store(task_id, current.round_number)
                sidecar = store.round_dir / f"{Path(reviewed.claude_review_ref.path).stem}-static-analysis.json"
                detail_sidecar = store.round_dir / f"{Path(reviewed.claude_review_ref.path).stem}-static-analysis-detail.json"
                kwargs = {}
                try:
                    sig = inspect.signature(run_quality_report)
                    if "detail_output_path" in sig.parameters or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                    ):
                        kwargs["detail_output_path"] = detail_sidecar
                except (ValueError, TypeError):
                    pass
                try:
                    report = run_quality_report(
                        candidate_path, tuple(self.engine._config(task_id)["scopes"]), **kwargs
                    )

                except Exception as exc:
                    # Adapter failure is disclosed separately from the validated review.
                    report = {"execution_status": "incomplete", "diagnostics": [],
                              "limitations": [f"Static analysis adapter unavailable: {type(exc).__name__}: {exc}"],
                              "review_disposition": "not_assessed"}
                changed = self.engine._observe_snapshot_warning(task_id, reviewed, candidate_path)
                if changed:
                    report.update(execution_status="incomplete", source_modified=True)
                    report.setdefault("limitations", []).append("Frozen source changed during static analysis; existing safety warning applies")
                saved_report = None
                try:
                    with sidecar.open("x", encoding="utf-8") as destination:
                        destination.write(json.dumps(report, ensure_ascii=False))
                    saved_report = str(sidecar)
                except OSError as output_error:
                    report["execution_status"] = "incomplete"
                    report.setdefault("limitations", []).append(
                        f"Static analysis report persistence failed for {sidecar}: {type(output_error).__name__}: {output_error}"
                    )
                print(json.dumps({
                    "review_disposition": "PASS",
                    "static_analysis_status": report["execution_status"],
                    "static_analysis_report": saved_report,
                    "static_analysis": report,
                }, ensure_ascii=False), file=sys.stderr)
                if changed:
                    return reviewed
            return reviewed


    def decide(
        self,
        task_id: str,
        *,
        decisions: tuple[FindingDecision, ...],
    ) -> RoundState:
        with self.engine._task_operation(task_id):
            return self._decide_locked(task_id, decisions=decisions)


    def _decide_locked(
        self, task_id: str, *, decisions: tuple[FindingDecision, ...]
    ) -> RoundState:
        self.engine._require_no_warning_hold(task_id)
        self.engine._require_agy_owner(task_id)
        current = self.engine._status_unchecked(task_id)
        if current is None:
            raise EngineExecutionError("task has no round")
        store = self.engine._store(task_id, current.round_number)
        if current.candidate_path and self.engine._observe_snapshot_warning(task_id, current,
            self.engine._require_round_snapshot(task_id, current.round_number, Path(current.candidate_path))):
            return current
        if current.latest_basis and current.active_operation is not None:
            raise RoundStateError('current operation outcome is unknown')
        review_findings = store.review_findings()
        new_ids = {
            item["finding_id"] for item in review_findings
            if item["status"] in {"NEW", "REOPENED"}
        }
        arbiter_result: Optional[FindingArbiterResult] = None
        rows = decisions
        if current.latest_basis is None and current.review_generation >= 3 and new_ids:
            prior_admitted_findings = self.engine._collect_prior_admitted_findings(
                task_id, current.round_number
            )
            if new_ids & {item.finding_id for item in decisions}:
                raise EngineExecutionError(
                    "generation 3+ new findings are decided only by the Harness-launched Arbiter"
                )
            if current.candidate_path is None or current.candidate_digest is None:
                raise EngineExecutionError("reviewed candidate binding is incomplete")
            candidate_path = self.engine._require_round_snapshot(
                task_id, current.round_number, Path(current.candidate_path)
            )
            target_findings = tuple(item for item in review_findings if item["finding_id"] in new_ids)
            try:
                sig = inspect.signature(self.engine.arbiter_executor)
                accepts_prior = "prior_admitted_findings" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
            except (ValueError, TypeError):
                accepts_prior = True

            if accepts_prior:
                arbiter_result = self.engine.arbiter_executor(
                    candidate_path, current.candidate_digest,
                    current.review_generation,
                    target_findings,
                    self.engine._config(task_id)["goal"],
                    prior_admitted_findings=prior_admitted_findings,
                )
            else:
                arbiter_result = self.engine.arbiter_executor(
                    candidate_path, current.candidate_digest,
                    current.review_generation,
                    target_findings,
                    self.engine._config(task_id)["goal"],
                )
            rows = decisions + arbiter_result.decisions
        return store.record_finding_decision(
            decisions=rows, arbiter_result=arbiter_result
        )


    def audit(
        self,
        task_id: str,
        **kwargs: Any,
    ) -> RoundState:
        for forbidden in ("findings", "audit_file", "execution_provenance"):
            if forbidden in kwargs:
                raise EngineExecutionError(
                    f"injection is prohibited: caller cannot supply {forbidden}"
                )
        if kwargs:
            raise EngineExecutionError(
                f"injection is prohibited: unexpected arguments to audit: {set(kwargs)}"
            )
        with self.engine._task_operation(task_id):
            return self._audit_locked(task_id)


    def _audit_locked(self, task_id: str) -> RoundState:
        self.engine._require_no_warning_hold(task_id)
        config = self.engine._require_agy_owner(task_id)
        live_workspace = self.engine._require_canonical_workspace(config)
        self.engine._note_out_of_scope(task_id, live_workspace, tuple(config["scopes"]))
        current = self.engine._status_unchecked(task_id)
        if current is None:
            raise EngineExecutionError("task has no round")

        authoritative_scope_digest = hashlib.sha256(
            json.dumps(config["scopes"], separators=(",", ":")).encode()
        ).hexdigest()
        if current.scope_digest != authoritative_scope_digest:
            raise EngineExecutionError(
                f"authoritative task scope digest mismatch: current round {current.scope_digest!r} != task {authoritative_scope_digest!r}"
            )

        if current.phase != "CLEAN":
            if current.audit_ref is None:
                raise EngineExecutionError(
                    f"audit requires a CLEAN round; current phase is {current.phase}"
                )

        if current.candidate_path is None or current.candidate_digest is None:
            raise EngineExecutionError("candidate binding is incomplete")
        snapshot_path = self.engine._require_round_snapshot(
            task_id, current.round_number, Path(current.candidate_path)
        )
        if self.engine._observe_snapshot_warning(task_id, current, snapshot_path):
            return current
        if (self.engine._candidate_digest(live_workspace) != current.candidate_digest
            and not self.engine._selected_candidate_approved(config, current)):
            raise EngineExecutionError("canonical workspace diverged from candidate digest")

        if current.audit_ref is not None:
            store = self.engine._store(task_id, current.round_number)
            try:
                store.read_audit(
                    task_id=task_id,
                    canonical_workspace_path=config["canonical_workspace_path"],
                    workspace_identity=config["workspace_identity"],
                    scope_digest=authoritative_scope_digest,
                )
            except RoundStateError as exc:
                raise EngineExecutionError(str(exc)) from exc
            return current

        prompt = build_claude_audit_prompt(
            task_id=task_id,
            goal=config["goal"] + "\n" + self._task_source_instructions(config),
            candidate_digest=current.candidate_digest,
        )
        audit_raw = self.engine.audit_executor(snapshot_path, current.candidate_digest, prompt)
        if isinstance(audit_raw, AuditExecutionResult):
            try:
                audit_raw.validate()
            except RoundStateError as exc:
                raise EngineExecutionError(str(exc)) from exc
            disposition = audit_raw.disposition
            raw_findings = audit_raw.findings
            execution_id = audit_raw.execution_id
            evidence_path = audit_raw.evidence_path
            evidence_digest = audit_raw.evidence_digest
        elif isinstance(audit_raw, dict):
            disposition = audit_raw.get("disposition")
            raw_findings = audit_raw.get("findings", [])
            execution_id = audit_raw.get("execution_id")
            evidence_path = audit_raw.get("evidence_path")
            evidence_digest = audit_raw.get("evidence_digest")
            if not isinstance(execution_id, str) or not execution_id.strip():
                raise EngineExecutionError("audit executor execution_id is required")
            if not isinstance(evidence_path, str) or not evidence_path.strip():
                raise EngineExecutionError("audit executor evidence_path is required")
            if not isinstance(evidence_digest, str) or len(evidence_digest) != 64:
                raise EngineExecutionError("audit executor evidence_digest must be a SHA-256 digest")
        else:
            raise EngineExecutionError("audit executor returned invalid output")

        if disposition not in {"PASS", "FINDINGS"}:
            raise EngineExecutionError(f"audit executor returned unknown disposition: {disposition}")
        if not isinstance(raw_findings, (list, tuple)):
            raise EngineExecutionError("audit executor findings must be a list")
        if disposition == "PASS" and raw_findings:
            raise EngineExecutionError("audit disposition PASS cannot contain findings")
        if disposition == "FINDINGS" and not raw_findings:
            raise EngineExecutionError("audit disposition FINDINGS must contain at least one finding")

        provenance = {
            "runner": "claude-audit",
            "mode": "read-only",
            "execution_id": execution_id,
            "evidence_path": evidence_path,
            "evidence_digest": evidence_digest,
            "candidate_digest": current.candidate_digest,
            "disposition": disposition,
        }

        store = self.engine._store(task_id, current.round_number)
        try:
            return store.record_audit(
                task_id=task_id,
                scope_digest=authoritative_scope_digest,
                canonical_workspace_path=config["canonical_workspace_path"],
                workspace_identity=config["workspace_identity"],
                conversation_id=current.conversation_id,  # type: ignore[arg-type]
                candidate_digest=current.candidate_digest,
                execution_provenance=provenance,
                findings=tuple(raw_findings),
            )
        except RoundStateError as exc:
            raise EngineExecutionError(str(exc)) from exc


    def reopen(
        self,
        task_id: str,
        *,
        decisions: tuple[FindingDecision, ...],
    ) -> RoundState:
        with self.engine._task_operation(task_id):
            return self._reopen_locked(task_id, decisions=decisions)


    def _reopen_locked(
        self, task_id: str, *, decisions: tuple[FindingDecision, ...]
    ) -> RoundState:
        config = self.engine._require_agy_owner(task_id)
        live_workspace = self.engine._require_canonical_workspace(config)
        self.engine._note_out_of_scope(task_id, live_workspace, tuple(config["scopes"]))
        current = self.engine._status_unchecked(task_id)
        if current is None:
            raise EngineExecutionError("task has no round")
        if current.audit_ref is None:
            raise EngineExecutionError("reopen requires a completed audit")
        if current.phase not in {"CLEAN", "REPAIR_REQUIRED"}:
            raise EngineExecutionError(
                f"reopen requires CLEAN round; current phase is {current.phase}"
            )

        authoritative_scope_digest = hashlib.sha256(
            json.dumps(config["scopes"], separators=(",", ":")).encode()
        ).hexdigest()
        if current.scope_digest != authoritative_scope_digest:
            raise EngineExecutionError(
                f"authoritative task scope digest mismatch: current round {current.scope_digest!r} != task {authoritative_scope_digest!r}"
            )

        if current.candidate_path is None or current.candidate_digest is None:
            raise EngineExecutionError("reviewed candidate binding is incomplete")
        snapshot_path = self.engine._require_round_snapshot(
            task_id, current.round_number, Path(current.candidate_path)
        )
        if self.engine._observe_snapshot_warning(task_id, current, snapshot_path):
            return current
        if (self.engine._candidate_digest(live_workspace) != current.candidate_digest
            and not self.engine._selected_candidate_approved(config, current)):
            raise EngineExecutionError("canonical workspace diverged from candidate digest")

        store = self.engine._store(task_id, current.round_number)
        try:
            audit_findings = store.audit_findings(
                task_id=task_id,
                canonical_workspace_path=config["canonical_workspace_path"],
                workspace_identity=config["workspace_identity"],
                scope_digest=authoritative_scope_digest,
            )
        except RoundStateError as exc:
            raise EngineExecutionError(str(exc)) from exc
        content_digest = hashlib.sha256(
            json.dumps(audit_findings, sort_keys=True).encode("utf-8")
        ).hexdigest()

        # AUDIT-003: Check durable state first before any Arbiter dispatch on replay
        if current.audit_decision_ref is not None:
            existing = store._read_bound_evidence(current.audit_decision_ref)
            arbiter_data = existing.get("arbiter_result")
            if arbiter_data:
                stored_arbiter_result = FindingArbiterResult(
                    execution_id=arbiter_data["execution_id"],
                    candidate_digest=arbiter_data["candidate_digest"],
                    review_generation=arbiter_data["review_generation"],
                    decisions=tuple(
                        FindingDecision(
                            finding_id=d["finding_id"],
                            disposition=d["disposition"],
                            blocking=d["blocking"],
                            evidence_refs=tuple(d.get("evidence_refs", ())),
                            duplicate_of=d.get("duplicate_of"),
                            rationale=d.get("rationale"),
                            closure_criterion=d.get("closure_criterion"),
                        )
                        for d in arbiter_data["decisions"]
                    ),
                    audit_digest=arbiter_data.get("audit_digest"),
                    finding_content_digest=arbiter_data.get("finding_content_digest"),
                )
                audit_ids = {d["finding_id"] for d in arbiter_data["decisions"]}
                if audit_ids & {d.finding_id for d in decisions}:
                    raise EngineExecutionError(
                        "generation 3+ audit findings are decided only by the Harness-launched Arbiter"
                    )
                rows = decisions + stored_arbiter_result.decisions
            else:
                stored_arbiter_result = None
                rows = decisions
            try:
                return store.record_audit_admission(
                    decisions=rows,
                    arbiter_result=stored_arbiter_result,
                    task_id=task_id,
                    canonical_workspace_path=config["canonical_workspace_path"],
                    workspace_identity=config["workspace_identity"],
                    scope_digest=authoritative_scope_digest,
                )
            except RoundStateError as exc:
                raise EngineExecutionError(str(exc)) from exc

        arbiter_result: Optional[FindingArbiterResult] = None
        rows = decisions
        if current.latest_basis is None and current.review_generation >= 3 and audit_findings:
            prior_admitted_findings = self.engine._collect_prior_admitted_findings(
                task_id, current.round_number
            )
            audit_ids = {item["finding_id"] for item in audit_findings}
            if audit_ids & {item.finding_id for item in decisions}:
                raise EngineExecutionError(
                    "generation 3+ audit findings are decided only by the Harness-launched Arbiter"
                )
            try:
                sig = inspect.signature(self.engine.arbiter_executor)
                accepts_prior = "prior_admitted_findings" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                )
            except (ValueError, TypeError):
                accepts_prior = True

            kwargs: dict[str, Any] = {
                "audit_digest": current.audit_ref.digest,
                "finding_content_digest": content_digest,
            }
            if accepts_prior:
                kwargs["prior_admitted_findings"] = prior_admitted_findings

            arbiter_result = self.engine.arbiter_executor(
                snapshot_path,
                current.candidate_digest,
                current.review_generation,
                audit_findings,
                config["goal"] + "\n" + self._task_source_instructions(config),
                **kwargs,
            )
            rows = decisions + arbiter_result.decisions
        try:
            return store.record_audit_admission(
                decisions=rows,
                arbiter_result=arbiter_result,
                task_id=task_id,
                canonical_workspace_path=config["canonical_workspace_path"],
                workspace_identity=config["workspace_identity"],
                scope_digest=authoritative_scope_digest,
            )
        except RoundStateError as exc:
            raise EngineExecutionError(str(exc)) from exc


    def _execute_audit(
        self, candidate_path: Path, candidate_digest: str, prompt: str
    ) -> AuditExecutionResult:
        executable = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
        if executable is None:
            raise EngineExecutionError("Claude executable is unavailable")
        before = self.engine._candidate_digest(candidate_path)
        if before != candidate_digest:
            raise EngineExecutionError("frozen candidate digest changed before audit")
        audit_result = run_read_only_audit(
            executable,
            candidate_path=candidate_path,
            prompt=prompt,
            evidence_root=(
                candidate_path.parent.parent
                / "provider-evidence"
                / f"claude-audit-{uuid.uuid4().hex}"
            ),
            timeout_seconds=self.engine.claude_timeout_seconds,
        )
        if self.engine._candidate_digest(candidate_path) != candidate_digest:
            raise EngineExecutionError("frozen candidate digest changed during audit")
        return audit_result


    def _execute_arbiter(
        self,
        candidate_path: Path,
        candidate_digest: str,
        review_generation: int,
        findings: tuple[dict, ...],
        goal: str,
        audit_digest: Optional[str] = None,
        finding_content_digest: Optional[str] = None,
        prior_admitted_findings: tuple[dict, ...] = (),
        **kwargs: Any,
    ) -> FindingArbiterResult:
        executable = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
        if executable is None:
            raise EngineExecutionError("Claude executable is unavailable")
        before = self.engine._candidate_digest(candidate_path)
        if before != candidate_digest:
            raise EngineExecutionError("frozen candidate changed before Finding Arbiter")
        result = run_finding_arbiter(
            executable,
            candidate_path=candidate_path,
            candidate_digest=candidate_digest,
            review_generation=review_generation,
            findings=findings,
            goal=goal,
            evidence_root=(
                candidate_path.parent.parent
                / "provider-evidence"
                / f"finding-arbiter-{uuid.uuid4().hex}"
            ),
            timeout_seconds=self.engine.claude_timeout_seconds,
            audit_digest=audit_digest,
            finding_content_digest=finding_content_digest,
            prior_admitted_findings=prior_admitted_findings,
        )
        if self.engine._candidate_digest(candidate_path) != candidate_digest:
            raise EngineExecutionError("frozen candidate changed during Finding Arbiter")
        return result
