#!/usr/bin/env python3
"""Register one ``scripts/verify --regression`` run and print how many runs are going on this machine, itself included.

No run waits for another (owner 2026-12-13: "잠금 자체가 없어져야할텐데 … 여러 세션에서 돌릴 수 있도록"). Each run
keeps a file of its own in the runs folder open on descriptor 9 and holds flock(2) on it; flock locks the open file, so
the lock lasts while the script or the process guardian (the only child that keeps the descriptor) is alive and the
kernel drops it when the last of them is gone, however it ended. A file whose lock can be taken belongs to a run that
has ended and is removed. ``scripts/verify`` divides its worker budget by the printed count, so runs started together
share the CPUs one run would use instead of each taking them all (11-25: six runs at once, load average 52).

Exit status 0 with the count on stdout; any failure prints 1 (the run goes on alone, as if no other ran) and says why
on stderr."""
from __future__ import annotations

import argparse
import fcntl
import os
from pathlib import Path
import re
import stat
import sys
import time


# A run's file exists a moment before its lock is taken (the script opens it, then this helper locks it): a free file
# this young belongs to a run that is starting, so it counts and is kept.
STARTING_SECONDS = 30.0
LOCK_RETRY_SECONDS = 5.0


REGISTRATION_NAME = re.compile(r"\.verify-regression-run-[a-zA-Z0-9]{10}")
REGISTRATION_MARKER = b"scripts/verify regression registration\n"


def _owned_file(metadata: os.stat_result) -> bool:
    return (
        stat.S_ISREG(metadata.st_mode)
        and metadata.st_uid == os.geteuid()
        and metadata.st_nlink == 1
        and stat.S_IMODE(metadata.st_mode) == 0o600
    )


def _matches_path(path: Path, metadata: os.stat_result) -> bool:
    named = path.lstat()
    return _owned_file(named) and os.path.samestat(named, metadata)


def _marked(fd: int) -> bool:
    return os.pread(fd, len(REGISTRATION_MARKER) + 1, 0) == REGISTRATION_MARKER


def unlink_registration(path: Path, fd: int) -> None:
    if not REGISTRATION_NAME.fullmatch(path.name):
        return
    metadata = os.fstat(fd)
    if _owned_file(metadata) and _marked(fd) and _matches_path(path, metadata):
        path.unlink()


def _active(path: Path, now: float) -> bool:
    """Count a registered run that is active or starting, and remove stale registrations."""
    try:
        if not _owned_file(path.lstat()):
            return False
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        metadata = os.fstat(fd)
        if not _owned_file(metadata) or not _marked(fd) or not _matches_path(path, metadata):
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        if now - os.fstat(fd).st_mtime < STARTING_SECONDS:
            return True
        unlink_registration(path, fd)
        return False
    except OSError:
        return False
    finally:
        os.close(fd)


def register(fd: int, path: Path, now: float | None = None) -> int:
    """Mark and lock this run's file, then count all active registrations."""
    own = os.fstat(fd)
    if (
        not REGISTRATION_NAME.fullmatch(path.name)
        or not _owned_file(own)
        or not _matches_path(path, own)
        or own.st_size != 0
    ):
        raise OSError("invalid new regression registration")
    os.pwrite(fd, REGISTRATION_MARKER, 0)
    # Another run counting at the same moment holds this file's lock for an instant (``_active``): try again briefly.
    deadline = time.monotonic() + LOCK_RETRY_SECONDS
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)
    now = time.time() if now is None else now
    others = 0
    for other in path.parent.iterdir():
        if other != path and REGISTRATION_NAME.fullmatch(other.name) and _active(other, now):
            others += 1
    return others + 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fd", type=int, required=True)
    parser.add_argument("--file", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        count = register(args.fd, args.file)
    except OSError as exc:
        print(f"[verify] 동시 실행 수를 세지 못해 혼자 도는 것으로 봅니다: {exc}", file=sys.stderr)
        count = 1
    print(count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
