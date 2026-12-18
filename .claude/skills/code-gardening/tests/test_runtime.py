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
    # Publish the pid atomically: a plain write_text exposes an empty file that a poller can read.
    staging = tmp_path / 'child.pid.tmp'
    child = (f'import os,time; from pathlib import Path; Path({str(staging)!r}).write_text(str(os.getpid())); '
             f'os.replace({str(staging)!r}, {str(ready)!r}); time.sleep(300)')
    # The child outlives the 60 s observation window below, so only terminate_tree can end it.
    process = subprocess.Popen(
        [sys.executable, '-c', f'import subprocess,sys; subprocess.Popen([sys.executable,"-c",{child!r}]).wait()'],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    calls = []
    observing = []  # seconds spent inside each process observation
    pid = None

    def observe(command, **kwargs):
        calls.append(command)
        entered = time.monotonic()
        try:
            return fake_ps(command, **kwargs)
        finally:
            observing.append(time.monotonic() - entered)

    def fake_ps(command, **kwargs):
        if failure == 'permanent':
            raise PermissionError('process observation denied')
        if failure == 'exhausted' or len(calls) == 1:
            raise subprocess.TimeoutExpired(command, kwargs['timeout'])
        # Only the injected failures are under test; a real ps slowed by host load must not add timeouts.
        return subprocess.run(command, **dict(kwargs, timeout=max(kwargs['timeout'], 30)))

    # Isolate injection to this runtime, leaving actual ps observers unchanged.
    runtime.subprocess = SimpleNamespace(run=observe, SubprocessError=subprocess.SubprocessError,
                                         TimeoutExpired=subprocess.TimeoutExpired)
    try:
        deadline = time.monotonic() + 60
        while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), 'real descendant startup failed'
        pid = int(ready.read_text())
        started = time.monotonic()
        _, _, errors = runtime.terminate_tree(process)
        elapsed = time.monotonic() - started
        assert process.returncode == -signal.SIGKILL
        # Time spent inside a real ps slowed by host load is excluded; the rest of the cleanup is
        # bounded by the runtime's own short pipe and wait timeouts.
        assert elapsed - sum(observing) < 5, (elapsed, observing, errors)
        if failure == 'transient':
            assert not errors
            assert 2 <= len(calls) <= 12
            deadline = time.monotonic() + 60
            while True:
                state = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'stat='],
                                       capture_output=True, text=True, timeout=30)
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
            process.wait(timeout=30)
        if ready.exists():
            pid = int(ready.read_text())
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_slow_observations_share_one_bounded_budget():
    spec = importlib.util.spec_from_file_location('budget_runtime', SCRIPT)
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    runtime.PS_TRY_TIMEOUT_SECONDS = 0.2
    runtime.PS_OBSERVATION_BUDGET_SECONDS = 1.0
    timeouts = []

    def slow_ps(command, **kwargs):
        # Behaves like a ps that never finishes before its timeout.
        timeouts.append(kwargs['timeout'])
        time.sleep(kwargs['timeout'])
        raise subprocess.TimeoutExpired(command, kwargs['timeout'])

    runtime.subprocess = SimpleNamespace(run=slow_ps, SubprocessError=subprocess.SubprocessError,
                                         TimeoutExpired=subprocess.TimeoutExpired)
    process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        _, _, errors = runtime.terminate_tree(process)
        assert process.returncode == -signal.SIGKILL
        # The first try gets the per-try cap; the retry only gets what is left of the shared budget.
        # The budget leaves a wide margin, so a scheduler stall cannot change the per-try timeout.
        assert len(timeouts) == 3
        assert all(0.1 < timeout <= 0.2 for timeout in timeouts)
        assert sum(timeouts) <= 1.0 + 1e-9
        assert any('cleanup observation failed' in error for error in errors)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=30)


def test_budget_is_shared_across_discovery_rounds():
    spec = importlib.util.spec_from_file_location('rounds_runtime', SCRIPT)
    runtime = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runtime)
    runtime.PS_TRY_TIMEOUT_SECONDS = 0.5
    runtime.PS_OBSERVATION_BUDGET_SECONDS = 0.5
    sleeper = [sys.executable, '-c', 'import time; time.sleep(300)']
    process = subprocess.Popen(sleeper, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    descendants = [subprocess.Popen(sleeper) for _ in range(4)]
    timeouts = []
    now = [0.0]
    # Fake clock: no real sleeping, so scheduler stalls cannot change the number of calls.
    runtime.time = SimpleNamespace(monotonic=lambda: now[0])

    def growing_ps(command, **kwargs):
        # Each successful observation takes 0.2 fake seconds and reveals one more descendant, so
        # every round finds a bigger tree and the next round has to run.
        timeouts.append(kwargs['timeout'])
        now[0] += 0.2
        chain = [process] + descendants
        lines = [f'{child.pid} {parent.pid}' for parent, child in zip(chain, chain[1:len(timeouts) + 1])]
        return SimpleNamespace(stdout='\n'.join([f'{process.pid} 1'] + lines))

    runtime.subprocess = SimpleNamespace(run=growing_ps, SubprocessError=subprocess.SubprocessError,
                                         TimeoutExpired=subprocess.TimeoutExpired)
    try:
        _, _, errors = runtime.terminate_tree(process)
        # Budget 0.5 with 0.2 per call allows exactly three calls; a per-round reset would allow four.
        assert timeouts == pytest.approx([0.5, 0.3, 0.1]), timeouts
        assert any('cleanup observation failed' in error for error in errors), errors
    finally:
        for child in [process] + descendants:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=30)
        for pipe in (process.stdout, process.stderr):
            pipe.close()
