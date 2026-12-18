"""Shared runner for the `memory-context` tests: a temporary agent-memory home with a config.toml and an
optional fake `am` script; no DB, no model."""

from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import signal
import subprocess

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "memory-context"
NEED = json.dumps({"project": "p", "objective": "o", "related": ["r"]})
ON = "[db]\nport = 5432\n\n[retrieval]\ncontext_loader = true\n"
# Emergency cleanup for a deadlocked fixture. Test assertions rely on results and side effects.
DEADLOCK_GUARD_SECONDS = 60


def home(tmp_path, text=ON):
    """An agent-memory home whose config.toml holds `text` (None: no config file)."""
    path = tmp_path / "am-home"
    path.mkdir(exist_ok=True)
    config = path / "config.toml"
    if text is None:
        config.unlink(missing_ok=True)
    else:
        config.write_text(text, encoding="utf-8")
    return str(path)


def run(tmp_path, *args, am_body=None, env=None, stdin=NEED, config=ON):
    full = {**os.environ, "AGENT_MEMORY_HOME": home(tmp_path, config), "TMPDIR": str(tmp_path), **(env or {})}
    if am_body is not None:
        fake = tmp_path / "am"
        fake.write_text("#!/usr/bin/env bash\n" + am_body + "\n", encoding="utf-8")
        fake.chmod(0o755)
        full["AM_BIN"] = str(fake)
    with subprocess.Popen([str(SCRIPT), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=full, start_new_session=True) as process:
        try:
            if stdin is None:
                # Keep the pipe open without sending bytes or EOF until the script has exited.
                process.wait(timeout=DEADLOCK_GUARD_SECONDS)
            stdout, _ = process.communicate(stdin, timeout=DEADLOCK_GUARD_SECONDS)
        except BaseException:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            raise
        return process.returncode, json.loads(stdout.strip().splitlines()[-1])
