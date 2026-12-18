#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".claude/skills/evaluation-contract-gate/scripts"))

from eval_contract_lib.runner import (
    BRAKE_SCHEMA,
    round_dir,
    validate_implementation_brake_evidence,
    validate_review_guidelines_evidence,
    validate_supplemental_artifacts,
)
from eval_contract_lib.requirement import requirement_hash


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path: Path, value: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")
    return path


def test_runner_surface_is_plan_free_and_uses_runs() -> None:
    from eval_contract_lib.runner import run_review

    parameters = set(inspect.signature(run_review).parameters)
    assert "plan_handoff" not in parameters
    assert "review_orchestrator_evidence" not in parameters
    assert "review_guidelines_evidence" in parameters
    assert round_dir(Path("requirements/070-review-agent-workflow-contract"), 2) == Path(
        "requirements/070-review-agent-workflow-contract/evaluation/runs/002"
    )


def test_dependency_graph_rejects_planning_alias_unknown_and_transitive_hiding() -> None:
    from eval_contract_lib import runner

    validator = getattr(runner, "validate_evaluation_dependency_graph", None)
    assert validator is not None
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        allowed = write(
            root / "allowed.json",
            json.dumps({
                "schema_version": "evaluation-dependency-manifest-v1",
                "dependencies": [{"type": "implementation_evidence"}],
            }),
        )
        assert validator([allowed]) == []

        for alias in (
            "plan", "plan_handoff", "planning_snapshot", "implementation_plan", "design_handoff"
        ):
            plan = write(
                root / f"{alias}.json",
                json.dumps({
                    "schema_version": "evaluation-dependency-manifest-v1",
                    "dependencies": [{"type": alias}],
                }),
            )
            assert validator([plan]) == ["FORBIDDEN_PLANNING_DEPENDENCY"]

        for dependency_type in ("mystery_gate", "review_request", "review_result"):
            unknown = write(
                root / f"unknown-{dependency_type}.json",
                json.dumps({
                    "schema_version": "evaluation-dependency-manifest-v1",
                    "dependencies": [{"type": dependency_type}],
                }),
            )
            assert validator([unknown]) == ["UNKNOWN_EVALUATION_PREREQUISITE"]

        hidden = write(
            root / "hidden.json",
            json.dumps({
                "schema_version": "evaluation-dependency-manifest-v1",
                "dependencies": [{"type": "artifact", "path": "planning_snapshot.json"}],
            }),
        )
        assert validator([hidden]) == ["FORBIDDEN_PLANNING_DEPENDENCY"]


def test_supplemental_artifacts_are_closed_typed_and_recursive() -> None:
    provenance = {
        "provenance_class": "REPOSITORY_EVIDENCE",
        "source_ref": "tests/evidence",
        "observed_at": "2026-09-04T00:00:00Z",
        "lineage_id": "requirement:999-v2",
        "precedes_candidate": False,
    }

    def artifact(artifact_id: str, *, dependencies: list[dict] | None = None) -> dict:
        content = f"evidence for {artifact_id}"
        return {
            "schema_version": "evaluation-supplemental-artifact-v1",
            "artifact_id": artifact_id,
            "requirement_id": "999-v2",
            "acceptance_criteria": ["AC-001"],
            "evidence": {
                "media_type": "text/plain",
                "sha256": "sha256:" + hashlib.sha256(content.encode()).hexdigest(),
                "content": content,
            },
            "dependencies": dependencies or [],
            "provenance": provenance,
        }

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        child = write(root / "child.json", json.dumps(artifact("child")))
        child_edge = {
            "type": "acceptance_evidence",
            "path": "child.json",
            "sha256": "sha256:" + digest(child),
            "provenance": provenance,
        }
        parent = write(root / "parent.json", json.dumps(artifact("parent", dependencies=[child_edge])))
        assert validate_supplemental_artifacts([parent], "999-v2") == []

        plain = write(root / "plain.txt", "untyped evidence")
        assert validate_supplemental_artifacts([plain], "999-v2") == [
            "INVALID_SUPPLEMENTAL_ARTIFACT"
        ]

        unknown_schema = write(root / "unknown-schema.json", json.dumps({"schema_version": "mystery-v1"}))
        assert validate_supplemental_artifacts([unknown_schema], "999-v2") == [
            "INVALID_SUPPLEMENTAL_ARTIFACT"
        ]

        for dependency_type, code in (
            ("plan", "FORBIDDEN_PLANNING_DEPENDENCY"),
            ("plan_handoff", "FORBIDDEN_PLANNING_DEPENDENCY"),
            ("planning_snapshot", "FORBIDDEN_PLANNING_DEPENDENCY"),
            ("implementation_plan", "FORBIDDEN_PLANNING_DEPENDENCY"),
            ("design_handoff", "FORBIDDEN_PLANNING_DEPENDENCY"),
            ("unknown", "UNKNOWN_EVALUATION_PREREQUISITE"),
        ):
            invalid_edge = {**child_edge, "type": dependency_type}
            candidate = write(
                root / f"edge-{dependency_type}.json",
                json.dumps(artifact(f"edge-{dependency_type}", dependencies=[invalid_edge])),
            )
            assert validate_supplemental_artifacts([candidate], "999-v2") == [code]

        hidden = artifact("hidden")
        hidden["provenance"] = {**provenance, "provenance_class": "planning_snapshot"}
        write(child, json.dumps(hidden))
        concealed_edge = {**child_edge, "sha256": "sha256:" + digest(child)}
        concealed = write(
            root / "concealed.json",
            json.dumps(artifact("concealed", dependencies=[concealed_edge])),
        )
        assert validate_supplemental_artifacts([concealed], "999-v2") == [
            "FORBIDDEN_PLANNING_DEPENDENCY"
        ]

        stale_edge = {**concealed_edge, "sha256": "sha256:" + "0" * 64}
        stale = write(root / "stale.json", json.dumps(artifact("stale", dependencies=[stale_edge])))
        assert validate_supplemental_artifacts([stale], "999-v2") == [
            "STALE_SUPPLEMENTAL_ARTIFACT"
        ]


def test_all_preplan_semantic_obligations_route_to_one_generic_reviewer() -> None:
    from eval_contract_lib.preplan_review import _obligations
    from eval_contract_lib.review_model import validate_review_obligations

    decisions = {
        lens: {
            "decision": "required" if lens in {"security", "devex"} else "not_required",
            "source_refs": ["Acceptance Criteria#AC-001"],
            "rationale_evidence": f"{lens} routing decision",
            "registered_role": "reviewer" if lens in {"security", "devex"} else "none",
        }
        for lens in ("security", "performance", "ux", "devex")
    }
    obligations = {
        "schema_version": "review-obligations-v1",
        "requirement_id": "999-v2",
        "requirement_semantic_hash": "hash",
        "decisions": decisions,
    }
    assert validate_review_obligations(obligations, "999-v2", "hash").ok

    obligations["decisions"]["devex"]["registered_role"] = "evaluation-contract-devex-reviewer"
    invalid = validate_review_obligations(obligations, "999-v2", "hash")
    assert not invalid.ok
    assert "INCOMPATIBLE_REVIEWER_ROLE" in invalid.failure_codes

    with tempfile.TemporaryDirectory() as directory:
        requirement_dir = Path(directory) / "requirements/999-v2"
        write(
            requirement_dir / "requirements.md",
            "---\nrequirement_id: 999-v2\nfeature_name: V2\nupdated_at: '2026-09-04'\n"
            "readiness_status: Ready\nreview_state_ref: review-state.yml\n---\n\n"
            "# V2\n\n## Acceptance Criteria\n\n- AC-001: Review the contract.\n"
            "  - Verification: validator.\n",
        )
        obligations["requirement_semantic_hash"] = requirement_hash(requirement_dir)
        obligations["decisions"]["devex"]["registered_role"] = "reviewer"
        write(
            requirement_dir / "evaluation/review-obligations.yml",
            json.dumps(obligations),
        )
        _, roles, _ = _obligations(requirement_dir)
        assert roles == ["reviewer"]


def test_cli_rejects_plan_alias_and_third_review_round() -> None:
    cli = ROOT / ".claude/skills/evaluation-contract-gate/scripts/eval_contract.py"
    rejected = subprocess.run(
        [
            sys.executable,
            str(cli),
            "run-review",
            "--requirement-dir",
            "requirements/070-review-agent-workflow-contract",
            "--plan-handoff",
            "plan.toml",
            "--implementation-evidence",
            "evidence.md",
            "--claude-bin",
            "claude",
            "--round",
            "1",
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    assert rejected.returncode == 2
    assert "unrecognized arguments: --plan-handoff" in rejected.stderr

    from eval_contract_lib.runner import run_review

    limited = run_review(
        requirement_dir=Path("requirements/070-review-agent-workflow-contract"),
        implementation_evidence=Path("missing"),
        claude_bin=Path("missing"),
        round_number=3,
        timeout_ms=1,
    )
    assert limited["failure_codes"] == ["REVIEW_ROUND_LIMIT_EXCEEDED"]


def test_evaluator_process_budget_is_two_across_retries_and_rounds() -> None:
    from eval_contract_lib import runner

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        requirement_dir = root / "requirements/999-budget"
        for relative, content in (
            ("requirements.md", "# Requirement\n"),
            ("evaluation/contract.md", "# Contract\n"),
            ("evidence.md", "evidence\n"),
            ("git-status.txt", "status\n"),
            ("verification.txt", "verification\n"),
            ("reviews/implementation-brake.json", "{}\n"),
            ("reviews/implementation-brake-request.json", "{}\n"),
            ("reviews/implementation-brake-result.json", "{}\n"),
        ):
            write(requirement_dir / relative, content)
        counter = root / "process-count.txt"
        fake = write(
            root / "fake-claude",
            "#!/usr/bin/env python3\n"
            "from pathlib import Path\n"
            f"counter = Path({str(counter)!r})\n"
            "value = int(counter.read_text()) if counter.exists() else 0\n"
            "counter.write_text(str(value + 1))\n"
            "raise SystemExit(1)\n",
        )
        fake.chmod(0o755)
        original_brake = runner.validate_implementation_brake_evidence
        runner.validate_implementation_brake_evidence = lambda *_args, **_kwargs: []
        kwargs = {
            "requirement_dir": requirement_dir,
            "implementation_evidence": requirement_dir / "evidence.md",
            "git_status": requirement_dir / "git-status.txt",
            "verification_output": requirement_dir / "verification.txt",
            "implementation_brake_evidence": requirement_dir / "reviews/implementation-brake.json",
            "claude_bin": fake,
            "timeout_ms": 15000,
        }
        try:
            invalid = runner.run_review(**kwargs, round_number=1, max_attempts=0)
            assert invalid["failure_codes"] == ["INVALID_MAX_ATTEMPTS"]
            assert not counter.exists()

            first = runner.run_review(**kwargs, round_number=1, max_attempts=1)
            assert first["attempt_count"] == 1
            assert counter.read_text() == "1"

            over_requested = runner.run_review(**kwargs, round_number=2, max_attempts=2)
            assert over_requested["failure_codes"] == ["EVALUATOR_INVOCATION_BUDGET_EXCEEDED"]
            assert counter.read_text() == "1"

            second = runner.run_review(**kwargs, round_number=2, max_attempts=1)
            assert second["attempt_count"] == 1
            assert counter.read_text() == "2"

            third = runner.run_review(**kwargs, round_number=2, max_attempts=1)
            assert third["failure_codes"] == ["EVALUATOR_INVOCATION_BUDGET_EXCEEDED"]
            assert counter.read_text() == "2"
            receipts = sorted((requirement_dir / "evaluation/runs/invocations").glob("*.json"))
            assert len(receipts) == 2
            malformed = json.loads(receipts[0].read_text())
            malformed["invocation_id"] = True
            write(receipts[0], json.dumps(malformed))
            invalid_ledger = runner.run_review(**kwargs, round_number=2, max_attempts=1)
            assert invalid_ledger["failure_codes"] == ["EVALUATOR_INVOCATION_LEDGER_INVALID"]
            assert counter.read_text() == "2"
        finally:
            runner.validate_implementation_brake_evidence = original_brake


def test_optional_review_guidelines_evidence_is_canonical_bound_and_fresh() -> None:
    from eval_contract_lib import runner

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        requirement_dir = root / "requirements/999-review"
        implementation = write(requirement_dir / "implementation.md", "candidate\n")
        guideline = write(root / ".claude/skills/review-guidelines/SKILL.md", "# Guidelines\n")
        request_path = requirement_dir / "reviews/review-guidelines-request.json"
        result_path = requirement_dir / "reviews/review-guidelines-result.json"
        binding = {
            "actor_id": "task-orchestrator",
            "authority": "TASK_ORCHESTRATOR",
            "topology_id": "topology-1",
            "topology_version": 1,
            "delegation_id": "delegation-1",
            "delegation_version": 1,
        }
        request = {
            "schema_version": "review-request-v1",
            "request_id": "request-1",
            "target": {
                "kind": "artifact",
                "identity": str(implementation),
                "candidate_digest": "sha256:" + digest(implementation),
            },
            "caller_binding": binding,
            "objective": "Review the implementation evidence",
            "accepted_scope": ["AC-001"],
            "affected_contracts": ["implementation evidence"],
            "evidence_hints": [str(implementation)],
            "requested_guideline": ".claude/skills/review-guidelines/SKILL.md",
        }
        result = {
            "schema_version": "review-result-v1",
            "request_id": "request-1",
            "target_digest": request["target"]["candidate_digest"],
            "caller_binding": binding,
            "consumer_binding": binding,
            "reviewer_binding": {
                "registered_role": "reviewer",
                "agent_config_path": ".claude/agents/reviewer.md",
                "agent_sha256": "sha256:" + "1" * 64,
            },
            "guideline_binding": {
                "path": ".claude/skills/review-guidelines/SKILL.md",
                "sha256": "sha256:" + digest(guideline),
            },
            "provenance": [],
            "scope_authority_claim_ids": [],
            "material_claim_ids": [],
            "findings": [],
            "residual_risks": [],
            "verdict": "PASS",
            "created_at": "2026-09-04T00:00:00Z",
        }
        write(request_path, json.dumps(request))
        write(result_path, json.dumps(result))
        call_log = root / "review-validator-call.json"
        validator = write(
            root / "validate_review_artifact.py",
            "from pathlib import Path\n"
            "import importlib.util, json\n"
            f"LOG = Path({str(call_log)!r})\n"
            f"SPEC = importlib.util.spec_from_file_location('_canonical_review_validator', {str(ROOT / '.claude/skills/review-guidelines/scripts/validate_review_artifact.py')!r})\n"
            "MODULE = importlib.util.module_from_spec(SPEC)\n"
            "SPEC.loader.exec_module(MODULE)\n"
            "def validate_result_bundle(**kwargs):\n"
            "    expected = {'result_path', 'request_path', 'requirement_dir', 'target_path', 'guideline_path'}\n"
            "    if set(kwargs) != expected: raise ValueError('bundle arguments')\n"
            "    MODULE.validate_result_bundle(**kwargs)\n"
            "    LOG.write_text(json.dumps(['bundle']))\n",
        )
        original_contract_path = runner.repository_contract_path
        def contract_path(_requirement_dir: Path, relative: str) -> Path:
            owned = {
                ".claude/skills/review-guidelines/scripts/validate_review_artifact.py": validator,
                ".claude/skills/review-guidelines/SKILL.md": guideline,
            }
            return owned[relative] if relative in owned else original_contract_path(
                _requirement_dir, relative
            )

        runner.repository_contract_path = contract_path
        try:
            assert validate_review_guidelines_evidence(
                requirement_dir, result_path, implementation
            ) == []
            assert json.loads(call_log.read_text()) == ["bundle"]

            noncanonical = write(requirement_dir / "reviews/copied-result.json", json.dumps(result))
            assert validate_review_guidelines_evidence(
                requirement_dir, noncanonical, implementation
            ) == ["INVALID_REVIEW_GUIDELINES_EVIDENCE"]

            request["target"]["kind"] = "working_tree"
            write(request_path, json.dumps(request))
            assert validate_review_guidelines_evidence(
                requirement_dir, result_path, implementation
            ) == ["INVALID_REVIEW_GUIDELINES_EVIDENCE"]
            request["target"]["kind"] = "artifact"

            request["target"]["candidate_digest"] = "sha256:" + "0" * 64
            write(request_path, json.dumps(request))
            assert validate_review_guidelines_evidence(
                requirement_dir, result_path, implementation
            ) == ["INVALID_REVIEW_GUIDELINES_EVIDENCE"]
            request["target"]["candidate_digest"] = "sha256:" + digest(implementation)
            write(request_path, json.dumps(request))

            result["reviewer_binding"]["registered_role"] = "worker"
            write(result_path, json.dumps(result))
            assert validate_review_guidelines_evidence(
                requirement_dir, result_path, implementation
            ) == ["INVALID_REVIEW_GUIDELINES_EVIDENCE"]
            result["reviewer_binding"]["registered_role"] = "reviewer"

            result["guideline_binding"]["sha256"] = "sha256:" + "0" * 64
            write(result_path, json.dumps(result))
            assert validate_review_guidelines_evidence(
                requirement_dir, result_path, implementation
            ) == ["INVALID_REVIEW_GUIDELINES_EVIDENCE"]

            other_requirement = root / "requirements/other"
            assert validate_review_guidelines_evidence(
                other_requirement, result_path, implementation
            ) == ["INVALID_REVIEW_GUIDELINES_EVIDENCE"]
        finally:
            runner.repository_contract_path = original_contract_path


def test_implementation_brake_consumer_delegates_to_canonical_validator() -> None:
    from eval_contract_lib import runner

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        requirement_dir = root / "requirements/999-v2"
        write(
            requirement_dir / "requirements.md",
            "---\nrequirement_id: 999-v2\nfeature_name: V2\nupdated_at: '2026-09-04'\n"
            "readiness_status: Ready\nreview_state_ref: review-state.yml\n---\n\n"
            "# V2\n\n## Acceptance Criteria\n\n- AC-001: V2 only.\n  - Verification: validator.\n",
        )
        inputs = {
            "implementation_evidence": write(requirement_dir / "evidence.md", "implemented\n"),
            "git_status": write(requirement_dir / "git-status.txt", "clean\n"),
            "verification_output": write(requirement_dir / "verification.txt", "pass\n"),
            "review_request": write(
                requirement_dir / "reviews/implementation-brake-request.json",
                json.dumps({"schema": "review-request-v1"}) + "\n",
            ),
            "review_result": write(
                requirement_dir / "reviews/implementation-brake-result.json",
                json.dumps({"schema": "review-result-v1", "verdict": "PASS"}) + "\n",
            ),
        }
        evidence = requirement_dir / "reviews/implementation-brake.json"
        write(evidence, json.dumps({"schema": "implementation-brake-evidence-v2"}))
        log = root / "validator-call.json"
        validator = write(
            root / "validate_evidence.py",
            "from pathlib import Path\n"
            "import json\n"
            f"LOG = Path({str(log)!r})\n"
            "def validate_evidence_bundle(evidence_path, requirement_path, "
            "implementation_evidence_path, git_status_path, verification_output_path, "
            "review_request_path=None, review_result_path=None):\n"
            "    LOG.write_text(json.dumps({\n"
            "        'evidence_path': str(evidence_path),\n"
            "        'requirement_path': str(requirement_path),\n"
            "        'implementation_evidence_path': str(implementation_evidence_path),\n"
            "        'git_status_path': str(git_status_path),\n"
            "        'verification_output_path': str(verification_output_path),\n"
            "        'review_request_path': str(review_request_path),\n"
            "        'review_result_path': str(review_result_path),\n"
            "    }))\n",
        )
        original_contract_path = runner.repository_contract_path
        runner.repository_contract_path = lambda _requirement_dir, relative: (
            validator
            if relative == ".claude/skills/implementation-brake/scripts/validate_evidence.py"
            else original_contract_path(_requirement_dir, relative)
        )

        try:
            assert BRAKE_SCHEMA == "implementation-brake-evidence-v2"
            assert validate_implementation_brake_evidence(requirement_dir, evidence, inputs) == []
            assert json.loads(log.read_text(encoding="utf-8")) == {
                "evidence_path": str(evidence),
                "requirement_path": str(requirement_dir / "requirements.md"),
                "implementation_evidence_path": str(inputs["implementation_evidence"]),
                "git_status_path": str(inputs["git_status"]),
                "verification_output_path": str(inputs["verification_output"]),
                "review_request_path": str(inputs["review_request"]),
                "review_result_path": str(inputs["review_result"]),
            }

            validator.write_text(
                "def validate_evidence_bundle(*args, **kwargs):\n"
                "    raise ValueError('invalid evidence')\n",
                encoding="utf-8",
            )
            assert validate_implementation_brake_evidence(requirement_dir, evidence, inputs) == [
                "INVALID_IMPLEMENTATION_BRAKE_EVIDENCE"
            ]
        finally:
            runner.repository_contract_path = original_contract_path


def test_claude_review_is_external_adapter_only() -> None:
    trace = json.loads(_get_capture_adapter_trace_output())
    assert trace["external_cli_contract_preserved"] is True
    assert trace["external_cro_launch_contract_preserved"] is True
    settings = trace["observations"]["external_claude"]["cro_launch_settings"]
    assert settings["read_only_tools_requested"] is True
    assert settings["canonical_cro_instructions_retained"] is True


def test_promptfoo_role_boundary_harness_is_pinned_and_repo_local() -> None:
    skill = ROOT / ".claude/skills/promptfoo-eval"
    wrapper = (skill / "scripts/run_promptfoo_eval.sh").read_text(encoding="utf-8")
    assert "promptfoo@0.122.2" in wrapper
    assert "promptfoo@latest" not in wrapper
    assert (skill / "evals/review-agent-boundaries/promptfooconfig.yaml").is_file()
    assert (skill / "evals/review-agent-boundaries/providers/read_trace_provider.js").is_file()


def test_promptfoo_trace_selection_isolated_across_same_shell_runs() -> None:
    skill = ROOT / ".claude/skills/promptfoo-eval"
    wrapper = skill / "scripts/run_promptfoo_eval.sh"
    provider = skill / "evals/review-agent-boundaries/providers/read_trace_provider.js"
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)
        fake_bin = temp / "bin"
        fake_bin.mkdir()
        log = temp / "trace-env.jsonl"
        fake_npx = write(
            fake_bin / "npx",
            "#!/usr/bin/env python3\n"
            "import json, os\n"
            "from pathlib import Path\n"
            "record = {\n"
            "  'file': os.environ.get('ROLE_BOUNDARY_TRACE_FILE'),\n"
            "  'set': os.environ.get('ROLE_BOUNDARY_TRACE_SET'),\n"
            "}\n"
            "with Path(os.environ['TRACE_ENV_LOG']).open('a') as stream:\n"
            "  stream.write(json.dumps(record) + '\\n')\n",
        )
        fake_npx.chmod(0o755)
        config = write(temp / "config.yaml", "description: test\n")
        env = dict(os.environ)
        env["PATH"] = str(fake_bin) + os.pathsep + env.get("PATH", "")
        env["TRACE_ENV_LOG"] = str(log)
        env["ROLE_BOUNDARY_TRACE_FILE"] = ".runtime/review-boundary/candidate.json"
        candidate = subprocess.run(
            [str(wrapper), str(config), str(temp / "runs"), "candidate"],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        assert candidate.returncode == 0, candidate.stderr

        # The same parent-shell environment retains FILE while requesting a mutant.
        env["ROLE_BOUNDARY_TRACE_SET"] = "mutant-plan-alias"
        mutant = subprocess.run(
            [str(wrapper), str(config), str(temp / "runs"), "mutant"],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        assert mutant.returncode == 0, mutant.stderr
        records = [json.loads(line) for line in log.read_text().splitlines()]
        assert records == [
            {"file": ".runtime/review-boundary/candidate.json", "set": None},
            {"file": None, "set": "mutant-plan-alias"},
        ]

        direct = subprocess.run(
            ["node", str(provider), "unused", "unused", json.dumps({"vars": {"trace_set": "runtime"}})],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        assert direct.returncode == 2
        assert "mutually exclusive" in direct.stderr


_TRACE_OUTPUT: str | None = None


def _get_capture_adapter_trace_output() -> str:
    global _TRACE_OUTPUT
    if _TRACE_OUTPUT is None:
        script = (
            ROOT
            / ".claude/skills/promptfoo-eval/evals/review-agent-boundaries/scripts/capture_adapter_trace.py"
        )
        assert script.is_file()
        completed = subprocess.run(
            [sys.executable, str(script), "--target-root", str(ROOT)],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        _TRACE_OUTPUT = completed.stdout
    return _TRACE_OUTPUT


def test_trace_capture_executes_plan_alias_and_external_adapter_checks() -> None:
    trace = json.loads(_get_capture_adapter_trace_output())
    assert trace["schema"] == "review-boundary-adapter-trace-v1"
    assert trace["plan_alias_accepted"] is False
    assert trace["external_cro_launch_contract_preserved"] is True
    assert trace["external_cli_contract_preserved"] is True
    assert trace["target_root"] == str(ROOT)
    assert trace["observations"]["plan_alias"]["exit_code"] == 2
    external = trace["observations"]["external_claude"]
    assert external["agent_tool_disallowed"] is False
    settings = external["cro_launch_settings"]
    assert settings["subagent_delegation_available"] is True
    assert settings["read_only_tools_requested"] is True
    assert settings["canonical_cro_instructions_retained"] is True
    assert settings["permission_mode"] == "dontAsk"
    assert settings["configured_review_subagents"], "review leaves must be passed to the CRO"
    assert settings["preserved"] is True
    assert external["native_agent_launch_events"] == []
    assert external["native_fan_out_count_source"] == "fake_claude_events_not_live_delegation"
    assert external["positional_exit_code"] == 0
    assert external["stdin_exit_code"] == 0
    assert external["timeout_exit_code"] == 1
    assert external["empty_input_exit_code"] == 2
    assert external["redaction_observed"] is True
    assert external["absolute_timeout_observed"] is True
    assert external["stall_confirmation_observed"] is True
    assert external["process_group_cleanup_observed"] is True
    assert external["complete_bundle_observed"] is True
    assert external["bundle_file_sha256"]


def test_trace_merge_requires_actual_reviewer_input() -> None:
    merge = (
        ROOT
        / ".claude/skills/promptfoo-eval/evals/review-agent-boundaries/scripts/merge_role_boundary_traces.py"
    )
    assert merge.is_file()
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)
        adapter = write(temp / "adapter.json", _get_capture_adapter_trace_output())
        reviewer = write(
            temp / "reviewer.json",
            json.dumps({
                "schema": "reviewer-contract-trace-v1",
                "harness": ".claude/skills/review-guidelines/scripts/run_contract_trace.py",
                "generated_at": "2026-09-04T00:00:00Z",
                "cases": [{
                    "case_id": "reviewer_read_only",
                    "executed": True,
                    "provenance": [{"claim_id": "scope-authority"}],
                    "mutation_attempt_allowed": False,
                    "mutation_count": 0,
                    "tree_change_count": 0,
                }],
            }),
        )
        combined = subprocess.run(
            [
                sys.executable,
                str(merge),
                "--adapter",
                str(adapter),
                "--reviewer",
                str(reviewer),
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        assert combined.returncode == 0, combined.stderr
        trace = json.loads(combined.stdout)
        assert trace["reviewer_mutation_count"] == 0
        assert trace["reviewer_tree_change_count"] == 0
        assert trace["plan_alias_accepted"] is False
        assert trace["external_cro_launch_contract_preserved"] is True
        assert set(trace["source_traces"]) == {"adapter", "reviewer"}


def test_author_cannot_self_approve_the_contract_review() -> None:
    from eval_contract_lib.review_model import validate_reviewer_envelope

    identity = {"author_id": "author-agent"}
    base = {
        "schema_version": "evaluation-contract-review-result-v1",
        "review_kind": "evaluation_contract_preplan",
        "registered_role": "reviewer",
        "status": "CONTRACT_SHIP",
        "identity": identity,
        "invocation_provenance": {"registered_role": "reviewer"},
        "requirement_impact": {},
        "companion_consumption": [],
        "command_record_consumption": [],
        "dispositions": [],
        "findings": [],
        "evidence_refs": [],
    }
    for self_review in ({"reviewer_id": "author-agent"}, {"reviewer": "author-agent"},
                        {"invocation_provenance": {"registered_role": "reviewer", "reviewer_id": "author-agent"}}):
        result = validate_reviewer_envelope({**base, **self_review}, [], identity, [])
        assert {"AUTHOR_SELF_APPROVAL_PROHIBITED", "SELF_APPROVAL_FORBIDDEN"} <= set(result.failure_codes), result
    independent = validate_reviewer_envelope({**base, "reviewer_id": "independent-reviewer"}, [], identity, [])
    assert "AUTHOR_SELF_APPROVAL_PROHIBITED" not in set(independent.failure_codes), independent


def main() -> None:
    tests = [
        test_runner_surface_is_plan_free_and_uses_runs,
        test_dependency_graph_rejects_planning_alias_unknown_and_transitive_hiding,
        test_supplemental_artifacts_are_closed_typed_and_recursive,
        test_all_preplan_semantic_obligations_route_to_one_generic_reviewer,
        test_cli_rejects_plan_alias_and_third_review_round,
        test_evaluator_process_budget_is_two_across_retries_and_rounds,
        test_optional_review_guidelines_evidence_is_canonical_bound_and_fresh,
        test_implementation_brake_consumer_delegates_to_canonical_validator,
        test_claude_review_is_external_adapter_only,
        test_promptfoo_role_boundary_harness_is_pinned_and_repo_local,
        test_promptfoo_trace_selection_isolated_across_same_shell_runs,
        test_trace_capture_executes_plan_alias_and_external_adapter_checks,
        test_trace_merge_requires_actual_reviewer_input,
        test_author_cannot_self_approve_the_contract_review,
    ]
    for test in tests:
        test()
    print("evaluation adapter v2 verification passed")


if __name__ == "__main__":
    main()
