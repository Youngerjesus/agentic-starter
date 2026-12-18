from __future__ import annotations

import os
import ctypes
import errno
import subprocess
import sys
from unittest.mock import patch

import pytest

from claude_agy_teamwork.verification_execution import _TaskLocalObserver


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_exact_identity_and_group_do_not_launch_process_table_commands():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        with patch("subprocess.run", side_effect=PermissionError("sandbox denies process table commands")):
            first = _TaskLocalObserver.identity_for_pid(child.pid)
            assert first is not None
            assert first.pid == child.pid
            assert first.pgid == child.pid
            assert first.os_start_identity
            assert _TaskLocalObserver.identity_for_pid(child.pid) == first
            assert first in _TaskLocalObserver.identities_for_group(child.pid)
            assert _TaskLocalObserver.identity_for_pid(os.getpid()).pgid != child.pid
            child.kill()
            child.wait(timeout=60)
            assert _TaskLocalObserver.identity_for_pid(child.pid) is None
            assert _TaskLocalObserver.identities_for_group(child.pid) == ()
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=60)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_native_permission_denial_is_not_reported_as_absence():
    from claude_agy_teamwork import darwin_verification_observer as native
    from claude_agy_teamwork.verification_execution import VerificationOwnershipError

    def denied(*args):
        ctypes.set_errno(errno.EPERM)
        return 0

    with patch.object(native._libproc, "proc_pidinfo", side_effect=denied):
        with pytest.raises(VerificationOwnershipError):
            _TaskLocalObserver.identity_for_pid(os.getpid())
    with patch.object(native._libproc, "proc_listpids", side_effect=denied):
        with pytest.raises(VerificationOwnershipError):
            _TaskLocalObserver.identities_for_group(os.getpgrp())


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_native_expired_deadline_does_not_query_the_kernel():
    from claude_agy_teamwork import darwin_verification_observer as native
    from claude_agy_teamwork.verification_execution import VerificationOwnershipError

    with patch.object(native._libproc, "proc_pidinfo") as query:
        with pytest.raises(VerificationOwnershipError):
            _TaskLocalObserver.identity_for_pid(os.getpid(), deadline=0)
        query.assert_not_called()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_exit_race_requires_independent_pid_absence_after_denied_metadata():
    from claude_agy_teamwork import darwin_verification_observer as native

    def denied(*args):
        ctypes.set_errno(errno.EPERM)
        return 0

    with (
        patch.object(native._libproc, "proc_pidinfo", side_effect=denied),
        patch.object(os, "getpgid", side_effect=ProcessLookupError(errno.ESRCH, "exited")),
    ):
        assert _TaskLocalObserver.identity_for_pid(12345) is None


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_pid_reuse_between_metadata_queries_is_rejected():
    from claude_agy_teamwork import darwin_verification_observer as native
    from claude_agy_teamwork.verification_execution import VerificationOwnershipError

    generation = iter((100, 101))

    def query(pid, flavor, argument, buffer, size):
        if flavor == 17:
            info = ctypes.cast(buffer, ctypes.POINTER(native._UniqueInfo)).contents
            info.uniqueid = next(generation)
        elif flavor == 13:
            info = ctypes.cast(buffer, ctypes.POINTER(native._ShortBSDInfo)).contents
            info.pid = pid
            info.pgid = pid
        else:
            pytest.fail("privileged full metadata must not be queried")
        return size

    with patch.object(native._libproc, "proc_pidinfo", side_effect=query):
        with pytest.raises(VerificationOwnershipError, match="identity mismatched"):
            _TaskLocalObserver.identity_for_pid(12345)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_identity_survives_exec_without_accepting_a_new_process_generation():
    after_code = "import sys,time; print('after',flush=True); time.sleep(30)"
    before_code = (
        "import os,sys; print('before',flush=True); sys.stdin.readline(); "
        f"os.execv(sys.executable,[sys.executable,'-c',{after_code!r}])"
    )
    child = subprocess.Popen([sys.executable, "-c", before_code], start_new_session=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "before"
        before = _TaskLocalObserver.identity_for_pid(child.pid)
        child.stdin.write("go\n")
        child.stdin.flush()
        assert child.stdout.readline().strip() == "after"
        assert before is not None
        assert _TaskLocalObserver.identity_for_pid(child.pid) == before
    finally:
        child.kill()
        child.communicate(timeout=60)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_cwd_for_pid_reads_live_cwd_and_reports_reaped_process_absent(tmp_path):
    from claude_agy_teamwork import darwin_verification_observer as native

    # The kernel must fill exactly struct proc_vnodepathinfo (SDK sizeof 2352).
    assert ctypes.sizeof(native._VnodePathInfo) == 2352
    info = native._VnodePathInfo()
    returned = native._libproc.proc_pidinfo(os.getpid(), 9, 0, ctypes.byref(info), ctypes.sizeof(info))
    assert returned == ctypes.sizeof(info)

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], cwd=tmp_path)
    try:
        assert native.cwd_for_pid(child.pid, None) == os.path.realpath(tmp_path)
        child.kill()
        child.wait(timeout=60)
        assert native.cwd_for_pid(child.pid, None) is None
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=60)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_cwd_for_pid_permission_denial_is_unobservable_not_an_error():
    from claude_agy_teamwork import darwin_verification_observer as native

    def denied(*args):
        ctypes.set_errno(errno.EPERM)
        return 0

    with patch.object(native._libproc, "proc_pidinfo", side_effect=denied) as query:
        assert native.cwd_for_pid(os.getpid(), None) is None
    query.assert_called_once()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS native observer")
def test_cwd_for_pid_rejects_truncated_result_and_expired_deadline():
    from claude_agy_teamwork import darwin_verification_observer as native

    with patch.object(native._libproc, "proc_pidinfo", return_value=100):
        with pytest.raises(OSError):
            native.cwd_for_pid(os.getpid(), None)
    with patch.object(native._libproc, "proc_pidinfo") as query:
        with pytest.raises(TimeoutError):
            native.cwd_for_pid(os.getpid(), 0)
        query.assert_not_called()
