from __future__ import annotations

from pathlib import Path
from typing import Any
from datetime import datetime, timezone
import hashlib
import json
import os
import tempfile
import tomllib

from .command_policy import (
    COMMANDS,
    PREPARE,
    PRE_EPISODE_BASELINE,
    policy_digest,
    repository_identity,
    resolve_evidence_commands,
    run_policy_command,
    source_path_digests,
)
from .contract import extract_json_block, validate_contract
from .requirement import requirement_hash
from .requirement import parse_simple_mapping, read_requirement
from .review_model import (
    UNUSABLE_REVIEW_CLASSIFICATIONS,
    UnusableReviewReason,
    validate_reviewer_envelope,
    validate_review_obligations,
)

SCHEMA = "evaluation-contract-preplan-v2"
MAX_ATTEMPTS = 3
BASELINE_SCHEMA = "evaluation-command-baseline-v1"
PREPARATION_SCHEMA = "evaluation-command-preparation-v1"
IDENTIFIER_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")


def _stable(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _is_safe_identifier(value: Any) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= 128
        and value not in {".", ".."}
        and all(character in IDENTIFIER_CHARS for character in value)
    )


def _assert_confined_path(path: Path, root: Path) -> None:
    lexical_path = path.absolute()
    lexical_root: Path | None = None
    relative: Path | None = None
    for candidate_root in (root.absolute(), root.resolve(strict=False)):
        try:
            relative = lexical_path.relative_to(candidate_root)
            lexical_root = candidate_root
            break
        except ValueError:
            continue
    if lexical_root is None or relative is None:
        raise ValueError(f"UNSAFE_PERSISTENCE_PATH: {path}")
    current = lexical_root
    if current.is_symlink():
        raise ValueError(f"UNSAFE_PERSISTENCE_PATH: {current}")
    for part in relative.parts:
        current = current / part
        if current.exists() and current.is_symlink():
            raise ValueError(f"UNSAFE_PERSISTENCE_PATH: {current}")
    resolved_root = lexical_root.resolve(strict=False)
    resolved_path = lexical_path.resolve(strict=False)
    try:
        resolved_path.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError(f"UNSAFE_PERSISTENCE_PATH: {path}") from exc


def _assert_preplan_path(path: Path, trusted_root: Path) -> None:
    if ".." in path.parts:
        raise ValueError(f"UNSAFE_PERSISTENCE_PATH: {path}")
    _assert_confined_path(path, trusted_root)


def _atomic(path: Path, value: Any, *, root: Path, exclusive: bool = False) -> None:
    _assert_preplan_path(path, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError(f"UNSAFE_PERSISTENCE_PATH: {path}")
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        if exclusive:
            os.link(name, path)
        else:
            os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _exclusive_copy(source: Path, target: Path, *, root: Path) -> None:
    _assert_preplan_path(target, root)
    payload = source.read_bytes()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(name, target)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _ensure_json(path: Path, value: Any, *, root: Path) -> None:
    if path.exists() or path.is_symlink():
        _assert_preplan_path(path, root)
        try:
            if path.is_symlink() or not path.is_file() or json.loads(path.read_text(encoding="utf-8")) != value:
                raise ValueError(f"CONTRADICTORY_PERSISTED_TRANSITION: {path}")
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"CONTRADICTORY_PERSISTED_TRANSITION: {path}") from exc
        return
    _atomic(path, value, root=root, exclusive=True)


def _root(requirement_dir: Path) -> Path:
    return requirement_dir / "evaluation" / "preplan"


def _sync_review_state_yaml(requirement_dir: Path, state: dict[str, Any]) -> None:
    eval_dir = requirement_dir / "evaluation"
    eval_dir.mkdir(parents=True, exist_ok=True)
    review_state_path = eval_dir / "review-state.yml"

    identity = state.get("identity") if isinstance(state.get("identity"), dict) else {}
    req_hash = str(identity.get("requirement_hash", ""))
    contract_digest = str(identity.get("contract_digest", ""))
    phase = str(state.get("phase", "PREPARED"))

    eval_status = state.get("evaluation_contract_status")
    if not eval_status:
        if phase == "CONTRACT_SHIP" or state.get("ok") is True:
            eval_status = "CONTRACT_SHIP"
        elif "BLOCKED" in str(state.get("status", "")):
            eval_status = "BLOCKED"
        else:
            eval_status = phase

    roles = identity.get("roles", [])
    if not isinstance(roles, list):
        roles = []

    lines = [
        "schema_version: evaluation-contract-review-state-v1",
        f"requirement_id: {requirement_dir.name}",
        f"requirement_semantic_hash: {req_hash}",
        f"contract_digest: {contract_digest}",
        f"phase: {phase}",
        f"status: {eval_status}",
        f"round: {state.get('round', 1)}",
        f"attempt: {state.get('attempt') if state.get('attempt') is not None else 'null'}",
        f"episode_id: {state.get('episode_id') if state.get('episode_id') is not None else 'null'}",
        f"updated_at: {datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}",
    ]
    if roles:
        lines.append("roles:")
        for r in roles:
            lines.append(f"  - {r}")
    else:
        lines.append("roles: []")

    content = "\n".join(lines) + "\n"
    temp_path = eval_dir / f".review-state.yml.{os.getpid()}"
    try:
        temp_path.write_text(content, encoding="utf-8")
        os.replace(temp_path, review_state_path)
    except OSError:
        pass



def _repository_root(requirement_dir: Path) -> Path:
    candidates = (requirement_dir, *requirement_dir.parents, Path(__file__).resolve(), *Path(__file__).resolve().parents)
    for parent in candidates:
        if (parent / ".codex" / "config.toml").is_file(): return parent
    raise ValueError("REPOSITORY_ROOT_NOT_FOUND")


def _requirement_is_repository_owned(requirement_dir: Path, repository_root: Path) -> bool:
    try:
        requirement_dir.resolve().relative_to(repository_root.resolve())
        return True
    except ValueError:
        return False


def _repository_snapshot(requirement_dir: Path) -> dict[str, str]:
    return repository_identity(
        _repository_root(requirement_dir),
        ignored_roots=(_root(requirement_dir), requirement_dir / "evaluation"),
    )


def current_freshness_snapshot(requirement_dir: Path, review: dict[str, Any] | None = None) -> dict[str, Any]:
    def optional_digest(path: Path) -> str:
        return _digest(path) if path.is_file() and not path.is_symlink() else "not_applicable"

    repository_root = _repository_root(requirement_dir)
    review_state_ref = str(read_requirement(requirement_dir).frontmatter.get("review_state_ref", "review-state.yml"))
    snapshot: dict[str, Any] = {
        "schema_version": "evaluation-contract-freshness-v1",
        "requirement_semantic_hash": requirement_hash(requirement_dir),
        "requirements_file_sha256": optional_digest(requirement_dir / "requirements.md"),
        "review_state_sha256": optional_digest(requirement_dir / review_state_ref),
        "contract_sha256": optional_digest(requirement_dir / "evaluation" / "contract.md"),
        "skip_approval_sha256": optional_digest(requirement_dir / "evaluation" / "skip-approval.json"),
        "obligations_sha256": optional_digest(requirement_dir / "evaluation" / "review-obligations.yml"),
        "agent_registry_sha256": optional_digest(repository_root / ".codex" / "config.toml"),
        "command_policy_sha256": policy_digest(),
    }
    if review:
        identity = review.get("identity", {})
        for key in (
            "contract_digest", "obligations_digest", "policy_digest", "requirement_review_state_digest",
            "registry_config_digest", "repository_head", "repository_status_digest", "preparation_digest",
        ):
            if key in identity:
                snapshot[key] = identity[key]
        for key in ("episode_id", "round", "attempt", "state_digest", "review_result_digest", "decision_digest"):
            if review.get(key) is not None:
                snapshot[key] = review[key]
    return snapshot


def _attempt_observability(requirement_dir: Path) -> dict[str, int]:
    state_path = _root(requirement_dir) / "state.json"
    if not state_path.is_file():
        return {"attempts_used": 0, "attempt_limit": MAX_ATTEMPTS}
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        episode = _root(requirement_dir) / "episodes" / state["episode_id"] / "episode.json"
        value = json.loads(episode.read_text(encoding="utf-8"))
        return {
            "attempts_used": int(value.get("attempts_used", 0)),
            "attempt_limit": int(value.get("attempt_limit", MAX_ATTEMPTS)),
        }
    except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError):
        return {"attempts_used": 0, "attempt_limit": MAX_ATTEMPTS}


def _transition_failure(current: dict[str, Any], expected_phase: str) -> dict[str, Any] | None:
    if current.get("status") == expected_phase and not current.get("failure_codes"):
        return None
    return {
        **current,
        "ok": False,
        "failure_codes": current.get("failure_codes") or ["INVALID_TRANSITION"],
    }


def _baseline_path(requirement_dir: Path, command_id: str) -> Path:
    if not command_id or any(character not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for character in command_id):
        raise ValueError("COMMAND_POLICY_REJECTED")
    return _root(requirement_dir) / "baselines" / f"{command_id}.json"


def _validate_baseline_attribution(attribution: Any) -> set[str]:
    if not isinstance(attribution, dict):
        return {"BASELINE_ATTRIBUTION_INVALID"}
    required_lists = ("failure_source_paths", "related_acceptance_criteria", "related_evidence_paths")
    if any(not isinstance(attribution.get(key), list) for key in required_lists):
        return {"BASELINE_ATTRIBUTION_INVALID"}
    if not attribution.get("failure_source_paths") or not all(
        isinstance(item, str) and item.strip() for item in attribution["failure_source_paths"]
    ):
        return {"BASELINE_ATTRIBUTION_INVALID"}
    if any(not all(isinstance(item, str) and item.strip() for item in attribution[key]) for key in required_lists):
        return {"BASELINE_ATTRIBUTION_INVALID"}
    if attribution.get("classification") not in {"UNRELATED", "TARGET_RELATED", "AMBIGUOUS"}:
        return {"BASELINE_ATTRIBUTION_INVALID"}
    if not isinstance(attribution.get("viability_blocking"), bool):
        return {"BASELINE_ATTRIBUTION_INVALID"}
    if not isinstance(attribution.get("rationale"), str) or not attribution["rationale"].strip():
        return {"BASELINE_ATTRIBUTION_INVALID"}
    return set()


def capture_command_baseline(requirement_dir: Path, command_id: str, attribution: Any) -> dict[str, Any]:
    state_path = _root(requirement_dir) / "state.json"
    if state_path.exists() or state_path.is_symlink():
        return {
            "ok": False,
            "status": "BLOCKED_BASELINE",
            "failure_codes": ["BASELINE_MUST_PREDATE_EPISODE"],
            "next_action": "capture a baseline before starting a new finalization episode",
            **_attempt_observability(requirement_dir),
        }
    failures = _validate_baseline_attribution(attribution)
    command = COMMANDS.get(command_id)
    if command is None or PRE_EPISODE_BASELINE not in command.allowed_phases or not command.applicable_before_implementation:
        failures.add("COMMAND_POLICY_REJECTED")
    if failures:
        return {
            "ok": False,
            "status": "BLOCKED_BASELINE",
            "failure_codes": sorted(failures),
            "next_action": "provide typed baseline attribution for a code-owned eligible command",
            **_attempt_observability(requirement_dir),
        }
    repository_root = _repository_root(requirement_dir)
    before = _repository_snapshot(requirement_dir)
    try:
        result = run_policy_command(command_id, repository_root, phase=PRE_EPISODE_BASELINE)
    except ValueError:
        return {
            "ok": False,
            "status": "BLOCKED_BASELINE",
            "failure_codes": ["COMMAND_POLICY_REJECTED"],
            "next_action": "repair the code-owned command policy",
            **_attempt_observability(requirement_dir),
        }
    after = _repository_snapshot(requirement_dir)
    if before != after:
        return {
            "ok": False,
            "status": "BLOCKED_BASELINE",
            "failure_codes": ["COMMAND_MUTATED_REPOSITORY"],
            "next_action": "use a repository-owned read-only or verification entrypoint",
            **_attempt_observability(requirement_dir),
        }
    if result.get("status") != "NONZERO":
        return {
            "ok": False,
            "status": "BLOCKED_BASELINE",
            "failure_codes": ["BASELINE_REQUIRES_NONZERO"],
            "command_record": result,
            "next_action": "baseline capture is only for a known pre-existing nonzero failure",
            **_attempt_observability(requirement_dir),
        }
    baseline = {
        "schema_version": BASELINE_SCHEMA,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "command_id": command_id,
        "policy_digest": policy_digest(),
        **before,
        "status": result["status"],
        "exit_code": result.get("exit_code"),
        "signal": result.get("signal"),
        "output_digest": result["output_digest"],
        "source_path_digests": result.get("source_path_digests", {}),
        "attribution": attribution,
    }
    path = _baseline_path(requirement_dir, command_id)
    try:
        _atomic(path, baseline, root=_root(requirement_dir))
    except OSError:
        return {
            "ok": False,
            "status": "BLOCKED_BASELINE",
            "failure_codes": ["BASELINE_PERSISTENCE_FAILED"],
            "next_action": "repair pre-Plan artifact persistence and recapture before the episode",
            **_attempt_observability(requirement_dir),
        }
    return {
        "ok": True,
        "baseline_path": str(path),
        "baseline_digest": _digest(path),
        **baseline,
        "command_status": baseline["status"],
        "status": "BASELINE_CAPTURED",
        **_attempt_observability(requirement_dir),
        "next_action": "prepare-contract-review",
    }


def _baseline_classification(
    requirement_dir: Path,
    command_record: dict[str, Any],
    snapshot: dict[str, str],
) -> tuple[str | None, str | None, str | None]:
    path = _baseline_path(requirement_dir, str(command_record.get("command_id", "")))
    if not path.is_file() or path.is_symlink():
        return None, None, "COMMAND_FAILURE_NEW_OR_UNATTRIBUTED"
    try:
        baseline = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, None, "COMMAND_FAILURE_AMBIGUOUS"
    immutable_matches = (
        baseline.get("schema_version") == BASELINE_SCHEMA
        and baseline.get("command_id") == command_record.get("command_id")
        and baseline.get("policy_digest") == policy_digest() == command_record.get("policy_digest")
        and baseline.get("repository_head") == snapshot.get("repository_head")
        and baseline.get("repository_status_digest") == snapshot.get("repository_status_digest")
        and baseline.get("status") == command_record.get("status") == "NONZERO"
        and baseline.get("exit_code") == command_record.get("exit_code")
        and baseline.get("signal") == command_record.get("signal")
        and baseline.get("output_digest") == command_record.get("output_digest")
        and baseline.get("source_path_digests") == command_record.get("source_path_digests")
    )
    if not immutable_matches:
        return None, _digest(path), "COMMAND_BASELINE_STALE"
    attribution = baseline.get("attribution")
    if _validate_baseline_attribution(attribution):
        return None, _digest(path), "COMMAND_FAILURE_AMBIGUOUS"
    if attribution["classification"] == "TARGET_RELATED" or attribution["related_acceptance_criteria"] or attribution["related_evidence_paths"]:
        return None, _digest(path), "COMMAND_FAILURE_TARGET_RELATED"
    if attribution["classification"] != "UNRELATED":
        return None, _digest(path), "COMMAND_FAILURE_AMBIGUOUS"
    if attribution["viability_blocking"]:
        return None, _digest(path), "COMMAND_FAILURE_VIABILITY_BLOCKING"
    return "PREEXISTING_UNRELATED_NONZERO", _digest(path), None


def _command_failure_code(status_value: Any) -> str:
    return {
        "TIMEOUT": "COMMAND_EXECUTION_TIMEOUT",
        "SIGNAL": "COMMAND_EXECUTION_SIGNAL",
        "OUTPUT_LIMIT": "COMMAND_OUTPUT_LIMIT",
        "MISSING_CWD": "COMMAND_MISSING_CWD",
        "SOURCE_UNAVAILABLE": "COMMAND_SOURCE_UNAVAILABLE",
        "EXEC_ERROR": "COMMAND_EXECUTION_ERROR",
        "REENTRANT_POLICY": "COMMAND_RECURSION_BLOCKED",
    }.get(str(status_value), "COMMAND_EXECUTION_INVALID")


def _persist_preparation(
    requirement_dir: Path,
    command_records: dict[str, dict[str, Any]],
    snapshot: dict[str, str],
    failure_codes: set[str],
) -> dict[str, Any]:
    record_digests = {
        command_id: hashlib.sha256(_stable(record).encode()).hexdigest()
        for command_id, record in command_records.items()
    }
    preparation_seed = {
        "schema_version": PREPARATION_SCHEMA,
        "policy_digest": policy_digest(),
        **snapshot,
        "command_record_content_digests": record_digests,
        "failure_codes": sorted(failure_codes),
    }
    preparation_id = hashlib.sha256(_stable(preparation_seed).encode()).hexdigest()[:24]
    directory = _root(requirement_dir) / "preparations" / preparation_id
    references: dict[str, dict[str, Any]] = {}
    for command_id, record in command_records.items():
        path = directory / "commands" / f"{command_id}.json"
        if path.exists():
            if path.is_symlink() or json.loads(path.read_text(encoding="utf-8")) != record:
                raise OSError("preparation command record collision")
        else:
            _atomic(path, record, root=_root(requirement_dir), exclusive=True)
        references[command_id] = {
            "path": str(path),
            "digest": _digest(path),
            "status": record.get("status"),
            "classification": record.get("classification", record.get("status")),
            "baseline_digest": record.get("baseline_digest"),
        }
    preparation = {
        **preparation_seed,
        "preparation_id": preparation_id,
        "command_records": references,
    }
    path = directory / "preparation.json"
    if path.exists():
        if path.is_symlink() or json.loads(path.read_text(encoding="utf-8")) != preparation:
            raise OSError("preparation record collision")
    else:
        _atomic(path, preparation, root=_root(requirement_dir), exclusive=True)
    return {
        "preparation_path": str(path),
        "preparation_digest": _digest(path),
        "command_records": references,
    }


def _prepare_command_evidence(requirement_dir: Path) -> tuple[dict[str, Any] | None, set[str]]:
    repository_root = _repository_root(requirement_dir)
    snapshot = _repository_snapshot(requirement_dir)
    rows = extract_json_block((requirement_dir / "evaluation" / "contract.md").read_text(encoding="utf-8"))
    if _requirement_is_repository_owned(requirement_dir, repository_root):
        try:
            command_ids = resolve_evidence_commands(rows, phase=PREPARE)
        except ValueError:
            return None, {"COMMAND_POLICY_REJECTED"}
    else:
        # Unit fixtures outside the discovered repository have no repository-owned
        # producer to execute. Production Goal/Plan packages are always in-repo.
        command_ids = []
    records: dict[str, dict[str, Any]] = {}
    failures: set[str] = set()
    for command_id in command_ids:
        before = _repository_snapshot(requirement_dir)
        try:
            record = run_policy_command(command_id, repository_root, phase=PREPARE)
        except ValueError:
            failures.add("COMMAND_POLICY_REJECTED")
            continue
        after = _repository_snapshot(requirement_dir)
        if before != after:
            failures.add("COMMAND_MUTATED_REPOSITORY")
        if record.get("status") == "PASS":
            record["classification"] = "PASS"
        elif record.get("status") == "NONZERO":
            classification, baseline_digest, failure = _baseline_classification(requirement_dir, record, snapshot)
            if classification:
                record["classification"] = classification
            if baseline_digest:
                record["baseline_path"] = str(_baseline_path(requirement_dir, command_id))
                record["baseline_digest"] = baseline_digest
            if failure:
                failures.add(failure)
        else:
            failures.add(_command_failure_code(record.get("status")))
        records[command_id] = record
    try:
        preparation = _persist_preparation(requirement_dir, records, snapshot, failures)
    except (OSError, ValueError, json.JSONDecodeError):
        return None, {"PREPARATION_PERSISTENCE_FAILED"}
    return preparation, failures


def _preparation_chain_failures(
    requirement_dir: Path,
    identity: dict[str, Any],
    *,
    episode_created_at: str | None = None,
) -> set[str]:
    failures: set[str] = set()
    path_value = identity.get("preparation_path")
    if not isinstance(path_value, str) or not path_value:
        return {"PREPARATION_RECORD_MISSING"}
    path = Path(path_value)
    try:
        path.resolve().relative_to(_root(requirement_dir).resolve())
    except ValueError:
        return {"PREPARATION_RECORD_TAMPERED"}
    if not path.is_file() or path.is_symlink() or identity.get("preparation_digest") != _digest(path):
        return {"PREPARATION_RECORD_TAMPERED"}
    try:
        preparation = json.loads(path.read_text(encoding="utf-8"))
        if preparation.get("schema_version") != PREPARATION_SCHEMA:
            failures.add("PREPARATION_RECORD_TAMPERED")
        if preparation.get("policy_digest") != policy_digest():
            failures.add("PREPARATION_POLICY_STALE")
        snapshot = _repository_snapshot(requirement_dir)
        for key, value in snapshot.items():
            if preparation.get(key) != value:
                failures.add("PREPARATION_REPOSITORY_STALE")
        if preparation.get("failure_codes"):
            failures.add("PREPARATION_BLOCKING_FAILURE")
        references = identity.get("command_records")
        if not isinstance(references, dict) or preparation.get("command_records") != references:
            failures.add("PREPARATION_RECORD_TAMPERED")
            return failures
        for command_id, reference in references.items():
            if not isinstance(reference, dict):
                failures.add("PREPARATION_RECORD_TAMPERED")
                continue
            record_path = Path(str(reference.get("path", "")))
            try:
                record_path.resolve().relative_to(path.parent.resolve())
            except ValueError:
                failures.add("PREPARATION_RECORD_TAMPERED")
                continue
            if (not record_path.is_file() or record_path.is_symlink()
                    or reference.get("digest") != _digest(record_path)):
                failures.add("PREPARATION_RECORD_TAMPERED")
                continue
            record = json.loads(record_path.read_text(encoding="utf-8"))
            if record.get("command_id") != command_id or record.get("policy_digest") != policy_digest():
                failures.add("PREPARATION_RECORD_TAMPERED")
            command = COMMANDS.get(command_id)
            if command is None:
                failures.add("PREPARATION_POLICY_STALE")
                continue
            try:
                if record.get("source_path_digests") != source_path_digests(command, _repository_root(requirement_dir)):
                    failures.add("PREPARATION_REPOSITORY_STALE")
            except ValueError:
                failures.add("PREPARATION_REPOSITORY_STALE")
            baseline_path = record.get("baseline_path")
            baseline_digest = record.get("baseline_digest")
            if baseline_path or baseline_digest:
                baseline = Path(str(baseline_path or ""))
                if not baseline.is_file() or baseline.is_symlink() or baseline_digest != _digest(baseline):
                    failures.add("PREPARATION_BASELINE_TAMPERED")
                elif episode_created_at:
                    baseline_value = json.loads(baseline.read_text(encoding="utf-8"))
                    try:
                        captured = datetime.fromisoformat(str(baseline_value.get("captured_at")))
                        episode_started = datetime.fromisoformat(episode_created_at)
                        if captured >= episode_started:
                            failures.add("BASELINE_MUST_PREDATE_EPISODE")
                    except ValueError:
                        failures.add("PREPARATION_BASELINE_TAMPERED")
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        failures.add("PREPARATION_RECORD_TAMPERED")
    return failures


def _obligations(requirement_dir: Path) -> tuple[dict[str, Any], list[str], str]:
    path = requirement_dir / "evaluation" / "review-obligations.yml"
    if not path.is_file(): raise ValueError("REVIEW_OBLIGATIONS_MISSING")
    text = path.read_text(encoding="utf-8")
    try: value = json.loads(text)
    except json.JSONDecodeError: value = parse_simple_mapping(text)
    doc = read_requirement(requirement_dir)
    validation = validate_review_obligations(
        value, str(doc.frontmatter.get("requirement_id")), requirement_hash(requirement_dir), doc
    )
    if not validation.ok: raise ValueError(",".join(sorted(validation.failure_codes)))
    roles = sorted({
        row["registered_role"]
        for row in value["decisions"].values()
        if row["decision"] == "required"
    })
    return value, roles, hashlib.sha256(_stable(value).encode()).hexdigest()


def _role_config_digests(requirement_dir: Path, roles: list[str]) -> dict[str, str]:
    repo = _repository_root(requirement_dir)
    config = tomllib.loads((repo / ".codex" / "config.toml").read_text(encoding="utf-8"))
    registered = config.get("agents", {})
    output = {}
    for role in roles:
        record = registered.get(role)
        if not isinstance(record, dict) or not record.get("config_file"): raise ValueError(f"COMPATIBLE_REVIEWER_UNAVAILABLE:{role}")
        path = (repo / ".codex" / record["config_file"]).resolve()
        path.relative_to((repo / ".codex").resolve())
        parsed = tomllib.loads(path.read_text(encoding="utf-8"))
        if parsed.get("sandbox_mode") != "read-only": raise ValueError(f"REVIEWER_NOT_READ_ONLY:{role}")
        output[role] = _digest(path)
    return output


def _package_freshness_identity(requirement_dir: Path) -> dict[str, str]:
    repo = _repository_root(requirement_dir)
    doc = read_requirement(requirement_dir)
    review_ref = str(doc.frontmatter.get("review_state_ref", "review-state.yml"))
    if Path(review_ref).name != review_ref:
        raise ValueError("INVALID_REVIEW_STATE_REF")
    review_state_path = requirement_dir / review_ref
    if not review_state_path.is_file() or review_state_path.is_symlink():
        raise ValueError("REQUIREMENT_REVIEW_STATE_MISSING")
    config_path = repo / ".codex" / "config.toml"
    return {
        "requirement_review_state_digest": _digest(review_state_path),
        "registry_config_digest": _digest(config_path),
        **_repository_snapshot(requirement_dir),
    }


def prepare(requirement_dir: Path, *, roles: list[str] | None = None) -> dict:
    from .contract import requirement_contract_readiness as requirement_gate
    route = requirement_gate(requirement_dir)
    if route.payload.get("evaluation_contract_status") == "SKIPPED_BY_HUMAN":
        return status(requirement_dir)
    structural = validate_contract(requirement_dir)
    if not structural.ok:
        return {**structural.to_dict(), "status": "BLOCKED_CONTRACT_INVALID", "next_action": "repair contract"}
    contract = requirement_dir / "evaluation" / "contract.md"
    try:
        _, obligated_roles, obligations_digest = _obligations(requirement_dir)
        resolved_roles = ["reviewer"]
        if roles is not None and sorted(roles) != resolved_roles:
            raise ValueError("CALLER_ROLE_OVERRIDE_REJECTED")
        if any(role != "reviewer" for role in obligated_roles):
            raise ValueError("INCOMPATIBLE_REVIEWER_ROLE")
        config_digests = _role_config_digests(requirement_dir, resolved_roles)
    except ValueError as exc:
        codes = str(exc).split(",")
        return {"ok": False, "status": "BLOCKED_PREPARATION", "failure_codes": codes,
                "next_action": "repair evaluation/review-obligations.yml or registered read-only role config",
                **_attempt_observability(requirement_dir)}
    try:
        preparation, command_failures = _prepare_command_evidence(requirement_dir)
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return {"ok": False, "status": "BLOCKED_PREPARATION",
                "failure_codes": ["REPOSITORY_IDENTITY_INVALID"],
                "next_action": "repair repository identity and preparation inputs before dispatch",
                **_attempt_observability(requirement_dir)}
    if preparation is None or command_failures:
        return {"ok": False, "status": "BLOCKED_PREPARATION",
                "failure_codes": sorted(command_failures or {"PREPARATION_PERSISTENCE_FAILED"}),
                "preparation": preparation,
                "next_action": "repair command policy, baseline attribution, command viability, or persistence before dispatch",
                **_attempt_observability(requirement_dir)}
    try:
        identity = {"requirement_hash": requirement_hash(requirement_dir), "contract_digest": _digest(contract),
                    "obligations_digest": obligations_digest, "policy_digest": policy_digest(),
                    "roles": sorted(resolved_roles), "agent_config_digests": config_digests,
                    **preparation, **_package_freshness_identity(requirement_dir)}
    except (ValueError, OSError) as exc:
        return {"ok": False, "status": "BLOCKED_PREPARATION",
                "failure_codes": [str(exc).split(":", 1)[0]],
                "preparation": preparation,
                "next_action": "repair repository freshness inputs before dispatch",
                **_attempt_observability(requirement_dir)}
    state_path = _root(requirement_dir) / "state.json"
    if state_path.exists():
        try:
            existing = json.loads(state_path.read_text())
        except (OSError, json.JSONDecodeError):
            return {"ok": False, "status": "BLOCKED_INVALID_STATE",
                    "failure_codes": ["MALFORMED_PREPLAN_STATE"], "next_action": "repair or rehydrate pre-Plan state"}
        if existing.get("schema_version") != SCHEMA:
            return {"ok": False, "status": "BLOCKED_VERSION_SKEW",
                    "failure_codes": ["PREPLAN_STATE_SCHEMA_UNSUPPORTED"],
                    "next_action": "rehydrate contract finalization with the current evaluator"}
        if existing.get("identity") == identity:
            return status(requirement_dir)
        current = status(requirement_dir)
        episode_path = Path(current.get("episode_path", ""))
        if not episode_path.is_file():
            return {**current, "ok": False, "failure_codes": ["MALFORMED_PREPLAN_STATE"]}
        episode_data = json.loads(episode_path.read_text())
        if episode_data.get("attempts_used", 0) >= episode_data.get("attempt_limit", MAX_ATTEMPTS):
            return {**current, "ok": False, "status": "BLOCKED_ATTEMPTS_EXHAUSTED",
                    "failure_codes": ["ATTEMPTS_EXHAUSTED"],
                    "next_action": "resume-contract-review --authorization-file <path>"}
        old_round = Path(current["round_path"])
        superseded_path = old_round / "superseded.json"
        if not superseded_path.exists():
            _atomic(superseded_path, {"status": "SUPERSEDED_INPUT_CHANGED",
                    "superseded_by_round": existing["round"] + 1,
                    "prior_identity_digest": hashlib.sha256(_stable(existing.get("identity", {})).encode()).hexdigest()},
                    root=_root(requirement_dir))
        new_number = existing["round"] + 1
        episode_id = existing["episode_id"]
        episode_dir = _root(requirement_dir) / "episodes" / episode_id
        round_dir = episode_dir / "rounds" / f"{new_number:03d}"
        manifest = {"schema_version": SCHEMA, "episode_id": episode_id, "round": new_number, "attempt": None,
                    "identity": identity,
                    "dispatch_order": [r for r in identity["roles"] if r != "reviewer"] + ["reviewer"],
                    "result_paths": {role: f"results/{role}.json" for role in identity["roles"]},
                    "predecessor_round": existing["round"], "redispatch_reason": "MATERIAL_INPUT_CHANGED",
                    "carry_forward": []}
        _ensure_json(round_dir / "input.json", identity, root=_root(requirement_dir))
        _ensure_json(round_dir / "dispatch-manifest.json", manifest, root=_root(requirement_dir))
        episode_data["phase"] = "PREPARED"
        _atomic(episode_path, episode_data, root=_root(requirement_dir))
        existing.update({"round": new_number, "phase": "PREPARED", "attempt": None,
                         "identity": identity,
                         "contract_review_status": "STALE", "dispatch_certainty": "not_started"})
        existing.pop("review_result_digest", None)
        existing.pop("decision_digest", None)
        _atomic(state_path, existing, root=_root(requirement_dir))
        return status(requirement_dir)
    episode_id = hashlib.sha256(_stable(identity).encode()).hexdigest()[:16]
    episode_dir = _root(requirement_dir) / "episodes" / episode_id
    round_dir = episode_dir / "rounds" / "001"
    manifest = {"schema_version": SCHEMA, "episode_id": episode_id, "round": 1, "attempt": None,
                "identity": identity, "dispatch_order": [r for r in identity["roles"] if r != "reviewer"] + ["reviewer"], "result_paths": {
                    role: f"results/{role}.json" for role in identity["roles"]}, "carry_forward": []}
    _ensure_json(round_dir / "input.json", identity, root=_root(requirement_dir))
    _ensure_json(round_dir / "dispatch-manifest.json", manifest, root=_root(requirement_dir))
    episode_value = {"schema_version": SCHEMA, "episode_id": episode_id,
            "attempts_used": 0, "attempt_limit": MAX_ATTEMPTS, "phase": "PREPARED",
            "created_at": datetime.now(timezone.utc).isoformat()}
    episode_path = episode_dir / "episode.json"
    if episode_path.exists():
        existing_episode = json.loads(episode_path.read_text(encoding="utf-8"))
        episode_value["created_at"] = existing_episode.get("created_at")
    _ensure_json(episode_path, episode_value, root=_root(requirement_dir))
    _atomic(state_path, {"schema_version": SCHEMA, "episode_id": episode_id, "round": 1,
            "phase": "PREPARED", "identity": identity, "attempt": None},
            root=_root(requirement_dir))
    return status(requirement_dir)


def record_dispatch_start(requirement_dir: Path) -> dict:
    current = status(requirement_dir)
    transition_failure = _transition_failure(current, str(current.get("phase")))
    if transition_failure is not None:
        return transition_failure
    if current.get("phase") not in {"PREPARED", "DISPATCH_STARTED"}:
        return {**current, "ok": False, "failure_codes": ["INVALID_TRANSITION"]}
    episode_path = Path(current["episode_path"])
    episode = json.loads(episode_path.read_text())
    preparation_failures = _preparation_chain_failures(
        requirement_dir,
        current.get("identity", {}),
        episode_created_at=episode.get("created_at"),
    )
    if preparation_failures:
        return {**current, "ok": False, "status": "BLOCKED_PREPARATION",
                "failure_codes": sorted(preparation_failures),
                "next_action": "rerun prepare-contract-review before any collaboration dispatch"}
    reconciling = current.get("phase") == "DISPATCH_STARTED" and current.get("attempt") is not None
    if episode["attempts_used"] >= episode["attempt_limit"] and not reconciling:
        return {**current, "ok": False, "status": "BLOCKED_ATTEMPTS_EXHAUSTED", "failure_codes": ["ATTEMPTS_EXHAUSTED"], "next_action": "resume-contract-review --authorization-file <path>"}
    round_dir = Path(current["round_path"])
    claim_path = round_dir / "dispatch-start.json"
    next_attempt = (
        int(current.get("attempt"))
        if current.get("phase") == "DISPATCH_STARTED" and current.get("attempt") is not None
        else episode["attempts_used"] + 1
    )
    claim = {
        "schema_version": SCHEMA,
        "episode_id": current["episode_id"],
        "round": current["round"],
        "attempt": next_attempt,
    }
    try:
        _atomic(claim_path, claim, root=_root(requirement_dir), exclusive=True)
    except FileExistsError:
        try:
            existing_claim = json.loads(claim_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {**current, "ok": False, "status": "BLOCKED_INVALID_STATE",
                    "failure_codes": ["MALFORMED_DISPATCH_START_CLAIM"],
                    "next_action": "repair or rehydrate the current round"}
        if existing_claim != claim:
            return {**current, "ok": False, "status": "BLOCKED_INVALID_STATE",
                    "failure_codes": ["CONTRADICTORY_DISPATCH_START_CLAIM"],
                    "next_action": "repair or rehydrate the current round"}
    episode["attempts_used"] = max(int(episode.get("attempts_used", 0)), next_attempt)
    episode["phase"] = "DISPATCH_STARTED"
    _atomic(episode_path, episode, root=_root(requirement_dir))
    state_path = _root(requirement_dir) / "state.json"
    state = json.loads(state_path.read_text())
    if state.get("schema_version") != SCHEMA:
        return {"ok": False, "status": "BLOCKED_VERSION_SKEW", "failure_codes": ["PREPLAN_STATE_SCHEMA_UNSUPPORTED"],
                "next_action": "rehydrate contract finalization with the current evaluator"}
    state.update({"phase": "DISPATCH_STARTED", "attempt": next_attempt, "dispatch_certainty": "outcome_unknown"})
    _atomic(state_path, state, root=_root(requirement_dir))
    manifest_path = round_dir / "dispatch-manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["attempt"] = next_attempt
    manifest["dispatch_start_claim_digest"] = _digest(claim_path)
    _atomic(manifest_path, manifest, root=_root(requirement_dir))
    result = status(requirement_dir)
    result["dispatch_start_claim_digest"] = _digest(claim_path)
    return result


def apply(requirement_dir: Path) -> dict:
    current = status(requirement_dir)
    if current.get("status") == "CONTRACT_SHIP" and current.get("phase") == "CONTRACT_SHIP":
        return current
    if current.get("phase") == "PREPARED":
        return {**current, "ok": False, "failure_codes": ["ROUND_NOT_DISPATCHED"],
                "next_action": "record-dispatch-start immediately before collaboration dispatch"}
    if current.get("phase") != "DISPATCH_STARTED":
        return {**current, "ok": False, "failure_codes": ["INVALID_TRANSITION"]}
    transition_failure = _transition_failure(current, "DISPATCH_STARTED")
    if transition_failure is not None:
        return transition_failure
    round_dir = Path(current["round_path"])
    try:
        manifest = json.loads((round_dir / "dispatch-manifest.json").read_text())
        if not isinstance(manifest, dict):
            raise TypeError("manifest must be an object")
    except (OSError, json.JSONDecodeError, TypeError):
        return {**current, "ok": False, "status": "BLOCKED_REVIEW",
                "failure_codes": ["MALFORMED_DISPATCH_MANIFEST"],
                "next_action": "repair or rehydrate the current prepared round"}
    dedicated = round_dir / manifest["result_paths"]["reviewer"]
    if not dedicated.is_file() or dedicated.is_symlink():
        return {**current, "ok": False, "failure_codes": ["MISSING_REVIEW_RESULT"], "next_action": "persist manifest-authorized result then apply-contract-review"}
    try:
        result = json.loads(dedicated.read_text())
    except (OSError, json.JSONDecodeError):
        return {**current, "ok": False, "status": "BLOCKED_REVIEW",
                "failure_codes": ["MALFORMED_REVIEW_ENVELOPE"],
                "next_action": "retry-contract-review with MALFORMED_REVIEW_ENVELOPE"}
    if not isinstance(result, dict):
        return {**current, "ok": False, "status": "BLOCKED_REVIEW",
                "failure_codes": ["MALFORMED_REVIEW_ENVELOPE"],
                "next_action": "retry-contract-review with MALFORMED_REVIEW_ENVELOPE"}
    rows = extract_json_block((requirement_dir / "evaluation" / "contract.md").read_text())
    if manifest.get("dispatch_order") != ["reviewer"] or set(manifest.get("result_paths", {})) != {"reviewer"}:
        return {**current, "ok": False, "status": "BLOCKED_REVIEW",
                "failure_codes": ["UNAUTHORIZED_REVIEW_FAN_OUT"],
                "next_action": "prepare a fresh single-Reviewer round"}
    envelope = validate_reviewer_envelope(result, rows, manifest["identity"], [])
    invocation_path = round_dir / "invocations" / "reviewer.json"
    if not invocation_path.is_file() or invocation_path.is_symlink():
        return {**current, "ok": False, "status": "BLOCKED_REVIEW", "failure_codes": ["MISSING_INVOCATION_RECORD"]}
    invocation = json.loads(invocation_path.read_text())
    provenance = result.get("invocation_provenance", {})
    expected_provenance = {
        "registered_role": "reviewer",
        "task_id": invocation["task_id"],
        "agent_config_digest": manifest["identity"]["agent_config_digests"]["reviewer"],
    }
    if any(provenance.get(key) != value for key, value in expected_provenance.items()):
        envelope = type(envelope)(False, envelope.failure_codes | {"INVALID_REVIEW_PROVENANCE"}, envelope.details)
    blocking = [
        item for item in result.get("findings", [])
        if item.get("severity") in {"CRITICAL", "MAJOR"} and item.get("disposition") == "OPEN"
    ]
    if not envelope.ok:
        return {**current, "ok": False, "status": "BLOCKED_REVIEW",
                "failure_codes": sorted(envelope.failure_codes),
                "next_action": "repair the persisted review chain or start a new counted round"}
    if result.get("status") == "REQUIREMENT_RECHECK_REQUIRED":
        transition = {
            "schema_version": SCHEMA,
            "status": "REQUIREMENT_RECHECK_REQUIRED",
            "episode_id": current["episode_id"], "round": current["round"], "attempt": current["attempt"],
            "review_result_path": str(dedicated), "review_result_digest": _digest(dedicated),
            "finding_ids": sorted(str(item.get("finding_id")) for item in result.get("findings", [])),
            "requirement_impact": result.get("requirement_impact"),
        }
        transition_path = _root(requirement_dir) / "requirement-recheck-transition.json"
        if transition_path.exists():
            try:
                if transition_path.is_symlink() or json.loads(transition_path.read_text(encoding="utf-8")) != transition:
                    raise ValueError("contradictory transition")
            except (OSError, ValueError, json.JSONDecodeError):
                return {**current, "ok": False, "status": "BLOCKED_INVALID_STATE",
                        "failure_codes": ["CONTRADICTORY_RECHECK_TRANSITION"],
                        "next_action": "repair or rehydrate the pre-Plan review state"}
        else:
            _atomic(transition_path, transition, root=_root(requirement_dir), exclusive=True)
        return recheck(requirement_dir)
    if blocking or result.get("status") != "CONTRACT_SHIP":
        return {**current, "ok": False, "status": "BLOCKED_REVIEW", "failure_codes": sorted(envelope.failure_codes | ({"BLOCKING_FINDINGS"} if blocking else set())), "next_action": "repair contract or start a new counted round"}
    decision_path = round_dir / "decision.json"
    decision = {
        "schema_version": SCHEMA,
        "status": "CONTRACT_SHIP",
        "episode_id": current["episode_id"],
        "round": current["round"],
        "attempt": current["attempt"],
        "identity_digest": hashlib.sha256(_stable(manifest["identity"]).encode()).hexdigest(),
        "input_digest": _digest(round_dir / "input.json"),
        "manifest_digest": _digest(round_dir / "dispatch-manifest.json"),
        "invocation_digest": _digest(invocation_path),
        "review_result_digest": _digest(dedicated),
        "companion_result_digests": {},
    }
    if decision_path.exists() or decision_path.is_symlink():
        try:
            if decision_path.is_symlink() or json.loads(decision_path.read_text(encoding="utf-8")) != decision:
                raise ValueError("contradictory decision")
        except (OSError, ValueError, json.JSONDecodeError):
            return {**current, "ok": False, "status": "BLOCKED_INVALID_STATE",
                    "failure_codes": ["CONTRADICTORY_COMMITTED_DECISION"],
                    "next_action": "repair or rehydrate the pre-Plan review state"}
    else:
        _atomic(decision_path, decision, root=_root(requirement_dir), exclusive=True)
    state_path = _root(requirement_dir) / "state.json"
    state = json.loads(state_path.read_text())
    state.update({"phase": "CONTRACT_SHIP", "contract_review_status": "CONTRACT_SHIP",
                  "review_result_digest": _digest(dedicated), "decision_digest": _digest(decision_path)})
    _atomic(state_path, state, root=_root(requirement_dir))
    return status(requirement_dir)


def _ship_artifact_chain_failures(requirement_dir: Path, state: dict[str, Any], episode: Path) -> set[str]:
    failures: set[str] = set()
    round_dir = episode / "rounds" / f"{state['round']:03d}"
    manifest_path = round_dir / "dispatch-manifest.json"
    input_path = round_dir / "input.json"
    decision_path = round_dir / "decision.json"
    required_paths = (manifest_path, input_path, decision_path)
    if any(not path.is_file() or path.is_symlink() for path in required_paths):
        return {"INVALID_SHIP_ARTIFACT_CHAIN"}
    try:
        manifest = json.loads(manifest_path.read_text())
        input_identity = json.loads(input_path.read_text())
        decision = json.loads(decision_path.read_text())
        if manifest.get("schema_version") != SCHEMA or manifest.get("identity") != state.get("identity"):
            failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
        if input_identity != state.get("identity"):
            failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
        if manifest.get("episode_id") != state.get("episode_id") or manifest.get("round") != state.get("round"):
            failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
        if manifest.get("attempt") != state.get("attempt"):
            failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
        dedicated_relative = manifest.get("result_paths", {}).get("reviewer")
        if not dedicated_relative:
            return failures | {"INVALID_SHIP_ARTIFACT_CHAIN"}
        dedicated = (round_dir / dedicated_relative).resolve(strict=False)
        dedicated.relative_to(round_dir.resolve())
        invocation_path = round_dir / "invocations" / "reviewer.json"
        if dedicated.is_symlink() or not dedicated.is_file() or invocation_path.is_symlink() or not invocation_path.is_file():
            return failures | {"INVALID_SHIP_ARTIFACT_CHAIN"}
        result = json.loads(dedicated.read_text())
        invocation = json.loads(invocation_path.read_text())
        if manifest.get("dispatch_order") != ["reviewer"] or set(manifest.get("result_paths", {})) != {"reviewer"}:
            return failures | {"INVALID_SHIP_ARTIFACT_CHAIN", "UNAUTHORIZED_REVIEW_FAN_OUT"}
        rows = extract_json_block((requirement_dir / "evaluation" / "contract.md").read_text())
        envelope = validate_reviewer_envelope(result, rows, manifest["identity"], [])
        if not envelope.ok or result.get("status") != "CONTRACT_SHIP":
            failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
        expected_provenance = {
            "registered_role": "reviewer",
            "agent_config_digest": manifest["identity"]["agent_config_digests"]["reviewer"],
            "task_id": invocation.get("task_id"),
        }
        provenance = result.get("invocation_provenance", {})
        if (Path(str(invocation.get("result_path", ""))).resolve(strict=False) != dedicated
                or any(provenance.get(key) != value for key, value in expected_provenance.items())):
            failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
        expected_decision = {
            "schema_version": SCHEMA,
            "status": "CONTRACT_SHIP",
            "episode_id": state["episode_id"],
            "round": state["round"],
            "attempt": state.get("attempt"),
            "identity_digest": hashlib.sha256(_stable(manifest["identity"]).encode()).hexdigest(),
            "input_digest": _digest(input_path),
            "manifest_digest": _digest(manifest_path),
            "invocation_digest": _digest(invocation_path),
            "review_result_digest": _digest(dedicated),
            "companion_result_digests": {},
        }
        if decision != expected_decision or state.get("decision_digest") != _digest(decision_path):
            failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
        if state.get("review_result_digest") != _digest(dedicated):
            failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
    except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError):
        failures.add("INVALID_SHIP_ARTIFACT_CHAIN")
    return failures


def _validated_recheck_transition(requirement_dir: Path) -> dict[str, Any] | None:
    path = _root(requirement_dir) / "requirement-recheck-transition.json"
    if not path.exists() and not path.is_symlink():
        return None
    _assert_preplan_path(path, _root(requirement_dir))
    if path.is_symlink() or not path.is_file():
        raise ValueError("INVALID_RECHECK_TRANSITION")
    value = json.loads(path.read_text(encoding="utf-8"))
    required = {"schema_version", "status", "episode_id", "round", "attempt",
                "review_result_path", "review_result_digest", "finding_ids", "requirement_impact"}
    if (not isinstance(value, dict) or not required.issubset(value) or value.get("schema_version") != SCHEMA
            or value.get("status") != "REQUIREMENT_RECHECK_REQUIRED"):
        raise ValueError("INVALID_RECHECK_TRANSITION")
    result_path = Path(str(value["review_result_path"]))
    _assert_preplan_path(result_path, _root(requirement_dir))
    if result_path.is_symlink() or not result_path.is_file() or _digest(result_path) != value["review_result_digest"]:
        raise ValueError("INVALID_RECHECK_TRANSITION")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    if (not isinstance(result, dict) or result.get("status") != "REQUIREMENT_RECHECK_REQUIRED"
            or result.get("requirement_impact") != value.get("requirement_impact")
            or sorted(str(item.get("finding_id")) for item in result.get("findings", [])) != value.get("finding_ids")):
        raise ValueError("INVALID_RECHECK_TRANSITION")
    return value


def status(requirement_dir: Path) -> dict:
    skip_path = requirement_dir / "evaluation" / "skip-approval.json"
    if skip_path.exists() or skip_path.is_symlink():
        from .contract import validate_human_skip
        skip_res = validate_human_skip(requirement_dir)
        if skip_res and skip_res.ok:
            return {
                "ok": True,
                "status": "SKIPPED_BY_HUMAN",
                "phase": "SKIPPED_BY_HUMAN",
                "evaluation_contract_status": "SKIPPED_BY_HUMAN",
                "failure_codes": [],
                "next_action": "none",
                "attempts_used": 0,
                "attempt_limit": MAX_ATTEMPTS,
                "freshness_snapshot": current_freshness_snapshot(requirement_dir),
            }
    state_path = _root(requirement_dir) / "state.json"
    try:
        _assert_preplan_path(state_path, _root(requirement_dir))
    except ValueError:
        return {"ok": False, "status": "BLOCKED_UNSAFE_STATE", "phase": "BLOCKED_UNSAFE_STATE",
                "failure_codes": ["UNSAFE_PERSISTENCE_PATH"],
                "next_action": "remove symlinked pre-Plan state paths and rehydrate the review"}
    if not state_path.exists():
        return {"ok": False, "status": "NOT_PREPARED", "failure_codes": ["CONTRACT_REVIEW_REQUIRED"],
                "attempts_used": 0, "attempt_limit": MAX_ATTEMPTS,
                "next_action": "prepare-contract-review"}
    try:
        state = json.loads(state_path.read_text())
    except (OSError, json.JSONDecodeError):
        return {"ok": False, "status": "BLOCKED_INVALID_STATE", "failure_codes": ["MALFORMED_PREPLAN_STATE"],
                "next_action": "rehydrate contract finalization with the current evaluator"}
    required = {"schema_version", "episode_id", "round", "phase", "identity"}
    if not required.issubset(state) or state.get("schema_version") != SCHEMA:
        return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE", "failure_codes": ["MALFORMED_PREPLAN_STATE"],
                "next_action": "rehydrate contract finalization with the current evaluator"}
    if not _is_safe_identifier(state.get("episode_id")):
        return {**state, "ok": False, "status": "BLOCKED_UNSAFE_STATE",
                "failure_codes": ["UNSAFE_PERSISTENCE_PATH"],
                "next_action": "rehydrate the pre-Plan state with a confined episode identifier"}
    if (not isinstance(state.get("round"), int) or isinstance(state.get("round"), bool)
            or state["round"] < 1):
        return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE",
                "failure_codes": ["MALFORMED_PREPLAN_STATE"],
                "next_action": "rehydrate contract finalization with the current evaluator"}
    if state.get("attempt") is not None and (
        not isinstance(state.get("attempt"), int) or isinstance(state.get("attempt"), bool)
        or not 1 <= state["attempt"] <= MAX_ATTEMPTS
    ):
        return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE",
                "failure_codes": ["MALFORMED_PREPLAN_STATE"],
                "next_action": "rehydrate contract finalization with the current evaluator"}
    try:
        transition = _validated_recheck_transition(requirement_dir)
    except (OSError, ValueError, json.JSONDecodeError):
        return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE",
                "failure_codes": ["INVALID_RECHECK_TRANSITION"],
                "next_action": "repair or rehydrate the requirement-recheck transition"}
    if transition is not None and state.get("phase") != "REQUIREMENT_RECHECK_REQUIRED":
        return {**state, "ok": False, "status": "REQUIREMENT_RECHECK_REQUIRED",
                "failure_codes": ["RECHECK_PROJECTION_PENDING"],
                "next_action": "requirement-recheck",
                "review_result_digest": transition["review_result_digest"]}
    episode = _root(requirement_dir) / "episodes" / state["episode_id"]
    try:
        _assert_preplan_path(episode / "episode.json", _root(requirement_dir))
    except ValueError:
        return {**state, "ok": False, "status": "BLOCKED_UNSAFE_STATE",
                "failure_codes": ["UNSAFE_PERSISTENCE_PATH"],
                "next_action": "remove symlinked pre-Plan state paths and rehydrate the review"}
    try:
        episode_data = json.loads((episode / "episode.json").read_text())
    except (OSError, json.JSONDecodeError):
        return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE", "failure_codes": ["MALFORMED_PREPLAN_STATE"]}
    if (not isinstance(episode_data, dict) or episode_data.get("episode_id") != state["episode_id"]
            or not isinstance(episode_data.get("attempts_used"), int)
            or isinstance(episode_data.get("attempts_used"), bool)
            or not isinstance(episode_data.get("attempt_limit"), int)
            or isinstance(episode_data.get("attempt_limit"), bool)
            or not 0 <= episode_data["attempts_used"] <= episode_data["attempt_limit"]
            or episode_data.get("attempt_limit") != MAX_ATTEMPTS):
        return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE",
                "failure_codes": ["MALFORMED_PREPLAN_STATE"]}
    phases = {"PREPARED", "DISPATCH_STARTED", "CONTRACT_SHIP", "REQUIREMENT_RECHECK_REQUIRED"}
    invalid_ship = state.get("phase") == "CONTRACT_SHIP" and (
        not state.get("review_result_digest") or state.get("contract_review_status") != "CONTRACT_SHIP"
        or not state.get("decision_digest"))
    if state.get("phase") not in phases or invalid_ship:
        return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE", "failure_codes": ["INVALID_PREPLAN_STATE"]}
    state.setdefault("attempt", None)
    state.update({"ok": state.get("phase") == "CONTRACT_SHIP", "status": state.get("phase"),
                  "episode_path": str(episode / "episode.json"), "round_path": str(episode / "rounds" / f"{state['round']:03d}"),
                  "state_digest": _digest(state_path), "attempts_used": episode_data["attempts_used"],
                  "attempt_limit": episode_data["attempt_limit"]})
    if state.get("phase") == "REQUIREMENT_RECHECK_REQUIRED":
        state.update({"failure_codes": ["REQUIREMENT_RECHECK_REQUIRED"],
                      "next_action": "route requirement-recheck-handoff.json through requirement-clarifier",
                      "recheck_handoff_path": str(_root(requirement_dir) / "requirement-recheck-handoff.json")})
    preparation_failures = _preparation_chain_failures(
        requirement_dir,
        state.get("identity", {}),
        episode_created_at=episode_data.get("created_at"),
    )
    if preparation_failures:
        state.update({"ok": False, "status": "BLOCKED_STALE_PREPARATION",
                       "failure_codes": sorted(preparation_failures),
                       "next_action": "rerun prepare-contract-review before dispatch or Plan entry"})
        _sync_review_state_yaml(requirement_dir, state)
        return state
    if state.get("phase") == "CONTRACT_SHIP":
        ship_failures = _ship_artifact_chain_failures(requirement_dir, state, episode)
        if ship_failures:
            state.update({"ok": False, "status": "BLOCKED_INVALID_STATE",
                          "failure_codes": sorted(ship_failures),
                          "next_action": "replay apply-contract-review from complete persisted round artifacts"})
            _sync_review_state_yaml(requirement_dir, state)
            return state
    try:
        current_identity = {"requirement_hash": requirement_hash(requirement_dir),
                            "contract_digest": _digest(requirement_dir / "evaluation" / "contract.md"),
                            "obligations_digest": _obligations(requirement_dir)[2], "policy_digest": policy_digest(),
                            "agent_config_digests": _role_config_digests(requirement_dir, state.get("identity", {}).get("roles", [])),
                            **_package_freshness_identity(requirement_dir)}
        stale = [key for key, value in current_identity.items() if state.get("identity", {}).get(key) != value]
    except (ValueError, OSError):
        stale = ["required_input"]
    if stale:
        state.update({"ok": False, "status": "BLOCKED_STALE_REVIEW", "failure_codes": ["STALE_REVIEW_IDENTITY"],
                      "stale_identity_fields": stale, "next_action": "prepare-contract-review"})
    if state.get("ok") is True:
        state["evaluation_contract_status"] = "CONTRACT_SHIP"
        state["freshness_snapshot"] = current_freshness_snapshot(requirement_dir, state)
        state["next_action"] = "none"
    _sync_review_state_yaml(requirement_dir, state)
    return state


def record_invocation(requirement_dir: Path, role: str, task_id: str) -> dict:
    current = status(requirement_dir)
    if current.get("phase") != "DISPATCH_STARTED":
        return {**current, "ok": False, "failure_codes": ["ROUND_NOT_ACCEPTING_INVOCATIONS"]}
    transition_failure = _transition_failure(current, "DISPATCH_STARTED")
    if transition_failure is not None:
        return transition_failure
    if not isinstance(task_id, str) or not task_id.strip():
        return {**current, "ok": False, "failure_codes": ["INVALID_TASK_ID"]}
    round_dir = Path(current["round_path"])
    manifest = json.loads((round_dir / "dispatch-manifest.json").read_text())
    if role != "reviewer" or manifest.get("dispatch_order") != ["reviewer"]:
        return {**current, "ok": False, "failure_codes": ["INVOCATION_ROLE_NOT_ALLOWLISTED"]}
    invocation_input = round_dir / "input.json"
    target = round_dir / "invocations" / f"{role}.json"
    try:
        _assert_preplan_path(target, _root(requirement_dir))
    except ValueError:
        return {**current, "ok": False, "status": "BLOCKED_UNSAFE_STATE",
                "failure_codes": ["UNSAFE_PERSISTENCE_PATH"],
                "next_action": "remove symlinked invocation paths and retry the current scheduled actor"}
    if target.exists() or target.is_symlink():
        return {**current, "ok": False, "failure_codes": ["INVOCATION_ALREADY_RECORDED"]}
    record = {"schema_version": SCHEMA, "task_id": task_id.strip(), "registered_role": role,
              "agent_config_digest": manifest["identity"]["agent_config_digests"][role],
              "episode_id": current["episode_id"], "round_number": current["round"],
              "attempt_number": current["attempt"], "input_path": str(invocation_input),
              "input_digest": _digest(invocation_input),
              "result_path": str(round_dir / manifest["result_paths"][role])}
    try:
        _atomic(target, record, root=_root(requirement_dir), exclusive=True)
    except ValueError:
        return {**current, "ok": False, "status": "BLOCKED_UNSAFE_STATE",
                "failure_codes": ["UNSAFE_PERSISTENCE_PATH"],
                "next_action": "remove symlinked invocation paths and retry the current scheduled actor"}
    _sync_review_state_yaml(requirement_dir, current)
    return {**current, "ok": True, "invocation": record}


def retry_round(requirement_dir: Path, *, reason: str) -> dict:
    current = status(requirement_dir)
    if current.get("phase") != "DISPATCH_STARTED":
        return {**current, "ok": False, "failure_codes": ["RETRY_REQUIRES_DISPATCH_STARTED"],
                "next_action": current.get("next_action", "follow the current typed recovery action")}
    transition_failure = _transition_failure(current, "DISPATCH_STARTED")
    if transition_failure is not None:
        return transition_failure
    try:
        typed_reason = UnusableReviewReason(reason)
    except ValueError:
        return {**current, "ok": False, "failure_codes": ["INVALID_RETRY_REASON"],
                "allowed_retry_reasons": sorted(item.value for item in UnusableReviewReason),
                "next_action": "retry-contract-review with one allowed_retry_reasons value"}
    episode_path = Path(current["episode_path"])
    episode = json.loads(episode_path.read_text())
    if episode["attempts_used"] >= episode["attempt_limit"]:
        return {**current, "ok": False, "status": "BLOCKED_ATTEMPTS_EXHAUSTED",
                "failure_codes": ["ATTEMPTS_EXHAUSTED"], "next_action": "resume-contract-review --authorization-file <path>"}
    old_round = Path(current["round_path"])
    _ensure_json(old_round / "decision.json", {
        "schema_version": SCHEMA,
        "status": "SUPERSEDED_UNUSABLE_RESULT",
        "failure_classification": UNUSABLE_REVIEW_CLASSIFICATIONS[typed_reason],
        "failure_code": typed_reason.value,
        "superseded_by_round": current["round"] + 1,
    }, root=_root(requirement_dir))
    new_number = current["round"] + 1
    new_round = old_round.parent / f"{new_number:03d}"
    identity = current["identity"]
    manifest = {"schema_version": SCHEMA, "episode_id": current["episode_id"], "round": new_number,
                "attempt": None, "identity": identity,
                "dispatch_order": [r for r in identity["roles"] if r != "reviewer"] + ["reviewer"],
                "result_paths": {role: f"results/{role}.json" for role in identity["roles"]},
                "predecessor_round": current["round"], "redispatch_reason": typed_reason.value,
                "redispatch_classification": UNUSABLE_REVIEW_CLASSIFICATIONS[typed_reason], "carry_forward": []}
    _ensure_json(new_round / "input.json", identity, root=_root(requirement_dir))
    _ensure_json(new_round / "dispatch-manifest.json", manifest, root=_root(requirement_dir))
    episode["phase"] = "PREPARED"
    _atomic(episode_path, episode, root=_root(requirement_dir))
    state_path = _root(requirement_dir) / "state.json"
    state = json.loads(state_path.read_text())
    state.update({"round": new_number, "phase": "PREPARED", "attempt": None, "dispatch_certainty": "not_started"})
    _atomic(state_path, state, root=_root(requirement_dir))
    return status(requirement_dir)


def persist_result(requirement_dir: Path, role: str, source: Path, *, task_id: str | None = None,
                   external_result_digest: str | None = None) -> dict:
    current = status(requirement_dir)
    if current.get("phase") != "DISPATCH_STARTED":
        return {**current, "ok": False, "failure_codes": ["ROUND_NOT_ACCEPTING_RESULTS"]}
    transition_failure = _transition_failure(current, "DISPATCH_STARTED")
    if transition_failure is not None:
        return transition_failure
    round_dir = Path(current["round_path"])
    manifest = json.loads((round_dir / "dispatch-manifest.json").read_text())
    relative = manifest.get("result_paths", {}).get(role) if role == "reviewer" else None
    if not relative:
        return {**current, "ok": False, "failure_codes": ["RESULT_ROLE_NOT_ALLOWLISTED"]}
    target = (round_dir / relative).resolve(strict=False)
    try:
        target.relative_to(round_dir.resolve())
    except ValueError:
        return {**current, "ok": False, "failure_codes": ["UNSAFE_PERSISTENCE_PATH"]}
    protected = {requirement_dir / "requirements.md", requirement_dir / "evaluation" / "contract.md"}
    if target in {item.resolve() for item in protected} or target.is_symlink():
        return {**current, "ok": False, "failure_codes": ["UNSAFE_PERSISTENCE_PATH"]}
    if target.exists():
        return {**current, "ok": False, "failure_codes": ["RESULT_ALREADY_PERSISTED"]}
    if not source.is_file() or source.is_symlink():
        return {**current, "ok": False, "failure_codes": ["INVALID_RESULT_SOURCE"]}
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {**current, "ok": False, "failure_codes": ["MALFORMED_REVIEW_ENVELOPE"]}
    if not isinstance(payload, dict):
        return {**current, "ok": False, "failure_codes": ["MALFORMED_REVIEW_ENVELOPE"]}
    invocation_path = round_dir / "invocations" / f"{role}.json"
    if not invocation_path.is_file() or invocation_path.is_symlink():
        return {**current, "ok": False, "failure_codes": ["MISSING_INVOCATION_RECORD"]}
    invocation = json.loads(invocation_path.read_text())
    if invocation.get("task_id") != task_id:
        return {**current, "ok": False, "failure_codes": ["TASK_ID_MISMATCH"]}
    actual_digest = _digest(source)
    if external_result_digest != actual_digest:
        return {**current, "ok": False, "failure_codes": ["RESULT_DIGEST_MISMATCH"]}
    rows = extract_json_block((requirement_dir / "evaluation" / "contract.md").read_text(encoding="utf-8"))
    companions = [candidate for candidate in manifest["dispatch_order"] if candidate != "reviewer"]
    validation = validate_reviewer_envelope(payload, rows, manifest["identity"], companions)
    if not validation.ok:
        return {**current, "ok": False, "failure_codes": sorted(validation.failure_codes)}
    try:
        _exclusive_copy(source, target, root=_root(requirement_dir))
    except ValueError:
        return {**current, "ok": False, "status": "BLOCKED_UNSAFE_STATE",
                "failure_codes": ["UNSAFE_PERSISTENCE_PATH"]}
    _sync_review_state_yaml(requirement_dir, current)
    return {**current, "ok": True, "result_path": str(target), "result_digest": actual_digest, "task_id": task_id}


def recheck(requirement_dir: Path) -> dict:
    root = _root(requirement_dir)
    state_path = root / "state.json"
    try:
        transition = _validated_recheck_transition(requirement_dir)
    except (OSError, ValueError, json.JSONDecodeError):
        return {"ok": False, "status": "BLOCKED_INVALID_STATE", "phase": "BLOCKED_INVALID_STATE",
                "failure_codes": ["INVALID_RECHECK_TRANSITION"],
                "next_action": "repair or rehydrate the requirement-recheck transition",
                **_attempt_observability(requirement_dir)}
    if transition is None:
        current = status(requirement_dir)
        return {**current, "ok": False, "failure_codes": ["RECHECK_REVIEW_RESULT_REQUIRED"],
                "next_action": "persist and apply a validated REQUIREMENT_RECHECK_REQUIRED reviewer result"}
    try:
        _assert_preplan_path(state_path, root)
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {"ok": False, "status": "BLOCKED_INVALID_STATE", "phase": "BLOCKED_INVALID_STATE",
                "failure_codes": ["MALFORMED_PREPLAN_STATE"],
                "next_action": "repair or rehydrate the pre-Plan review state",
                **_attempt_observability(requirement_dir)}
    if (state.get("episode_id") != transition.get("episode_id") or state.get("round") != transition.get("round")
            or state.get("attempt") != transition.get("attempt")
            or state.get("phase") not in {"DISPATCH_STARTED", "REQUIREMENT_RECHECK_REQUIRED"}):
        return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE",
                "failure_codes": ["RECHECK_TRANSITION_STATE_MISMATCH"],
                "next_action": "repair or rehydrate the pre-Plan review state"}
    identity = state.get("identity", {})
    marker = {
        "schema_version": SCHEMA,
        "status": "REQUIREMENT_RECHECK_REQUIRED",
        "execution_stale": True,
        "prior_contract_ship_revoked": True,
        "episode_id": state.get("episode_id"),
        "round": state.get("round"),
        "attempt": state.get("attempt"),
        "requirement_hash": identity.get("requirement_hash"),
        "contract_digest": identity.get("contract_digest"),
        "review_result_digest": transition["review_result_digest"],
        "finding_ids": transition["finding_ids"],
        "requirement_impact": transition["requirement_impact"],
        "required_sequence": [
            "fresh_requirement_ship",
            "regenerate_contract",
            "regenerate_review_obligations",
            "full_contract_review_set",
        ],
    }
    # Commit the revocation marker before projecting the state transition. A crash
    # between these writes therefore still leaves durable fail-closed authority.
    handoff_path = root / "requirement-recheck-handoff.json"
    if handoff_path.exists() or handoff_path.is_symlink():
        try:
            if handoff_path.is_symlink() or json.loads(handoff_path.read_text(encoding="utf-8")) != marker:
                raise ValueError("contradictory handoff")
        except (OSError, ValueError, json.JSONDecodeError):
            return {**state, "ok": False, "status": "BLOCKED_INVALID_STATE",
                    "failure_codes": ["CONTRADICTORY_RECHECK_HANDOFF"],
                    "next_action": "repair or rehydrate the requirement-recheck handoff"}
    else:
        _atomic(handoff_path, marker, root=root, exclusive=True)
    state.update({"phase": "REQUIREMENT_RECHECK_REQUIRED",
                  "contract_review_status": "REVOKED_REQUIREMENT_RECHECK",
                  "execution_stale": True,
                  "review_result_digest": transition["review_result_digest"],
                  "recheck_handoff_digest": _digest(handoff_path)})
    state.pop("decision_digest", None)
    _atomic(state_path, state, root=root)
    return status(requirement_dir)


def resume(requirement_dir: Path, authorization_file: Path) -> dict:
    if not authorization_file.is_file() or authorization_file.is_symlink():
        return {"ok": False, "failure_codes": ["UNAUTHORIZED_RESUME"], "next_action": "provide explicit user authorization artifact"}
    try:
        authorization = json.loads(authorization_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"ok": False, "failure_codes": ["UNAUTHORIZED_RESUME"], "next_action": "provide explicit user authorization artifact"}
    old = status(requirement_dir)
    auth_digest = _digest(authorization_file)
    if old.get("resume_authorization_digest") == auth_digest:
        return old
    doc = read_requirement(requirement_dir)
    required = {
        "requirement_id": str(doc.frontmatter.get("requirement_id")),
        "predecessor_episode_id": old.get("episode_id"),
        "approved_by": "human",
        "scope": "resume exhausted pre-Plan evaluation-contract episode",
    }
    metadata = ("approved_at", "approval_source", "quoted_approval")
    if (not isinstance(authorization, dict)
            or any(authorization.get(key) != value for key, value in required.items())
            or any(not isinstance(authorization.get(key), str) or not authorization.get(key).strip() for key in metadata)):
        return {**old, "ok": False, "failure_codes": ["UNAUTHORIZED_RESUME"],
                "next_action": "provide exact human authorization for this exhausted episode"}
    if old.get("attempts_used") != old.get("attempt_limit"):
        return {**old, "ok": False, "failure_codes": ["EPISODE_NOT_EXHAUSTED"],
                "next_action": "continue the current bounded episode"}
    predecessor = old.get("episode_id")
    identity = old.get("identity")
    episode_id = hashlib.sha256(_stable({"identity": identity, "predecessor": predecessor, "authorization": auth_digest}).encode()).hexdigest()[:16]
    root = _root(requirement_dir)
    episode_dir = root / "episodes" / episode_id
    round_dir = episode_dir / "rounds" / "001"
    manifest = {"schema_version": SCHEMA, "episode_id": episode_id, "round": 1, "attempt": None,
                "identity": identity,
                "dispatch_order": [role for role in identity["roles"] if role != "reviewer"]
                + ["reviewer"],
                "result_paths": {role: f"results/{role}.json" for role in identity["roles"]},
                "carry_forward": []}
    _ensure_json(round_dir / "input.json", identity, root=root)
    _ensure_json(round_dir / "dispatch-manifest.json", manifest, root=root)
    resumed_episode = {"schema_version": SCHEMA, "episode_id": episode_id,
            "attempts_used": 0, "attempt_limit": MAX_ATTEMPTS, "phase": "PREPARED",
            "predecessor_episode_id": predecessor, "resume_authorization_digest": auth_digest,
            "created_at": datetime.now(timezone.utc).isoformat()}
    resumed_episode_path = episode_dir / "episode.json"
    if resumed_episode_path.exists():
        existing_resumed = json.loads(resumed_episode_path.read_text(encoding="utf-8"))
        resumed_episode["created_at"] = existing_resumed.get("created_at")
    _ensure_json(resumed_episode_path, resumed_episode, root=root)
    state = {"schema_version": SCHEMA, "episode_id": episode_id, "round": 1, "phase": "PREPARED",
             "identity": identity, "predecessor_episode_id": predecessor,
             "resume_authorization_digest": auth_digest}
    _atomic(root / "state.json", state, root=root)
    return status(requirement_dir)
