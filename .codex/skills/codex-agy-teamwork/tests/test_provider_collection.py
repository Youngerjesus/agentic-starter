import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from codex_agy_teamwork.provider_collection import collect_process, validate_callback_boundary

pytestmark = pytest.mark.lifecycle


def launch(source):
    return subprocess.Popen([sys.executable, '-u', '-c', source], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True, text=True)


def close(process):
    def cleanup(forced):
        if forced or process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        process.wait(timeout=3)
        return 'closed'
    return cleanup


def test_draining_burst_during_synchronous_callback():
    process = launch("import sys; print('init'); sys.stdout.write('x'*262144+'\\n'); sys.stderr.write('y'*262144); print('finish')")
    steps = []
    def callback(line):
        if line == 'init\n':
            time.sleep(0.2)
        steps.append(line)
    result = collect_process(process, timeout_seconds=4, on_stdout_line=callback,
                             close_process=close(process))
    assert result.stdout.endswith('finish\n')
    assert len(result.stderr) == 262144
    assert steps[-1] == 'finish\n'
    assert result.readers_quiescent and result.stdout_eof and result.stderr_eof
    assert result.errors == ()


@pytest.mark.parametrize('kind', ['sleep', 'wait'])
def test_callback_deadline_unwinds_finally_before_return(kind):
    process = launch("print('init')")
    release = threading.Event()
    steps = []
    def callback(line):
        try:
            if kind == 'sleep':
                time.sleep(30)
            else:
                release.wait()
            steps.append('late')
        finally:
            steps.append('finally')
    start = time.monotonic()
    result = collect_process(process, timeout_seconds=0.25, on_stdout_line=callback,
                             close_process=close(process))
    assert time.monotonic() - start < 2
    release.set()
    assert steps == ['finally']
    assert result.timed_out and result.errors and result.readers_quiescent
    assert result.first_termination_error is result.callback_error
    assert result.stdout == 'init\n'


def test_callback_longer_than_old_reader_join_is_allowed():
    process = launch("print('init'); print('finish')")
    steps = []
    def callback(line):
        time.sleep(2.05)
        steps.append(line)
    result = collect_process(process, timeout_seconds=6, on_stdout_line=callback,
                             close_process=close(process))
    assert steps == ['init\n', 'finish\n'] and not result.errors


@pytest.mark.parametrize("mode", ["normal", "error", "deadline"])
def test_timer_handler_and_existing_timer_restored(mode):
    previous = signal.getsignal(signal.SIGALRM)
    timer = signal.getitimer(signal.ITIMER_REAL)
    handler = lambda *_: None
    signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, 20, 4)
    try:
        process = launch("print('init')")
        def callback(_line):
            if mode == 'error':
                raise ValueError('callback failure')
            if mode == 'deadline':
                time.sleep(30)
        result = collect_process(process, timeout_seconds=0.15, on_stdout_line=callback,
                                 close_process=close(process))
        assert bool(result.errors) == (mode != 'normal')
        assert signal.getsignal(signal.SIGALRM) is handler
        remaining, interval = signal.getitimer(signal.ITIMER_REAL)
        assert 18 < remaining <= 20 and interval == 4
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
        signal.setitimer(signal.ITIMER_REAL, *timer)


def test_boundary_rejects_worker_thread_and_masked_alarm():
    errors = []
    def worker():
        try:
            validate_callback_boundary()
        except RuntimeError as exc:
            errors.append(exc)
    thread = threading.Thread(target=worker)
    thread.start(); thread.join()
    assert errors
    old = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGALRM})
    try:
        with pytest.raises(RuntimeError, match='masked'):
            validate_callback_boundary()
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, old)


@pytest.mark.parametrize('stream', ['stdout', 'stderr'])
def test_decode_failure_keeps_prefix_and_is_not_eof_success(stream):
    descriptor = 1 if stream == 'stdout' else 2
    process = launch(f"import os; os.write({descriptor}, b'prefix\\n\\xfftail')")
    result = collect_process(process, timeout_seconds=2, close_process=close(process))
    assert getattr(result, stream) == 'prefix\n'
    assert result.errors and result.readers_quiescent


def test_inherited_pipe_cleanup_precedes_reader_quiescence(tmp_path):
    from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor
    supervisor = ExecutionUnitSupervisor(unit_id='pipe-child', quarantine_path=tmp_path,
                                          evidence_root=tmp_path / 'evidence')
    supervisor.establish_baseline()
    process = subprocess.Popen([sys.executable, '-u', '-c',
        "import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); print('finish')"],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True)
    supervisor.attach_direct_parent(process)
    steps = []
    result = collect_process(process, timeout_seconds=5, on_stdout_line=steps.append,
        close_process=lambda forced: supervisor.close(process, forced=forced))
    assert result.stdout == 'finish\n' and steps == ['finish\n']
    assert result.closure.quiescent and result.readers_quiescent and not result.errors
    assert result.stdout_eof and result.stderr_eof


def test_pipe_burst_and_callback_error_preserve_output():
    process = launch("import sys; print('init'); sys.stdout.write('x'*262144+'\\n'); sys.stderr.write('y'*262144)")
    def callback(_line):
        raise ValueError('observation unavailable')
    result = collect_process(process, timeout_seconds=3, on_stdout_line=callback,
                             close_process=close(process))
    assert isinstance(result.callback_error, ValueError)
    assert len(result.stdout) == 262150 and len(result.stderr) == 262144
    assert result.readers_quiescent and result.stdout_eof and result.stderr_eof
    assert result.closure == 'closed' and not result.timed_out


@pytest.mark.parametrize('stream', ['stdout', 'stderr'])
def test_pipe_read_failure_is_explicit_and_other_pipe_is_preserved(monkeypatch, stream):
    from codex_agy_teamwork import provider_collection
    process = launch("import sys; print('finish'); sys.stderr.write('diagnostic')")
    failed_fd = getattr(process, stream).fileno()
    original = os.read
    def read(fd, size):
        if fd == failed_fd:
            raise OSError('pipe read failed')
        return original(fd, size)
    monkeypatch.setattr(provider_collection.os, 'read', read)
    result = collect_process(process, timeout_seconds=2, close_process=close(process))
    assert result.readers_quiescent
    assert not getattr(result, stream + '_eof')
    assert any(f'{stream} collection failed: OSError' in error for error in result.errors)
    other = 'stderr' if stream == 'stdout' else 'stdout'
    assert getattr(result, other) == ('diagnostic' if other == 'stderr' else 'finish\n')


def test_timeout_exit_signal_race_keeps_output():
    process = launch("print('finish')")
    def cleanup(forced):
        process.wait(timeout=2)
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        return 'already exited'
    result = collect_process(process, timeout_seconds=2, close_process=cleanup)
    assert result.stdout == 'finish\n'
    assert result.closure == 'already exited' and not result.errors


def test_closure_observation_error_keeps_both_outputs(tmp_path, monkeypatch):
    from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor
    supervisor = ExecutionUnitSupervisor(unit_id='observer-fault', quarantine_path=tmp_path,
        evidence_root=tmp_path / 'provider' / 'work-1' / 'execution-unit')
    supervisor.establish_baseline()
    process = subprocess.Popen([sys.executable, '-u', '-c',
        "import sys; print('finish'); sys.stderr.write('diagnostic')"], cwd=tmp_path,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True)
    supervisor.attach_direct_parent(process)
    # Only the external OS inspection boundary fails; real close still executes.
    def fail_command(*_args, **_kwargs):
        raise OSError('process observation command unavailable')
    monkeypatch.setattr(type(supervisor.observer), '_run', staticmethod(fail_command))
    result = collect_process(process, timeout_seconds=2,
        close_process=lambda forced: supervisor.close(process, forced=forced))
    assert result.stdout == 'finish\n' and result.stderr == 'diagnostic'
    assert result.readers_quiescent and not result.closure.quiescent
    assert result.closure.observer_errors
    assert supervisor.receipt_path.is_file() and supervisor.registry_path.is_file()
    monkeypatch.undo()
    from codex_agy_teamwork.execution_unit import reconcile_provider_closure_storage
    recovered = reconcile_provider_closure_storage(tmp_path / 'provider', expected_quarantine=tmp_path)
    assert len(recovered) == 1 and recovered[0].quiescent
    assert result.closure.observer_errors  # original secured facts remain independent


def test_delayed_callback_with_inherited_pipe_and_outside_process(tmp_path):
    from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor
    quarantine = tmp_path / 'owned'; quarantine.mkdir()
    outside = tmp_path / 'other-task'; outside.mkdir()
    supervisor = ExecutionUnitSupervisor(unit_id='pipe-callback', quarantine_path=quarantine,
                                          evidence_root=tmp_path / 'evidence')
    supervisor.establish_baseline()
    other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                             cwd=outside, start_new_session=True)
    process = subprocess.Popen([sys.executable, '-u', '-c',
        "import subprocess,sys; subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); print('init'); print('finish')"],
        cwd=quarantine, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True)
    supervisor.attach_direct_parent(process)
    steps = []
    def callback(line):
        time.sleep(2.05)
        steps.append(line)
    try:
        result = collect_process(process, timeout_seconds=10, on_stdout_line=callback,
            close_process=lambda forced: supervisor.close(process, forced=forced))
        assert result.stdout == 'init\nfinish\n' and steps == ['init\n', 'finish\n']
        assert result.closure.quiescent and result.readers_quiescent and not result.errors
        assert other.poll() is None
        assert other.pid not in {identity.pid for identity in result.closure.observed_owned_identities}
    finally:
        other.terminate(); other.wait(timeout=3)


def test_first_callback_failure_survives_independent_closure_storage_fault(tmp_path, monkeypatch):
    from codex_agy_teamwork import execution_unit as unit
    supervisor = unit.ExecutionUnitSupervisor(unit_id='two-faults', quarantine_path=tmp_path,
                                              evidence_root=tmp_path / 'evidence')
    supervisor.establish_baseline()
    process = subprocess.Popen([sys.executable, '-u', '-c', "import sys; print('finish'); sys.stderr.write('diagnostic')"],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True)
    supervisor.attach_direct_parent(process)
    original = unit._atomic_json
    def write(path, value):
        if path.name == 'execution-unit-closure.json':
            raise OSError('receipt disk fault')
        return original(path, value)
    monkeypatch.setattr(unit, '_atomic_json', write)
    def callback(_line):
        raise ValueError('original observation fault')
    result = collect_process(process, timeout_seconds=5, on_stdout_line=callback,
        close_process=lambda forced: supervisor.close(process, forced=forced))
    assert str(result.callback_error) == 'original observation fault'
    assert isinstance(result.closure_error, unit.ExecutionUnitPersistenceError)
    assert result.closure.quiescent and result.readers_quiescent
    assert result.stdout == 'finish\n' and result.stderr == 'diagnostic'
    assert json_registry_state(supervisor.registry_path) == 'CLOSED'


def json_registry_state(path):
    import json
    return json.loads(path.read_text())['state']


@pytest.mark.parametrize('failed_name', ['execution-unit-closure.json', 'execution-unit-registry.json'])
def test_real_closure_independent_storage_faults(tmp_path, monkeypatch, failed_name):
    from codex_agy_teamwork import execution_unit as unit
    supervisor = unit.ExecutionUnitSupervisor(unit_id='storage-fault', quarantine_path=tmp_path,
                                              evidence_root=tmp_path / 'evidence')
    supervisor.establish_baseline()
    process = subprocess.Popen([sys.executable, '-u', '-c',
        "import sys; print('finish'); sys.stderr.write('diagnostic')"], cwd=tmp_path,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True)
    supervisor.attach_direct_parent(process)
    original = unit._atomic_json
    def write(path, value):
        if path.name == failed_name:
            raise OSError('single storage fault')
        return original(path, value)
    monkeypatch.setattr(unit, '_atomic_json', write)
    result = collect_process(process, timeout_seconds=5,
        close_process=lambda forced: supervisor.close(process, forced=forced))
    assert result.stdout == 'finish\n' and result.stderr == 'diagnostic'
    assert result.readers_quiescent and result.closure.quiescent
    assert isinstance(result.closure_error, unit.ExecutionUnitPersistenceError)
    other = supervisor.registry_path if failed_name.endswith('closure.json') else supervisor.receipt_path
    assert other.is_file()


def test_actual_timeout_closes_owned_process_and_retains_prefix(tmp_path):
    from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor
    supervisor = ExecutionUnitSupervisor(unit_id='timeout', quarantine_path=tmp_path,
                                          evidence_root=tmp_path / 'evidence')
    supervisor.establish_baseline()
    process = subprocess.Popen([sys.executable, '-u', '-c',
        "import time; print('secured-prefix'); time.sleep(30)"], cwd=tmp_path,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True)
    supervisor.attach_direct_parent(process)
    started = time.monotonic()
    result = collect_process(process, timeout_seconds=0.15,
        close_process=lambda forced: supervisor.close(process, forced=forced))
    assert result.timed_out and result.stdout == 'secured-prefix\n'
    assert result.closure.quiescent and result.readers_quiescent and process.poll() is not None
    assert time.monotonic() - started < 8.5


def test_actual_survivor_is_held_without_late_reader_writes(tmp_path, monkeypatch):
    from codex_agy_teamwork import execution_unit as unit
    supervisor = unit.ExecutionUnitSupervisor(unit_id='survivor', quarantine_path=tmp_path,
                                              evidence_root=tmp_path / 'evidence')
    supervisor.establish_baseline()
    process = subprocess.Popen([sys.executable, '-u', '-c',
        "import time; print('secured-prefix'); time.sleep(30)"], cwd=tmp_path,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True)
    supervisor.attach_direct_parent(process)
    original = os.kill
    def denied(pid, sig):
        if pid == process.pid:
            raise PermissionError('external signal denied')
        return original(pid, sig)
    monkeypatch.setattr(unit.os, 'kill', denied)
    try:
        result = collect_process(process, timeout_seconds=0.15,
            close_process=lambda forced: supervisor.close(process, forced=forced))
        assert result.timed_out and result.stdout == 'secured-prefix\n'
        assert not result.closure.quiescent and result.closure.observer_errors
        assert result.readers_quiescent and not result.stdout_eof
        assert process.poll() is None
        assert not any(thread.name.startswith('agy-') for thread in threading.enumerate())
    finally:
        original(process.pid, signal.SIGKILL)
        process.wait(timeout=3)


@pytest.mark.parametrize('failure_type', [KeyboardInterrupt, SystemExit, BaseException])
def test_non_deadline_baseexception_callback_preserves_secured_collection(failure_type):
    process = launch("import sys; print('finish'); sys.stderr.write('diagnostic')")
    steps = []
    def callback(_line):
        try:
            raise failure_type('original interruption')
        finally:
            steps.append('finally')
    result = None
    try:
        result = collect_process(process, timeout_seconds=2, on_stdout_line=callback,
                                 close_process=close(process))
    except BaseException:
        pass
    assert result is not None
    assert isinstance(result.callback_error, failure_type)
    assert result.stdout == 'finish\n' and result.stderr == 'diagnostic'
    assert result.closure == 'closed' and result.readers_quiescent and result.errors
    assert steps == ['finally']


def test_continuously_emitting_survivor_stops_all_drains_before_return(tmp_path, monkeypatch):
    from codex_agy_teamwork import execution_unit as unit, provider_collection
    supervisor = unit.ExecutionUnitSupervisor(unit_id='continuous-survivor', quarantine_path=tmp_path,
                                              evidence_root=tmp_path / 'evidence')
    supervisor.establish_baseline()
    process = subprocess.Popen([sys.executable, '-u', '-c',
        "import os,time; os.write(1,b'secured-prefix\\n'); chunk=b'x'*65536\nwhile True:\n try: os.write(2,chunk)\n except BrokenPipeError: time.sleep(30)"],
        cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, text=True)
    supervisor.attach_direct_parent(process)
    original_kill, original_read = os.kill, os.read
    stderr_fd = process.stderr.fileno()
    observed_drains = []
    original_init = provider_collection._PipeDrain.__init__
    def observe_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        observed_drains.append(self)
    monkeypatch.setattr(provider_collection._PipeDrain, '__init__', observe_init)
    def delayed_actual_read(fd, size):
        if fd == stderr_fd:
            # A slower external pipe-read boundary keeps the actual OS producer
            # backpressured and the descriptor continuously readable.
            time.sleep(0.01)
        return original_read(fd, size)
    monkeypatch.setattr(provider_collection.os, 'read', delayed_actual_read)
    def denied(pid, sig):
        if pid == process.pid:
            raise PermissionError('external signal denied')
        return original_kill(pid, sig)
    monkeypatch.setattr(unit.os, 'kill', denied)
    try:
        started = time.monotonic()
        result = collect_process(process, timeout_seconds=0.15,
            close_process=lambda forced: supervisor.close(process, forced=forced))
        counts_at_return = [len(drain.raw) for drain in observed_drains]
        time.sleep(0.2)
        counts_after_return = [len(drain.raw) for drain in observed_drains]
        print({'scenario': 'continuous-survivor', 'elapsed_ms': round((time.monotonic()-started)*1000, 3),
               'bytes_at_return': counts_at_return, 'bytes_after_return': counts_after_return,
               'readers_quiescent': result.readers_quiescent})
        assert result.readers_quiescent
        assert all(not drain.thread.is_alive() for drain in observed_drains)
        assert counts_at_return == counts_after_return
        assert result.stdout == 'secured-prefix\n' and result.stderr
        assert not result.stderr_eof and any('stderr collection did not reach EOF' in error for error in result.errors)
        assert not result.closure.quiescent and result.closure.observer_errors and process.poll() is None
    finally:
        original_kill(process.pid, signal.SIGKILL)
        process.wait(timeout=3)
        for drain in observed_drains:
            drain.stop.set()
            drain.thread.join(timeout=2)


@pytest.mark.parametrize('callback_failure', [KeyboardInterrupt, SystemExit])
def test_first_termination_follows_callback_then_closure_order(callback_failure):
    process = launch("print('secured-prefix')")
    first = callback_failure('first callback termination')
    later = SystemExit('later closure termination')
    def callback(_line):
        raise first
    def cleanup(_forced):
        process.wait(timeout=2)
        raise later
    result = collect_process(process, timeout_seconds=2, on_stdout_line=callback, close_process=cleanup)
    assert result.first_termination_error is first
    assert result.callback_error is first and result.closure_error is later
    assert result.readers_quiescent and result.stdout == 'secured-prefix\n'


def test_first_termination_preserves_closure_before_buffered_callback(monkeypatch):
    from codex_agy_teamwork import provider_collection
    process = launch("print('secured-prefix')")
    original_read = os.read
    stdout_fd = process.stdout.fileno()
    def delayed_actual_read(fd, size):
        if fd == stdout_fd:
            time.sleep(0.15)
        return original_read(fd, size)
    monkeypatch.setattr(provider_collection.os, 'read', delayed_actual_read)
    first = KeyboardInterrupt('first closure termination')
    later = SystemExit('later buffered callback termination')
    def callback(_line):
        raise later
    def cleanup(_forced):
        process.wait(timeout=2)
        raise first
    result = collect_process(process, timeout_seconds=2, on_stdout_line=callback, close_process=cleanup)
    assert result.first_termination_error is first
    assert result.closure_error is first and result.callback_error is later
    assert result.readers_quiescent and result.stdout == 'secured-prefix\n'


@pytest.mark.parametrize('stream,delay,chunk_size,repeat_delay', [
    ('stdout', 0.6, 7, True), ('stderr', 0.6, 7, True),
    ('stdout', 1.8, 65536, False), ('stdout', 1.8, 65536, True),
])
@pytest.mark.parametrize('storage_fault', [pytest.param(False, id='healthy'), pytest.param(True, id='receipt-fault')])
def test_finite_actual_pipe_settles_after_parent_exit(tmp_path, monkeypatch, stream, delay, chunk_size, repeat_delay, storage_fault):
    from codex_agy_teamwork import execution_unit, provider_collection
    supervisor = execution_unit.ExecutionUnitSupervisor(unit_id='finite-reader', quarantine_path=tmp_path,
                                                        evidence_root=tmp_path / 'evidence')
    supervisor.establish_baseline()
    if storage_fault:
        original_write = execution_unit._atomic_json
        def write(path, value):
            if path.name == 'execution-unit-closure.json':
                raise OSError('receipt storage unavailable')
            return original_write(path, value)
        monkeypatch.setattr(execution_unit, '_atomic_json', write)
    descriptor = 1 if stream == 'stdout' else 2
    process = launch(f"import os; os.write({descriptor}, b'complete-finish\\n')")
    supervisor.attach_direct_parent(process)
    fd = getattr(process, stream).fileno()
    original_read = os.read
    drains = []
    original_init = provider_collection._PipeDrain.__init__
    def observe(self, *args):
        original_init(self, *args)
        drains.append(self)
    monkeypatch.setattr(provider_collection._PipeDrain, '__init__', observe)
    delayed_once = False
    def delayed_read(descriptor, size):
        nonlocal delayed_once
        if descriptor == fd:
            if repeat_delay or not delayed_once:
                time.sleep(delay)
                delayed_once = True
            size = min(size, chunk_size)
        return original_read(descriptor, size)
    monkeypatch.setattr(provider_collection.os, 'read', delayed_read)
    started = time.monotonic()
    try:
        result = collect_process(process, timeout_seconds=3,
            close_process=lambda forced: supervisor.close(process, forced=forced))
        alive_at_return = [drain.thread.is_alive() for drain in drains]
        raw_at_return = [bytes(drain.raw) for drain in drains]
    finally:
        # RED must not leak its old live reader into later tests.
        for drain in drains:
            drain.thread.join(timeout=5)
        if process.poll() is None:
            process.kill(); process.wait(timeout=3)
    assert time.monotonic() - started < 5
    assert alive_at_return == [False, False]
    assert raw_at_return == [bytes(drain.raw) for drain in drains]
    assert result.timed_out == (delay == 1.8 and repeat_delay)
    assert getattr(result, stream) == 'complete-finish\n'
    assert result.closure.quiescent and result.readers_quiescent
    assert result.stdout_eof and result.stderr_eof
    if storage_fault:
        assert isinstance(result.closure_error, execution_unit.ExecutionUnitPersistenceError)
        assert len(result.errors) == 1 and result.errors[0].startswith('provider closure failed:')
    else:
        assert result.errors == ()


def test_single_entered_read_finishes_before_collector_returns(monkeypatch):
    from codex_agy_teamwork import provider_collection
    process = launch("import os; os.write(1, b'complete-finish\\n')")
    fd, original_read = process.stdout.fileno(), os.read
    entered = threading.Event()
    def delayed_read(descriptor, size):
        if descriptor == fd and not entered.is_set():
            entered.set()
            time.sleep(1.8)
        return original_read(descriptor, size)
    monkeypatch.setattr(provider_collection.os, 'read', delayed_read)
    result = collect_process(process, timeout_seconds=3, close_process=close(process))
    alive = [thread for thread in threading.enumerate() if thread.name.startswith('agy-')]
    for thread in alive:
        thread.join(timeout=3)
    assert entered.is_set() and not alive
    assert result.stdout == 'complete-finish\n' and result.stdout_eof
    assert result.readers_quiescent and result.errors == () and not result.timed_out


def test_interrupted_settlement_uses_actual_reader_completion(monkeypatch):
    from codex_agy_teamwork import provider_collection
    process = launch("import os; os.write(1, b'complete-finish\\n')")
    fd, original_read = process.stdout.fileno(), os.read
    entered, read_returned = threading.Event(), threading.Event()
    drains = []
    original_init = provider_collection._PipeDrain.__init__
    def observe(self, *args):
        original_init(self, *args)
        drains.append(self)
    monkeypatch.setattr(provider_collection._PipeDrain, '__init__', observe)
    def delayed_read(descriptor, size):
        if descriptor == fd and not entered.is_set():
            entered.set()
            time.sleep(1.8)
            data = original_read(descriptor, size)
            read_returned.set()
            return data
        return original_read(descriptor, size)
    monkeypatch.setattr(provider_collection.os, 'read', delayed_read)
    interruption = KeyboardInterrupt('settlement interruption')
    def alarm(*_args):
        raise interruption
    handler = signal.getsignal(signal.SIGALRM)
    timer = signal.getitimer(signal.ITIMER_REAL)
    signal.signal(signal.SIGALRM, alarm)
    signal.setitimer(signal.ITIMER_REAL, 0.3)
    try:
        result = collect_process(process, timeout_seconds=3, close_process=close(process))
        read_done_at_return = read_returned.is_set()
        raw_at_return = [bytes(drain.raw) for drain in drains]
        actual_alive_at_return = [drain.thread.ident in {thread.ident for thread in threading.enumerate()}
                                  for drain in drains]
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, handler)
        signal.setitimer(signal.ITIMER_REAL, *timer)
        # Thread.join/is_alive bookkeeping is itself under test. Clean RED by
        # observing the actual target read and thread enumeration independently.
        assert read_returned.wait(timeout=4)
        cleanup_deadline = time.monotonic() + 1
        while any(drain.thread.ident in {thread.ident for thread in threading.enumerate()} for drain in drains):
            assert time.monotonic() < cleanup_deadline
            time.sleep(0.01)
        if process.poll() is None:
            process.kill(); process.wait(timeout=3)
    assert read_done_at_return and actual_alive_at_return == [False, False]
    assert raw_at_return == [bytes(drain.raw) for drain in drains]
    assert result.readers_quiescent and result.stdout == 'complete-finish\n'
    assert result.collection_error is interruption and result.first_termination_error is interruption
    assert not result.timed_out
    assert not result.stdout_eof  # cancellation does not invent a subsequent EOF
