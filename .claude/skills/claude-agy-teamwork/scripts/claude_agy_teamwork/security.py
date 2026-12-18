"""Candidate immutability, containment, and redacted artifact persistence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional


class SecurityError(RuntimeError):
    pass


class CandidateIdentityError(SecurityError):
    pass


CANDIDATE_V1 = "claude-agy-candidate-v1"
CANDIDATE_V2_PYC = "claude-agy-candidate-v2-pyc"


@dataclass(frozen=True)
class CandidateEntry:
    path: str
    kind: str
    executable: bool
    content_sha256: Optional[str]
    target: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        value = {
            "path": self.path,
            "kind": self.kind,
            "executable": self.executable,
            "content_sha256": self.content_sha256,
        }
        if self.kind == "symlink":
            value["target"] = self.target
        return value


@dataclass(frozen=True)
class CandidateIdentity:
    algorithm: str
    root: str
    entries: tuple[CandidateEntry, ...]
    digest: str


@dataclass(frozen=True)
class CandidateRef:
    algorithm: str
    root_binding: str
    digest: str

    def __post_init__(self) -> None:
        if self.algorithm not in {CANDIDATE_V1, CANDIDATE_V2_PYC} or not self.root_binding:
            raise CandidateIdentityError("invalid CandidateRef")
        if not re.fullmatch(r"[0-9a-f]{64}", self.digest):
            raise CandidateIdentityError("CandidateRef digest must be lowercase SHA-256")

    def to_dict(self) -> dict[str, str]:
        return {
            "algorithm": self.algorithm,
            "root_binding": self.root_binding,
            "digest": self.digest,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "CandidateRef":
        if not isinstance(value, dict) or set(value) != {
            "algorithm", "root_binding", "digest"
        }:
            raise CandidateIdentityError("CandidateRef has an invalid shape")
        return cls(value["algorithm"], value["root_binding"], value["digest"])


def _fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _plain_directory_root(root: Path | str) -> Path:
    original = Path(root)
    try:
        mode = os.lstat(original).st_mode
    except OSError as exc:
        raise CandidateIdentityError("candidate root must be a plain directory") from exc
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        raise CandidateIdentityError("candidate root must be a plain directory")
    return original.resolve(strict=True)


def capture_candidate_identity(
    root: Path | str,
    root_binding: Optional[str] = None,
    *,
    algorithm: str = CANDIDATE_V1,
    excluded: frozenset[str] = frozenset(),
) -> CandidateIdentity:
    """Identity of the tree, omitting the exact ``excluded`` relative paths and their contents."""
    if algorithm not in {CANDIDATE_V1, CANDIDATE_V2_PYC}:
        raise CandidateIdentityError("unsupported candidate identity algorithm")
    root_path = _plain_directory_root(root)
    entries: list[CandidateEntry] = []
    for directory, directories, files in os.walk(root_path, followlinks=False):
        current = Path(directory)
        directories[:] = [name for name in directories
                          if (current / name).relative_to(root_path).as_posix() not in excluded]
        for name in directories + files:
            path = current / name
            relative = path.relative_to(root_path)
            if relative.as_posix() in excluded:
                continue
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                # Link text belongs to the candidate; its referent does not.
                entries.append(CandidateEntry(relative.as_posix(), "symlink",
                    bool(mode & 0o111), None, os.readlink(path)))
            elif stat.S_ISDIR(mode):
                entries.append(CandidateEntry(relative.as_posix(), "directory",
                    bool(mode & 0o111), None))
            elif stat.S_ISREG(mode):
                if (algorithm == CANDIDATE_V2_PYC and name.endswith('.pyc')
                    and relative.parent.name == '__pycache__'):
                    continue
                entries.append(CandidateEntry(relative.as_posix(), "regular_file",
                    bool(mode & 0o111), hashlib.sha256(path.read_bytes()).hexdigest()))
            else:
                raise CandidateIdentityError("candidate special entries are prohibited")
    if algorithm == CANDIDATE_V2_PYC:
        # An incidental cache container with only ignored bytecode contributes
        # no identity entry. Other contents (including empty subdirectories)
        # remain visible rather than excluding the whole cache subtree.
        entries = [entry for entry in entries if not (
            entry.kind == 'directory' and Path(entry.path).name == '__pycache__'
            and not any(other.path.startswith(entry.path + '/') for other in entries)
        )]
    ordered = tuple(sorted(entries, key=lambda item: item.path))
    binding = root_binding or str(root_path)
    material = {
        "algorithm": algorithm, "root": binding,
        "entries": [item.to_dict() for item in ordered],
    }
    digest = hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return CandidateIdentity(algorithm, binding, ordered, digest)


def capture_candidate_ref(root: Path | str, *, root_binding: str) -> CandidateRef:
    identity = capture_candidate_identity(root, root_binding)
    return CandidateRef(identity.algorithm, identity.root, identity.digest)


def _make_tree_read_only(root: Path, *, include_root: bool = True) -> None:
    for directory, directories, files in os.walk(root, topdown=False):
        current = Path(directory)
        for name in files + directories:
            path = current / name
            if path.is_symlink():
                continue
            path.chmod(path.stat().st_mode & ~0o222)
        if include_root or current != root:
            current.chmod(current.stat().st_mode & ~0o222)


def require_tree_read_only(root: Path | str) -> None:
    path = _plain_directory_root(root)
    for directory, directories, files in os.walk(path):
        targets = [Path(directory), *(
            Path(directory) / name for name in directories + files
        )]
        for target in targets:
            # Symlink permission bits do not protect the link. Its sealed parent
            # prevents replacement; never inspect or chmod the external target.
            if target.is_symlink():
                continue
            if target.stat(follow_symlinks=False).st_mode & 0o222:
                raise CandidateIdentityError("published candidate is not fully read-only")


def seal_tree_read_only(root: Path | str) -> None:
    path = _plain_directory_root(root)
    _make_tree_read_only(path)
    require_tree_read_only(path)
    _fsync_directory(path.parent)


class SecurityGuard:
    """Redact common secret assignments before provider output is persisted."""

    _SECRET = re.compile(
        r"(?i)(?P<key>api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|password)"
        r"(?P<sep>\s*[:=]\s*)(?P<value>[^\s,;\"'}]+)"
    )

    def __init__(self, workspace_root: str) -> None:
        self.workspace_root = str(Path(workspace_root).resolve())

    def redact_secrets(self, text: str) -> str:
        if not isinstance(text, str):
            raise TypeError("redaction input must be text")
        return self._SECRET.sub(
            lambda match: f"{match.group('key')}{match.group('sep')}[REDACTED]",
            text,
        )


def is_runtime_cache_artifact(path: Path | str) -> bool:
    """Return True if path is an explicit runtime cache artifact to be ignored
    during source-scope digest traversal.

    Explicit runtime cache artifacts are strictly limited to:
    - Any directory named '__pycache__' or '.pytest_cache' and any file within them
    - Python bytecode files matching '*.pyc', '*.pyo', or '*.pyd'

    Arbitrary logs, JSON files, evidence, generated outputs, build directories,
    or other extensions are not ignored.
    """
    p = Path(path)
    if any(part in ("__pycache__", ".pytest_cache") for part in p.parts):
        return True
    name = p.name.lower()
    return name.endswith((".pyc", ".pyo", ".pyd"))
