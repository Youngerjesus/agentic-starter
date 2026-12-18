"""Task Orchestrator recovery of inspected, provider-generated workspace artifacts.

Ownership is a semantic decision made by the caller after inspecting the actual
files and provider activity. Names never establish ownership. Every artifact is
relocated intact; nothing is discarded, and source paths remain blocked.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path


class GeneratedRecoveryError(RuntimeError):
    pass


_SOURCE_SUFFIXES = {
    '.py', '.pyi', '.c', '.h', '.cc', '.cpp', '.hpp', '.rs', '.go', '.js', '.jsx',
    '.ts', '.tsx', '.swift', '.java', '.kt', '.sh', '.bash', '.zsh', '.sql',
}


def _plain_ancestors(path: Path) -> None:
    for parent in reversed((path, *path.parents)):
        if not os.path.lexists(parent):
            continue
        if not stat.S_ISDIR(parent.lstat().st_mode):
            raise GeneratedRecoveryError('recovery ancestors must be plain directories')


def recover_generated(
    workspace: Path, destination: Path, scopes: tuple[str, ...], *,
    paths: tuple[str, ...], provider_generated_confirmed: bool,
    root_recovery_exception: bool = False, protected_paths: tuple[str, ...] = (),
    protected_directories: tuple[str, ...] = (),
) -> list[str]:
    """Relocate explicit generated paths after the engine establishes quiescence.

    The confirmation means the Task Orchestrator inspected contents and provider
    activity and ruled out user-owned or ambiguous files. Such files require Root
    judgment. Root's explicit exception permits exact generated source-like and
    link entries after the engine protects immutable initial and predecessor inputs.
    """
    if provider_generated_confirmed is not True:
        raise GeneratedRecoveryError('generated ownership inspection must be confirmed')
    if type(root_recovery_exception) is not bool:
        raise GeneratedRecoveryError('Root exception flag is invalid')
    workspace = Path(workspace).absolute()
    destination = Path(destination).absolute()
    _plain_ancestors(workspace)
    _plain_ancestors(destination.parent)
    if not workspace.is_dir() or destination.is_relative_to(workspace):
        raise GeneratedRecoveryError('recovery destination must be outside the workspace')
    if os.path.lexists(destination):
        raise GeneratedRecoveryError('recovery destination must be new')
    if not paths:
        raise GeneratedRecoveryError('explicit generated paths are required')
    relatives = [Path(value) for value in paths]
    protected = [Path(value) for value in protected_paths]
    protected_dirs = [Path(value) for value in protected_directories]
    if any(value.is_absolute() or '..' in value.parts or value == Path('.')
           for value in protected + protected_dirs):
        raise GeneratedRecoveryError('protected input path is invalid')
    source_scopes = tuple(Path(scope) for scope in scopes)
    for relative in relatives:
        if relative.is_absolute() or '..' in relative.parts or relative == Path('.'):
            raise GeneratedRecoveryError('generated path escapes the workspace')
        if any(relative == scope or relative in scope.parents for scope in source_scopes):
            raise GeneratedRecoveryError('source scope requires Root judgment')
        if not root_recovery_exception and any(scope in relative.parents for scope in source_scopes):
            raise GeneratedRecoveryError('source scope requires Root judgment')
        if root_recovery_exception and any(
            relative == original or relative in original.parents or original in relative.parents
            for original in protected
        ):
            raise GeneratedRecoveryError('initial or predecessor input is protected')
        if root_recovery_exception and any(
            relative == original or relative in original.parents for original in protected_dirs
        ):
            raise GeneratedRecoveryError('initial or predecessor input directory is protected')
        if sum(other == relative for other in relatives) != 1 or any(
            other != relative and other in relative.parents for other in relatives
        ):
            raise GeneratedRecoveryError('generated paths must not overlap')
        target = workspace / relative
        _plain_ancestors(target.parent)
        if not os.path.lexists(target):
            raise GeneratedRecoveryError('generated artifact is missing')
        pending = [target]
        while pending:
            entry = pending.pop()
            mode = entry.lstat().st_mode
            if stat.S_ISDIR(mode):
                pending.extend(entry / name for name in os.listdir(entry))
            elif stat.S_ISLNK(mode) and root_recovery_exception:
                continue
            elif not stat.S_ISREG(mode):
                raise GeneratedRecoveryError('generated artifacts must be plain files or directories')
            elif not root_recovery_exception and entry.suffix.lower() in _SOURCE_SUFFIXES:
                raise GeneratedRecoveryError('source files require Root judgment')
    # Validate device compatibility for the whole batch before moving anything.
    existing_parent = destination.parent
    while not os.path.lexists(existing_parent):
        existing_parent = existing_parent.parent
    if any((workspace / relative).lstat().st_dev != existing_parent.lstat().st_dev
           for relative in relatives):
        raise GeneratedRecoveryError('cross-filesystem recovery is prohibited')
    destination.mkdir(parents=True)
    moved: list[str] = []
    for relative in relatives:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        os.rename(workspace / relative, target)
        moved.append(relative.as_posix())
    return moved
