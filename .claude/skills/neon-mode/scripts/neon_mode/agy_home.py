"""The isolated agy sign-in home and companion hook configuration."""

from __future__ import annotations

import os
from pathlib import Path

import agy_login


def make_plain_home(folder: Path, real_home: str | None = None) -> Path:
    return agy_login.make_login_home(folder / "home", real_home)


def scrubbed_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Pass only terminal and locale settings plus the explicit isolated HOME."""
    allowed = ("PATH", "USER", "LOGNAME", "TERM", "LANG", "LC_ALL", "LC_CTYPE")
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env.update(extra or {})
    return env
