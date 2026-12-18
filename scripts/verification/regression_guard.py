"""Accidental-access checks for ordinary Python processes in a regression run.

Loaded by the run's sitecustomize. Audit events cover Python file operations
and sockets, not native libraries, shell commands or Python with site disabled.
"""

from __future__ import annotations

import _posixsubprocess
from contextvars import ContextVar
import errno
import fcntl
import ipaddress
import os
import socket
import stat
import subprocess
import sys
import tempfile
from urllib.parse import unquote_to_bytes
import weakref


def _deny(target):
    raise PermissionError(errno.EACCES, "outside offline regression", target)


def _inside(path, roots):
    return any(path == root or path.startswith(root + os.sep) for root in roots)


def _descriptor_path(fd):
    # Resolve at use time because guardian cleanup renames the open directory.
    if hasattr(fcntl, "F_GETPATH"):
        return os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0])
    return os.readlink(f"/proc/self/fd/{fd}")


def _sqlite_path(name):
    name = os.fsdecode(name)
    if not name.startswith("file:"):
        return name
    path = name[5:].partition("?")[0].partition("#")[0]
    if path.startswith("//"):
        authority, _, rest = path[2:].partition("/")
        if authority not in ("", "localhost"):
            _deny(name)
        path = "/" + rest
    decoded = os.fsdecode(unquote_to_bytes(path))
    if "\0" in decoded:
        _deny(name)
    return decoded


def _file_guard(directories, startup):
    root, output, cache, temp = directories
    writable = (output, cache, temp, os.path.join(root, ".runtime", "test-rig"))
    protected = (startup, os.path.join(cache, startup.lstrip(os.sep)))
    readable = directories + tuple(map(os.path.realpath, (
        sys.prefix, sys.base_prefix, "/usr/lib", "/usr/share", "/usr/bin", "/bin",
        "/System/Library", "/var/db/timezone/zoneinfo", "/etc/localtime",
        "/dev/random", "/dev/urandom",
    )))
    write_flags = os.O_CREAT | os.O_TRUNC | os.O_WRONLY | os.O_RDWR | os.O_APPEND

    # CPython's open event omits dir_fd. Keep the actual descriptor for
    # the duration of this call without changing openat/no-follow semantics.
    opening = ContextVar("opening", default=None)
    original_open = os.open

    def guarded_open(path, flags, mode=0o777, *, dir_fd=None):
        token = opening.set(dir_fd)
        try:
            return original_open(path, flags, mode, dir_fd=dir_fd)
        finally:
            opening.reset(token)

    if original_open in os.supports_dir_fd:
        os.supports_dir_fd.add(guarded_open)
        os.open = guarded_open

    # The terminal check reopens its own pseudo-terminal for nonblocking
    # reads. Never grant access to other sessions or to an inherited tty.
    openpty = os.openpty
    terminals = {}
    # A test may pass its private slave to a child and then a grandchild.
    # Only accept the same device on stdin, never an arbitrary inherited tty.
    delegated = os.environ.pop("_REGRESSION_PTY", None)
    if delegated and os.isatty(0) and delegated == os.ttyname(0):
        terminals[0] = os.fstat(0)

    def private_pty():
        master, slave = openpty()
        try:
            terminals[slave] = os.fstat(slave)
        except BaseException:
            os.close(slave)
            os.close(master)
            raise
        return master, slave

    os.openpty = private_pty

    def own_input(path):
        try:
            fd = sys.stdin.fileno()
            return (fd in terminals and os.path.samestat(terminals[fd], os.fstat(fd))
                    and os.isatty(fd) and os.path.realpath(os.ttyname(fd)) == path)
        except (AttributeError, OSError, ValueError):
            return False

    def check(path, writing, *, entry=False, directory=None, traversal=False):
        if path is None:
            return
        if isinstance(path, int):
            if not writing:
                return
            mode = os.fstat(path).st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                return  # pipes, sockets and terminals have no ordinary file path
            path = _descriptor_path(path)
        path = os.fsdecode(path)
        if directory not in (None, -1) and not os.path.isabs(path):
            path = os.path.join(_descriptor_path(directory), path)
        if entry and os.path.basename(path) not in ("", ".", ".."):
            path = os.path.join(os.path.realpath(os.path.dirname(path) or "."), os.path.basename(path))
        else:
            path = os.path.realpath(path)
        if path == os.devnull:
            return
        if writing:
            if _inside(path, protected) or not _inside(path, writable):
                _deny(path)
        elif not _inside(path, readable):
            if path.startswith("/dev/") and own_input(path):
                return
            if traversal and any(os.path.commonpath((path, base)) == path for base in directories):
                return
            _deny(path)

    def audit(event, args):
        if event == "open":
            check(args[0], args[2] & write_flags, directory=opening.get(),
                  traversal=args[2] & os.O_DIRECTORY)
        elif event in ("os.remove", "os.rmdir"):
            check(args[0], True, entry=True, directory=args[1])
        elif event in ("os.chmod", "os.chown", "os.utime", "os.mkdir"):
            check(args[0], True, directory=args[-1])
        elif event == "os.truncate":
            check(args[0], True)
        elif event in ("os.rename", "os.link"):
            check(args[0], True, entry=event == "os.rename", directory=args[2])
            check(args[1], True, entry=True, directory=args[3])
        elif event == "os.symlink":
            check(args[1], True, entry=True, directory=args[2])
        elif event == "sqlite3.connect" and args[0] not in (":memory:", "", b""):
            path = _sqlite_path(args[0])
            if path != ":memory:":
                check(path, True)

    return audit, terminals


def _loopback(host, family=socket.AF_INET):
    if isinstance(host, bytes):
        host = host.decode("ascii")
    if host == "localhost":
        return "::1" if family == socket.AF_INET6 else "127.0.0.1"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        _deny(host)
    if not address.is_loopback:
        _deny(host)
    return str(address)


def _socket_guard(temp, startup):
    # Associate each successfully bound endpoint with a lock. Sibling Python
    # workers can see it, and a crash releases it without a host socket scan.
    leases = weakref.WeakKeyDictionary()
    bind = socket.socket.bind
    close = socket.socket._real_close

    def marker(sock, host, port):
        return os.path.join(temp, f"{os.path.basename(startup)}-{sock.type}-{host}-{port}")

    def endpoint(sock, address):
        # Use the same numeric address for the audit and the kernel.
        return (_loopback(address[0], sock.family), *address[1:])

    def register(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            address = endpoint(sock, address)
        bind(sock, address)
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            host, port = sock.getsockname()[:2]
            lease = open(marker(sock, host, port), "a")
            try:
                fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BaseException:
                lease.close()
                raise
            leases[sock] = lease

    def release(sock):
        lease = leases.pop(sock, None)
        if lease is not None:
            lease.close()
        close(sock)

    def audit(event, args):
        if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
                     "socket.getnameinfo"):
            host = args[0][0] if event == "socket.getnameinfo" else args[0]
            if host is not None:
                _loopback(host)
        elif event in ("socket.bind", "socket.connect", "socket.sendto", "socket.sendmsg"):
            sock, address = args
            if address is None:
                return  # sendmsg on a connected socket
            if sock.family == socket.AF_UNIX:
                if not _inside(os.path.realpath(os.fsdecode(address)), (temp,)):
                    _deny(address)
                return
            if sock.family not in (socket.AF_INET, socket.AF_INET6):
                _deny(address)
            host, port = _loopback(address[0], sock.family), address[1]
            if port == 5432:
                _deny(address)
            if event != "socket.bind":
                try:
                    with open(marker(sock, host, port)) as lease:
                        try:
                            fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
                        except BlockingIOError:
                            return
                except FileNotFoundError:
                    pass
                _deny(address)

    # Validate hostnames before socket methods perform implicit DNS lookup.
    def before_resolution(method):
        def checked(sock, *args):
            # On a connected socket, sendmsg may receive only tuples of
            # buffers and control data. Its optional address is argument four.
            has_address = method.__name__ != "sendmsg" or len(args) == 4
            if has_address and sock.family in (socket.AF_INET, socket.AF_INET6) and args and isinstance(args[-1], tuple):
                args = (*args[:-1], endpoint(sock, args[-1]))
            return method(sock, *args)
        return checked

    for name in ("connect", "connect_ex", "sendto", "sendmsg"):
        setattr(socket.socket, name, before_resolution(getattr(socket.socket, name)))
    socket.socket.bind = register
    socket.socket._real_close = release
    return audit


def _uses_startup_path(args):
    """Only inject startup state if CPython will import our sitecustomize."""
    if not isinstance(args, (list, tuple)):
        return True
    options = iter(args[1:])
    for raw in options:
        arg = os.fsdecode(raw)
        if arg in ("-", "--") or not arg.startswith("-"):
            break
        if arg == "--check-hash-based-pycs":
            next(options, None)
            continue
        for i, flag in enumerate(arg[1:], start=1):
            if flag in "cm":
                return True
            if flag in "IES":
                return False
            if flag in "WX":
                if i == len(arg) - 1:
                    next(options, None)
                break
    return True


def _inherit_startup(startup, terminals, directories):
    original = subprocess.Popen.__init__
    fork_exec = _posixsubprocess.fork_exec

    defaults = {"HOME": os.path.join(directories[-1], "home"),
                "PYTHONPYCACHEPREFIX": directories[2], "PYTHONNOUSERSITE": "1"}

    def python_command(path):
        return os.path.basename(os.fsdecode(path)).startswith("python")

    def child_environment(env, stdin=None):
        env = dict(os.environ if env is None else env)
        search = env.get("PYTHONPATH", "").split(os.pathsep)
        env["PYTHONPATH"] = os.pathsep.join([startup, *(p for p in search if p and p != startup)])
        fd = 0 if stdin is None else stdin
        env.pop("_REGRESSION_PTY", None)
        if isinstance(fd, int) and fd in terminals and os.isatty(fd) and os.path.samestat(terminals[fd], os.fstat(fd)):
            env["_REGRESSION_PTY"] = os.ttyname(fd)
        # Python consumes these before sitecustomize. Remove only our additions
        # once startup is complete so the caller's allowlist remains observable.
        additions = []
        env.pop("_REGRESSION_STARTUP_ONLY", None)
        for key, value in defaults.items():
            if key not in env:
                if key != "HOME":
                    additions.append(key)
                env[key] = value
        if additions:
            env["_REGRESSION_STARTUP_ONLY"] = ",".join(additions)
        return env

    def launch(self, args, *positional, **kwargs):
        command = args[0] if isinstance(args, (list, tuple)) and args else args
        executable = positional[1] if len(positional) > 1 else kwargs.get("executable")
        command = executable or command
        if isinstance(command, (str, bytes, os.PathLike)) and python_command(command) and _uses_startup_path(args):
            stdin = positional[2] if len(positional) > 2 else kwargs.get("stdin")
            if len(positional) > 9:
                positional = (*positional[:9], child_environment(positional[9], stdin), *positional[10:])
            else:
                kwargs["env"] = child_environment(kwargs.get("env"), stdin)
        original(self, args, *positional, **kwargs)

    # multiprocessing.util.spawnv_passfds calls CPython directly with env=None.
    # Supply an exec environment without changing other threads' os.environ.
    def spawn(args, executables, close_fds, pass_fds, cwd, env, *rest):
        if env is None and executables and python_command(executables[0]) and _uses_startup_path(args):
            env = [os.fsencode(key + "=" + value) for key, value in child_environment(None).items()]
        return fork_exec(args, executables, close_fds, pass_fds, cwd, env, *rest)

    subprocess.Popen.__init__ = launch
    _posixsubprocess.fork_exec = spawn


def install(directories, startup):
    global scratch_root
    scratch_root = directories[-1]
    for key in os.environ.pop("_REGRESSION_STARTUP_ONLY", "").split(","):
        if key in ("PYTHONPYCACHEPREFIX", "PYTHONNOUSERSITE"):
            os.environ.pop(key, None)
    if "TMPDIR" not in os.environ:
        tempfile.tempdir = scratch_root
    file_audit, terminals = _file_guard(directories, startup)
    sys.addaudithook(file_audit)
    sys.addaudithook(_socket_guard(directories[-1], startup))
    _inherit_startup(startup, terminals, directories)
