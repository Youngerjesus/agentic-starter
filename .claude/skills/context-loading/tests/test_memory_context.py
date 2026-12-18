"""The memory step of context loading fails open (requirement 056, plan C16): whatever goes wrong (no
agent-memory venv or config, am error, timeout, missing am), `memory-context` exits 0 with
{"ok": false, "memory": "unavailable"}, so normal context loading proceeds unchanged. The switch is on here
(test_memory_context_switch.py covers it). Fake `am` scripts only; no DB, no model."""

from __future__ import annotations

import os
from shlex import quote
import sys

from memory_context_support import run


def test_real_cli_without_venv_fails_open(tmp_path):
    """Switch on but no venv in the agent-memory home: the canonical am cannot run; context loading goes on."""
    code, out = run(tmp_path, "--llm", "claude", env={"AM_BIN": ""})
    assert code == 0 and out["ok"] is False and out["memory"] == "unavailable"
    assert out["reason"].startswith("am_exit_")


def test_timeout_terminates_retrieval_and_fails_open(tmp_path):
    ready = tmp_path / "am-ready"
    os.mkfifo(ready)
    terminated = tmp_path / "am-terminated"
    fake_retrieval = tmp_path / "retrieve.py"
    fake_retrieval.write_text(
        """from pathlib import Path
import signal
import sys

def on_term(signum, frame):
    Path(sys.argv[2]).touch()
    raise SystemExit(143)

signal.signal(signal.SIGTERM, on_term)
with Path(sys.argv[1]).open("w") as ready:
    ready.write("ready\\n")
signal.pause()
""",
        encoding="utf-8",
    )
    timeout = "41"
    timer = tmp_path / "sleep"
    # Expire the initial timer once the fake retrieval has installed its handler. Hold the grace timer
    # until the real watchdog cancels it or the test cleans up its private process group.
    python = quote(sys.executable)
    timer.write_text(f"""#!/bin/sh
if [ "$1" = "{timeout}" ]; then
    exec /bin/cat {quote(str(ready))}
fi
exec {python} -c 'import signal; signal.pause()'
""", encoding="utf-8")
    timer.chmod(0o755)
    body = f"exec {python} {quote(str(fake_retrieval))} {quote(str(ready))} {quote(str(terminated))}"
    code, out = run(tmp_path, "--llm", "claude", "--timeout", timeout, am_body=body,
                    env={"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"})
    assert code == 0 and out["ok"] is False and out["memory"] == "unavailable" and out["reason"] == "timeout"
    assert terminated.is_file()


def test_am_error_and_missing_am_and_bad_arguments_fail_open(tmp_path):
    code, out = run(tmp_path, "--llm", "codex", am_body='echo \'{"ok": false, "error": "setup"}\'; exit 9')
    assert code == 0 and out["reason"] == "am_exit_9"
    code, out = run(tmp_path, "--llm", "claude", env={"AM_BIN": str(tmp_path / "missing")})
    assert code == 0 and out["reason"] == "am_missing"
    code, out = run(tmp_path, "--llm", "gpt", am_body="exit 0")
    assert code == 0 and out["reason"] == "bad_arguments"
    code, out = run(tmp_path, "--llm", "claude", am_body="exit 0", stdin="")
    assert code == 0 and out["reason"] == "empty_need_spec"
