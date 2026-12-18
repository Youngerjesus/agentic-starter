"""Read-only external data roots for task-bound Agy processes."""

from __future__ import annotations

import json
import os
import platform
import shutil
import stat
from pathlib import Path


class InputIsolationError(RuntimeError):
    pass


def require_darwin_sandbox() -> str:
    executable = shutil.which("sandbox-exec")
    if platform.system() != "Darwin" or executable is None:
        raise InputIsolationError("external input isolation requires macOS sandbox-exec")
    return executable


def _quoted(path: Path) -> str:
    value = str(path.resolve())
    if any(char in value for char in ('"', "\n", "\r")):
        raise InputIsolationError("path cannot be represented in sandbox profile")
    return json.dumps(value)


def validate_read_only_root(root: Path) -> None:
    """Inspect metadata only; reject aliases and unreadable subtrees before grants."""
    if root.is_symlink() or not root.is_dir() or root.resolve(strict=True) != root:
        raise InputIsolationError("read-only data root must be a plain directory")

    def fail_walk(error: OSError) -> None:
        raise InputIsolationError("cannot inspect read-only data root") from error

    for current, directories, names in os.walk(root, followlinks=False, onerror=fail_walk):
        for name in (*directories, *names):
            entry = (Path(current) / name).lstat()
            if not (stat.S_ISDIR(entry.st_mode) or stat.S_ISREG(entry.st_mode)):
                raise InputIsolationError("read-only data root contains a link or special file")
            if stat.S_ISREG(entry.st_mode) and entry.st_nlink != 1:
                raise InputIsolationError("read-only data root contains a hard-linked file")


def normalize_external_roots(
    raw_roots: tuple[str, ...], *, source: Path, task_dir: Path,
    canonical_workspace: Path, scopes: tuple[str, ...],
) -> tuple[Path, ...]:
    roots: list[Path] = []
    for raw in raw_roots:
        path = Path(raw)
        if not path.is_absolute() or path.is_symlink():
            raise InputIsolationError("read-only data root must be an absolute plain directory")
        root = path.resolve(strict=True)
        _quoted(root)
        if (root == canonical_workspace or root.is_relative_to(canonical_workspace)
            or canonical_workspace.is_relative_to(root)
            or root == task_dir or root.is_relative_to(task_dir) or task_dir.is_relative_to(root)
            or root == source or source.is_relative_to(root)):
            raise InputIsolationError("read-only data root overlaps workspace or task state")
        for scope in scopes:
            projected = (source / scope).resolve()
            if root == projected or root.is_relative_to(projected) or projected.is_relative_to(root):
                raise InputIsolationError("read-only data root overlaps projected scope")
        if any(root == other or root.is_relative_to(other) or other.is_relative_to(root)
               for other in roots):
            raise InputIsolationError("read-only data roots overlap")
        roots.append(root)
    return tuple(roots)


def read_only_root_rules(roots: tuple[Path, ...]) -> str:
    """Deny writes under data roots and renames of their resolved ancestors."""
    ancestors = {
        ancestor for root in roots for ancestor in (root, *root.parents)
        if str(ancestor) != "/"
    }
    lines = [f"(deny file-write* (literal {_quoted(path)}))"
             for path in sorted(ancestors, key=str)]
    lines.extend(f"(deny file-write* (subpath {_quoted(root)}))" for root in roots)
    return "\n".join(lines) + "\n"
