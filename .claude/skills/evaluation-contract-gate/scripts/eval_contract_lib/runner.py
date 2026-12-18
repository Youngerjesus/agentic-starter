from __future__ import annotations

from pathlib import Path
import hashlib
import importlib.util
import json
import subprocess
import time
from datetime import datetime
from typing import Any

from .contract import extract_json_block, finding_key
from .model import CORE_LENSES, METRIC_TYPES
from .requirement import read_requirement, requirement_hash


BRAKE_SCHEMA = "implementation-brake-evidence-v2"
BRAKE_VALIDATOR_PATH = ".claude/skills/implementation-brake/scripts/validate_evidence.py"
REVIEW_GUIDELINES_VALIDATOR_PATH = ".claude/skills/review-guidelines/scripts/validate_review_artifact.py"
REVIEW_GUIDELINES_PATH = ".claude/skills/review-guidelines/SKILL.md"

REQUIRED_EVALUATION_INPUTS = (
    "requirements",
    "evaluation_contract",
    "implementation_evidence",
    "git_status",
    "verification_output",
    "implementation_brake_evidence",
)
OPTIONAL_EVALUATION_INPUTS = ("review_guidelines_evidence", "artifact_paths")
MAX_EVALUATION_ROUNDS = 2
MAX_EVALUATOR_INVOCATIONS = 2
PLANNING_PREREQUISITE_TYPES = {
    "plan",
    "plan_handoff",
    "planning_snapshot",
    "implementation_plan",
    "design_handoff",
}
ALLOWED_DEPENDENCY_TYPES = set(REQUIRED_EVALUATION_INPUTS) | {
    "review_guidelines_evidence",
    "artifact",
}
SUPPLEMENTAL_SCHEMA = "evaluation-supplemental-artifact-v1"
SUPPLEMENTAL_PROVENANCE_CLASSES = {
    "USER_AUTHORITY",
    "ACCEPTED_REQUIREMENT",
    "META_DELEGATION",
    "REPOSITORY_EVIDENCE",
    "CANDIDATE_EVIDENCE",
    "EXTERNAL_EVIDENCE",
}


def round_dir(requirement_dir: Path, round_number: int) -> Path:
    return requirement_dir / "evaluation" / "runs" / f"{round_number:03d}"


def evaluator_invocation_dir(requirement_dir: Path) -> Path:
    return requirement_dir / "evaluation" / "runs" / "invocations"


def evaluator_invocation_usage(requirement_dir: Path) -> int:
    directory = evaluator_invocation_dir(requirement_dir)
    runs = requirement_dir / "evaluation" / "runs"
    _assert_confined_evaluation_path(requirement_dir, runs)
    if runs.exists() and (runs.is_symlink() or not runs.is_dir()):
        raise ValueError("evaluator invocation ledger is invalid")
    receipt_count = 0
    invocation_ids: set[int] = set()
    if directory.exists():
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("evaluator invocation ledger is invalid")
        for receipt in directory.iterdir():
            if receipt.is_symlink() or not receipt.is_file() or receipt.suffix != ".json":
                raise ValueError("evaluator invocation ledger is invalid")
            value = json.loads(receipt.read_text(encoding="utf-8"))
            if not isinstance(value, dict) or set(value) != {
                "schema_version", "invocation_id", "round", "attempt", "status", "started_at",
            } or value.get("schema_version") != "evaluation-invocation-receipt-v1" \
                    or value.get("status") != "RESERVED" \
                    or type(value.get("invocation_id")) is not int \
                    or not 1 <= value["invocation_id"] <= MAX_EVALUATOR_INVOCATIONS \
                    or type(value.get("round")) is not int \
                    or not 1 <= value["round"] <= MAX_EVALUATION_ROUNDS \
                    or type(value.get("attempt")) is not int \
                    or not 1 <= value["attempt"] <= MAX_EVALUATOR_INVOCATIONS \
                    or not isinstance(value.get("started_at"), str):
                raise ValueError("evaluator invocation ledger is invalid")
            if receipt.name != f"{value['invocation_id']:03d}.json" \
                    or value["invocation_id"] in invocation_ids:
                raise ValueError("evaluator invocation ledger is invalid")
            invocation_ids.add(value["invocation_id"])
            receipt_count += 1
    legacy_count = 0
    if runs.is_dir():
        for candidate in runs.iterdir():
            if not candidate.is_dir() or not candidate.name.isdigit():
                continue
            summary_path = candidate / "summary.json"
            if not summary_path.is_file() or summary_path.is_symlink():
                continue
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            if not isinstance(summary, dict):
                raise ValueError("evaluation summary is invalid")
            if "invocation_receipts" not in summary:
                attempts = summary.get("attempt_count")
                if type(attempts) is not int or attempts < 0:
                    raise ValueError("legacy evaluator invocation count is invalid")
                legacy_count += attempts
    return receipt_count + legacy_count


def reserve_evaluator_invocation(
    requirement_dir: Path, round_number: int, attempt_number: int
) -> Path | None:
    directory = evaluator_invocation_dir(requirement_dir)
    _assert_confined_evaluation_path(requirement_dir, directory)
    directory.mkdir(parents=True, exist_ok=True)
    for invocation_id in range(1, MAX_EVALUATOR_INVOCATIONS + 1):
        receipt = directory / f"{invocation_id:03d}.json"
        value = {
            "schema_version": "evaluation-invocation-receipt-v1",
            "invocation_id": invocation_id,
            "round": round_number,
            "attempt": attempt_number,
            "status": "RESERVED",
            "started_at": str(time.time_ns()),
        }
        try:
            with receipt.open("x", encoding="utf-8") as stream:
                json.dump(value, stream, sort_keys=True)
                stream.write("\n")
            return receipt
        except FileExistsError:
            continue
    return None


def _assert_confined_evaluation_path(requirement_dir: Path, path: Path) -> None:
    root = requirement_dir.absolute()
    target = path.absolute()
    try:
        relative = target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"UNSAFE_EVALUATION_PATH: {path}") from exc
    current = root
    if current.is_symlink():
        raise ValueError(f"UNSAFE_EVALUATION_PATH: {current}")
    for part in relative.parts:
        current = current / part
        if current.exists() and current.is_symlink():
            raise ValueError(f"UNSAFE_EVALUATION_PATH: {current}")
    try:
        target.resolve(strict=False).relative_to(root.resolve())
    except ValueError as exc:
        raise ValueError(f"UNSAFE_EVALUATION_PATH: {path}") from exc


def find_repo_root(path: Path) -> Path:
    for candidate in [path, *path.parents]:
        if (candidate / ".git").exists():
            return candidate
    return path.parents[1]


EXCERPT_MAX_LINES = 60
EXCERPT_MAX_BYTES = 4096
# Inputs whose content is tool output (logs, status, arbitrary artifacts); they get a bounded tail.
LOG_LIKE_INPUTS = {"verification_output", "git_status"}


def _file_stats(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    return len(data), len(data.splitlines())


def _tail_excerpt(path: Path) -> tuple[str, int, int]:
    data = path.read_bytes()
    total_lines = len(data.splitlines())
    tail = b"\n".join(data.splitlines()[-EXCERPT_MAX_LINES:])
    if len(tail) > EXCERPT_MAX_BYTES:
        tail = tail[-EXCERPT_MAX_BYTES:]
    return tail.decode("utf-8", errors="replace"), total_lines, len(data)


def write_round_input(requirement_dir: Path, round_number: int, inputs: dict[str, Path]) -> Path:
    """Write an index of the evaluation inputs: path, size, line count, and a bounded tail for logs.

    Artifact bodies are never embedded; the evaluator reads the listed files by range or grep.
    """
    directory = round_dir(requirement_dir, round_number)
    _assert_confined_evaluation_path(requirement_dir, directory / "input.md")
    directory.mkdir(parents=True, exist_ok=True)
    repo_root = find_repo_root(requirement_dir)

    def display(path: Path) -> str:
        try:
            return str(path.absolute().relative_to(repo_root.absolute()))
        except ValueError:
            return str(path)

    text = [
        "# Separated Evaluation Input",
        "",
        "Index of evaluation inputs. File bodies are not embedded; read each file by line range or grep.",
        "",
        "| name | path | bytes | lines |",
        "| --- | --- | --- | --- |",
    ]
    stats: dict[str, tuple[int, int]] = {}
    for name, path in inputs.items():
        stats[name] = _file_stats(path)
        text.append(f"| {name} | `{display(path)}` | {stats[name][0]} | {stats[name][1]} |")
    for name, path in inputs.items():
        if name not in LOG_LIKE_INPUTS and not name.startswith("artifact"):
            continue
        excerpt, total_lines, total_bytes = _tail_excerpt(path)
        text.extend([
            "",
            f"### {name} (tail excerpt of {total_lines} total lines / {total_bytes} total bytes; "
            f"read the file by range or grep for more)",
            "",
            "```text",
            excerpt,
            "```",
        ])
    output = directory / "input.md"
    output.write_text("\n".join(text) + "\n", encoding="utf-8")
    return output


def validate_inputs(inputs: dict[str, Path], *, required_names: list[str] | None = None) -> list[str]:
    missing = [name for name in required_names or [] if name not in inputs]
    missing.extend(name for name, path in inputs.items() if not path.exists())
    return missing


def validate_evaluation_dependency_graph(paths: list[Path]) -> list[str]:
    """Validate typed evaluation dependency manifests without text heuristics.

    Only JSON objects that opt into ``evaluation-dependency-manifest-v1`` are
    interpreted as dependency authority. Ordinary JSON evidence remains opaque.
    Artifact edges are resolved relative to the declaring manifest and traversed
    recursively, which prevents an allowed supplemental artifact from hiding a
    planning or unknown prerequisite in a nested manifest.
    """

    failures: set[str] = set()
    visited: set[Path] = set()

    def visit(path: Path) -> None:
        resolved = path.resolve(strict=False)
        if resolved in visited or not path.is_file() or path.is_symlink():
            return
        visited.add(resolved)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(payload, dict) or payload.get("schema_version") != "evaluation-dependency-manifest-v1":
            return
        if set(payload) != {"schema_version", "dependencies"} or not isinstance(payload.get("dependencies"), list):
            failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
            return
        for dependency in payload["dependencies"]:
            if not isinstance(dependency, dict) or not isinstance(dependency.get("type"), str):
                failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
                continue
            dependency_type = dependency["type"]
            if dependency_type in PLANNING_PREREQUISITE_TYPES:
                failures.add("FORBIDDEN_PLANNING_DEPENDENCY")
                continue
            if dependency_type not in ALLOWED_DEPENDENCY_TYPES:
                failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
                continue
            allowed_keys = {"type", "path"} if dependency_type == "artifact" else {"type"}
            if set(dependency) != allowed_keys:
                failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
                continue
            if dependency_type == "artifact":
                relative = dependency.get("path")
                if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
                    failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
                    continue
                child = path.parent / relative
                try:
                    child.resolve(strict=False).relative_to(path.parent.resolve())
                except ValueError:
                    failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
                    continue
                if not child.is_file() or child.is_symlink():
                    failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
                    continue
                visit(child)

    for candidate in paths:
        visit(candidate)
    return sorted(failures)


def _is_sha256(value: Any) -> bool:
    if not isinstance(value, str) or not value.startswith("sha256:"):
        return False
    raw = value.removeprefix("sha256:")
    return len(raw) == 64 and all(character in "0123456789abcdef" for character in raw)


def validate_supplemental_artifacts(paths: list[Path], requirement_id: str) -> list[str]:
    """Validate closed, recursively bound acceptance-evidence artifacts."""

    failures: set[str] = set()

    def validate_provenance(value: Any) -> None:
        if not isinstance(value, dict) or set(value) != {
            "provenance_class", "source_ref", "observed_at", "lineage_id", "precedes_candidate",
        }:
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
            return
        provenance_class = value.get("provenance_class")
        if provenance_class in PLANNING_PREREQUISITE_TYPES:
            failures.add("FORBIDDEN_PLANNING_DEPENDENCY")
        elif provenance_class not in SUPPLEMENTAL_PROVENANCE_CLASSES:
            failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
        if not all(isinstance(value.get(name), str) and value[name].strip() for name in (
            "source_ref", "observed_at", "lineage_id",
        )) or not isinstance(value.get("precedes_candidate"), bool):
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
            return
        try:
            parsed = datetime.fromisoformat(value["observed_at"].replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError
        except ValueError:
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")

    def visit(path: Path, root: Path, visiting: set[Path], visited: set[Path]) -> None:
        resolved = path.resolve(strict=False)
        if resolved in visiting:
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
            return
        if resolved in visited:
            return
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
            return
        if path.is_symlink() or not path.is_file():
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
            return
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
            return
        if not isinstance(value, dict) or set(value) != {
            "schema_version", "artifact_id", "requirement_id", "acceptance_criteria",
            "evidence", "dependencies", "provenance",
        } or value.get("schema_version") != SUPPLEMENTAL_SCHEMA:
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
            return
        if (
            not isinstance(value.get("artifact_id"), str)
            or not value["artifact_id"].strip()
            or value.get("requirement_id") != requirement_id
            or not isinstance(value.get("acceptance_criteria"), list)
            or not value["acceptance_criteria"]
            or any(not isinstance(item, str) or not item.strip() for item in value["acceptance_criteria"])
            or len(set(value["acceptance_criteria"])) != len(value["acceptance_criteria"])
        ):
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
        evidence = value.get("evidence")
        if not isinstance(evidence, dict) or set(evidence) != {"media_type", "sha256", "content"}:
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
        elif (
            not isinstance(evidence.get("media_type"), str)
            or not evidence["media_type"].strip()
            or not isinstance(evidence.get("content"), str)
            or not _is_sha256(evidence.get("sha256"))
            or evidence["sha256"] != "sha256:" + hashlib.sha256(evidence["content"].encode()).hexdigest()
        ):
            failures.add("STALE_SUPPLEMENTAL_ARTIFACT")
        validate_provenance(value.get("provenance"))
        dependencies = value.get("dependencies")
        if not isinstance(dependencies, list):
            failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
            return
        visiting.add(resolved)
        for dependency in dependencies:
            if not isinstance(dependency, dict) or set(dependency) != {"type", "path", "sha256", "provenance"}:
                failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
                continue
            dependency_type = dependency.get("type")
            if dependency_type in PLANNING_PREREQUISITE_TYPES:
                failures.add("FORBIDDEN_PLANNING_DEPENDENCY")
                continue
            if dependency_type != "acceptance_evidence":
                failures.add("UNKNOWN_EVALUATION_PREREQUISITE")
                continue
            relative = dependency.get("path")
            if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
                failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
                continue
            child = path.parent / relative
            if not _is_sha256(dependency.get("sha256")):
                failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
                continue
            if child.is_symlink() or not child.is_file():
                failures.add("INVALID_SUPPLEMENTAL_ARTIFACT")
                continue
            if dependency["sha256"] != "sha256:" + hashlib.sha256(child.read_bytes()).hexdigest():
                failures.add("STALE_SUPPLEMENTAL_ARTIFACT")
                continue
            validate_provenance(dependency.get("provenance"))
            visit(child, root, visiting, visited)
        visiting.remove(resolved)
        visited.add(resolved)

    for candidate in paths:
        visit(candidate, candidate.parent, set(), set())
    return sorted(failures)


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def repository_contract_path(requirement_dir: Path, relative_path: str) -> Path:
    candidates = [find_repo_root(requirement_dir), *Path(__file__).resolve().parents]
    for candidate in candidates:
        path = candidate / relative_path
        if path.is_file() and not path.is_symlink():
            return path
    raise OSError(f"repository contract is unavailable: {relative_path}")


def validate_implementation_brake_evidence(
    requirement_dir: Path,
    evidence_path: Path,
    bound_inputs: dict[str, Path],
) -> list[str]:
    required_inputs = {
        "implementation_evidence",
        "git_status",
        "verification_output",
        "review_request",
        "review_result",
    }
    try:
        if set(bound_inputs) != required_inputs:
            raise ValueError("implementation-brake bindings are incomplete")
        validator_path = repository_contract_path(requirement_dir, BRAKE_VALIDATOR_PATH)
        spec = importlib.util.spec_from_file_location(
            f"_implementation_brake_validator_{time.time_ns()}",
            validator_path,
        )
        if spec is None or spec.loader is None:
            raise ImportError("implementation-brake validator cannot be loaded")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        validate_bundle = getattr(module, "validate_evidence_bundle")
        validate_bundle(
            evidence_path=evidence_path,
            requirement_path=requirement_dir / "requirements.md",
            implementation_evidence_path=bound_inputs["implementation_evidence"],
            git_status_path=bound_inputs["git_status"],
            verification_output_path=bound_inputs["verification_output"],
            review_request_path=bound_inputs["review_request"],
            review_result_path=bound_inputs["review_result"],
        )
    except Exception:
        return ["INVALID_IMPLEMENTATION_BRAKE_EVIDENCE"]
    return []


def validate_review_guidelines_evidence(
    requirement_dir: Path,
    result_path: Path,
    implementation_evidence_path: Path,
) -> list[str]:
    """Validate optional generic-review evidence through its canonical bundle API."""

    try:
        canonical_result = requirement_dir / "reviews" / "review-guidelines-result.json"
        canonical_request = requirement_dir / "reviews" / "review-guidelines-request.json"
        if result_path.resolve() != canonical_result.resolve():
            raise ValueError("review result is not at its canonical requirement-local path")
        if any(path.is_symlink() or not path.is_file() for path in (canonical_request, canonical_result)):
            raise ValueError("canonical review request/result is unavailable")

        validator_path = repository_contract_path(requirement_dir, REVIEW_GUIDELINES_VALIDATOR_PATH)
        spec = importlib.util.spec_from_file_location(
            f"_review_artifact_validator_{time.time_ns()}", validator_path
        )
        if spec is None or spec.loader is None:
            raise ImportError("review artifact validator cannot be loaded")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        guideline_path = repository_contract_path(requirement_dir, REVIEW_GUIDELINES_PATH)
        module.validate_result_bundle(
            result_path=canonical_result,
            request_path=canonical_request,
            requirement_dir=requirement_dir,
            target_path=implementation_evidence_path,
            guideline_path=guideline_path,
        )
    except Exception:
        return ["INVALID_REVIEW_GUIDELINES_EVIDENCE"]
    return []


def current_head(requirement_dir: Path) -> str:
    proc = run_git(requirement_dir, ["rev-parse", "HEAD"])
    return proc.stdout.strip() if proc.returncode == 0 else "UNKNOWN"


def run_git(requirement_dir: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=find_repo_root(requirement_dir),
        text=True,
        capture_output=True,
        check=False,
    )


def git_output(requirement_dir: Path, args: list[str]) -> str:
    proc = run_git(requirement_dir, args)
    return proc.stdout if proc.returncode == 0 else ""


def ignored_runtime_prefixes(requirement_dir: Path) -> list[str]:
    try:
        rel = requirement_dir.relative_to(find_repo_root(requirement_dir)).as_posix()
    except ValueError:
        rel = requirement_dir.as_posix()
    return [f"{rel}/evaluation/runs/", f"{rel}/evaluation/status.md"]


def keep_git_status_line(requirement_dir: Path, line: str) -> bool:
    path = line[3:] if line.startswith("?? ") else line[3:].strip() if len(line) > 3 else ""
    return not any(path.startswith(prefix) for prefix in ignored_runtime_prefixes(requirement_dir))


def normalized_git_status(requirement_dir: Path) -> str:
    raw = git_output(requirement_dir, ["status", "--porcelain=v1", "--untracked-files=all"])
    return "\n".join(line for line in raw.splitlines() if keep_git_status_line(requirement_dir, line))


def untracked_file_digests(requirement_dir: Path, status: str) -> list[dict[str, Any]]:
    root = find_repo_root(requirement_dir)
    rows: list[dict[str, Any]] = []
    for line in status.splitlines():
        if not line.startswith("?? "):
            continue
        rel = line[3:]
        path = root / rel
        if path.is_file():
            rows.append({"path": rel, "sha256": file_digest(path), "size": path.stat().st_size})
    return sorted(rows, key=lambda item: item["path"])


def stable_digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def git_state(requirement_dir: Path) -> dict[str, Any]:
    status = normalized_git_status(requirement_dir)
    return {
        "head": current_head(requirement_dir),
        "status_porcelain_v1": status,
        "staged_diff": git_output(requirement_dir, ["diff", "--cached", "--binary", "--full-index"]),
        "unstaged_diff": git_output(requirement_dir, ["diff", "--binary", "--full-index"]),
        "untracked_files": untracked_file_digests(requirement_dir, status),
    }


def artifact_fingerprints(repo_root: Path, named_paths: dict[str, Path]) -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "path": str(path),
            "repo_relative_path": str(path.relative_to(repo_root)) if path.is_relative_to(repo_root) else None,
            "file_type": path.suffix.lstrip(".") or "none",
            "sha256": file_digest(path),
            "size": path.stat().st_size,
        }
        for name, path in sorted(named_paths.items())
        if path.exists()
    ]


def round_fingerprints(
    requirement_dir: Path,
    inputs: dict[str, Path],
    *,
    runtime_artifacts: dict[str, Path] | None = None,
    summary_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    repo_root = find_repo_root(requirement_dir)
    artifacts = artifact_fingerprints(repo_root, {**inputs, **(runtime_artifacts or {})})
    contract = requirement_dir / "evaluation" / "contract.md"
    state = git_state(requirement_dir)
    freshness = {
        "git_head": current_head(requirement_dir),
        "git_state": state,
        "git_state_digest": stable_digest(state),
        "requirements_semantic_hash": requirement_hash(requirement_dir),
        "evaluation_contract_sha256": file_digest(contract),
        "artifacts": artifacts,
        "verification_evidence_digest": stable_digest(artifacts),
    }
    if summary_metadata is not None:
        freshness["runner_summary_digest"] = stable_digest(summary_metadata)
    return freshness


def summary_metadata(summary: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in summary.items() if key != "freshness"}


def stale_fingerprint_failures(requirement_dir: Path, summary: dict[str, Any]) -> list[str]:
    expected = summary.get("freshness", {})
    failures: list[str] = []
    if expected.get("git_head") != current_head(requirement_dir):
        failures.append("STALE_EVALUATION_PASS")
    if expected.get("git_state_digest") != stable_digest(git_state(requirement_dir)):
        failures.append("STALE_EVALUATION_PASS")
    if expected.get("requirements_semantic_hash") != requirement_hash(requirement_dir):
        failures.append("STALE_EVALUATION_PASS")
    contract = requirement_dir / "evaluation" / "contract.md"
    if not contract.exists() or expected.get("evaluation_contract_sha256") != file_digest(contract):
        failures.append("STALE_EVALUATION_PASS")
    for item in expected.get("artifacts", []):
        path = Path(str(item.get("path", "")))
        if not path.exists() or item.get("sha256") != file_digest(path):
            failures.append("STALE_EVALUATION_PASS")
    if expected.get("runner_summary_digest") != stable_digest(summary_metadata(summary)):
        failures.append("STALE_EVALUATION_PASS")
    return sorted(set(failures))


def parse_jsonl(path: Path) -> tuple[bool, int]:
    if not path.exists():
        return False, 0
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        json.loads(line)
        count += 1
    return count > 0, count


def parse_result(path: Path) -> dict[str, Any]:
    rows = extract_json_block(path.read_text(encoding="utf-8"))
    if isinstance(rows, list):
        raise ValueError("result JSON must be an object")
    return rows


def extract_result_object(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    start = text.find("```json")
    if start == -1:
        raise ValueError("missing result json")
    block_start = text.find("\n", start)
    end = text.find("```", block_start + 1)
    payload = json.loads(text[block_start + 1 : end])
    if not isinstance(payload, dict):
        raise ValueError("result JSON must be an object")
    return payload


def metric_status_failures(metric_results: Any) -> tuple[set[str], bool]:
    nonpass = False
    if isinstance(metric_results, dict):
        covered = set(metric_results)
        for value in metric_results.values():
            if not isinstance(value, dict) or value.get("status") != "PASS":
                nonpass = True
        return covered, nonpass
    covered: set[str] = set()
    if isinstance(metric_results, list):
        for item in metric_results:
            if not isinstance(item, dict):
                nonpass = True
                continue
            covered.add(item.get("metric_type"))
            if item.get("status") != "PASS":
                nonpass = True
        return covered, nonpass
    return set(), True


def validate_review_result(payload: dict[str, Any], *, subagents_required: bool = False) -> list[str]:
    failures: list[str] = []
    verdict = payload.get("verdict")
    if verdict not in {"PASS", "FIX_BEFORE_SHIP", "BLOCKED"}:
        failures.append("MALFORMED_RESULT")
    metric_results = payload.get("metric_results", [])
    covered, has_nonpass_metric = metric_status_failures(metric_results)
    if set(CORE_LENSES) - covered:
        failures.append("MISSING_METRIC")
    if has_nonpass_metric:
        failures.append("METRIC_RESULT_NOT_PASS")
    critical = [
        item
        for item in payload.get("findings", [])
        if str(item.get("severity", "")).upper() == "CRITICAL"
    ]
    for item in critical:
        try:
            finding_key(item)
        except ValueError:
            failures.append("MISSING_FINDING_IDENTITY")
    if verdict == "PASS" and critical:
        failures.append("CONFLICTS_WITH_REQUIREMENTS")
    subagents_used = payload.get("subagents_used", [])
    if subagents_required or payload.get("subagents_required") is True or subagents_used != []:
        failures.append("SUBAGENT_REQUIRED_UNAVAILABLE")
    return failures


def _read_only_sandbox_settings(cwd: Path) -> str:
    """Inline ``--settings`` JSON: OS-sandboxed read-only Bash for one evaluator run rooted at ``cwd``."""
    return json.dumps({
        "sandbox": {
            "enabled": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
            "filesystem": {"denyWrite": [str(Path(cwd).resolve())]},
            "network": {"allowedDomains": []},
        },
        "permissions": {"deny": ["Edit", "Write", "NotebookEdit"]},
    }, separators=(",", ":"))


def run_review(
    *,
    requirement_dir: Path,
    implementation_evidence: Path,
    git_status: Path | None = None,
    verification_output: Path | None = None,
    review_guidelines_evidence: Path | None = None,
    implementation_brake_evidence: Path | None = None,
    artifact_paths: list[Path] | None = None,
    claude_bin: Path,
    round_number: int,
    timeout_ms: int,
    max_attempts: int = 2,
) -> dict[str, Any]:
    if round_number < 1 or round_number > MAX_EVALUATION_ROUNDS:
        return {
            "runner_status": "BLOCKED",
            "failure_codes": ["REVIEW_ROUND_LIMIT_EXCEEDED"],
            "round": round_number,
            "max_rounds": MAX_EVALUATION_ROUNDS,
        }
    if type(max_attempts) is not int or max_attempts < 1:
        return {
            "runner_status": "BLOCKED",
            "failure_codes": ["INVALID_MAX_ATTEMPTS"],
            "round": round_number,
        }
    try:
        used_invocations = evaluator_invocation_usage(requirement_dir)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {
            "runner_status": "BLOCKED",
            "failure_codes": ["EVALUATOR_INVOCATION_LEDGER_INVALID"],
            "round": round_number,
        }
    remaining_invocations = MAX_EVALUATOR_INVOCATIONS - used_invocations
    if max_attempts > remaining_invocations:
        return {
            "runner_status": "BLOCKED",
            "failure_codes": ["EVALUATOR_INVOCATION_BUDGET_EXCEEDED"],
            "round": round_number,
            "used_invocations": used_invocations,
            "remaining_invocations": max(0, remaining_invocations),
        }
    inputs = {
        "requirements": requirement_dir / "requirements.md",
        "evaluation_contract": requirement_dir / "evaluation" / "contract.md",
        "implementation_evidence": implementation_evidence,
    }
    if git_status is not None:
        inputs["git_status"] = git_status
    if verification_output is not None:
        inputs["verification_output"] = verification_output
    if review_guidelines_evidence is not None:
        inputs["review_guidelines_evidence"] = review_guidelines_evidence
    if implementation_brake_evidence is not None:
        inputs["implementation_brake_evidence"] = implementation_brake_evidence
    for index, path in enumerate(artifact_paths or []):
        inputs[f"artifact_paths[{index}]"] = path
    missing = validate_inputs(
        inputs,
        required_names=[
            "git_status", "verification_output", "implementation_brake_evidence",
        ],
    )
    if missing:
        return {"runner_status": "BLOCKED", "failure_codes": ["MISSING_INPUT"], "missing_inputs": missing}
    supplemental_failures = validate_supplemental_artifacts(
        artifact_paths or [], requirement_dir.name
    )
    if supplemental_failures:
        return {"runner_status": "BLOCKED", "failure_codes": supplemental_failures}
    review_request_path: Path | None = None
    if review_guidelines_evidence is not None:
        review_failures = validate_review_guidelines_evidence(
            requirement_dir, review_guidelines_evidence, implementation_evidence
        )
        if review_failures:
            return {"runner_status": "BLOCKED", "failure_codes": review_failures}
        review_request_path = requirement_dir / "reviews" / "review-guidelines-request.json"
    brake_bound_inputs = {
        "implementation_evidence": inputs["implementation_evidence"],
        "git_status": inputs["git_status"],
        "verification_output": inputs["verification_output"],
        "review_request": requirement_dir / "reviews" / "implementation-brake-request.json",
        "review_result": requirement_dir / "reviews" / "implementation-brake-result.json",
    }
    dependency_failures = validate_evaluation_dependency_graph(
        [*inputs.values(), *brake_bound_inputs.values()]
    )
    if dependency_failures:
        return {"runner_status": "BLOCKED", "failure_codes": dependency_failures}
    brake_failures = validate_implementation_brake_evidence(
        requirement_dir,
        inputs["implementation_brake_evidence"],
        brake_bound_inputs,
    )
    if brake_failures:
        return {"runner_status": "BLOCKED", "failure_codes": brake_failures}
    input_path = write_round_input(requirement_dir, round_number, inputs)
    directory = input_path.parent
    result_path = directory / "result.md"
    jsonl_path = directory / "claude.jsonl"
    _assert_confined_evaluation_path(requirement_dir, result_path)
    _assert_confined_evaluation_path(requirement_dir, jsonl_path)
    started = time.time()
    prompt = (
        "Run a separated evaluation review using the input file below. "
        "Act as one leaf Reviewer: do not delegate, spawn agents, or modify files. "
        "The input file is an index of paths with sizes and line counts, not the artifact bodies. "
        "Read the requirement and evaluation contract in full (they are small); read large logs and artifacts by line range, tail, or grep with the read-only Read/Grep tools. "
        "Return only Markdown as your final answer; the parent runner writes that answer to the result file. "
        "Do not fail the current round because result.md or summary.json is absent while you are reasoning: result.md is created from your final answer and summary.json is created by the parent runner after you exit. "
        "The Markdown must contain exactly one fenced json object with keys: "
        "verdict, findings, metric_results, subagents_used. "
        "Allowed verdicts are PASS, FIX_BEFORE_SHIP, and BLOCKED; never use FAIL. "
        "Use verdict PASS only when the smoke evidence is sufficient. "
        "metric_results must include CONTRACT, EVIDENCE, BEHAVIOR, REGRESSION, QUALITY, and ANTI_GAMING with status PASS (plus any other lens the contract selects).\n\n"
        f"Input file: {input_path}\n"
        f"Result file: {result_path}\n"
    )
    run_cwd = find_repo_root(requirement_dir)
    command = [
        str(claude_bin),
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--disallowedTools",
        "Edit",
        "Write",
        "NotebookEdit",
        "Agent",
        "--permission-mode",
        "dontAsk",
        # Sandboxed Bash auto-runs (tests can run) but cannot write the workspace or reach the
        # network; without a sandbox Bash falls back to a prompt that dontAsk denies (fails closed).
        "--setting-sources",
        "",
        "--settings",
        _read_only_sandbox_settings(run_cwd),
        "--no-session-persistence",
    ]
    attempts: list[dict[str, Any]] = []
    failures: list[str] = []
    payload: dict[str, Any] = {}
    proc = None
    ended = started
    previous_stdout: str | None = None
    invocation_receipts: list[Path] = []
    for attempt in range(1, max_attempts + 1):
        receipt = reserve_evaluator_invocation(requirement_dir, round_number, attempt)
        if receipt is None:
            failures = ["EVALUATOR_INVOCATION_BUDGET_EXCEEDED"]
            break
        invocation_receipts.append(receipt)
        result_path.unlink(missing_ok=True)
        jsonl_path.unlink(missing_ok=True)
        attempt_started = time.time()
        timed_out = False
        stdout = ""
        stderr = ""
        try:
            proc = subprocess.run(
                command,
                cwd=run_cwd,
                text=True,
                input=prompt,
                capture_output=True,
                timeout=timeout_ms / 1000,
                check=False,
            )
            stdout = proc.stdout or ""
            stderr = proc.stderr or ""
        except subprocess.TimeoutExpired as exc:
            proc = None
            timed_out = True
            stdout = exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode(errors="replace")
            stderr = exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode(errors="replace")
        ended = time.time()
        jsonl_path.write_text(stdout, encoding="utf-8")
        final_text = final_result_text(stdout)
        if final_text is not None:
            result_path.write_text(final_text, encoding="utf-8")
        failures = collect_failures(result_path, jsonl_path, timed_out)
        if proc is not None and proc.returncode != 0:
            failures.append("CLAUDE_NONZERO_EXIT")
        if attempt > 1 and previous_stdout == stdout and failures:
            failures.append("UNCHANGED_JSONL_OFFSET")
        previous_stdout = stdout
        if result_path.exists():
            try:
                payload = extract_result_object(result_path)
                failures.extend(validate_review_result(payload, subagents_required=False))
            except Exception:
                failures.append("MALFORMED_RESULT")
        attempts.append(
            {
                "attempt": attempt,
                "duration_ms": int((ended - attempt_started) * 1000),
                "failure_codes": sorted(set(failures)),
                "claude_exit_status": None if proc is None else proc.returncode,
                "claude_stderr": stderr[-4000:],
            }
        )
        if not failures:
            break
    runner_status = "PASS" if not failures else "BLOCKED"
    evaluator_verdict = payload.get("verdict")
    evaluation_status = "PASS" if runner_status == "PASS" and evaluator_verdict == "PASS" else "BLOCKED"
    if runner_status == "PASS" and evaluator_verdict != "PASS":
        failures.append("EVALUATOR_VERDICT_BLOCKED")
    runtime_artifacts = {
        "round_input": input_path,
        "round_result": result_path,
        "claude_jsonl": jsonl_path,
    }
    if review_request_path is not None:
        runtime_artifacts["review_guidelines_request"] = review_request_path
    summary = {
        "runner_status": runner_status,
        "evaluation_status": evaluation_status,
        "evaluator_verdict": evaluator_verdict,
        "command": command,
        "claude_exit_status": None if proc is None else proc.returncode,
        "claude_stderr": attempts[-1]["claude_stderr"] if attempts else "",
        "attempt_count": len(attempts),
        "invocation_receipts": [str(path) for path in invocation_receipts],
        "attempts": attempts,
        "jsonl_log_path": str(jsonl_path),
        "started_at": started,
        "ended_at": ended,
        "duration_ms": int((ended - started) * 1000),
        "stall_detected": any(code in failures for code in ["CLAUDE_TIMEOUT", "NO_JSONL_PROGRESS"]),
        "output_files": [str(path) for path in [input_path, result_path, jsonl_path] if path.exists()],
        "failure_codes": sorted(set(failures)),
    }
    summary["freshness"] = round_fingerprints(
        requirement_dir,
        inputs,
        runtime_artifacts=runtime_artifacts,
        summary_metadata=summary,
    )
    summary_path = directory / "summary.json"
    _assert_confined_evaluation_path(requirement_dir, summary_path)
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return summary


def final_result_text(stdout: str) -> str | None:
    """Return the final answer from a `claude -p --output-format stream-json` event stream."""
    text = None
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (
            isinstance(event, dict)
            and event.get("type") == "result"
            and event.get("subtype") == "success"
            and not event.get("is_error")
            and isinstance(event.get("result"), str)
        ):
            text = event["result"]
    return text


def collect_failures(result_path: Path, jsonl_path: Path, timed_out: bool) -> list[str]:
    failures: list[str] = []
    if timed_out:
        failures.append("CLAUDE_TIMEOUT")
    if not result_path.exists():
        failures.append("MISSING_RESULT_FILE")
    try:
        has_progress, _events = parse_jsonl(jsonl_path)
        if not has_progress:
            failures.append("NO_JSONL_PROGRESS")
    except json.JSONDecodeError:
        failures.append("MALFORMED_JSONL_LOG")
    if not jsonl_path.exists():
        failures.append("MISSING_JSONL_LOG")
    return failures


def critical_keys_for_payload(payload: dict[str, Any]) -> list[str]:
    keys: list[str] = []
    for item in payload.get("findings", []):
        if str(item.get("severity", "")).upper() != "CRITICAL":
            continue
        try:
            keys.append(finding_key(item))
        except ValueError:
            continue
    return keys


def previous_critical_keys(requirement_dir: Path, round_number: int) -> list[str]:
    keys: list[str] = []
    for previous in range(1, round_number):
        result = round_dir(requirement_dir, previous) / "result.md"
        if not result.exists():
            continue
        try:
            keys.extend(critical_keys_for_payload(extract_result_object(result)))
        except Exception:
            continue
    return keys


def summary_artifact_names(summary: dict[str, Any]) -> set[str]:
    return {str(item.get("name", "")) for item in summary.get("freshness", {}).get("artifacts", []) if isinstance(item, dict)}


def summary_artifact_paths(summary: dict[str, Any]) -> dict[str, Path]:
    return {
        str(item.get("name")): Path(str(item.get("path")))
        for item in summary.get("freshness", {}).get("artifacts", [])
        if isinstance(item, dict) and item.get("name") and item.get("path")
    }


def latest_completed_round(requirement_dir: Path) -> int | None:
    rounds_root = requirement_dir / "evaluation" / "runs"
    candidates = [
        int(path.name)
        for path in rounds_root.iterdir()
        if path.is_dir() and path.name.isdigit() and (path / "summary.json").is_file()
    ] if rounds_root.is_dir() else []
    return max(candidates) if candidates else None


def apply_result(requirement_dir: Path, round_number: int) -> dict[str, Any]:
    if round_number < 1 or round_number > MAX_EVALUATION_ROUNDS:
        return {
            "current_round": round_number,
            "latest_verdict": "BLOCKED",
            "closeout_allowed": False,
            "failure_codes": ["REVIEW_ROUND_LIMIT_EXCEEDED"],
            "next_action": "report_to_user",
        }
    directory = round_dir(requirement_dir, round_number)
    _assert_confined_evaluation_path(requirement_dir, directory / "result.md")
    payload = extract_result_object(directory / "result.md")
    failures = validate_review_result(payload, subagents_required=False)
    summary_path = directory / "summary.json"
    summary: dict[str, Any] = {}
    if summary_path.exists():
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        failures.extend(stale_fingerprint_failures(requirement_dir, summary))
        if (summary.get("runner_status") != "PASS" or summary.get("evaluation_status") != "PASS"
                or summary.get("evaluator_verdict") != "PASS" or summary.get("failure_codes") != []
                or summary.get("claude_exit_status") != 0):
            failures.append("EVALUATION_SUMMARY_NOT_PASS")
        artifact_paths = summary_artifact_paths(summary)
        required_brake_inputs = {
            name: artifact_paths[name]
            for name in (
                "implementation_evidence", "git_status", "verification_output",
            )
            if name in artifact_paths
        }
        brake_path = artifact_paths.get("implementation_brake_evidence")
        if brake_path is None or len(required_brake_inputs) != 3:
            failures.append("MISSING_IMPLEMENTATION_BRAKE_EVIDENCE")
        else:
            required_brake_inputs.update({
                "review_request": requirement_dir / "reviews" / "implementation-brake-request.json",
                "review_result": requirement_dir / "reviews" / "implementation-brake-result.json",
            })
            failures.extend(validate_implementation_brake_evidence(
                requirement_dir, brake_path, required_brake_inputs
            ))
    else:
        failures.append("MISSING_EVALUATION_SUMMARY")
        failures.append("MISSING_IMPLEMENTATION_BRAKE_EVIDENCE")
    if latest_completed_round(requirement_dir) != round_number:
        failures.append("SUPERSEDED_EVALUATION_ROUND")
    critical = [item for item in payload.get("findings", []) if str(item.get("severity", "")).upper() == "CRITICAL"]
    critical_keys: list[str] = []
    for item in critical:
        try:
            critical_keys.append(finding_key(item))
        except ValueError:
            pass
    if critical and not (directory / "repair_handoff.md").exists():
        failures.append("MISSING_REPAIR_HANDOFF")
    prior_critical_keys = previous_critical_keys(requirement_dir, round_number)
    if round_number > 1 and prior_critical_keys:
        names = summary_artifact_names(summary)
        if "implementation_brake_evidence" not in names:
            failures.append("MISSING_REVIEW_RERUN_EVIDENCE")
    repeated_keys = [key for key in critical_keys if key in prior_critical_keys]
    if repeated_keys:
        failures.append("REPEATED_CRITICAL_BLOCKED")
    latest_verdict = payload.get("verdict") if not failures else "BLOCKED"
    closeout_allowed = latest_verdict == "PASS" and not critical
    if repeated_keys:
        next_action = "report_to_user"
    elif critical:
        next_action = "repair_and_rerun_review"
    elif closeout_allowed:
        next_action = "closeout"
    else:
        next_action = "repair_or_rerun_evaluation"
    status = {
        "current_round": round_number,
        "latest_verdict": latest_verdict,
        "closeout_allowed": closeout_allowed,
        "blocking_findings": critical_keys,
        "repair_attempts_exhausted": bool(repeated_keys),
        "next_action": next_action,
        "non_critical_findings": [
            {
                "severity": item.get("severity"),
                "metric_row_id": item.get("metric_row_id"),
                "disposition": item.get("disposition", "record_only"),
                "round": round_number,
            }
            for item in payload.get("findings", [])
            if str(item.get("severity", "")).upper() != "CRITICAL"
        ],
        "failure_codes": sorted(set(failures)),
    }
    status_path = requirement_dir / "evaluation" / "status.md"
    _assert_confined_evaluation_path(requirement_dir, status_path)
    status_path.write_text(
        "# Evaluation Status\n\n```json\n" + json.dumps(status, indent=2, sort_keys=True) + "\n```\n",
        encoding="utf-8",
    )
    return status
