"""Settings, the clock and the other seams: every place that reads time, waits or starts a detached
worker goes through `Runtime`, so a test replaces it instead of sleeping."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import yaml

from . import PACKAGE_DIR, SKILL_DIR

KST = timezone(timedelta(hours=9))
CONFIG_ENV = "NEON_MODE_CONFIG"
NOW_ENV = "NEON_MODE_NOW"
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"


class NeonError(Exception):
    """A refusal or a local problem: the message is shown to the caller and the CLI exits with `code`."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


def load_config(path: str | None = None) -> dict[str, Any]:
    """The skill's config.yaml; the file named by NEON_MODE_CONFIG (or `path`) replaces its top-level keys."""
    config = yaml.safe_load((SKILL_DIR / "config.yaml").read_text(encoding="utf-8"))
    override = path or os.environ.get(CONFIG_ENV)
    if override:
        config.update(yaml.safe_load(Path(override).read_text(encoding="utf-8")) or {})
    return config


def expand(path: str) -> Path:
    return Path(os.path.expanduser(str(path)))


def real_now() -> datetime:
    """The clock: NEON_MODE_NOW (an ISO 8601 time; without a zone it is KST) when set, else the system clock."""
    fixed = os.environ.get(NOW_ENV)
    if fixed:
        value = datetime.fromisoformat(fixed)
        return value if value.tzinfo else value.replace(tzinfo=KST)
    return datetime.now(KST)


def iso(value: datetime) -> str:
    """KST ISO 8601, fractional seconds kept when there are any (the audit compares a run's start with a skill call
    made in the same second)."""
    return value.astimezone(KST).isoformat()


def parse_iso(value: str) -> datetime:
    out = datetime.fromisoformat(value)
    return out if out.tzinfo else out.replace(tzinfo=KST)


def end_of_kst_day(value: datetime) -> datetime:
    local = value.astimezone(KST)
    return (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def wait_agy(proc: subprocess.Popen, timeout: float) -> int | None:
    """Wait for agy: its exit code, or None when the time limit passed (the process is still running)."""
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return None


def spawn_worker(config_path: str | None, run_id: str, call_id: str, lock_fd: int, log: Path) -> int:
    """Start the detached worker that carries one call (`python -m neon_mode _worker`), handing it the run lock.
    Returns its pid."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(PACKAGE_DIR.parent), env.get("PYTHONPATH")]))
    if config_path:
        env[CONFIG_ENV] = config_path
    with open(log, "ab") as out:
        child = subprocess.Popen([sys.executable, "-m", "neon_mode", "_worker", "--run", run_id, "--call", call_id,
                                  "--lock-fd", str(lock_fd)], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                 pass_fds=(lock_fd,), start_new_session=True, env=env)
    return child.pid


@dataclass
class Runtime:
    config: dict[str, Any]
    now: Callable[[], datetime] = real_now
    sleep: Callable[[float], None] = time.sleep
    wait_agy: Callable[[subprocess.Popen, float], int | None] = wait_agy
    # (run_id, call_id, lock_fd) -> pid; the CLI wraps `spawn_worker` with the config path
    spawn: Callable[[str, str, int], int] | None = None
    session_id: str = field(default_factory=lambda: os.environ.get(SESSION_ENV, "unknown"))
    # () -> the fraction of agy's quota that is left, or None when unknown (quota.quota_left); None = never asked,
    # so a usage-limit block is honoured to its end (the tests' default)
    quota_left: Callable[[], float | None] | None = None

    @property
    def state_dir(self) -> Path:
        return expand(self.config["state_dir"])
