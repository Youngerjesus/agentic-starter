"""POSIX process observation and PID/start-token revalidation."""

from __future__ import annotations

import os
import platform
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional, Protocol


from .execution_identity import ExecutionUnitError, ProcessIdentity, ProcessRecord, EXECUTION_UNIT_BACKEND_VERSION

_OBSERVER_POPEN = subprocess.Popen
_PROC_ROOT = Path("/proc")

class PosixProcessObserver:
    """Observe local POSIX processes using public OS process surfaces."""

    backend = "darwin-libproc-ps" if platform.system() == "Darwin" else "posix-proc-ps"
    version = EXECUTION_UNIT_BACKEND_VERSION

    @staticmethod
    def _timeout(deadline: Optional[float]) -> float:
        if deadline is None:
            return 2.0
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ExecutionUnitError("process observer deadline exhausted")
        return min(2.0, remaining)

    @staticmethod
    def _run(argv: list[str], timeout: float) -> tuple[int, str]:
        process = _OBSERVER_POPEN(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            stdout, _stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise ExecutionUnitError(
                f"process observer command timed out: {Path(argv[0]).name}"
            )
        return process.returncode, stdout

    @staticmethod
    def _ps_records(
        deadline: Optional[float] = None,
    ) -> dict[int, tuple[int, int, int, str, float]]:
        returncode, stdout = PosixProcessObserver._run(
            ["ps", "-axo", "pid=,ppid=,pgid=,uid=,lstart="],
            PosixProcessObserver._timeout(deadline),
        )
        if returncode != 0:
            raise ExecutionUnitError("process table observation failed")
        result: dict[int, tuple[int, int, int, str, float]] = {}
        for raw in stdout.splitlines():
            parts = raw.strip().split(maxsplit=4)
            if len(parts) != 5:
                continue
            try:
                pid, ppid, pgid, uid = (int(parts[index]) for index in range(4))
                started = time.mktime(
                    time.strptime(parts[4].strip(), "%a %b %d %H:%M:%S %Y")
                )
            except (OverflowError, ValueError):
                continue
            token = parts[4].strip()
            if pid > 0 and token:
                result[pid] = (ppid, pgid, uid, token, started)
        if not result:
            raise ExecutionUnitError("process table observation returned no identities")
        return result

    @staticmethod
    def _same_start_identity(
        observed: Optional[tuple[int, int, int, str, float]], token: str
    ) -> bool:
        return observed is not None and observed[3] == token

    @staticmethod
    def _darwin_pid_cwds(
        pids: set[int], deadline: Optional[float] = None
    ) -> dict[int, str]:
        """Native libproc CWDs; absent, zombie, and kernel-denied pids are omitted."""
        if not pids:
            return {}
        from .darwin_verification_observer import cwd_for_pid

        result: dict[int, str] = {}
        for pid in sorted(pids):
            try:
                cwd = cwd_for_pid(pid, deadline)
            except TimeoutError as exc:
                raise ExecutionUnitError("process observer deadline exhausted") from exc
            except OSError as exc:
                raise ExecutionUnitError(f"cwd observation failed for pid {pid}") from exc
            if cwd is not None:
                result[pid] = cwd
        return result

    @staticmethod
    def _darwin_pid_states(
        pids: set[int], deadline: Optional[float] = None
    ) -> dict[int, str]:
        if not pids:
            return {}
        returncode, stdout = PosixProcessObserver._run(
            ["ps", "-p", ",".join(map(str, sorted(pids))), "-o", "pid=,state="],
            PosixProcessObserver._timeout(deadline),
        )
        if returncode not in {0, 1}:
            raise ExecutionUnitError("process state observation failed")
        states: dict[int, str] = {}
        for raw in stdout.splitlines():
            parts = raw.strip().split(maxsplit=1)
            if len(parts) == 2 and parts[0].isdigit() and parts[1]:
                states[int(parts[0])] = parts[1]
        return states

    def process_state(
        self, pid: int, *, deadline: Optional[float] = None
    ) -> Optional[str]:
        """Raw kernel run state for ``pid`` (Darwin ``ps`` state string, Linux
        ``/proc/<pid>/stat`` state letter), or None when it is unobservable."""
        if platform.system() == "Darwin":
            return self._darwin_pid_states({pid}, deadline).get(pid)
        try:
            raw = (_PROC_ROOT / str(pid) / "stat").read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return None
        # comm may contain spaces or ')'; the state follows the last ')'.
        fields = raw.rpartition(")")[2].split()
        return fields[0] if fields else None

    @staticmethod
    def _proc_cwd(pid: int) -> Optional[str]:
        try:
            return os.path.realpath(os.readlink(f"/proc/{pid}/cwd"))
        except (FileNotFoundError, ProcessLookupError):
            return None
        except PermissionError as exc:
            raise ExecutionUnitError(f"cwd observation denied for pid {pid}") from exc

    @staticmethod
    def _proc_inventory_cwd(pid: int) -> Optional[str]:
        """Full-inventory CWD: a kernel-denied CWD is unobservable (None), as
        libproc omits it on Darwin; consumers classify unobservable records."""
        try:
            return os.path.realpath(os.readlink(f"/proc/{pid}/cwd"))
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            return None

    @staticmethod
    def _proc_confirmed_dead(
        pid: int, deadline: Optional[float] = None
    ) -> bool:
        if deadline is not None and time.monotonic() >= deadline:
            raise ExecutionUnitError("process state observation deadline exhausted")
        proc = Path(f"/proc/{pid}")
        if not proc.exists():
            return True
        try:
            fields = (proc / "stat").read_text(encoding="utf-8").split()
        except (FileNotFoundError, ProcessLookupError):
            return True
        except (OSError, UnicodeError) as exc:
            raise ExecutionUnitError(f"process state is unobservable for pid {pid}") from exc
        if deadline is not None and time.monotonic() > deadline:
            raise ExecutionUnitError("process state observation exceeded deadline")
        return len(fields) > 2 and fields[2] == "Z"

    def _stable_records(
        self, deadline: Optional[float] = None
    ) -> list[tuple[int, int, int, int, str, float]]:
        first = self._ps_records(deadline)
        second = self._ps_records(deadline)
        return [
            (pid, ppid, pgid, uid, token, started)
            for pid, (ppid, pgid, uid, token, started) in second.items()
            if self._same_start_identity(first.get(pid), token)
        ]

    def snapshot_identities(
        self, *, deadline: Optional[float] = None
    ) -> tuple[ProcessRecord, ...]:
        return tuple(
            ProcessRecord(ProcessIdentity(pid, token), ppid, pgid, None, uid, started)
            for pid, ppid, pgid, uid, token, started in self._stable_records(deadline)
        )

    def snapshot_excluding(
        self,
        excluded: set[ProcessIdentity],
        *,
        known_owned: Optional[set[ProcessIdentity]] = None,
        harness_pid: Optional[int] = None,
        baseline_observed_at: Optional[float] = None,
        deadline: Optional[float] = None,
    ) -> tuple[ProcessRecord, ...]:
        stable = self._stable_records(deadline)
        latest_by_pid = {
            pid: (ppid, pgid, uid, token, started)
            for pid, ppid, pgid, uid, token, started in stable
        }
        identities = {
            pid: ProcessIdentity(pid, token)
            for pid, _ppid, _pgid, _uid, token, _started in stable
        }
        owned = known_owned or set()
        owned_pids = {
            pid for pid, identity in identities.items() if identity in owned
        }
        def descends_from_owned_or_harness(pid: int) -> bool:
            roots = set(owned_pids)
            if harness_pid is not None:
                roots.add(harness_pid)
            cursor = pid
            seen: set[int] = set()
            while cursor > 0 and cursor not in seen:
                seen.add(cursor)
                parent = latest_by_pid.get(cursor)
                if parent is None:
                    return False
                cursor = parent[0]
                if cursor in roots:
                    return True
            return False

        candidate_pids = set()
        for pid, identity in identities.items():
            if identity in excluded or identity in owned:
                continue
            _ppid, _pgid, uid, _token, started = latest_by_pid[pid]
            attributable_by_time = (
                baseline_observed_at is not None
                and uid == os.geteuid()
                and started >= baseline_observed_at - 1.0
            )
            if (
                baseline_observed_at is None
                or attributable_by_time
                or descends_from_owned_or_harness(pid)
            ):
                candidate_pids.add(pid)
        if platform.system() == "Darwin":
            # Query only post-baseline candidates; baseline CWDs are never rescanned.
            cwds = self._darwin_pid_cwds(candidate_pids, deadline)
            missing = candidate_pids - set(cwds)
            state_pids = missing | owned_pids
            states = self._darwin_pid_states(state_pids, deadline)
            confirmation = self._ps_records(deadline)
            for pid, observed in confirmation.items():
                previous = latest_by_pid.get(pid)
                if previous is not None and self._same_start_identity(
                    observed, previous[3]
                ):
                    latest_by_pid[pid] = observed
            confirmed_dead = {
                pid
                for pid, ppid, pgid, uid, token, started in stable
                if not self._same_start_identity(confirmation.get(pid), token)
                or (
                    pid in state_pids
                    and states.get(pid, "").startswith("Z")
                )
            }
            unresolved_cwds = missing - confirmed_dead
            unresolved_owned_states = {
                pid
                for pid in owned_pids - confirmed_dead
                if pid not in states
            }
            if unresolved_cwds or unresolved_owned_states:
                cwds.update(self._darwin_pid_cwds(unresolved_cwds, deadline))
                still_missing = unresolved_cwds - set(cwds)
                final_state_pids = still_missing | unresolved_owned_states
                final_states = self._darwin_pid_states(final_state_pids, deadline)
                final_confirmation = self._ps_records(deadline)
                for pid, observed in final_confirmation.items():
                    previous = latest_by_pid.get(pid)
                    if previous is not None and self._same_start_identity(
                        observed, previous[3]
                    ):
                        latest_by_pid[pid] = observed
                confirmed_dead.update(
                    pid
                    for pid, ppid, pgid, uid, token, started in stable
                    if not self._same_start_identity(
                        final_confirmation.get(pid), token
                    )
                    or (
                        pid in final_state_pids
                        and final_states.get(pid, "").startswith("Z")
                    )
                )
                unobservable_owned_states = {
                    pid
                    for pid in unresolved_owned_states - confirmed_dead
                    if pid not in final_states
                }
                if unobservable_owned_states:
                    raise ExecutionUnitError(
                        "process state is unobservable for exact-owned pids "
                        + ",".join(map(str, sorted(unobservable_owned_states)))
                    )
        else:
            cwds = {pid: self._proc_cwd(pid) for pid in candidate_pids}
            state_pids = {
                pid for pid in candidate_pids if cwds.get(pid) is None
            } | owned_pids
            confirmed_dead = {
                pid
                for pid in state_pids
                if self._proc_confirmed_dead(pid, deadline)
            }
        records: list[ProcessRecord] = []
        for pid, ppid, pgid, uid, token, started in stable:
            ppid, pgid, uid, token, started = latest_by_pid[pid]
            identity = identities[pid]
            cwd = cwds.get(pid)
            if pid in confirmed_dead:
                continue
            records.append(ProcessRecord(identity, ppid, pgid, cwd, uid, started))
        return tuple(records)

    def snapshot(
        self, *, deadline: Optional[float] = None
    ) -> tuple[ProcessRecord, ...]:
        stable = self._stable_records(deadline)
        latest_by_pid = {
            pid: (ppid, pgid, uid, token, started)
            for pid, ppid, pgid, uid, token, started in stable
        }
        if platform.system() == "Darwin":
            stable_pids = {pid for pid, *_rest in stable}
            cwds = self._darwin_pid_cwds(stable_pids, deadline)
            missing = {pid for pid, *_rest in stable} - set(cwds)
            states = self._darwin_pid_states(missing, deadline)
            confirmation = self._ps_records(deadline)
            for pid, observed in confirmation.items():
                previous = latest_by_pid.get(pid)
                if previous is not None and self._same_start_identity(
                    observed, previous[3]
                ):
                    latest_by_pid[pid] = observed
            confirmed_dead = {
                pid
                for pid, ppid, pgid, uid, token, started in stable
                if not self._same_start_identity(confirmation.get(pid), token)
                or (
                    pid in missing
                    and states.get(pid, "").startswith("Z")
                )
            }
            unresolved = missing - confirmed_dead
            if unresolved:
                cwds.update(self._darwin_pid_cwds(unresolved, deadline))
                still_missing = unresolved - set(cwds)
                final_states = self._darwin_pid_states(still_missing, deadline)
                final_confirmation = self._ps_records(deadline)
                for pid, observed in final_confirmation.items():
                    previous = latest_by_pid.get(pid)
                    if previous is not None and self._same_start_identity(
                        observed, previous[3]
                    ):
                        latest_by_pid[pid] = observed
                confirmed_dead.update(
                    pid
                    for pid, ppid, pgid, uid, token, started in stable
                    if not self._same_start_identity(
                        final_confirmation.get(pid), token
                    )
                    or (
                        pid in still_missing
                        and final_states.get(pid, "").startswith("Z")
                    )
                )
        else:
            cwds = {pid: self._proc_inventory_cwd(pid) for pid, *_rest in stable}
            confirmed_dead = {
                pid
                for pid, *_rest in stable
                if cwds.get(pid) is None and self._proc_confirmed_dead(pid, deadline)
            }
        records: list[ProcessRecord] = []
        for pid, ppid, pgid, uid, token, started in stable:
            if pid in confirmed_dead:
                continue
            ppid, pgid, uid, token, started = latest_by_pid[pid]
            records.append(
                ProcessRecord(
                    identity=ProcessIdentity(pid, token),
                    ppid=ppid,
                    pgid=pgid,
                    cwd=cwds.get(pid),
                    uid=uid,
                    start_epoch_seconds=started,
                )
            )
        return tuple(records)

    def identity_for_pid(
        self, pid: int, *, deadline: Optional[float] = None
    ) -> Optional[ProcessIdentity]:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return None
        except PermissionError:
            pass
        except OSError as exc:
            raise ExecutionUnitError(
                f"process existence check failed for pid {pid}"
            ) from exc
        returncode, stdout = self._run(
            ["ps", "-p", str(pid), "-o", "pid=,lstart="],
            self._timeout(deadline),
        )
        parts = stdout.strip().split(maxsplit=1)
        if returncode != 0:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return None
            except PermissionError:
                pass
            except OSError as exc:
                raise ExecutionUnitError(
                    f"process existence recheck failed for pid {pid}"
                ) from exc
            raise ExecutionUnitError(
                f"targeted process observation failed for pid {pid}"
            )
        if len(parts) != 2:
            raise ExecutionUnitError(
                f"targeted process observation was malformed for pid {pid}"
            )
        try:
            observed_pid = int(parts[0])
        except ValueError as exc:
            raise ExecutionUnitError(
                f"targeted process identity was malformed for pid {pid}"
            ) from exc
        if observed_pid != pid:
            raise ExecutionUnitError(
                f"targeted process observation returned the wrong pid for {pid}"
            )
        token = parts[1].strip()
        if not token:
            raise ExecutionUnitError(
                f"targeted process start identity was missing for pid {pid}"
            )
        try:
            time.strptime(token, "%a %b %d %H:%M:%S %Y")
        except ValueError as exc:
            raise ExecutionUnitError(
                f"targeted process start identity was malformed for pid {pid}"
            ) from exc
        return ProcessIdentity(observed_pid, token)

    def inspect_pid(
        self, pid: int, *, deadline: Optional[float] = None
    ) -> Optional[ProcessRecord]:
        returncode, stdout = self._run(
            ["ps", "-p", str(pid), "-o", "pid=,ppid=,pgid=,uid=,lstart="],
            self._timeout(deadline),
        )
        parts = stdout.strip().split(maxsplit=4)
        if returncode != 0 or len(parts) != 5:
            return None
        try:
            observed_pid, ppid, pgid, uid = map(int, parts[:4])
            started = time.mktime(
                time.strptime(parts[4].strip(), "%a %b %d %H:%M:%S %Y")
            )
        except (OverflowError, ValueError):
            return None
        token = parts[4].strip()
        if platform.system() == "Darwin":
            cwd = self._darwin_pid_cwds({observed_pid}, deadline).get(observed_pid)
            confirmed = self._ps_records(deadline).get(observed_pid)
            if not self._same_start_identity(confirmed, token):
                # The first targeted ps already captured the launched parent's exact
                # immutable identity. Preserve that historical attachment if it
                # exited or its PID was reused during inspection, but do not carry
                # CWD from the later PID occupant. Signal paths revalidate the token.
                return ProcessRecord(
                    ProcessIdentity(observed_pid, token),
                    ppid=ppid,
                    pgid=pgid,
                    cwd=None,
                    uid=uid,
                    start_epoch_seconds=started,
                )
            ppid, pgid, uid, token, started = confirmed
            state = self._darwin_pid_states({observed_pid}, deadline).get(observed_pid)
            if state is None:
                raise ExecutionUnitError(
                    f"process state is unobservable for live pid {observed_pid}"
                )
            if state.startswith("Z"):
                # Attachment still needs the launched parent's historical identity;
                # subsequent live snapshots classify this confirmed zombie absent.
                cwd = None
            elif cwd is None:
                raise ExecutionUnitError(
                    f"cwd is unobservable for live pid {observed_pid}"
                )
        else:
            cwd = self._proc_cwd(observed_pid)
            if cwd is None and not self._proc_confirmed_dead(observed_pid, deadline):
                raise ExecutionUnitError(f"cwd is unobservable for live pid {observed_pid}")
        return ProcessRecord(
            ProcessIdentity(observed_pid, token), ppid=ppid, pgid=pgid, cwd=cwd,
            uid=uid, start_epoch_seconds=started,
        )
