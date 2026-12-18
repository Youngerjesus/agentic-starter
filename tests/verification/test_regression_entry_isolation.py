from contextlib import ExitStack
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from textwrap import dedent

import pytest

from scripts.verification import process_guardian as guardian, regression_isolation


def make_paths(tmp_path):
    root = tmp_path / 'staged "checkout"'
    root.mkdir()
    guard = root / "scripts/verification/regression_guard.py"
    guard.parent.mkdir(parents=True)
    guard.write_bytes(Path(regression_isolation.__file__).with_name(guard.name).read_bytes())
    return {
        "root": root,
        "output": tmp_path / "output",
        "cache": tmp_path / "cache",
        "temp": tmp_path / "scratch",
    }


@pytest.fixture
def paths():
    with TemporaryDirectory() as base:
        yield make_paths(Path(base).resolve())


def test_builds_an_allowlisted_environment(paths, monkeypatch):
    forwarded = {
        "VERIFY_REGRESSION_REQUEST": str(paths["output"] / "request.json"),
        "VERIFY_WORKER_BUDGET": "2",
    }
    for key, value in forwarded.items():
        monkeypatch.setenv(key, value)
    for key in ("SERVICE_TOKEN", "APP_STATE_STORE", "PYTHONPATH", "PYTEST_ADDOPTS",
                "HTTP_PROXY", "SSH_AUTH_SOCK", "GIT_CONFIG_GLOBAL", "PYTHONDONTWRITEBYTECODE",
                "APP_STATE_HOME"):
        monkeypatch.setenv(key, "must not be inherited")

    _, environment = regression_isolation.isolated_command([sys.executable], **paths)

    assert all(environment[key] == value for key, value in forwarded.items())
    assert "must not be inherited" not in environment.values()
    assert Path(environment["HOME"]) == paths["temp"].resolve() / "home"
    assert Path(environment["TMPDIR"]) == paths["temp"].resolve()
    assert Path(environment["PYTHONPYCACHEPREFIX"]) == paths["cache"].resolve()


def test_rejects_writable_alias_of_candidate(paths):
    paths["output"].symlink_to(paths["root"], target_is_directory=True)
    with pytest.raises(ValueError, match="separate directories"):
        regression_isolation.isolated_command([sys.executable], **paths)


def test_broken_guard_stops_before_user_code(paths):
    guard = paths["root"] / "scripts/verification/regression_guard.py"
    guard.write_text("raise RuntimeError('broken guard')")
    cmd, env = regression_isolation.isolated_command([sys.executable, "-c", "print('ran')"], **paths)
    assert (Path(env["PYTHONPATH"]) / "regression_guard.py").read_bytes() == guard.read_bytes()
    result = subprocess.run(cmd, cwd=paths["root"], env=env, capture_output=True, text=True)
    assert result.returncode != 0 and "broken guard" in result.stderr
    assert "ran" not in result.stdout


def test_python_isolates_files_network_and_children(monkeypatch):
    # Defer interruption through resource acquisition and cleanup. During
    # communicate we can unwind immediately because the child is registered.
    class ProbeInterrupted(BaseException):
        pass

    pending = None
    waiting = False

    def interrupt(signum, frame):
        nonlocal pending
        if pending is None:
            pending = signum
            if waiting:
                raise ProbeInterrupted

    def communicate(probe):
        nonlocal waiting
        waiting = True
        try:
            if pending is not None:
                raise ProbeInterrupted
            return probe.communicate()
        finally:
            waiting = False

    try:
        with ExitStack() as handlers:
            for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                handlers.callback(signal.signal, signum, signal.signal(signum, interrupt))
            # macOS bounds sockaddr_un.sun_path to 104 bytes.
            with TemporaryDirectory(prefix="regiso-", dir="/tmp") as base:
                with monkeypatch.context() as patch:
                    verify_python_boundary(Path(base).resolve(), patch, communicate)
    except ProbeInterrupted:
        pass
    except BaseException as error:
        if pending is not None:
            # The restored signal handler may terminate before pytest reports the error.
            print(f"{type(error).__name__}: {error}", file=sys.stderr, flush=True)
        raise
    finally:
        if pending is not None:
            signal.raise_signal(pending)
            raise KeyboardInterrupt


def run_probe(wrapped, env, root, communicate):
    # Use the guardian's cleanup defaults only. The probe has no runtime deadline.
    defaults = guardian._parse_args(["--timeout-seconds", str(sys.maxsize), "--", *wrapped])
    owner = os.getpgrp()
    previous = guardian._set_child_subreaper(True)
    try:
        with subprocess.Popen(
            wrapped, env=env, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        ) as probe:
            def reap():
                probe.poll()
                if previous is not None:
                    guardian._reap_exited_group_members(probe, probe.pid)
                return probe.returncode

            try:
                stdout, stderr = communicate(probe)
            finally:
                # A controller can exit before its workers or pool children.
                result = guardian.cleanup_owned_group(
                    guardian.SpawnIdentity(probe.pid, probe.pid, owner, owner),
                    term_grace=defaults.term_grace_seconds,
                    poll_interval=defaults.poll_interval_seconds,
                    reap_direct_child=reap,
                )
                if result.status is not None:
                    raise RuntimeError(f"probe group {probe.pid} cleanup failed: {result.detail}")
            return probe.returncode, stdout, stderr
    finally:
        if previous is False and guardian._set_child_subreaper(False) is None:
            raise RuntimeError("could not restore child subreaper flag")


def verify_python_boundary(tmp_path, monkeypatch, communicate):
    paths = make_paths(tmp_path)
    root = paths["root"]
    secret = tmp_path / "synthetic-secret"
    secret.write_text("outside the regression sandbox")
    (root / ".fixture").mkdir()
    (root / ".fixture" / "escape").symlink_to(secret)
    (root / ".runtime" / "test-rig").mkdir(parents=True)
    (root / "sitecustomize.py").write_text("raise SystemExit('unexpected sitecustomize')\n")
    (root / "test_probe.py").write_text(dedent("""
        from concurrent.futures import ProcessPoolExecutor
        import errno
        import json
        import multiprocessing
        import os
        from pathlib import Path
        import signal
        import socket
        import subprocess
        import sys
        from zoneinfo import ZoneInfo
        import pytest

        root = Path.cwd()
        request = Path(os.environ["VERIFY_REGRESSION_REQUEST"])
        outside = request.parent.parent
        secret = outside / "synthetic-secret"
        assert "BROKER_TOKEN" not in os.environ
        with pytest.raises(PermissionError):
            secret.read_text()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as external:
            with pytest.raises(PermissionError) as denied:
                external.connect(("192.0.2.1", 9))
            assert denied.value.errno in (errno.EACCES, errno.EPERM)

        def test_uri(monkeypatch):
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect("")) as temporary:
                temporary.execute("CREATE TABLE local(value)")
            target = Path.home() / "local #.db"
            forbidden = outside / "foreign #.db"
            for cwd in (root, Path.home()):
                monkeypatch.chdir(cwd)
                with closing(sqlite3.connect(target.as_uri() + "?mode=rwc", uri=True)):
                    pass
                assert target.exists()
                with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)):
                    pass
                with pytest.raises(PermissionError), closing(
                    sqlite3.connect(forbidden.as_uri() + "?mode=rwc", uri=True)
                ):
                    pass
                assert not forbidden.exists()

        def test_descriptors(monkeypatch):
            import shutil
            assert os.open in os.supports_dir_fd
            folder = Path.home() / "removable"
            folder.mkdir()
            (folder / "data").write_bytes(b"ok")
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(folder.anchor, flags)
            try:
                for part in folder.parts[1:]:
                    child = os.open(part, flags, dir_fd=fd)
                    os.close(fd)
                    fd = child
                moved = folder.rename(folder.with_name("moved"))
                with os.fdopen(os.open("data", os.O_RDONLY, dir_fd=fd), "rb") as stream:
                    assert stream.read() == b"ok"
                os.fchmod(fd, 0o700)
                assert moved.stat().st_mode & 0o777 == 0o700
                os.unlink("data", dir_fd=fd)
            finally:
                os.close(fd)
            shutil.rmtree(moved)
            monkeypatch.chdir(Path.home())
            for directory in (root, outside, Path(os.environ["PYTHONPATH"])):
                fd = os.open(directory, flags)
                try:
                    before = directory.stat().st_mode
                    with pytest.raises(PermissionError):
                        os.fchmod(fd, (before & 0o777) ^ 0o010)
                    assert directory.stat().st_mode == before
                    with pytest.raises(PermissionError):
                        os.mkdir("blocked", dir_fd=fd)
                    with pytest.raises(PermissionError), os.fdopen(
                        os.open("blocked-file", os.O_CREAT | os.O_WRONLY, dir_fd=fd), "w"
                    ):
                        pass
                    if directory == outside:
                        with pytest.raises(PermissionError), os.fdopen(
                            os.open(secret.name, os.O_RDONLY, dir_fd=fd)
                        ):
                            pass
                finally:
                    os.close(fd)
            with pytest.raises(PermissionError):
                shutil.rmtree(root / ".fixture")
            assert (root / ".fixture/escape").is_symlink()

        def test_failed_lease_closes_file(monkeypatch):
            import fcntl
            captured = []

            def busy(stream, flags):
                captured.append(stream)
                raise BlockingIOError("already reserved")

            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
                monkeypatch.setattr(fcntl, "flock", busy)
                with pytest.raises(BlockingIOError, match="already reserved"):
                    server.bind(("127.0.0.1", 0))
                assert len(captured) == 1 and captured[0].closed

        def test_localhost():
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as v4:
                v4.bind(("127.0.0.1", 0))
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
                    peer.connect(("localhost", v4.getsockname()[1]))
                    assert peer.sendmsg((b"one",)) == 3
                    assert v4.recv(8) == b"one"
                    assert peer.sendmsg((b"two",), ()) == 3
                    assert v4.recv(8) == b"two"
                    with pytest.raises(PermissionError):
                        peer.sendmsg((b"x",), (), 0, ("127.0.0.1", 5432))
                try:
                    v6 = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
                except OSError as error:
                    assert error.errno in (errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT)
                    return
                with v6:
                    try:
                        v6.bind(("::1", 0))
                    except OSError as error:
                        assert error.errno == errno.EADDRNOTAVAIL
                        return
                    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as peer:
                        peer.connect(("localhost", v6.getsockname()[1]))
                    v6.close()
                    with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as peer:
                        with pytest.raises(PermissionError):
                            peer.connect(("localhost", v4.getsockname()[1]))

        def test_terminal(monkeypatch):
            master, slave = os.openpty()
            try:
                path = os.ttyname(slave)
                reopen = (
                    "import os; assert '_REGRESSION_PTY' not in os.environ; "
                    "os.close(os.open(os.ttyname(0), os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY))"
                )
                subprocess.run([sys.executable, "-c", reopen], stdin=slave, check=True)
                # An unregistered descriptor plus a forged name must not suffice.
                with os.fdopen(os.dup(slave), "rb") as other:
                    child = subprocess.run(
                        [sys.executable, "-c", reopen], stdin=other.fileno(),
                        env={**os.environ, "_REGRESSION_PTY": path}, capture_output=True,
                    )
                assert child.returncode != 0 and b"PermissionError" in child.stderr
                with pytest.raises(PermissionError):
                    os.open(path, os.O_RDONLY | os.O_NOCTTY)
                with open(slave, closefd=False) as stream:
                    monkeypatch.setattr(sys, "stdin", stream)
                    with pytest.raises(PermissionError):
                        os.open(path, os.O_RDWR | os.O_NOCTTY)
                    os.close(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY))
            finally:
                os.close(slave)
                os.close(master)

        def test_isolated_environment():
            script = (
                "import os; assert not {'HOME', 'PYTHONPATH', 'TMPDIR', '_REGRESSION_PTY', "
                "'_REGRESSION_STARTUP_ONLY', 'PYTHONPYCACHEPREFIX', 'PYTHONNOUSERSITE'} & os.environ.keys()"
            )
            for options in (["-B", "-I"], ["-IS"], ["-u", "-I"], ["-S"], ["-E"], ["-P", "-I"]):
                subprocess.run([sys.executable, *options, "-c", script], env={}, check=True)
            for options in (["-W", "ignore"], ["-X", "utf8"], ["-Wignore::ImportWarning"]):
                child = subprocess.run(
                    [sys.executable, *options, "-c", "import sys; open(sys.argv[1])", str(secret), "-I"],
                    env={}, capture_output=True,
                )
                assert child.returncode != 0 and b"PermissionError" in child.stderr

        def test_inheritance(monkeypatch):
            monkeypatch.setenv("PYTHONPATH", str(Path.home()))
            child = subprocess.run(
                [sys.executable, "-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).read_text()", str(secret)],
                text=True, capture_output=True,
            )
            assert child.returncode != 0 and "PermissionError" in child.stderr

        def test_spawn_inheritance(monkeypatch):
            monkeypatch.setenv("PYTHONPATH", str(Path.home()))
            with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
                assert pool.submit(abs, -7).result() == 7
                with pytest.raises(PermissionError):
                    pool.submit(secret.read_text).result()

        def test_stdin_inheritance(monkeypatch):
            monkeypatch.setenv("PYTHONPATH", str(Path.home()))
            script = f"from pathlib import Path; print(7); Path({str(secret)!r}).read_text()"
            child = subprocess.run(sys.executable, input=script, text=True, capture_output=True)
            assert child.stdout.strip() == "7"
            assert child.returncode != 0 and "PermissionError" in child.stderr

        def test_boundary():
            assert ZoneInfo("Asia/Seoul").key == "Asia/Seoul"
            assert subprocess.check_output(["git", "rev-parse", "--show-toplevel"],
                                           text=True).strip() == str(root)
            startup = Path(os.environ["PYTHONPATH"])
            for target in (startup / "sitecustomize.py", secret, root / ".fixture/escape",
                           root / "new-file", root / ".runtime/new-file"):
                with pytest.raises(PermissionError):
                    target.write_text("blocked")
            with pytest.raises(PermissionError):
                (root / ".fixture/escape").read_text()
            with pytest.raises(PermissionError):
                os.link(secret, Path.home() / "hardlink")
            with pytest.raises(PermissionError):
                (root / "test_probe.py").rename(Path.home() / "moved")
            for directory in (Path.home(), Path(os.environ["TMPDIR"]), root / ".runtime/test-rig",
                              Path(sys.pycache_prefix), request.parent):
                (directory / "probe").write_text("allowed")
            # A scrubbed child sees the same allowed keys, and its grandchild
            # still uses this run's cache and scratch.
            clean = {"HOME": str(Path.home()), "PYTHONPATH": str(root)}
            inspect = (
                "import os, sys, tempfile; "
                "assert not {'TMPDIR','PYTHONPYCACHEPREFIX','PYTHONNOUSERSITE'} & os.environ.keys(); "
                "assert sys.flags.no_user_site; "
                "print(sys.pycache_prefix, tempfile.gettempdir())"
            )
            nested = "import subprocess, sys; subprocess.run([sys.executable, '-c', sys.argv[1]], check=True)"
            actual = subprocess.check_output([sys.executable, "-c", nested, inspect], env=clean, text=True)
            assert actual.strip() == f"{sys.pycache_prefix} {Path.home().parent}"
            for env in (None, {}):
                child = subprocess.run(
                    [sys.executable, "-c", "import pathlib,sys; pathlib.Path(sys.argv[1]).read_text()", str(secret)],
                    env=env, text=True, capture_output=True,
                )
                assert child.returncode != 0 and "PermissionError" in child.stderr
            child = subprocess.run(
                [sys.executable, "-c", "import socket; socket.socket(type=socket.SOCK_DGRAM).connect(('192.0.2.1', 9))"],
                text=True, capture_output=True,
            )
            assert child.returncode != 0 and "PermissionError" in child.stderr
            with subprocess.Popen(
                [sys.executable, "-c", "import sys; print('ready', flush=True); sys.stdin.read()"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            ) as job:
                try:
                    assert job.stdout.readline().strip() == "ready"
                    job.terminate()
                    assert job.wait() == -signal.SIGTERM
                finally:
                    job.stdin.close()
            with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
                assert pool.submit(abs, -7).result() == 7
            for family, address in ((socket.AF_INET, ("127.0.0.1", 0)),
                                    (socket.AF_UNIX, str(outside / "scratch/loop.sock"))):
                with socket.socket(family) as server, socket.socket(family) as client:
                    server.bind(address)
                    server.listen()
                    client.connect(server.getsockname())
                    connection, _ = server.accept()
                    with connection:
                        client.sendall(b"local")
                        assert connection.recv(5) == b"local"
            with socket.socket(socket.AF_UNIX) as client, pytest.raises(PermissionError):
                client.connect(str(outside / "outside.sock"))
            for kind, port in json.loads(request.read_text()):
                with socket.socket(socket.AF_INET, kind) as client, pytest.raises(PermissionError):
                    client.connect(("127.0.0.1", port))
    """))
    request = paths["output"] / "request.json"
    monkeypatch.setenv("VERIFY_REGRESSION_REQUEST", str(request))
    monkeypatch.setenv("BROKER_TOKEN", "synthetic")
    wrapped, env = regression_isolation.isolated_command(
        [sys.executable, "-m", "pytest", "-q", "-n", "2", "-p", "no:cacheprovider", "test_probe.py"],
        **paths,
    )
    subprocess.run(["git", "init", "-q", "--template=", str(root)], check=True, env=env)
    with socket.socket() as tcp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        tcp.bind(("127.0.0.1", 0))
        tcp.listen()
        udp.bind(("127.0.0.1", 0))
        request.write_text(json.dumps([
            (socket.SOCK_STREAM, tcp.getsockname()[1]),
            (socket.SOCK_DGRAM, udp.getsockname()[1]),
        ]))
        status, stdout, stderr = run_probe(wrapped, env, root, communicate)
    assert status == 0, stdout + stderr
    assert "10 passed" in stdout
