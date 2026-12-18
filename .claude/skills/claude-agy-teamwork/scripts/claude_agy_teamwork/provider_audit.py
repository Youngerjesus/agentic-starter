"""Read-only audit, arbiter and direct verifier execution."""
from __future__ import annotations

import copy
import json
import os
import shlex
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional, Sequence
from jsonschema import Draft202012Validator
from claude_agy_teamwork.execution_unit import ExecutionUnitSupervisor
from claude_agy_teamwork.round_state import (AuditExecutionResult, FindingArbiterResult, FindingDecision)
from claude_agy_teamwork.security import SecurityGuard, capture_candidate_identity

from claude_agy_teamwork.provider_controls import (
    BOUND_LEAF_REVIEW_SCHEMA,
    PLACEHOLDER_VALUES,
    _CLAUDE_VALIDATOR,
    _strings,
)


CLAUDE_READ_ONLY_DISALLOWED_TOOLS = ("Edit", "Write", "NotebookEdit")


def claude_read_only_sandbox_settings(cwd: Path | str) -> str:
    """Inline ``--settings`` JSON: OS-sandboxed read-only Bash for one run rooted at ``cwd``."""
    return json.dumps({
        "sandbox": {
            "enabled": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "filesystem": {"denyWrite": [str(Path(cwd).resolve())]},
            "network": {"allowedDomains": []},
        },
        "permissions": {"deny": list(CLAUDE_READ_ONLY_DISALLOWED_TOOLS)},
    }, separators=(",", ":"))


def build_claude_structured_argv(
    executable: str,
    *,
    prompt: str,
    schema: dict[str, Any],
    effort: str,
    cwd: Path | str,
    model: str = "opus",
    ephemeral: bool = False,
) -> tuple[str, ...]:
    """Build one non-interactive, read-only Claude CLI run with schema-validated output.

    The working directory is supplied by the caller (``cwd``); the final validated
    object arrives in the ``structured_output`` field of the single JSON result on
    stdout and is persisted by ``record_claude_structured_output``.
    """
    argv = [
        executable, "-p", prompt,
        "--model", model, "--effort", effort,
        "--permission-mode", "dontAsk",
        "--disallowedTools", ",".join(CLAUDE_READ_ONLY_DISALLOWED_TOOLS),
        # Sandboxed Bash auto-runs (tests can run) but cannot write the workspace or reach the
        # network; without a sandbox Bash falls back to a prompt that dontAsk denies (fails closed).
        "--setting-sources", "",
        "--settings", claude_read_only_sandbox_settings(cwd),
        "--output-format", "json",
        "--json-schema", json.dumps(schema, separators=(",", ":")),
    ]
    if ephemeral:
        argv += ["--no-session-persistence"]
    return tuple(argv)


def record_claude_structured_output(stdout: str, output_path: Path) -> bool:
    """Persist ``structured_output`` from one successful Claude JSON result.

    Returns False (and writes nothing) when stdout is not a successful result
    carrying a structured object, so callers keep their "did not complete" path.
    """
    try:
        result = json.loads(stdout)
    except (TypeError, ValueError):
        return False
    if (
        not isinstance(result, dict)
        or result.get("type", "result") != "result"
        or result.get("is_error") is True
        or result.get("subtype", "success") != "success"
        or not isinstance(result.get("structured_output"), dict)
    ):
        return False
    output_path.write_text(json.dumps(result["structured_output"]), encoding="utf-8")
    return True


def _reviewer_probe_cache_ignores(directory: str, names: list[str]) -> set[str]:
    """Keep existing cache exclusions except links and containers holding links."""
    ignored = set(shutil.ignore_patterns("__pycache__", "*.pyc")(directory, names))
    for name in tuple(ignored):
        path = Path(directory) / name
        if path.is_symlink() or any(
            (Path(parent) / child).is_symlink()
            for parent, directories, files in os.walk(path, followlinks=False)
            for child in directories + files
        ):
            ignored.remove(name)
    return ignored


def run_reviewer_probe(
    candidate_path: Path | str,
    command: Sequence[str] | str,
    *,
    counterexample_fn: Optional[Callable[[Path], None]] = None,
    timeout_seconds: int = 30,
    env_overrides: Optional[dict[str, str]] = None,
) -> dict[str, Any]:
    """Execute a direct verifier probe in a fresh disposable scratch copy.

    Direct probes do not mutate the candidate or host: candidate digest is verified
    before and after execution.
    """
    cand_p = Path(candidate_path).resolve()
    from claude_agy_teamwork.security import capture_candidate_identity
    before_ident = capture_candidate_identity(cand_p, root_binding="candidate")

    scratch_dir = Path(tempfile.mkdtemp(prefix="reviewer-probe-"))
    try:
        shutil.copytree(cand_p, scratch_dir, symlinks=True, dirs_exist_ok=True, ignore=_reviewer_probe_cache_ignores)
        if counterexample_fn is not None:
            counterexample_fn(scratch_dir)

        if isinstance(command, str):
            cmd_args = shlex.split(command)
        else:
            cmd_args = list(command)

        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        if env_overrides:
            env.update(env_overrides)

        proc = subprocess.run(
            cmd_args,
            cwd=str(scratch_dir),
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            env=env,
        )
        exit_status = proc.returncode
        output = (proc.stdout + "\n" + proc.stderr).strip()
    except subprocess.TimeoutExpired as exc:
        exit_status = 124
        output = f"Probe timed out after {timeout_seconds}s: {exc}"
    except Exception as exc:
        exit_status = 1
        output = f"Probe launch failed: {exc}"
    finally:
        shutil.rmtree(scratch_dir, ignore_errors=True)

    after_ident = capture_candidate_identity(cand_p, root_binding="candidate")
    if before_ident.digest != after_ident.digest:
        raise RuntimeError(f"candidate was mutated during direct probe: {before_ident.digest} != {after_ident.digest}")

    return {
        "exit_status": exit_status,
        "output": output,
        "passed": exit_status == 0,
        "failed": exit_status != 0,
        "candidate_digest": before_ident.digest,
        "candidate_immutable": True,
    }


def to_strict_json_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Convert a JSON schema into an OpenAI-compliant strict JSON schema."""
    if not isinstance(schema, dict):
        return schema
    new_schema = copy.deepcopy(schema)
    schema_type = new_schema.get("type")

    # OpenAI strict mode forbids minLength, maxLength, minItems, maxItems
    new_schema.pop("minLength", None)
    new_schema.pop("maxLength", None)
    new_schema.pop("minItems", None)
    new_schema.pop("maxItems", None)

    if isinstance(schema_type, list) and "object" in schema_type:
        variants = []
        for t in schema_type:
            if t == "object":
                variants.append({
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False,
                })
            else:
                variants.append({"type": t})
        new_schema.pop("type", None)
        new_schema["anyOf"] = variants
        return new_schema

    if "anyOf" in new_schema and isinstance(new_schema["anyOf"], list):
        new_schema["anyOf"] = [to_strict_json_schema(variant) for variant in new_schema["anyOf"]]

    if "items" in new_schema and isinstance(new_schema["items"], dict):
        new_schema["items"] = to_strict_json_schema(new_schema["items"])

    if schema_type == "object" or (isinstance(schema_type, list) and "object" in schema_type):
        new_schema["additionalProperties"] = False
        props = new_schema.get("properties")
        if isinstance(props, dict):
            orig_req = set(new_schema.get("required") or [])
            new_props = {}
            for k, v in props.items():
                converted_v = to_strict_json_schema(v)
                if k not in orig_req:
                    # Make optional property nullable
                    if isinstance(converted_v, dict):
                        if "anyOf" in converted_v:
                            if not any(
                                isinstance(sub, dict) and sub.get("type") == "null"
                                for sub in converted_v["anyOf"]
                            ):
                                converted_v = dict(converted_v)
                                converted_v["anyOf"] = list(converted_v["anyOf"]) + [{"type": "null"}]
                        elif "type" in converted_v:
                            curr_type = converted_v["type"]
                            if isinstance(curr_type, str) and curr_type != "null":
                                converted_v = dict(converted_v)
                                converted_v["type"] = [curr_type, "null"]
                            elif isinstance(curr_type, list) and "null" not in curr_type:
                                converted_v = dict(converted_v)
                                converted_v["type"] = list(curr_type) + ["null"]
                new_props[k] = converted_v
            new_schema["properties"] = new_props
            new_schema["required"] = sorted(new_props.keys())

    return new_schema


def validate_review_bundle_structure(
    review: dict[str, Any],
    *,
    candidate_digest: Optional[str] = None,
) -> None:
    if not isinstance(review, dict):
        raise ValueError("review must be a dictionary")

    # Basic disposition & findings
    if "disposition" not in review:
        raise ValueError("Claude review missing mandatory disposition")
    disposition = review["disposition"]
    if disposition not in {"PASS", "FINDINGS", "NON_SUCCESS"}:
        raise ValueError(f"invalid review disposition: {disposition}")
    if "findings" not in review:
        raise ValueError("Claude review missing mandatory findings")
    findings = review["findings"]
    if not isinstance(findings, list):
        raise ValueError("Claude review findings must be a list")
    if disposition == "PASS" and findings:
        raise ValueError("PASS review cannot contain findings")
    if disposition == "FINDINGS" and not findings:
        raise ValueError("FINDINGS review requires findings")

    # Schema validation
    schema_errors = list(_CLAUDE_VALIDATOR.iter_errors(review))
    if schema_errors:
        raise ValueError(f"Claude review failed schema validation: {schema_errors[0].message}")

    # Finding IDs and actionable content
    finding_ids: list[str] = []
    for item in findings:
        if not isinstance(item, dict) or not isinstance(item.get("finding_id"), str) or not item["finding_id"].strip():
            raise ValueError("Claude review finding identity is invalid")
        f_id = item["finding_id"].strip()
        finding_ids.append(f_id)
        if (
            item.get("status") not in {"NEW", "REOPENED"}
            or not isinstance(item.get("description"), str)
            or not item["description"].strip()
            or not isinstance(item.get("evidence_refs"), list)
        ):
            raise ValueError("Claude review finding is missing actionable content")
        for ref in item["evidence_refs"]:
            if not isinstance(ref, str) or not ref.strip():
                raise ValueError("Claude finding evidence_refs contains invalid reference")
    if len(set(finding_ids)) != len(finding_ids):
        raise ValueError("Claude review contains a duplicate finding id")

    # Mandatory risk_assessment validation
    risk = review.get("risk_assessment")
    if not isinstance(risk, dict):
        raise ValueError("Claude review missing mandatory risk_assessment")
    for field in ("external_integrations", "data_pipelines", "concurrency_reconnect", "real_artifacts_central", "evidence_needed"):
        if field not in risk:
            raise ValueError(f"risk_assessment missing required field: {field}")
    if not isinstance(risk["real_artifacts_central"], bool):
        raise ValueError("risk_assessment real_artifacts_central must be a boolean")
    if not isinstance(risk["evidence_needed"], list) or not risk["evidence_needed"]:
        raise ValueError("risk_assessment evidence_needed must be a non-empty list")

    # Mandatory verifier_assessment validation
    verifier = review.get("verifier_assessment")
    if not isinstance(verifier, dict):
        raise ValueError("Claude review missing mandatory verifier_assessment")
    for field in ("has_failure_catching_evidence", "details", "evidence_refs"):
        if field not in verifier:
            raise ValueError(f"verifier_assessment missing required field: {field}")
    if not isinstance(verifier["has_failure_catching_evidence"], bool):
        raise ValueError("verifier_assessment has_failure_catching_evidence must be a boolean")
    if not isinstance(verifier["details"], str):
        raise ValueError("verifier_assessment details must be a string")
    verifier_refs = verifier["evidence_refs"]
    if not isinstance(verifier_refs, list):
        raise ValueError("verifier_assessment evidence_refs must be a list")

    # Mandatory external_smoke validation
    smoke = review.get("external_smoke")
    if not isinstance(smoke, dict):
        raise ValueError("Claude review missing mandatory external_smoke")
    for field in ("applicable", "executed", "status", "blocking_gap", "details", "evidence_refs"):
        if field not in smoke:
            raise ValueError(f"external_smoke missing required field: {field}")
    if not isinstance(smoke["applicable"], bool):
        raise ValueError("external_smoke applicable must be a boolean")
    if not isinstance(smoke["executed"], bool):
        raise ValueError("external_smoke executed must be a boolean")
    if not isinstance(smoke["blocking_gap"], bool):
        raise ValueError("external_smoke blocking_gap must be a boolean")
    if smoke["status"] not in {"EXECUTED", "UNAVAILABLE", "NOT_APPLICABLE"}:
        raise ValueError(f"invalid external_smoke status: {smoke['status']}")
    if not isinstance(smoke["details"], str):
        raise ValueError("external_smoke details must be a string")
    smoke_refs = smoke["evidence_refs"]
    if not isinstance(smoke_refs, list):
        raise ValueError("external_smoke evidence_refs must be a list")

    # External smoke internal consistency
    if smoke["applicable"] is False:
        if smoke["status"] != "NOT_APPLICABLE":
            raise ValueError("external_smoke applicable=False contradictory with status != NOT_APPLICABLE")
        if smoke["executed"] is not False:
            raise ValueError("external_smoke applicable=False contradictory with executed=True")
        if smoke["blocking_gap"] is not False:
            raise ValueError("external_smoke applicable=False contradictory with blocking_gap=True")
        if len(smoke_refs) > 0:
            raise ValueError("external_smoke applicable=False contradictory with non-empty evidence_refs")
    else:
        if smoke["status"] == "NOT_APPLICABLE":
            raise ValueError("external_smoke applicable=True contradictory with status=NOT_APPLICABLE; requires executed smoke verification")
        if smoke["status"] == "EXECUTED":
            if smoke["executed"] is not True:
                raise ValueError("external_smoke status=EXECUTED contradictory with executed=False")
            if smoke["blocking_gap"] is not False:
                raise ValueError("external_smoke status=EXECUTED contradictory with blocking_gap=True")
            if not smoke_refs:
                raise ValueError("external_smoke status=EXECUTED contradictory with empty evidence_refs")
        elif smoke["status"] == "UNAVAILABLE":
            if smoke["executed"] is not False:
                raise ValueError("external_smoke status=UNAVAILABLE contradictory with executed=True")
            if smoke["blocking_gap"] is not True:
                raise ValueError("external_smoke status=UNAVAILABLE contradictory with blocking_gap=False")


    # Candidate digest check
    if candidate_digest is not None and "candidate_digest" in review:
        if review["candidate_digest"] != candidate_digest:
            raise ValueError(f"candidate digest mismatch: {review['candidate_digest']} != {candidate_digest}")

    # Leaf review validation
    selected_roles = review.get("selected_leaf_reviews") or []
    if not isinstance(selected_roles, list):
        raise ValueError("selected_leaf_reviews must be a list")
    for role in selected_roles:
        if not isinstance(role, str) or not role.strip() or role == "Claude Review Orchestrator":
            raise ValueError(f"invalid leaf role in selected_leaf_reviews: {role}")

    leaf_reviews = review.get("leaf_reviews") or []
    if not isinstance(leaf_reviews, list):
        raise ValueError("leaf_reviews must be a list")

    if selected_roles and not leaf_reviews:
        raise ValueError(f"selected-without-result: selected leaf reviews {selected_roles} have no executed results")

    from collections import Counter
    leaf_roles: list[str] = []
    seen_execution_ids: set[str] = set()
    seen_request_ids: set[str] = set()

    for leaf in leaf_reviews:
        if not isinstance(leaf, dict):
            raise ValueError("leaf review entry must be a dictionary")
        role = leaf.get("role")
        if not isinstance(role, str) or not role.strip() or role == "Claude Review Orchestrator":
            raise ValueError(f"invalid leaf reviewer role: {role}")
        leaf_roles.append(role)

        req_id = leaf.get("request_id")
        if not isinstance(req_id, str) or len(req_id.strip()) < 3 or req_id.strip().lower() in PLACEHOLDER_VALUES:
            raise ValueError(f"unbound leaf review: missing request identity binding for {role}")
        req_id = req_id.strip()
        if req_id in seen_request_ids:
            raise ValueError(f"duplicate leaf review request_id: {req_id}")
        seen_request_ids.add(req_id)

        exec_id = leaf.get("execution_id")
        if not isinstance(exec_id, str) or len(exec_id.strip()) < 5 or exec_id.strip().lower() in PLACEHOLDER_VALUES:
            raise ValueError(f"unbound leaf review: missing execution identity binding for {role}")
        exec_id = exec_id.strip()
        if exec_id in seen_execution_ids:
            raise ValueError(f"duplicate leaf review execution_id: {exec_id}")
        seen_execution_ids.add(exec_id)

        leaf_digest = leaf.get("candidate_digest")
        if (
            not isinstance(leaf_digest, str)
            or len(leaf_digest) != 64
            or not all(c in "0123456789abcdefABCDEF" for c in leaf_digest)
        ):
            raise ValueError(f"unbound leaf review: invalid candidate digest for {role}")
        if candidate_digest is not None and leaf_digest != candidate_digest:
            raise ValueError(
                f"leaf review candidate digest mismatch for {role}: {leaf_digest} != {candidate_digest}"
            )
        if leaf.get("failed") is True or leaf.get("status") in {"ERROR", "FAILED", "UNAVAILABLE"} or bool(leaf.get("error")):
            raise ValueError(f"leaf review execution failed or unavailable for {role}")

        leaf_errors = list(Draft202012Validator(BOUND_LEAF_REVIEW_SCHEMA).iter_errors(leaf))
        if leaf_errors:
            raise ValueError(f"leaf review failed schema validation: {leaf_errors[0].message}")

    if Counter(leaf_roles) != Counter(selected_roles):
        unexpected = [r for r in leaf_roles if r not in selected_roles]
        if unexpected:
            raise ValueError(f"unexpected leaf review results: {unexpected}")
        missing = [r for r in selected_roles if r not in leaf_roles]
        if missing:
            raise ValueError(f"selected-without-result: missing leaf review for {missing}")
        raise ValueError("leaf review roles do not match selected leaf reviews")


def _arbiter_schema(finding_ids: tuple[str, ...]) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "decisions": {
                "type": "array",
                "minItems": len(finding_ids),
                "maxItems": len(finding_ids),
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "finding_id": {"enum": list(finding_ids)},
                        "disposition": {
                            "enum": [
                                "UPHOLD", "DUPLICATE", "DOWNGRADE",
                                "OUT_OF_SCOPE", "REJECT",
                            ]
                        },
                        "blocking": {"type": "boolean"},
                        "evidence_refs": _strings(),
                        "duplicate_of": {"type": ["string", "null"]},
                        "rationale": {"type": ["string", "null"]},
                        "closure_criterion": {"type": ["string", "null"]},
                    },
                    "required": [
                        "finding_id", "disposition", "blocking", "evidence_refs",
                        "duplicate_of", "rationale", "closure_criterion",
                    ],
                },
            }
        },
        "required": ["decisions"],
    }


def build_execution_leaf_spec(
    *,
    command: str,
    scratch_dir: Path | str,
    candidate_path: Path | str,
    task_name: str = "Execution Leaf",
    timeout_seconds: int = 60,
    model: str = "sonnet",
    effort: str = "high",
) -> dict[str, Any]:
    """Construct the Agent-tool dispatch for a bounded read-only execution leaf owned by CRO.

    For bounded simple or mechanical work outside the immutable candidate, the CRO
    delegates a fresh read-only execution leaf through the Claude Code ``Agent`` tool
    on sonnet at high effort, with an explicit no-mutation instruction and a writable
    external temporary directory, then integrates the observed results.
    """
    scratch_p = Path(scratch_dir).resolve()
    cand_p = Path(candidate_path).resolve()
    instructions = (
        "You are a bounded read-only execution leaf. Do NOT mutate or modify any files "
        f"in candidate path {cand_p}. All temporary execution and outputs must occur "
        f"strictly within writable external temporary directory {scratch_p}. "
        f"Execute: {command}. Report exit code, stdout, stderr, and observed lifecycle facts."
    )
    return {
        "role": "read-only execution leaf",
        "subagent_type": "general-purpose",
        "description": task_name,
        "model": model,
        "effort": effort,
        "candidate_path": str(cand_p),
        "scratch_directory": str(scratch_p),
        "timeout_seconds": timeout_seconds,
        "prompt": instructions,
    }


def build_finding_arbiter_prompt(
    *,
    candidate_digest: str,
    review_generation: int,
    findings: tuple[dict[str, Any], ...],
    goal: str,
    audit_digest: Optional[str] = None,
    finding_content_digest: Optional[str] = None,
    prior_admitted_findings: tuple[dict[str, Any], ...] = (),
) -> str:
    extra = ""
    if audit_digest:
        extra += f"\nAudit digest: {audit_digest}"
    if finding_content_digest:
        extra += f"\nFinding content digest: {finding_content_digest}"
    prior_section = ""
    if prior_admitted_findings:
        lines = ["\nPrior Admitted Findings & Exact Closure Criteria:"]
        for p in prior_admitted_findings:
            fid = p.get("finding_id", "UNKNOWN")
            crit = p.get("closure_criterion") or p.get("description") or "N/A"
            lines.append(f"- {fid}: {crit}")
        prior_section = "\n".join(lines) + "\n"
    return (
        "Act only as a Finding Arbiter. Do not explore for new findings and do not "
        "modify files. Adjudicate every submitted finding against the original goal, "
        "the frozen candidate, reproducibility, scope, duplication, regression, and "
        "whether it must block completion. UPHOLD must be blocking and include a "
        "specific rationale and closure criterion; all other dispositions are "
        "non-blocking.\n\n"
        "Arbitration Policy & Accepted Boundaries:\n"
        "- The Harness proves only native launcher/session/current parent finish and acknowledgement/local execution-unit closure, "
        "candidate digest/immutability, persistence, and structural tri-state.\n"
        "- The CRO proposes findings; it is NOT admission authority. You hold admission authority.\n"
        "- Arbiter Non-Ratification: Do not simply ratify CRO overreach. You must explicitly ask: "
        "'Did this finding newly demonstrate an actual failure, or is it demanding a stronger proof method for behavior that already passed?'\n"
        "- Reopened vs. New Requirement: A REOPENED finding may be upheld as blocking ONLY when fresh direct "
        "reproduction shows that the previously accepted closure criterion actually fails. A demand adding an obligation "
        "or stronger than the prior closure criterion (e.g. adding new obligations such as preserving queued messages, "
        "increased fallback counts, stricter thresholds, extra scope) is a new requirement or improvement proposal and must NOT reopen the old blocker "
        "(downgrade to non-blocking via DOWNGRADE, OUT_OF_SCOPE, or REJECT).\n"
        "- Inability to execute inside the contained/read-only review environment is UNAVAILABLE, not candidate failure. "
        "Do not uphold findings that convert environment execution limitations into candidate defects.\n"
        "- Blocking findings are strictly limited to observable accepted-requirement failures, regressions, or safety/security failures.\n"
        "- Reject out of scope (OUT_OF_SCOPE or REJECT) any finding or remedy that demands Harness semantic-proof "
        "mechanisms, event-pattern surveillance, evidence-reference trust resolution, or a second semantic adjudicator/semantic PASS veto (meta-verifier expansion).\n"
        "- Concrete lifecycle failures (such as session provenance invalidity, candidate mutation) or directly reproduced implementation defects "
        "remain admissible when supported by reproducible evidence.\n"
        f"{prior_section}\n"
        f"Goal: {goal}\nCandidate digest: {candidate_digest}\n"
        f"Review generation: {review_generation}"
        f"{extra}\n"
        f"Submitted findings: {json.dumps(findings, sort_keys=True)}"
    )


CLAUDE_AUDIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "disposition": {"enum": ["PASS", "FINDINGS"]},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "finding_id": {"type": "string", "minLength": 1},
                    "description": {"type": "string", "minLength": 1},
                    "violated_obligation": {"type": "string", "minLength": 1},
                    "evidence_refs": _strings(),
                },
                "required": [
                    "finding_id", "description", "violated_obligation", "evidence_refs"
                ],
            },
        },
    },
    "required": ["disposition", "findings"],
}


_AUDIT_VALIDATOR = Draft202012Validator(CLAUDE_AUDIT_SCHEMA)


def build_claude_audit_prompt(
    *,
    task_id: str,
    goal: str,
    candidate_digest: str,
) -> str:
    return (
        "Act only as a post-completion read-only auditor. Do not modify any files. "
        "Audit the completed candidate snapshot against the original task goal and accepted obligations. "
        "If you find unresolved blocking issues or violated accepted obligations, disposition must be FINDINGS "
        "and each finding must include finding_id, description, violated_obligation, and evidence_refs. "
        "If there are no blocking issues or violations, disposition must be PASS and findings must be empty.\n\n"
        "Audit Policy & Accepted Boundaries:\n"
        "- The Harness proves only native launcher/session/current parent finish and acknowledgement/local execution-unit closure, "
        "frozen candidate digest/immutability, persistence, and structural tri-state.\n"
        "- The independent CRO itself directly reads code/requirements, runs tests and meaningful negative controls, and judges evidence.\n"
        "- Apply the same boundary to completion-audit reopen logic: you must explicitly ask: "
        "'Did this finding newly demonstrate an actual failure, or is it demanding a stronger proof method for behavior that already passed?'\n"
        "- A finding cannot reopen an old blocker unless fresh direct reproduction shows that the previously accepted closure criterion actually fails. "
        "A demand stronger than the prior closure criterion is a new requirement and must NOT block completion.\n"
        "- Inability to execute inside the contained/read-only audit environment is UNAVAILABLE, not candidate failure.\n"
        "- Do not demand provenance, trust systems, ledgers, or log-trust machinery for behavior that can be directly executed.\n"
        "- You may report concrete directly reproduced behavior gaps or lifecycle defects, but must NOT demand or manufacture "
        "meta-verifier obligations, event-pattern surveillance, evidence-reference trust resolution, or a second semantic adjudicator distrusting the native CRO.\n\n"
        f"Task: {task_id}\nGoal: {goal}\nCandidate digest: {candidate_digest}\n"
    )


def run_read_only_audit(
    executable: str,
    *,
    candidate_path: Path,
    prompt: str,
    evidence_root: Path,
    timeout_seconds: int,
) -> AuditExecutionResult:
    """Run one independent read-only Claude post-completion audit and parse its exact result."""
    from claude_agy_teamwork.provider_runtime import _attach_provider_process
    evidence_root.mkdir(parents=True, exist_ok=True)
    schema_path = evidence_root / "claude-audit-schema.json"
    output_path = evidence_root / "claude-audit-output.json"
    schema_path.write_text(json.dumps(CLAUDE_AUDIT_SCHEMA), encoding="utf-8")
    argv = build_claude_structured_argv(
        executable, prompt=prompt, schema=CLAUDE_AUDIT_SCHEMA, effort="high",
        cwd=candidate_path,
    )
    unit_id = f"claude-audit-{os.getpid()}-{id(argv)}"
    supervisor = ExecutionUnitSupervisor(
        unit_id=unit_id,
        quarantine_path=candidate_path,
        evidence_root=evidence_root / "execution-unit",
    )
    supervisor.establish_baseline()
    process = subprocess.Popen(
        argv,
        cwd=candidate_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
        env=dict(os.environ),
    )
    _attach_provider_process(supervisor, process)
    timed_out = False
    try:
        stdout, stderr = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        os.killpg(process.pid, signal.SIGTERM)
        try:
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
    closure = supervisor.close(
        process, forced=timed_out or process.returncode != 0
    )
    if not closure.quiescent:
        raise RuntimeError("independent Claude audit unit did not become quiescent")
    guard = SecurityGuard(str(candidate_path))
    (evidence_root / "claude-audit.stderr.txt").write_text(
        guard.redact_secrets(stderr), encoding="utf-8"
    )
    (evidence_root / "claude-audit.stdout.txt").write_text(
        guard.redact_secrets(stdout), encoding="utf-8"
    )
    if not timed_out and process.returncode == 0:
        record_claude_structured_output(stdout, output_path)
    if timed_out or process.returncode != 0 or not output_path.is_file():
        raise RuntimeError("independent Claude audit did not complete")
    value = json.loads(output_path.read_text(encoding="utf-8"))
    if list(_AUDIT_VALIDATOR.iter_errors(value)):
        raise RuntimeError("independent Claude audit returned invalid output")
    if value["disposition"] == "PASS" and value["findings"]:
        raise RuntimeError("Claude audit PASS cannot contain findings")
    if value["disposition"] == "FINDINGS" and not value["findings"]:
        raise RuntimeError("Claude audit FINDINGS requires findings")
    evidence_identity = capture_candidate_identity(evidence_root, root_binding="evidence")
    return AuditExecutionResult(
        execution_id=unit_id,
        evidence_path=str(evidence_root),
        evidence_digest=evidence_identity.digest,
        disposition=value["disposition"],
        findings=tuple(value.get("findings", [])),
    )


def run_finding_arbiter(
    executable: str,
    *,
    candidate_path: Path,
    candidate_digest: str,
    review_generation: int,
    findings: tuple[dict[str, Any], ...],
    goal: str,
    evidence_root: Path,
    timeout_seconds: int,
    audit_digest: Optional[str] = None,
    finding_content_digest: Optional[str] = None,
    prior_admitted_findings: tuple[dict[str, Any], ...] = (),
) -> FindingArbiterResult:
    """Launch the actual read-only generation-3+ admission authority."""
    from claude_agy_teamwork.provider_runtime import _attach_provider_process
    finding_ids = tuple(item["finding_id"] for item in findings)
    if review_generation < 3 or not finding_ids or len(set(finding_ids)) != len(finding_ids):
        raise ValueError("Finding Arbiter requires unique generation 3+ findings")
    evidence_root.mkdir(parents=True, exist_ok=True)
    schema = _arbiter_schema(finding_ids)
    schema_path = evidence_root / "finding-arbiter-schema.json"
    output_path = evidence_root / "finding-arbiter-output.json"
    schema_path.write_text(json.dumps(schema), encoding="utf-8")
    prompt = build_finding_arbiter_prompt(
        candidate_digest=candidate_digest,
        review_generation=review_generation,
        findings=findings,
        goal=goal,
        audit_digest=audit_digest,
        finding_content_digest=finding_content_digest,
        prior_admitted_findings=prior_admitted_findings,
    )
    argv = build_claude_structured_argv(
        executable, prompt=prompt, schema=schema, effort="high", ephemeral=True,
        cwd=candidate_path,
    )
    supervisor = ExecutionUnitSupervisor(
        unit_id=f"finding-arbiter-{os.getpid()}-{id(argv)}",
        quarantine_path=candidate_path,
        evidence_root=evidence_root / "execution-unit",
    )
    supervisor.establish_baseline()
    process = subprocess.Popen(
        argv, cwd=candidate_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, start_new_session=True, env=dict(os.environ),
    )
    _attach_provider_process(supervisor, process)
    timed_out = False
    try:
        stdout, stderr = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        os.killpg(process.pid, signal.SIGTERM)
        try:
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            stdout, stderr = process.communicate()
    closure = supervisor.close(process, forced=timed_out or process.returncode != 0)
    if not closure.quiescent:
        raise RuntimeError("Finding Arbiter execution unit did not become quiescent")
    guard = SecurityGuard(str(candidate_path))
    (evidence_root / "finding-arbiter.stdout.txt").write_text(
        guard.redact_secrets(stdout), encoding="utf-8"
    )
    (evidence_root / "finding-arbiter.stderr.txt").write_text(
        guard.redact_secrets(stderr), encoding="utf-8"
    )
    if not timed_out and process.returncode == 0:
        record_claude_structured_output(stdout, output_path)
    if timed_out or process.returncode != 0 or not output_path.is_file():
        raise RuntimeError("Finding Arbiter did not complete")
    value = json.loads(output_path.read_text(encoding="utf-8"))
    if list(Draft202012Validator(schema).iter_errors(value)):
        raise RuntimeError("Finding Arbiter returned invalid output")
    decisions = tuple(
        FindingDecision(
            finding_id=item["finding_id"], disposition=item["disposition"],
            blocking=item["blocking"], evidence_refs=tuple(item["evidence_refs"]),
            duplicate_of=item["duplicate_of"], rationale=item["rationale"],
            closure_criterion=item["closure_criterion"],
        )
        for item in value["decisions"]
    )
    if {item.finding_id for item in decisions} != set(finding_ids):
        raise RuntimeError("Finding Arbiter did not cover the exact submitted findings")

    for decision in decisions:
        decision.validate()
    return FindingArbiterResult(
        execution_id=f"claude-arbiter-{os.getpid()}-{id(process)}",
        candidate_digest=candidate_digest,
        review_generation=review_generation,
        decisions=decisions,
        audit_digest=audit_digest,
        finding_content_digest=finding_content_digest,
    )
