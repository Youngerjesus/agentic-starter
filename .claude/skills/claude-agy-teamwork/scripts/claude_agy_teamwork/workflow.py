"""Agy production and freeze boundary before Root's direct CRO review."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from claude_agy_teamwork.round_state import (
    FinishResult,
    RepairObligation,
    RoundState,
    RoundStateError,
    RoundStateStore,
)


@dataclass(frozen=True)
class FrozenSubmission:
    candidate_path: str
    candidate_digest: str
    conversation_id: str
    finish: Optional[FinishResult]


@dataclass(frozen=True)
class RepairPacket:
    conversation_id: str
    predecessor_digest: str
    finding_ids: tuple[str, ...]
    obligations: tuple[RepairObligation, ...]


Producer = Callable[[str, Optional[str]], FrozenSubmission]


def _review_guidance() -> str:
    # Embedded rather than referenced by path: the Agy provider is sandboxed to the task
    # workspace and cannot read repository skill paths. Small and static (~14 KB).
    skills_root = Path(__file__).resolve().parents[3]
    sections = []
    for name in ("review-guidelines", "implementation-brake"):
        relative = f".claude/skills/{name}/SKILL.md"
        content = (skills_root / name / "SKILL.md").read_text(encoding="utf-8")
        sections.append(f"Source path: {relative}\n{content}")
    return "\n\n".join(sections)


def build_producer_prompt(
    goal: str, *, requirements_path: Optional[str] = None,
    scopes: Optional[tuple[str, ...]] = None,
    task_source_paths: Optional[tuple[str, ...]] = None,
) -> str:
    from claude_agy_teamwork.task_sources import source_instructions
    sections = [f"Goal: {goal}"]
    if task_source_paths:
        sections.append(source_instructions(task_source_paths))
    if requirements_path is not None:
        sections.append(
            f"Authoritative requirements path: {requirements_path}\n"
            "Read the complete accepted requirements directly from that file before work. "
            "Pass this workspace-relative path to native Boost agents and require them to read it. "
            "Do not paste its contents into child start instructions. "
            "If inaccessible or conflicting with the Goal, report a blocker instead of guessing."
        )
    if scopes is not None:
        sections.append(
            "Task allowed paths (workspace-relative): " + json.dumps(scopes, ensure_ascii=False)
            + "\nCreate, modify, and delete files only inside these task allowed paths. "
            "Give every native Boost agent the exact task allowed paths. "
            "The current working directory and any provider --add-dir access do not expand them."
        )
    sections.append(
        "The Harness activates provider-native /boost for this WORK invocation. "
        "Use its native multi-agent development workflow and provider-managed roles, decomposition, "
        "delegation, result collection, review and repair. Native children inherit the parent Agy terminal sandbox setting; "
        "do not override it. Do not recreate a custom mandatory "
        "Implementation Worker/Review Orchestrator hierarchy or invent structured reviewer verdicts. "
        "When no requirements path is configured, pass the accepted requirements in the Goal only if they "
        "are under about 8 KB; otherwise write them to a workspace file, set requirements_path, and pass "
        "that path with the relevant sections. "
        "On every fresh, resumed, repair or handoff invocation, inspect existing work and preserve "
        "the task contract. Prior summaries cannot establish current completion. "
        "Give the native agents every accepted open cause group and reproduction case "
        "(cause, setup/input, expected result and closure criterion); preserve all cases on merge. "
        "For legacy repair obligations retain description, evidence refs, rationale, and closure criterion. "
        "Inspect the final changed diff and relevant test results against the accepted requirements."
    )
    sections.append(
        "Apply the embedded read-only review guidance to the current candidate. "
        "For every executable CRO repair case, run the same reproduction before implementation and after repair, "
        "including the matching positive control where required. Do not weaken, skip, conditionally bypass, "
        "or replace it with a mock or easier proxy. Inspect every case result against its closure criterion. "
        "If execution is impossible, record UNAVAILABLE and its concrete limitation; never manufacture RED "
        "or label an unrun reproduction passed. Directly inspect relevant code and failure paths. "
        "An aggregate PASS or implementer summary alone cannot establish closure."
    )
    sections.append(
        "If you start any background implementation, review, or test task, do not return merely after "
        "scheduling background work or because a wait interval elapsed. Keep this current invocation alive "
        "and use available task or command status mechanisms to wait until every background task is terminal "
        "and the work is quiescent. Inspect every result, repair any failure and rerun relevant checks. "
        "Manage native delegation using the provider's own mechanisms. "
        "The Harness registers this current invocation's own acknowledged finish independently of history, "
        "parent-owned background tasks and local process closure. It never inspects child or descendant transcripts. "
        "Invoke finish in this same current invocation after completing the accepted work and checks."
    )
    sections.append(
        "Operate only inside the canonical workspace provided as your current working directory. "
        "Never read, write, copy, or sync files outside that canonical workspace, including an ancestor host "
        "repository, except for an explicit task-bound Flutter SDK capability supplied by the Harness. "
        "That exception permits reading only the verified real SDK tree and writing only its bin/cache; "
        "the task-owned flutter/dart launchers preserve the SDK's own Git identity. Never use other absolute host "
        "paths to reach missing files or tools. Missing repository-level "
        "verification is a Root-owned follow-up. Report readable work_summary, tests_run, repair_evidence, "
        "internal_review_completed, unresolved_blockers. In tests_run preserve the executed command sequence, "
        "including repeated commands each time they ran. internal_review_completed must reflect actual native "
        "review; report any unresolved blockers truthfully. Do not supply Harness-owned round, packet, "
        "predecessor, candidate digest, scope or conversation bindings. "
        "The independent outer CRO reviews the frozen candidate before Root decides completion."
    )
    sections.append(
        "Review guidance (source paths and exact contents; use as read-only criteria, not permission to "
        "read host paths or create review artifacts):\n" + _review_guidance()
    )
    return "\n\n".join(sections)


def build_finalize_only_prompt(candidate_digest: str) -> str:
    return (
        "Finalize-only recovery. Do not modify files or rerun implementation. "
        f"The frozen candidate SHA-256 is {candidate_digest}. Submit only the missing "
        "work_summary, tests_run, repair_evidence, internal_review_completed, and "
        "unresolved_blockers fields. Do not restate Harness-owned binding fields."
    )



class SafetyDecisionPending(RuntimeError):
    """Current finish is retained while TO decides a host or snapshot warning."""


class SimpleHarnessWorkflow:
    """Agy production boundary that stops after freezing the candidate."""

    def __init__(self, *, producer: Producer) -> None:
        self.producer = producer

    def produce(
        self,
        *,
        store: RoundStateStore,
        goal: str,
        scope_digest: str,
        predecessor_digest: Optional[str],
        conversation_id: Optional[str] = None,
        carried_blocking_findings: tuple[str, ...] = (),
        carried_repair_obligations: tuple[RepairObligation, ...] = (),
        completed_review_digests: tuple[str, ...] = (),
        requirements_path: Optional[str] = None,
        task_source_paths: Optional[tuple[str, ...]] = None,
        scopes: Optional[tuple[str, ...]] = None,
        handoff_from_conversation_id: Optional[str] = None,
        latest_basis: Optional[dict] = None,
    ) -> RoundState:
        """Produce and freeze one candidate without launching an external reviewer."""
        store.create(
            conversation_id=conversation_id,
            scope_digest=scope_digest,
            predecessor_digest=predecessor_digest,
            carried_blocking_findings=carried_blocking_findings,
            carried_repair_obligations=carried_repair_obligations,
            completed_review_digests=completed_review_digests,
            handoff_from_conversation_id=handoff_from_conversation_id,
            latest_basis=latest_basis,
        )
        try:
            submission = self.producer(
                build_producer_prompt(
                    goal, requirements_path=requirements_path, scopes=scopes, task_source_paths=task_source_paths
                ),
                conversation_id,
            )
        except SafetyDecisionPending:
            return store.load()
        if conversation_id is not None and submission.conversation_id != conversation_id:
            raise ValueError("repair must reuse the same Agy conversation")
        if submission.finish is None:
            raise RoundStateError("current WORK finish is required before freeze")
        submission.finish.validate()
        return store.freeze_and_record_finish(
            candidate_digest=submission.candidate_digest,
            candidate_path=submission.candidate_path,
            conversation_id=submission.conversation_id,
            finish=submission.finish,
        )

    def build_repair_packet(store: RoundStateStore, state: RoundState) -> RepairPacket:
        current = store.load()
        if current != state or state.phase != "REPAIR_REQUIRED":
            raise ValueError("repair packet requires the current REPAIR_REQUIRED state")
        assert state.candidate_digest is not None
        return RepairPacket(
            conversation_id=state.conversation_id,
            predecessor_digest=state.candidate_digest,
            finding_ids=state.open_blocking_findings,
            obligations=state.repair_obligations,
        )
