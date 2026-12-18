"""Historical registry reconciliation and current provider handoff checks."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Callable, Optional, Protocol


from .execution_identity import (ExecutionUnitError, ProcessIdentity, ProcessRecord, ProcessObserver, ExecutionUnitClosureReceipt, ActiveProviderRegistry, AbandonedExecutionReceiptRef, EXECUTION_UNIT_REGISTRY_SCHEMA, EXECUTION_UNIT_ABANDONMENT_SCHEMA, EXECUTION_UNIT_CLOSURE_BOUND_SECONDS)

class _RecoveredProcessHandle:
    def __init__(self, pid: int) -> None:
        self.pid = pid

    def poll(self) -> None:
        return None


def find_unresolved_active_provider_registries(
    provider_evidence_root: Path | str,
) -> tuple[ActiveProviderRegistry, ...]:
    """Read-only inventory of ACTIVE registries lacking a valid abandonment receipt."""
    return _inventory_active_provider_registries(provider_evidence_root)[0]


def find_abandoned_provider_attempts(
    provider_evidence_root: Path | str,
) -> frozenset[Path]:
    """Read-only set of attempt directories whose ACTIVE registry is exactly abandoned.

    The abandonment receipt binding (digest/unit/direct/path) is validated by
    the same inventory used for handoff quiescence; an invalid binding raises.
    """
    return _inventory_active_provider_registries(provider_evidence_root)[1]


def _inventory_active_provider_registries(
    provider_evidence_root: Path | str,
) -> tuple[tuple[ActiveProviderRegistry, ...], frozenset[Path]]:
    root = Path(provider_evidence_root).resolve()
    if not root.exists():
        return (), frozenset()
    if not root.is_dir():
        raise ExecutionUnitError("provider evidence root is invalid")
    unresolved: list[ActiveProviderRegistry] = []
    abandoned: set[Path] = set()
    for registry_path in sorted(
        root.glob("work-*/execution-unit/execution-unit-registry.json")
    ):
        if registry_path.is_symlink() or not registry_path.is_file():
            raise ExecutionUnitError("provider execution-unit registry path is invalid")
        raw = registry_path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ExecutionUnitError("provider execution-unit registry is invalid") from exc
        if not isinstance(value, dict) or value.get("schema_version") != EXECUTION_UNIT_REGISTRY_SCHEMA:
            raise ExecutionUnitError("provider execution-unit registry schema is invalid")
        state = value.get("state")
        if state not in {"BASELINED", "ACTIVE", "UNCERTAIN", "CLOSED"}:
            raise ExecutionUnitError("provider execution-unit registry state is invalid")
        if state != "ACTIVE":
            continue
        unit_id = value.get("unit_id")
        try:
            direct = ProcessIdentity.from_dict(value.get("direct_identity"))
        except ValueError as exc:
            raise ExecutionUnitError(
                "ACTIVE provider execution-unit identity is invalid"
            ) from exc
        if not isinstance(unit_id, str) or not unit_id.strip():
            raise ExecutionUnitError("ACTIVE provider execution-unit id is invalid")
        if (registry_path.parent / "execution-unit-closure.json").exists():
            raise ExecutionUnitError(
                "ACTIVE provider execution-unit has an inconsistent closure receipt"
            )
        abandonment_path = registry_path.parent / "execution-unit-abandonment.json"
        if abandonment_path.exists():
            if abandonment_path.is_symlink() or not abandonment_path.is_file():
                raise ExecutionUnitError(
                    "provider execution-unit abandonment receipt path is invalid"
                )
            try:
                abandonment = json.loads(abandonment_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ExecutionUnitError(
                    "provider execution-unit abandonment receipt is invalid"
                ) from exc
            if (
                not isinstance(abandonment, dict)
                or abandonment.get("schema_version") != EXECUTION_UNIT_ABANDONMENT_SCHEMA
                or abandonment.get("status") != "ABANDONED_UNKNOWN"
                or abandonment.get("quiescent") is not False
                or abandonment.get("unit_id") != unit_id
                or abandonment.get("registry_path") != str(registry_path.resolve())
                or abandonment.get("registry_digest") != digest
                or abandonment.get("direct_identity") != direct.to_dict()
            ):
                raise ExecutionUnitError(
                    "provider execution-unit abandonment receipt binding is invalid"
                )
            abandoned.add(registry_path.parent.parent)
            continue
        unresolved.append(ActiveProviderRegistry(
            path=str(registry_path.resolve()),
            digest=digest,
            unit_id=unit_id,
            direct_identity=direct,
        ))
    return tuple(unresolved), frozenset(abandoned)



def assert_provider_handoff_quiescent(
    provider_evidence_root: Path | str,
    *,
    expected_quarantine: Path | str,
    observer: Optional[ProcessObserver] = None,
) -> None:
    """Assert current handoff safety without writing evidence or signaling workers.

    CLOSED receipts and exactly bound historical abandonments must account for
    every work attempt. Abandonment remains non-quiescent historical evidence;
    only a fresh full snapshot establishes absence for this handoff check.
    The caller owns the idle boundary and must prevent concurrent dispatch.
    """
    try:
        root = Path(provider_evidence_root)
        quarantine = Path(expected_quarantine)
        for directory in (root, quarantine):
            if directory.is_symlink() or not directory.is_dir():
                raise ExecutionUnitError(f"handoff directory is invalid: {directory}")
        root = root.resolve(strict=True)
        quarantine = quarantine.resolve(strict=True)
        attempts = sorted(path for path in root.iterdir() if path.name.startswith("work-"))
        # Enumerate attempts, not just matching registry files: partial launches
        # with no registry must not disappear from the inventory.
        for attempt in attempts:
            unit = attempt / "execution-unit"
            for directory in (attempt, unit):
                if directory.is_symlink() or not directory.is_dir():
                    raise ExecutionUnitError(f"handoff attempt directory is invalid: {directory}")
            for path in unit.iterdir():
                if path.is_symlink() or not path.is_file():
                    raise ExecutionUnitError(f"handoff evidence file is invalid: {path}")
            if not (unit / "execution-unit-registry.json").is_file():
                raise ExecutionUnitError(f"handoff registry is missing: {unit}")

        # Reuse the existing digest/unit/direct/path abandonment binding checks.
        if find_unresolved_active_provider_registries(root):
            raise ExecutionUnitError("handoff has an unresolved ACTIVE provider unit")
        recorded: set[ProcessIdentity] = set()
        for attempt in attempts:
            registry = attempt / "execution-unit" / "execution-unit-registry.json"
            value = json.loads(registry.read_bytes())
            state = value["state"]
            if state not in {"CLOSED", "ACTIVE"}:
                raise ExecutionUnitError(f"handoff provider unit is {state}: {registry}")
            unit_id = value.get("unit_id")
            if not isinstance(unit_id, str) or not unit_id.strip():
                raise ExecutionUnitError("handoff unit id is invalid")
            if value.get("quarantine_path") != str(quarantine):
                raise ExecutionUnitError("handoff registry quarantine binding is invalid")
            direct = ProcessIdentity.from_dict(value.get("direct_identity"))
            rows = value.get("owned_identities")
            if not isinstance(rows, list):
                raise ExecutionUnitError("handoff registry ownership is invalid")
            owned: set[ProcessIdentity] = set()
            for row in rows:
                if not isinstance(row, dict) or set(row) != {"pid", "os_start_identity", "depth"}:
                    raise ExecutionUnitError("handoff owned identity is malformed")
                depth = row["depth"]
                if isinstance(depth, bool) or not isinstance(depth, int) or depth < 0:
                    raise ExecutionUnitError("handoff owned identity depth is invalid")
                owned.add(ProcessIdentity.from_dict({
                    "pid": row["pid"], "os_start_identity": row["os_start_identity"],
                }))
            if len(owned) != len(rows) or direct not in owned:
                raise ExecutionUnitError("handoff registry direct/owned binding is invalid")
            if state == "CLOSED":
                receipt = ExecutionUnitClosureReceipt.from_dict(json.loads(
                    registry.with_name("execution-unit-closure.json").read_bytes()
                ))
                if (
                    not receipt.quiescent
                    or receipt.unit_id != unit_id
                    or receipt.quarantine_path != str(quarantine)
                    or receipt.registry_path != str(registry)
                    or receipt.direct_identity != direct
                    or set(receipt.observed_owned_identities) != owned
                ):
                    raise ExecutionUnitError("handoff closure receipt binding is invalid")
            else:
                abandonment = json.loads(
                    registry.with_name("execution-unit-abandonment.json").read_bytes()
                )
                abandoned_owned = abandonment.get("owned_identities")
                if (
                    abandonment.get("quarantine_path") != str(quarantine)
                    or not isinstance(abandoned_owned, list)
                    or len(abandoned_owned) != len(owned)
                    or {ProcessIdentity.from_dict(row) for row in abandoned_owned} != owned
                ):
                    raise ExecutionUnitError("handoff abandonment ownership binding is invalid")
            recorded.update(owned)

        _assert_provider_processes_absent(root, quarantine, recorded, observer)
    except ExecutionUnitError:
        raise
    except Exception as exc:
        raise ExecutionUnitError(f"provider handoff quiescence could not be proven: {exc}") from exc


def _confirmed_exiting(
    observer: ProcessObserver, record: ProcessRecord, deadline: float,
) -> bool:
    """Fail closed: True only for an observed dead or exiting kernel state.

    Linux reports Z (zombie) or X/x (dead) as the state letter; Darwin ``ps``
    reports Z as the run state and E (P_WEXIT) among the trailing flags, where
    a trailing X means traced and S means FIFO paging, not an exit.
    """
    lookup = getattr(observer, "process_state", None)
    if not callable(lookup):
        return False
    try:
        state = lookup(record.identity.pid, deadline=deadline)
    except Exception:
        return False
    if not isinstance(state, str) or not state:
        return False
    return state[0] in {"Z", "X", "x"} or "E" in state[1:]


def _assert_provider_processes_absent(
    root: Path, quarantine: Path, recorded: set[ProcessIdentity],
    observer: Optional[ProcessObserver],
) -> None:
    """Read-only complete process inventory shared by abandonment and handoff."""
    from . import execution_unit
    try:
        process_observer = observer if observer is not None else execution_unit.PosixProcessObserver()
        deadline = time.monotonic() + EXECUTION_UNIT_CLOSURE_BOUND_SECONDS
        snapshot = process_observer.snapshot(deadline=deadline)
        if time.monotonic() > deadline:
            raise ExecutionUnitError("handoff process observation exceeded deadline")
        if not isinstance(snapshot, tuple) or any(
            not isinstance(record, ProcessRecord) for record in snapshot
        ):
            raise ExecutionUnitError("handoff observer returned an invalid snapshot")
        # Construction is read-only; do not call refresh/_observe/close, which
        # persist state. Reuse only the supervisor's path ownership predicate.
        ownership = execution_unit.ExecutionUnitSupervisor(
            unit_id="handoff-check", quarantine_path=quarantine,
            evidence_root=root, observer=process_observer,
        )
        for record in snapshot:
            if record.identity in recorded:
                raise ExecutionUnitError(f"handoff recorded process is still live: {record.identity.pid}")
            # A full snapshot includes other-user system processes whose CWD
            # may legitimately be unavailable. They are not same-user provider
            # candidates; exact recorded ownership above always takes priority.
            if record.cwd is None and record.uid is not None and record.uid != os.geteuid():
                continue
            # The PID-namespace init is never launched by a provider, even when
            # it shares our UID but withholds its CWD (container init).
            if record.cwd is None and record.identity.pid == 1:
                continue
            # A same-user process whose CWD is withheld only because the kernel
            # has confirmed it dead (zombie) or exiting is not a provider writer.
            if record.cwd is None and _confirmed_exiting(process_observer, record, deadline):
                continue
            if not isinstance(record.cwd, str) or not record.cwd or not Path(record.cwd).is_absolute():
                raise ExecutionUnitError(f"handoff live process cwd is unobservable: {record.identity.pid}")
            # Resolve here so filesystem errors cannot be swallowed by the
            # ownership predicate and misclassified as an unrelated process.
            cwd = str(Path(record.cwd).resolve())
            if ownership._is_in_quarantine(cwd):
                raise ExecutionUnitError(f"handoff quarantine process is still live: {record.identity.pid}")
    except ExecutionUnitError:
        raise
    except Exception as exc:
        raise ExecutionUnitError(f"provider process absence could not be proven: {exc}") from exc


def reconcile_abandoned_provider_execution_unit(
    provider_evidence_root: Path | str,
    *,
    registry_path: Path | str,
    expected_registry_digest: str,
    expected_unit_id: str,
    expected_direct_identity: ProcessIdentity,
    expected_quarantine: Path | str,
    observer: Optional[ProcessObserver] = None,
) -> AbandonedExecutionReceiptRef:
    """Bind and abandon one caller-selected dead ACTIVE provider unit."""
    from . import execution_unit
    root = Path(provider_evidence_root).resolve()
    if not root.is_dir():
        raise ExecutionUnitError("provider evidence root is missing")
    try:
        selected = Path(registry_path).resolve(strict=True)
        relative = selected.relative_to(root)
    except (OSError, ValueError) as exc:
        raise ExecutionUnitError(
            "selected provider execution-unit registry is outside task evidence"
        ) from exc
    if (
        len(relative.parts) != 3
        or not relative.parts[0].startswith("work-")
        or relative.parts[1] != "execution-unit"
        or relative.parts[2] != "execution-unit-registry.json"
        or selected.is_symlink()
        or not selected.is_file()
    ):
        raise ExecutionUnitError("selected provider execution-unit registry path is invalid")
    if (
        not isinstance(expected_registry_digest, str)
        or len(expected_registry_digest) != 64
    ):
        raise ExecutionUnitError("expected provider registry digest is invalid")
    try:
        int(expected_registry_digest, 16)
    except ValueError as exc:
        raise ExecutionUnitError("expected provider registry digest is invalid") from exc
    if not isinstance(expected_unit_id, str) or not expected_unit_id.strip():
        raise ExecutionUnitError("expected provider execution-unit id is invalid")
    if not isinstance(expected_direct_identity, ProcessIdentity):
        raise ExecutionUnitError("expected direct process identity is invalid")
    quarantine = Path(expected_quarantine).resolve(strict=True)
    process_observer = observer or execution_unit.PosixProcessObserver()
    raw = selected.read_bytes()
    actual_digest = hashlib.sha256(raw).hexdigest()
    if actual_digest != expected_registry_digest:
        raise ExecutionUnitError("selected provider registry digest changed")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ExecutionUnitError("provider execution-unit registry is invalid") from exc
    if not isinstance(value, dict) or value.get("schema_version") != EXECUTION_UNIT_REGISTRY_SCHEMA:
        raise ExecutionUnitError("provider execution-unit registry schema is invalid")
    if value.get("state") != "ACTIVE":
        raise ExecutionUnitError("selected provider execution-unit is not ACTIVE")
    if value.get("unit_id") != expected_unit_id:
        raise ExecutionUnitError("selected provider execution-unit id changed")
    if (selected.parent / "execution-unit-closure.json").exists():
        raise ExecutionUnitError("selected ACTIVE provider unit already has a closure receipt")
    try:
        bound_quarantine = Path(value["quarantine_path"]).resolve(strict=True)
    except (KeyError, OSError, TypeError) as exc:
        raise ExecutionUnitError(
            "provider execution-unit quarantine binding is invalid"
        ) from exc
    if bound_quarantine != quarantine:
        raise ExecutionUnitError(
            "provider execution-unit quarantine binding mismatches workspace"
        )
    owned_rows = value.get("owned_identities")
    if not isinstance(owned_rows, list):
        raise ExecutionUnitError("provider execution-unit ownership is invalid")
    try:
        owned = tuple(sorted({
            ProcessIdentity.from_dict({
                "pid": row.get("pid"),
                "os_start_identity": row.get("os_start_identity"),
            })
            for row in owned_rows
            if isinstance(row, dict)
        }))
        direct = ProcessIdentity.from_dict(value.get("direct_identity"))
    except (TypeError, ValueError) as exc:
        raise ExecutionUnitError(
            "provider execution-unit process identity is invalid"
        ) from exc
    if (
        len(owned) != len(owned_rows)
        or direct != expected_direct_identity
        or direct not in owned
    ):
        raise ExecutionUnitError("provider execution-unit ACTIVE identity changed")
    for identity in owned:
        observed = process_observer.identity_for_pid(identity.pid)
        if observed == identity:
            raise ExecutionUnitError(
                f"provider execution-unit process is still live: pid {identity.pid}"
            )
    _assert_provider_processes_absent(root, quarantine, set(owned), process_observer)
    receipt = {
        "schema_version": EXECUTION_UNIT_ABANDONMENT_SCHEMA,
        "status": "ABANDONED_UNKNOWN",
        "quiescent": False,
        "unit_id": expected_unit_id,
        "quarantine_path": str(quarantine),
        "direct_identity": direct.to_dict(),
        "owned_identities": [item.to_dict() for item in owned],
        "registry_path": str(selected),
        "registry_digest": actual_digest,
        "observer_backend": process_observer.backend,
        "observer_version": process_observer.version,
    }
    return execution_unit._write_json_once(
        selected.parent / "execution-unit-abandonment.json", receipt
    )


STREAM_EVIDENCE_FILENAMES = ("agy.stdout.ndjson", "agy.stdout.partial.ndjson")


def provider_stream_available(attempt: Path, outcome: Optional[dict]) -> bool:
    """True when redacted provider output of this attempt was persisted anywhere."""
    if any((attempt / name).is_file() and not (attempt / name).is_symlink()
           for name in STREAM_EVIDENCE_FILENAMES):
        return True
    return isinstance(outcome, dict) and isinstance(outcome.get("provider_stream_projection"), str)


def reconcile_dead_provider_attempts(
    provider_evidence_root: Path | str,
    *,
    expected_quarantine: Path | str,
    current_digests: Callable[[], tuple[str, str]],
    observer: Optional[ProcessObserver] = None,
) -> tuple[dict, ...]:
    """Classify WORK attempts and settle provider units whose harness parent died.

    A normal run always closes its unit (CLOSED plus a closure receipt) before
    the harness parent persists the final stream, so an ACTIVE registry without
    any receipt only remains when the harness parent itself was killed. Such an
    attempt is dead only when every recorded identity is absent and a fresh
    full snapshot shows no live process in the quarantine; anything less
    proven raises before evidence is written.

    RECOVER_FINISHED: the original finish observation still binds the current
    candidate/source scope, its conversation was recorded and its redacted
    stream was persisted. The unit is closed observation-only so the normal
    recover-finish settlement judges that stream. Every other dead attempt
    is ABANDONED with the exact ABANDONED_UNKNOWN receipt.
    """
    from . import execution_unit
    root_path = Path(provider_evidence_root)
    if not root_path.exists():
        return ()
    if root_path.is_symlink() or not root_path.is_dir():
        raise ExecutionUnitError("provider evidence root is invalid")
    root = root_path.resolve(strict=True)
    quarantine = Path(expected_quarantine).resolve(strict=True)
    unresolved, abandoned = _inventory_active_provider_registries(root)
    rows: list[dict] = []
    for attempt in sorted(path for path in root.iterdir() if path.name.startswith("work-")):
        registry = attempt / "execution-unit" / "execution-unit-registry.json"
        row = {"attempt": str(attempt), "registry_path": str(registry)}
        if attempt in abandoned:
            rows.append(row | {"classification": "ALREADY_ABANDONED"})
        elif not any(item.path == str(registry) for item in unresolved):
            state = None
            if registry.is_file() and not registry.is_symlink():
                state = json.loads(registry.read_bytes()).get("state")
            rows.append(row | {"classification": "CLOSED" if state == "CLOSED" else "NOT_ACTIVE",
                               "registry_state": state})
    if not unresolved:
        return tuple(rows)
    process_observer = observer or execution_unit.PosixProcessObserver()
    recorded: set[ProcessIdentity] = set()
    for item in unresolved:
        value = json.loads(Path(item.path).read_bytes())
        if value.get("quarantine_path") != str(quarantine):
            raise ExecutionUnitError(
                "dead provider reconciliation quarantine binding mismatches workspace"
            )
        owned_rows = value.get("owned_identities")
        if not isinstance(owned_rows, list):
            raise ExecutionUnitError("provider execution-unit ownership is invalid")
        owned = {
            ProcessIdentity.from_dict({
                "pid": entry.get("pid"), "os_start_identity": entry.get("os_start_identity"),
            })
            for entry in owned_rows if isinstance(entry, dict)
        }
        if len(owned) != len(owned_rows) or item.direct_identity not in owned:
            raise ExecutionUnitError("provider execution-unit ACTIVE identity is invalid")
        for identity in owned:
            if process_observer.identity_for_pid(identity.pid) == identity:
                raise ExecutionUnitError(
                    f"provider execution-unit process is still live: pid {identity.pid}"
                )
        recorded.update(owned)
    # One fresh full inventory proves no recorded or detached quarantine process
    # is live before any evidence is written.
    _assert_provider_processes_absent(root, quarantine, recorded, process_observer)
    digests: Optional[tuple[str, str]] = None
    for item in unresolved:
        registry = Path(item.path)
        attempt = registry.parent.parent
        row = {"attempt": str(attempt), "registry_path": item.path}
        outcome_path = attempt / "outcome.json"
        outcome = None
        if outcome_path.exists():
            if outcome_path.is_symlink() or not outcome_path.is_file():
                raise ExecutionUnitError("dead provider outcome path is invalid")
            outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
            if not isinstance(outcome, dict):
                raise ExecutionUnitError("dead provider outcome is invalid")
            if outcome.get("settled") is True or outcome.get("finish") is not None:
                raise ExecutionUnitError(
                    "ACTIVE provider unit has a settled outcome; explicit recovery required"
                )
        observed = outcome.get("finish_observation") if outcome else None
        if observed and isinstance(observed, dict):
            if digests is None:
                digests = current_digests()
            current = (observed.get("candidate_digest"), observed.get("source_scope_digest")) == digests
            if (current and provider_stream_available(attempt, outcome)
                    and isinstance(outcome.get("conversation_id"), str)):
                reconcile_provider_closure_storage(
                    root, expected_quarantine=quarantine, observer=process_observer,
                    attempts=frozenset({attempt}))
                rows.append(row | {"classification": "RECOVER_FINISHED",
                                   "reason": "observed finish still binds the candidate and its stream was persisted"})
                continue
            reason = ("observed finish was never persisted as a stream" if current
                      else "observed finish no longer binds the current candidate/source")
        else:
            reason = "no finish was observed before the harness parent died"
        receipt = reconcile_abandoned_provider_execution_unit(
            root, registry_path=registry, expected_registry_digest=item.digest,
            expected_unit_id=item.unit_id, expected_direct_identity=item.direct_identity,
            expected_quarantine=quarantine, observer=process_observer,
        )
        rows.append(row | {"classification": "ABANDONED", "reason": reason,
                           "receipt_path": receipt.path, "receipt_digest": receipt.digest})
    return tuple(sorted(rows, key=lambda entry: entry["attempt"]))


def reconcile_stale_execution_units(
    rounds_root: Path | str,
    *,
    observer: Optional[ProcessObserver] = None,
) -> tuple[ExecutionUnitClosureReceipt, ...]:
    """Close same-task ACTIVE/UNCERTAIN registries before a new round is prepared."""
    from . import execution_unit
    root = Path(rounds_root).resolve()
    if not root.exists():
        return ()
    process_observer = observer or execution_unit.PosixProcessObserver()
    receipts: list[ExecutionUnitClosureReceipt] = []
    for registry_path in sorted(root.glob("round-*/evidence/execution-unit-registry.json")):
        try:
            value = json.loads(registry_path.read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise ValueError("registry must be an object")
            if value.get("schema_version") != EXECUTION_UNIT_REGISTRY_SCHEMA:
                raise ValueError("registry schema is unsupported")
            state = value.get("state")
            if state not in {"BASELINED", "ACTIVE", "UNCERTAIN"}:
                continue
            unit_id = value["unit_id"]
            quarantine = Path(value["quarantine_path"]).resolve(strict=True)
            capsule_path = registry_path.parent.parent / "capsule.json"
            capsule = json.loads(capsule_path.read_text(encoding="utf-8"))
            if Path(capsule["quarantine_path"]).resolve(strict=True) != quarantine:
                raise ValueError("stale registry quarantine binding mismatches capsule")
            baseline = {
                ProcessIdentity.from_dict(item)
                for item in value["baseline_identities"]
            }
            owned_rows = value["owned_identities"]
            if not isinstance(owned_rows, list):
                raise ValueError("stale owned identities must be a list")
            owned: dict[ProcessIdentity, int] = {}
            for row in owned_rows:
                if not isinstance(row, dict):
                    raise ValueError("stale owned identity is malformed")
                identity = ProcessIdentity.from_dict(
                    {
                        "pid": row.get("pid"),
                        "os_start_identity": row.get("os_start_identity"),
                    }
                )
                depth = row.get("depth")
                if isinstance(depth, bool) or not isinstance(depth, int) or depth < 0:
                    raise ValueError("stale owned identity depth is malformed")
                owned[identity] = depth
            direct = (
                ProcessIdentity.from_dict(value["direct_identity"])
                if value.get("direct_identity") is not None
                else None
            )
            if state in {"BASELINED", "UNCERTAIN"} and not owned and direct is None:
                discovery = execution_unit.ExecutionUnitSupervisor(
                    unit_id=unit_id,
                    quarantine_path=quarantine,
                    evidence_root=registry_path.parent,
                    observer=process_observer,
                )
                discovery.baseline = baseline
                discovery.baseline_observed_at = float(
                    value.get("baseline_observed_at", 0.0)
                )
                discovery._baseline_established = True
                deadline = discovery.clock() + EXECUTION_UNIT_CLOSURE_BOUND_SECONDS
                observed = discovery._observe(deadline=deadline)
                candidates = [
                    record for record in observed
                    if record.identity not in baseline
                    and discovery._is_in_quarantine(record.cwd)
                ]
                if not candidates:
                    value["state"] = "CLOSED"
                    execution_unit._atomic_json(registry_path, value)
                    continue
                owned = {record.identity: 1 for record in candidates}
                direct = min(owned, key=lambda item: item.pid)
            if not unit_id or not owned or direct is None or direct not in owned:
                raise ValueError("stale registry lacks its direct owned identity")
        except Exception as exc:
            raise ExecutionUnitError(
                f"stale execution-unit registry is corrupt: {registry_path}: {exc}"
            ) from exc

        supervisor = execution_unit.ExecutionUnitSupervisor(
            unit_id=unit_id,
            quarantine_path=quarantine,
            evidence_root=registry_path.parent,
            observer=process_observer,
        )
        supervisor.baseline = baseline
        supervisor.baseline_observed_at = float(value.get("baseline_observed_at", 0.0))
        supervisor._baseline_established = True
        supervisor.owned = owned
        supervisor.direct_identity = direct
        try:
            observed_now = process_observer.snapshot(
                deadline=supervisor.clock() + 2.0
            )
            stored_by_pid = {identity.pid: identity for identity in owned}
            # A reused PID is a different process. Exclude that new identity so
            # exact old-quarantine CWD cannot turn a start-identity mismatch into
            # authority to signal it.
            supervisor.baseline.update(
                record.identity
                for record in observed_now
                if record.identity.pid in stored_by_pid
                and record.identity != stored_by_pid[record.identity.pid]
            )
            live = supervisor.refresh()
            receipt = supervisor.close(
                _RecoveredProcessHandle(direct.pid),
                forced=bool(live),
                primary_error="stale execution-unit reconciliation",
            )
        except Exception as exc:
            raise ExecutionUnitError(
                f"stale execution-unit reconciliation failed: {registry_path}: {exc}"
            ) from exc
        if not receipt.quiescent:
            raise ExecutionUnitError(
                f"stale execution-unit remains unresolved: {registry_path}"
            )
        receipts.append(receipt)
    return tuple(receipts)


def reconcile_provider_closure_storage(
    provider_evidence_root: Path | str, *, expected_quarantine: Path | str,
    observer: Optional[ProcessObserver] = None,
    attempts: Optional[frozenset[Path]] = None,
) -> tuple[ExecutionUnitClosureReceipt, ...]:
    """Repair partial closure storage only after a fresh, read-only absence proof.

    The engine owns serialization and preserves original failure diagnostics.
    This proves current process closure; it does not authorize a finish/candidate.
    No signal is authorized by this operation, including if a process reappears
    between the initial absence proof and the final closure observation.
    """
    from . import execution_unit
    root_path = Path(provider_evidence_root)
    quarantine_path = Path(expected_quarantine)
    if root_path.is_symlink() or quarantine_path.is_symlink():
        raise ExecutionUnitError('closure recovery directory is invalid')
    root = root_path.resolve(strict=True)
    quarantine = quarantine_path.resolve(strict=True)
    process_observer = observer or execution_unit.PosixProcessObserver()
    receipts = []
    for attempt in sorted(root.iterdir()):
        if not attempt.name.startswith('work-') or (attempts is not None and attempt not in attempts):
            continue
        registry = attempt / 'execution-unit' / 'execution-unit-registry.json'
        closure_path = registry.with_name('execution-unit-closure.json')
        # Historical outcome directories without OS evidence are outside this
        # repair's authority. The engine's existing handoff check still decides
        # whether their evidence is sufficient; never manufacture a registry.
        if not registry.exists() and not closure_path.exists():
            continue
        if attempt.is_symlink() or registry.parent.is_symlink() or registry.is_symlink():
            raise ExecutionUnitError('closure recovery registry path is invalid')
        try:
            value = json.loads(registry.read_bytes())
            if not isinstance(value, dict):
                raise ValueError('registry must be an object')
            if value.get('schema_version') != EXECUTION_UNIT_REGISTRY_SCHEMA:
                raise ValueError('registry schema is unsupported')
            state = value.get('state')
            if state not in {'ACTIVE', 'UNCERTAIN', 'CLOSED'}:
                raise ValueError('registry has no completed launch binding')
            if value.get('quarantine_path') != str(quarantine):
                raise ValueError('registry quarantine binding changed')
            unit_id = value.get('unit_id')
            if not isinstance(unit_id, str) or not unit_id.strip():
                raise ValueError('unit id is invalid')
            direct = ProcessIdentity.from_dict(value.get('direct_identity'))
            rows = value.get('owned_identities')
            if not isinstance(rows, list):
                raise ValueError('owned identities are invalid')
            owned = {}
            for row in rows:
                if not isinstance(row, dict) or set(row) != {'pid', 'os_start_identity', 'depth'}:
                    raise ValueError('owned identity is malformed')
                depth = row['depth']
                if type(depth) is not int or depth < 0:
                    raise ValueError('owned identity depth is invalid')
                identity = ProcessIdentity.from_dict({key: row[key] for key in ('pid', 'os_start_identity')})
                if identity in owned:
                    raise ValueError('owned identity is duplicated')
                owned[identity] = depth
            if direct not in owned:
                raise ValueError('direct identity is not owned')
            closure_path = registry.with_name('execution-unit-closure.json')
            original = None
            if closure_path.exists():
                if closure_path.is_symlink() or not closure_path.is_file():
                    raise ValueError('closure path is invalid')
                original = ExecutionUnitClosureReceipt.from_dict(json.loads(closure_path.read_bytes()))
                if (original.unit_id != unit_id or original.direct_identity != direct
                    or original.registry_path != str(registry.resolve())
                    or original.quarantine_path != str(quarantine)
                    or set(original.observed_owned_identities) != set(owned)):
                    raise ValueError('original closure binding changed')
            if state == 'CLOSED' and original is not None and original.quiescent:
                continue
            baseline = {ProcessIdentity.from_dict(row) for row in value.get('baseline_identities', [])}
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ExecutionUnitError(f'closure recovery registry is invalid: {exc}') from exc
        _assert_provider_processes_absent(root, quarantine, set(owned), process_observer)
        supervisor = execution_unit.ExecutionUnitSupervisor(unit_id=unit_id, quarantine_path=quarantine,
            evidence_root=registry.parent, observer=process_observer)
        supervisor.baseline = baseline
        supervisor.baseline_observed_at = float(value.get('baseline_observed_at', 0))
        supervisor._baseline_established = True
        supervisor.direct_identity = direct
        supervisor.owned = owned
        # Recovery is deliberately observation-only. If absence races a new
        # process, close records UNCERTAIN rather than terminating that process.
        receipt = supervisor.close(_RecoveredProcessHandle(direct.pid), forced=False, allow_signals=False)
        if not receipt.quiescent:
            raise ExecutionUnitError('closure recovery could not prove process absence')
        receipts.append(receipt)
    return tuple(receipts)
