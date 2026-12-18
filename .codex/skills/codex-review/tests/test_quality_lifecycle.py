"""Interrupt the actual reporting wrapper before its helper deadline."""
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[4]
WRAPPER = REPO / '.codex/skills/codex-review/scripts/quality_report.py'
RUNTIME = REPO / '.codex/skills/code-gardening/scripts'
GUARDIAN = REPO / 'scripts/verification/process_guardian.py'


def running(pids):
    """Return the pids that still run (zombies count as gone), observed with one ps call."""
    pids = list(pids)
    if not pids:
        return []
    result = subprocess.run(['ps', '-p', ','.join(map(str, pids)), '-o', 'pid=,stat='], capture_output=True, text=True)
    rows = [line.split() for line in result.stdout.splitlines() if line.strip()]
    return [int(row[0]) for row in rows if not row[1].startswith('Z')]


def test_guardian_stops_wrapper_analyzer_launcher_and_nested_tool(tmp_path):
    # Only the guardian's own deadline is exercised here: on a deadline and on an external
    # SIGTERM the guardian signals the same whole group, and its SIGTERM -> exit 143 path is
    # covered by tests/verification/test_process_guardian.py.
    project = tmp_path / 'project'
    project.mkdir()
    source = project / 'value.py'
    source.write_text('VALUE = 1\n')
    ready = tmp_path / 'ready.json'
    staging = ready.with_suffix('.tmp')
    # The launcher and nested tool are plain shell processes: the wrapper and analyzer
    # runtime are the code under test, and a shell starts far faster than Python.
    nested = (f'printf \'{{"launcher":%s,"nested":%s}}\' "$PPID" "$$" > {shlex.quote(str(staging))}; '
              f'mv {shlex.quote(str(staging))} {shlex.quote(str(ready))}; exec sleep 30')
    launcher = ['/bin/sh', '-c', f'/bin/sh -c {shlex.quote(nested)} & wait']
    helper = tmp_path / 'analyze.py'
    helper.write_text(f'import sys; sys.path.insert(0,{str(RUNTIME)!r}); from runtime import Runner; Runner({str(project)!r},45).run({launcher!r})')
    entry = tmp_path / 'entry.py'
    entry.write_text(f'import runpy; runpy.run_path({str(WRAPPER)!r})["run_quality_report"]({str(project)!r},["."],helper_path={str(helper)!r})')
    command = [sys.executable, str(GUARDIAN), '--timeout-seconds', '0.05', '--term-grace-seconds', '0.5', '--ready-file', str(ready), '--readiness-timeout-seconds', '8', '--', sys.executable, str(entry)]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    identities = {}
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), ('nested tool must actually execute before interruption', process.communicate(timeout=1))
        identities = json.loads(ready.read_text())
        stdout, stderr = process.communicate(timeout=8)
        assert process.returncode == 124, (stdout, stderr)
        deadline = time.monotonic() + 1
        while (alive := running(identities.values())) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not alive, identities
        assert source.read_text() == 'VALUE = 1\n'
        assert sorted(path.name for path in project.iterdir()) == ['value.py']
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for pid in running(identities.values()):
            os.kill(pid, signal.SIGKILL)
