"""Offline checks of the reusable agy login guard."""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import Future
from pathlib import Path

import pytest

from scripts import agy_login


OLD_AUTH = ("https://accounts.google.com/o/oauth2/auth?client_id=x\n"
            "Waiting for authentication (timeout 60s)...\nerror: authentication failed or timed out\n")
NEW_AUTH = "error: no controlling terminal; cannot complete interactive login\n"
# agy -p with no login and no terminal (agy 1.5.21), with and without its tail, and with another command in the quotes
REQUIRED_AUTH = "Error: authentication required. Run 'agy login' to log in, then retry.\n"
REQUIRED_AUTH_SHORT = "Error: authentication required. Run 'agy auth login --web' to log in\n"
# An OAuth address in a diagnostic can also accompany a network failure.
OAUTH_URL_ONLY = "Open https://accounts.google.com/o/oauth2/v2/auth?client_id=x to sign in\n"
NETWORK_TIMEOUT = ('Error: Post "https://oauth2.googleapis.com/token": dial tcp 192.0.2.1:443: '
                   "i/o timeout\nsee https://accounts.google.com/o/oauth2/auth?client_id=x for your login\n")
TOKEN = "ya29.a0AfB_byC" + "Q" * 40  # what an access token looks like (not a real one)
REFRESH = "1//0gAbCdEf" + "Z" * 40
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl"
EMAIL = "owner@example.com"
LOG_NAME = "cli-20261202_000613.log"  # agy's own log file name
# agy's log as it writes it (glog), with every kind of secret in its lines (none of them real)
LOG_TEXT = (
    "I1202 00:06:13.100000 1 main.go:10] starting agy\n"
    "I1202 00:06:13.139961 1 keyring.go:88] keyringAuth: loaded token, expiry=2026-12-02 00:11:13.139961 +0900 KST "
    "expired=false\n"
    f"I1202 00:06:13.140000 1 keyring.go:89] keyringAuth: loaded token, expiry={TOKEN} expired=false\n"
    "I1214 08:48:04.776446 390 keyring.go:51] keyringAuth: loaded unified token (scopeSet=consumer), "
    "expiry=2026-12-14 09:43:15.660298 +0900 KST expired=false\n"
    f"W1202 00:06:18.200000 1 keyring.go:120] saveToken: keyring save timed out after 5s; falling back token={TOKEN}\n"
    "I1202 00:06:18.300000 1 auth.go:40] token refreshed, new expiry=2026-12-02 01:06:18.3 +0900 KST m=+5.2\n"
    f"W1202 00:06:18.400000 1 keyring.go:130] removing stale keyring entry for {EMAIL}\n"
    f"I1202 00:06:18.450000 1 auth.go:44] ChainedAuth: authenticated via keyring as {EMAIL}\n"
    f"W1202 00:06:18.460000 1 store.go:12] failed to load stored token: open /Users/x/{EMAIL}/t: is a directory\n"
    "E1202 00:06:18.500000 1 printmode.go:412] Print mode: silent auth failed\n"
    f"E1202 00:06:18.510000 1 printmode.go:413] Print mode: silent auth failed: refresh_token: {REFRESH}\n"
    "I1202 00:06:18.600000 1 auth.go:50] Authorization: Bearer abc.def-ghi\n"
    f"I1202 00:06:18.700000 1 auth.go:51] id_token={JWT}\n"
    f"unrelated: token fallback {TOKEN}\n")
EVIDENCE = [f"{LOG_NAME}: {line}" for line in (
    "info 1202 00:06:13.139961 loaded token, expiry=2026-12-02 00:11:13.139961 +0900 KST expired=false",
    "info 1214 08:48:04.776446 loaded unified token, expiry=2026-12-14 09:43:15.660298 +0900 KST expired=false",
    "warning 1202 00:06:18.200000 keyring save timed out",
    "info 1202 00:06:18.300000 token refreshed, new expiry=2026-12-02 01:06:18.3 +0900 KST",
    "warning 1202 00:06:18.400000 stale keyring token",
    "info 1202 00:06:18.450000 authenticated via keyring",
    "warning 1202 00:06:18.460000 failed to load stored token: is a directory",
    "error 1202 00:06:18.500000 silent auth failed",
)]
SECRETS = (TOKEN, "ya29.", REFRESH, "1//", JWT, "eyJ", EMAIL, "@", "Bearer", "/Users/")

FAKE = """#!{python}
import json, os, pathlib, stat, sys, time
home = pathlib.Path(os.environ["HOME"])
mode = os.fstat(0).st_mode
tokens = [home / rel for rel in (
    ".gemini/antigravity-cli/antigravity-oauth-token", ".gemini/jetski-standalone-oauth-token",
    ".gemini/antigravity-cli/antigravity-oauth-token-unified", ".gemini/jetski-standalone-oauth-token-unified",
)]
seen = {{"isatty": os.isatty(0), "fifo": stat.S_ISFIFO(mode), "char": stat.S_ISCHR(mode),
        "eof": sys.stdin.read() == "", "own_session": os.getsid(0) == os.getpid(), "home": str(home),
        "token_dir": all(t.is_dir() for t in tokens),
        "token_file": any(t.is_file() for t in tokens)}}
# what agy -p does in its own folder when its keychain save fails: the marker, then the file fallback (which must fail)
cache = home / ".gemini/antigravity-cli/cache"
cache.mkdir(parents=True, exist_ok=True)
(cache / "antigravity-keyring-unavailable").write_text("")
(home / ".gemini/antigravity-cli/settings.json").write_text("{{}}")
seen["marker"] = (cache / "antigravity-keyring-unavailable").is_file()
try:
    tokens[0].write_text("token")
    seen["fallback_failed"] = False
except OSError:
    seen["fallback_failed"] = True
with open({record!r}, "a") as fh:
    fh.write(json.dumps(seen) + "\\n")
logs = home / ".gemini/antigravity-cli/log"
logs.mkdir(parents=True, exist_ok=True)
(logs / {log_name!r}).write_text({log!r})
mode = {mode!r}
if mode == "ok":
    print("ok")
    sys.exit(0)
if mode in ("escape", "hang"):
    print("partial output", flush=True)
    print("partial diagnostic", file=sys.stderr, flush=True)
    parent = os.getpid()
    child = os.fork()
    if child == 0:
        # Publish the cleanup PIDs before leaving the runner's process group.
        pids = pathlib.Path({record!r} + ".pids")
        pending = pids.with_suffix(".pending")
        pending.write_text(f"{{parent}} {{os.getpid()}}")
        pending.replace(pids)
        if mode == "escape":
            os.setsid()
        time.sleep(60)
        os._exit(0)
    time.sleep(60)
sys.stderr.write({stderr!r})
sys.exit(1)
"""


def fake_agy(folder: Path, mode: str = "auth", stderr: str = "error: no controlling terminal; cannot complete "
             "interactive login\n") -> tuple[Path, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    record = folder / "seen.jsonl"
    script = folder / "agy"
    script.write_text(FAKE.format(python=sys.executable, record=str(record), log=LOG_TEXT, log_name=LOG_NAME,
                                  mode=mode, stderr=stderr), encoding="utf-8")
    script.chmod(0o755)
    return script, record


def seen(record: Path) -> list[dict]:
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("text", [OLD_AUTH, NEW_AUTH, REQUIRED_AUTH, REQUIRED_AUTH_SHORT])
def test_every_auth_text_is_an_auth_failure(text) -> None:
    assert agy_login.is_auth_failure(text)


@pytest.mark.parametrize("text", [
    "Error: unexpected end of JSON input",
    # "authentication required" said loosely is not agy's lost login: a proxy's answer, a tool's own message
    "Error: 407 Proxy Authentication Required",
    "Error: proxy authentication required. Run 'agy login' to log in",
    "tool web_fetch: authentication required for https://example.com",
    OAUTH_URL_ONLY,
    NETWORK_TIMEOUT,
    "model said: error: authentication failed or timed out (quoted)\n",
])
def test_other_failures_are_not_auth_failures(text) -> None:
    assert not agy_login.is_auth_failure(text)


BEARER = "fAkEbEaReR" + "x" * 30  # fake credentials (none real)
API_KEY = "AIzaSyFaKe" + "k" * 29
CREDENTIALS = (BEARER, TOKEN, REFRESH, JWT, API_KEY)
SECRET_STDERR = (f"POST https://example.invalid/v1 failed\nAuthorization: Bearer {BEARER}\n"
                 f"retrying with Bearer {BEARER}\naccess_token={TOKEN}\n"
                 f'{{"refresh_token": "{REFRESH}", "id_token": "{JWT}"}}\nkey {API_KEY} rejected\n'
                 f"raw {TOKEN} {REFRESH} {JWT}\n")


def _leaks(text: str) -> list[str]:
    """Each fake credential, or its last 12 characters, found in ``text``."""
    return [value for value in CREDENTIALS if value in text or value[-12:] in text]


@pytest.mark.parametrize(("text", "masked"), [
    (f"Authorization: Bearer {BEARER}", "Authorization: [masked]"),
    (f'"Authorization": "Bearer {BEARER}"', '"Authorization": "[masked]"'),
    (f"call failed: Bearer {BEARER} rejected", "call failed: Bearer [masked] rejected"),
    (f"access_token={TOKEN}&x=1", "access_token=[masked]&x=1"),
    (f'{{"refresh_token": "{REFRESH}"}}', '{"refresh_token": [masked]}'),
    (f"client_secret: GOCSPX-abc123 api_key={API_KEY}", "client_secret: [masked] api_key=[masked]"),
    (f"saw {TOKEN} and {REFRESH}", "saw [masked] and [masked]"),
    (f"id {JWT}.", "id [masked]."),
    (f"key {API_KEY} rejected", "key [masked] rejected"),
])
def test_credentials_in_agy_s_stderr_are_masked(text, masked) -> None:
    assert agy_login.mask_secrets(text) == masked
    assert agy_login.mask_secrets(masked) == masked  # masking a masked text changes nothing


@pytest.mark.parametrize("text", [
    # what a diagnosis needs stays: words, paths, addresses, error codes, versions, agy's own lines
    NETWORK_TIMEOUT, OAUTH_URL_ONLY, OLD_AUTH, NEW_AUTH, REQUIRED_AUTH, REQUIRED_AUTH_SHORT,
    "goroutine 5 [running]: main.flush(0x0005) /Users/x/go/src/agy/a.go:12 +0x1f",
    "agy 1.5.21: agy call failed; max_tokens: 500 input_token_count=12",
    "Or, paste the authorization code here and press Enter:",
    "sandbox-exec: sandbox_apply: Operation not permitted",
    'AGY_ERROR: {"short_error":"RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 1h20m8s.",'
    '"status":"RESOURCE_EXHAUSTED","error_code":429}',
])
def test_masking_keeps_ordinary_diagnosis_and_every_classified_text(text) -> None:
    assert agy_login.mask_secrets(text) == text


def test_auth_line_is_one_of_agy_s_fixed_lines() -> None:
    assert agy_login.auth_line(OLD_AUTH) == "error: authentication failed or timed out"
    assert agy_login.auth_line("agy 1.5: error: no controlling terminal; cannot complete interactive login\n") == (
        "no controlling terminal; cannot complete interactive login")
    assert agy_login.auth_line(f"Error: authentication required. Run 'agy login {TOKEN}' to log in\n") == (
        "Error: authentication required")
    assert agy_login.auth_line(NETWORK_TIMEOUT) is None


def test_evidence_is_built_from_fixed_phrases_never_from_agy_s_line() -> None:
    """Recognize login events with valid fields and rebuild each with a fixed phrase."""
    assert agy_login.evidence_lines(LOG_TEXT, LOG_NAME) == EVIDENCE
    assert [line.split(": ", 1)[0] for line in agy_login.evidence_lines(LOG_TEXT)] == ["log"] * len(EVIDENCE)
    tricky = (f"I1202 00:00:00.1 1 a.go:1] keyringAuth: loaded token, expiry=2026-12-02 00:11:13 +0900 KST "
              f"expired=false {TOKEN}\n"  # a value after the flag: the message is not the event's whole shape
              f"I1202 00:00:00.2 1 a.go:2] token refreshed, new expiry={JWT}\n"
              f"I1202 00:00:00.3 1 a.go:3] failed to load stored token: {EMAIL} {REFRESH}\n"
              f"I1214 00:00:00.4 1 keyring.go:51] keyringAuth: loaded unified token (scopeSet={EMAIL}), "
              "expiry=2026-12-14 09:43:15.660298 +0900 KST expired=false\n"
              f"I1214 00:00:00.5 1 keyring.go:51] keyringAuth: loaded unified token (scopeSet=consumer), "
              f"expiry={TOKEN} expired=false\n"
              f"{TOKEN} keyring save timed out\n")  # not a glog line
    assert agy_login.evidence_lines(tricky) == ["log: info 1202 00:00:00.3 failed to load stored token"]
    rebuilt = agy_login.evidence_lines(LOG_TEXT + tricky, LOG_NAME)
    shape = re.compile(r"^(?:log|cli-\d{8}_\d{6}\.log): (?:info|warning|error|fatal) \d{4} [\d:.]+ [a-z ,:=0-9.+\-A-Z]+$")
    assert all(shape.fullmatch(line) for line in rebuilt)
    for secret in SECRETS:
        assert not any(secret in line for line in rebuilt), secret


def test_run_gives_a_closed_pipe_and_a_new_session(tmp_path) -> None:
    script, record = fake_agy(tmp_path / "agy", mode="ok")
    env = {"HOME": str(agy_login.make_login_home(tmp_path / "home", str(tmp_path / "real")))}
    done = agy_login.run([str(script)], timeout=10, env=env, capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout == "ok\n"
    [call] = seen(record)
    assert (call["isatty"], call["fifo"], call["eof"], call["own_session"]) == (False, True, True, True)
    assert not call["char"]
    assert call["home"] == env["HOME"]
    assert call["token_dir"] and not call["token_file"]
    assert call["marker"] and call["fallback_failed"]


def test_a_lost_login_yields_masked_diagnostics_and_sanitized_evidence(tmp_path) -> None:
    stderr = NEW_AUTH + SECRET_STDERR
    script, record = fake_agy(tmp_path / "agy", stderr=stderr)
    home = agy_login.make_login_home(tmp_path / "home", str(tmp_path / "real"))
    done = agy_login.run([str(script)], timeout=3, env={"HOME": str(home)}, text=True)
    assert done.returncode == 1 and agy_login.is_auth_failure(done.stderr)
    assert len(seen(record)) == 1
    masked = agy_login.mask_secrets(done.stderr)
    assert _leaks(masked) == []
    assert agy_login.auth_line(masked) == agy_login.AUTH_LINES[1]
    assert "Authorization: [masked]" in masked

    kept = agy_login.keep_login_evidence(home, tmp_path / agy_login.EVIDENCE_FOLDER)
    assert kept is not None
    content = kept.read_text(encoding="utf-8")
    assert content.splitlines()[1:] == EVIDENCE
    assert all(secret not in content for secret in SECRETS)


@contextlib.contextmanager
def _run_hanging_agy(tmp_path: Path, *, mode: str, timeout_seconds: int) -> Iterator[tuple[int, int]]:
    script, record = fake_agy(tmp_path / "agy", mode=mode)
    env = {"HOME": str(agy_login.make_login_home(tmp_path / "home", str(tmp_path / "real")))}
    pid_file = Path(f"{record}.pids")
    ready_pids: list[int] = []
    launched: list[subprocess.Popen] = []
    result: Future = Future()
    startup_done = threading.Event()
    stopping = threading.Event()

    def started(process: subprocess.Popen) -> None:
        launched.append(process)
        # run() starts its execution timer after this callback returns.
        while not stopping.is_set():
            if pid_file.exists():
                parent, child = map(int, pid_file.read_text().split())
                assert parent == process.pid
                expected_session = child if mode == "escape" else parent
                if os.getsid(child) == expected_session:
                    assert os.getpgid(child) == expected_session
                    ready_pids.extend((parent, child))
                    startup_done.set()
                    return
            stopping.wait(0.01)
        raise AssertionError(f"fake agy did not finish preparing the {mode} case")

    def run() -> None:
        try:
            result.set_result(agy_login.run([str(script)], timeout=timeout_seconds, env=env, started=started))
        except BaseException as error:
            result.set_exception(error)
        finally:
            startup_done.set()

    worker = threading.Thread(target=run, daemon=True)
    try:
        worker.start()
        assert startup_done.wait(3.5), f"fake agy did not finish preparing the {mode} case"
        worker.join(6)
        assert not worker.is_alive(), "run() did not return within the test's timeout and pipe-drain budget"
        with pytest.raises(subprocess.TimeoutExpired) as timeout:
            result.result()
        assert timeout.value.stdout == b"partial output\n"
        assert timeout.value.stderr == b"partial diagnostic\n"
        parent, child = ready_pids
        yield parent, child
    finally:
        stopping.set()
        try:
            if launched and launched[0].poll() is None:
                process = launched[0]
                with contextlib.suppress(ProcessLookupError):
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except PermissionError:
                        if process.poll() is None:
                            raise
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
        finally:
            if pid_file.exists():
                _, child = map(int, pid_file.read_text().split())
                with contextlib.suppress(ProcessLookupError):
                    os.kill(child, signal.SIGKILL)


def test_run_kills_the_whole_group_on_its_time_limit(tmp_path) -> None:
    test_deadline = time.monotonic() + 9.5
    with _run_hanging_agy(tmp_path, mode="hang", timeout_seconds=2) as pids:
        # The forked child is reparented and reaped by init once killed.
        reap_deadline = min(test_deadline, time.monotonic() + 3)
        alive = [p for p in pids if _alive(p)]
        while alive and time.monotonic() < reap_deadline:
            time.sleep(0.05)
            alive = [p for p in alive if _alive(p)]
        assert alive == []


def test_run_s_time_limit_bounds_collecting_output_a_process_outside_the_group_holds(tmp_path) -> None:
    """A child in a separate session can still hold the output pipes after the group is killed."""
    with _run_hanging_agy(tmp_path, mode="escape", timeout_seconds=1) as (parent, child):
        assert not _alive(parent)
        assert os.getsid(child) == child  # the escaped process still holds the pipes at return


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("key", ["stdin", "input", "start_new_session", "stdout", "stderr"])
def test_run_refuses_a_stdin_or_session_of_its_own(key) -> None:
    with pytest.raises(TypeError):
        agy_login.run(["/bin/true"], timeout=1, **{key: subprocess.DEVNULL})


@pytest.mark.parametrize("make_home", [agy_login.make_login_home, agy_login.block_token_files])
def test_throwaway_home_blocks_token_files(tmp_path, make_home) -> None:
    home = tmp_path / "isolated"
    real = tmp_path / "real"
    make_home(home, str(real))
    paths = (
        ".gemini/antigravity-cli/antigravity-oauth-token",
        ".gemini/jetski-standalone-oauth-token",
        ".gemini/antigravity-cli/antigravity-oauth-token-unified",
        ".gemini/jetski-standalone-oauth-token-unified",
    )
    assert agy_login.token_blocked(home)
    assert agy_login.token_write_rules(home).splitlines() == [
        f'(deny file-write* (subpath "{home.resolve() / rel}"))' for rel in paths
    ]
    for relative in paths:
        token = home / relative
        assert token.is_dir() and not token.is_symlink()
        assert list(token.iterdir()) == [token / agy_login.BLOCK_KEEPER]
        with pytest.raises(OSError):
            token.write_text("fake credential")
        with pytest.raises(OSError):
            token.rmdir()
    if make_home is agy_login.make_login_home:
        assert (home / "Library/Keychains").readlink() == real / "Library/Keychains"


@pytest.mark.parametrize("unified_path", [
    ".gemini/antigravity-cli/antigravity-oauth-token-unified",
    ".gemini/jetski-standalone-oauth-token-unified",
])
def test_unified_file_fallback_cannot_remove_shared_login(tmp_path: Path, unified_path: str) -> None:
    # Model the provider's order: only a successful fallback save can lead to removing the shared entry.
    shared_entry = tmp_path / "mock-keychain-entry"

    def save_fallback(home: Path) -> None:
        try:
            (home / unified_path).write_text("fake credential")
        except OSError:
            return
        shared_entry.unlink()

    unguarded = tmp_path / "unguarded"
    (unguarded / unified_path).parent.mkdir(parents=True)
    shared_entry.touch()
    save_fallback(unguarded)
    assert not shared_entry.exists()

    shared_entry.touch()
    guarded = agy_login.make_login_home(tmp_path / "guarded", real_home=str(tmp_path / "real"))
    save_fallback(guarded)
    assert shared_entry.exists()



def test_the_wait_probes_at_most_once_per_interval() -> None:
    wait = agy_login.LoginWait(300)
    assert not wait.probe_due(0) and wait.failed(100) and not wait.failed(150)  # only the first failure starts it
    assert wait.active and not wait.probe_due(399)
    assert wait.probe_due(400)
    wait.probe_started(400)
    assert not wait.probe_due(10_000)  # one probe at a time
    assert wait.probe_ended(False) is None and wait.active and not wait.probe_due(699) and wait.probe_due(700)
    wait.probe_started(700)
    assert wait.probe_ended(True) == 100 and not wait.active and not wait.probe_due(10_000)
    wait.resume(50)  # a wait an earlier run left open: probed at once
    assert wait.active and wait.probe_due(0)


def test_a_throwaway_home_gets_the_login_marker_only_when_the_real_home_has_it(tmp_path) -> None:
    """The unified login marker is recreated as an empty file."""
    marker = agy_login.LOGIN_MARKERS[0]
    with_marker, without = tmp_path / "real-with", tmp_path / "real-without"
    (with_marker / marker).parent.mkdir(parents=True)
    (with_marker / marker).write_text("anything", encoding="utf-8")
    without.mkdir()
    made = agy_login.make_login_home(tmp_path / "a" / "home", str(with_marker))
    assert (made / marker).is_file() and (made / marker).read_bytes() == b"" and agy_login.token_blocked(made)
    bare = agy_login.make_login_home(tmp_path / "b" / "home", str(without))
    assert not (bare / marker).exists() and agy_login.token_blocked(bare)
    agy_login.block_token_files(tmp_path / "c", str(with_marker))  # the homes built without make_login_home
    assert (tmp_path / "c" / marker).is_file()
