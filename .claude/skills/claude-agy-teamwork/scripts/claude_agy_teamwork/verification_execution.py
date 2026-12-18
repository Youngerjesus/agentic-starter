"""Task-local process ownership for repository verification leaves.

This domain is intentionally separate from the production Agy execution-unit
supervisor.  It observes only an exact leaf process group plus explicitly
registered detached units; it never scans same-UID processes or classifies by
repository cwd.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence


REGISTRY_SCHEMA = "claude-tooling-verification-domain-registry-v1"
RECEIPT_SCHEMA = "claude-tooling-verification-domain-closure-v1"
DOMAIN_VERSION = "task-local-process-group-v1"
_CLOSE_BOUND_SECONDS = 7.0


class VerificationOwnershipError(RuntimeError):
    """Verification ownership or quiescence could not be proven."""


def _observer_timeout(timeout: float, deadline: float | None) -> float:
    if deadline is None:
        return timeout
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise VerificationOwnershipError(
            "verification close deadline exhausted before observation"
        )
    return min(timeout, remaining)


@dataclass(frozen=True, order=True)
class VerificationProcessIdentity:
    pid: int
    os_start_identity: str
    pgid: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class VerificationClosureReceipt:
    schema_version: str
    domain_version: str
    unit_id: str
    state: str
    direct_identity: dict[str, object]
    registered_detached_identities: tuple[dict[str, object], ...]
    observed_owned_count: int
    signal_stages: tuple[dict[str, object], ...]
    observer_errors: tuple[str, ...]
    unresolved_identities: tuple[dict[str, object], ...]
    empty_observations: tuple[dict[str, object], ...]
    direct_reaped: bool
    quiescent: bool

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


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


class _TaskLocalObserver:
    """Observe only named PIDs and one exact process group."""

    @staticmethod
    def identity_for_pid(
        pid: int, *, timeout: float = 2.0, deadline: float | None = None
    ) -> VerificationProcessIdentity | None:
        if sys.platform == "darwin":
            from .darwin_verification_observer import identity_for_pid

            bound = time.monotonic() + _observer_timeout(timeout, deadline)
            try:
                identity = identity_for_pid(pid, bound)
            except (OSError, ValueError) as exc:
                raise VerificationOwnershipError(f"exact pid observation failed: {exc}") from exc
            return VerificationProcessIdentity(*identity) if identity is not None else None
        try:
            result = subprocess.run(
                ["/bin/ps", "-p", str(pid), "-o", "pid=,pgid=,lstart="],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=_observer_timeout(timeout, deadline),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise VerificationOwnershipError(f"exact pid observation failed: {exc}") from exc
        if result.returncode not in {0, 1}:
            raise VerificationOwnershipError(
                f"exact pid observation failed with status {result.returncode}"
            )
        line = result.stdout.strip()
        if not line:
            return None
        parts = line.split(maxsplit=2)
        if len(parts) != 3:
            raise VerificationOwnershipError("exact pid observation was malformed")
        try:
            observed_pid = int(parts[0])
            pgid = int(parts[1])
        except ValueError as exc:
            raise VerificationOwnershipError("exact pid observation was malformed") from exc
        if observed_pid != pid or not parts[2].strip():
            raise VerificationOwnershipError("exact pid observation identity mismatched")
        return VerificationProcessIdentity(observed_pid, parts[2].strip(), pgid)

    @classmethod
    def identities_for_group(
        cls,
        pgid: int,
        *,
        timeout: float = 2.0,
        deadline: float | None = None,
    ) -> tuple[VerificationProcessIdentity, ...]:
        if sys.platform == "darwin":
            from .darwin_verification_observer import pids_for_group

            bound = time.monotonic() + _observer_timeout(timeout, deadline)
            try:
                pids = pids_for_group(pgid, bound)
            except (OSError, ValueError) as exc:
                raise VerificationOwnershipError(f"group-local pid observation failed: {exc}") from exc
            identities = []
            for pid in pids:
                identity = cls.identity_for_pid(pid, timeout=timeout, deadline=bound)
                if identity is not None and identity.pgid == pgid:
                    identities.append(identity)
            return tuple(sorted(identities))
        try:
            result = subprocess.run(
                ["/usr/bin/pgrep", "-g", str(pgid)],
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=_observer_timeout(timeout, deadline),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise VerificationOwnershipError(f"group-local pid observation failed: {exc}") from exc
        if result.returncode == 1:
            return ()
        if result.returncode != 0:
            raise VerificationOwnershipError(
                f"group-local pid observation failed with status {result.returncode}"
            )
        identities: list[VerificationProcessIdentity] = []
        for value in result.stdout.split():
            try:
                pid = int(value)
            except ValueError as exc:
                raise VerificationOwnershipError("group-local pid list was malformed") from exc
            identity = cls.identity_for_pid(
                pid, timeout=timeout, deadline=deadline
            )
            if identity is not None and identity.pgid == pgid:
                identities.append(identity)
        return tuple(sorted(identities))


class VerificationExecutionDomain:
    """Own one verification leaf group and explicitly registered detached units."""

    def __init__(self, repo_root: Path, unit_root: Path, unit_id: str) -> None:
        self.repo_root = repo_root
        self.unit_root = unit_root
        self.unit_id = unit_id
        self.registry_path = unit_root / "ownership-registry.json"
        self.receipt_path = unit_root / "ownership-closure.json"
        self.release_path = unit_root / "leaf-release.json"
        self.registration_root = unit_root / "registrations"
        self.registration_root.mkdir()
        self._token = secrets.token_hex(32)
        self.direct_identity: VerificationProcessIdentity | None = None
        self.registered: dict[int, VerificationProcessIdentity] = {}
        self.observed: set[VerificationProcessIdentity] = set()
        self.observer_errors: list[str] = []
        self.signal_stages: list[dict[str, object]] = []
        self._closed: VerificationClosureReceipt | None = None
        self._persist("RESERVED")

    @classmethod
    def allocate(
        cls, repo_root: Path | str, *, unit_id: str
    ) -> "VerificationExecutionDomain":
        resolved = Path(repo_root).resolve(strict=True)
        if not unit_id or not isinstance(unit_id, str):
            raise VerificationOwnershipError("verification unit id is required")
        runtime_root = resolved / ".runtime"
        runtime_root.mkdir(exist_ok=True)
        unit_root = Path(
            tempfile.mkdtemp(prefix="claude-tooling-domain-", dir=runtime_root)
        ).resolve()
        return cls(resolved, unit_root, unit_id)

    def _registry(self, state: str) -> dict[str, object]:
        return {
            "schema_version": REGISTRY_SCHEMA,
            "domain_version": DOMAIN_VERSION,
            "unit_id": self.unit_id,
            "state": state,
            "unit_root": str(self.unit_root),
            "direct_identity": (
                self.direct_identity.to_dict() if self.direct_identity else None
            ),
            "registered_detached_identities": [
                identity.to_dict() for identity in sorted(self.registered.values())
            ],
            "observer_errors": list(self.observer_errors),
        }

    def _persist(self, state: str) -> None:
        _atomic_json(self.registry_path, self._registry(state))

    def launch(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | str,
        env: dict[str, str],
    ) -> subprocess.Popen[bytes]:
        if self.direct_identity is not None or not argv:
            raise VerificationOwnershipError("verification leaf launch is invalid")
        child_env = dict(env)
        package_root = str(Path(__file__).resolve().parents[1])
        child_env["PYTHONPATH"] = (
            package_root
            + (os.pathsep + child_env["PYTHONPATH"] if child_env.get("PYTHONPATH") else "")
        )
        child_env["CLAUDE_TOOLING_OWNERSHIP_REGISTRY"] = str(self.registry_path)
        child_env["CLAUDE_TOOLING_OWNERSHIP_ROOT"] = str(self.unit_root)
        child_env["CLAUDE_TOOLING_OWNERSHIP_TOKEN"] = self._token
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "claude_agy_teamwork.verification_execution",
                "--leaf-gate",
                str(self.release_path),
                "--",
                *argv,
            ],
            cwd=Path(cwd).resolve(strict=True),
            env=child_env,
            start_new_session=True,
        )
        try:
            identity = _TaskLocalObserver.identity_for_pid(process.pid)
            if identity is None or identity.pgid != process.pid:
                raise VerificationOwnershipError(
                    "verification leaf group identity is not exact"
                )
            self.direct_identity = identity
            self.observed.add(identity)
            self._persist("ACTIVE")
            _atomic_json(
                self.release_path,
                {"unit_id": self.unit_id, "token": self._token, "state": "ACTIVE"},
            )
            return process
        except Exception:
            try:
                process.kill()
                process.wait(timeout=2)
            except Exception:
                pass
            self._persist("UNCERTAIN")
            raise

    def _observe_owned(
        self, *, deadline: float | None = None
    ) -> tuple[VerificationProcessIdentity, ...]:
        if self.direct_identity is None:
            return ()
        identities = set(
            _TaskLocalObserver.identities_for_group(
                self.direct_identity.pgid, deadline=deadline
            )
        )
        owned_group_ids = {
            self.direct_identity.pgid,
            *(identity.pgid for identity in self.registered.values()),
        }
        for registered in self.registered.values():
            detached_group = _TaskLocalObserver.identities_for_group(
                registered.pgid, deadline=deadline
            )
            for member in detached_group:
                if (
                    member.pid == registered.pid
                    and member.os_start_identity != registered.os_start_identity
                ):
                    raise VerificationOwnershipError(
                        "registered detached pid start identity changed"
                    )
            identities.update(detached_group)
            current = _TaskLocalObserver.identity_for_pid(
                registered.pid, deadline=deadline
            )
            if current is not None and (
                current.pid == registered.pid
                and current.os_start_identity == registered.os_start_identity
                and current.pgid in owned_group_ids
            ):
                identities.add(current)
            elif current is not None:
                raise VerificationOwnershipError(
                    "registered detached pid start identity changed"
                )
        # Already-authoritative groups must be recorded before parsing any new
        # registration request. A later malformed request remains fail-closed,
        # but cannot hide a group member from bounded uncertainty cleanup.
        self.observed.update(identities)
        self._consume_registration_requests(deadline=deadline)
        return tuple(sorted(identities))

    def _consume_registration_requests(self, *, deadline: float | None = None) -> None:
        if self.direct_identity is None:
            raise VerificationOwnershipError(
                "detached registration requires an active direct leaf"
            )
        for request_path in sorted(self.registration_root.glob("*.request.json")):
            request_id = request_path.name.removesuffix(".request.json")
            ack_path = self.registration_root / f"{request_id}.ack.json"
            if ack_path.exists():
                continue
            try:
                request = json.loads(request_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise VerificationOwnershipError(
                    "detached registration request is unreadable"
                ) from exc
            if (
                not isinstance(request, dict)
                or set(request)
                != {"schema_version", "request_id", "token", "pid"}
                or request.get("schema_version")
                != "claude-tooling-detached-registration-request-v1"
                or request.get("request_id") != request_id
                or request.get("token") != self._token
                or isinstance(request.get("pid"), bool)
                or not isinstance(request.get("pid"), int)
                or request["pid"] <= 0
            ):
                raise VerificationOwnershipError(
                    "detached registration request is invalid"
                )
            current = _TaskLocalObserver.identity_for_pid(
                request["pid"], deadline=deadline
            )
            owned_parent_groups = {
                self.direct_identity.pgid,
                *(identity.pgid for identity in self.registered.values()),
            }
            if current is None or current.pgid not in owned_parent_groups:
                raise VerificationOwnershipError(
                    "detached registration is not a live member of an owned "
                    "verification group"
                )
            expected = VerificationProcessIdentity(
                current.pid, current.os_start_identity, current.pid
            )
            self.registered[current.pid] = expected
            self.observed.add(current)
            # The durable ACTIVE projection containing this identity is the
            # acknowledgement authority.  The waiting child may detach only
            # after the subsequent ack file becomes visible.
            self._persist("ACTIVE")
            _atomic_json(
                ack_path,
                {
                    "schema_version": "claude-tooling-detached-registration-ack-v1",
                    "request_id": request_id,
                    "state": "ACKNOWLEDGED",
                    "pid": current.pid,
                    "os_start_identity": current.os_start_identity,
                    "expected_detached_pgid": current.pid,
                    "acknowledged_at": time.time(),
                },
            )

    def refresh(self) -> tuple[VerificationProcessIdentity, ...]:
        try:
            live = self._observe_owned()
            self._persist("ACTIVE")
            return live
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            if message not in self.observer_errors:
                self.observer_errors.append(message)
            self._persist("UNCERTAIN")
            raise VerificationOwnershipError(message) from exc

    def wait(self, process: subprocess.Popen[bytes], *, deadline: float) -> int:
        while process.poll() is None:
            if time.monotonic() >= deadline:
                return 124
            self.refresh()
            time.sleep(0.05)
        return int(process.returncode or 0)

    def _signal(
        self,
        identities: Sequence[VerificationProcessIdentity],
        sig: signal.Signals,
        stage: str,
        *,
        deadline: float | None = None,
    ) -> None:
        targets: list[int] = []
        for identity in sorted(identities, reverse=True):
            current = _TaskLocalObserver.identity_for_pid(
                identity.pid, deadline=deadline
            )
            if current is None:
                continue
            if current != identity:
                raise VerificationOwnershipError(
                    "verification pid start identity changed before signal"
                )
            try:
                os.kill(identity.pid, sig)
                targets.append(identity.pid)
            except ProcessLookupError:
                pass
        self.signal_stages.append({"stage": stage, "pids": targets})

    def _remember_observer_error(self, error: BaseException | str) -> None:
        message = (
            error
            if isinstance(error, str)
            else f"{type(error).__name__}: {error}"
        )
        if message not in self.observer_errors:
            self.observer_errors.append(message)

    def _authoritative_identities(
        self,
    ) -> tuple[VerificationProcessIdentity, ...]:
        by_process: dict[tuple[int, str], VerificationProcessIdentity] = {
            (identity.pid, identity.os_start_identity): identity
            for identity in self.observed
        }
        if self.direct_identity is not None:
            by_process[
                (
                    self.direct_identity.pid,
                    self.direct_identity.os_start_identity,
                )
            ] = self.direct_identity
        for identity in self.registered.values():
            # Registration persists the expected post-setsid PGID. Prefer that
            # identity over the same process observed before detachment.
            by_process[(identity.pid, identity.os_start_identity)] = identity
        return tuple(sorted(by_process.values()))

    def _best_effort_signal(
        self,
        identities: Sequence[VerificationProcessIdentity],
        sig: signal.Signals,
        stage: str,
        *,
        deadline: float | None = None,
    ) -> None:
        targets: list[int] = []
        for identity in sorted(identities, reverse=True):
            try:
                current = _TaskLocalObserver.identity_for_pid(
                    identity.pid, deadline=deadline
                )
            except Exception as exc:
                self._remember_observer_error(exc)
                continue
            if current is None:
                continue
            if current != identity:
                self._remember_observer_error(
                    "verification pid start identity changed before "
                    f"best-effort signal: pid={identity.pid}"
                )
                continue
            try:
                os.kill(identity.pid, sig)
                targets.append(identity.pid)
            except ProcessLookupError:
                pass
            except OSError as exc:
                self._remember_observer_error(exc)
        self.signal_stages.append(
            {"stage": stage, "pids": targets, "best_effort": True}
        )

    def _exact_unresolved(
        self, identities: Sequence[VerificationProcessIdentity]
    ) -> tuple[VerificationProcessIdentity, ...]:
        unresolved: list[VerificationProcessIdentity] = []
        for identity in identities:
            try:
                current = _TaskLocalObserver.identity_for_pid(identity.pid)
            except Exception as exc:
                self._remember_observer_error(exc)
                unresolved.append(identity)
                continue
            if current is None:
                continue
            if current == identity:
                unresolved.append(current)
            else:
                self._remember_observer_error(
                    "verification pid start identity changed during "
                    f"best-effort closure: pid={identity.pid}"
                )
        return tuple(sorted(unresolved))

    def _stably_unresolved_until_deadline(
        self,
        identities: Sequence[VerificationProcessIdentity],
        process: subprocess.Popen[bytes],
        *,
        deadline: float,
    ) -> tuple[VerificationProcessIdentity, ...]:
        authoritative = tuple(sorted(set(identities)))
        absence_streak = {identity: 0 for identity in authoritative}
        unresolved = set(authoritative)
        while time.monotonic() < deadline:
            process.poll()
            live: list[VerificationProcessIdentity] = []
            for identity in authoritative:
                try:
                    current = _TaskLocalObserver.identity_for_pid(
                        identity.pid, deadline=deadline
                    )
                except Exception as exc:
                    self._remember_observer_error(exc)
                    absence_streak[identity] = 0
                    unresolved.add(identity)
                    continue
                if current is None:
                    absence_streak[identity] += 1
                elif current == identity:
                    absence_streak[identity] = 0
                    unresolved.add(identity)
                    live.append(current)
                    continue
                else:
                    # A different exact start identity is never signaled. Two
                    # separated confirmations may prove only that the owned
                    # identity is absent, while the mismatch remains an error.
                    self._remember_observer_error(
                        "verification pid start identity changed during "
                        f"best-effort closure: pid={identity.pid}"
                    )
                    absence_streak[identity] += 1
                if absence_streak[identity] >= 2:
                    unresolved.discard(identity)
                else:
                    unresolved.add(identity)
            if not unresolved:
                return ()
            if live:
                self._best_effort_signal(
                    live,
                    signal.SIGKILL,
                    "UNCERTAIN_RETRY_SIGKILL",
                    deadline=deadline,
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.05, remaining))
        return tuple(sorted(unresolved))

    def _cleanup_authoritative_after_uncertainty(
        self,
        process: subprocess.Popen[bytes],
        *,
        deadline: float,
    ) -> tuple[VerificationProcessIdentity, ...]:
        authoritative = self._authoritative_identities()
        for sig, stage, delay in (
            (signal.SIGINT, "UNCERTAIN_SIGINT", 0.1),
            (signal.SIGTERM, "UNCERTAIN_SIGTERM", 0.5),
            (signal.SIGKILL, "UNCERTAIN_SIGKILL", 0.0),
        ):
            self._best_effort_signal(
                authoritative, sig, stage, deadline=deadline
            )
            remaining = deadline - time.monotonic()
            if delay and remaining > 0:
                time.sleep(min(delay, remaining))
            process.poll()
        return self._stably_unresolved_until_deadline(
            authoritative, process, deadline=deadline
        )

    def close(
        self, process: subprocess.Popen[bytes], *, forced: bool
    ) -> VerificationClosureReceipt:
        if self._closed is not None:
            return self._closed
        deadline = time.monotonic() + _CLOSE_BOUND_SECONDS
        empty: list[dict[str, object]] = []
        unresolved: tuple[VerificationProcessIdentity, ...] = ()
        try:
            live = self._observe_owned(deadline=deadline)
            if forced and live:
                self._signal(live, signal.SIGINT, "SIGINT", deadline=deadline)
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    time.sleep(min(0.1, remaining))
            live = self._observe_owned(deadline=deadline)
            if live:
                self._signal(live, signal.SIGTERM, "SIGTERM", deadline=deadline)
                remaining = deadline - time.monotonic()
                if remaining > 0:
                    time.sleep(min(0.5, remaining))
            live = self._observe_owned(deadline=deadline)
            if live:
                self._signal(live, signal.SIGKILL, "SIGKILL", deadline=deadline)
            while time.monotonic() < deadline and len(empty) < 2:
                process.poll()
                live = self._observe_owned(deadline=deadline)
                if live:
                    empty.clear()
                else:
                    empty.append(
                        {
                            "ordinal": len(empty) + 1,
                            "observed_at": time.time(),
                            "live_owned_count": 0,
                        }
                    )
                if len(empty) < 2:
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        time.sleep(min(0.05, remaining))
            unresolved = self._observe_owned(deadline=deadline)
        except Exception as exc:
            self._remember_observer_error(exc)
            # An uncertain observation is never closure evidence, but it must
            # not suppress bounded cleanup of identities whose ownership was
            # already made authoritative before the observation failed.
            empty.clear()
            unresolved = self._cleanup_authoritative_after_uncertainty(
                process, deadline=deadline
            )
        if process.poll() is None:
            direct = (self.direct_identity,) if self.direct_identity else ()
            self._best_effort_signal(
                direct, signal.SIGKILL, "DIRECT_SIGKILL", deadline=deadline
            )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._remember_observer_error(
                    "verification close deadline exhausted before direct reap"
                )
            else:
                try:
                    process.wait(timeout=remaining)
                except Exception as exc:
                    self._remember_observer_error(exc)
            if self.observer_errors:
                still_unresolved = set(unresolved)
                if self.direct_identity is not None:
                    still_unresolved.add(self.direct_identity)
                unresolved = self._stably_unresolved_until_deadline(
                    tuple(still_unresolved), process, deadline=deadline
                )
        direct_reaped = process.poll() is not None
        quiescent = (
            direct_reaped
            and not unresolved
            and len(empty) == 2
            and not self.observer_errors
        )
        state = "CLOSED" if quiescent else "UNCERTAIN"
        receipt = VerificationClosureReceipt(
            schema_version=RECEIPT_SCHEMA,
            domain_version=DOMAIN_VERSION,
            unit_id=self.unit_id,
            state=state,
            direct_identity=(
                self.direct_identity.to_dict() if self.direct_identity else {}
            ),
            registered_detached_identities=tuple(
                item.to_dict() for item in sorted(self.registered.values())
            ),
            observed_owned_count=len(self.observed),
            signal_stages=tuple(self.signal_stages),
            observer_errors=tuple(self.observer_errors),
            unresolved_identities=tuple(item.to_dict() for item in unresolved),
            empty_observations=tuple(empty),
            direct_reaped=direct_reaped,
            quiescent=quiescent,
        )
        _atomic_json(self.receipt_path, receipt.to_dict())
        self._persist(state)
        self._closed = receipt
        return receipt

    def dispose_if_closed(self) -> None:
        if self._closed is None or not self._closed.quiescent:
            raise VerificationOwnershipError(
                "verification domain cannot be disposed before clean closure"
            )
        runtime_root = (self.repo_root / ".runtime").resolve()
        try:
            self.unit_root.relative_to(runtime_root)
        except ValueError as exc:
            raise VerificationOwnershipError(
                "verification domain escaped repository runtime"
            ) from exc
        shutil.rmtree(self.unit_root)


def _leaf_gate(release_path: Path, argv: Sequence[str]) -> int:
    deadline = time.monotonic() + 10.0
    while not release_path.is_file():
        if time.monotonic() >= deadline:
            return 125
        time.sleep(0.01)
    try:
        release = json.loads(release_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 125
    if (
        release.get("state") != "ACTIVE"
        or release.get("token") != os.environ.get("CLAUDE_TOOLING_OWNERSHIP_TOKEN")
    ):
        return 125
    os.execvpe(argv[0], list(argv), os.environ.copy())
    return 125


def launch_registered_detached(
    argv: Sequence[str], *, timeout_seconds: float = 5.0
) -> subprocess.Popen[bytes]:
    """Launch one detached verification unit through a pre-detach ACK gate."""
    root_value = os.environ.get("CLAUDE_TOOLING_OWNERSHIP_ROOT", "")
    token = os.environ.get("CLAUDE_TOOLING_OWNERSHIP_TOKEN", "")
    if not root_value or not token or not argv:
        raise VerificationOwnershipError(
            "registered detached launch requires an active verification domain"
        )
    root = Path(root_value).resolve(strict=True)
    registrations = root / "registrations"
    request_id = secrets.token_hex(16)
    request_path = registrations / f"{request_id}.request.json"
    ack_path = registrations / f"{request_id}.ack.json"
    release_path = registrations / f"{request_id}.release.json"
    detached_path = registrations / f"{request_id}.detached.json"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "claude_agy_teamwork.verification_execution",
            "--detached-gate",
            request_id,
            "--",
            *argv,
        ],
        env=os.environ.copy(),
    )
    _atomic_json(
        request_path,
        {
            "schema_version": "claude-tooling-detached-registration-request-v1",
            "request_id": request_id,
            "token": token,
            "pid": process.pid,
        },
    )
    deadline = time.monotonic() + timeout_seconds
    try:
        while not ack_path.is_file():
            if process.poll() is not None:
                raise VerificationOwnershipError(
                    "detached registration child exited before acknowledgement"
                )
            if time.monotonic() >= deadline:
                raise VerificationOwnershipError(
                    "detached registration acknowledgement timed out"
                )
            time.sleep(0.01)
        ack = json.loads(ack_path.read_text(encoding="utf-8"))
        if (
            ack.get("state") != "ACKNOWLEDGED"
            or ack.get("request_id") != request_id
            or ack.get("pid") != process.pid
        ):
            raise VerificationOwnershipError(
                "detached registration acknowledgement is invalid"
            )
        _atomic_json(
            release_path,
            {"request_id": request_id, "token": token, "state": "RELEASED"},
        )
        while not detached_path.is_file():
            if process.poll() is not None:
                raise VerificationOwnershipError(
                    "registered child exited before detachment confirmation"
                )
            if time.monotonic() >= deadline:
                raise VerificationOwnershipError(
                    "detached registration confirmation timed out"
                )
            time.sleep(0.01)
        detached = json.loads(detached_path.read_text(encoding="utf-8"))
        if (
            detached.get("request_id") != request_id
            or detached.get("pid") != process.pid
            or detached.get("pgid") != process.pid
            or detached.get("state") != "DETACHED"
        ):
            raise VerificationOwnershipError(
                "detached registration confirmation is invalid"
            )
        return process
    except Exception:
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=1)
        except Exception:
            pass
        raise


def _detached_gate(root: Path, request_id: str, argv: Sequence[str]) -> int:
    release_path = root / "registrations" / f"{request_id}.release.json"
    deadline = time.monotonic() + 10.0
    while not release_path.is_file():
        if time.monotonic() >= deadline:
            return 125
        time.sleep(0.01)
    release = json.loads(release_path.read_text(encoding="utf-8"))
    if (
        release.get("request_id") != request_id
        or release.get("state") != "RELEASED"
        or release.get("token") != os.environ.get("CLAUDE_TOOLING_OWNERSHIP_TOKEN")
    ):
        return 125
    os.setsid()
    _atomic_json(
        root / "registrations" / f"{request_id}.detached.json",
        {
            "request_id": request_id,
            "pid": os.getpid(),
            "pgid": os.getpgrp(),
            "state": "DETACHED",
            "detached_at": time.time(),
        },
    )
    os.execvpe(argv[0], list(argv), os.environ.copy())
    return 125


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--leaf-gate")
    parser.add_argument("--detached-gate")
    parser.add_argument("argv", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = list(args.argv)
    if command and command[0] == "--":
        command.pop(0)
    if not command:
        return 125
    if args.leaf_gate:
        return _leaf_gate(Path(args.leaf_gate), command)
    if args.detached_gate:
        root = Path(os.environ["CLAUDE_TOOLING_OWNERSHIP_ROOT"]).resolve(strict=True)
        return _detached_gate(root, args.detached_gate, command)
    return 125


if __name__ == "__main__":
    raise SystemExit(_main())
