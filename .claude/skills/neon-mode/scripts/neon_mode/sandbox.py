"""Generate the macOS sandbox profile for a read-only Neon companion."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
DEVICE_WRITES = ("/dev/null", "/dev/zero", "/dev/tty", "/dev/dtracehelper", "/dev/ptmx")
DEVICE_WRITE_REGEX = r"^/dev/ttys[0-9]+$"
TTY_NAME = re.compile(r"^ttys[0-9]+$")
DEFAULT_DB_SOCKET_REGEX = r"\.s\.PGSQL\."


@dataclass(frozen=True)
class Policy:
    deny_read: tuple[str, ...]
    allow_write: tuple[str, ...]
    deny_write: tuple[str, ...] = ()
    block_db: bool = True
    db_ports: tuple[int, ...] = (5432,)
    db_socket_regex: str = DEFAULT_DB_SOCKET_REGEX
    deny_local_ports: tuple[int, ...] = ()  # local services that act outside the sandbox (rule d2)
    # the database the app really connects to (rule d3, always written whatever `block_db` says): its port refused
    # on every host, and its Unix socket file
    deny_any_host_ports: tuple[int, ...] = ()
    deny_sockets: tuple[str, ...] = ()
    # terminals that existed when the profile was built (`existing_ttys`): read and write refused (rule b3)
    deny_devices: tuple[str, ...] = ()


def existing_ttys(dev: str = "/dev") -> tuple[str, ...]:
    """The terminal devices `<dev>/ttysNNN` that exist now (the owner's terminals and any other open pseudo-terminal).
    A session may open only terminals made after its profile was written (rule b3)."""
    try:
        names = os.listdir(dev)
    except OSError:
        return ()
    return tuple(os.path.join(dev, name) for name in sorted(names) if TTY_NAME.match(name))


def _port_line(port: object, host: str = "localhost") -> str:
    """The profile line refusing a port on `host` ("localhost" or "*", every host); anything but an int in 1..65535
    is refused (ValueError), so no text reaches the profile through a port."""
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        raise ValueError(f"not a port: {port!r}")
    return f'(deny network-outbound (remote ip "{host}:{port}"))'


def _sb_string(text: str) -> str:
    """A profile-language string literal; a path with a newline or NUL byte is refused (ValueError)."""
    if "\n" in text or "\0" in text or "\r" in text:
        raise ValueError(f"path not allowed in a sandbox profile: {text!r}")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _sb_regex(pattern: str) -> str:
    """A profile-language regex literal `#"…"`: its backslashes are the regex's own (not doubled); a pattern holding
    `"`, a newline or a NUL byte is refused (ValueError)."""
    if any(c in pattern for c in '"\n\r\0'):
        raise ValueError(f"regex not allowed in a sandbox profile: {pattern!r}")
    return f'#"{pattern}"'


def _forms(path: str) -> list[str]:
    """The path as given (made absolute, `~` expanded) and resolved, when they differ: the profile matches the resolved
    path the kernel sees (/tmp is /private/tmp), so both are written."""
    given = os.path.abspath(os.path.expanduser(path))
    real = os.path.realpath(given)
    return [given] if real == given else [given, real]


def _all_forms(paths: tuple[str, ...]) -> list[str]:
    seen: list[str] = []
    for path in paths:
        for form in _forms(path):
            if form not in seen:
                seen.append(form)
    return seen


def _subpaths(paths: tuple[str, ...]) -> str:
    return " ".join(f"(subpath {_sb_string(p)})" for p in _all_forms(paths))


def _under(path: str, root: str) -> bool:
    root = root.rstrip(os.sep) or os.sep
    return path == root or path.startswith(root + os.sep)


def pinned_folders(allow_write: tuple[str, ...], deny_write: tuple[str, ...]) -> list[str]:
    """Every folder above a `deny_write` path that lies inside an `allow_write` root, the root itself included. Measured
    2026-11-24: a writable folder can be renamed away, the refused file inside it changed under the new name and the
    folder renamed back; a `(deny file-write* (literal <folder>))` refuses the rename (and chmod) of that folder while
    creating, writing and removing inside it still work."""
    roots = [form for path in allow_write for form in _forms(path)]
    out: list[str] = []
    for path in deny_write:
        for form in _forms(path):
            for root in roots:
                if form == root.rstrip(os.sep) or not _under(form, root):
                    continue
                folder = os.path.dirname(form)
                while _under(folder, root):
                    if folder not in out:
                        out.append(folder)
                    if folder == root.rstrip(os.sep) or folder == os.path.dirname(folder):
                        break
                    folder = os.path.dirname(folder)
    return out


def profile_text(policy: Policy) -> str:
    """The sandbox profile for `policy` (module note). Raises ValueError for a path that cannot be written into it or
    an empty allow_write (a session must be able to write its own folder)."""
    if not policy.allow_write:
        raise ValueError("allow_write is empty")
    lines = ["(version 1)", "(allow default)"]
    if policy.deny_read:
        lines.append(f"(deny file-read* {_subpaths(policy.deny_read)})")
        # a Unix socket is reached by connect(), which no file-read rule covers (a socket in the run copy hands out
        # the broker token). `remote` takes ONE filter (measured 2026-11-24: a second one is silently not applied),
        # so one line per path; `subpath` also matches a path that is one file
        for form in _all_forms(policy.deny_read):
            lines.append(f"(deny network-outbound (remote unix-socket (subpath {_sb_string(form)})))")
    devices = " ".join(f"(literal {_sb_string(d)})" for d in DEVICE_WRITES)
    lines += ["(deny file-write*)",
              f"(allow file-write* {_subpaths(policy.allow_write)} {devices} "
              f"(regex {_sb_regex(DEVICE_WRITE_REGEX)}))"]
    if policy.deny_write:
        lines.append(f"(deny file-write* {_subpaths(policy.deny_write)})")
        pinned = pinned_folders(policy.allow_write, policy.deny_write)
        if pinned:
            lines.append("(deny file-write* " + " ".join(f"(literal {_sb_string(p)})" for p in pinned) + ")")
    if policy.deny_devices:  # after the terminal regex allow: a later rule wins
        lines.append("(deny file-read* file-write* "
                     + " ".join(f"(literal {_sb_string(d)})" for d in policy.deny_devices) + ")")
    # an app started through LaunchServices (`open`) or driven by Apple events runs outside this sandbox
    lines += ["(deny lsopen)", "(deny appleevent-send)"]
    lines.append("(deny signal (target others))")
    if policy.block_db:
        lines += [_port_line(port) for port in policy.db_ports]
        lines.append("(deny network-outbound (remote unix-socket (path-regex "
                     f"{_sb_regex(policy.db_socket_regex)})))")
    for port in policy.deny_local_ports:
        line = _port_line(port)
        if line not in lines:
            lines.append(line)
    for port in policy.deny_any_host_ports:
        line = _port_line(port, "*")
        if line not in lines:
            lines.append(line)
    for form in _all_forms(policy.deny_sockets):
        lines.append(f"(deny network-outbound (remote unix-socket (subpath {_sb_string(form)})))")
    return "\n".join(lines) + "\n"


def sandbox_available(sandbox_exec: str = SANDBOX_EXEC) -> bool:
    return os.path.isfile(sandbox_exec) and os.access(sandbox_exec, os.X_OK)
