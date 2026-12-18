"""Simplified Claude Agy Harness engine."""

from __future__ import annotations

import contextlib
import ctypes
import errno
import fcntl
import functools
import hashlib
import inspect
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from claude_agy_teamwork.capability_session import CapabilitySession, active_capabilities
from claude_agy_teamwork.local_db import LocalDBError, validate_options, provision
from claude_agy_teamwork.flutter_sdk import FlutterSDKError, discover as discover_flutter_sdk, provision as provision_flutter_sdk, grants as flutter_grants, trusted_host_executable

from claude_agy_teamwork.provider_runtime import (
    build_agy_argv,
    AGY_DEFAULT_MODEL,
    AGY_SONNET_MODEL,
    AGY_SONNET_MEDIUM_MODEL,
    AGY_SUPPORTED_MODELS,
    build_claude_audit_prompt,
    ensure_controls_directory,
    run_agy_process,
    parse_agy_stream,
    run_finding_arbiter,
    run_read_only_audit,
)
from claude_agy_teamwork.execution_unit import (
    ExecutionUnitError,
    ProcessIdentity,
    find_unresolved_active_provider_registries,
    reconcile_abandoned_provider_execution_unit,
)
from claude_agy_teamwork.round_state import (
    AuditExecutionResult,
    FinishResult,
    FindingArbiterResult,
    FindingDecision,
    EvidenceRef,
    ProductionHandoff,
    RoundState,
    RoundStateError,
    RoundStateStore,
)
from claude_agy_teamwork.security import (
    CANDIDATE_V1,
    CANDIDATE_V2_PYC,
    capture_candidate_identity,
    is_runtime_cache_artifact,
    require_tree_read_only,
    SecurityError,
    seal_tree_read_only,
)
from claude_agy_teamwork.input_isolation import (
    InputIsolationError, normalize_external_roots, read_only_root_rules,
    require_darwin_sandbox, validate_read_only_root,
)
from claude_agy_teamwork.claude_fallback import ClaudeFallbackMixin
from claude_agy_teamwork.current_checkpoint import CurrentCheckpointMixin, predecessor_state
from claude_agy_teamwork.workflow import (
    FrozenSubmission,
    SafetyDecisionPending,
    SimpleHarnessWorkflow,
    build_finalize_only_prompt,
)


from claude_agy_teamwork.engine_contracts import (EngineExecutionError, AgyExecutionResult,
    ConversationObserver, AgyExecutor, AuditExecutor, ArbiterExecutor, Projector)


@functools.lru_cache(maxsize=1)
def _darwin_clonefile():
    libc = ctypes.CDLL("libc.dylib", use_errno=True)
    clonefile = libc.clonefile
    clonefile.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int)
    clonefile.restype = ctypes.c_int
    return clonefile


def _clonefile(source: str, destination: str) -> None:
    """Create a separate copy-on-write file on a clone-capable Darwin volume."""
    if _darwin_clonefile()(os.fsencode(source), os.fsencode(destination), 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), source)


def _copy_snapshot_file(source: str, destination: str) -> str:
    """Clone regular files when possible, preserving ordinary copy semantics."""
    mode = os.lstat(source).st_mode
    if stat.S_ISLNK(mode):
        os.symlink(os.readlink(source), destination)
        return destination
    if not stat.S_ISREG(mode):
        raise EngineExecutionError("workspace special entries are prohibited")
    if platform.system() == "Darwin":
        try:
            _clonefile(source, destination)
        except OSError as exc:
            if exc.errno not in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV, errno.ENOSYS}:
                raise
            # A failed clone must not leave a partial destination for copy2.
            if os.path.lexists(destination):
                os.unlink(destination)
        else:
            shutil.copystat(source, destination)
            return destination
    return shutil.copy2(source, destination)


class SimpleHarnessEngine(ClaudeFallbackMixin, CurrentCheckpointMixin):
    """One linear lifecycle with one canonical state document per round."""

    def __init__(
        self,
        workspace: Path | str,
        *,
        agy_executor: Optional[AgyExecutor] = None,
        arbiter_executor: Optional[ArbiterExecutor] = None,
        audit_executor: Optional[AuditExecutor] = None,
        projector: Optional[Projector] = None,
        agy_timeout_seconds: int = 14460,
        claude_timeout_seconds: int = 1800,
    ) -> None:
        from claude_agy_teamwork.engine_production import ProductionRunner
        self.production = ProductionRunner(self)
        from claude_agy_teamwork.engine_handoff import ProductionHandoffOperations
        self.handoff = ProductionHandoffOperations(self)
        from claude_agy_teamwork.engine_revision import RevisionOperations
        self.revision = RevisionOperations(self)
        from claude_agy_teamwork.engine_safety import SafetyDecisions
        self.safety = SafetyDecisions(self)
        from claude_agy_teamwork.engine_review import ReviewOperations
        self.review = ReviewOperations(self)
        from claude_agy_teamwork.engine_recovery import CompletionRecovery
        self.recovery = CompletionRecovery(self)
        from claude_agy_teamwork.engine_candidate import CandidateWorkspace
        self.candidate = CandidateWorkspace(self)
        self.workspace = Path(workspace).resolve()
        self.state_root = self.workspace / ".claude-agy-teamwork"
        self.agy_timeout_seconds = agy_timeout_seconds
        self.claude_timeout_seconds = claude_timeout_seconds
        self.agy_executor = agy_executor or self._execute_agy
        self.arbiter_executor = arbiter_executor or self._execute_arbiter
        self.audit_executor = audit_executor or self._execute_audit
        self.projector = projector or self._project_workspace

    @staticmethod
    def _require_tree_read_only(path):
        return require_tree_read_only(path)

    def _task_dir(self, task_id: str) -> Path:
        if not task_id or any(char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for char in task_id):
            raise EngineExecutionError("invalid task id")
        return self.state_root / task_id

    @contextlib.contextmanager
    def _task_operation(self, task_id: str):
        """Serialize every mutating task lifecycle operation, including providers."""
        task_dir = self._task_dir(task_id)
        task_dir.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(task_dir / ".task-operation.lock", os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    @staticmethod
    def _atomic_json(path: Path, value: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        with open(temporary, "x", encoding="utf-8") as handle:
            json.dump(value, handle, sort_keys=True, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    def init_task(
        self,
        task_id: str,
        *,
        goal: str,
        scopes: tuple[str, ...],
        requirements_path: Optional[str] = None,
        user_intent_path: Optional[str] = None,
        root_dispatch_path: Optional[str] = None,
        latest_checkpoint: bool = False,
        candidate_identity_algorithm: str = CANDIDATE_V1,
        external_read_only_dirs: tuple[str, ...] = (),
        local_db: Optional[str] = None,
        local_db_write: bool = False,
        local_db_python: Optional[str] = None,
        flutter_sdk: bool = False,
        native_sandbox: str = 'on',
        agy_model: Optional[str] = None,
    ) -> dict:
        if agy_model is not None and agy_model not in AGY_SUPPORTED_MODELS:
            raise EngineExecutionError("unsupported Agy model")
        try:
            db_options = validate_options(local_db, local_db_write, local_db_python)
        except LocalDBError as exc:
            raise EngineExecutionError(str(exc)) from exc
        if not goal.strip() or not scopes or any(not item.strip() for item in scopes):
            raise EngineExecutionError("goal and scopes are required")
        if candidate_identity_algorithm not in {CANDIDATE_V1, CANDIDATE_V2_PYC}:
            raise EngineExecutionError("unsupported candidate identity algorithm")
        if native_sandbox not in {'on', 'off'}:
            raise EngineExecutionError('native sandbox setting must be on or off')
        if native_sandbox == 'off' and os.environ.get('CLAUDE_AGY_PROVIDER_CONTEXT') == '1':
            raise EngineExecutionError('provider cannot disable native terminal sandbox')
        if os.environ.get('CLAUDE_AGY_PROVIDER_CONTEXT') == '1':
            if flutter_sdk:
                raise EngineExecutionError('provider cannot configure host Flutter SDK capability')
            if db_options is not None:
                raise EngineExecutionError('provider cannot configure host DB capability')
        with self._task_operation(task_id):
            task_dir = self._task_dir(task_id)
            config_path = task_dir / "task.json"
            canonical_workspace = task_dir / "workspace"
            normalized_scopes = list(dict.fromkeys(scopes))
            for scope in normalized_scopes:
                path = Path(scope)
                if path.is_absolute() or not path.parts or ".." in path.parts:
                    raise EngineExecutionError("task scope must be a relative contained path")
            try:
                if external_read_only_dirs:
                    require_darwin_sandbox()
                external_roots = normalize_external_roots(
                    external_read_only_dirs, source=self.workspace, task_dir=task_dir,
                    canonical_workspace=canonical_workspace, scopes=tuple(normalized_scopes))
                for root in external_roots:
                    validate_read_only_root(root)
            except (OSError, InputIsolationError) as exc:
                raise EngineExecutionError(str(exc)) from exc
            normalized_requirements_path = requirements_path
            if normalized_requirements_path is not None:
                requirement = Path(normalized_requirements_path)
                if (
                    requirement.is_absolute()
                    or not requirement.parts
                    or ".." in requirement.parts
                ):
                    raise EngineExecutionError(
                        "requirements path must be a relative contained path"
                    )
                allowed = tuple(Path(scope) for scope in normalized_scopes)
                if not any(
                    requirement == scope or scope in requirement.parents
                    for scope in allowed
                ):
                    raise EngineExecutionError("requirements path must be within task scope")
            from claude_agy_teamwork.task_sources import select_sources
            selected_sources = select_sources(self.workspace, requirements_path, user_intent_path,
                root_dispatch_path, normalized_scopes)
            for selected in selected_sources:
                self._require_requirements_file(self.workspace, selected)
            if config_path.exists():
                existing = json.loads(config_path.read_text(encoding="utf-8"))
                if existing.get("schema_version") != "claude-agy-task-v2":
                    raise EngineExecutionError(
                        "legacy task state requires explicit workspace recovery or migration"
                    )
                if agy_model is not None and existing.get("agy_model", AGY_DEFAULT_MODEL) != agy_model:
                    raise EngineExecutionError("task already exists with different Agy model")
                expected = {
                    "task_id": task_id,
                    "goal": goal,
                    "scopes": normalized_scopes,
                    "canonical_workspace_path": str(canonical_workspace),
                    "workspace_identity": f"task://{task_id}/workspace",
                    "requirements_path": normalized_requirements_path,
                }
                if db_options is not None:
                    previous = existing.get("local_db")
                    if not isinstance(previous, dict) or any(previous.get(k) != db_options[k] for k in ("database", "write", "interpreter")):
                        raise EngineExecutionError("task already exists with different local DB configuration")
                elif existing.get("local_db") is not None:
                    raise EngineExecutionError("task already exists with local DB configured")
                if flutter_sdk:
                    try:
                        if existing.get('flutter_sdk') != discover_flutter_sdk(self.workspace):
                            raise EngineExecutionError('task already exists with different Flutter SDK binding')
                    except FlutterSDKError as exc:
                        raise EngineExecutionError(str(exc)) from exc
                if any(existing.get(key) != value for key, value in expected.items()):
                    raise EngineExecutionError("task already exists with different configuration")
                if existing.get('candidate_identity_algorithm', CANDIDATE_V1) != candidate_identity_algorithm:
                    raise EngineExecutionError("task already exists with different candidate identity algorithm")
                if existing.get("external_read_only_dirs", []) != [str(root) for root in external_roots]:
                    raise EngineExecutionError("task already exists with different read-only data roots")

                if existing.get('native_sandbox', 'on') != native_sandbox:
                    raise EngineExecutionError('task already exists with different native sandbox setting')
                if existing.get("workspace_status") == "READY":
                    workspace = self._require_canonical_workspace(existing)
                    self._refresh_selected_sources(task_id, existing, workspace, selected_sources)
                    existing = json.loads(config_path.read_text(encoding="utf-8"))
                    self._ensure_workspace_repository_boundary(existing, workspace)
                    return existing
                if existing.get("workspace_status") != "INITIALIZING":
                    raise EngineExecutionError("task workspace state is invalid")
            else:
                if normalized_requirements_path is not None:
                    self._require_requirements_file(
                        self.workspace, normalized_requirements_path
                    )
                existing = {
                    "schema_version": "claude-agy-task-v2",
                    "task_id": task_id,
                    "goal": goal,
                    "scopes": normalized_scopes,
                    "canonical_workspace_path": str(canonical_workspace),
                    "workspace_identity": f"task://{task_id}/workspace",
                    "workspace_status": "INITIALIZING",
                    "initial_workspace_digest": None,
                    "conversation_id": None,
                    "agy_model": agy_model if agy_model is not None else AGY_DEFAULT_MODEL,
                    "native_sandbox": native_sandbox,
                    "requirements_path": normalized_requirements_path,
                }
                if db_options is not None:
                    existing["local_db"] = db_options
                if flutter_sdk:
                    try:
                        existing['flutter_sdk'] = discover_flutter_sdk(self.workspace)
                    except FlutterSDKError as exc:
                        raise EngineExecutionError(str(exc)) from exc
                if candidate_identity_algorithm != CANDIDATE_V1:
                    existing['candidate_identity_algorithm'] = candidate_identity_algorithm
                if external_roots:
                    existing["external_read_only_dirs"] = [str(root) for root in external_roots]
                self._atomic_json(config_path, existing)
            if not canonical_workspace.exists():
                temporary = task_dir / f".workspace-init-{uuid.uuid4().hex}.tmp"
                materialized = self.projector(
                    self.workspace, temporary, tuple(normalized_scopes)
                )
                if materialized.resolve() != temporary.resolve():
                    raise EngineExecutionError("projector changed the canonical workspace target")
                self._validate_workspace_scope(materialized, tuple(normalized_scopes))
                for selected in selected_sources:
                    self._project_requirements_file(materialized, selected)
                os.replace(materialized, canonical_workspace)
                descriptor = os.open(task_dir, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            self._validate_workspace_scope(canonical_workspace, tuple(normalized_scopes))
            for selected in selected_sources:
                self._project_requirements_file(canonical_workspace, selected)
            self._make_owner_writable(canonical_workspace)
            self._ensure_workspace_repository_boundary(existing, canonical_workspace)
            self._ensure_controls_dir(task_dir / "controls")
            identity = capture_candidate_identity(
                canonical_workspace, existing["workspace_identity"],
                algorithm=existing.get('candidate_identity_algorithm', CANDIDATE_V1),
            )
            ready = dict(existing)
            if selected_sources and selected_sources != (normalized_requirements_path,):
                ready['task_source_paths'] = list(selected_sources)
            if user_intent_path is not None:
                ready['user_intent_path'] = user_intent_path
            if root_dispatch_path is not None:
                ready['root_dispatch_path'] = root_dispatch_path
            ready["workspace_status"] = "READY"
            ready["initial_workspace_digest"] = identity.digest
            if latest_checkpoint:
                (task_dir / 'provider-evidence').mkdir(exist_ok=True)
                ready['current_round'] = None
            self._atomic_json(config_path, ready)
            return ready

    def _pending_source_refresh_state(self, config):
        """Load pending inputs against stable bindings; caller owns the task lock."""
        from claude_agy_teamwork.current_checkpoint import config_basis
        from claude_agy_teamwork.task_sources import source_paths
        task_id = config['task_id']
        if not config.get('task_sources_refreshed'):
            raise RoundStateError('source refresh review request is no longer current')
        workspace = self._require_canonical_workspace(config)
        self._note_out_of_scope(task_id, workspace, tuple(config['scopes']))
        from claude_agy_teamwork.task_sources import select_sources
        for selected in source_paths(config):
            select_sources(workspace, None, selected, None, config['scopes'])
            self._require_requirements_file(workspace, selected)
        if 'current_round' in config:
            number = config['current_round']
            if type(number) is not int or number < 1:
                raise RoundStateError('source refresh requires an existing current round')
            state = self._store(task_id, number).load()
            if state.round_number != number:
                raise RoundStateError('source refresh current round binding drifted')
            basis = state.latest_basis
            if not isinstance(basis, dict):
                raise RoundStateError('current checkpoint basis is missing')
            # Keep stable task/workspace bindings; only the selected input
            # basis stays historical until independent review is accepted.
            expected = config_basis(config, workspace)
            if any(basis.get(key) != value for key, value in expected.items()
                if key not in {'requirements_digest', 'task_source_paths'}):
                raise RoundStateError('source refresh task or workspace basis drifted')
            if config.get('conversation_id') not in {state.conversation_id, state.handoff_from_conversation_id}:
                raise RoundStateError('source refresh conversation binding drifted')
        else:
            state = self._status_unchecked(task_id)
        if state is None or state.active_operation is not None:
            raise RoundStateError('source refresh review requires an idle current round')
        scope_digest = hashlib.sha256(json.dumps(config['scopes'], separators=(',', ':')).encode()).hexdigest()
        if state.scope_digest != scope_digest:
            raise RoundStateError('source refresh task scope binding drifted')
        return state

    def _refresh_selected_sources(self, task_id, config, workspace, selected):
        from claude_agy_teamwork.task_sources import source_paths
        previous = source_paths(config)
        combined = tuple(dict.fromkeys((*previous, *selected)))
        missing = [raw for raw in combined if not (workspace / raw).exists()]
        if not missing and combined == previous:
            for raw in combined:
                self._require_requirements_file(workspace, raw)
            return
        state = (self._pending_source_refresh_state(config)
            if config.get('task_sources_refreshed') else self._status_unchecked(task_id))
        if state is not None and state.active_operation is not None:
            raise EngineExecutionError('task source refresh requires an idle operation boundary')
        self._assert_handoff_quiescent(task_id, workspace)
        for raw in combined:
            self._project_requirements_file(workspace, raw)
        updated = config | {'task_source_paths': list(combined)}
        if state is not None:
            updated['task_sources_refreshed'] = True
        self._atomic_json(self._task_dir(task_id) / 'task.json', updated)

    def refresh_task_sources(self, task_id, *, user_intent_path=None, root_dispatch_path=None):
        """Provision exact missing inputs without rewriting historical completion."""
        from claude_agy_teamwork.task_sources import select_sources
        with self._task_operation(task_id):
            config = self._config(task_id)
            selected = select_sources(self.workspace, config.get('requirements_path'),
                user_intent_path or config.get('user_intent_path'),
                root_dispatch_path or config.get('root_dispatch_path'), config['scopes'])
            for raw in selected:
                self._require_requirements_file(self.workspace, raw)
            self._refresh_selected_sources(task_id, config, self._require_canonical_workspace(config), selected)
            return self._config(task_id)

    def _config(self, task_id: str) -> dict:
        path = self._task_dir(task_id) / "task.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EngineExecutionError("task is not initialized") from exc
        if value.get("schema_version") != "claude-agy-task-v2":
            raise EngineExecutionError(
                "legacy task state requires explicit workspace recovery or migration"
            )
        if value.get("task_id") != task_id or value.get("workspace_status") != "READY":
            raise EngineExecutionError("task configuration is invalid")
        if value.get('candidate_identity_algorithm', CANDIDATE_V1) not in {CANDIDATE_V1, CANDIDATE_V2_PYC}:
            raise EngineExecutionError("task candidate identity algorithm is invalid")
        if value.get('native_sandbox', 'on') not in {'on', 'off'}:
            raise EngineExecutionError('task native sandbox setting is invalid')
        self._require_canonical_workspace(value)
        external = value.get("external_read_only_dirs", [])
        if not isinstance(external, list) or any(not isinstance(raw, str) for raw in external):
            raise EngineExecutionError("read-only data root binding is invalid")
        if external:
            try:
                require_darwin_sandbox()
                roots = normalize_external_roots(
                    tuple(external), source=self.workspace, task_dir=self._task_dir(task_id),
                    canonical_workspace=Path(value["canonical_workspace_path"]),
                    scopes=tuple(value["scopes"]))
                if [str(root) for root in roots] != external:
                    raise InputIsolationError("read-only data root binding drifted")
            except (OSError, InputIsolationError, KeyError, TypeError) as exc:
                raise EngineExecutionError(str(exc)) from exc
        return value

    @staticmethod
    def _require_requirements_file(root: Path, relative_path: str) -> Path:
        try:
            resolved_root = root.resolve(strict=True)
            path = resolved_root
            for component in Path(relative_path).parts:
                path = path / component
                if path.is_symlink():
                    raise EngineExecutionError("requirements path symlinks are prohibited")
            resolved = path.resolve(strict=True)
            resolved.relative_to(resolved_root)
        except (OSError, ValueError) as exc:
            raise EngineExecutionError(
                "requirements path must resolve to a regular file in the workspace"
            ) from exc
        if not resolved.is_file():
            raise EngineExecutionError(
                "requirements path must resolve to a regular file in the workspace"
            )
        return resolved

    def _project_requirements_file(self, destination: Path, relative_path: str) -> None:
        """Include only the explicitly configured source when Git ignores it."""
        target = destination / relative_path
        if target.exists() or target.is_symlink():
            self._require_requirements_file(destination, relative_path)
            return
        source = self._require_requirements_file(self.workspace, relative_path)
        before = source.read_bytes()
        ancestor = destination
        for component in Path(relative_path).parts[:-1]:
            ancestor = ancestor / component
            if ancestor.is_symlink():
                raise EngineExecutionError('requirements path symlinks are prohibited')
        target.parent.mkdir(parents=True, exist_ok=True)
        # Stage outside the candidate so an interrupted copy cannot become source
        # authority on retry or leave execution residue in the candidate identity.
        temporary = destination.parent / f".requirements-init-{uuid.uuid4().hex}.tmp"
        try:
            shutil.copy2(source, temporary)
            if source.read_bytes() != before or temporary.read_bytes() != before:
                raise EngineExecutionError("requirements source changed during projection")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        self._require_requirements_file(destination, relative_path)

    def _require_canonical_workspace(self, config: dict) -> Path:
        expected_path = self._task_dir(config["task_id"]) / "workspace"
        raw_path = config.get("canonical_workspace_path")
        if not isinstance(raw_path, (str, os.PathLike)) or not str(raw_path).strip():
            raise EngineExecutionError("canonical task workspace binding is invalid")
        try:
            configured_path = Path(raw_path)
            if configured_path != expected_path or configured_path.is_symlink():
                raise EngineExecutionError("canonical task workspace binding is invalid")
            configured = configured_path.resolve(strict=True)
            expected = expected_path.resolve(strict=True)
        except (KeyError, OSError, TypeError) as exc:
            raise EngineExecutionError("canonical task workspace is missing") from exc
        if configured != expected or not configured.is_dir():
            raise EngineExecutionError("canonical task workspace binding is invalid")
        if config.get("workspace_identity") != f"task://{config['task_id']}/workspace":
            raise EngineExecutionError("canonical task workspace identity is invalid")
        return configured

    def _bind_task_conversation(
        self, task_id: str, conversation_id: str, *, replace: bool = False
    ) -> None:
        config = self._config(task_id)
        existing = config.get("conversation_id")
        if existing not in {None, conversation_id} and not replace:
            raise EngineExecutionError("task conversation binding changed")
        if existing != conversation_id:
            updated = dict(config)
            updated["conversation_id"] = conversation_id
            self._atomic_json(self._task_dir(task_id) / "task.json", updated)

    def _round_numbers(self, task_id: str) -> list[int]:
        root = self._task_dir(task_id) / "rounds"
        if not root.exists():
            return []
        values = []
        for path in root.glob("round-*"):
            try:
                number = int(path.name.removeprefix("round-"))
            except ValueError:
                continue
            if (path / RoundStateStore.STATE_FILENAME).is_file():
                values.append(number)
        return sorted(values)

    def _store(self, task_id: str, round_number: int) -> RoundStateStore:
        return RoundStateStore(
            self._task_dir(task_id) / "rounds" / f"round-{round_number}",
            round_number=round_number,
        )

    def _collect_prior_admitted_findings(
        self, task_id: str, current_round: int
    ) -> tuple[dict[str, Any], ...]:
        config = self._config(task_id)
        if 'current_round' in config:
            current = self._status_unchecked(task_id)
            from claude_agy_teamwork.round_state import obligation_packet
            return tuple(obligation_packet(x) for x in current.repair_obligations) if current else ()
        admitted: dict[str, dict[str, Any]] = {}
        for r in range(1, current_round + 1):
            try:
                store = self._store(task_id, r)
                state = store.load()
            except Exception:
                continue
            for obl in getattr(state, "repair_obligations", ()):
                if obl.finding_id not in admitted or obl.closure_criterion:
                    admitted[obl.finding_id] = {
                        "finding_id": obl.finding_id,
                        "closure_criterion": obl.closure_criterion,
                        "description": obl.description,
                        "rationale": obl.rationale,
                    }
            if getattr(state, "finding_decision_ref", None):
                try:
                    dec_data = store._read_bound_evidence(state.finding_decision_ref)
                    for d in dec_data.get("decisions", []):
                        if d.get("disposition") == "UPHOLD" or d.get("blocking"):
                            fid = d.get("finding_id")
                            if fid:
                                admitted[fid] = {
                                    "finding_id": fid,
                                    "closure_criterion": d.get("closure_criterion"),
                                    "description": d.get("description", ""),
                                    "rationale": d.get("rationale", ""),
                                }
                except Exception:
                    pass
        return tuple(admitted.values())

    def status(self, task_id: str) -> Optional[RoundState]:
        self._config(task_id)
        return self._status_unchecked(task_id)

    def _status_unchecked(self, task_id: str) -> Optional[RoundState]:
        config = self._config(task_id)
        if 'current_round' in config:
            number = config['current_round']
            if number is None:
                return None
            if not isinstance(number, int) or isinstance(number, bool) or number < 1:
                raise EngineExecutionError('invalid current round pointer')
            state = self._store(task_id, number).load()
            self._validate_latest_basis(config, state)
            return state
        numbers = self._round_numbers(task_id)
        if not numbers:
            return None
        try:
            state = self._store(task_id, numbers[-1]).load()
            if state.latest_basis is not None:
                raise EngineExecutionError('checkpoint migration is staged; replay migrate-checkpoint before resume')
            return state
        except RoundStateError as exc:
            raise EngineExecutionError(str(exc)) from exc

    def run(self, task_id: str, *, new_conversation: bool = False,
            local_db: Optional[str] = None, local_db_write: bool = False,
            local_db_python: Optional[str] = None, flutter_sdk: bool = False,
            interrupted_attempt: Optional[str] = None,
            expected_round: Optional[int] = None,
            expected_revision: Optional[int] = None,
            expected_conversation: Optional[str] = None) -> RoundState:
        try:
            options = validate_options(local_db, local_db_write, local_db_python)
        except LocalDBError as exc:
            raise EngineExecutionError(str(exc)) from exc
        with self._task_operation(task_id):
            # A killed harness parent leaves its unit ACTIVE; settle what is
            # provably dead before any dispatch quiescence check.
            finished = self.handoff.reconcile_dead_providers_before_dispatch(task_id)
            if finished is not None:
                # The persisted stream is judged by the normal settlement path.
                return self.recovery._recover_finish_locked(task_id, provider_evidence=finished)
            if flutter_sdk:
                if os.environ.get('CLAUDE_AGY_PROVIDER_CONTEXT') == '1':
                    raise EngineExecutionError('provider cannot configure host Flutter SDK capability')
                config = self._config(task_id)
                try:
                    binding = discover_flutter_sdk(self._require_canonical_workspace(config))
                except FlutterSDKError as exc:
                    raise EngineExecutionError(str(exc)) from exc
                if config.get('flutter_sdk') not in (None, binding):
                    raise EngineExecutionError('configured Flutter SDK binding cannot be changed on resume')
                if config.get('flutter_sdk') is None:
                    current = self._status_unchecked(task_id)
                    if current is not None and current.active_operation is not None:
                        raise EngineExecutionError('Flutter SDK setup requires an idle task')
                    workspace = self._require_canonical_workspace(config)
                    (self._task_dir(task_id) / 'provider-evidence').mkdir(exist_ok=True)
                    self._assert_handoff_quiescent(task_id, workspace)
                    config['flutter_sdk'] = binding
                    self._atomic_json(self._task_dir(task_id) / 'task.json', config)
            if options is not None:
                if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
                    raise EngineExecutionError("provider cannot configure host DB capability")
                config = self._config(task_id)
                previous = config.get("local_db")
                if previous is not None:
                    if not isinstance(previous, dict) or any(previous.get(k) != options[k] for k in ("database", "write", "interpreter")):
                        raise EngineExecutionError("configured local DB capability cannot be changed on resume")
                else:
                    current = self._status_unchecked(task_id)
                    if current is not None and current.active_operation is not None:
                        raise EngineExecutionError("DB capability setup requires an idle task")
                    workspace = self._require_canonical_workspace(config)
                    (self._task_dir(task_id) / "provider-evidence").mkdir(exist_ok=True)
                    self._assert_handoff_quiescent(task_id, workspace)
                    config["local_db"] = options
                    self._atomic_json(self._task_dir(task_id) / "task.json", config)
            try:
                return self._run_locked(task_id, new_conversation=new_conversation,
                    interrupted_attempt=interrupted_attempt, expected_round=expected_round,
                    expected_revision=expected_revision, expected_conversation=expected_conversation)
            except SafetyDecisionPending:
                return self._status_unchecked(task_id)

    def prepare_repair(self, task_id: str, *, predecessor_digest: str) -> RoundState:
        return self.revision.prepare_repair(task_id, predecessor_digest=predecessor_digest)


    def recover_generated(
        self, task_id: str, *, paths: tuple[str, ...], expected_round: int,
        expected_revision: int, provider_generated_confirmed: bool,
        root_recovery_exception: bool = False,
    ) -> dict[str, Any]:
        return self.handoff.recover_generated(task_id, paths=paths, expected_round=expected_round, expected_revision=expected_revision, provider_generated_confirmed=provider_generated_confirmed, root_recovery_exception=root_recovery_exception)


    def _recovery_protected_inputs(self, task_id: str, config: dict,
                                   state: RoundState) -> tuple[tuple[str, ...], tuple[str, ...]]:
        return self.handoff._recovery_protected_inputs(task_id, config, state)


    def _assert_handoff_quiescent(self, task_id: str, workspace: Path) -> None:
        return self.handoff._assert_handoff_quiescent(task_id, workspace)


    def _validate_interrupted_continuation(
        self, task_id: str, config: dict, state: Optional[RoundState], workspace: Path,
        attempt: str, expected_round: Optional[int], expected_revision: Optional[int],
        expected_conversation: Optional[str],
    ) -> datetime:
        return self.handoff._validate_interrupted_continuation(task_id, config, state, workspace, attempt, expected_round, expected_revision, expected_conversation)


    def _validate_handoff_unpublished(
        self, task_id: str, state: RoundState,
    ) -> None:
        return self.handoff._validate_handoff_unpublished(task_id, state)


    def _validate_production_handoff_lineage(
        self, task_id: str, config: dict, state: RoundState,
    ) -> None:
        return self.handoff._validate_production_handoff_lineage(task_id, config, state)


    def prepare_handoff(
        self, task_id: str, *, expected_round: int, expected_revision: int,
        expected_conversation: str, predecessor_digest: str, live_workspace_digest: str,
    ) -> RoundState:
        return self.handoff.prepare_handoff(task_id, expected_round=expected_round, expected_revision=expected_revision, expected_conversation=expected_conversation, predecessor_digest=predecessor_digest, live_workspace_digest=live_workspace_digest)


    def _validate_repair_history_lineage(self, task_id: str, state: RoundState) -> None:
        return self.handoff._validate_repair_history_lineage(task_id, state)


    def _validate_repair_obligation_binding(self, task_id: str, state: RoundState) -> None:
        return self.handoff._validate_repair_obligation_binding(task_id, state)


    def reconcile_dead_provider(self, task_id: str) -> dict[str, Any]:
        return self.handoff.reconcile_dead_provider(task_id)


    def abandon_provider(
        self, task_id: str, *, expected_round: int, expected_revision: int,
        expected_conversation: str, abandoned_registry_path: str,
        abandoned_registry_digest: str, abandoned_unit_id: str,
        abandoned_pid: int, abandoned_start_identity: str,
    ):
        return self.handoff.abandon_provider(task_id, expected_round=expected_round, expected_revision=expected_revision, expected_conversation=expected_conversation, abandoned_registry_path=abandoned_registry_path, abandoned_registry_digest=abandoned_registry_digest, abandoned_unit_id=abandoned_unit_id, abandoned_pid=abandoned_pid, abandoned_start_identity=abandoned_start_identity)


    def reframe(
        self,
        task_id: str,
        *,
        directive: str,
        finding_outcomes: dict[str, str],
        abandoned_registry_path: Optional[str] = None,
        abandoned_registry_digest: Optional[str] = None,
        abandoned_unit_id: Optional[str] = None,
        abandoned_pid: Optional[int] = None,
        abandoned_start_identity: Optional[str] = None,
    ) -> RoundState:
        return self.revision.reframe(task_id, directive=directive, finding_outcomes=finding_outcomes, abandoned_registry_path=abandoned_registry_path, abandoned_registry_digest=abandoned_registry_digest, abandoned_unit_id=abandoned_unit_id, abandoned_pid=abandoned_pid, abandoned_start_identity=abandoned_start_identity)


    def _run_locked(self, task_id: str, *, new_conversation: bool = False,
                    interrupted_attempt: Optional[str] = None,
                    expected_round: Optional[int] = None,
                    expected_revision: Optional[int] = None,
                    expected_conversation: Optional[str] = None) -> RoundState:
        return self.production._run_locked(task_id, new_conversation=new_conversation, interrupted_attempt=interrupted_attempt, expected_round=expected_round, expected_revision=expected_revision, expected_conversation=expected_conversation)


    @staticmethod
    def _restore_finish(payload: dict) -> FinishResult:
        from claude_agy_teamwork.engine_safety import SafetyDecisions
        return SafetyDecisions._restore_finish(payload)


    def _append_diagnostic(self, task_id: str, message: str) -> None:
        return self.safety._append_diagnostic(task_id, message)


    def _record_warning(self, task_id: str, warnings: list[str], state: RoundState, *,
                        candidate_path: Optional[Path] = None,
                        candidate_digest: Optional[str] = None,
                        finish: Optional[FinishResult] = None) -> None:
        return self.safety._record_warning(task_id, warnings, state, candidate_path=candidate_path, candidate_digest=candidate_digest, finish=finish)


    @staticmethod
    def _selected_candidate_approved(config: dict, state: RoundState) -> bool:
        from claude_agy_teamwork.engine_safety import SafetyDecisions
        return SafetyDecisions._selected_candidate_approved(config, state)


    def _require_no_warning_hold(self, task_id: str) -> None:
        return self.safety._require_no_warning_hold(task_id)


    def resolve_safety_warning(self, task_id: str, *, decision: str, reason: str) -> RoundState:
        return self.safety.resolve_safety_warning(task_id, decision=decision, reason=reason)


    def approve_finalize_retry(self, task_id: str, *, conversation_id: str,
                               candidate_digest: str, additional_attempts: int,
                               cause_resolution: str) -> RoundState:
        return self.safety.approve_finalize_retry(task_id, conversation_id=conversation_id, candidate_digest=candidate_digest, additional_attempts=additional_attempts, cause_resolution=cause_resolution)


    def _observe_snapshot_warning(self, task_id: str, state: RoundState, candidate: Path) -> bool:
        return self.safety._observe_snapshot_warning(task_id, state, candidate)


    def _resume_frozen(self, config: dict, state: RoundState) -> RoundState:
        return self.safety._resume_frozen(config, state)


    def import_review(self, task_id: str, *, review: dict[str, Any]) -> RoundState:
        return self.review.import_review(task_id, review=review)


    def decide(
        self,
        task_id: str,
        *,
        decisions: tuple[FindingDecision, ...],
    ) -> RoundState:
        return self.review.decide(task_id, decisions=decisions)


    def _decide_locked(
        self, task_id: str, *, decisions: tuple[FindingDecision, ...]
    ) -> RoundState:
        return self.review._decide_locked(task_id, decisions=decisions)


    def audit(
        self,
        task_id: str,
        **kwargs: Any,
    ) -> RoundState:
        return self.review.audit(task_id, **kwargs)


    def _audit_locked(self, task_id: str) -> RoundState:
        return self.review._audit_locked(task_id)


    def reopen(
        self,
        task_id: str,
        *,
        decisions: tuple[FindingDecision, ...],
    ) -> RoundState:
        return self.review.reopen(task_id, decisions=decisions)


    admit = reopen

    def _reopen_locked(
        self, task_id: str, *, decisions: tuple[FindingDecision, ...]
    ) -> RoundState:
        return self.review._reopen_locked(task_id, decisions=decisions)


    def _ensure_controls_dir(self, directory: Path | str) -> Path:
        return ensure_controls_directory(directory)

    def _execute_agy(self, kind: str, prompt: str, cwd: Path,
                     conversation_id: Optional[str],
                     conversation_observer: ConversationObserver,
                     *, interrupted_attempt: Optional[str] = None,
                     interrupted_binding: Optional[tuple[int, int, str]] = None,
                     recovery_of: tuple[str, ...] = ()) -> AgyExecutionResult:
        from claude_agy_teamwork.provider_runtime import ProviderCompletionError
        try:
            return self.production._execute_agy(kind, prompt, cwd, conversation_id, conversation_observer, interrupted_attempt=interrupted_attempt, interrupted_binding=interrupted_binding, recovery_of=recovery_of)
        except ProviderCompletionError as exc:
            # The service has completed evidence capture and independent teardown,
            # including failures that could not yield any parsed result.
            for original in (exc.termination_error, exc.callback_error):
                if isinstance(original, BaseException) and not isinstance(original, Exception):
                    raise original
            raise


    def withdraw_finish(self, task_id: str, *, provider_evidence: Path,
                        expected_round: int, expected_revision: int, conversation_id: str,
                        expected_finish_step: int, candidate_digest: str) -> dict:
        return self.recovery.withdraw_finish(task_id, provider_evidence=provider_evidence, expected_round=expected_round, expected_revision=expected_revision, conversation_id=conversation_id, expected_finish_step=expected_finish_step, candidate_digest=candidate_digest)


    def recover_finish(self, task_id: str, *, provider_evidence: Path,
                       root_recovery_exception: bool = False,
                       current_candidate_review: Optional[dict] = None,
                       provider_stream: Optional[Path] = None,
                       parent_notice_dispositions: Optional[dict] = None) -> RoundState:
        return self.recovery.recover_finish(task_id, provider_evidence=provider_evidence, root_recovery_exception=root_recovery_exception, current_candidate_review=current_candidate_review, provider_stream=provider_stream, parent_notice_dispositions=parent_notice_dispositions)


    @staticmethod
    def _require_conversation(observed: str, expected: str) -> None:
        if observed != expected:
            raise EngineExecutionError("Agy conversation binding changed")

    def _execute_audit(
        self, candidate_path: Path, candidate_digest: str, prompt: str
    ) -> AuditExecutionResult:
        return self.review._execute_audit(candidate_path, candidate_digest, prompt)


    def _execute_arbiter(
        self,
        candidate_path: Path,
        candidate_digest: str,
        review_generation: int,
        findings: tuple[dict, ...],
        goal: str,
        audit_digest: Optional[str] = None,
        finding_content_digest: Optional[str] = None,
        prior_admitted_findings: tuple[dict, ...] = (),
        **kwargs: Any,
    ) -> FindingArbiterResult:
        return self.review._execute_arbiter(candidate_path, candidate_digest, review_generation, findings, goal, audit_digest, finding_content_digest, prior_admitted_findings, **kwargs)


    def _candidate_algorithm(self, path: Path) -> str:
        return self.candidate._candidate_algorithm(path)


    def _candidate_digest(self, path: Path) -> str:
        return self.candidate._candidate_digest(path)


    def _ensure_workspace_repository_boundary(
        self, config: dict, workspace: Path
    ) -> Path:
        return self.candidate._ensure_workspace_repository_boundary(config, workspace)


    is_runtime_cache_artifact = staticmethod(is_runtime_cache_artifact)

    @staticmethod
    def _source_scope_digest(workspace: Path, scopes: tuple[str, ...]) -> str:
        from claude_agy_teamwork.engine_candidate import CandidateWorkspace
        return CandidateWorkspace._source_scope_digest(workspace, scopes)


    def _observed_binding_owner(self, task_id, store, observed, receipt, *, replace_task_binding=False, restore=False):
        def fields(config):
            return {key: config.get(key) for key in ('task_id', 'current_round', 'conversation_id')}
        def task_owner(action):
            config = self._config(task_id)
            current = fields(config)
            if action == 'check-bind':
                if config.get('conversation_id') not in {None, observed} and not replace_task_binding:
                    raise EngineExecutionError('task conversation binding changed')
                receipt['task_before'] = current
                receipt['task_intended'] = {**current, 'conversation_id': observed}
                receipt['task_actual'] = current
                receipt['task_status'] = 'unchanged'
                return
            if action == 'check-restore':
                if receipt.get('task_status') not in {'unchanged', 'committed'} or current != receipt['task_actual']:
                    raise EngineExecutionError('task binding owner drift or storage uncertainty')
                return
            restoration = action == 'restore'
            expected = receipt['task_actual'] if restoration else receipt['task_before']
            if current != expected:
                raise EngineExecutionError('task binding owner drift')
            target = receipt['task_before'] if restoration else receipt['task_intended']
            stage = 'task_restore' if restoration else 'task'
            receipt[stage + '_intended'] = target
            changed = current != target
            primary = None
            try:
                if changed:
                    if restoration:
                        self._atomic_json(self._task_dir(task_id) / 'task.json', {**config, 'conversation_id': target['conversation_id']})
                    else:
                        self._bind_task_conversation(task_id, observed, replace=replace_task_binding)
            except BaseException as exc:
                primary = exc
                raise
            finally:
                try:
                    actual = fields(self._config(task_id))
                    receipt[stage + '_actual'] = actual
                    receipt[stage + '_status'] = ('committed' if changed and actual == target else
                        'unchanged' if actual == current else 'unexpected')
                    if receipt[stage + '_status'] == 'unexpected':
                        raise EngineExecutionError('task binding write read-back drift')
                except BaseException as diagnostic:
                    receipt[stage + '_status'] = 'unreadable' if stage + '_actual' not in receipt else 'unexpected'
                    if primary is None: raise
                    primary.add_note('task binding read-back failed: ' + type(diagnostic).__name__ + ': ' + str(diagnostic))
        return store.transition_observed_binding(observed, receipt, task_owner, restore=restore)

    def _bind_observed_conversation(
        self, task_id: str, store: RoundStateStore, observed: str,
        *, replace_task_binding: bool = False, receipt=None,
    ) -> None:
        self._observed_binding_owner(task_id, store, observed, {} if receipt is None else receipt,
                                     replace_task_binding=replace_task_binding)

    def _restore_observed_conversation(self, task_id, store, receipt):
        if not receipt or 'round_before' not in receipt:
            return
        self._observed_binding_owner(task_id, store, None, receipt, restore=True)

    def _bind_handoff_observation(
        self, task_id: str, store: RoundStateStore, observed: str, predecessor: str, *, receipt=None,
    ) -> None:
        if observed == predecessor:
            raise EngineExecutionError("new Agy conversation reused predecessor identity")
        self._bind_observed_conversation(
            task_id, store, observed, replace_task_binding=True, receipt=receipt
        )

    def _require_round_snapshot(
        self, task_id: str, round_number: int, candidate_path: Path, *, area: str = 'snapshots'
    ) -> Path:
        return self.candidate._require_round_snapshot(task_id, round_number, candidate_path, area=area)


    @staticmethod
    def _validate_workspace_scope(root: Path, scopes: tuple[str, ...]) -> None:
        from claude_agy_teamwork.engine_candidate import CandidateWorkspace
        return CandidateWorkspace._validate_workspace_scope(root, scopes)


    @staticmethod
    def _out_of_scope_entries(root: Path, scopes: tuple[str, ...]) -> tuple[str, ...]:
        from claude_agy_teamwork.engine_candidate import CandidateWorkspace
        return CandidateWorkspace._out_of_scope_entries(root, scopes)


    def _note_out_of_scope(self, task_id: str, root: Path, scopes: tuple[str, ...]) -> tuple[str, ...]:
        """List out-of-scope entries as a non-blocking diagnostic; special entries raise."""
        outside = self._out_of_scope_entries(root, scopes)
        if outside:
            message = ("out-of-scope workspace entries excluded from candidate identity and snapshots: "
                       + ", ".join(sorted(outside)))
            if message not in self._config(task_id).get("diagnostics", []):
                self._append_diagnostic(task_id, message)
        return outside


    def _publish_snapshot(
        self,
        live_workspace: Path,
        snapshot_root: Path,
        scopes: tuple[str, ...],
        *,
        identity_root: str,
        warnings: Optional[list[str]] = None,
    ) -> tuple[Path, str]:
        return self.candidate._publish_snapshot(live_workspace, snapshot_root, scopes, identity_root=identity_root, warnings=warnings)


    @staticmethod
    def _make_owner_writable(root: Path) -> None:
        from claude_agy_teamwork.engine_candidate import CandidateWorkspace
        return CandidateWorkspace._make_owner_writable(root)


    @staticmethod
    def _project_workspace(workspace: Path, destination: Path,
                           scopes: tuple[str, ...]) -> Path:
        from claude_agy_teamwork.engine_candidate import CandidateWorkspace
        return CandidateWorkspace._project_workspace(workspace, destination, scopes)



# Backward import name now points at the single-state engine. Fresh execution
# has no external Gemini or legacy capsule path.
OrchestrationEngine = SimpleHarnessEngine
