"""Canonical workspace boundaries, identities and immutable snapshots."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import uuid
from pathlib import Path
from typing import Any, Optional


from claude_agy_teamwork.security import CANDIDATE_V1, CANDIDATE_V2_PYC, capture_candidate_identity, is_runtime_cache_artifact, SecurityError


from claude_agy_teamwork.engine_contracts import EngineExecutionError

class CandidateWorkspace:
    def __init__(self, engine):
        self.engine = engine

    def _candidate_algorithm(self, path: Path) -> str:
        try:
            relative = Path(path).absolute().relative_to(self.engine.state_root)
        except ValueError:
            return CANDIDATE_V1
        if len(relative.parts) < 2:
            return CANDIDATE_V1
        config_path = self.engine.state_root / relative.parts[0] / 'task.json'
        try:
            config = json.loads(config_path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise EngineExecutionError('task candidate identity algorithm is unavailable') from exc
        algorithm = config.get('candidate_identity_algorithm', CANDIDATE_V1)
        if algorithm not in {CANDIDATE_V1, CANDIDATE_V2_PYC}:
            raise EngineExecutionError('task candidate identity algorithm is invalid')
        return algorithm


    def _candidate_digest(self, path: Path) -> str:
        return capture_candidate_identity(path, root_binding="candidate",
            algorithm=self._candidate_algorithm(path),
            excluded=self._canonical_out_of_scope(path)).digest


    def _canonical_out_of_scope(self, path: Path) -> frozenset[str]:
        """Out-of-scope entries of a task's canonical workspace; snapshots never hold any."""
        resolved = Path(path).resolve()
        if resolved.name != "workspace" or resolved.parent.parent != Path(self.engine.state_root).resolve():
            return frozenset()
        config_path = resolved.parent / "task.json"
        if config_path.is_symlink() or not config_path.is_file():
            return frozenset()
        scopes = tuple(json.loads(config_path.read_text(encoding="utf-8"))["scopes"])
        try:
            return frozenset(self._out_of_scope_entries(resolved, scopes))
        except EngineExecutionError:
            # Links or special entries are not excludable; the identity capture
            # over the whole tree then reports its own fail-closed error.
            return frozenset()


    def _ensure_workspace_repository_boundary(
        self, config: dict, workspace: Path
    ) -> Path:
        git_dir = self.engine._task_dir(config["task_id"]) / "workspace.git"
        try:
            if git_dir.exists() and (git_dir.is_symlink() or not git_dir.is_dir()):
                raise EngineExecutionError("canonical workspace repository boundary is invalid")
            if not (git_dir / "HEAD").is_file():
                environment = dict(os.environ)
                for key in tuple(environment):
                    if key.startswith("GIT_"):
                        environment.pop(key)
                initialized = subprocess.run(
                    ("git", "init", "--bare", "--quiet", str(git_dir)),
                    capture_output=True,
                    text=True,
                    check=False,
                    env=environment,
                )
                if initialized.returncode != 0:
                    raise EngineExecutionError(
                        "cannot initialize canonical workspace repository boundary"
                    )
            environment = dict(os.environ)
            for key in tuple(environment):
                if key.startswith("GIT_"):
                    environment.pop(key)
            environment.update({
                "GIT_DIR": str(git_dir),
                "GIT_WORK_TREE": str(workspace),
                "GIT_CEILING_DIRECTORIES": str(workspace),
            })
            for name, value in (
                ("core.bare", "false"),
                ("core.worktree", str(workspace)),
            ):
                configured = subprocess.run(
                    ("git", "config", name, value),
                    cwd=workspace,
                    capture_output=True,
                    text=True,
                    check=False,
                    env=environment,
                )
                if configured.returncode != 0:
                    raise EngineExecutionError(
                        "cannot configure canonical workspace repository boundary"
                    )
            discovered = subprocess.run(
                ("git", "rev-parse", "--show-toplevel"),
                cwd=workspace,
                capture_output=True,
                text=True,
                check=False,
                env=environment,
            )
        except OSError as exc:
            raise EngineExecutionError(
                "cannot establish canonical workspace repository boundary"
            ) from exc
        if (
            discovered.returncode != 0
            or Path(discovered.stdout.strip()).resolve() != workspace.resolve()
        ):
            raise EngineExecutionError(
                "canonical workspace repository boundary escaped its workspace"
            )
        return git_dir


    @staticmethod
    def _source_scope_digest(workspace: Path, scopes: tuple[str, ...]) -> str:
        entries: dict[str, dict[str, Any]] = {}

        def capture(path: Path) -> None:
            if is_runtime_cache_artifact(path):
                return
            relative = path.relative_to(workspace).as_posix()
            if relative in entries:
                return
            try:
                metadata = path.lstat()
            except FileNotFoundError:
                entries[relative] = {"kind": "missing"}
                return
            executable = bool(metadata.st_mode & 0o111)
            if stat.S_ISLNK(metadata.st_mode):
                entries[relative] = {
                    "kind": "symlink",
                    "executable": executable,
                    "target": os.readlink(path),
                }
                return
            if stat.S_ISREG(metadata.st_mode):
                entries[relative] = {
                    "kind": "regular_file",
                    "executable": executable,
                    "content_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
                return
            if stat.S_ISDIR(metadata.st_mode):
                entries[relative] = {"kind": "directory", "executable": executable}
                for child in sorted(path.iterdir(), key=lambda item: item.name):
                    if not is_runtime_cache_artifact(child):
                        capture(child)
                return
            entries[relative] = {"kind": "special", "mode": metadata.st_mode}

        for scope in sorted(set(scopes)):
            target = workspace / scope
            if not is_runtime_cache_artifact(target):
                capture(target)
        material = [
            {"path": path, **entries[path]}
            for path in sorted(entries)
        ]
        return hashlib.sha256(
            json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


    def _require_round_snapshot(
        self, task_id: str, round_number: int, candidate_path: Path, *, area: str = 'snapshots'
    ) -> Path:
        if area not in {'snapshots', 'basis'}:
            raise EngineExecutionError('invalid snapshot area')
        task_dir = self.engine._task_dir(task_id)
        expected_parent = task_dir / "rounds" / f"round-{round_number}" / area
        current = task_dir
        for component in ("rounds", f"round-{round_number}", area):
            try:
                mode = os.lstat(current).st_mode
            except OSError as exc:
                raise EngineExecutionError(
                    "snapshot ancestor must be a plain directory"
                ) from exc
            if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                raise EngineExecutionError(
                    "snapshot ancestor must be a plain directory"
                )
            current /= component
        try:
            mode = os.lstat(expected_parent).st_mode
        except OSError as exc:
            raise EngineExecutionError(
                "snapshot ancestor must be a plain directory"
            ) from exc
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise EngineExecutionError("snapshot ancestor must be a plain directory")
        if (
            not candidate_path.is_absolute()
            or candidate_path.parent != expected_parent
            or candidate_path.is_symlink()
            or not candidate_path.name.startswith("snapshot-")
        ):
            raise EngineExecutionError(
                "persisted snapshot must be a plain direct child of its round snapshots directory"
            )
        try:
            parent = expected_parent.resolve(strict=True)
            resolved = candidate_path.resolve(strict=True)
        except OSError as exc:
            raise EngineExecutionError("persisted snapshot is missing") from exc
        if expected_parent.is_symlink() or resolved.parent != parent or not resolved.is_dir():
            raise EngineExecutionError(
                "persisted snapshot must be a plain direct child of its round snapshots directory"
            )
        return candidate_path


    @staticmethod
    def _out_of_scope_entries(root: Path, scopes: tuple[str, ...]) -> tuple[str, ...]:
        """Top-most out-of-scope entries in walk order.

        Special entries always raise. An out-of-scope entry may only be excluded
        when its whole subtree is plain directories and regular files, so a
        generated link or special file still fails closed for explicit recovery.
        """
        root = root.resolve(strict=True)
        allowed = tuple(Path(scope) for scope in scopes)
        outside: list[str] = []
        for directory, directories, files in os.walk(root, followlinks=False):
            current = Path(directory)
            inherited = any(Path(item) in current.relative_to(root).parents
                            or Path(item) == current.relative_to(root) for item in outside)
            for name in directories + files:
                path = current / name
                relative = path.relative_to(root)
                mode = path.lstat().st_mode
                if not (stat.S_ISLNK(mode) or stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                    raise EngineExecutionError("workspace special entries are prohibited")
                in_scope = not inherited and any(
                    relative == scope
                    or scope in relative.parents
                    or relative in scope.parents
                    for scope in allowed
                )
                if not in_scope and stat.S_ISLNK(mode):
                    raise EngineExecutionError(
                        f"workspace contains an out-of-scope link: {relative.as_posix()}")
                if not in_scope and not inherited:
                    outside.append(relative.as_posix())
        return tuple(outside)


    @staticmethod
    def _validate_workspace_scope(root: Path, scopes: tuple[str, ...]) -> None:
        outside = CandidateWorkspace._out_of_scope_entries(root, scopes)
        if outside:
            raise EngineExecutionError(
                f"workspace contains an out-of-scope edit: {outside[0]}"
            )


    def _publish_snapshot(
        self,
        live_workspace: Path,
        snapshot_root: Path,
        scopes: tuple[str, ...],
        *,
        identity_root: str,
        warnings: Optional[list[str]] = None,
    ) -> tuple[Path, str]:
        from claude_agy_teamwork import engine as engine_api
        # Out-of-scope entries are never candidate content: exclude them from
        # the snapshot and its identity. They are a non-blocking diagnostic; the
        # TO decides whether to recover-generated them or leave them.
        excluded = frozenset(self._out_of_scope_entries(live_workspace, scopes))
        if excluded and self._canonical_out_of_scope(live_workspace):
            self.engine._note_out_of_scope(Path(live_workspace).resolve().parent.name, live_workspace, scopes)
        algorithm = self._candidate_algorithm(live_workspace)
        source_before = engine_api.capture_candidate_identity(
            live_workspace, identity_root, algorithm=algorithm, excluded=excluded)
        snapshot_root.mkdir(parents=True, exist_ok=True)
        temporary = snapshot_root / f".snapshot-{uuid.uuid4().hex}.tmp"
        destination = snapshot_root / f"snapshot-{uuid.uuid4().hex}"

        def ignore_excluded(directory: str, names: list[str]) -> set[str]:
            parent = Path(directory).relative_to(live_workspace)
            return {name for name in names if (parent / name).as_posix() in excluded}

        try:
            shutil.copytree(
                live_workspace, temporary, symlinks=True,
                copy_function=engine_api._copy_snapshot_file,
                ignore=ignore_excluded if excluded else None,
            )
            source_after = engine_api.capture_candidate_identity(
                live_workspace, identity_root, algorithm=algorithm, excluded=excluded)
            copied = engine_api.capture_candidate_identity(temporary, identity_root, algorithm=algorithm)
            if not (
                source_before.digest == source_after.digest == copied.digest
            ):
                if warnings is None:
                    raise EngineExecutionError("snapshot warning requires TO capture decision")
                warnings.append("snapshot copy digest mismatch: before=" + source_before.digest
                    + "; after=" + source_after.digest + "; copy=" + copied.digest)
            try:
                engine_api.seal_tree_read_only(temporary)
            except (SecurityError, OSError) as exc:
                if warnings is None:
                    raise EngineExecutionError("snapshot read-only warning requires TO decision") from exc
                warnings.append("snapshot sealing/read-only guarantee unavailable: " + str(exc))
            sealed = engine_api.capture_candidate_identity(temporary, identity_root, algorithm=algorithm)
            if sealed.digest != copied.digest:
                if warnings is None:
                    raise EngineExecutionError("snapshot sealing warning requires TO decision")
                warnings.append("snapshot sealing changed candidate identity: copy=" + copied.digest + "; sealed=" + sealed.digest)
            darwin = platform.system() == "Darwin"
            if darwin:
                temporary.chmod(temporary.stat().st_mode | stat.S_IWUSR)
            os.replace(temporary, destination)
            if darwin:
                destination.chmod(destination.stat().st_mode & ~0o222)
            descriptor = os.open(snapshot_root, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            try:
                engine_api.require_tree_read_only(destination)
            except (SecurityError, OSError) as exc:
                if warnings is None:
                    raise EngineExecutionError("snapshot read-only warning requires TO decision") from exc
                warnings.append("snapshot read-only guarantee unavailable: " + str(exc))
            self._validate_workspace_scope(destination, scopes)
            published = engine_api.capture_candidate_identity(destination, identity_root, algorithm=algorithm)
            if published.digest != sealed.digest:
                if warnings is None:
                    raise EngineExecutionError("published snapshot warning requires TO decision")
                warnings.append("published snapshot changed candidate identity: sealed=" + sealed.digest + "; current=" + published.digest)
            return destination, published.digest
        except Exception:
            if temporary.exists():
                self._make_owner_writable(temporary)
                shutil.rmtree(temporary)
            raise


    @staticmethod
    def _make_owner_writable(root: Path) -> None:
        for directory, directories, files in os.walk(root):
            Path(directory).chmod(Path(directory).stat().st_mode | stat.S_IWUSR | stat.S_IXUSR)
            for name in directories + files:
                path = Path(directory) / name
                if path.is_symlink():
                    continue
                path.chmod(path.stat().st_mode | stat.S_IWUSR)


    @staticmethod
    def _project_workspace(workspace: Path, destination: Path,
                           scopes: tuple[str, ...]) -> Path:
        destination.mkdir(parents=True, exist_ok=False)
        process = subprocess.run(
            ("git", "-C", str(workspace), "ls-files", "--cached", "--others", "--exclude-standard", "-z"),
            capture_output=True, check=False,
        )
        if process.returncode != 0:
            raise EngineExecutionError("cannot enumerate the Git candidate projection")
        allowed = tuple(Path(scope) for scope in scopes)
        for raw in process.stdout.split(b"\0"):
            if not raw:
                continue
            try:
                relative = Path(raw.decode("utf-8"))
            except UnicodeDecodeError as exc:
                raise EngineExecutionError("candidate path is not UTF-8") from exc
            if relative.is_absolute() or ".." in relative.parts:
                raise EngineExecutionError("candidate path escapes the workspace")
            if not any(relative == scope or scope in relative.parents for scope in allowed):
                continue
            source = workspace / relative
            ancestor = workspace
            for part in relative.parts:
                ancestor = ancestor / part
                mode = ancestor.lstat().st_mode
                if ancestor != source and stat.S_ISLNK(mode):
                    raise EngineExecutionError('candidate projection has linked source ancestor')
                if ancestor != source and not stat.S_ISDIR(mode):
                    raise EngineExecutionError('candidate projection source ancestor is not a directory')
            mode = source.lstat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                raise EngineExecutionError("candidate projection rejects special entries")
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)
        return destination
