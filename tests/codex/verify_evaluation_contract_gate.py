#!/usr/bin/env python3
from __future__ import annotations

import concurrent.futures
import contextlib
import io
import json
import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / ".codex/skills/evaluation-contract-gate/scripts/eval_contract.py"
sys.path.insert(0, str(ROOT / ".codex/skills/evaluation-contract-gate/scripts"))
sys.path.insert(0, str(ROOT / ".codex/skills/requirement-clarifier/scripts"))

import requirement_artifacts

import eval_contract_lib.cli as EVAL_CLI
from eval_contract_lib.contract import extract_json_block, finding_key, render_contract
from eval_contract_lib.gate import contract_ship_status as aggregate_plan_entry
import eval_contract_lib.gate as evaluation_gate
from eval_contract_lib.requirement import (
    INCLUDED_FRONTMATTER,
    INCLUDED_SECTIONS,
    read_requirement,
    stable_json,
    requirement_hash,
)
from eval_contract_lib.review_model import (
    validate_disposition_matrix,
    validate_finding,
    validate_review_obligations,
    validate_live_manifest,
)
from eval_contract_lib.command_policy import (
    PolicyCommand,
    repository_identity,
    resolve_evidence_commands,
    run_policy_command,
)
from eval_contract_lib.preplan_review import apply as apply_contract_review
from eval_contract_lib.preplan_review import (
    persist_result,
    prepare,
    record_dispatch_start,
    resume,
    retry_round,
    status,
)
import eval_contract_lib.preplan_review as preplan_review
import eval_contract_lib.command_policy as command_policy

_orig_repo_identity = command_policy.repository_identity
_cached_root_identity = None


def _fast_repo_identity(repository_root: Path, *, ignored_roots=()):
    global _cached_root_identity
    try:
        is_root = repository_root.resolve() == ROOT.resolve()
    except Exception:
        is_root = False
    if is_root and not any(r.resolve().is_relative_to(ROOT.resolve()) for r in ignored_roots if r.exists()):
        if _cached_root_identity is None:
            _cached_root_identity = _orig_repo_identity(repository_root, ignored_roots=ignored_roots)
        return dict(_cached_root_identity)
    return _orig_repo_identity(repository_root, ignored_roots=ignored_roots)


command_policy.repository_identity = _fast_repo_identity
preplan_review.repository_identity = _fast_repo_identity
repository_identity = _fast_repo_identity


REVALIDATION_COMMAND = (
    "python3 .codex/skills/requirement-clarifier/scripts/requirement_artifacts.py "
    "--requirements-root <requirements-root>"
)


def run_cli(*args: str, cwd: Path = ROOT, ok: bool = True) -> subprocess.CompletedProcess[str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            code = EVAL_CLI.main(list(args))
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
    result = subprocess.CompletedProcess(list(args), code, stdout.getvalue(), stderr.getvalue())
    if ok and result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)
    if not ok and result.returncode == 0:
        raise AssertionError("expected command to fail")
    return result


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")


def sample_requirement(tmp: Path, requirement_id: str = "999-eval-sample") -> Path:
    req = tmp / "requirements" / requirement_id
    write(
        req / "requirements.md",
        f"""
        ---
        requirement_id: {requirement_id}
        feature_name: Eval Sample
        updated_at: "2026-07-13"
        readiness_status: Ready
        review_state_ref: review-state.yml
        ---

        # Eval Sample

        ## User Story

        As a maintainer, I want a deterministic gate.

        ## Problem / Intent / Outcome

        The gate must block weak completion claims.

        ## Acceptance Criteria

        - AC-001: The validator blocks a missing contract.
          - Verification: run `eval_contract.py plan-entry` and inspect machine-readable failure code.
        - AC-002: The runner writes round output from a separated subprocess.
          - Verification: run a fake codex executable and validate result and summary files.

        ## Out of Scope / Avoid

        Do not use same-session review as acceptance.

        ## Success Metrics

        Plan entry is mechanically derived.

        ## Failure Condition

        Work fails if Plan can proceed with a stale contract.

        ## Edge Cases

        Requirement text changes after contract generation.

        ## Constraints

        Keep artifacts Markdown plus structured blocks.

        ## Contract Preservation

        Original user intent: metric-first evaluation.
        """,
    )
    write(
        req / "review-state.yml",
        f"""
        schema_version: requirement_review_state_v1
        requirement_id: {requirement_id}
        overall_status: SHIP
        reviews:
          stress:
            status: APPLIED
            artifact: none
          post_draft:
            status: SHIP
            artifact: none
        """,
    )
    return req


def add_expansion_contract(
    req: Path,
    *,
    status: str | None,
    artifact: str = "reviews/implementation-expansion.md",
    schema_v2: bool = True,
    include_scope_boundary: bool = True,
) -> None:
    requirement = req / "requirements.md"
    text = requirement.read_text(encoding="utf-8")
    if include_scope_boundary:
        requirement.write_text(
            text.replace(
                "## Contract Preservation",
                "## Implementation Scope Boundaries\n\n"
                "Every change maps to an AC, preservation obligation, or necessary dependency.\n\n"
                "## Contract Preservation",
            ),
            encoding="utf-8",
        )
    state = req / "review-state.yml"
    state_text = state.read_text(encoding="utf-8")
    if schema_v2:
        state_text = state_text.replace(
            "schema_version: requirement_review_state_v1",
            "schema_version: requirement_review_state_v2",
        )
    if status is None:
        state.write_text(state_text, encoding="utf-8")
        return
    state.write_text(
        state_text.replace(
            "  post_draft:\n",
            "  implementation_expansion:\n"
            f"    status: {status}\n"
            f"    artifact: {artifact}\n"
            "  post_draft:\n",
        ),
        encoding="utf-8",
    )


def run_requirement_artifacts(requirements_root: Path, *, ok: bool = True) -> subprocess.CompletedProcess[str]:
    buf_out = io.StringIO()
    buf_err = io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        ret = requirement_artifacts.validate(requirements_root)
    result = subprocess.CompletedProcess(
        [sys.executable, "requirement_artifacts.py", "--requirements-root", str(requirements_root)],
        ret,
        buf_out.getvalue(),
        buf_err.getvalue(),
    )
    if ok and result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)
    if not ok and result.returncode == 0:
        raise AssertionError("expected requirement artifact verification to fail")
    return result


def legacy_requirement_hash(req: Path) -> str:
    doc = read_requirement(req)
    payload = {
        "frontmatter": {key: doc.frontmatter.get(key) for key in INCLUDED_FRONTMATTER},
        "sections": {key: doc.sections.get(key) for key in INCLUDED_SECTIONS},
    }
    return hashlib.sha256(stable_json(payload).encode()).hexdigest()


def add_runner_inputs(tmp: Path, req: Path) -> list[str]:
    git_status = tmp / "git-status.txt"
    verification = tmp / "verification-output.txt"
    git_status.write_text("## test\n", encoding="utf-8")
    verification.write_text("targeted verification passed\n", encoding="utf-8")
    implementation_evidence = req / "evidence.md"
    review_request = req / "reviews" / "implementation-brake-request.json"
    review_result = req / "reviews" / "implementation-brake-result.json"
    reviewer_agent = ROOT / ".codex" / "agents" / "reviewer.toml"
    brake_guideline = ROOT / ".codex" / "skills" / "implementation-brake" / "SKILL.md"
    caller_binding = {
        "actor_id": "test-task-orchestrator",
        "authority": "TASK_ORCHESTRATOR",
        "topology_id": "evaluation-contract-test",
        "topology_version": 1,
        "delegation_id": "test-delegation",
        "delegation_version": 1,
    }
    target_digest = "sha256:" + hashlib.sha256(b"test-candidate").hexdigest()
    agent_digest = "sha256:" + hashlib.sha256(reviewer_agent.read_bytes()).hexdigest()
    guideline_digest = "sha256:" + hashlib.sha256(brake_guideline.read_bytes()).hexdigest()
    review_request_payload = {
        "schema_version": "review-request-v1",
        "request_id": f"{req.name}-implementation-brake",
        "target": {
            "kind": "working_tree",
            "identity": req.name,
            "candidate_digest": target_digest,
        },
        "caller_binding": caller_binding,
        "objective": "Review the completed implementation before evaluation.",
        "accepted_scope": ["accepted requirement scope"],
        "affected_contracts": [f"requirements/{req.name}/requirements.md"],
        "evidence_hints": [str(implementation_evidence)],
        "requested_guideline": ".codex/skills/implementation-brake/SKILL.md",
    }
    provenance = {
        "claim_id": "test-claim",
        "evidence_ref": str(req / "requirements.md"),
        "provenance_class": "ACCEPTED_REQUIREMENT",
        "authority_level": "SCOPE_AUTHORITY",
        "observed_or_issued_at": "2026-09-04T00:00:00Z",
        "lineage_id": f"requirement:{req.name}",
        "precedes_candidate": True,
    }
    review_result_payload = {
        "schema_version": "review-result-v1",
        "request_id": review_request_payload["request_id"],
        "target_digest": target_digest,
        "caller_binding": caller_binding,
        "consumer_binding": caller_binding,
        "reviewer_binding": {
            "registered_role": "reviewer",
            "agent_config_path": ".codex/agents/reviewer.toml",
            "agent_sha256": agent_digest,
        },
        "guideline_binding": {
            "path": ".codex/skills/implementation-brake/SKILL.md",
            "sha256": guideline_digest,
        },
        "provenance": [provenance],
        "scope_authority_claim_ids": ["test-claim"],
        "material_claim_ids": ["test-claim"],
        "findings": [],
        "residual_risks": [],
        "verdict": "PASS",
        "created_at": "2026-09-04T00:00:00Z",
    }
    write(review_request, json.dumps(review_request_payload) + "\n")
    write(review_result, json.dumps(review_result_payload) + "\n")
    implementation_brake = req / "reviews" / "implementation-brake.json"
    brake_payload = {
        "schema": "implementation-brake-evidence-v2",
        "producer": {
            "registered_role": "reviewer",
            "agent_config_path": ".codex/agents/reviewer.toml",
            "agent_sha256": agent_digest,
            "guideline_path": ".codex/skills/implementation-brake/SKILL.md",
            "guideline_sha256": guideline_digest,
        },
        "requirement_id": req.name,
        "requirement_semantic_hash": "sha256:" + requirement_hash(req).removeprefix("sha256:"),
        "input_digests": {
            "implementation_evidence": "sha256:" + hashlib.sha256(implementation_evidence.read_bytes()).hexdigest(),
            "git_status": "sha256:" + hashlib.sha256(git_status.read_bytes()).hexdigest(),
            "verification_output": "sha256:" + hashlib.sha256(verification.read_bytes()).hexdigest(),
            "review_request": "sha256:" + hashlib.sha256(review_request.read_bytes()).hexdigest(),
            "review_result": "sha256:" + hashlib.sha256(review_result.read_bytes()).hexdigest(),
        },
        "verdict": "PASS",
        "verification_status": "PASS",
        "provenance_claim_ids": ["test-claim"],
        "open_blockers": [],
        "created_at": "2026-09-04T00:00:00Z",
    }
    write(implementation_brake, json.dumps(brake_payload, indent=2, sort_keys=True) + "\n")
    return [
        "--git-status",
        str(git_status),
        "--verification-output",
        str(verification),
        "--implementation-brake-evidence",
        str(implementation_brake),
    ]


def critical_finding() -> dict[str, str]:
    return {
        "severity": "CRITICAL",
        "requirement_id": "999-review-lifecycle-sample",
        "acceptance_criterion_id": "AC-001",
        "metric_row_id": "999-review-lifecycle-sample:AC-001:CONTRACT",
        "metric_type": "CONTRACT",
        "finding_category": "missing_behavior",
        "artifact_path": "evidence.md",
        "blocking_condition": "critical behavior remains",
        "expected_proof": "repair proof",
    }


def write_fake_codex(path: Path, payload: dict) -> None:
    path.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        f"payload = {payload!r}\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps(payload, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def pass_metric_results() -> dict[str, dict[str, str]]:
    return {metric: {"status": "PASS"} for metric in ["CONTRACT", "EVIDENCE", "BEHAVIOR", "REGRESSION", "QUALITY", "ANTI_GAMING"]}


def add_no_companion_obligations(req: Path) -> None:
    write(req / "evaluation" / "review-obligations.yml", json.dumps({
        "schema_version": "review-obligations-v1", "requirement_id": req.name,
        "requirement_semantic_hash": requirement_hash(req),
        "decisions": {lens: {"decision": "not_required", "source_refs": ["Acceptance Criteria"],
                             "rationale_evidence": "accepted requirement has no obligation for this lens",
                             "registered_role": "none"}
                      for lens in ("security", "performance", "ux", "devex")}}))


def add_generic_reviewer_obligations(req: Path) -> None:
    decisions = {
        lens: {"decision": "not_required", "source_refs": ["Acceptance Criteria"],
               "rationale_evidence": "accepted requirement has no obligation for this lens",
               "registered_role": "none"}
        for lens in ("security", "performance", "ux", "devex")
    }
    decisions["security"] = {
        "decision": "required", "source_refs": ["Acceptance Criteria"],
        "rationale_evidence": "accepted requirement requires a trust-boundary review",
        "registered_role": "reviewer",
    }
    write(req / "evaluation" / "review-obligations.yml", json.dumps({
        "schema_version": "review-obligations-v1", "requirement_id": req.name,
        "requirement_semantic_hash": requirement_hash(req), "decisions": decisions,
    }))


def valid_dedicated_result(req: Path, task_id: str) -> dict:
    current = status(req)
    round_dir = Path(current["round_path"])
    manifest = json.loads((round_dir / "dispatch-manifest.json").read_text(encoding="utf-8"))
    rows = json.loads(
        (req / "evaluation" / "contract.md").read_text(encoding="utf-8")
        .split("```json\n", 1)[1].split("\n```", 1)[0]
    )
    result_path = round_dir / manifest["result_paths"]["reviewer"]
    invocation_path = round_dir / "invocations" / "reviewer.json"
    invocation = json.loads(invocation_path.read_text(encoding="utf-8")) if invocation_path.is_file() else {}
    input_path = Path(invocation.get("input_path", round_dir / "input.json"))
    provenance = {
        "registered_role": "reviewer",
        "agent_config_digest": manifest["identity"]["agent_config_digests"]["reviewer"],
        "episode_id": current["episode_id"], "round_number": current["round"],
        "attempt_number": current["attempt"], "task_id": task_id,
        "input_path": str(input_path),
        "input_digest": hashlib.sha256(input_path.read_bytes()).hexdigest(),
        "result_path": str(result_path),
    }
    command_consumption = {
        command_id: record["digest"]
        for command_id, record in manifest["identity"].get("command_records", {}).items()
    }
    return {
        "schema_version": "evaluation-contract-review-result-v1",
        "review_kind": "evaluation_contract_preplan",
        "registered_role": "reviewer", "status": "CONTRACT_SHIP",
        "identity": manifest["identity"], "invocation_provenance": provenance,
        "requirement_impact": {"classification": "NONE", "affected_acceptance_criteria": [],
                               "reason": "none", "handoff": "none"},
        "companion_consumption": [], "command_record_consumption": command_consumption, "findings": [],
        "evidence_refs": [str(req / "requirements.md")],
        "dispositions": [
            {"row_id": row["row_id"], "acceptance_criterion_id": row["acceptance_criterion_id"],
             "metric_type": row["metric_type"], "decision": "PASS", "criterion_specific": True,
             "observable": True, "falsifiable": True, "distinguishes_success_from_failure": True,
             "evidence_refs": [row["evidence_source"]], "rationale": "specific observable proof"}
            for row in rows
        ],
    }


def initialize_fixture_repository(tmp: Path, requirement_id: str) -> tuple[Path, Path]:
    repo = tmp / "repo"
    req = sample_requirement(repo, requirement_id)
    write(
        repo / ".codex" / "config.toml",
        """
        [agents.reviewer]
        config_file = "agents/reviewer.toml"
        """,
    )
    write(
        repo / ".codex" / "agents" / "reviewer.toml",
        """
        sandbox_mode = "read-only"
        """,
    )
    write(repo / "evidence-producer.txt", "stable producer source\n")
    subprocess.run(("git", "init", "-q"), cwd=repo, check=True)
    subprocess.run(("git", "add", "."), cwd=repo, check=True)
    subprocess.run(
        ("git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "fixture"),
        cwd=repo,
        check=True,
    )
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    return repo, req


def initialize_preplan_fixture(tmp: Path, requirement_id: str) -> Path:
    req = sample_requirement(tmp, requirement_id)
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    return req


def replace_contract_command(req: Path, command: str) -> None:
    contract = req / "evaluation" / "contract.md"
    payload = contract.read_text(encoding="utf-8")
    rows = extract_json_block(payload)
    for row in rows:
        row["evidence_producer_command"] = command
    prefix, fenced = payload.split("```json\n", 1)
    _previous_rows, suffix = fenced.rsplit("\n```", 1)
    contract.write_text(
        prefix + "```json\n" + json.dumps(rows, indent=2, sort_keys=True) + "\n```" + suffix,
        encoding="utf-8",
    )


def test_contract_generation_validation_and_staleness(tmp: Path) -> None:
    req = sample_requirement(tmp)
    requirement_before = (req / "requirements.md").read_text(encoding="utf-8")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    contract = req / "evaluation" / "contract.md"
    assert contract.exists()
    assert (req / "requirements.md").read_text(encoding="utf-8") == requirement_before

    ready = aggregate_plan_entry(req).to_dict()
    assert not ready["ok"]
    assert ready["evaluation_contract_status"] == "CONTRACT_VALID"
    assert "CONTRACT_REVIEW_REQUIRED" in ready["failure_codes"]

    text = (req / "requirements.md").read_text(encoding="utf-8")
    (req / "requirements.md").write_text(
        text.replace("The validator blocks a missing contract.", "The validator blocks a malformed contract."),
        encoding="utf-8",
    )
    stale = aggregate_plan_entry(req).to_dict()
    assert not stale["ok"]
    assert "STALE_REQUIREMENT_HASH" in stale["failure_codes"]


def test_plan_entry_enforces_applicable_expansion_review(tmp: Path) -> None:
    legacy = sample_requirement(tmp, "999-legacy-expansion-sample")
    run_cli("init-contract", "--requirement-dir", str(legacy), "--mark-ready")
    legacy_ready = aggregate_plan_entry(legacy).to_dict()
    assert not legacy_ready["ok"]

    for schema in ["", "requirement_review_state_v3"]:
        req = sample_requirement(tmp, f"999-unsupported-{schema or 'missing'}-sample")
        state = req / "review-state.yml"
        state_text = state.read_text(encoding="utf-8")
        if schema:
            state_text = state_text.replace("requirement_review_state_v1", schema)
        else:
            state_text = state_text.replace("schema_version: requirement_review_state_v1\n", "")
        state.write_text(state_text, encoding="utf-8")
        run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
        result = aggregate_plan_entry(req).to_dict()
        assert "REQUIREMENT_REVIEW_STATE_SCHEMA_UNSUPPORTED" in result["failure_codes"]
        assert (schema or "<missing>") in " ".join(result["details"])
        assert "requirement_review_state_v1" in " ".join(result["details"])
        assert REVALIDATION_COMMAND in " ".join(result["details"])

    missing = sample_requirement(tmp, "999-missing-expansion-sample")
    add_expansion_contract(missing, status=None)
    run_cli("init-contract", "--requirement-dir", str(missing), "--mark-ready")
    missing_result = aggregate_plan_entry(missing).to_dict()
    assert "IMPLEMENTATION_EXPANSION_NOT_ACCEPTED" in missing_result["failure_codes"]
    write(
        missing / "evaluation" / "skip-approval.json",
        f"""
        {{
          "requirement_id": "{missing.name}",
          "approved_by": "human",
          "approved_at": "2026-08-03T00:00:00Z",
          "approval_source": "chat",
          "quoted_approval": "skip evaluation only"
        }}
        """,
    )
    skipped = aggregate_plan_entry(missing).to_dict()
    assert "IMPLEMENTATION_EXPANSION_NOT_ACCEPTED" in skipped["failure_codes"]

    missing_both = sample_requirement(tmp, "999-v2-missing-both-sample")
    state = missing_both / "review-state.yml"
    state.write_text(
        state.read_text(encoding="utf-8").replace(
            "schema_version: requirement_review_state_v1",
            "schema_version: requirement_review_state_v2",
        ),
        encoding="utf-8",
    )
    run_cli("init-contract", "--requirement-dir", str(missing_both), "--mark-ready")
    missing_both_result = aggregate_plan_entry(missing_both).to_dict()
    assert "IMPLEMENTATION_EXPANSION_NOT_ACCEPTED" in missing_both_result["failure_codes"]

    v2_missing_section = sample_requirement(tmp, "999-v2-missing-section-sample")
    state = v2_missing_section / "review-state.yml"
    state.write_text(
        state.read_text(encoding="utf-8")
        .replace("requirement_review_state_v1", "requirement_review_state_v2")
        .replace(
            "  post_draft:\n",
            "  implementation_expansion:\n"
            "    status: EXPANSION_GUARD_SHIP\n"
            "    artifact: reviews/implementation-expansion.md\n"
            "  post_draft:\n",
        ),
        encoding="utf-8",
    )
    write(v2_missing_section / "reviews" / "implementation-expansion.md", "# Review\n\nSHIP\n")
    run_cli("init-contract", "--requirement-dir", str(v2_missing_section), "--mark-ready")
    missing_section_result = aggregate_plan_entry(v2_missing_section).to_dict()
    assert "IMPLEMENTATION_SCOPE_BOUNDARY_MISSING" in missing_section_result["failure_codes"]
    assert "## Implementation Scope Boundaries" in " ".join(missing_section_result["details"])
    assert REVALIDATION_COMMAND in " ".join(missing_section_result["details"])

    opted_in_v1_missing_section = sample_requirement(tmp, "999-v1-opt-in-missing-section-sample")
    add_expansion_contract(
        opted_in_v1_missing_section,
        status="EXPANSION_GUARD_SHIP",
        schema_v2=False,
        include_scope_boundary=False,
    )
    write(
        opted_in_v1_missing_section / "reviews" / "implementation-expansion.md",
        "# Expansion review\n\nSHIP\n",
    )
    run_cli("init-contract", "--requirement-dir", str(opted_in_v1_missing_section), "--mark-ready")
    opted_in_missing_result = aggregate_plan_entry(opted_in_v1_missing_section).to_dict()
    assert "IMPLEMENTATION_SCOPE_BOUNDARY_MISSING" in opted_in_missing_result["failure_codes"]
    assert REVALIDATION_COMMAND in " ".join(opted_in_missing_result["details"])

    legacy_heading = sample_requirement(tmp, "999-legacy-heading-sample")
    requirement = legacy_heading / "requirements.md"
    requirement.write_text(
        requirement.read_text(encoding="utf-8").replace(
            "## Contract Preservation",
            "## Implementation Scope Boundaries\n\nLegacy project-specific heading.\n\n## Contract Preservation",
        ),
        encoding="utf-8",
    )
    run_cli("init-contract", "--requirement-dir", str(legacy_heading), "--mark-ready")
    legacy_heading_ready = aggregate_plan_entry(legacy_heading).to_dict()
    assert not legacy_heading_ready["ok"]

    for status in [
        "EXPANSION_GUARD_FINDINGS",
        "EXPANSION_GUARD_BLOCKED_INVALID",
        "EXPANSION_GUARD_BLOCKED_UNAVAILABLE",
        "FALLBACK_SELF_EXPANSION_USED",
        "FALLBACK_SELF_EXPANSION_ACCEPTED",
        "NOT_RUN",
        "unexpected",
    ]:
        req = sample_requirement(tmp, f"999-{status.lower().replace('_', '-')}-sample")
        add_expansion_contract(req, status=status)
        run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
        result = aggregate_plan_entry(req).to_dict()
        assert "IMPLEMENTATION_EXPANSION_NOT_ACCEPTED" in result["failure_codes"]

    no_evidence = sample_requirement(tmp, "999-expansion-no-evidence-sample")
    add_expansion_contract(no_evidence, status="EXPANSION_GUARD_SHIP", artifact="reviews/missing.md")
    run_cli("init-contract", "--requirement-dir", str(no_evidence), "--mark-ready")
    no_evidence_result = aggregate_plan_entry(no_evidence).to_dict()
    assert "IMPLEMENTATION_EXPANSION_NOT_ACCEPTED" in no_evidence_result["failure_codes"]
    assert "reviews/missing.md" in " ".join(no_evidence_result["details"])
    assert "existing requirement-relative file" in " ".join(no_evidence_result["details"])
    assert REVALIDATION_COMMAND in " ".join(no_evidence_result["details"])

    accepted = sample_requirement(tmp, "999-expansion-guard-ship-accepted")
    add_expansion_contract(accepted, status="EXPANSION_GUARD_SHIP")
    write(accepted / "reviews" / "implementation-expansion.md", "# Expansion review\n\nSHIP\n")
    run_cli("init-contract", "--requirement-dir", str(accepted), "--mark-ready")
    ready = aggregate_plan_entry(accepted).to_dict()
    assert not ready["ok"]


def test_scope_boundary_change_stales_evaluation_contract(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-expansion-hash-sample")
    add_expansion_contract(req, status="EXPANSION_GUARD_SHIP")
    write(req / "reviews" / "implementation-expansion.md", "# Expansion review\n\nSHIP\n")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    requirement = req / "requirements.md"
    text = requirement.read_text(encoding="utf-8")
    requirement.write_text(
        text.replace(
            "Every change maps to an AC, preservation obligation, or necessary dependency.",
            "Every change maps to an AC or preservation obligation; no new compatibility layer is allowed.",
        ),
        encoding="utf-8",
    )
    stale = aggregate_plan_entry(req).to_dict()
    assert "STALE_REQUIREMENT_HASH" in stale["failure_codes"]

    opted_in_v1 = sample_requirement(tmp, "999-v1-opt-in-expansion-hash-sample")
    add_expansion_contract(opted_in_v1, status="EXPANSION_GUARD_SHIP", schema_v2=False)
    write(opted_in_v1 / "reviews" / "implementation-expansion.md", "# Expansion review\n\nSHIP\n")
    run_cli("init-contract", "--requirement-dir", str(opted_in_v1), "--mark-ready")
    opted_in_requirement = opted_in_v1 / "requirements.md"
    opted_in_requirement.write_text(
        opted_in_requirement.read_text(encoding="utf-8").replace(
            "Every change maps to an AC, preservation obligation, or necessary dependency.",
            "Every change maps to an AC; no generalized compatibility framework is allowed.",
        ),
        encoding="utf-8",
    )
    opted_in_stale = aggregate_plan_entry(opted_in_v1).to_dict()
    assert "STALE_REQUIREMENT_HASH" in opted_in_stale["failure_codes"]


def test_legacy_requirement_hash_excludes_absent_optional_scope_boundary(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-legacy-hash-sample")
    expected = legacy_requirement_hash(req)
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    contract = (req / "evaluation" / "contract.md").read_text(encoding="utf-8")
    assert f"requirements_hash: {expected}" in contract

    same_heading = sample_requirement(tmp, "999-legacy-hash-heading-sample")
    requirement = same_heading / "requirements.md"
    requirement.write_text(
        requirement.read_text(encoding="utf-8").replace(
            "## Contract Preservation",
            "## Implementation Scope Boundaries\n\nLegacy custom boundary.\n\n## Contract Preservation",
        ),
        encoding="utf-8",
    )
    prechange_hash = legacy_requirement_hash(same_heading)
    run_cli("init-contract", "--requirement-dir", str(same_heading), "--mark-ready")
    same_heading_contract = (same_heading / "evaluation" / "contract.md").read_text(encoding="utf-8")
    assert f"requirements_hash: {prechange_hash}" in same_heading_contract


def test_requirement_artifact_validator_enforces_expansion_review_state(tmp: Path) -> None:
    legacy = sample_requirement(tmp / "legacy", "999-artifact-legacy-sample")
    run_requirement_artifacts(legacy.parent)

    missing = sample_requirement(tmp / "missing", "999-artifact-missing-sample")
    add_expansion_contract(missing, status=None)
    missing_result = run_requirement_artifacts(missing.parent, ok=False)
    assert "implementation_expansion review is required" in missing_result.stderr
    assert REVALIDATION_COMMAND in missing_result.stderr

    blocked = sample_requirement(tmp / "blocked", "999-artifact-findings-sample")
    add_expansion_contract(blocked, status="EXPANSION_GUARD_FINDINGS")
    blocked_result = run_requirement_artifacts(blocked.parent, ok=False)
    assert "not accepted for Ready" in blocked_result.stderr
    assert REVALIDATION_COMMAND in blocked_result.stderr

    invalid = sample_requirement(tmp / "invalid", "999-artifact-invalid-sample")
    add_expansion_contract(invalid, status="unexpected")
    invalid_result = run_requirement_artifacts(invalid.parent, ok=False)
    assert "invalid implementation_expansion status" in invalid_result.stderr
    assert REVALIDATION_COMMAND in invalid_result.stderr

    accepted = sample_requirement(tmp / "accepted", "999-artifact-accepted-sample")
    add_expansion_contract(accepted, status="EXPANSION_GUARD_SHIP")
    write(accepted / "reviews" / "implementation-expansion.md", "# Expansion review\n\nSHIP\n")
    run_requirement_artifacts(accepted.parent)

    missing_section = sample_requirement(tmp / "missing-section", "999-artifact-missing-section-sample")
    state = missing_section / "review-state.yml"
    state.write_text(
        state.read_text(encoding="utf-8")
        .replace("requirement_review_state_v1", "requirement_review_state_v2")
        .replace(
            "  post_draft:\n",
            "  implementation_expansion:\n"
            "    status: EXPANSION_GUARD_SHIP\n"
            "    artifact: reviews/implementation-expansion.md\n"
            "  post_draft:\n",
        ),
        encoding="utf-8",
    )
    write(missing_section / "reviews" / "implementation-expansion.md", "# Review\n\nSHIP\n")
    missing_section_result = run_requirement_artifacts(missing_section.parent, ok=False)
    assert "Implementation Scope Boundaries section is required" in missing_section_result.stderr
    assert REVALIDATION_COMMAND in missing_section_result.stderr

    opted_in_v1_missing_section = sample_requirement(
        tmp / "v1-opt-in-missing-section", "999-artifact-v1-opt-in-missing-section-sample"
    )
    add_expansion_contract(
        opted_in_v1_missing_section,
        status="EXPANSION_GUARD_SHIP",
        schema_v2=False,
        include_scope_boundary=False,
    )
    write(
        opted_in_v1_missing_section / "reviews" / "implementation-expansion.md",
        "# Review\n\nSHIP\n",
    )
    opted_in_result = run_requirement_artifacts(opted_in_v1_missing_section.parent, ok=False)
    assert "Implementation Scope Boundaries section is required" in opted_in_result.stderr
    assert REVALIDATION_COMMAND in opted_in_result.stderr

    unsafe_artifact = sample_requirement(tmp / "unsafe-artifact", "999-artifact-unsafe-path-sample")
    add_expansion_contract(
        unsafe_artifact,
        status="EXPANSION_GUARD_SHIP",
        artifact="../outside.md",
    )
    unsafe_result = run_requirement_artifacts(unsafe_artifact.parent, ok=False)
    assert "../outside.md" in unsafe_result.stderr
    assert "existing requirement-relative file" in unsafe_result.stderr
    assert REVALIDATION_COMMAND in unsafe_result.stderr


def test_cli_wrapper_is_directly_executable(tmp: Path) -> None:
    assert CLI.stat().st_mode & stat.S_IXUSR


def test_contract_negative_fixtures(tmp: Path) -> None:
    req = sample_requirement(tmp)
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    contract = req / "evaluation" / "contract.md"
    data = contract.read_text(encoding="utf-8")

    rows = json.loads(data.split("```json", 1)[1].split("```", 1)[0])
    rows = [row for row in rows if row["acceptance_criterion_id"] != "AC-001"]
    contract.write_text(data.split("```json", 1)[0] + "```json\n" + json.dumps(rows, indent=2) + "\n```\n", encoding="utf-8")
    missing = json.loads(run_cli("validate-contract", "--requirement-dir", str(req), ok=False).stdout)
    assert "MISSING_METRIC" in missing["failure_codes"]
    assert "MISSING_ACCEPTANCE_CRITERIA" in missing["failure_codes"]

    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    data = contract.read_text(encoding="utf-8")
    rows = json.loads(data.split("```json", 1)[1].split("```", 1)[0])
    rows[0]["metric_type"] = "security"
    rows[1]["required_proof"] = "tests pass"
    rows[2]["row_id"] = rows[3]["row_id"]
    contract.write_text(data.split("```json", 1)[0] + "```json\n" + json.dumps(rows, indent=2) + "\n```\n", encoding="utf-8")
    invalid = json.loads(run_cli("validate-contract", "--requirement-dir", str(req), ok=False).stdout)
    assert {"INVALID_METRIC_ENUM", "GENERIC_METRIC_ROW", "DUPLICATE_METRIC_ROW"}.issubset(invalid["failure_codes"])


def test_success_metrics_list_changes_stale_contract(tmp: Path) -> None:
    req = sample_requirement(tmp)
    requirement = req / "requirements.md"
    text = requirement.read_text(encoding="utf-8")
    requirement.write_text(text.replace("## Success Metrics", "## Success Metrics\n\n- Workflow contract remains independently verifiable.", 1), encoding="utf-8")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    requirement.write_text(requirement.read_text(encoding="utf-8").replace(
        "- Workflow contract remains independently verifiable.",
        "- Workflow contract remains independently verifiable.\n- Runtime checks exercise the current candidate.",
        1,
    ), encoding="utf-8")
    stale = aggregate_plan_entry(req).to_dict()
    assert "STALE_REQUIREMENT_HASH" in stale["failure_codes"]


def test_missing_and_duplicate_required_sections_block_validation(tmp: Path) -> None:
    req = sample_requirement(tmp)
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    text = (req / "requirements.md").read_text(encoding="utf-8")
    (req / "requirements.md").write_text(text.replace("## Success Metrics", "## Success Metrics Copy", 1), encoding="utf-8")
    missing = aggregate_plan_entry(req).to_dict()
    assert "MISSING_REQUIRED_SECTION" in missing["failure_codes"]

    req = sample_requirement(tmp, "999-duplicate-section-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    text = (req / "requirements.md").read_text(encoding="utf-8")
    (req / "requirements.md").write_text(text + "\n## Constraints\n\nDuplicate constraints.\n", encoding="utf-8")
    duplicate = aggregate_plan_entry(req).to_dict()
    assert "DUPLICATE_INCLUDED_SECTION" in duplicate["failure_codes"]


def test_generated_rows_are_metric_specific(tmp: Path) -> None:
    req = sample_requirement(tmp)
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    data = (req / "evaluation" / "contract.md").read_text(encoding="utf-8")
    rows = json.loads(data.split("```json", 1)[1].split("```", 1)[0])
    ac001 = [row for row in rows if row["acceptance_criterion_id"] == "AC-001"]
    assert len({row["required_proof"] for row in ac001}) == 6
    assert len({row["pass_fail_rule"] for row in ac001}) == 6
    assert len({row["critical_condition"] for row in ac001}) == 6





def test_prepare_resolves_post_implementation_producers_without_executing_them(tmp: Path) -> None:
    rows = [
        {"evidence_producer_command": "scripts/verify"},
        {"evidence_producer_command": "scripts/verify --regression"},
        {"evidence_producer_command": "scripts/verify --external"},
    ]

    assert resolve_evidence_commands(rows, phase="PREPARE") == ["repository-verify"]


def test_duplicate_acceptance_criteria_block(tmp: Path) -> None:
    req = sample_requirement(tmp)
    text = (req / "requirements.md").read_text(encoding="utf-8")
    (req / "requirements.md").write_text(text.replace("- AC-002:", "- AC-001:"), encoding="utf-8")
    result = json.loads(run_cli("validate-contract", "--requirement-dir", str(req), ok=False).stdout)
    assert "DUPLICATE_ACCEPTANCE_CRITERION" in result["failure_codes"]


def test_human_skip_must_be_structured(tmp: Path) -> None:
    req = sample_requirement(tmp)
    blocked = aggregate_plan_entry(req).to_dict()
    assert "MISSING_CONTRACT" in blocked["failure_codes"]

    write(
        req / "evaluation" / "skip-approval.json",
        json.dumps({"requirement_id": "999-eval-sample", "approved_by": "human",
                    "approved_at": "2026-07-07T00:00:00Z", "approval_source": "chat",
                    "quoted_approval": "skip this specific requirement",
                    "scope": "pre-Plan evaluation-contract gate only",
                    "requirement_semantic_hash": legacy_requirement_hash(req)}),
    )
    ready = aggregate_plan_entry(req).to_dict()
    assert ready["ok"]
    assert ready["evaluation_contract_status"] == "SKIPPED_BY_HUMAN"


def test_fake_codex_runner_and_review_state(tmp: Path) -> None:
    req = sample_requirement(tmp)
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")

    fake = tmp / "fake-codex"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "round_dir = out.parent\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'PASS','findings':[],"
        "'metric_results':[{'metric_type':m,'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']],"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n"
        "print('{\"event\":\"completed\"}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)

    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
        ).stdout
    )
    assert result["runner_status"] == "PASS"
    assert (req / "evaluation" / "runs" / "001" / "input.md").exists()
    assert (req / "evaluation" / "runs" / "001" / "summary.json").exists()

    status = json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1").stdout)
    assert status["closeout_allowed"] is True
    assert status["latest_verdict"] == "PASS"


def test_runner_retries_missing_output(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-retry-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    state = tmp / "attempt-state"
    fake = tmp / "fake-codex-retry"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        f"state = pathlib.Path({str(state)!r})\n"
        "attempt = int(state.read_text()) + 1 if state.exists() else 1\n"
        "state.write_text(str(attempt))\n"
        "print('{\"event\":\"started\"}')\n"
        "if attempt == 1:\n"
        "    raise SystemExit(0)\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'PASS','findings':[],"
        "'metric_results':[{'metric_type':m,'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']],"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "2",
        ).stdout
    )
    assert result["runner_status"] == "PASS"
    assert result["attempt_count"] == 2
    assert "MISSING_RESULT_FILE" in result["attempts"][0]["failure_codes"]


def test_non_pass_evaluator_verdict_blocks_cli(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-nonpass-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-nonpass"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'FIX_BEFORE_SHIP','findings':[{'severity':'WARNING','metric_row_id':'x'}],"
        "'metric_results':{m:{'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']},"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
            ok=False,
        ).stdout
    )
    assert result["runner_status"] == "PASS"
    assert result["evaluation_status"] == "BLOCKED"
    assert result["evaluator_verdict"] == "FIX_BEFORE_SHIP"


def test_pass_with_lowercase_critical_and_missing_identity_blocks(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-critical-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-critical"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'PASS','findings':[{'severity':'critical','message':'missing stable identity'}],"
        "'metric_results':{m:{'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']},"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
            ok=False,
        ).stdout
    )
    assert {"CONFLICTS_WITH_REQUIREMENTS", "MISSING_FINDING_IDENTITY"}.issubset(result["failure_codes"])


def test_finding_identity_normalizes_markdown_round_timestamps_and_paths(tmp: Path) -> None:
    base = critical_finding()
    base["blocking_condition"] = "Missing **review** proof in round 001 at line 44 on 2026-07-07T00:00:00Z."
    base["expected_proof"] = "Run `scripts/verify` and attach result.md from round 001."
    base["artifact_path"] = "./evidence.md"
    variant = critical_finding()
    variant["blocking_condition"] = "Missing review proof in round 002 at line 91 on 2027-01-01T12:30:00Z."
    variant["expected_proof"] = "Run scripts/verify and attach result.md from round 002."
    variant["artifact_path"] = "evidence.md"
    assert finding_key(base) == finding_key(variant)

    changed = dict(variant, metric_row_id="999-review-lifecycle-sample:AC-001:EVIDENCE")
    assert finding_key(base) != finding_key(changed)


def test_unchanged_jsonl_offset_is_diagnosed(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-stall-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-stall"
    fake.write_text(f"#!{sys.executable}\nprint('{{\"event\":\"started\"}}')\n", encoding="utf-8")
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "2",
            ok=False,
        ).stdout
    )
    assert "UNCHANGED_JSONL_OFFSET" in result["attempts"][1]["failure_codes"]


def test_pass_with_nonpass_metric_status_blocks(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-metric-status-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-metric"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'PASS','findings':[],"
        "'metric_results':{'CONTRACT':{'status':'FIX_BEFORE_SHIP'},'EVIDENCE':{'status':'PASS'},'BEHAVIOR':{'status':'PASS'},'REGRESSION':{'status':'PASS'},'QUALITY':{'status':'PASS'},'ANTI_GAMING':{'status':'PASS'}},"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
            ok=False,
        ).stdout
    )
    assert "METRIC_RESULT_NOT_PASS" in result["failure_codes"]


def test_large_evaluation_remains_a_leaf_review(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-subagent-sample")
    text = (req / "requirements.md").read_text(encoding="utf-8")
    extra = "\n".join(
        f"- AC-{index:03d}: Extra acceptance criterion {index}.\n  - Verification: inspect fixture {index}."
        for index in range(3, 9)
    )
    (req / "requirements.md").write_text(text.replace("## Out of Scope / Avoid", extra + "\n\n## Out of Scope / Avoid"), encoding="utf-8")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-subagent"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'PASS','findings':[],"
        "'metric_results':{m:{'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']},"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
        ).stdout
    )
    assert result["evaluation_status"] == "PASS"
    assert result["command"][result["command"].index("--disable") + 1] == "multi_agent"


def test_review_trigger_metadata_does_not_grant_spawn_authority(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-subagent-trigger-sample")
    write(
        req / "evaluation" / "review-triggers.yml",
        """
        triggers:
          - codex_invocation_boundary
        """,
    )
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-subagent-trigger"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'PASS','findings':[],"
        "'metric_results':{m:{'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']},"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
        ).stdout
    )
    assert result["evaluation_status"] == "PASS"


def test_evaluation_prompt_requires_a_solo_leaf_reviewer(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-subagent-prompt-sample")
    write(
        req / "evaluation" / "review-triggers.yml",
        """
        triggers:
          - codex_invocation_boundary
        """,
    )
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-subagent-prompt"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "prompt = sys.stdin.read()\n"
        "subagents = []\n"
        "if 'Act as one leaf Reviewer' not in prompt or 'do not delegate' not in prompt:\n"
        "    raise SystemExit(3)\n"
        "payload = {'verdict':'PASS','findings':[],"
        "'metric_results':{m:{'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']},"
        "'subagents_used':subagents}\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps(payload, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
        ).stdout
    )
    assert result["evaluation_status"] == "PASS"


def test_nonzero_codex_exit_blocks_even_with_parseable_output(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-nonzero-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-nonzero"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'PASS','findings':[],"
        "'metric_results':{m:{'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']},"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n"
        "raise SystemExit(2)\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
            ok=False,
        ).stdout
    )
    assert "CODEX_NONZERO_EXIT" in result["failure_codes"]
    applied = json.loads(run_cli(
        "apply-result", "--requirement-dir", str(req), "--round", "1", ok=False
    ).stdout)
    assert "EVALUATION_SUMMARY_NOT_PASS" in applied["failure_codes"]
    assert applied["closeout_allowed"] is False


def test_apply_result_rejects_a_pass_round_superseded_by_a_newer_round(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-superseded-evaluation-pass")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-pass"
    write_fake_codex(fake, {
        "verdict": "PASS", "findings": [], "metric_results": pass_metric_results(),
        "subagents_used": [],
    })
    for round_number in (1, 2):
        run_cli(
            "run-review", "--requirement-dir", str(req),
            "--implementation-evidence", str(req / "evidence.md"), *add_runner_inputs(tmp, req),
            "--codex-bin", str(fake), "--round", str(round_number), "--timeout-ms", "15000",
            "--max-attempts", "1",
        )
    assert json.loads(run_cli(
        "apply-result", "--requirement-dir", str(req), "--round", "2"
    ).stdout)["closeout_allowed"] is True
    superseded = json.loads(run_cli(
        "apply-result", "--requirement-dir", str(req), "--round", "1", ok=False
    ).stdout)
    assert "SUPERSEDED_EVALUATION_ROUND" in superseded["failure_codes"]
    assert superseded["closeout_allowed"] is False


def test_apply_result_blocks_stale_pass_after_evidence_changes(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-stale-pass-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-pass"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import json, pathlib, sys\n"
        "out = pathlib.Path(sys.argv[sys.argv.index('--output-last-message') + 1])\n"
        "out.write_text('# Result\\n\\n```json\\n' + json.dumps({"
        "'verdict':'PASS','findings':[],"
        "'metric_results':{m:{'status':'PASS'} for m in ['CONTRACT','EVIDENCE','BEHAVIOR','REGRESSION','QUALITY','ANTI_GAMING']},"
        "'subagents_used':[]"
        "}, indent=2) + '\\n```\\n')\n"
        "print('{\"event\":\"started\"}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    run_cli(
        "run-review",
        "--requirement-dir",
        str(req),
        "--implementation-evidence",
        str(req / "evidence.md"),
        *add_runner_inputs(tmp, req),
        "--codex-bin",
        str(fake),
        "--round",
        "1",
        "--timeout-ms",
        "15000",
        "--max-attempts",
        "1",
    )
    assert json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1").stdout)["closeout_allowed"] is True
    write(req / "evidence.md", "# Evidence\n\nImplementation proof changed after PASS.\n")
    stale = json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1", ok=False).stdout)
    assert "STALE_EVALUATION_PASS" in stale["failure_codes"]


def test_apply_result_blocks_stale_pass_after_git_state_changes(tmp: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp, text=True, capture_output=True, check=True)
    subprocess.run(["git", "config", "user.email", "codex@example.test"], cwd=tmp, check=True)
    subprocess.run(["git", "config", "user.name", "Codex"], cwd=tmp, check=True)
    write(tmp / "tracked.txt", "before\n")
    subprocess.run(["git", "add", "tracked.txt"], cwd=tmp, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=tmp, text=True, capture_output=True, check=True)

    req = sample_requirement(tmp, "999-git-stale-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-pass"
    write_fake_codex(
        fake,
        {
            "verdict": "PASS",
            "findings": [],
            "metric_results": pass_metric_results(),
            "subagents_used": [],
        },
    )
    run_cli(
        "run-review",
        "--requirement-dir",
        str(req),
        "--implementation-evidence",
        str(req / "evidence.md"),
        *add_runner_inputs(tmp, req),
        "--codex-bin",
        str(fake),
        "--round",
        "1",
        "--timeout-ms",
        "15000",
        "--max-attempts",
        "1",
        cwd=tmp,
    )
    assert json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1", cwd=tmp).stdout)["closeout_allowed"] is True
    write(tmp / "tracked.txt", "after\n")
    write(tmp / "new-untracked.txt", "new\n")
    stale = json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1", cwd=tmp, ok=False).stdout)
    assert "STALE_EVALUATION_PASS" in stale["failure_codes"]


def test_apply_result_blocks_stale_pass_after_runner_diagnostics_change(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-runner-diagnostics-stale-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-pass"
    write_fake_codex(
        fake,
        {
            "verdict": "PASS",
            "findings": [],
            "metric_results": pass_metric_results(),
            "subagents_used": [],
        },
    )
    run_cli(
        "run-review",
        "--requirement-dir",
        str(req),
        "--implementation-evidence",
        str(req / "evidence.md"),
        *add_runner_inputs(tmp, req),
        "--codex-bin",
        str(fake),
        "--round",
        "1",
        "--timeout-ms",
        "15000",
        "--max-attempts",
        "1",
    )
    assert json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1").stdout)["closeout_allowed"] is True

    jsonl_path = req / "evaluation" / "runs" / "001" / "codex.jsonl"
    jsonl_path.write_text('{"event":"tampered"}\n', encoding="utf-8")
    stale = json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1", ok=False).stdout)
    assert "STALE_EVALUATION_PASS" in stale["failure_codes"]


def test_critical_result_requires_repair_handoff(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-review-lifecycle-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-critical-handoff"
    write_fake_codex(
        fake,
        {
            "verdict": "FIX_BEFORE_SHIP",
            "findings": [critical_finding()],
            "metric_results": pass_metric_results(),
            "subagents_used": [],
        },
    )
    run_cli(
        "run-review",
        "--requirement-dir",
        str(req),
        "--implementation-evidence",
        str(req / "evidence.md"),
        *add_runner_inputs(tmp, req),
        "--codex-bin",
        str(fake),
        "--round",
        "1",
        "--timeout-ms",
        "15000",
        "--max-attempts",
        "1",
        ok=False,
    )
    status = json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1", ok=False).stdout)
    assert "MISSING_REPAIR_HANDOFF" in status["failure_codes"]
    assert status["closeout_allowed"] is False


def test_noncritical_findings_are_recorded_with_disposition_and_allow_closeout(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-noncritical-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-warning"
    write_fake_codex(
        fake,
        {
            "verdict": "PASS",
            "findings": [{"severity": "WARNING", "metric_row_id": "row-1", "disposition": "record_only"}],
            "metric_results": pass_metric_results(),
            "subagents_used": [],
        },
    )
    run_cli(
        "run-review",
        "--requirement-dir",
        str(req),
        "--implementation-evidence",
        str(req / "evidence.md"),
        *add_runner_inputs(tmp, req),
        "--codex-bin",
        str(fake),
        "--round",
        "1",
        "--timeout-ms",
        "60000",
        "--max-attempts",
        "1",
    )
    status = json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1").stdout)
    assert status["closeout_allowed"] is True
    assert status["non_critical_findings"][0]["disposition"] == "record_only"


def test_repair_round_requires_review_rerun_evidence(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-review-lifecycle-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-critical-repair"
    write_fake_codex(
        fake,
        {
            "verdict": "FIX_BEFORE_SHIP",
            "findings": [critical_finding()],
            "metric_results": pass_metric_results(),
            "subagents_used": [],
        },
    )
    run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
            ok=False,
    )
    write(req / "evaluation" / "runs" / "001" / "repair_handoff.md", "# Repair\n\nRepair attempted.\n")
    json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", "1", ok=False).stdout)

    blocked = json.loads(run_cli(
        "run-review", "--requirement-dir", str(req), "--implementation-evidence",
        str(req / "evidence.md"), *add_runner_inputs(tmp, req), "--codex-bin", str(fake), "--round", "2",
        "--timeout-ms", "15000", "--max-attempts", "1", ok=False,
    ).stdout)
    assert blocked["runner_status"] == "PASS"
    assert blocked["evaluation_status"] == "BLOCKED"


def test_same_critical_blocks_after_two_failed_repairs(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-review-lifecycle-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-critical-repeat"
    write_fake_codex(
        fake,
        {
            "verdict": "FIX_BEFORE_SHIP",
            "findings": [critical_finding()],
            "metric_results": pass_metric_results(),
            "subagents_used": [],
        },
    )
    latest_status = None
    for round_number in [1, 2]:
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            *add_runner_inputs(tmp, req),
            "--codex-bin",
            str(fake),
            "--round",
            str(round_number),
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
            ok=False,
        )
        write(req / "evaluation" / "runs" / f"{round_number:03d}" / "repair_handoff.md", "# Repair\n\nRepair attempted.\n")
        latest_status = json.loads(run_cli("apply-result", "--requirement-dir", str(req), "--round", str(round_number), ok=False).stdout)
    assert latest_status is not None
    assert "REPEATED_CRITICAL_BLOCKED" in latest_status["failure_codes"]
    assert latest_status["next_action"] == "report_to_user"


def test_run_review_requires_complete_input_package(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-input-package-sample")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    fake = tmp / "fake-codex-should-not-run"
    marker = tmp / "called"
    fake.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(marker)!r}).write_text('called')\n", encoding="utf-8")
    fake.chmod(0o755)
    result = json.loads(
        run_cli(
            "run-review",
            "--requirement-dir",
            str(req),
            "--implementation-evidence",
            str(req / "evidence.md"),
            "--codex-bin",
            str(fake),
            "--round",
            "1",
            "--timeout-ms",
            "15000",
            "--max-attempts",
            "1",
            ok=False,
        ).stdout
    )
    assert "MISSING_INPUT" in result["failure_codes"]
    assert set(result["missing_inputs"]) == {
        "git_status", "verification_output", "implementation_brake_evidence"
    }
    assert not marker.exists()


def test_verify_stays_generic(tmp: Path) -> None:
    verify_text = (ROOT / "scripts/verify").read_text(encoding="utf-8")
    assert "rust-httpie" not in verify_text
    assert "Cargo.toml" not in verify_text


def test_acceptance_parser_supports_canonical_and_legacy_and_rejects_collisions(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-ac-parser")
    text = (req / "requirements.md").read_text(encoding="utf-8")
    text = text.replace(
        "- AC-001: The validator blocks a missing contract.\n"
        "  - Verification: run `eval_contract.py plan-entry` and inspect machine-readable failure code.\n"
        "- AC-002: The runner writes round output from a separated subprocess.",
        "- **AC-001 — Missing contract:** The validator blocks a missing contract.\n"
        "  - Verification: run `eval_contract.py plan-entry` and inspect machine-readable failure code.\n"
        "- AC-01: A normalization collision must be rejected.\n"
        "  - Verification: parsing fails closed.\n"
        "- AC-002: The runner writes round output from a separated subprocess.",
    )
    (req / "requirements.md").write_text(text, encoding="utf-8")
    doc = read_requirement(req)
    assert [item.ac_id for item in doc.acceptance_criteria] == ["AC-001", "AC-01", "AC-002"]
    assert doc.acceptance_criteria[0].text == "The validator blocks a missing contract."
    assert doc.normalization_colliding_ac_ids == ["AC-001/AC-01"]


def test_zero_acceptance_criteria_and_structural_only_readiness_block_plan(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-zero-ac")
    path = req / "requirements.md"
    text = path.read_text(encoding="utf-8")
    start = text.index("## Acceptance Criteria")
    end = text.index("## Out of Scope / Avoid")
    path.write_text(text[:start] + "## Acceptance Criteria\n\nNone.\n\n" + text[end:], encoding="utf-8")
    result = json.loads(run_cli("init-contract", "--requirement-dir", str(req), ok=False).stdout)
    assert "ZERO_ACCEPTANCE_CRITERIA" in result["failure_codes"]

    req = sample_requirement(tmp, "999-structural-only")
    generated = json.loads(run_cli("init-contract", "--requirement-dir", str(req)).stdout)
    assert generated["evaluation_contract_status"] == "CONTRACT_VALID"
    blocked = aggregate_plan_entry(req).to_dict()
    assert "CONTRACT_REVIEW_REQUIRED" in blocked["failure_codes"]


def test_disposition_matrix_requires_exact_rows(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-matrix")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    rows = json.loads((req / "evaluation" / "contract.md").read_text().split("```json\n", 1)[1].split("\n```", 1)[0])
    dispositions = [
        {"row_id": row["row_id"], "acceptance_criterion_id": row["acceptance_criterion_id"],
         "metric_type": row["metric_type"], "decision": "PASS", "criterion_specific": True,
         "observable": True, "falsifiable": True, "distinguishes_success_from_failure": True,
         "evidence_refs": [row["evidence_source"]], "rationale": "specific observable proof"}
        for row in rows
    ]
    assert validate_disposition_matrix(rows, dispositions).ok
    invalid = dispositions[:-1] + [dict(dispositions[0])]
    result = validate_disposition_matrix(rows, invalid)
    assert not result.ok
    assert {"MISSING_DISPOSITION", "DUPLICATE_DISPOSITION"}.issubset(result.failure_codes)


def test_preplan_resume_and_manifest_confined_persistence(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-preplan")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepared = prepare(req)
    assert prepared["status"] == "PREPARED" and prepared.get("attempt") is None
    initial_manifest = json.loads(
        (Path(prepared["round_path"]) / "dispatch-manifest.json").read_text(encoding="utf-8")
    )
    assert initial_manifest["carry_forward"] == []
    started = record_dispatch_start(req)
    assert started["attempt"] == 1
    invocation = getattr(preplan_review, "record_invocation")(req, "reviewer", "task-preplan")
    assert invocation["ok"]
    source = tmp / "result.json"
    source.write_text(json.dumps(valid_dedicated_result(req, "task-preplan")), encoding="utf-8")
    result_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    saved = persist_result(req, "reviewer", source, task_id="task-preplan", external_result_digest=result_digest)
    assert saved["ok"] and Path(saved["result_path"]).is_file()
    assert "RESULT_ALREADY_PERSISTED" in persist_result(req, "reviewer", source, task_id="task-preplan", external_result_digest=result_digest)["failure_codes"]
    assert "RESULT_ROLE_NOT_ALLOWLISTED" in persist_result(req, "../../requirements.md", source, task_id="task-preplan", external_result_digest=result_digest)["failure_codes"]

    auth = tmp / "resume.json"
    auth.write_text(json.dumps({
        "requirement_id": req.name,
        "predecessor_episode_id": started["episode_id"],
        "approved_by": "human",
        "approved_at": "2026-08-04T00:00:00Z",
        "approval_source": "user message",
        "quoted_approval": "resume this exhausted episode",
        "scope": "resume exhausted pre-Plan evaluation-contract episode",
    }), encoding="utf-8")
    early = resume(req, auth)
    assert "EPISODE_NOT_EXHAUSTED" in early["failure_codes"]


def test_redispatch_consumes_new_round_and_exhausts_episode(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-retry")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepare(req)
    for expected in (1, 2, 3):
        started = record_dispatch_start(req)
        assert started["attempt"] == expected and started["round"] == expected
        if expected < 3:
            prepared = retry_round(req, reason="MALFORMED_REVIEW_ENVELOPE")
            assert prepared["status"] == "PREPARED" and prepared["round"] == expected + 1
    replayed_third = record_dispatch_start(req)
    assert replayed_third["phase"] == "DISPATCH_STARTED"
    assert replayed_third["attempt"] == replayed_third["attempts_used"] == 3
    assert "ATTEMPTS_EXHAUSTED" not in replayed_third.get("failure_codes", [])
    exhausted = retry_round(req, reason="BLOCKED_UNAVAILABLE")
    assert "ATTEMPTS_EXHAUSTED" in exhausted["failure_codes"]
    assert exhausted["attempt_limit"] == 3
    auth = tmp / "exhausted-resume.json"
    auth.write_text(json.dumps({
        "requirement_id": req.name,
        "predecessor_episode_id": exhausted["episode_id"],
        "approved_by": "human",
        "approved_at": "2026-08-04T00:00:00Z",
        "approval_source": "user message",
        "quoted_approval": "resume this exhausted episode",
        "scope": "resume exhausted pre-Plan evaluation-contract episode",
    }), encoding="utf-8")
    first = resume(req, auth)
    second = resume(req, auth)
    assert first["episode_id"] != exhausted["episode_id"]
    assert second["episode_id"] == first["episode_id"]
    assert second["predecessor_episode_id"] == exhausted["episode_id"]
    assert second["status"] == "PREPARED"


def test_retry_requires_dispatched_unusable_round_and_persists_typed_reason(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-retry-transition")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepared = prepare(req)

    rejected_prepared = retry_round(req, reason="MALFORMED_REVIEW_ENVELOPE")
    assert rejected_prepared["round"] == prepared["round"]
    assert "RETRY_REQUIRES_DISPATCH_STARTED" in rejected_prepared["failure_codes"]

    record_dispatch_start(req)
    rejected_arbitrary = retry_round(req, reason="whatever-the-caller-says")
    assert rejected_arbitrary["round"] == prepared["round"]
    assert "INVALID_RETRY_REASON" in rejected_arbitrary["failure_codes"]

    retried = retry_round(req, reason="MALFORMED_REVIEW_ENVELOPE")
    assert retried["round"] == prepared["round"] + 1
    classification = json.loads(
        (Path(prepared["round_path"]) / "decision.json").read_text(encoding="utf-8")
    )
    assert classification == {
        "schema_version": preplan_review.SCHEMA,
        "status": "SUPERSEDED_UNUSABLE_RESULT",
        "failure_classification": "malformed",
        "failure_code": "MALFORMED_REVIEW_ENVELOPE",
        "superseded_by_round": prepared["round"] + 1,
    }

    state_path = req / "evaluation" / "preplan" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["phase"] = "REQUIREMENT_RECHECK_REQUIRED"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    rejected_recheck = retry_round(req, reason="BLOCKED_UNAVAILABLE")
    assert "RETRY_REQUIRES_DISPATCH_STARTED" in rejected_recheck["failure_codes"]


def test_dispatch_start_has_exclusive_claim_and_invocations_follow_scheduled_actor(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-dispatch-order")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_generic_reviewer_obligations(req)
    prepared = prepare(req)
    results: list[dict] = []
    barrier = threading.Barrier(3)

    def start() -> None:
        barrier.wait()
        results.append(record_dispatch_start(req))

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()

    assert len(results) == 2
    assert status(req)["attempts_used"] == 1
    assert any(result.get("phase") == "DISPATCH_STARTED" and result["attempts_used"] == 1 for result in results)
    assert all(
        result.get("phase") == "DISPATCH_STARTED"
        or "DISPATCH_START_IN_PROGRESS" in result.get("failure_codes", [])
        or "CONTRADICTORY_DISPATCH_START_CLAIM" in result.get("failure_codes", [])
        for result in results
    )
    claims = {result["dispatch_start_claim_digest"] for result in results if result.get("dispatch_start_claim_digest")}
    assert len(claims) == 1
    claim_path = Path(prepared["round_path"]) / "dispatch-start.json"
    claim = json.loads(claim_path.read_text(encoding="utf-8"))
    assert claim["attempt"] == 1
    assert claim["round"] == prepared["round"]

    reviewer = preplan_review.record_invocation(req, "reviewer", "task-reviewer")
    assert reviewer["ok"]
    rejected_specialist = preplan_review.record_invocation(
        req, "security-reviewer", "task-security"
    )
    assert "INVOCATION_ROLE_NOT_ALLOWLISTED" in rejected_specialist["failure_codes"]


def test_dispatch_claim_is_atomically_published_before_concurrent_reconciliation(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-dispatch-atomic-publish")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepare(req)
    entered = threading.Event()
    release = threading.Event()
    count_lock = threading.Lock()
    call_count = 0
    original_dump = preplan_review.json.dump
    results: list[dict] = []

    def controlled_dump(value, stream, *args, **kwargs):
        nonlocal call_count
        with count_lock:
            call_count += 1
            current_call = call_count
        if current_call == 1:
            entered.set()
            assert release.wait(timeout=5)
        return original_dump(value, stream, *args, **kwargs)

    def start() -> None:
        results.append(record_dispatch_start(req))

    preplan_review.json.dump = controlled_dump
    try:
        winner = threading.Thread(target=start)
        winner.start()
        assert entered.wait(timeout=5)
        reconciler = threading.Thread(target=start)
        reconciler.start()
        reconciler.join(timeout=5)
        assert not reconciler.is_alive()
        release.set()
        winner.join(timeout=5)
        assert not winner.is_alive()
    finally:
        release.set()
        preplan_review.json.dump = original_dump
    assert len(results) == 2
    assert all("MALFORMED_DISPATCH_START_CLAIM" not in item.get("failure_codes", []) for item in results)
    assert status(req)["attempts_used"] == 1


def test_material_identity_change_preserves_episode_budget_and_forces_full_new_round(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-repair-budget")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    original = prepare(req)
    started = record_dispatch_start(req)
    assert started["attempts_used"] == 1
    contract = req / "evaluation" / "contract.md"
    contract.write_text(contract.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    repaired = prepare(req)
    assert repaired["episode_id"] == original["episode_id"]
    assert repaired["attempts_used"] == 1
    assert repaired["round"] == 2
    assert repaired["status"] == "PREPARED"
    manifest = json.loads((Path(repaired["round_path"]) / "dispatch-manifest.json").read_text())
    assert manifest["carry_forward"] == []
    assert manifest["identity"]["contract_digest"] != original["identity"]["contract_digest"]


def test_preplan_freshness_includes_review_state_and_repository_identity(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-full-freshness")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepared = prepare(req)
    for key in ("requirement_review_state_digest", "repository_head", "repository_status_digest",
                "registry_config_digest"):
        assert prepared["identity"].get(key), key
    review_state = req / "review-state.yml"
    review_state.write_text(review_state.read_text(encoding="utf-8") + "\n# changed acceptance evidence\n", encoding="utf-8")
    stale = status(req)
    assert not stale["ok"]
    assert "STALE_REVIEW_IDENTITY" in stale["failure_codes"]
    assert "requirement_review_state_digest" in stale["stale_identity_fields"]


def test_preplan_state_and_plan_entry_fail_closed_on_tampering(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-state-hardening")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepared = prepare(req)
    state_path = req / "evaluation" / "preplan" / "state.json"
    state = json.loads(state_path.read_text())
    state["phase"] = "CONTRACT_SHIP"
    state["contract_review_status"] = "CONTRACT_SHIP"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    blocked = status(req)
    assert not blocked["ok"]
    assert "INVALID_PREPLAN_STATE" in blocked["failure_codes"]
    gate = aggregate_plan_entry(req).to_dict()
    assert not gate["ok"]

    state_path.write_text("{}", encoding="utf-8")
    malformed = status(req)
    assert not malformed["ok"]
    assert "MALFORMED_PREPLAN_STATE" in malformed["failure_codes"]

    forged = sample_requirement(tmp, "999-state-forged-ship")
    run_cli("init-contract", "--requirement-dir", str(forged))
    add_no_companion_obligations(forged)
    prepare(forged)
    forged_state_path = forged / "evaluation" / "preplan" / "state.json"
    forged_state = json.loads(forged_state_path.read_text())
    forged_state.update({
        "phase": "CONTRACT_SHIP",
        "contract_review_status": "CONTRACT_SHIP",
        "review_result_digest": "forged",
        "decision_digest": "forged",
    })
    forged_state_path.write_text(json.dumps(forged_state), encoding="utf-8")
    forged_status = status(forged)
    assert not forged_status["ok"]
    assert "INVALID_SHIP_ARTIFACT_CHAIN" in forged_status["failure_codes"]
    forged_gate = aggregate_plan_entry(forged).to_dict()
    assert not forged_gate["ok"]


def test_manifest_invocation_and_result_provenance_are_bound(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-provenance")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepare(req)
    started = record_dispatch_start(req)
    record_invocation = getattr(preplan_review, "record_invocation", None)
    assert callable(record_invocation), "typed invocation persistence is required"
    missing_task = record_invocation(req, "reviewer", "")
    assert "INVALID_TASK_ID" in missing_task["failure_codes"]
    invocation = record_invocation(req, "reviewer", "task-parent-123")
    assert invocation["ok"]
    duplicate = record_invocation(req, "reviewer", "task-other")
    assert "INVOCATION_ALREADY_RECORDED" in duplicate["failure_codes"]

    source = tmp / "review.json"
    source.write_text(json.dumps(valid_dedicated_result(req, "task-parent-123")), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    wrong = persist_result(req, "reviewer", source,
                           task_id="task-parent-123", external_result_digest="0" * 64)
    assert "RESULT_DIGEST_MISMATCH" in wrong["failure_codes"]
    saved = persist_result(req, "reviewer", source,
                           task_id="task-parent-123", external_result_digest=digest)
    assert saved["ok"] and saved["task_id"] == "task-parent-123"
    assert saved["result_digest"] == digest
    assert started["attempt"] == 1


def test_persist_and_apply_reject_non_object_or_malformed_envelopes(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-envelope-shape")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepare(req)
    record_dispatch_start(req)
    preplan_review.record_invocation(req, "reviewer", "task-envelope")

    for index, payload in enumerate(([], "not-an-object", {})):
        source = tmp / f"malformed-{index}.json"
        source.write_text(json.dumps(payload), encoding="utf-8")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        rejected = persist_result(
            req, "reviewer", source,
            task_id="task-envelope", external_result_digest=digest,
        )
        assert not rejected.get("ok", False)
        assert "MALFORMED_REVIEW_ENVELOPE" in rejected.get("failure_codes", [])

    nested = valid_dedicated_result(req, "task-envelope")
    nested["dispositions"] = ["not-an-object"]
    nested_source = tmp / "malformed-nested.json"
    nested_source.write_text(json.dumps(nested), encoding="utf-8")
    nested_digest = hashlib.sha256(nested_source.read_bytes()).hexdigest()
    try:
        rejected_nested = persist_result(
            req, "reviewer", nested_source,
            task_id="task-envelope", external_result_digest=nested_digest,
        )
    except Exception as exc:
        raise AssertionError(f"persist leaked a nested envelope type error: {exc}") from exc
    assert not rejected_nested["ok"]
    assert "MALFORMED_DISPOSITION" in rejected_nested["failure_codes"]

    round_dir = Path(status(req)["round_path"])
    target = round_dir / "results" / "reviewer.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("[]", encoding="utf-8")
    blocked = apply_contract_review(req)
    assert not blocked["ok"]
    assert "MALFORMED_REVIEW_ENVELOPE" in blocked["failure_codes"]


def test_prepare_catches_repository_identity_and_type_errors(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-repository-identity")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    original = preplan_review.repository_identity
    try:
        preplan_review.repository_identity = lambda *_args, **_kwargs: []
        try:
            blocked = prepare(req)
        except Exception as exc:
            raise AssertionError(f"prepare leaked an untyped repository identity error: {exc}") from exc
    finally:
        preplan_review.repository_identity = original
    assert not blocked["ok"]
    assert blocked["status"] == "BLOCKED_PREPARATION"
    assert "REPOSITORY_IDENTITY_INVALID" in blocked["failure_codes"]


def test_legacy_plan_entry_rehydration_matrix_is_artifact_derived_and_non_migrating(tmp: Path) -> None:
    classify_legacy_entry = getattr(evaluation_gate, "classify_legacy_entry", None)
    assert callable(classify_legacy_entry), "typed legacy-entry classification is required"
    dormant = sample_requirement(tmp / "dormant", "999-dormant")
    before = {path.relative_to(dormant): path.read_bytes() for path in dormant.rglob("*") if path.is_file()}
    dormant_result = classify_legacy_entry(dormant, attempting_plan=False)
    after = {path.relative_to(dormant): path.read_bytes() for path in dormant.rglob("*") if path.is_file()}
    assert dormant_result == {
        "classification": "dormant_closed_no_migration",
        "action": "none",
        "attempting_plan": False,
    }
    assert after == before

    missing = sample_requirement(tmp / "missing", "999-missing-contract")
    missing_result = aggregate_plan_entry(missing).payload
    assert missing_result["legacy_rehydration"] == {
        "classification": "regenerate_contract",
        "action": "init-contract then prepare-contract-review",
    }

    current = sample_requirement(tmp / "current", "999-current-unreviewed")
    run_cli("init-contract", "--requirement-dir", str(current))
    current_result = aggregate_plan_entry(current).payload
    assert current_result["legacy_rehydration"] == {
        "classification": "review_in_place",
        "action": "prepare-contract-review",
    }

    stale = sample_requirement(tmp / "stale", "999-stale-contract")
    run_cli("init-contract", "--requirement-dir", str(stale))
    requirement = stale / "requirements.md"
    requirement.write_text(
        requirement.read_text(encoding="utf-8").replace("blocks a missing", "blocks a stale"),
        encoding="utf-8",
    )
    stale_result = aggregate_plan_entry(stale).payload
    assert stale_result["legacy_rehydration"]["classification"] == "regenerate_contract"

    skipped = sample_requirement(tmp / "skip", "999-fresh-skip")
    write(skipped / "evaluation" / "skip-approval.json", json.dumps({
        "requirement_id": skipped.name, "approved_by": "human",
        "approved_at": "2026-08-04T00:00:00Z", "approval_source": "user message",
        "quoted_approval": "skip this exact pre-Plan gate",
        "scope": "pre-Plan evaluation-contract gate only",
        "requirement_semantic_hash": requirement_hash(skipped),
    }))
    fresh_skip = aggregate_plan_entry(skipped)
    assert fresh_skip.ok
    assert fresh_skip.payload["legacy_rehydration"]["classification"] == "fresh_skip"

    skipped_requirement = skipped / "requirements.md"
    skipped_requirement.write_text(
        skipped_requirement.read_text(encoding="utf-8").replace("blocks a missing", "blocks a changed"),
        encoding="utf-8",
    )
    stale_skip = aggregate_plan_entry(skipped)
    assert not stale_skip.ok
    assert stale_skip.payload["legacy_rehydration"] == {
        "classification": "stale_skip_rejected",
        "action": "remove or renew the exact human skip, or proceed through canonical contract finalization",
    }


def test_review_semantics_require_pass_booleans_block_findings_and_stable_ids(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-semantic-consistency")
    run_cli("init-contract", "--requirement-dir", str(req))
    rows = json.loads((req / "evaluation" / "contract.md").read_text().split("```json\n", 1)[1].split("\n```", 1)[0])
    dispositions = [
        {"row_id": row["row_id"], "acceptance_criterion_id": row["acceptance_criterion_id"],
         "metric_type": row["metric_type"], "decision": "PASS", "criterion_specific": True,
         "observable": True, "falsifiable": True, "distinguishes_success_from_failure": True,
         "evidence_refs": [row["evidence_source"]], "rationale": "specific observable proof"}
        for row in rows
    ]
    dispositions[0]["decision"] = "BLOCK"
    matrix = validate_disposition_matrix(rows, dispositions, findings=[])
    assert "BLOCK_DISPOSITION_WITHOUT_FINDING" in matrix.failure_codes
    dispositions[0]["decision"] = "PASS"
    dispositions[0]["observable"] = False
    matrix = validate_disposition_matrix(rows, dispositions, findings=[])
    assert "PASS_DISPOSITION_FALSE_ASSERTION" in matrix.failure_codes

    finding = {"severity": "MAJOR", "affected_acceptance_criteria": ["AC-001"],
               "affected_row_ids": [rows[0]["row_id"]], "evidence": ["contract.md"],
               "blocking_condition": "row cannot prove behavior", "expected_correction": "name a real seam",
               "disposition": "OPEN"}
    semantic = {key: finding[key] for key in sorted(finding) if key != "disposition"}
    finding["finding_id"] = hashlib.sha256(json.dumps(semantic, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert validate_finding(finding).ok
    finding["disposition"] = "RESOLVED"
    assert validate_finding(finding).ok


def test_review_obligations_are_exact_and_role_compatible(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-obligations")
    base = {"schema_version": "review-obligations-v1", "requirement_id": req.name,
            "requirement_semantic_hash": requirement_hash(req),
            "decisions": {lens: {"decision": "not_required", "source_refs": ["Acceptance Criteria"],
                                  "rationale_evidence": "accepted decision", "registered_role": "none"}
                          for lens in ("security", "performance", "ux", "devex")}}
    assert validate_review_obligations(base, req.name, requirement_hash(req)).ok
    extra = json.loads(json.dumps(base))
    extra["decisions"]["invented"] = extra["decisions"]["security"]
    assert "REVIEW_OBLIGATIONS_INCOMPLETE" in validate_review_obligations(extra, req.name, requirement_hash(req)).failure_codes
    wrong_role = json.loads(json.dumps(base))
    wrong_role["decisions"]["security"].update({"decision": "required", "registered_role": "performance-reviewer"})
    assert "INCOMPATIBLE_REVIEWER_ROLE" in validate_review_obligations(wrong_role, req.name, requirement_hash(req)).failure_codes
    visual_is_not_task_flow_ux = json.loads(json.dumps(base))
    visual_is_not_task_flow_ux["decisions"]["ux"].update({"decision": "required", "registered_role": "visual-qa-reviewer"})
    assert "INCOMPATIBLE_REVIEWER_ROLE" in validate_review_obligations(
        visual_is_not_task_flow_ux, req.name, requirement_hash(req)
    ).failure_codes


def test_human_skip_requires_current_requirement_hash_and_reports_freshness(tmp: Path) -> None:
    # A legacy skip approval carries only a free-form requirements_hash and no
    # requirement_semantic_hash, so it can never bind to the current requirement.
    legacy = sample_requirement(tmp, "999-legacy-human-skip")
    write(legacy / "evaluation" / "skip-approval.json", json.dumps({
        "requirement_id": legacy.name, "approved_by": "human",
        "approved_at": "2026-08-04T00:00:00Z", "approval_source": "test fixture user message",
        "quoted_approval": "skip this pre-Plan gate", "scope": "pre-Plan evaluation-contract gate only",
        "requirements_hash": "0" * 64,
    }))
    original_approval = (legacy / "evaluation" / "skip-approval.json").read_bytes()
    historical = aggregate_plan_entry(legacy).to_dict()
    assert not historical["ok"]
    assert "UNSTRUCTURED_HUMAN_SKIP" in historical["failure_codes"]
    assert historical["legacy_rehydration"]["classification"] == "stale_skip_rejected"
    assert (legacy / "evaluation" / "skip-approval.json").read_bytes() == original_approval

    req = sample_requirement(tmp, "999-exact-human-skip")
    write(req / "evaluation" / "skip-approval.json", json.dumps({
        "requirement_id": req.name, "approved_by": "human",
        "approved_at": "2026-08-04T00:00:00Z", "approval_source": "test fixture user message",
        "quoted_approval": "skip this exact pre-Plan gate",
        "scope": "pre-Plan evaluation-contract gate only",
        "requirement_semantic_hash": requirement_hash(req),
    }))
    result = aggregate_plan_entry(req).to_dict()
    assert result["ok"]
    assert result["evaluation_contract_status"] == "SKIPPED_BY_HUMAN"
    assert isinstance(result.get("freshness_snapshot"), dict) and result["freshness_snapshot"]
    skip_status = json.loads(run_cli("review-status", "--requirement-dir", str(req)).stdout)
    assert skip_status["evaluation_contract_status"] == "SKIPPED_BY_HUMAN"
    assert skip_status["freshness_snapshot"] == result["freshness_snapshot"]

    path = req / "requirements.md"
    path.write_text(path.read_text().replace("blocks a missing", "blocks a changed", 1), encoding="utf-8")
    stale = aggregate_plan_entry(req).to_dict()
    assert "UNSTRUCTURED_HUMAN_SKIP" in stale["failure_codes"]


def test_requirement_recheck_revokes_ship_with_durable_handoff_and_preserves_budget(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-recheck-transition")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepare(req)
    direct = preplan_review.recheck(req)
    assert "RECHECK_REVIEW_RESULT_REQUIRED" in direct["failure_codes"]
    started = record_dispatch_start(req)
    preplan_review.record_invocation(req, "reviewer", "task-recheck")
    payload = valid_dedicated_result(req, "task-recheck")
    payload["status"] = "REQUIREMENT_RECHECK_REQUIRED"
    payload["requirement_impact"] = {
        "classification": "RECHECK_REQUIRED", "affected_acceptance_criteria": ["AC-001"],
        "reason": "The accepted requirement is not observable.",
        "handoff": "fresh requirement-clarifier review, Requirement SHIP, regeneration, and full review",
    }
    blocked = payload["dispositions"][0]
    blocked["decision"] = "BLOCK"
    semantic_finding = {
        "severity": "MAJOR", "affected_acceptance_criteria": [blocked["acceptance_criterion_id"]],
        "affected_row_ids": [blocked["row_id"]],
        "evidence": [{"ref": blocked["row_id"], "observation": "accepted behavior is unobservable"}],
        "blocking_condition": "The accepted criterion cannot be evaluated.",
        "expected_correction": "Clarify an observable requirement and ship it again.",
    }
    finding_id = hashlib.sha256(json.dumps(semantic_finding, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    payload["findings"] = [{"finding_id": finding_id, **semantic_finding, "disposition": "OPEN"}]
    source = tmp / "recheck-result.json"
    source.write_text(json.dumps(payload), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert persist_result(req, "reviewer", source, task_id="task-recheck",
                          external_result_digest=digest)["ok"]
    result = apply_contract_review(req)
    assert result["status"] == "REQUIREMENT_RECHECK_REQUIRED"
    assert result["attempts_used"] == started["attempts_used"] == 1
    assert result["next_action"] == "route requirement-recheck-handoff.json through requirement-clarifier"
    handoff = json.loads((req / "evaluation" / "preplan" / "requirement-recheck-handoff.json").read_text())
    assert handoff["status"] == "REQUIREMENT_RECHECK_REQUIRED"
    assert handoff["execution_stale"] is True
    assert handoff["prior_contract_ship_revoked"] is True
    assert handoff["review_result_digest"] == digest
    assert handoff["required_sequence"] == [
        "fresh_requirement_ship", "regenerate_contract", "regenerate_review_obligations", "full_contract_review_set"
    ]


def test_superseded_round_rejects_late_results_and_apply_is_replay_safe(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-superseded")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepare(req)
    record_dispatch_start(req)
    preplan_review.record_invocation(req, "reviewer", "late-task")
    old_round = Path(status(req)["round_path"])
    retry_round(req, reason="MALFORMED_REVIEW_ENVELOPE")
    source = tmp / "late.json"
    source.write_text("{}", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    late = persist_result(req, "reviewer", source, task_id="late-task",
                          external_result_digest=digest)
    assert "ROUND_NOT_ACCEPTING_RESULTS" in late["failure_codes"]
    assert json.loads((old_round / "decision.json").read_text())["status"] == "SUPERSEDED_UNUSABLE_RESULT"
    replay = apply_contract_review(req)
    assert replay["status"] == "PREPARED"
    assert "ROUND_NOT_DISPATCHED" in replay["failure_codes"]


def test_review_state_kernel_replays_commits_and_confines_ancestor_symlinks(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-state-kernel")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepared = prepare(req)
    round_dir = Path(prepared["round_path"])
    claim = {"schema_version": preplan_review.SCHEMA, "episode_id": prepared["episode_id"],
             "round": prepared["round"], "attempt": 1}
    (round_dir / "dispatch-start.json").write_text(json.dumps(claim), encoding="utf-8")
    reconciled = record_dispatch_start(req)
    assert reconciled["phase"] == "DISPATCH_STARTED"
    assert reconciled["attempts_used"] == 1

    outside = tmp / "outside-invocations"
    outside.mkdir()
    (round_dir / "invocations").symlink_to(outside, target_is_directory=True)
    unsafe = preplan_review.record_invocation(req, "reviewer", "task-unsafe")
    assert "UNSAFE_PERSISTENCE_PATH" in unsafe["failure_codes"]
    assert not (outside / "reviewer.json").exists()
    (round_dir / "invocations").unlink()

    same_round_alias = round_dir / "alternate-invocations"
    same_round_alias.mkdir()
    (round_dir / "invocations").symlink_to(same_round_alias, target_is_directory=True)
    unsafe_same_round = preplan_review.record_invocation(
        req, "reviewer", "task-unsafe-same-round"
    )
    assert "UNSAFE_PERSISTENCE_PATH" in unsafe_same_round["failure_codes"]
    assert not (same_round_alias / "reviewer.json").exists()
    (round_dir / "invocations").unlink()

    cross_round_alias = round_dir.parent / "999" / "invocations"
    cross_round_alias.mkdir(parents=True)
    (round_dir / "invocations").symlink_to(cross_round_alias, target_is_directory=True)
    unsafe_cross_round = preplan_review.record_invocation(
        req, "reviewer", "task-unsafe-cross-round"
    )
    assert "UNSAFE_PERSISTENCE_PATH" in unsafe_cross_round["failure_codes"]
    assert not (cross_round_alias / "reviewer.json").exists()
    (round_dir / "invocations").unlink()

    preplan_review.record_invocation(req, "reviewer", "task-replay")
    source = tmp / "ship-result.json"
    source.write_text(json.dumps(valid_dedicated_result(req, "task-replay")), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert persist_result(req, "reviewer", source, task_id="task-replay",
                          external_result_digest=digest)["ok"]
    state_path = req / "evaluation" / "preplan" / "state.json"
    pre_commit_state = state_path.read_bytes()
    assert apply_contract_review(req)["status"] == "CONTRACT_SHIP"
    state_path.write_bytes(pre_commit_state)
    replayed = apply_contract_review(req)
    assert replayed["status"] == "CONTRACT_SHIP" and replayed["ok"]
    ready = aggregate_plan_entry(req).to_dict()
    assert ready["ok"]
    assert isinstance(ready.get("freshness_snapshot"), dict) and ready["freshness_snapshot"]
    cli_status = json.loads(run_cli("review-status", "--requirement-dir", str(req)).stdout)
    assert cli_status["evaluation_contract_status"] == "CONTRACT_SHIP"
    assert cli_status["freshness_snapshot"] == ready["freshness_snapshot"]


def test_apply_allows_resolved_major_finding_to_converge(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-resolved-finding")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepare(req)
    record_dispatch_start(req)
    preplan_review.record_invocation(req, "reviewer", "task-resolved")
    result = valid_dedicated_result(req, "task-resolved")
    row = result["dispositions"][0]
    finding = {
        "severity": "MAJOR",
        "affected_acceptance_criteria": [row["acceptance_criterion_id"]],
        "affected_row_ids": [row["row_id"]],
        "evidence": ["fresh repaired contract evidence"],
        "blocking_condition": "the original row was not independently falsifiable",
        "expected_correction": "make the repaired row independently falsifiable",
        "disposition": "RESOLVED",
    }
    semantic = {key: finding[key] for key in sorted(finding) if key != "disposition"}
    finding["finding_id"] = hashlib.sha256(
        json.dumps(semantic, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    result["findings"] = [finding]
    source = tmp / "resolved-result.json"
    source.write_text(json.dumps(result), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert persist_result(
        req, "reviewer", source,
        task_id="task-resolved", external_result_digest=digest,
    )["ok"]

    applied = apply_contract_review(req)
    assert applied["ok"] and applied["status"] == "CONTRACT_SHIP"


def test_tampered_episode_identifier_cannot_escape_preplan_root(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-state-traversal")
    run_cli("init-contract", "--requirement-dir", str(req))
    add_no_companion_obligations(req)
    prepare(req)
    state_path = req / "evaluation" / "preplan" / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["episode_id"] = "../../../escaped"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    escaped = req / "escaped"
    escaped.mkdir()
    (escaped / "episode.json").write_text("{}", encoding="utf-8")
    blocked = status(req)
    assert "UNSAFE_PERSISTENCE_PATH" in blocked["failure_codes"]


def test_separated_evaluation_rejects_untyped_brake_evidence_before_dispatch(tmp: Path) -> None:
    req = sample_requirement(tmp, "999-untyped-brake")
    run_cli("init-contract", "--requirement-dir", str(req), "--mark-ready")
    write(req / "evidence.md", "# Evidence\n\nImplementation proof.\n")
    git_status = tmp / "git-status.txt"
    verification = tmp / "verification-output.txt"
    arbitrary = req / "reviews" / "implementation-brake.json"
    write(git_status, "clean\n")
    write(verification, "verification passed\n")
    write(arbitrary, "arbitrary unrelated bytes; no typed verdict\n")
    fake = tmp / "fake-codex-should-not-run-for-untyped-brake"
    marker = tmp / "untyped-brake-called"
    write(fake, f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(marker)!r}).write_text('called')\n")
    fake.chmod(0o755)
    result = json.loads(run_cli(
        "run-review", "--requirement-dir", str(req),
        "--implementation-evidence", str(req / "evidence.md"), "--git-status", str(git_status),
        "--verification-output", str(verification),
        "--implementation-brake-evidence", str(arbitrary),
        "--codex-bin", str(fake), "--round", "1", "--timeout-ms", "15000", "--max-attempts", "1",
        ok=False,
    ).stdout)
    assert "INVALID_IMPLEMENTATION_BRAKE_EVIDENCE" in result["failure_codes"]
    assert not marker.exists()


def test_repository_identity_binds_dirty_file_bytes(tmp: Path) -> None:
    repo, _req = initialize_fixture_repository(tmp, "999-content-freshness")
    evidence = repo / "evidence-producer.txt"
    evidence.write_text("dirty version one\n", encoding="utf-8")
    first = repository_identity(repo)
    evidence.write_text("dirty version two\n", encoding="utf-8")
    second = repository_identity(repo)
    assert first["repository_status_digest"] != second["repository_status_digest"]


def test_command_policy_records_typed_bounded_outcomes(tmp: Path) -> None:
    import eval_contract_lib.command_policy as command_policy
    original = dict(command_policy.COMMANDS)
    try:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS["nonzero"] = PolicyCommand(
            "nonzero", (sys.executable, "-c", "import sys; print('bounded'); sys.exit(7)"),
            timeout_seconds=3, output_limit=100,
        )
        record = run_policy_command("nonzero", tmp)
        assert record["status"] == "NONZERO" and record["exit_code"] == 7
        assert record["cwd"] == str(tmp.resolve()) and record["timeout_seconds"] == 3
        assert record["output_digest"] == hashlib.sha256(record["output"].encode()).hexdigest()
        assert record["signal"] is None and record["shell"] is False
    finally:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS.update(original)


def test_command_policy_blocks_recursive_preparation_execution(tmp: Path) -> None:
    import eval_contract_lib.command_policy as command_policy
    original = dict(command_policy.COMMANDS)
    previous_depth = os.environ.get("CODEX_EVAL_PREPLAN_COMMAND_DEPTH")
    marker = tmp / "recursive-command-ran"
    try:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS["recursive"] = PolicyCommand(
            "recursive",
            (sys.executable, "-c", f"from pathlib import Path; Path({str(marker)!r}).write_text('ran')"),
        )
        os.environ["CODEX_EVAL_PREPLAN_COMMAND_DEPTH"] = "1"
        record = run_policy_command("recursive", tmp)
        assert record["status"] == "REENTRANT_POLICY"
        assert record["shell"] is False
        assert not marker.exists()
    finally:
        if previous_depth is None:
            os.environ.pop("CODEX_EVAL_PREPLAN_COMMAND_DEPTH", None)
        else:
            os.environ["CODEX_EVAL_PREPLAN_COMMAND_DEPTH"] = previous_depth
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS.update(original)


def test_command_preparation_api_is_typed_and_explicit(tmp: Path) -> None:
    assert callable(getattr(preplan_review, "capture_command_baseline", None))
    assert {"allowed_phases", "evidence_commands", "source_paths"}.issubset(
        PolicyCommand.__dataclass_fields__
    )


def test_prepare_executes_only_code_owned_applicable_commands_and_persists_input(tmp: Path) -> None:
    import eval_contract_lib.command_policy as command_policy
    original = dict(command_policy.COMMANDS)
    try:
        repo, req = initialize_fixture_repository(tmp, "999-command-prepare")
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS["safe-check"] = PolicyCommand(
            "safe-check",
            (sys.executable, "-c", "print('evidence-ready')"),
            allowed_phases=("PRE_EPISODE_BASELINE", "PREPARE"),
            evidence_commands=("safe-check",),
            source_paths=("evidence-producer.txt",),
        )
        replace_contract_command(req, "safe-check")
        prepared = prepare(req)
        assert prepared["status"] == "PREPARED"
        identity = prepared["identity"]
        assert identity["policy_digest"]
        assert identity["preparation_digest"]
        assert set(identity["command_records"]) == {"safe-check"}
        record_ref = identity["command_records"]["safe-check"]
        record_path = Path(record_ref["path"])
        record = json.loads(record_path.read_text(encoding="utf-8"))
        assert record["status"] == "PASS"
        assert record["shell"] is False
        assert record_ref["digest"] == hashlib.sha256(record_path.read_bytes()).hexdigest()
        round_input = json.loads((Path(prepared["round_path"]) / "input.json").read_text(encoding="utf-8"))
        assert round_input["preparation_digest"] == identity["preparation_digest"]

        marker = repo / "injection-ran"
        injected = sample_requirement(repo, "999-command-injection")
        run_cli("init-contract", "--requirement-dir", str(injected))
        add_no_companion_obligations(injected)
        replace_contract_command(injected, f"safe-check; touch {marker}")
        blocked = prepare(injected)
        assert blocked["status"] == "BLOCKED_PREPARATION"
        assert "COMMAND_POLICY_REJECTED" in blocked["failure_codes"]
        assert not marker.exists()
        assert not (injected / "evaluation" / "preplan" / "state.json").exists()
    finally:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS.update(original)


def test_pre_episode_baseline_is_bound_and_only_unrelated_nonzero_is_nonblocking(tmp: Path) -> None:
    import eval_contract_lib.command_policy as command_policy
    original = dict(command_policy.COMMANDS)
    try:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS["known-failure"] = PolicyCommand(
            "known-failure",
            (sys.executable, "-c", "import sys; print('known pre-existing failure'); sys.exit(9)"),
            allowed_phases=("PRE_EPISODE_BASELINE", "PREPARE"),
            evidence_commands=("known-failure",),
            source_paths=("evidence-producer.txt",),
        )
        repo, req = initialize_fixture_repository(tmp, "999-unrelated-baseline")
        replace_contract_command(req, "known-failure")
        attribution = {
            "classification": "UNRELATED",
            "failure_source_paths": ["evidence-producer.txt"],
            "related_acceptance_criteria": [],
            "related_evidence_paths": [],
            "viability_blocking": False,
            "rationale": "the producer reports an established unrelated fixture defect",
        }
        captured = preplan_review.capture_command_baseline(req, "known-failure", attribution)
        assert captured["status"] == "BASELINE_CAPTURED"
        assert captured["repository_head"]
        assert captured["repository_status_digest"]
        assert captured["policy_digest"]
        assert captured["output_digest"]
        assert captured["source_path_digests"]
        prepared = prepare(req)
        assert prepared["status"] == "PREPARED"
        command_ref = prepared["identity"]["command_records"]["known-failure"]
        assert command_ref["classification"] == "PREEXISTING_UNRELATED_NONZERO"
        assert command_ref["baseline_digest"] == hashlib.sha256(
            Path(captured["baseline_path"]).read_bytes()
        ).hexdigest()
        late = preplan_review.capture_command_baseline(req, "known-failure", attribution)
        assert "BASELINE_MUST_PREDATE_EPISODE" in late["failure_codes"]
    finally:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS.update(original)


def test_nonzero_without_fresh_unrelated_viable_baseline_blocks_before_episode(tmp: Path) -> None:
    import eval_contract_lib.command_policy as command_policy
    original = dict(command_policy.COMMANDS)
    try:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS["failing-check"] = PolicyCommand(
            "failing-check",
            (sys.executable, "-c", "import sys; print('failure'); sys.exit(5)"),
            allowed_phases=("PRE_EPISODE_BASELINE", "PREPARE"),
            evidence_commands=("failing-check",),
            source_paths=("evidence-producer.txt",),
        )
        scenarios = [
            (None, "COMMAND_FAILURE_NEW_OR_UNATTRIBUTED"),
            ({"classification": "TARGET_RELATED", "failure_source_paths": ["evidence-producer.txt"],
              "related_acceptance_criteria": ["AC-001"], "related_evidence_paths": [],
              "viability_blocking": False, "rationale": "touches the reviewed AC"},
             "COMMAND_FAILURE_TARGET_RELATED"),
            ({"classification": "AMBIGUOUS", "failure_source_paths": ["evidence-producer.txt"],
              "related_acceptance_criteria": [], "related_evidence_paths": [],
              "viability_blocking": False, "rationale": "relationship cannot be established"},
             "COMMAND_FAILURE_AMBIGUOUS"),
            ({"classification": "UNRELATED", "failure_source_paths": ["evidence-producer.txt"],
              "related_acceptance_criteria": [], "related_evidence_paths": [],
              "viability_blocking": True, "rationale": "failure prevents producer viability judgment"},
             "COMMAND_FAILURE_VIABILITY_BLOCKING"),
        ]
        for index, (attribution, expected_code) in enumerate(scenarios):
            scenario_root = tmp / str(index)
            _repo, req = initialize_fixture_repository(scenario_root, f"999-baseline-block-{index}")
            replace_contract_command(req, "failing-check")
            if attribution is not None:
                captured = preplan_review.capture_command_baseline(req, "failing-check", attribution)
                assert captured["status"] == "BASELINE_CAPTURED"
            blocked = prepare(req)
            assert blocked["status"] == "BLOCKED_PREPARATION"
            assert expected_code in blocked["failure_codes"]
            assert blocked["attempts_used"] == 0
            assert not (req / "evaluation" / "preplan" / "state.json").exists()
    finally:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS.update(original)


def test_preparation_blocks_bounded_execution_and_persistence_failures_without_attempt(tmp: Path) -> None:
    import eval_contract_lib.command_policy as command_policy
    original_commands = dict(command_policy.COMMANDS)
    original_runner = preplan_review.run_policy_command
    original_atomic = preplan_review._atomic
    try:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS["bounded-check"] = PolicyCommand(
            "bounded-check",
            (sys.executable, "-c", "print('unused')"),
            allowed_phases=("PREPARE",),
            evidence_commands=("bounded-check",),
            source_paths=("evidence-producer.txt",),
        )
        outcomes = {
            "TIMEOUT": "COMMAND_EXECUTION_TIMEOUT",
            "SIGNAL": "COMMAND_EXECUTION_SIGNAL",
            "OUTPUT_LIMIT": "COMMAND_OUTPUT_LIMIT",
            "MISSING_CWD": "COMMAND_MISSING_CWD",
        }
        for index, (outcome, expected_code) in enumerate(outcomes.items()):
            _repo, req = initialize_fixture_repository(tmp / outcome, f"999-command-{index}")
            replace_contract_command(req, "bounded-check")

            def fake_run(command_id: str, repository_root: Path, *, phase: str = "PREPARE", _outcome: str = outcome) -> dict:
                return {
                    "schema_version": "evaluation-command-record-v1", "command_id": command_id,
                    "phase": phase, "argv": ["fixed"], "cwd": str(repository_root),
                    "timeout_seconds": 1, "output_limit": 1, "shell": False,
                    "policy_digest": command_policy.policy_digest(), "status": _outcome,
                    "exit_code": None, "signal": 9 if _outcome == "SIGNAL" else None,
                    "output": "", "output_digest": hashlib.sha256(b"").hexdigest(),
                    "source_path_digests": {"evidence-producer.txt": hashlib.sha256(
                        (repository_root / "evidence-producer.txt").read_bytes()
                    ).hexdigest()},
                }

            preplan_review.run_policy_command = fake_run
            blocked = prepare(req)
            assert expected_code in blocked["failure_codes"]
            assert blocked["attempts_used"] == 0
            assert not (req / "evaluation" / "preplan" / "state.json").exists()

        _repo, req = initialize_fixture_repository(tmp / "persist", "999-command-persist")
        replace_contract_command(req, "bounded-check")
        preplan_review.run_policy_command = lambda command_id, repository_root, phase="PREPARE": {
            "schema_version": "evaluation-command-record-v1", "command_id": command_id,
            "phase": phase, "argv": ["fixed"], "cwd": str(repository_root),
            "timeout_seconds": 1, "output_limit": 10, "shell": False,
            "policy_digest": command_policy.policy_digest(), "status": "PASS", "exit_code": 0,
            "signal": None, "output": "ok", "output_digest": hashlib.sha256(b"ok").hexdigest(),
            "source_path_digests": {"evidence-producer.txt": hashlib.sha256(
                (_repo / "evidence-producer.txt").read_bytes()
            ).hexdigest()},
        }

        def fail_preparation_persistence(
            path: Path, value: object, *, root: Path, exclusive: bool = False
        ) -> None:
            if "preparations" in path.parts:
                raise OSError("simulated quota failure")
            original_atomic(path, value, root=root, exclusive=exclusive)

        preplan_review._atomic = fail_preparation_persistence
        blocked = prepare(req)
        assert "PREPARATION_PERSISTENCE_FAILED" in blocked["failure_codes"]
        assert blocked["attempts_used"] == 0
        assert not (req / "evaluation" / "preplan" / "state.json").exists()
    finally:
        preplan_review._atomic = original_atomic
        preplan_review.run_policy_command = original_runner
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS.update(original_commands)


def test_dispatch_status_and_ship_freshness_reject_preparation_tampering(tmp: Path) -> None:
    import eval_contract_lib.command_policy as command_policy
    original = dict(command_policy.COMMANDS)
    try:
        repo, req = initialize_fixture_repository(tmp, "999-preparation-tamper")
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS["safe-check"] = PolicyCommand(
            "safe-check", (sys.executable, "-c", "print('ready')"),
            allowed_phases=("PREPARE",), evidence_commands=("safe-check",),
            source_paths=("evidence-producer.txt",),
        )
        replace_contract_command(req, "safe-check")
        prepared = prepare(req)
        command_path = Path(prepared["identity"]["command_records"]["safe-check"]["path"])
        command_path.write_text(command_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        blocked_status = status(req)
        assert not blocked_status["ok"]
        assert "PREPARATION_RECORD_TAMPERED" in blocked_status["failure_codes"]
        blocked_dispatch = record_dispatch_start(req)
        assert "PREPARATION_RECORD_TAMPERED" in blocked_dispatch["failure_codes"]
        assert blocked_dispatch["attempts_used"] == 0
        episode = json.loads(Path(blocked_dispatch["episode_path"]).read_text(encoding="utf-8"))
        assert episode["attempts_used"] == 0
    finally:
        command_policy.COMMANDS.clear()
        command_policy.COMMANDS.update(original)


def test_live_manifest_requires_exact_case_evidence_and_expected_dispositions(tmp: Path) -> None:
    # Repository freshness belongs to this fixture, not the shared checkout.
    repository = tmp / "repository"
    for relative in (
        ".codex/config.toml",
        ".codex/agents/reviewer.toml",
        "scripts/verify",
        "tests/codex/verify_evaluation_contract_gate.py",
    ):
        target = repository / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / relative).read_bytes())
    subprocess.run(("git", "init", "-q"), cwd=repository, check=True)
    subprocess.run(("git", "add", "."), cwd=repository, check=True)
    subprocess.run(
        ("git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test", "commit", "-qm", "fixture"),
        cwd=repository, check=True,
    )

    def fixture_cli(*args: str, ok: bool = True) -> subprocess.CompletedProcess[str]:
        # The CLI derives its repository from module metadata; restore it even
        # when validation fails so other tests keep their original binding.
        original_file = EVAL_CLI.__file__
        try:
            EVAL_CLI.__file__ = str(repository / ".codex/skills/evaluation-contract-gate/scripts/eval_contract_lib/cli.py")
            return run_cli(*args, ok=ok)
        finally:
            EVAL_CLI.__file__ = original_file

    weak = {
        "weak-contract": "CONTRACT", "weak-evidence": "EVIDENCE", "weak-behavior": "BEHAVIOR",
        "weak-regression": "REGRESSION", "weak-quality": "QUALITY", "weak-anti-gaming": "ANTI_GAMING",
    }
    live_root = (tmp / "requirements" / "999-live" / "evaluation" / "live").resolve()
    config_digest = hashlib.sha256(
        (repository / ".codex" / "agents" / "reviewer.toml").read_bytes()
    ).hexdigest()
    cases = []
    metric_types = ("CONTRACT", "EVIDENCE", "BEHAVIOR", "REGRESSION", "QUALITY", "ANTI_GAMING")
    live_repository_identity = repository_identity(repository)
    verify_command = preplan_review.COMMANDS["repository-verify"]
    command_record = {
        "schema_version": "evaluation-command-record-v1", "command_id": "repository-verify",
        "phase": "PREPARE", "argv": list(verify_command.argv), "cwd": str(repository),
        "timeout_seconds": verify_command.timeout_seconds, "output_limit": verify_command.output_limit,
        "shell": False, "policy_digest": preplan_review.policy_digest(), "status": "PASS",
        "exit_code": 0, "signal": None, "output": "verification passed",
        "output_digest": hashlib.sha256(b"verification passed").hexdigest(),
        "source_path_digests": preplan_review.source_path_digests(verify_command, repository),
    }
    command_record_digest = hashlib.sha256(
        json.dumps(command_record, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    for case_id in sorted(preplan_review.LIVE_CASE_IDS if hasattr(preplan_review, "LIVE_CASE_IDS") else {
        "strong-108-generic-reviewer", *weak, "repository-grounding"
    }):
        input_path = live_root / case_id / "input.json"
        result_path = live_root / case_id / "result.json"
        expected_count = 108 if case_id == "strong-108-generic-reviewer" else 6
        expected = "CONTRACT_SHIP" if case_id in {"strong-108-generic-reviewer", "repository-grounding"} else "BLOCKED_FINDINGS"
        contract_rows = []
        criterion_count = 18 if case_id == "strong-108-generic-reviewer" else 1
        for criterion_index in range(criterion_count):
            ac_id = f"AC-{criterion_index + 1:03d}"
            for metric in metric_types:
                contract_rows.append({
                    "row_id": f"{case_id}:{ac_id}:{metric}", "acceptance_criterion_id": ac_id,
                    "metric_type": metric, "evidence_producer_command": "scripts/verify",
                })
        input_value = {
            "schema_version": "evaluation-contract-live-case-input-v1", "case_id": case_id,
            "expected_outcome": expected, "expected_disposition_count": expected_count,
            "mutation_metric_type": weak.get(case_id),
            "contract_rows": contract_rows,
            "command_records": {"repository-verify": command_record},
            "repository_identity": live_repository_identity,
        }
        input_path.parent.mkdir(parents=True, exist_ok=True)
        input_path.write_text(json.dumps(input_value), encoding="utf-8")
        input_digest = hashlib.sha256(input_path.read_bytes()).hexdigest()
        dispositions = []
        block_index = (
            next(index for index, row in enumerate(contract_rows) if row["metric_type"] == weak[case_id])
            if case_id in weak else 0
        )
        for index, row in enumerate(contract_rows):
            dispositions.append({
                "row_id": row["row_id"], "acceptance_criterion_id": row["acceptance_criterion_id"],
                "metric_type": row["metric_type"],
                "decision": "BLOCK" if index == block_index and expected == "BLOCKED_FINDINGS" else "PASS",
                "criterion_specific": True, "observable": True, "falsifiable": True,
                "distinguishes_success_from_failure": True,
                "evidence_refs": ["scripts/verify"], "rationale": "criterion-specific executable evidence",
            })
        finding_semantic = {
            "severity": "MAJOR", "affected_row_ids": [dispositions[block_index]["row_id"]],
            "affected_acceptance_criteria": [dispositions[block_index]["acceptance_criterion_id"]],
            "evidence": [{"ref": "input", "observation": "adversarial case must block"}],
            "blocking_condition": "The frozen adversarial row is not acceptable.",
            "expected_correction": "Restore criterion-specific executable proof.",
        }
        findings = [] if expected == "CONTRACT_SHIP" else [{
            "finding_id": hashlib.sha256(json.dumps(
                finding_semantic, sort_keys=True, separators=(",", ":")
            ).encode()).hexdigest(), **finding_semantic, "disposition": "OPEN",
        }]
        result_value = {
            "schema_version": "evaluation-contract-review-result-v1",
            "review_kind": "evaluation_contract_preplan",
            "registered_role": "reviewer",
            "status": "CONTRACT_SHIP" if expected == "CONTRACT_SHIP" else "BLOCKED_INVALID",
            "identity": {"live_case_input_digest": input_digest},
            "invocation_provenance": {
                "registered_role": "reviewer", "task_id": f"task-{case_id}",
                "agent_config_digest": config_digest, "artifact_origin": "collaboration_runtime",
                "synthetic": False,
            },
            "environment": {"model": "registered-live-reviewer", "worktree_root": str(repository)},
            "dispositions": dispositions, "findings": findings,
            "companion_consumption": [],
            "command_record_consumption": {"repository-verify": command_record_digest},
            "repository_evidence_refs": [str(repository / "tests/codex/verify_evaluation_contract_gate.py")]
            if case_id == "repository-grounding" else [],
            "failure_codes": [],
        }
        result_path.write_text(json.dumps(result_value), encoding="utf-8")
        cases.append({
            "case_id": case_id, "expected_outcome": expected, "outcome": expected,
            "input_path": str(input_path), "input_digest": input_digest,
            "result_path": str(result_path), "result_digest": hashlib.sha256(result_path.read_bytes()).hexdigest(),
            "registered_role": "reviewer", "task_id": f"task-{case_id}",
            "agent_config_digest": config_digest, "complete": True, "truncated": False, "inconclusive": False,
            "disposition_count": expected_count, "blocking_finding_count": len(findings),
            "repository_evidence_refs": ["tests/codex/verify_evaluation_contract_gate.py"] if case_id == "repository-grounding" else [],
            "blocking_metric_type": weak.get(case_id),
        })
    manifest = {"schema_version": "evaluation-contract-live-manifest-v1", "cases": cases}
    dummy = json.loads(json.dumps(manifest))
    dummy_result = Path(dummy["cases"][0]["result_path"])
    dummy_original = dummy_result.read_bytes()
    dummy_result.write_text(json.dumps({"case": dummy["cases"][0]["case_id"], "complete": True}), encoding="utf-8")
    dummy["cases"][0]["result_digest"] = hashlib.sha256(dummy_result.read_bytes()).hexdigest()
    rejected_dummy = validate_live_manifest(dummy)
    assert not rejected_dummy.ok
    assert "DUMMY_LIVE_ARTIFACT" in rejected_dummy.failure_codes

    first_result = Path(cases[0]["result_path"])
    first_result.write_bytes(dummy_original)
    cases[0]["result_digest"] = hashlib.sha256(first_result.read_bytes()).hexdigest()
    assert validate_live_manifest(manifest, allowed_live_root=live_root, repository_root=repository).ok
    source = repository / "scripts/verify"
    original_source = source.read_bytes()
    try:
        source.write_bytes(original_source + b"\n# actual fixture source drift\n")
        stale = validate_live_manifest(manifest, allowed_live_root=live_root, repository_root=repository)
        assert not stale.ok
        assert {"STALE_LIVE_COMMAND_RECORD", "INVALID_LIVE_COMMAND_RECORD"} <= stale.failure_codes
    finally:
        source.write_bytes(original_source)
    assert validate_live_manifest(manifest, allowed_live_root=live_root, repository_root=repository).ok
    strong_case = next(item for item in cases if item["case_id"] == "strong-108-generic-reviewer")
    strong_result_path = Path(strong_case["result_path"])
    strong_result_bytes = strong_result_path.read_bytes()
    duplicated_manifest = json.loads(json.dumps(manifest))
    duplicated_case = next(item for item in duplicated_manifest["cases"]
                           if item["case_id"] == "strong-108-generic-reviewer")
    duplicated_result = json.loads(strong_result_bytes)
    duplicated_result["dispositions"] = [dict(duplicated_result["dispositions"][0]) for _ in range(108)]
    strong_result_path.write_text(json.dumps(duplicated_result), encoding="utf-8")
    duplicated_case["result_digest"] = hashlib.sha256(strong_result_path.read_bytes()).hexdigest()
    duplicate_rejected = validate_live_manifest(
        duplicated_manifest, allowed_live_root=live_root, repository_root=repository
    )
    assert not duplicate_rejected.ok
    assert {"DUPLICATE_DISPOSITION", "MISSING_DISPOSITION"}.intersection(duplicate_rejected.failure_codes)
    strong_result_path.write_bytes(strong_result_bytes)
    manifest_path = live_root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    cli_valid = json.loads(fixture_cli(
        "validate-live-manifest", "--requirement-dir", str(live_root.parents[1]),
        "--manifest", str(manifest_path),
    ).stdout)
    assert cli_valid["status"] == "LIVE_MANIFEST_COMPLETE"

    outside = tmp / "outside-result.json"
    outside.write_bytes(Path(cases[0]["result_path"]).read_bytes())
    confined = json.loads(json.dumps(manifest))
    confined["cases"][0]["result_path"] = str(outside)
    confined["cases"][0]["result_digest"] = hashlib.sha256(outside.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(confined), encoding="utf-8")
    rejected_path = json.loads(fixture_cli(
        "validate-live-manifest", "--requirement-dir", str(live_root.parents[1]),
        "--manifest", str(manifest_path), ok=False,
    ).stdout)
    assert "LIVE_ARTIFACT_PATH_OUTSIDE_ROOT" in rejected_path["failure_codes"]

    cases[0]["result_digest"] = "0" * 64
    invalid = validate_live_manifest(manifest, allowed_live_root=live_root, repository_root=repository)
    assert "LIVE_ARTIFACT_DIGEST_MISMATCH" in invalid.failure_codes


def test_evaluation_contract_gate_skill_clarifies_direct_evaluation_and_preserves_historical_boundaries(tmp: Path) -> None:
    codex_skill = ROOT / ".codex/skills/evaluation-contract-gate/SKILL.md"
    claude_skill = ROOT / ".claude/skills/evaluation-contract-gate/SKILL.md"
    agents_skill = ROOT / ".agents/skills/evaluation-contract-gate"
    assert codex_skill.is_file()
    assert claude_skill.is_file()
    assert not agents_skill.exists() and not agents_skill.is_symlink(), ".agents/skills must not duplicate evaluation-contract-gate"


def _run_single_test(test_name: str) -> None:
    os.environ.pop("CODEX_EVAL_PREPLAN_COMMAND_DEPTH", None)
    fn = globals()[test_name]
    with tempfile.TemporaryDirectory() as d:
        try:
            fn(Path(d))
        except TypeError:
            fn()


def main() -> None:
    import tempfile

    # The suite dogfoods command-policy execution while it may itself be run by
    # the outer repository-verify policy. Keep unit probes hermetic instead of
    # inheriting the outer recursion marker.
    os.environ.pop("CODEX_EVAL_PREPLAN_COMMAND_DEPTH", None)

    tests = [
        test_contract_generation_validation_and_staleness,
        test_plan_entry_enforces_applicable_expansion_review,
        test_scope_boundary_change_stales_evaluation_contract,
        test_legacy_requirement_hash_excludes_absent_optional_scope_boundary,
        test_requirement_artifact_validator_enforces_expansion_review_state,
        test_cli_wrapper_is_directly_executable,
        test_contract_negative_fixtures,
        test_success_metrics_list_changes_stale_contract,
        test_missing_and_duplicate_required_sections_block_validation,
        test_generated_rows_are_metric_specific,
        test_prepare_resolves_post_implementation_producers_without_executing_them,
        test_duplicate_acceptance_criteria_block,
        test_human_skip_must_be_structured,
        test_fake_codex_runner_and_review_state,
        test_runner_retries_missing_output,
        test_non_pass_evaluator_verdict_blocks_cli,
        test_pass_with_lowercase_critical_and_missing_identity_blocks,
        test_finding_identity_normalizes_markdown_round_timestamps_and_paths,
        test_unchanged_jsonl_offset_is_diagnosed,
        test_pass_with_nonpass_metric_status_blocks,
        test_large_evaluation_remains_a_leaf_review,
        test_review_trigger_metadata_does_not_grant_spawn_authority,
        test_evaluation_prompt_requires_a_solo_leaf_reviewer,
        test_nonzero_codex_exit_blocks_even_with_parseable_output,
        test_apply_result_rejects_a_pass_round_superseded_by_a_newer_round,
        test_apply_result_blocks_stale_pass_after_evidence_changes,
        test_apply_result_blocks_stale_pass_after_git_state_changes,
        test_apply_result_blocks_stale_pass_after_runner_diagnostics_change,
        test_critical_result_requires_repair_handoff,
        test_noncritical_findings_are_recorded_with_disposition_and_allow_closeout,
        test_repair_round_requires_review_rerun_evidence,
        test_same_critical_blocks_after_two_failed_repairs,
        test_run_review_requires_complete_input_package,
        test_verify_stays_generic,
        test_acceptance_parser_supports_canonical_and_legacy_and_rejects_collisions,
        test_zero_acceptance_criteria_and_structural_only_readiness_block_plan,
        test_disposition_matrix_requires_exact_rows,
        test_preplan_resume_and_manifest_confined_persistence,
        test_redispatch_consumes_new_round_and_exhausts_episode,
        test_retry_requires_dispatched_unusable_round_and_persists_typed_reason,
        test_dispatch_start_has_exclusive_claim_and_invocations_follow_scheduled_actor,
        test_dispatch_claim_is_atomically_published_before_concurrent_reconciliation,
        test_material_identity_change_preserves_episode_budget_and_forces_full_new_round,
        test_preplan_freshness_includes_review_state_and_repository_identity,
        test_preplan_state_and_plan_entry_fail_closed_on_tampering,
        test_manifest_invocation_and_result_provenance_are_bound,
        test_persist_and_apply_reject_non_object_or_malformed_envelopes,
        test_prepare_catches_repository_identity_and_type_errors,
        test_legacy_plan_entry_rehydration_matrix_is_artifact_derived_and_non_migrating,
        test_review_semantics_require_pass_booleans_block_findings_and_stable_ids,
        test_review_obligations_are_exact_and_role_compatible,
        test_human_skip_requires_current_requirement_hash_and_reports_freshness,
        test_requirement_recheck_revokes_ship_with_durable_handoff_and_preserves_budget,
        test_superseded_round_rejects_late_results_and_apply_is_replay_safe,
        test_review_state_kernel_replays_commits_and_confines_ancestor_symlinks,
        test_apply_allows_resolved_major_finding_to_converge,
        test_tampered_episode_identifier_cannot_escape_preplan_root,
        test_separated_evaluation_rejects_untyped_brake_evidence_before_dispatch,
        test_repository_identity_binds_dirty_file_bytes,
        test_command_policy_records_typed_bounded_outcomes,
        test_command_policy_blocks_recursive_preparation_execution,
        test_command_preparation_api_is_typed_and_explicit,
        test_prepare_executes_only_code_owned_applicable_commands_and_persists_input,
        test_pre_episode_baseline_is_bound_and_only_unrelated_nonzero_is_nonblocking,
        test_nonzero_without_fresh_unrelated_viable_baseline_blocks_before_episode,
        test_preparation_blocks_bounded_execution_and_persistence_failures_without_attempt,
        test_dispatch_status_and_ship_freshness_reject_preparation_tampering,
        test_live_manifest_requires_exact_case_evidence_and_expected_dispositions,
        test_evaluation_contract_gate_skill_clarifies_direct_evaluation_and_preserves_historical_boundaries,
    ]
    workers = min(10, max(1, os.cpu_count() or 4))
    with concurrent.futures.ProcessPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_run_single_test, test.__name__): test.__name__ for test in tests}
        for future in concurrent.futures.as_completed(futures):
            future.result()
    print("evaluation contract gate verification passed")


if __name__ == "__main__":
    main()
