"""Real descendant cleanup with transient and permanent observation failures."""
import importlib.util
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'runtime.py'


@pytest.mark.parametrize('failure', ['transient', 'exhausted', 'permanent'])
def test_cleanup_observation_failures_are_bounded(tmp_path, failure):
    spec = importlib.util.spec_from_file_location('cleanup_runtime', SCRIPT)
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    ready = tmp_path / 'child.pid'
    child = f'import os,time; from pathlib import Path; Path({str(ready)!r}).write_text(str(os.getpid())); time.sleep(30)'
    process = subprocess.Popen(
        [sys.executable, '-c', f'import subprocess,sys; subprocess.Popen([sys.executable,"-c",{child!r}]).wait()'],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    calls = []
    pid = None

    def observe(command, **kwargs):
        calls.append(command)
        if failure == 'permanent':
            raise PermissionError('process observation denied')
        if failure == 'exhausted' or len(calls) == 1:
            raise subprocess.TimeoutExpired(command, kwargs['timeout'])
        return subprocess.run(command, **kwargs)

    # Isolate injection to this runtime, leaving actual ps observers unchanged.
    runtime.subprocess = SimpleNamespace(run=observe, SubprocessError=subprocess.SubprocessError,
                                         TimeoutExpired=subprocess.TimeoutExpired)
    try:
        deadline = time.monotonic() + 5
        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), 'real descendant startup failed'
        pid = int(ready.read_text())
        started = time.monotonic()
        _, _, errors = runtime.terminate_tree(process)
        elapsed = time.monotonic() - started
        assert process.returncode == -signal.SIGKILL
        assert elapsed < 3, (elapsed, errors)
        if failure == 'transient':
            assert not errors
            assert 2 <= len(calls) <= 12
            deadline = time.monotonic() + 2
            while True:
                state = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'stat='],
                                       capture_output=True, text=True, timeout=1)
                assert state.returncode in {0, 1}, state.stderr
                status = state.stdout.strip()
                if state.returncode == 1:
                    assert not status, state
                    assert not state.stderr.strip(), state.stderr
                if not status or status.startswith('Z') or time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
            assert not status or status.startswith('Z'), status
        else:
            assert len(calls) == (3 if failure == 'exhausted' else 1)
            assert any('cleanup observation failed' in error for error in errors)
            assert any('descendant coverage unverified' in error for error in errors)
            if failure == 'permanent':
                assert any('process observation denied' in error for error in errors)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=2)
        if ready.exists():
            pid = int(ready.read_text())
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
