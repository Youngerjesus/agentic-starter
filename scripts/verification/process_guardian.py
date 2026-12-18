#!/usr/bin/env python3
"""Run one command in an owned POSIX process group and prove bounded cleanup.

Exit statuses are deliberately shell-compatible and stable:

* the child's status for ordinary completion (signals map to ``128 + signal``),
* 124 when the absolute runtime limit expires,
* 125 when the guardian loses its original parent,
* 126 when process-group identity or probing is unsafe, and
* 70 when group or run-TMPDIR cleanup cannot be proved.

External INT, TERM, and HUP map to ``128 + signal``.  A cleanup failure overrides
the original status and reports that original status on stderr.

The ownership claim is intentionally limited to the direct child's process group
and the exact run TMPDIR created here.  Descendants that create another process
group/session, an uncatchable guardian SIGKILL, and host loss remain outside this
local guarantee.

The run TMPDIR (``guardian-run-*``) is held with a flock for the guardian's
life.  When the caller supplies a dedicated ``--tmp-parent``, each start also
removes, beside its run, the run TMPDIRs other guardians left behind (a killed guardian cannot clean its own): a held one whose lock can be
taken, and an older unheld ``verification-*`` one with nothing changed in it for
``--stale-tmp-seconds`` (default an hour).  A live run's folder is never touched.

Group cleanup sends TERM, waits ``--term-grace-seconds`` for the group to leave, then sends KILL and waits up to
``--kill-settle-seconds`` (default 5) for the kernel to finish it. The two waits are separate: a short TERM grace
must not cut the wait for an already killed group (2026-12-14: on Darwin a member still exiting answers EPERM, and
under full CPU at nice 19 that lasted past 0.3 s; reusing a 0.15 s grace gave up with 126 and left the run TMPDIR).
EPERM after our own delivered TERM is read as a member still exiting, never as an empty group.

For commands with an explicit readiness artifact, ``--ready-file`` can defer the
runtime deadline until that artifact exists.  Readiness waiting is independently
bounded and still observes signals, parent loss, and early child exit.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import errno
from enum import Enum
import fcntl
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Iterator, Sequence


STATUS_CLEANUP_FAILED = 70
STATUS_TIMEOUT = 124
STATUS_PARENT_LOST = 125
STATUS_UNSAFE_GROUP = 126
DEFAULT_KILL_SETTLE_SECONDS = 5.0


@dataclass(frozen=True)
class SpawnIdentity:
    child_pid: int
    child_pgid: int
    guardian_pgid: int
    caller_pgid: int


@dataclass(frozen=True)
class TempIdentity:
    path: Path
    device: int
    inode: int
    parent_fd: int | None = None
    root_fd: int | None = None


@dataclass(frozen=True)
class EntryIdentity:
    device: int
    inode: int
    file_type: int
    mode: int


@dataclass(frozen=True)
class TreeSnapshot:
    entries: dict[tuple[str, ...], EntryIdentity]
    children: dict[tuple[str, ...], tuple[str, ...]]


@dataclass(frozen=True)
class CleanupResult:
    status: int | None
    detail: str = ""


class GroupState(Enum):
    EMPTY = "empty"
    PRESENT = "present"
    ERROR = "error"


class GroupCleanupPhase(Enum):
    NOT_STARTED = "not-started"
    INITIAL_PROBING = "initial-probing"
    TERM_SIGNALING = "term-signaling"
    TERM_SENT = "term-sent"
    KILL_SIGNALING = "kill-signaling"
    KILL_SENT = "kill-sent"
    COMPLETE = "complete"
    UNCERTAIN = "uncertain"


class CoordinatorPhase(Enum):
    NOT_STARTED = "not-started"
    GROUP = "group"
    TEMP_STARTED = "temp-started"
    COMPLETE = "complete"


@dataclass(frozen=True)
class GroupProbe:
    state: GroupState
    detail: str = ""


def _shell_status(returncode: int) -> int:
    return 128 + -returncode if returncode < 0 else returncode


_PR_SET_CHILD_SUBREAPER = 36
_PR_GET_CHILD_SUBREAPER = 37


def _set_child_subreaper(enabled: bool) -> bool | None:
    """Linux only: make this process the reaper for orphaned descendants.

    Returns the previous flag, or None when unsupported.  Without it, a killed
    orphan in the owned group is reparented to PID 1 and stays a zombie (still
    visible to killpg(0)) until that init reaps it, which some container inits
    do slowly.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        previous = ctypes.c_int(0)
        if libc.prctl(_PR_GET_CHILD_SUBREAPER, ctypes.byref(previous), 0, 0, 0) != 0:
            return None
        if libc.prctl(_PR_SET_CHILD_SUBREAPER, 1 if enabled else 0, 0, 0, 0) != 0:
            return None
        return bool(previous.value)
    except (OSError, AttributeError):
        return None


def _reap_exited_group_members(child: subprocess.Popen[bytes], pgid: int) -> None:
    """Reap exited members of the owned group that are our children.

    The direct child is reaped through Popen so its status is retained.
    """
    while True:
        try:
            info = os.waitid(os.P_PGID, pgid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            return
        if info is None:
            return
        if info.si_pid == child.pid:
            if child.poll() is None:
                return
        else:
            try:
                os.waitpid(info.si_pid, os.WNOHANG)
            except ChildProcessError:
                return


def _identity_error(identity: SpawnIdentity) -> str | None:
    if identity.child_pid <= 0 or identity.child_pgid <= 0:
        return "child pid and pgid must be positive"
    if identity.child_pgid != identity.child_pid:
        return "child pgid does not equal the session leader pid"
    if identity.child_pgid == identity.guardian_pgid:
        return "child pgid overlaps the guardian process group"
    if identity.child_pgid == identity.caller_pgid:
        return "child pgid overlaps the caller process group"
    return None


def _probe_group(pgid: int) -> GroupProbe:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return GroupProbe(GroupState.EMPTY)
    except PermissionError as exc:
        return GroupProbe(GroupState.ERROR, f"process-group probe denied: {exc}")
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return GroupProbe(GroupState.EMPTY)
        return GroupProbe(GroupState.ERROR, f"process-group probe failed: {exc}")
    return GroupProbe(GroupState.PRESENT)


def _signal_group(pgid: int, signum: int) -> CleanupResult:
    try:
        os.killpg(pgid, signum)
    except ProcessLookupError:
        return CleanupResult(None)
    except PermissionError as exc:
        return CleanupResult(STATUS_UNSAFE_GROUP, f"group signal denied: {exc}")
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return CleanupResult(None)
        return CleanupResult(STATUS_CLEANUP_FAILED, f"group signal failed: {exc}")
    return CleanupResult(None)


def _wait_for_group_empty(
    pgid: int,
    *,
    deadline: float,
    poll_interval: float,
    reap_direct_child: Callable[[], int | None] | None = None,
) -> CleanupResult:
    last_probe_error = ""
    while True:
        # Darwin can report EPERM for a group containing only our unreaped
        # zombie leader.  Reaping that known direct child is therefore part of
        # the condition check; its status remains retained by Popen.
        if reap_direct_child is not None:
            reap_direct_child()
        probe = _probe_group(pgid)
        if probe.state is GroupState.ERROR and reap_direct_child is not None:
            # The leader can become a zombie in the narrow interval between
            # poll() and killpg(0).  Reap once more, but require a fresh probe
            # to prove ESRCH; EPERM itself is never treated as an empty group.
            reap_direct_child()
            probe = _probe_group(pgid)
        if probe.state is GroupState.EMPTY:
            return CleanupResult(None)
        if probe.state is GroupState.ERROR:
            last_probe_error = probe.detail
        else:
            last_probe_error = ""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if last_probe_error:
                return CleanupResult(STATUS_UNSAFE_GROUP, last_probe_error)
            return CleanupResult(STATUS_CLEANUP_FAILED, "owned process group remained present")
        threading.Event().wait(min(poll_interval, remaining))


def cleanup_owned_group(
    identity: SpawnIdentity,
    *,
    term_grace: float,
    poll_interval: float,
    reap_direct_child: Callable[[], int | None] | None = None,
    kill_settle: float = DEFAULT_KILL_SETTLE_SECONDS,
) -> CleanupResult:
    """Terminate only a validated creator-owned process group and prove absence."""

    identity_error = _identity_error(identity)
    if identity_error is not None:
        return CleanupResult(STATUS_UNSAFE_GROUP, identity_error)

    if reap_direct_child is not None:
        reap_direct_child()
    probe = _probe_group(identity.child_pgid)
    if probe.state is GroupState.ERROR and reap_direct_child is not None:
        reap_direct_child()
        probe = _probe_group(identity.child_pgid)
    if probe.state is GroupState.ERROR and reap_direct_child is not None:
        # Under load Darwin can keep answering EPERM for an exiting group whose
        # leader is not yet reapable. Keep reaping and probing until the grace
        # deadline instead of failing on the first two answers; EPERM is still
        # never treated as an empty group.
        settle = _wait_for_group_empty(
            identity.child_pgid,
            deadline=time.monotonic() + term_grace,
            poll_interval=poll_interval,
            reap_direct_child=reap_direct_child,
        )
        if settle.status is None:
            return settle
        probe = _probe_group(identity.child_pgid)
    if probe.state is GroupState.ERROR:
        return CleanupResult(STATUS_UNSAFE_GROUP, probe.detail)
    if probe.state is GroupState.EMPTY:
        return CleanupResult(None)

    term_result = _signal_group(identity.child_pgid, signal.SIGTERM)
    if term_result.status is not None:
        return term_result
    wait_result = _wait_for_group_empty(
        identity.child_pgid,
        deadline=time.monotonic() + term_grace,
        poll_interval=poll_interval,
        reap_direct_child=reap_direct_child,
    )
    if wait_result.status is None:
        return wait_result

    # EPERM after our own delivered SIGTERM is a member still exiting (Darwin), not a foreign group: escalate and
    # keep proving absence. EPERM is still never read as empty; a group denied to the end returns 126 below.
    print("[guardian] TERM grace expired; escalating to SIGKILL", file=sys.stderr)
    kill_result = _signal_group(identity.child_pgid, signal.SIGKILL)
    if kill_result.status is not None and kill_result.status != STATUS_UNSAFE_GROUP:
        return kill_result
    return _wait_for_group_empty(
        identity.child_pgid,
        deadline=time.monotonic() + kill_settle,
        poll_interval=poll_interval,
        reap_direct_child=reap_direct_child,
    )


class GroupCleanupAttempt:
    """Resume one group cleanup without repeating an issued signal."""

    def __init__(
        self,
        identity: SpawnIdentity,
        *,
        term_grace: float,
        poll_interval: float,
        reap_direct_child: Callable[[], int | None] | None,
        kill_settle: float = DEFAULT_KILL_SETTLE_SECONDS,
    ) -> None:
        self._identity = identity
        self._term_grace = term_grace
        self._kill_settle = kill_settle
        self._poll_interval = poll_interval
        self._reap_direct_child = reap_direct_child
        self._phase = GroupCleanupPhase.NOT_STARTED
        self._result: CleanupResult | None = None

    def _finish(self, result: CleanupResult) -> CleanupResult:
        self._result = result
        self._phase = GroupCleanupPhase.COMPLETE
        return result

    def run(self) -> CleanupResult:
        if self._phase is GroupCleanupPhase.COMPLETE:
            assert self._result is not None
            return self._result
        if self._phase in {
            GroupCleanupPhase.INITIAL_PROBING,
            GroupCleanupPhase.TERM_SIGNALING,
            GroupCleanupPhase.KILL_SIGNALING,
            GroupCleanupPhase.UNCERTAIN,
        }:
            self._phase = GroupCleanupPhase.UNCERTAIN
            return self._finish(
                CleanupResult(
                    STATUS_CLEANUP_FAILED,
                    "group cleanup was interrupted at an indeterminate side-effect boundary",
                )
            )

        if self._phase is GroupCleanupPhase.NOT_STARTED:
            identity_error = _identity_error(self._identity)
            if identity_error is not None:
                return self._finish(CleanupResult(STATUS_UNSAFE_GROUP, identity_error))
            self._phase = GroupCleanupPhase.INITIAL_PROBING
            if self._reap_direct_child is not None:
                self._reap_direct_child()
            probe = _probe_group(self._identity.child_pgid)
            if probe.state is GroupState.ERROR and self._reap_direct_child is not None:
                self._reap_direct_child()
                probe = _probe_group(self._identity.child_pgid)
            if probe.state is GroupState.ERROR and self._reap_direct_child is not None:
                # Under load Darwin can keep answering EPERM for an exiting group
                # whose members are not yet reapable. Keep reaping and probing
                # until the grace deadline; EPERM is never treated as empty.
                settle = _wait_for_group_empty(
                    self._identity.child_pgid,
                    deadline=time.monotonic() + self._term_grace,
                    poll_interval=self._poll_interval,
                    reap_direct_child=self._reap_direct_child,
                )
                if settle.status is None:
                    return self._finish(settle)
                probe = _probe_group(self._identity.child_pgid)
            if probe.state is GroupState.ERROR:
                return self._finish(CleanupResult(STATUS_UNSAFE_GROUP, probe.detail))
            if probe.state is GroupState.EMPTY:
                return self._finish(CleanupResult(None))

            self._phase = GroupCleanupPhase.TERM_SIGNALING
            term_result = _signal_group(self._identity.child_pgid, signal.SIGTERM)
            if term_result.status is not None:
                return self._finish(term_result)
            self._phase = GroupCleanupPhase.TERM_SENT

        if self._phase is GroupCleanupPhase.TERM_SENT:
            wait_result = _wait_for_group_empty(
                self._identity.child_pgid,
                deadline=time.monotonic() + self._term_grace,
                poll_interval=self._poll_interval,
                reap_direct_child=self._reap_direct_child,
            )
            if wait_result.status is None:
                return self._finish(wait_result)
            # As in cleanup_owned_group: EPERM after our delivered SIGTERM is an exiting member, so escalate.
            print("[guardian] TERM grace expired; escalating to SIGKILL", file=sys.stderr)
            self._phase = GroupCleanupPhase.KILL_SIGNALING
            kill_result = _signal_group(self._identity.child_pgid, signal.SIGKILL)
            if kill_result.status is not None and kill_result.status != STATUS_UNSAFE_GROUP:
                return self._finish(kill_result)
            self._phase = GroupCleanupPhase.KILL_SENT

        assert self._phase is GroupCleanupPhase.KILL_SENT
        return self._finish(
            _wait_for_group_empty(
                self._identity.child_pgid,
                deadline=time.monotonic() + self._kill_settle,
                poll_interval=self._poll_interval,
                reap_direct_child=self._reap_direct_child,
            )
        )


def _platform_capability_error() -> str | None:
    required_flags = ("O_DIRECTORY", "O_NOFOLLOW")
    for name in required_flags:
        if not isinstance(getattr(os, name, None), int):
            return f"platform lacks {name}"
    for function in (os.open, os.stat, os.unlink, os.rmdir, os.rename):
        if function not in os.supports_dir_fd:
            return f"platform lacks dir_fd support for {function.__name__}"
    if os.stat not in os.supports_follow_symlinks:
        return "platform lacks no-follow stat support"
    if os.listdir not in os.supports_fd:
        return "platform lacks fd-relative directory listing"
    if not callable(getattr(os, "fchmod", None)):
        return "platform lacks descriptor-relative chmod"
    return None


def _directory_open_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def _capture_temp_identity(path: Path) -> TempIdentity:
    parent_fd = os.open(path.parent, _directory_open_flags())
    root_fd: int | None = None
    try:
        os.set_inheritable(parent_fd, False)
        root_fd = os.open(path.name, _directory_open_flags(), dir_fd=parent_fd)
        os.set_inheritable(root_fd, False)
        metadata = os.fstat(root_fd)
        named_metadata = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
        if not _same_stat(metadata, named_metadata) or not stat.S_ISDIR(metadata.st_mode):
            raise OSError(errno.ESTALE, "run TMPDIR identity changed during capture")
        return TempIdentity(
            path=path,
            device=metadata.st_dev,
            inode=metadata.st_ino,
            parent_fd=parent_fd,
            root_fd=root_fd,
        )
    except BaseException:
        if root_fd is not None:
            os.close(root_fd)
        os.close(parent_fd)
        raise


def _close_temp_identity(identity: TempIdentity) -> None:
    for fd in (identity.root_fd, identity.parent_fd):
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


# A run TMPDIR made here is named with RUN_TMPDIR_PREFIX and its directory descriptor holds an exclusive flock for
# as long as this guardian lives (the descriptor is close-on-exec, so the child never holds it; the kernel lets go
# when the guardian ends, a SIGKILL included). A later guardian that can take that lock knows the owner is gone.
RUN_TMPDIR_PREFIX = "guardian-run-"  # as long as the old "verification-": a test path that grows can push text past a cut
RUN_QUARANTINE_NAME = re.compile(
    rf"\.({RUN_TMPDIR_PREFIX}[a-z0-9_]{{8}})\.guardian-[1-9][0-9]*-(?:[0-9]|[1-5][0-9]|6[0-3])"
)
# Folders of guardians from before the lock (and their cleanup quarantines) carry no lock: they count as left over
# only when nothing in them changed for --stale-tmp-seconds.
LEGACY_TMPDIR_PREFIXES = ("verification-", ".verification-")


@contextmanager
def _lock_temp_parent(parent: Path, operation: int) -> Iterator[int]:
    fd = os.open(parent, _directory_open_flags())
    try:
        fcntl.flock(fd, operation)
        yield fd
    finally:
        os.close(fd)


def _hold_run_tmpdir(identity: TempIdentity) -> None:
    assert identity.root_fd is not None
    fcntl.flock(identity.root_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _newest_change(path: Path) -> float:
    """The latest mtime in the tree, or infinity when part of it cannot be read (then it is kept)."""
    unreadable: list[OSError] = []
    newest = os.lstat(path).st_mtime
    for directory, directories, files in os.walk(path, onerror=unreadable.append):
        for name in (*directories, *files):
            try:
                newest = max(newest, os.lstat(os.path.join(directory, name)).st_mtime)
            except FileNotFoundError:
                continue
    return math.inf if unreadable else newest


def _sweep_left_over_run_tmpdirs(parent: Path, stale_seconds: float, now: float, own: str = "") -> None:
    """Remove run TMPDIRs whose guardian is gone (owner 2026-12-13: a disk full of them failed a regression).

    A held folder goes when its lock can be taken; an older unheld one when nothing in it changed for stale_seconds.
    The lock is held while the folder is removed, so two starting guardians never remove the same one twice and a
    live guardian's folder is never touched. Nothing here can stop the run: a failure is said and the run goes on.
    """
    try:
        # Only list runs after concurrent creators have bound their new directory.
        with _lock_temp_parent(parent, fcntl.LOCK_EX) as parent_fd:
            names = sorted(os.listdir(parent_fd))
    except OSError as exc:
        print(f"[guardian] left-over TMPDIR sweep skipped: {exc}", file=sys.stderr)
        return
    for name in names:
        quarantine = RUN_QUARANTINE_NAME.fullmatch(name)
        if own and (name == own or (quarantine is not None and quarantine[1] == own)):
            continue
        held = name.startswith(RUN_TMPDIR_PREFIX) or quarantine is not None
        if not held and not name.startswith(LEGACY_TMPDIR_PREFIXES):
            continue
        path = parent / name
        try:
            if not stat.S_ISDIR(os.lstat(path).st_mode):
                continue
            if not held and now - _newest_change(path) < stale_seconds:
                continue
            identity = _capture_temp_identity(path)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(identity.root_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                continue  # its guardian still runs
            result = _cleanup_run_tmpdir(identity)
            if result.status is None:
                print(f"[guardian] removed left-over run TMPDIR {path}", file=sys.stderr)
            else:
                print(f"[guardian] left-over run TMPDIR not removed: {result.detail}", file=sys.stderr)
        finally:
            _close_temp_identity(identity)


def _same_stat(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and stat.S_IFMT(left.st_mode) == stat.S_IFMT(right.st_mode)
    )


def _entry_identity(metadata: os.stat_result) -> EntryIdentity:
    return EntryIdentity(
        device=metadata.st_dev,
        inode=metadata.st_ino,
        file_type=stat.S_IFMT(metadata.st_mode),
        mode=stat.S_IMODE(metadata.st_mode),
    )


def _matches_entry(metadata: os.stat_result, expected: EntryIdentity) -> bool:
    return (
        metadata.st_dev == expected.device
        and metadata.st_ino == expected.inode
        and stat.S_IFMT(metadata.st_mode) == expected.file_type
    )


class _TreeChanged(OSError):
    """The set of entries changed under cleanup (an escaped descendant still writing or removing)."""


_CLEANUP_PASSES = 5


def _is_transient(exc: OSError) -> bool:
    return isinstance(exc, _TreeChanged) or exc.errno in (errno.ENOENT, errno.ENOTEMPTY)


def _open_up_directory(name: str, directory_fd: int, mode: int) -> bool:
    """Make a directory the run left unreadable (such as chmod 0) listable; never follows a symlink."""
    if mode & 0o500 != 0o500 and os.chmod in os.supports_follow_symlinks:
        os.chmod(name, mode | 0o700, dir_fd=directory_fd, follow_symlinks=False)
        return True
    return False


def _read_tree_snapshot(
    root_fd: int,
    root_device: int,
    changed: list[tuple[tuple[str, ...], EntryIdentity]],
) -> TreeSnapshot:
    entries: dict[tuple[str, ...], EntryIdentity] = {}
    children: dict[tuple[str, ...], tuple[str, ...]] = {}

    def visit(directory_fd: int, relative: tuple[str, ...]) -> None:
        metadata = os.fstat(directory_fd)
        if metadata.st_dev != root_device or not stat.S_ISDIR(metadata.st_mode):
            raise OSError(errno.EXDEV, "directory crossed the owned filesystem boundary")
        entries[relative] = _entry_identity(metadata)
        names = tuple(sorted(os.listdir(directory_fd)))
        children[relative] = names
        for name in names:
            child_relative = (*relative, name)
            child_metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            if child_metadata.st_dev != root_device:
                raise OSError(errno.EXDEV, "entry crossed the owned filesystem boundary")
            entries[child_relative] = _entry_identity(child_metadata)
            if stat.S_ISDIR(child_metadata.st_mode):
                if _open_up_directory(name, directory_fd, stat.S_IMODE(child_metadata.st_mode)):
                    changed.append((child_relative, entries[child_relative]))
                child_fd = os.open(name, _directory_open_flags(), dir_fd=directory_fd)
                try:
                    opened_metadata = os.fstat(child_fd)
                    if not _same_stat(child_metadata, opened_metadata):
                        raise OSError(errno.ESTALE, "directory identity changed during preflight")
                    visit(child_fd, child_relative)
                finally:
                    os.close(child_fd)

    visit(root_fd, ())
    return TreeSnapshot(entries=entries, children=children)


def _restore_directory_modes(
    root_fd: int,
    changed: list[tuple[tuple[str, ...], EntryIdentity]],
) -> list[str]:
    failures: list[str] = []
    for relative, expected in reversed(changed):
        directory_fd = os.dup(root_fd)
        try:
            os.set_inheritable(directory_fd, False)
            try:
                for name in relative:
                    next_fd = os.open(name, _directory_open_flags(), dir_fd=directory_fd)
                    os.close(directory_fd)
                    directory_fd = next_fd
                metadata = os.fstat(directory_fd)
                if _matches_entry(metadata, expected):
                    os.fchmod(directory_fd, expected.mode)
            except FileNotFoundError:
                continue
            except OSError as exc:
                failures.append(f"{'/'.join(relative) or '.'}: {exc}")
        finally:
            os.close(directory_fd)
    return failures


def _delete_snapshot_tree(
    root_fd: int,
    snapshot: TreeSnapshot,
) -> list[tuple[tuple[str, ...], EntryIdentity]]:
    changed: list[tuple[tuple[str, ...], EntryIdentity]] = []

    def delete_contents(directory_fd: int, relative: tuple[str, ...]) -> None:
        expected_directory = snapshot.entries[relative]
        current_directory = os.fstat(directory_fd)
        if not _matches_entry(current_directory, expected_directory):
            raise OSError(errno.ESTALE, "directory identity changed before deletion")
        current_mode = stat.S_IMODE(current_directory.st_mode)
        if current_mode & 0o700 != 0o700:
            os.fchmod(directory_fd, current_mode | 0o700)
            changed.append((relative, expected_directory))

        current_names = tuple(sorted(os.listdir(directory_fd)))
        if current_names != snapshot.children[relative]:
            raise _TreeChanged(errno.ESTALE, "directory contents changed after preflight")
        for name in current_names:
            child_relative = (*relative, name)
            expected_child = snapshot.entries[child_relative]
            child_metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            if not _matches_entry(child_metadata, expected_child):
                raise OSError(errno.ESTALE, "entry identity changed before deletion")
            if expected_child.file_type == stat.S_IFDIR:
                child_fd = os.open(name, _directory_open_flags(), dir_fd=directory_fd)
                try:
                    if not _matches_entry(os.fstat(child_fd), expected_child):
                        raise OSError(errno.ESTALE, "directory identity changed while opening")
                    delete_contents(child_fd, child_relative)
                finally:
                    os.close(child_fd)
                final_metadata = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
                if not _matches_entry(final_metadata, expected_child):
                    raise OSError(errno.ESTALE, "directory identity changed before rmdir")
                os.rmdir(name, dir_fd=directory_fd)
            else:
                os.unlink(name, dir_fd=directory_fd)

    try:
        delete_contents(root_fd, ())
    except BaseException:
        restore_failures = _restore_directory_modes(root_fd, changed)
        if restore_failures:
            raise OSError(
                errno.EIO,
                "cleanup failed and mode restoration was incomplete: "
                + "; ".join(restore_failures),
            )
        raise
    return changed


def _quarantine_name(identity: TempIdentity) -> str:
    assert identity.parent_fd is not None
    quarantine = RUN_QUARANTINE_NAME.fullmatch(identity.path.name)
    run_name = quarantine[1] if quarantine else identity.path.name
    for counter in range(64):
        candidate = f".{run_name}.guardian-{os.getpid()}-{counter}"
        try:
            os.stat(candidate, dir_fd=identity.parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            return candidate
    raise OSError(errno.EEXIST, "cannot allocate bounded quarantine name")


def _cleanup_run_tmpdir(identity: TempIdentity) -> CleanupResult:
    owns_descriptors = identity.parent_fd is None or identity.root_fd is None
    active_identity = identity
    if owns_descriptors:
        try:
            active_identity = _capture_temp_identity(identity.path)
        except FileNotFoundError:
            return CleanupResult(None)
        except OSError as exc:
            return CleanupResult(STATUS_CLEANUP_FAILED, f"cannot bind run TMPDIR: {exc}")
    assert active_identity.parent_fd is not None
    assert active_identity.root_fd is not None
    parent_fd = active_identity.parent_fd
    root_fd = active_identity.root_fd
    quarantine: str | None = None
    changed: list[tuple[tuple[str, ...], EntryIdentity]] = []
    try:
        root_metadata = os.fstat(root_fd)
        expected_root = EntryIdentity(
            identity.device,
            identity.inode,
            stat.S_IFDIR,
            stat.S_IMODE(root_metadata.st_mode),
        )
        if not _matches_entry(root_metadata, expected_root):
            raise OSError(errno.ESTALE, "run TMPDIR root descriptor identity changed")

        for attempt in range(1, _CLEANUP_PASSES + 1):
            try:
                snapshot = _read_tree_snapshot(root_fd, identity.device, changed)
                break
            except FileNotFoundError:  # an escaped descendant removed an entry meanwhile
                if attempt == _CLEANUP_PASSES:
                    raise
        named_metadata = os.stat(identity.path.name, dir_fd=parent_fd, follow_symlinks=False)
        if not _matches_entry(named_metadata, expected_root):
            raise OSError(errno.ESTALE, "run TMPDIR name no longer identifies the owned inode")

        quarantine = _quarantine_name(active_identity)
        named_metadata = os.stat(identity.path.name, dir_fd=parent_fd, follow_symlinks=False)
        if not _matches_entry(named_metadata, expected_root):
            raise OSError(errno.ESTALE, "run TMPDIR identity changed before quarantine")
        os.rename(
            identity.path.name,
            quarantine,
            src_dir_fd=parent_fd,
            dst_dir_fd=parent_fd,
        )
        quarantined_metadata = os.stat(quarantine, dir_fd=parent_fd, follow_symlinks=False)
        if (
            not _matches_entry(quarantined_metadata, expected_root)
            or not _matches_entry(os.fstat(root_fd), expected_root)
        ):
            raise OSError(errno.ESTALE, "quarantine identity changed after rename")

        for attempt in range(1, _CLEANUP_PASSES + 1):
            try:
                if attempt > 1:
                    snapshot = _read_tree_snapshot(root_fd, identity.device, changed)
                changed += _delete_snapshot_tree(root_fd, snapshot)
                quarantined_metadata = os.stat(quarantine, dir_fd=parent_fd, follow_symlinks=False)
                if not _matches_entry(quarantined_metadata, expected_root):
                    raise OSError(errno.ESTALE, "quarantine identity changed before final rmdir")
                os.rmdir(quarantine, dir_fd=parent_fd)
                break
            except OSError as exc:
                if attempt == _CLEANUP_PASSES or not _is_transient(exc):
                    raise
    except OSError as exc:
        restore_failures = _restore_directory_modes(root_fd, changed)
        residue = quarantine or identity.path.name
        restore_detail = (
            "; mode restoration incomplete: " + "; ".join(restore_failures)
            if restore_failures
            else ""
        )
        return CleanupResult(
            STATUS_CLEANUP_FAILED,
            "cannot remove run TMPDIR: "
            f"{exc}{restore_detail}; residue={residue} "
            f"dev={identity.device} ino={identity.inode}",
        )
    finally:
        if owns_descriptors:
            _close_temp_identity(active_identity)
    return CleanupResult(None)


class CleanupCoordinator:
    def __init__(
        self,
        *,
        child: subprocess.Popen[bytes],
        spawn_identity: SpawnIdentity,
        temp_identity: TempIdentity,
        term_grace: float,
        poll_interval: float,
        reap_group_orphans: bool = False,
        kill_settle: float = DEFAULT_KILL_SETTLE_SECONDS,
    ) -> None:
        self._child = child
        self._spawn_identity = spawn_identity
        self._temp_identity = temp_identity
        self._term_grace = term_grace
        self._poll_interval = poll_interval
        self._completed_status: int | None = None
        self._original_status: int | None = None
        self._phase = CoordinatorPhase.NOT_STARTED
        self._group_attempt = GroupCleanupAttempt(
            spawn_identity,
            term_grace=term_grace,
            poll_interval=poll_interval,
            reap_direct_child=self._reap if reap_group_orphans else child.poll,
            kill_settle=kill_settle,
        )
        self.cleanup_failed = False

    def _reap(self) -> int | None:
        status = self._child.poll()
        _reap_exited_group_members(self._child, self._spawn_identity.child_pgid)
        return status if status is not None else self._child.returncode

    def run_once(self, original_status: int) -> int:
        if self._completed_status is not None:
            return self._completed_status

        if self._phase is CoordinatorPhase.NOT_STARTED:
            self._original_status = original_status
            self._phase = CoordinatorPhase.GROUP
            print(
                f"[guardian] cleanup started (original status {original_status})",
                file=sys.stderr,
            )
        assert self._original_status is not None
        latched_status = self._original_status

        if self._phase is CoordinatorPhase.TEMP_STARTED:
            self.cleanup_failed = True
            self._completed_status = STATUS_CLEANUP_FAILED
            print(
                "[guardian] run TMPDIR cleanup was interrupted; "
                f"original status {latched_status}; refusing to repeat filesystem work",
                file=sys.stderr,
            )
            self._phase = CoordinatorPhase.COMPLETE
            return self._completed_status

        group_result = self._group_attempt.run()

        # The direct child is always ours to reap.  Group-absence proof means a
        # valid child can no longer be running, so this wait cannot become open-ended.
        child_status = self._child.poll()
        if child_status is None and group_result.status is None:
            try:
                child_status = self._child.wait(timeout=self._term_grace)
            except subprocess.TimeoutExpired:
                group_result = CleanupResult(
                    STATUS_CLEANUP_FAILED, "direct child did not become waitable"
                )

        if group_result.status is None:
            self._phase = CoordinatorPhase.TEMP_STARTED
            temp_result = _cleanup_run_tmpdir(self._temp_identity)
        else:
            temp_result = CleanupResult(None)
        failure = group_result if group_result.status is not None else temp_result
        if failure.status is not None:
            self.cleanup_failed = True
            category = (
                "run TMPDIR cleanup failed"
                if temp_result.status is not None and group_result.status is None
                else "owned process-group cleanup failed"
            )
            print(
                f"[guardian] {category}; original status {latched_status}: {failure.detail}",
                file=sys.stderr,
            )
            self._completed_status = failure.status
        else:
            self._completed_status = latched_status
        self._phase = CoordinatorPhase.COMPLETE
        return self._completed_status


def _positive_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise argparse.ArgumentTypeError("must be finite")
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout-seconds", type=_positive_float, required=True)
    parser.add_argument("--term-grace-seconds", type=_positive_float, default=5.0)
    parser.add_argument("--kill-settle-seconds", type=_positive_float, default=DEFAULT_KILL_SETTLE_SECONDS)
    parser.add_argument("--poll-interval-seconds", type=_positive_float, default=0.05)
    parser.add_argument("--tmp-parent", type=Path)
    parser.add_argument("--stale-tmp-seconds", type=_positive_float, default=3600.0)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--readiness-timeout-seconds", type=_positive_float, default=10.0)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    if args.command and args.command[0] == "--":
        args.command = args.command[1:]
    if not args.command:
        parser.error("a command is required after --")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    capability_error = _platform_capability_error()
    if capability_error is not None:
        print(f"[guardian] unsupported cleanup platform: {capability_error}", file=sys.stderr)
        return STATUS_UNSAFE_GROUP
    original_parent = os.getppid()
    guardian_pgid = os.getpgrp()
    try:
        caller_pgid = os.getpgid(original_parent)
    except OSError as exc:
        print(f"[guardian] original parent unavailable before spawn: {exc}", file=sys.stderr)
        return STATUS_PARENT_LOST

    pending_signal: list[int] = []

    def remember_signal(signum: int, _frame: object) -> None:
        if not pending_signal:
            pending_signal.append(signum)

    watched_signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    previous_handlers = {signum: signal.getsignal(signum) for signum in watched_signals}

    def restore_signal_handlers() -> None:
        for signum, previous_handler in previous_handlers.items():
            signal.signal(signum, previous_handler)

    for signum in watched_signals:
        signal.signal(signum, remember_signal)

    previous_subreaper = _set_child_subreaper(True)
    try:
        return _main_with_subreaper(args, original_parent, guardian_pgid, caller_pgid,
                                    pending_signal, restore_signal_handlers,
                                    previous_subreaper is not None)
    finally:
        if previous_subreaper is False:
            _set_child_subreaper(False)


def _main_with_subreaper(args, original_parent, guardian_pgid, caller_pgid,
                         pending_signal, restore_signal_handlers, subreaper):
    tmp_parent = args.tmp_parent if args.tmp_parent is not None else Path(tempfile.gettempdir())
    run_tmpdir = None
    temp_identity = None
    try:
        # Concurrent starts can create directories in parallel. Sweep waits for
        # each newly visible directory to have its own lock before listing.
        with _lock_temp_parent(tmp_parent, fcntl.LOCK_SH):
            run_tmpdir = Path(tempfile.mkdtemp(prefix=RUN_TMPDIR_PREFIX, dir=tmp_parent))
            temp_identity = _capture_temp_identity(run_tmpdir)
            _hold_run_tmpdir(temp_identity)
    except OSError as exc:
        restore_signal_handlers()
        if temp_identity is not None:
            _close_temp_identity(temp_identity)
        if run_tmpdir is None:
            print(f"[guardian] run TMPDIR creation failed: {exc}", file=sys.stderr)
        else:
            print(f"[guardian] run TMPDIR descriptor capture failed: {exc}", file=sys.stderr)
            print(f"[guardian] preserving unbound pre-spawn residue path={run_tmpdir}", file=sys.stderr)
        return STATUS_CLEANUP_FAILED
    if args.tmp_parent is not None:
        # Walking old directories can take time. Start the sweep alongside the
        # run, and only in a parent that the caller supplied for guardian runs.
        threading.Thread(
            target=_sweep_left_over_run_tmpdirs,
            args=(tmp_parent, args.stale_tmp_seconds, time.time(), run_tmpdir.name),
            name="tmpdir-sweep",
            daemon=True,
        ).start()
    environment = os.environ.copy()
    environment["TMPDIR"] = str(run_tmpdir)

    try:
        child = subprocess.Popen(args.command, env=environment, start_new_session=True)
    except (OSError, ValueError) as exc:
        temp_result = _cleanup_run_tmpdir(temp_identity)
        _close_temp_identity(temp_identity)
        restore_signal_handlers()
        print(f"[guardian] child spawn failed: {exc}", file=sys.stderr)
        if temp_result.status is not None:
            print(f"[guardian] run TMPDIR cleanup failed: {temp_result.detail}", file=sys.stderr)
            return STATUS_CLEANUP_FAILED
        return 127 if isinstance(exc, FileNotFoundError) else 126

    # Successful start_new_session=True means setsid(2) completed in the child
    # before exec and established child PID == session ID == process-group ID.
    # Discovering that PGID afterward with getpgid(child.pid) races a fast exit.
    child_pgid = child.pid

    spawn_identity = SpawnIdentity(
        child_pid=child.pid,
        child_pgid=child_pgid,
        guardian_pgid=guardian_pgid,
        caller_pgid=caller_pgid,
    )
    print(
        "[guardian] spawned "
        f"pid={child.pid} pgid={child_pgid} guardian_pgid={guardian_pgid} "
        f"caller_pgid={caller_pgid} run_tmpdir={run_tmpdir}",
        file=sys.stderr,
    )
    coordinator = CleanupCoordinator(
        child=child,
        spawn_identity=spawn_identity,
        temp_identity=temp_identity,
        term_grace=args.term_grace_seconds,
        poll_interval=args.poll_interval_seconds,
        reap_group_orphans=subreaper,
        kill_settle=args.kill_settle_seconds,
    )
    wakeup = threading.Event()

    try:
        original_status: int | None = None
        if args.ready_file is not None:
            readiness_deadline = time.monotonic() + args.readiness_timeout_seconds
            while not args.ready_file.exists():
                if pending_signal:
                    original_status = 128 + pending_signal[0]
                    break
                if os.getppid() != original_parent:
                    print("[guardian] original parent was lost", file=sys.stderr)
                    original_status = STATUS_PARENT_LOST
                    break
                child_returncode = child.poll()
                if child_returncode is not None:
                    original_status = _shell_status(child_returncode)
                    break
                remaining = readiness_deadline - time.monotonic()
                if remaining <= 0:
                    print("[guardian] readiness timeout expired", file=sys.stderr)
                    original_status = STATUS_TIMEOUT
                    break
                wakeup.wait(min(args.poll_interval_seconds, remaining))
            if original_status is None:
                print(f"[guardian] readiness observed file={args.ready_file}", file=sys.stderr)

        deadline = time.monotonic() + args.timeout_seconds
        while original_status is None:
            if pending_signal:
                original_status = 128 + pending_signal[0]
                break
            if os.getppid() != original_parent:
                print("[guardian] original parent was lost", file=sys.stderr)
                original_status = STATUS_PARENT_LOST
                break
            if time.monotonic() >= deadline:
                print("[guardian] absolute timeout expired", file=sys.stderr)
                original_status = STATUS_TIMEOUT
                break
            child_returncode = child.poll()
            if child_returncode is not None:
                original_status = _shell_status(child_returncode)
                break
            wakeup.wait(
                min(args.poll_interval_seconds, max(0.0, deadline - time.monotonic()))
            )
        final_status = coordinator.run_once(original_status)
        print(f"[guardian] exiting status={final_status}", file=sys.stderr)
        return final_status
    except BaseException as exc:
        coordinator.run_once(STATUS_CLEANUP_FAILED)
        if coordinator.cleanup_failed:
            print(
                "[guardian] monitor exception cleanup failed; "
                f"original exception {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
            return STATUS_CLEANUP_FAILED
        raise
    finally:
        _close_temp_identity(temp_identity)
        restore_signal_handlers()


if __name__ == "__main__":
    raise SystemExit(main())
