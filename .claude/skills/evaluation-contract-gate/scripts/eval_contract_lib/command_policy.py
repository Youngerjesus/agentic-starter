from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable
import hashlib
import json
import os
import subprocess


COMMAND_RECORD_SCHEMA = "evaluation-command-record-v1"
POLICY_DEPTH_ENV = "CLAUDE_EVAL_PREPLAN_COMMAND_DEPTH"
PRE_EPISODE_BASELINE = "PRE_EPISODE_BASELINE"
PREPARE = "PREPARE"


@dataclass(frozen=True)
class PolicyCommand:
    command_id: str
    argv: tuple[str, ...]
    cwd: str = "."
    timeout_seconds: int = 300
    output_limit: int = 1_000_000
    allowed_phases: tuple[str, ...] = (PRE_EPISODE_BASELINE, PREPARE)
    evidence_commands: tuple[str, ...] = ()
    source_paths: tuple[str, ...] = ()
    applicable_before_implementation: bool = True


COMMANDS = {
    "repository-verify": PolicyCommand(
        "repository-verify",
        ("scripts/verify",),
        evidence_commands=("scripts/verify",),
        source_paths=("scripts/verify",),
    ),
    "repository-verify-regression": PolicyCommand(
        "repository-verify-regression",
        ("scripts/verify", "--regression"),
        timeout_seconds=1800,
        allowed_phases=(),
        evidence_commands=("scripts/verify --regression",),
        source_paths=("scripts/verify",),
        applicable_before_implementation=False,
    ),
    "repository-verify-external": PolicyCommand(
        "repository-verify-external",
        ("scripts/verify", "--external"),
        timeout_seconds=7200,
        allowed_phases=(),
        evidence_commands=("scripts/verify --external",),
        source_paths=("scripts/verify",),
        applicable_before_implementation=False,
    ),
    "requirement-artifacts": PolicyCommand(
        "requirement-artifacts",
        (
            "python3",
            ".claude/skills/requirement-clarifier/scripts/requirement_artifacts.py",
            "--requirements-root",
            "requirements",
        ),
        evidence_commands=(
            "python3 .claude/skills/requirement-clarifier/scripts/requirement_artifacts.py "
            "--requirements-root requirements",
        ),
        source_paths=(".claude/skills/requirement-clarifier/scripts/requirement_artifacts.py",),
    ),
}


def _stable(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def policy_digest() -> str:
    value = {key: asdict(command) for key, command in sorted(COMMANDS.items())}
    return hashlib.sha256(_stable(value).encode()).hexdigest()


def _safe_repository_path(repository_root: Path, relative: str) -> Path:
    repository_root = repository_root.resolve()
    candidate = Path(relative)
    if candidate.is_absolute():
        raise ValueError("COMMAND_POLICY_REJECTED: policy path must be repository-relative")
    resolved = (repository_root / candidate).resolve()
    try:
        resolved.relative_to(repository_root)
    except ValueError as exc:
        raise ValueError("COMMAND_POLICY_REJECTED: policy path escapes repository") from exc
    return resolved


def path_digest(path: Path) -> str:
    if path.is_symlink() or not path.exists():
        raise ValueError(f"COMMAND_SOURCE_UNAVAILABLE: {path}")
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    if not path.is_dir():
        raise ValueError(f"COMMAND_SOURCE_UNAVAILABLE: {path}")
    rows: list[tuple[str, str]] = []
    for child in sorted(path.rglob("*")):
        if child.is_symlink():
            raise ValueError(f"COMMAND_SOURCE_UNAVAILABLE: {child}")
        if child.is_file():
            rows.append((child.relative_to(path).as_posix(), hashlib.sha256(child.read_bytes()).hexdigest()))
    return hashlib.sha256(_stable(rows).encode()).hexdigest()


def source_path_digests(command: PolicyCommand, repository_root: Path) -> dict[str, str]:
    return {
        relative: path_digest(_safe_repository_path(repository_root, relative))
        for relative in command.source_paths
    }


def resolve_evidence_commands(rows: Iterable[dict[str, Any]], *, phase: str = PREPARE) -> list[str]:
    aliases: dict[str, str] = {}
    for key, command in COMMANDS.items():
        if key != command.command_id or not command.argv or command.timeout_seconds <= 0 or command.output_limit <= 0:
            raise ValueError("COMMAND_POLICY_REJECTED: malformed code-owned command policy")
        for alias in command.evidence_commands:
            if not alias or alias in aliases:
                raise ValueError("COMMAND_POLICY_REJECTED: ambiguous evidence command mapping")
            aliases[alias] = command.command_id
    selected: set[str] = set()
    for row in rows:
        declared = row.get("evidence_producer_command")
        if not isinstance(declared, str) or declared not in aliases:
            raise ValueError("COMMAND_POLICY_REJECTED: contract command is not a typed policy entry")
        command_id = aliases[declared]
        command = COMMANDS[command_id]
        if not command.applicable_before_implementation:
            continue
        if phase not in command.allowed_phases:
            raise ValueError("COMMAND_POLICY_REJECTED: contract command is not allowed in this phase")
        selected.add(command_id)
    return sorted(selected)


def repository_identity(repository_root: Path, *, ignored_roots: Iterable[Path] = ()) -> dict[str, str]:
    repository_root = repository_root.resolve()
    head = subprocess.run(
        ("git", "rev-parse", "HEAD"), cwd=repository_root, text=True,
        capture_output=True, check=False, shell=False,
    )
    changed = subprocess.run(
        ("git", "ls-files", "-m", "-d", "-o", "--exclude-standard", "-z"), cwd=repository_root,
        capture_output=True, check=False, shell=False,
    )
    staged = subprocess.run(
        ("git", "diff", "--cached", "--name-only", "-z"), cwd=repository_root,
        capture_output=True, check=False, shell=False,
    )
    if head.returncode != 0 or changed.returncode != 0 or staged.returncode != 0:
        raise ValueError("REPOSITORY_IDENTITY_UNAVAILABLE")
    ignored: list[str] = []
    for root in ignored_roots:
        resolved = root.resolve()
        try:
            ignored.append(resolved.relative_to(repository_root).as_posix().rstrip("/") + "/")
        except ValueError:
            continue
    changed_paths = {item.decode("utf-8", "surrogateescape") for item in changed.stdout.split(b"\0") if item}
    staged_paths = {item.decode("utf-8", "surrogateescape") for item in staged.stdout.split(b"\0") if item}
    rows: list[tuple[str, str, str, int | None]] = []
    for relative in sorted(changed_paths | staged_paths):
        normalized_relative = relative.replace("\\", "/")
        if any(normalized_relative == prefix[:-1] or normalized_relative.startswith(prefix) for prefix in ignored):
            continue
        path = repository_root / relative
        membership = ("changed" if relative in changed_paths else "") + ("+staged" if relative in staged_paths else "")
        if path.is_symlink():
            content_digest = "SYMLINK:" + os.readlink(path)
            mode = None
        elif path.is_file():
            content_digest = hashlib.sha256(path.read_bytes()).hexdigest()
            mode = path.stat().st_mode & 0o777
        elif path.exists():
            content_digest = "NON_FILE"
            mode = path.stat().st_mode & 0o777
        else:
            content_digest = "MISSING"
            mode = None
        rows.append((normalized_relative, membership, content_digest, mode))
    return {
        "repository_head": head.stdout.strip(),
        "repository_status_digest": hashlib.sha256(_stable(rows).encode()).hexdigest(),
    }


def run_policy_command(command_id: str, repository_root: Path, *, phase: str = PREPARE) -> dict[str, Any]:
    if command_id not in COMMANDS:
        raise ValueError(f"COMMAND_POLICY_REJECTED: unknown command id {command_id!r}")
    command = COMMANDS[command_id]
    if (
        command.command_id != command_id
        or phase not in command.allowed_phases
        or not command.applicable_before_implementation
    ):
        raise ValueError(f"COMMAND_POLICY_REJECTED: command {command_id!r} is not allowed in {phase}")
    repository_root = repository_root.resolve()
    cwd = _safe_repository_path(repository_root, command.cwd)
    common: dict[str, Any] = {
        "schema_version": COMMAND_RECORD_SCHEMA,
        "command_id": command_id,
        "phase": phase,
        "argv": list(command.argv),
        "cwd": str(cwd),
        "timeout_seconds": command.timeout_seconds,
        "output_limit": command.output_limit,
        "shell": False,
        "policy_digest": policy_digest(),
    }
    try:
        common["source_path_digests"] = source_path_digests(command, repository_root)
    except ValueError as exc:
        output = str(exc)[: command.output_limit]
        return {
            **common,
            "source_path_digests": {},
            "status": "SOURCE_UNAVAILABLE",
            "exit_code": None,
            "signal": None,
            "output": output,
            "output_digest": hashlib.sha256(output.encode()).hexdigest(),
        }
    depth_text = os.environ.get(POLICY_DEPTH_ENV, "0")
    try:
        depth = int(depth_text)
    except ValueError:
        depth = 1
    if depth != 0:
        output = "nested pre-Plan command policy execution is forbidden"
        return {
            **common,
            "status": "REENTRANT_POLICY",
            "exit_code": None,
            "signal": None,
            "output": output,
            "output_digest": hashlib.sha256(output.encode()).hexdigest(),
        }
    if not cwd.is_dir():
        return {
            **common,
            "status": "MISSING_CWD",
            "exit_code": None,
            "signal": None,
            "output": "",
            "output_digest": hashlib.sha256(b"").hexdigest(),
        }
    try:
        environment = os.environ.copy()
        environment[POLICY_DEPTH_ENV] = "1"
        completed = subprocess.run(
            command.argv,
            cwd=cwd,
            shell=False,
            capture_output=True,
            timeout=command.timeout_seconds,
            env=environment,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout or b""
        stderr = exc.stderr or b""
        if isinstance(stdout, str):
            stdout = stdout.encode()
        if isinstance(stderr, str):
            stderr = stderr.encode()
        output = (stdout + stderr)[: command.output_limit].decode(errors="replace")
        return {
            **common,
            "status": "TIMEOUT",
            "exit_code": None,
            "signal": None,
            "output": output,
            "output_digest": hashlib.sha256(output.encode()).hexdigest(),
        }
    except OSError as exc:
        output = str(exc)[: command.output_limit]
        return {
            **common,
            "status": "EXEC_ERROR",
            "exit_code": None,
            "signal": None,
            "output": output,
            "output_digest": hashlib.sha256(output.encode()).hexdigest(),
        }
    raw = completed.stdout + completed.stderr
    overflow = len(raw) > command.output_limit
    output = raw[: command.output_limit].decode(errors="replace")
    signal = -completed.returncode if completed.returncode < 0 else None
    status = "OUTPUT_LIMIT" if overflow else (
        "PASS" if completed.returncode == 0 else ("SIGNAL" if signal else "NONZERO")
    )
    return {
        **common,
        "status": status,
        "exit_code": completed.returncode if signal is None else None,
        "signal": signal,
        "output": output,
        "output_digest": hashlib.sha256(output.encode()).hexdigest(),
    }
