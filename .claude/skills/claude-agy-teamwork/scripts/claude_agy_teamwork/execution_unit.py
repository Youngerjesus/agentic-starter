"""Bounded ownership and quiescence proof for one local Agy execution unit."""

from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import signal
import shutil
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Optional, Protocol


from .execution_identity import (
    ExecutionUnitError, ProcessIdentity, ProcessRecord, ProcessObserver,
    ExecutionUnitClosureReceipt, AbandonedExecutionReceiptRef, ActiveProviderRegistry,
    EXECUTION_UNIT_BACKEND_VERSION, EXECUTION_UNIT_RECEIPT_SCHEMA,
    EXECUTION_UNIT_REGISTRY_SCHEMA, EXECUTION_UNIT_CLOSURE_BOUND_SECONDS,
    EXECUTION_UNIT_ABANDONMENT_SCHEMA,
)
from .execution_observer import PosixProcessObserver

class ExecutionUnitPersistenceError(ExecutionUnitError, OSError):
    """Closure facts survive even when one or more independent writes fail."""
    def __init__(self, receipt, errors):
        self.receipt = receipt
        self.errors = tuple(errors)
        super().__init__('; '.join(errors))


@dataclass(frozen=True)
class ClaudeToolingExecutionUnitAdapter:
    """Claude-tooling-only task roots; never treats the repository as quarantine."""

    repo_root: Path
    unit_root: Path
    quarantine_path: Path
    evidence_root: Path

    @classmethod
    def allocate(cls, repo_root: Path | str) -> "ClaudeToolingExecutionUnitAdapter":
        resolved_repo = Path(repo_root).resolve(strict=True)
        runtime_parent = resolved_repo / ".runtime"
        runtime_parent.mkdir(exist_ok=True)
        unit_root = Path(
            tempfile.mkdtemp(prefix="claude-tooling-unit-", dir=runtime_parent)
        ).resolve()
        quarantine = unit_root / "quarantine"
        evidence = unit_root / "evidence"
        quarantine.mkdir()
        evidence.mkdir()
        if resolved_repo in {unit_root, quarantine, evidence}:
            raise ExecutionUnitError("repository root cannot be an execution-unit root")
        return cls(resolved_repo, unit_root, quarantine, evidence)

    def dispose_if_quiescent(self, *, quiescent: bool, direct_reaped: bool) -> None:
        if not quiescent or not direct_reaped:
            raise ExecutionUnitError(
                "claude-tooling unit cannot be disposed before quiescence and reap"
            )
        try:
            self.unit_root.relative_to(self.repo_root / ".runtime")
        except ValueError as exc:
            raise ExecutionUnitError("claude-tooling unit root escaped repository runtime") from exc
        shutil.rmtree(self.unit_root)


def _atomic_json(path: Path, value: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, sort_keys=True, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _write_json_once(path: Path, value: dict[str, object]) -> AbandonedExecutionReceiptRef:
    """Create immutable evidence, or accept a byte-identical interrupted replay."""
    payload = (
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        + "\n"
    ).encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except FileExistsError:
        if path.read_bytes() != payload:
            raise ExecutionUnitError(
                "existing execution-unit abandonment receipt differs"
            )
    return AbandonedExecutionReceiptRef(
        path=str(path.resolve()), digest=hashlib.sha256(payload).hexdigest()
    )


class ExecutionUnitSupervisor:
    """Track and close the OS processes attributable to one Agy launch."""

    def __init__(
        self,
        *,
        unit_id: str,
        quarantine_path: Path | str,
        evidence_root: Path | str,
        observer: Optional[ProcessObserver] = None,
        scan_interval_seconds: float = 0.5,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(unit_id, str) or not unit_id.strip():
            raise ValueError("execution-unit id must be non-empty")
        if not 0 < scan_interval_seconds <= 1:
            raise ValueError("execution-unit scan interval must be in (0, 1]")
        self.unit_id = unit_id
        self.quarantine_path = Path(quarantine_path).resolve(strict=True)
        self.evidence_root = Path(evidence_root).resolve()
        self.registry_path = self.evidence_root / "execution-unit-registry.json"
        self.receipt_path = self.evidence_root / "execution-unit-closure.json"
        self.observer = observer or PosixProcessObserver()
        self.scan_interval_seconds = scan_interval_seconds
        self.clock = clock
        self.sleeper = sleeper
        self.baseline_observed_at = 0.0
        self.baseline: set[ProcessIdentity] = set()
        self._baseline_established = False
        self.owned: dict[ProcessIdentity, int] = {}
        self.direct_identity: Optional[ProcessIdentity] = None
        self.observer_errors: list[str] = []
        self.signal_stages: list[dict[str, object]] = []
        self._last_snapshot: tuple[ProcessRecord, ...] = ()
        self._closed: Optional[ExecutionUnitClosureReceipt] = None

    def _observe(
        self, *, identities_only: bool = False, deadline: Optional[float] = None
    ) -> tuple[ProcessRecord, ...]:
        try:
            if deadline is not None and self.clock() >= deadline:
                raise ExecutionUnitError("execution-unit closure deadline exhausted")
            identities = getattr(self.observer, "snapshot_identities", None)
            filtered = getattr(self.observer, "snapshot_excluding", None)
            if identities_only and callable(identities):
                observed = identities(deadline=deadline)
            elif self.baseline and callable(filtered):
                observed = filtered(
                    self.baseline,
                    known_owned=set(self.owned),
                    harness_pid=os.getpid(),
                    baseline_observed_at=self.baseline_observed_at,
                    deadline=deadline,
                )
            else:
                observed = self.observer.snapshot(deadline=deadline)
            if not isinstance(observed, tuple) or any(
                not isinstance(record, ProcessRecord) for record in observed
            ):
                raise ExecutionUnitError("observer returned an invalid process snapshot")
            if not identities_only:
                by_pid = {record.identity.pid: record for record in observed}
                owned_pgids = {
                    record.pgid
                    for record in observed
                    if record.identity in self.owned
                }
                for record in observed:
                    if (
                        record.cwd is not None
                        or record.identity in self.owned
                        or record.identity in self.baseline
                    ):
                        continue
                    cursor = record
                    seen: set[int] = set()
                    classified = False
                    while cursor.ppid > 0 and cursor.ppid not in seen:
                        seen.add(cursor.ppid)
                        if cursor.ppid == os.getpid():
                            classified = True
                            break
                        parent = by_pid.get(cursor.ppid)
                        if parent is None:
                            break
                        if parent.identity in self.owned:
                            classified = True
                            break
                        cursor = parent
                    if not classified:
                        # UID and launch time make a process worth observing,
                        # but do not prove it belongs to this execution unit.
                        # The direct parent starts a fresh process group; a
                        # missing-CWD orphan remains attributable when it kept
                        # an owned group, while an independently launched app
                        # with its own group must not abort the producer.
                        if self.direct_identity is None:
                            plausibly_post_launch = (
                                record.uid == os.geteuid()
                                and record.start_epoch_seconds is not None
                                and record.start_epoch_seconds
                                >= self.baseline_observed_at - 1.0
                            )
                            if not plausibly_post_launch and (
                                record.uid is not None
                                and record.start_epoch_seconds is not None
                            ):
                                continue
                        elif record.pgid not in owned_pgids:
                            continue
                        raise ExecutionUnitError(
                            f"cwd is unobservable for unclassified live pid {record.identity.pid}"
                        )
            if deadline is not None and self.clock() > deadline:
                raise ExecutionUnitError("execution-unit observation exceeded closure deadline")
            self._last_snapshot = observed
            return observed
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            self.observer_errors.append(message)
            self._persist_registry("UNCERTAIN")
            raise ExecutionUnitError(message) from exc

    def establish_baseline(self) -> None:
        if self._baseline_established:
            raise ExecutionUnitError("execution-unit baseline is already established")
        self.baseline_observed_at = time.time()
        observed = self._observe(identities_only=True)
        self.baseline = {record.identity for record in observed}
        self._baseline_established = True
        self._persist_registry("BASELINED")

    def attach_direct_parent(self, process: subprocess.Popen[object]) -> ProcessIdentity:
        if not self._baseline_established:
            raise ExecutionUnitError("execution-unit baseline is required before launch")
        inspect_pid = getattr(self.observer, "inspect_pid", None)
        observation_deadline = self.clock() + 2.0
        inspected = (
            inspect_pid(process.pid, deadline=observation_deadline)
            if callable(inspect_pid)
            else None
        )
        observed = (inspected,) if inspected is not None else self._observe()
        matches = [record for record in observed if record.identity.pid == process.pid]
        if len(matches) != 1:
            raise ExecutionUnitError("direct-parent identity is not observable")
        identity = matches[0].identity
        if identity in self.baseline or identity.pid == os.getpid():
            raise ExecutionUnitError("direct-parent identity collides with baseline/harness")
        self.direct_identity = identity
        self.owned[identity] = 0
        self.refresh(observed)
        self._persist_registry("ACTIVE")
        return identity

    def _is_in_quarantine(self, cwd: Optional[str]) -> bool:
        if not cwd:
            return False
        try:
            Path(cwd).resolve().relative_to(self.quarantine_path)
            return True
        except (OSError, ValueError):
            return False

    def refresh(
        self,
        observed: Optional[tuple[ProcessRecord, ...]] = None,
        *,
        persist: bool = True,
        deadline: Optional[float] = None,
    ) -> tuple[ProcessIdentity, ...]:
        snapshot = observed if observed is not None else self._observe(deadline=deadline)
        live_identities = {record.identity for record in snapshot}
        changed = True
        while changed:
            changed = False
            for record in snapshot:
                identity = record.identity
                if (
                    identity in self.baseline
                    or identity.pid == os.getpid()
                    or identity in self.owned
                ):
                    continue
                parent_depths = [
                    depth
                    for owned, depth in self.owned.items()
                    if owned in live_identities and owned.pid == record.ppid
                ]
                if parent_depths or self._is_in_quarantine(record.cwd):
                    self.owned[identity] = (
                        min(parent_depths) + 1 if parent_depths else 1
                    )
                    changed = True
        if persist:
            self._persist_registry("ACTIVE")
        live = {record.identity for record in snapshot}
        return tuple(sorted(identity for identity in self.owned if identity in live))

    def _persist_registry(self, state: str) -> None:
        _atomic_json(
            self.registry_path,
            {
                "schema_version": EXECUTION_UNIT_REGISTRY_SCHEMA,
                "unit_id": self.unit_id,
                "state": state,
                "quarantine_path": str(self.quarantine_path),
                "direct_identity": (
                    self.direct_identity.to_dict()
                    if self.direct_identity is not None
                    else None
                ),
                "baseline_identities": [
                    identity.to_dict() for identity in sorted(self.baseline)
                ],
                "baseline_observed_at": self.baseline_observed_at,
                "owned_identities": [
                    {**identity.to_dict(), "depth": depth}
                    for identity, depth in sorted(self.owned.items())
                ],
                "backend": self.observer.backend,
                "backend_version": self.observer.version,
            },
        )

    def _snapshot_live_owned(
        self, *, deadline: Optional[float] = None
    ) -> tuple[ProcessRecord, ...]:
        snapshot = self._observe(deadline=deadline)
        by_identity = {record.identity: record for record in snapshot}
        return tuple(
            by_identity[identity]
            for identity in self.refresh(snapshot, persist=False)
            if identity in by_identity
        )

    def _identity_is_current(
        self, identity: ProcessIdentity, *, deadline: float
    ) -> bool:
        if self.clock() >= deadline:
            raise ExecutionUnitError("execution-unit closure deadline exhausted")
        lookup = getattr(self.observer, "identity_for_pid", None)
        if not callable(lookup):
            raise ExecutionUnitError(
                "process observer cannot revalidate identity before signal"
            )
        observed = lookup(identity.pid, deadline=deadline)
        if observed is not None and not isinstance(observed, ProcessIdentity):
            raise ExecutionUnitError("process identity lookup returned invalid evidence")
        if self.clock() > deadline:
            raise ExecutionUnitError(
                "process identity revalidation exceeded closure deadline"
            )
        return observed == identity

    def _send_direct_interrupt(self, *, deadline: float) -> None:
        if self.direct_identity is None:
            return
        sent = False
        if self._identity_is_current(self.direct_identity, deadline=deadline):
            try:
                os.kill(self.direct_identity.pid, signal.SIGINT)
                sent = True
            except ProcessLookupError:
                pass
        self.signal_stages.append(
            {"stage": "SIGINT_DIRECT", "targets": [self.direct_identity.pid] if sent else []}
        )

    def _signal_owned(
        self,
        sig: signal.Signals,
        stage: str,
        *,
        deadline: float,
        live_records: Optional[tuple[ProcessRecord, ...]] = None,
    ) -> None:
        records = list(
            live_records
            if live_records is not None
            else self._snapshot_live_owned(deadline=deadline)
        )
        pid_targets: list[int] = []
        # Individual signaling is intentionally preferred. It is safe for mixed PGIDs,
        # preserves the PID+start-token check immediately before every signal, and
        # avoids signaling an unrelated process that joined a group between scans.
        remaining = sorted(
            records,
            key=lambda record: (self.owned.get(record.identity, 0), record.identity.pid),
            reverse=True,
        )
        for record in remaining:
            # The bounded per-PID lookup is constant-time and immediately precedes
            # each signal; it does not repeat a full process-table snapshot.
            if not self._identity_is_current(record.identity, deadline=deadline):
                continue
            try:
                os.kill(record.identity.pid, sig)
                pid_targets.append(record.identity.pid)
            except ProcessLookupError:
                pass
        self.signal_stages.append(
            {"stage": stage, "groups": [], "pids": pid_targets}
        )

    def _wait_until_empty(self, duration: float, *, closure_deadline: float) -> bool:
        deadline = min(self.clock() + duration, closure_deadline)
        while True:
            remaining = deadline - self.clock()
            if remaining <= 0:
                return False
            live = self._snapshot_live_owned(deadline=closure_deadline)
            if not live:
                return True
            remaining = deadline - self.clock()
            if remaining <= 0:
                return False
            self.sleeper(min(self.scan_interval_seconds, remaining))

    def close(
        self,
        process: subprocess.Popen[object],
        *,
        forced: bool,
        primary_error: str = "",
        allow_signals: bool = True,
    ) -> ExecutionUnitClosureReceipt:
        if self._closed is not None:
            return self._persist_closure(self._closed)
        closure_started = self.clock()
        closure_deadline = closure_started + EXECUTION_UNIT_CLOSURE_BOUND_SECONDS
        interrupt_deadline = min(closure_started + 1.0, closure_deadline)
        term_deadline = min(closure_started + 4.0, closure_deadline)
        kill_deadline = min(closure_started + 6.0, closure_deadline)
        empty_evidence: list[dict[str, object]] = []

        def record_error(exc: Exception) -> None:
            message = f"{type(exc).__name__}: {exc}"
            if message not in self.observer_errors:
                self.observer_errors.append(message)

        if forced and allow_signals:
            try:
                # The known direct identity can be revalidated without spending
                # the interrupt budget on another whole process-table snapshot.
                self._send_direct_interrupt(deadline=interrupt_deadline)
            except Exception as exc:
                record_error(exc)
            try:
                process.poll()
            except Exception as exc:
                record_error(exc)
        live_records: tuple[ProcessRecord, ...] = ()
        observation_failed = False
        term_sent = False
        kill_sent = False
        try:
            # One fresh observation drives the TERM decision. Reusing that exact
            # record set avoids another full Darwin cwd scan before signals, while
            # _signal_owned still revalidates PID+OS-start immediately per target.
            live_records = self._snapshot_live_owned(deadline=term_deadline)
            if live_records and allow_signals:
                self._signal_owned(
                    signal.SIGTERM,
                    "SIGTERM_OWNED",
                    deadline=term_deadline,
                    live_records=live_records,
                )
                term_sent = True
            process.poll()
        except Exception as exc:
            observation_failed = True
            record_error(exc)
            self.signal_stages.append(
                {
                    "stage": "SIGTERM_OWNED",
                    "groups": [],
                    "pids": [],
                    "observation_failed": True,
                }
            )

        if term_sent and self.clock() < closure_deadline:
            self.sleeper(min(0.25, closure_deadline - self.clock()))

        # Subsequent fresh observations serve directly as the two-empty proof.
        # A live observation is reused for the KILL decision and later as the
        # unresolved set, rather than being discarded and immediately repeated.
        while not observation_failed and self.clock() < closure_deadline:
            try:
                live_records = self._snapshot_live_owned(deadline=closure_deadline)
                process.poll()
                if live_records:
                    empty_evidence.clear()
                    if not allow_signals:
                        break
                    if not term_sent:
                        self._signal_owned(
                            signal.SIGTERM,
                            "SIGTERM_OWNED",
                            deadline=term_deadline,
                            live_records=live_records,
                        )
                        term_sent = True
                    elif not kill_sent:
                        self._signal_owned(
                            signal.SIGKILL,
                            "SIGKILL_OWNED",
                            deadline=kill_deadline,
                            live_records=live_records,
                        )
                        kill_sent = True
                    live_deadline = kill_deadline if kill_sent else closure_deadline
                    remaining = live_deadline - self.clock()
                    if remaining <= 0:
                        break
                    self.sleeper(min(self.scan_interval_seconds, remaining))
                    continue
                empty_evidence.append(
                    {
                        "ordinal": len(empty_evidence) + 1,
                        "observed_at": self.clock(),
                        "live_owned_count": 0,
                    }
                )
                if len(empty_evidence) == 2:
                    break
                remaining = closure_deadline - self.clock()
                if remaining < 0.25:
                    raise ExecutionUnitError(
                        "execution-unit closure deadline exhausted before empty proof"
                    )
                self.sleeper(0.25)
            except Exception as exc:
                observation_failed = True
                record_error(exc)
        try:
            process.poll()
        except Exception as exc:
            self.observer_errors.append(f"direct-parent reap observation failed: {exc}")
        unresolved: tuple[ProcessIdentity, ...]
        if observation_failed:
            unresolved = tuple(sorted(self.owned))
        else:
            unresolved = tuple(record.identity for record in live_records)
        quiescent = (
            self.direct_identity is not None
            and not self.observer_errors
            and not unresolved
            and len(empty_evidence) == 2
            and all(item["live_owned_count"] == 0 for item in empty_evidence)
        )
        receipt = ExecutionUnitClosureReceipt(
            schema_version=EXECUTION_UNIT_RECEIPT_SCHEMA,
            unit_id=self.unit_id,
            quarantine_path=str(self.quarantine_path),
            direct_identity=self.direct_identity,
            observed_owned_identities=tuple(sorted(self.owned)),
            observed_owned_count=len(self.owned),
            signal_stages=tuple(self.signal_stages),
            observer_errors=tuple(self.observer_errors),
            unresolved_identities=unresolved,
            consecutive_empty_evidence=tuple(empty_evidence),
            quiescent=quiescent,
            backend=self.observer.backend,
            backend_version=self.observer.version,
            registry_path=str(self.registry_path),
        )
        self._closed = receipt
        return self._persist_closure(receipt)

    def _persist_closure(self, receipt: ExecutionUnitClosureReceipt) -> ExecutionUnitClosureReceipt:
        # Storage faults are separate from OS facts. Attempt both independently,
        # retain the original receipt in memory, and never manufacture quiescence.
        errors = []
        try:
            _atomic_json(self.receipt_path, receipt.to_dict())
        except BaseException as exc:
            errors.append(f"closure receipt storage failed: {type(exc).__name__}: {exc}")
        try:
            self._persist_registry("CLOSED" if receipt.quiescent else "UNCERTAIN")
        except BaseException as exc:
            errors.append(f"closure registry storage failed: {type(exc).__name__}: {exc}")
        if errors:
            raise ExecutionUnitPersistenceError(receipt, errors)
        return receipt


from .execution_reconciliation import (
    find_unresolved_active_provider_registries, assert_provider_handoff_quiescent,
    reconcile_abandoned_provider_execution_unit, reconcile_stale_execution_units,
    reconcile_provider_closure_storage, reconcile_dead_provider_attempts,
    find_abandoned_provider_attempts, provider_stream_available,
)
