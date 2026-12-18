"""Ask agy how much of the account's quota is left (`agy usage --json`: no model call, a few seconds).

A usage-limit block is written once and then trusted for `block_seconds`, whatever happens to the account meanwhile
(the owner signs in with another account, the 5-hour window resets). `store.block_state` asks this module before it
honours such a block: when agy itself says quota is left, the block is stale. Every failure here (agy missing, time
limit, sign-in lost, an answer in another shape) returns None, and None keeps the block.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .runtime import expand


def remaining_fraction(answer: Any, group_prefix: str) -> float | None:
    """The smallest `remaining_fraction` over the buckets of the groups whose name starts with `group_prefix`
    (the weekly and the 5-hour limit both have to have room); None when the answer has no such bucket."""
    try:
        groups = answer["command"]["data"]["groups"]
        left = [float(bucket["remaining_fraction"]) for group in groups
                if str(group["name"]).startswith(group_prefix) for bucket in group["buckets"]]
    except (KeyError, TypeError, ValueError):
        return None
    return min(left) if left else None


def quota_left(config: dict[str, Any]) -> float | None:
    """The fraction of the model group's quota that is left (0.0 to 1.0), or None when it cannot be told."""
    # The launcher puts the shared agy login package on the path.
    import agy_login
    from .agy_home import make_plain_home, scrubbed_env

    settings = config["block_recheck"]
    exe = shutil.which(config["agy_executable"])
    if not exe:
        return None
    try:
        with TemporaryDirectory(prefix="neon-quota-") as folder:
            scratch = Path(folder).resolve()
            # a throwaway HOME with the sign-in link only, like every other agy call (agy_login: token files blocked)
            home = make_plain_home(scratch, str(expand(config["login_home"] or "~")))
            env = scrubbed_env({"HOME": str(home), "TMPDIR": str(scratch)})
            with agy_login.closed_stdin() as stdin:
                done = subprocess.run([exe, "usage", "--json"], cwd=scratch, env=env, stdin=stdin,
                                      capture_output=True, timeout=float(settings["timeout_seconds"]))
        if done.returncode != 0:
            return None
        return remaining_fraction(json.loads(done.stdout.decode("utf-8")), settings["group_prefix"])
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
