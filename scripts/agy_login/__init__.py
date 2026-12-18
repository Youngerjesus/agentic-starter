"""Start ``agy`` from an isolated HOME while protecting the shared login.

This module uses only the Python standard library.

What went wrong (``agy`` 1.x, read from its binary): agy keeps its OAuth login in the macOS keychain and refreshes the
access token in its last five minutes. When saving the new token to the keychain fails or takes over 5 s, agy writes
it to a token file in HOME and then deletes the keychain entry as stale (``removeKeyringQuietly``); when that file
write fails it returns before the delete (``fallbackSaveTokenToFile``). ``agy -p`` writes
``$HOME/.gemini/antigravity-cli/antigravity-oauth-token``; agy's login command writes
``$HOME/.gemini/jetski-standalone-oauth-token``. The unified login in agy 1.5.30 can use the same paths with
a ``-unified`` suffix (``TOKEN_FILES``). A successful file fallback can strand the refreshed login in a throwaway
HOME that will be removed.

* Keychain guard (``block_token_files``): every throwaway HOME gets the known token paths as non-empty folders, so
  saving to them fails before agy can delete the keychain entry. Callers can add write-denial rules for
  these paths to their sandbox profile (``token_write_rules``). agy can still write its keychain-unavailable marker
  (``.gemini/antigravity-cli/cache/antigravity-keyring-unavailable``) and its log, settings and cache.
* No interactive login (``closed_stdin``, ``run``): agy opens a browser login only when it thinks it has a terminal; it
  tests stdin for a character device, and ``/dev/null`` is one. A program starts agy with stdin a pipe whose write end
  is already closed (agy reads end of file at once) and in a session of its own (no controlling terminal), so a lost
  login ends the call at once with agy's "no controlling terminal; cannot complete interactive login".
* Auth failure (``is_auth_failure``): agy's own fixed words when its login is gone, read once from the whole stderr at
  the point that started agy. Use one of the fixed ``AUTH_LINES`` (``auth_line``) to record an auth failure.
* Credentials (``mask_secrets``): callers mask credential-like values in stderr before passing diagnostics to
  records, results or logs.
* Evidence (``keep_login_evidence``): an attempt that ended in an auth failure keeps, before its HOME is removed, the
  login events of agy's own log there, rebuilt from a fixed list (``evidence_lines``): never a line of the log itself.
* Probe (``PROBE_PROMPT``, run by each caller through its own normal call path) and wait (``LoginWait``): after an
  auth failure no further agy call starts until one minimal agy call shows the login works again, tried at most once
  per configured interval. What a probe is said to have ended with is its exit code and one of ``PROBE_REASONS``.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import subprocess
import time
import uuid
from collections.abc import Iterator, Sequence
from math import isfinite
from pathlib import Path
from typing import Any, Callable

DEFAULT_PRINT_TIMEOUT_SECONDS = 1800
_PRINT_TIMEOUT = "--print-timeout"


def _print_timeout_flags(args: Sequence[str]) -> list[int]:
    return [index for index, arg in enumerate(args)
            if arg == _PRINT_TIMEOUT or arg.startswith(_PRINT_TIMEOUT + "=")]


def with_default_print_timeout(args: Sequence[str]) -> list[str]:
    """Add the shared default only when there is no explicit agy print timeout."""
    return list(args) if _print_timeout_flags(args) else [*args, f"{_PRINT_TIMEOUT}={DEFAULT_PRINT_TIMEOUT_SECONDS}s"]


def print_timeout_seconds(args: Sequence[str]) -> float | None:
    """Budget against the shared default or a single explicit agy cap expressed in seconds."""
    if not all(isinstance(arg, str) for arg in args):
        return None
    flags = _print_timeout_flags(args)
    if not flags:
        return DEFAULT_PRINT_TIMEOUT_SECONDS
    if len(flags) != 1:
        return None
    index = flags[0]
    _, separator, value = args[index].partition("=")
    if not separator and index + 1 < len(args):
        value = args[index + 1]
    if re.fullmatch(r"[0-9]+(?:[.][0-9]+)?s", value) is None:
        return None
    seconds = float(value[:-1])
    return seconds if isfinite(seconds) and seconds > 0 else None


# agy's token fallback files in HOME for normal calls and sign-in, including their unified-login variants.
TOKEN_FILES = (
    Path(".gemini", "antigravity-cli", "antigravity-oauth-token"),
    Path(".gemini", "jetski-standalone-oauth-token"),
    Path(".gemini", "antigravity-cli", "antigravity-oauth-token-unified"),
    Path(".gemini", "jetski-standalone-oauth-token-unified"),
)
# inside each blocking folder: keeps it non-empty, so a plain remove of the path fails as well
BLOCK_KEEPER = "blocked-by-agy-login-guard"
# the sign-in link of every throwaway HOME: agy's login is in the macOS keychain, found through it
LOGIN_LINKS = ("Library/Keychains",)
# empty files in the real home that tell agy which keychain login to read (``copy_login_markers``)
LOGIN_MARKERS = (Path(".gemini", "antigravity-unified-session"),)

# agy's own fixed words when its login is gone:
#  * "error: authentication failed or timed out": the last line agy prints when its login flow ends without a login;
#  * "... no controlling terminal; cannot complete interactive login" (agy's print mode with no terminal; the line
#    starts with agy's own prefix, so only its fixed tail is matched);
#  * "Error: authentication required. Run '<command>' to log in[, then retry.]" (agy 1.5.21 with no login and no
#    terminal; any command in the quotes).
# Nothing else counts: an OAuth address in a network error ("... accounts.google.com/o/oauth2 ...: i/o timeout"), a
# proxy's "407 Proxy Authentication Required" or a tool's "authentication required for <site>" is not agy's lost login.
_AUTH = re.compile(
    r"^error: authentication failed or timed out\s*$"
    r"|no controlling terminal; cannot complete interactive login\s*$"
    r"|^Error: authentication required\. Run (['\"`])[^'\"`\n]+\1 to log in(?:, then retry\.)?\s*$",
    re.MULTILINE,
)
# the line said about a lost login in a record (``auth_line``): agy's own fixed words of each ``_AUTH`` line, nothing
# copied from the stderr (the third line's command is not kept)
AUTH_LINES = ("error: authentication failed or timed out",
              "no controlling terminal; cannot complete interactive login",
              "Error: authentication required")

# Credentials in agy's stderr (``mask_secrets``): each pattern's match, or its value part, becomes ``MASKED``.
# Ordinary words, paths and error codes stay. A header or assignment keeps its name.
MASKED = "[masked]"
_TOKEN_CHARS = r"[A-Za-z0-9\-._~+/]"
_SECRETS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization: <scheme and credentials, to the end of the line or the closing quote>
    (re.compile(r"""(?i)(\bauthorization["']?\s*[:=]\s*["']?)[^"'\r\n]+"""), r"\1" + MASKED),
    (re.compile(rf"(?i)\b(bearer)\s+{_TOKEN_CHARS}{{8,}}=*"), r"\1 " + MASKED),
    # access_token=..., "refresh_token": "...", client_secret: ..., api_key=..., password=...: a name that starts the
    # text or follows a blank, quote, brace, comma, "&", "?", ";" or bracket (not ".../token": in an address)
    (re.compile(r"""(?i)(?<![^\s"'{,&?;(\[])(["']?[A-Za-z_\-]*(?:token|secret|password|passwd|api[_-]?key)["']?"""
                r"""\s*[:=]\s*)"""
                rf"""(?:{re.escape(MASKED)}|"[^"\r\n]*"|'[^'\r\n]*'|[^\s"',;&)}}\]]+)"""), r"\1" + MASKED),
    (re.compile(rf"\bya29\.{_TOKEN_CHARS}+"), MASKED),  # a Google OAuth access token
    (re.compile(rf"(?<![A-Za-z0-9/:])1//{_TOKEN_CHARS}+"), MASKED),  # a Google OAuth refresh token
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{8,}"), MASKED),  # a Google API key
    (re.compile(r"\bGOCSPX-[0-9A-Za-z\-_]+"), MASKED),  # a Google OAuth client secret
    # a JWT (its header is base64url of '{"'), or any three long base64url parts joined by dots
    (re.compile(r"\beyJ[A-Za-z0-9_\-]*\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]*"), MASKED),
    (re.compile(r"(?<![A-Za-z0-9_\-.])[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}\.[A-Za-z0-9_\-]{16,}"
                r"(?![A-Za-z0-9_\-.])"), MASKED),
)

# agy's log folder inside a HOME
LOG_FOLDER = Path(".gemini", "antigravity-cli", "log")
EVIDENCE_FOLDER = "agy-login-evidence"
_LOG_FILE = re.compile(r"cli-\d{8}_\d{6}\.log")  # agy's own log file names; any other name is shown as "log"
# a glog line: level letter, month and day, time, thread, source] message
_GLOG = re.compile(r"^([IWEF])(\d{4}) (\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?) +\d+ [\w.\-]+:\d+\] (.*)$")
_LEVELS = {"I": "info", "W": "warning", "E": "error", "F": "fatal"}
# a moment as agy writes it: "2026-12-02 00:11:13.139961 +0900 KST"
_MOMENT = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d{1,9})? [+-]\d{4}(?: [A-Z]{2,5})?"
# a stored token file agy could not read: only these reasons are shown (the path and anything else never are)
SAFE_LOAD_REASONS = ("is a directory", "no such file or directory", "permission denied", "not a directory")


def _loaded(match: re.Match[str]) -> str:
    event = "loaded unified token" if match.group("unified") else "loaded token"
    return f"{event}, expiry={match.group('expiry')} expired={match.group('expired')}"


def _refreshed(match: re.Match[str]) -> str:
    return f"token refreshed, new expiry={match.group(1)}"


def _load_failed(match: re.Match[str]) -> str:
    tail = match.group(1).lower()
    reason = next((safe for safe in SAFE_LOAD_REASONS if safe in tail), None)
    return "failed to load stored token" + (f": {reason}" if reason else "")


# (what agy's message holds, the event phrase kept for it): the first that matches is kept, nothing of the message is
# copied except the checked expiry moment and expired flag. The scope set is never kept.
_EVENTS: tuple[tuple[re.Pattern[str], Any], ...] = (
    (re.compile(r"keyringAuth: loaded (?:token|(?P<unified>unified) token \(scopeSet=[a-zA-Z0-9_-]+\)), "
                rf"expiry=(?P<expiry>{_MOMENT}) expired=(?P<expired>true|false)$"), _loaded),
    (re.compile(rf"\btoken refreshed, new expiry=({_MOMENT})(?: m=[+\-][\d.]+)?$"), _refreshed),
    (re.compile(r"(?i)failed to load stored token(.*)$"), _load_failed),
    (re.compile(r"(?i)keyring\b.*savetoken.*timed out|savetoken.*timed out"), "keyring save timed out"),
    (re.compile(r"(?i)savetoken.*(?:falling back|fallback)"), "keyring save failed, falling back to file"),
    (re.compile(r"(?i)(?:keyring|token).*\bfall(?:ing)? ?back|fallback.*(?:keyring|token)"), "token fallback"),
    (re.compile(r"(?i)(?:keyring|token).*\bstale\b|\bstale\b.*(?:keyring|token)"), "stale keyring token"),
    (re.compile(r"Print mode: silent auth succeeded$"), "silent auth succeeded"),
    (re.compile(r"Print mode: silent auth failed$"), "silent auth failed"),
    (re.compile(r"Print mode: not authenticated, trying silent auth$"), "not authenticated, trying silent auth"),
    (re.compile(r"ChainedAuth: authenticated via keyring\b"), "authenticated via keyring"),
)


# ---- keychain guard ---------------------------------------------------------------------------------------------------

def block_token_files(home: Path, real_home: str | None = None) -> tuple[Path, ...]:
    """Make each of ``TOKEN_FILES`` in ``home`` a non-empty folder (module note); the folders above are made as plain
    folders (agy writes the rest of them). Raises OSError, also when a token path is already there as anything else (a
    throwaway HOME is new; a token file there is never kept). Every throwaway HOME passes through here, so the login
    markers of the real home are copied here too (``copy_login_markers``)."""
    made = []
    for rel in TOKEN_FILES:
        path = Path(home, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.mkdir()
        (path / BLOCK_KEEPER).mkdir()
        made.append(path)
    copy_login_markers(home, real_home)
    return tuple(made)


def copy_login_markers(home: Path, real_home: str | None = None) -> None:
    """Give ``home`` an empty file for each of ``LOGIN_MARKERS`` the real home has. agy 1.5.30 reads the keychain's unified token only when this empty marker is in HOME; without it agy takes the old
    path, reads the token file (blocked here) and reports no login although the keychain holds one. The marker holds no
    secret. Raises OSError."""
    real = real_home if real_home is not None else os.path.expanduser("~")
    for rel in LOGIN_MARKERS:
        if os.path.isfile(os.path.join(real, str(rel))):
            path = Path(home, rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()


def token_blocked(home: Path) -> bool:
    """Whether ``home`` holds every blocking folder (and so no token file)."""
    return all(Path(home, rel).is_dir() and not Path(home, rel).is_symlink() and Path(home, rel, BLOCK_KEEPER).is_dir()
               for rel in TOKEN_FILES)


def make_login_home(home: Path, real_home: str | None = None) -> Path:
    """``home`` with the sign-in link(s) to the real home and the blocking folder; nothing else of the real home.
    Raises OSError."""
    real = real_home if real_home is not None else os.path.expanduser("~")
    for rel in LOGIN_LINKS:
        link = Path(home, rel)
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(os.path.join(real, rel))
    Path(home).mkdir(exist_ok=True)
    block_token_files(home, real)
    return Path(home)


def _sbpl(path: str) -> str:
    return path.replace("\\", "\\\\").replace('"', '\\"')


def token_write_rules(home: Path) -> str:
    """The sandbox rules, one line each, that deny writing (creating, renaming, removing) each token path of ``home``
    and anything in it, as the sandbox matches paths (resolved)."""
    real = os.path.realpath(home)
    # a subpath holds the path itself
    return "\n".join(f'(deny file-write* (subpath "{_sbpl(os.path.join(real, str(rel)))}"))' for rel in TOKEN_FILES)


# ---- launching agy ----------------------------------------------------------------------------------------------------

# what every program start of agy passes besides stdin (module note): a session of its own
SESSION = {"start_new_session": True}
# after a time limit cut a start: at most this long collecting the output already printed (``collect_after_kill``)
DRAIN_SECONDS = 2.0


@contextlib.contextmanager
def closed_stdin() -> Iterator[int]:
    """A file descriptor for the child's stdin: the read end of a pipe whose write end is already closed, so the child
    reads end of file and its stdin is not a character device. Closed here when the block ends (the child keeps its
    own copy)."""
    read, write = os.pipe()
    os.close(write)
    try:
        yield read
    finally:
        os.close(read)


def run(argv: Sequence[str], *, timeout: float | None, drain_seconds: float = DRAIN_SECONDS,
        started: Callable[[subprocess.Popen], None] | None = None,
        start: Callable[..., subprocess.Popen] | None = None, **popen: Any) -> subprocess.CompletedProcess:
    """``subprocess.run`` for an agy start that waits for its end (``--version``, ``agents``): stdin from
    ``closed_stdin``, a session of its own, output captured (``capture_output`` is accepted and always true). When the
    time limit passes the child's whole process group is killed (not the child alone, as ``subprocess.run`` would) and
    the output is collected for at most ``drain_seconds`` (``collect_after_kill``: a process outside the group holding
    the pipes cannot keep the caller), then ``subprocess.TimeoutExpired`` is raised as ``subprocess.run`` would.
    ``started``, when given, is handed the child as soon as it exists (a caller that may have to kill it from another
    thread, ``kill_group``). ``start``, when given, starts the child from ``(argv, **popen)`` in a session of its own
    instead of ``subprocess.Popen``. The supplied launcher is responsible for creating the new session."""
    for key in ("stdin", "input", "start_new_session", "stdout", "stderr"):
        if key in popen:
            raise TypeError(f"agy_login.run sets {key} itself")
    popen.pop("capture_output", None)
    popen.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with closed_stdin() as stdin:
        if start is None:
            child = subprocess.Popen(list(argv), stdin=stdin, **SESSION, **popen)
        else:
            child = start(list(argv), stdin=stdin, **popen)
    try:
        if started is not None:
            started(child)
        stdout, stderr = child.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_group(child)
        stdout, stderr = collect_after_kill(child, drain_seconds)
        raise subprocess.TimeoutExpired(child.args, timeout, output=stdout, stderr=stderr) from None
    except BaseException:
        kill_group(child)
        collect_after_kill(child, drain_seconds)
        raise
    return subprocess.CompletedProcess(child.args, child.returncode, stdout, stderr)


def kill_group(child: subprocess.Popen) -> None:
    """SIGKILL to the process group a ``SESSION`` start gave ``child`` (its pid is the group's), then to the child."""
    with contextlib.suppress(OSError):
        os.killpg(child.pid, signal.SIGKILL)
    with contextlib.suppress(OSError):
        child.kill()


def collect_after_kill(child: subprocess.Popen, seconds: float) -> tuple[Any, Any]:
    """The output ``child`` printed before it was killed, read for at most ``seconds``; then its pipes are closed
    (a process that left the group still holds their other end) and the child is waited for at most ``seconds`` more.
    Never raises ``TimeoutExpired``; what did not arrive in time is lost."""
    try:
        return child.communicate(timeout=seconds)
    except subprocess.TimeoutExpired as expired:
        out, err = expired.stdout, expired.stderr
    except (OSError, ValueError):
        out = err = None
    for pipe in (child.stdout, child.stderr):
        if pipe is not None:
            with contextlib.suppress(OSError):
                pipe.close()
    with contextlib.suppress(subprocess.TimeoutExpired):
        child.wait(timeout=seconds)
    return out, err


# ---- auth failure and evidence ------------------------------------------------------------------------------------------

def is_auth_failure(text: str | None) -> bool:
    """Whether agy's stderr holds one of agy's own lines for a lost login (``_AUTH``, module note)."""
    return bool(text) and _AUTH.search(text) is not None


def auth_line(text: str | None) -> str | None:
    """The one of ``AUTH_LINES`` for the first of agy's lost-login lines in ``text`` (``_AUTH``), None when there is
    none. What a record says about a lost login: this fixed line, never agy's own text."""
    found = _AUTH.search(text) if text else None
    if found is None:
        return None
    line = found.group(0)
    if line.startswith("error: authentication failed"):
        return AUTH_LINES[0]
    return AUTH_LINES[1] if "no controlling terminal" in line else AUTH_LINES[2]


# ---- usage limit ---------------------------------------------------------------------------------------------------------
# agy's own words for its account's usage limit.
USAGE_LIMIT = re.compile(r"RESOURCE_EXHAUSTED|\(code 429\)|\"error_code\":\s*429|quota reached", re.IGNORECASE)


def is_usage_limit(text: str | None) -> bool:
    """Whether ``text`` (agy's error text as a record keeps it) names agy's usage limit (``USAGE_LIMIT``)."""
    return bool(text) and USAGE_LIMIT.search(text) is not None


def mask_secrets(text: str) -> str:
    """``text`` (agy's stderr, or a detail built from it) with every credential-like value replaced by ``MASKED``
    (``_SECRETS``: a Bearer token, an Authorization header, a token/secret/key/password assignment, a Google OAuth
    access or refresh token, API key or client secret, a JWT). Everything else is kept as it was. Masking a masked text
    changes nothing."""
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


def evidence_lines(text: str, source: str = "log") -> list[str]:
    """The login events of agy's log ``text``, one line each: ``<source>: <level> <MMDD> <time> <event phrase>``. Only a
    glog line whose message holds one of ``_EVENTS`` gives a line, and that line is built from the fixed phrase (with,
    for a loaded or refreshed token, its expiry moment and expired flag, each checked whole): nothing else of agy's
    line, so no token, address, path or e-mail can be in it."""
    kept = []
    for raw in text.splitlines():
        line = _GLOG.match(raw)
        if line is None:
            continue
        level, day, clock, message = line.groups()
        for pattern, phrase in _EVENTS:
            found = pattern.search(message)
            if found is not None:
                event = phrase if isinstance(phrase, str) else phrase(found)
                kept.append(f"{source}: {_LEVELS[level]} {day} {clock} {event}")
                break
    return kept


def login_lines(home: Path) -> list[str]:
    """``evidence_lines`` of agy's logs in ``home``, oldest file first. Never raises."""
    folder = Path(home, LOG_FOLDER)
    try:
        files = sorted(p for p in folder.iterdir() if p.suffix == ".log" and p.is_file() and not p.is_symlink())
    except OSError:
        return []
    kept: list[str] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        kept += evidence_lines(text, path.name if _LOG_FILE.fullmatch(path.name) else "log")
    return kept


def keep_login_evidence(home: Path, folder: Path, *, label: str = "") -> Path | None:
    """Write ``login_lines(home)`` into a new file under ``folder`` (made when missing) and return it; None when there
    is nothing to keep or the file cannot be written (evidence never changes a call's outcome). ``label`` goes into
    the file's first line (e.g. the attempt)."""
    lines = login_lines(home)
    if not lines:
        return None
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
        name = f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}-{os.getpid()}-{uuid.uuid4().hex[:8]}.log"
        path = Path(folder, name)
        header = f"# agy login events kept after an auth failure {label}".rstrip()
        path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-8")
    except OSError:
        return None
    return path


# ---- the probe and the wait ---------------------------------------------------------------------------------------------

PROBE_PROMPT = "Reply with the single word ok."
# how a probe ended, the only words said about it (with its exit code) in a log line or a record
PROBE_OK, PROBE_LOGIN_LOST, PROBE_TIMEOUT = "ok", "login_lost", "timeout"
PROBE_NOT_STARTED, PROBE_STOPPED, PROBE_FAILED = "not_started", "stopped", "other_failure"
PROBE_REASONS = (PROBE_OK, PROBE_LOGIN_LOST, PROBE_TIMEOUT, PROBE_NOT_STARTED, PROBE_STOPPED, PROBE_FAILED)
# Allow this much extra time when waiting for a separate probe process, covering its startup and bounded output
# reads (``DRAIN_SECONDS``) after agy hits the probe timeout.
PROBE_PROCESS_MARGIN_SECONDS = 30.0


class LoginWait:
    """The wait after an auth failure (module note), with no clock and no thread of its own: the owner asks it.

    ``failed(at)`` starts it (True only for the failure that started it); ``probe_due(at)`` says whether a probe may
    run now (not before ``interval_seconds`` after the start or the last probe, and not while one runs); the owner runs
    the probe between ``probe_started(at)`` and ``probe_ended(passed)``; a passed probe ends the wait. Not thread
    safe: the owner holds its own lock around these calls."""

    def __init__(self, interval_seconds: float) -> None:
        if not interval_seconds > 0:
            raise ValueError("the probe interval must be positive")
        self.interval = float(interval_seconds)
        self.since: Any = None  # the failure that started the wait (the owner's time value); None: no wait
        self.last_probe: Any = None
        self.probing = False
        self.probes = 0

    @property
    def active(self) -> bool:
        return self.since is not None

    def failed(self, at: Any) -> bool:
        if self.since is not None:
            return False
        self.since, self.last_probe, self.probes = at, at, 0
        return True

    def resume(self, since: Any) -> None:
        """A wait an earlier run left open (restart): held again; the first probe is due at once (the owner may have
        logged in meanwhile)."""
        self.since, self.last_probe, self.probes = since, None, 0

    def probe_due(self, at: Any) -> bool:
        if self.since is None or self.probing:
            return False
        return self.last_probe is None or _seconds(at - self.last_probe) >= self.interval

    def probe_started(self, at: Any) -> None:
        self.probing, self.last_probe = True, at
        self.probes += 1

    def probe_ended(self, passed: bool) -> Any:
        """Ends the probe; when it passed, ends the wait and returns the moment it began (else None)."""
        self.probing = False
        if not passed or self.since is None:
            return None
        since, self.since = self.since, None
        return since


def _seconds(delta: Any) -> float:
    return delta.total_seconds() if hasattr(delta, "total_seconds") else float(delta)
