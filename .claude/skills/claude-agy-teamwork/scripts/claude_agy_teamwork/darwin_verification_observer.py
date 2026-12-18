"""Exact PID, process-group, and CWD queries through macOS libproc, without a shell."""

from __future__ import annotations

import ctypes
import errno
import os
import time


class _ShortBSDInfo(ctypes.Structure):
    # Darwin sys/proc_info.h, proc_bsdshortinfo (PROC_PIDT_SHORTBSDINFO).
    _fields_ = [
        (name, ctypes.c_uint32)
        for name in ("pid", "ppid", "pgid", "status")
    ] + [
        ("comm", ctypes.c_char * 16),
    ] + [
        (name, ctypes.c_uint32)
        for name in ("flags", "uid", "gid", "ruid", "rgid", "svuid", "svgid", "reserved")
    ]


class _UniqueInfo(ctypes.Structure):
    # Apple XNU proc_info_private.h documents this 56-byte API structure:
    # https://github.com/apple-oss-distributions/xnu/blob/main/bsd/sys/proc_info_private.h
    _fields_ = [
        ("executable_uuid", ctypes.c_uint8 * 16),
        ("uniqueid", ctypes.c_uint64),
        ("parent_uniqueid", ctypes.c_uint64),
        ("idversion", ctypes.c_int32),
        ("parent_idversion", ctypes.c_int32),
        ("reserved2", ctypes.c_uint64),
        ("reserved3", ctypes.c_uint64),
    ]


class _VinfoStat(ctypes.Structure):
    # Darwin sys/proc_info.h, struct vinfo_stat (136 bytes).
    _fields_ = [
        ("dev", ctypes.c_uint32),
        ("mode", ctypes.c_uint16),
        ("nlink", ctypes.c_uint16),
        ("ino", ctypes.c_uint64),
        ("uid", ctypes.c_uint32),
        ("gid", ctypes.c_uint32),
    ] + [
        (name, ctypes.c_int64)
        for name in (
            "atime", "atimensec", "mtime", "mtimensec", "ctime", "ctimensec",
            "birthtime", "birthtimensec", "size", "blocks",
        )
    ] + [
        ("blksize", ctypes.c_int32),
        ("flags", ctypes.c_uint32),
        ("gen", ctypes.c_uint32),
        ("rdev", ctypes.c_uint32),
        ("qspare", ctypes.c_int64 * 2),
    ]


class _VnodeInfoPath(ctypes.Structure):
    # struct vnode_info_path: vnode_info (vinfo_stat, type, pad, fsid_t) + MAXPATHLEN path.
    _fields_ = [
        ("stat", _VinfoStat),
        ("type", ctypes.c_int),
        ("pad", ctypes.c_int),
        ("fsid", ctypes.c_int32 * 2),
        ("path", ctypes.c_char * 1024),
    ]


class _VnodePathInfo(ctypes.Structure):
    # struct proc_vnodepathinfo (PROC_PIDVNODEPATHINFO), 2352 bytes.
    _fields_ = [("cdir", _VnodeInfoPath), ("rdir", _VnodeInfoPath)]


_libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
_libproc.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
_libproc.proc_pidinfo.restype = ctypes.c_int
_libproc.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
_libproc.proc_listpids.restype = ctypes.c_int


def _check_deadline(deadline: float | None) -> None:
    if deadline is not None and time.monotonic() >= deadline:
        raise TimeoutError("native process observation deadline exhausted")


def _read_info(pid: int, flavor: int, info: ctypes.Structure, deadline: float | None) -> bool:
    _check_deadline(deadline)
    ctypes.set_errno(0)
    count = _libproc.proc_pidinfo(pid, flavor, 0, ctypes.byref(info), ctypes.sizeof(info))
    error = ctypes.get_errno()
    _check_deadline(deadline)
    if count == 0 and error in {errno.ESRCH, errno.ENOENT}:
        return False
    if count == 0 and error in {errno.EPERM, errno.EACCES}:
        # A process can disappear between group enumeration and metadata
        # lookup. Permission denial alone is never evidence of absence.
        try:
            os.getpgid(pid)
        except ProcessLookupError:
            _check_deadline(deadline)
            return False
    if count != ctypes.sizeof(info):
        raise OSError(error or errno.EIO, f"native PID {pid} observation failed or was truncated")
    return True


def cwd_for_pid(pid: int, deadline: float | None) -> str | None:
    """Resolved CWD of ``pid``, or None when it is absent, a zombie, or kernel-denied.

    A denied CWD is unobservable, never evidence of absence; callers decide how
    to classify it. Other failures and truncated results raise OSError."""
    if pid <= 0:
        raise ValueError("process CWD requires a positive PID")
    _check_deadline(deadline)
    info = _VnodePathInfo()
    ctypes.set_errno(0)
    count = _libproc.proc_pidinfo(pid, 9, 0, ctypes.byref(info), ctypes.sizeof(info))
    error = ctypes.get_errno()
    _check_deadline(deadline)
    if count == 0 and error in {errno.ESRCH, errno.ENOENT, errno.EPERM, errno.EACCES}:
        return None
    if count != ctypes.sizeof(info):
        raise OSError(error or errno.EIO, f"native PID {pid} CWD observation failed or was truncated")
    path = os.fsdecode(info.cdir.path)
    return os.path.realpath(path) if path else None


def identity_for_pid(pid: int, deadline: float | None) -> tuple[int, str, int] | None:
    if pid <= 0:
        raise ValueError("process identity requires a positive PID")
    # Full BSD metadata denies setuid children such as macOS ps. These two
    # restricted flavors expose only the group and kernel process generation.
    before, info, after = _UniqueInfo(), _ShortBSDInfo(), _UniqueInfo()
    if not _read_info(pid, 17, before, deadline):
        return None
    if not _read_info(pid, 13, info, deadline):
        return None
    if not _read_info(pid, 17, after, deadline):
        return None
    if info.pid != pid or info.pgid <= 0 or before.uniqueid == 0 or before.uniqueid != after.uniqueid:
        raise ValueError("native PID observation identity mismatched")
    return info.pid, f"darwin-generation:{before.uniqueid}", info.pgid


def pids_for_group(pgid: int, deadline: float | None) -> tuple[int, ...]:
    if pgid <= 0:
        raise ValueError("process group requires a positive ID")
    # PROC_PGRP_ONLY restricts the kernel query to the owned group. Grow on a
    # full buffer so concurrent forks cannot silently truncate observation.
    capacity = 64
    for _ in range(12):
        _check_deadline(deadline)
        buffer = (ctypes.c_int * capacity)()
        ctypes.set_errno(0)
        count = _libproc.proc_listpids(2, pgid, buffer, ctypes.sizeof(buffer))
        error = ctypes.get_errno()
        _check_deadline(deadline)
        if count < 0 or (count == 0 and error):
            raise OSError(error or errno.EIO, "native group observation failed")
        if count % ctypes.sizeof(ctypes.c_int):
            raise ValueError("native process group observation was malformed")
        if count < ctypes.sizeof(buffer):
            return tuple(sorted({pid for pid in buffer[:count // ctypes.sizeof(ctypes.c_int)] if pid > 0}))
        capacity *= 2
    raise OSError(errno.EOVERFLOW, "native process group observation did not stabilize")
