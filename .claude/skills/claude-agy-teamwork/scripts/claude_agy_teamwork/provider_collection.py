"""Drain provider pipes independently from bounded, synchronous observation work."""
from __future__ import annotations

import codecs
import os
import queue
import select
import signal
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable


class CallbackDeadline(BaseException):
    """Interrupt synchronous observation so its finally blocks run before return."""


def validate_callback_boundary() -> None:
    """Reject contexts that cannot interrupt callbacks, before launching a provider."""
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError('provider callbacks require the main thread')
    if not hasattr(signal, 'setitimer'):
        raise RuntimeError('provider callbacks require Unix interval timers')
    if signal.SIGALRM in signal.pthread_sigmask(signal.SIG_BLOCK, set()):
        raise RuntimeError('provider callback deadline signal is masked')


def invoke_observation(callback: Callable[[Any], None], argument: Any, deadline: float) -> None:
    validate_callback_boundary()
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CallbackDeadline()
    old_handler = signal.getsignal(signal.SIGALRM)
    old_timer = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()
    def interrupt(_signal, _frame):
        raise CallbackDeadline()
    signal.signal(signal.SIGALRM, interrupt)
    signal.setitimer(signal.ITIMER_REAL, remaining)
    try:
        callback(argument)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)
        delay, interval = old_timer
        if delay:
            delay = max(0.000001, delay - (time.monotonic() - started))
        signal.setitimer(signal.ITIMER_REAL, delay, interval)


@dataclass(frozen=True)
class CollectionResult:
    stdout: str
    stderr: str
    returncode: int | None
    errors: tuple[str, ...]
    timed_out: bool
    readers_quiescent: bool
    stdout_eof: bool
    stderr_eof: bool
    closure: Any
    callback_error: BaseException | None = None
    closure_error: BaseException | None = None
    started_monotonic: float = 0.0
    deadline_monotonic: float = 0.0
    collection_error: BaseException | None = None
    first_termination_error: BaseException | None = None


class _PipeDrain:
    """Transport owner: read bytes and queue complete stdout records, never callbacks."""
    def __init__(self, pipe, name: str, events: queue.Queue, stop: threading.Event):
        self.pipe, self.name, self.events, self.stop = pipe, name, events, stop
        self.raw = bytearray()
        self.completed = threading.Event()
        self.eof = False
        self.error: Exception | None = None
        self.thread = threading.Thread(target=self.run, name=f'agy-{name}-drain')

    def run(self):
        decoder = codecs.getincrementaldecoder('utf-8')('strict')
        pending = ''
        decode_failed = False
        try:
            fd = self.pipe.fileno()
            # This drain exclusively owns the descriptor. Nonblocking reads keep
            # a readiness race from trapping cancellation inside the syscall.
            os.set_blocking(fd, False)
            while True:
                # Stop must win even if an unresolved producer keeps the pipe
                # continuously readable. Acquired bytes remain a partial prefix.
                if self.stop.is_set():
                    break
                ready, _, _ = select.select([fd], [], [], 0.1)
                if not ready:
                    if self.stop.is_set():
                        break
                    continue
                try:
                    chunk = os.read(fd, 65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    self.eof = True
                    if not decode_failed:
                        pending += decoder.decode(b'', final=True)
                    break
                self.raw.extend(chunk)
                if self.name != 'stdout' or decode_failed:
                    continue
                try:
                    pending += decoder.decode(chunk)
                except UnicodeDecodeError as exc:
                    self.error = exc
                    decode_failed = True
                    continue
                while '\n' in pending:
                    line, pending = pending.split('\n', 1)
                    self.events.put(line + '\n')
            if pending and self.name == 'stdout' and not decode_failed:
                self.events.put(pending)
        except Exception as exc:
            self.error = exc
        finally:
            try:
                self.pipe.close()
            finally:
                self.completed.set()

    def text(self) -> str:
        try:
            return bytes(self.raw).decode('utf-8')
        except UnicodeDecodeError as exc:
            if self.error is None:
                self.error = exc
            return bytes(self.raw[:exc.start]).decode('utf-8')


def collect_process(process, *, timeout_seconds: float,
                    close_process: Callable[[bool], Any],
                    on_stdout_line: Callable[[str], None] | None = None) -> CollectionResult:
    """Always close the execution unit, drain remaining bytes, then return immutable facts.

    Closure has its own existing supervisor bound; invocation time limits callback
    execution and provider lifetime. Partial/error output is never protocol success.
    Persistence and redaction remain the caller's responsibility.
    """
    if on_stdout_line is not None:
        validate_callback_boundary()
    events = queue.Queue()
    stop = threading.Event()
    drains = [_PipeDrain(process.stdout, 'stdout', events, stop),
              _PipeDrain(process.stderr, 'stderr', events, stop)]
    started = time.monotonic()
    deadline = started + timeout_seconds
    errors = []
    callback_error = None
    closure_error = None
    closure = None
    collection_error = None
    first_termination_error = None
    def remember_termination(exc: BaseException) -> None:
        nonlocal first_termination_error
        if first_termination_error is None and not isinstance(exc, Exception):
            first_termination_error = exc
    timed_out = False
    callbacks_enabled = True
    for drain in drains:
        drain.thread.start()
    try:
        while True:
            if time.monotonic() >= deadline:
                timed_out = True
                break
            try:
                line = events.get(timeout=min(0.05, max(0.001, deadline - time.monotonic())))
            except queue.Empty:
                line = None
            if line is not None and on_stdout_line is not None and callbacks_enabled:
                try:
                    invoke_observation(on_stdout_line, line, deadline)
                except CallbackDeadline as exc:
                    remember_termination(exc)
                    callback_error = exc
                    errors.append('provider observation exceeded invocation deadline')
                    timed_out = True
                    break
                except BaseException as exc:
                    remember_termination(exc)
                    callback_error = exc
                    errors.append(f'provider observation failed: {type(exc).__name__}: {exc}')
                    callbacks_enabled = False
            # Parent exit triggers closure even when inherited pipes retain EOF.
            # Buffered records are handled after closure under the same deadline.
            if process.poll() is not None and events.empty():
                break
    except BaseException as exc:
        remember_termination(exc)
        collection_error = exc
        callbacks_enabled = False
        errors.append(f'provider collection interrupted: {type(exc).__name__}: {exc}')
    finally:
        try:
            closure = close_process(timed_out or collection_error is not None)
        except BaseException as exc:
            remember_termination(exc)
            closure_error = exc
            closure = getattr(exc, 'receipt', None)
            errors.append(f'provider closure failed: {type(exc).__name__}: {exc}')
        try:
            # Closing the execution unit establishes process quiescence, not
            # transport EOF. Give finite buffered output its remaining invocation
            # budget; an empty observation queue is not a drain completion signal.
            # A secured quiescent receipt survives independent storage failure.
            # Without a receipt, only a successful close callback establishes it.
            healthy_closure = getattr(closure, 'quiescent', closure_error is None) is True
            if healthy_closure and not timed_out and collection_error is None:
                while any(not drain.completed.is_set() for drain in drains):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        timed_out = True
                        break
                    for drain in drains:
                        drain.completed.wait(timeout=min(0.05, max(0, deadline - time.monotonic())))
        except BaseException as exc:
            remember_termination(exc)
            if collection_error is None:
                collection_error = exc
            callbacks_enabled = False
            errors.append(f'provider collection interrupted: {type(exc).__name__}: {exc}')
        finally:
            # Cancel unresolved/deadline/error transport, then observe the target's
            # own finally completion. Interrupted Thread.join bookkeeping cannot
            # prove the reader stopped. Use remaining invocation time or the
            # existing aggregate one-second-per-reader cancellation allowance.
            stop.set()
            settlement_deadline = max(deadline, time.monotonic() + len(drains))
            for drain in drains:
                while not drain.completed.is_set():
                    remaining = settlement_deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    try:
                        drain.completed.wait(timeout=remaining)
                    except BaseException as exc:
                        remember_termination(exc)
                        if collection_error is None:
                            collection_error = exc
                        callbacks_enabled = False
                        errors.append(f'provider collection interrupted: {type(exc).__name__}: {exc}')
                if drain.completed.is_set():
                    try:
                        drain.thread.join(timeout=max(0, settlement_deadline - time.monotonic()))
                    except BaseException as exc:
                        remember_termination(exc)
                        if collection_error is None:
                            collection_error = exc
                        callbacks_enabled = False
                        errors.append(f'provider collection interrupted: {type(exc).__name__}: {exc}')
    # No callback is delegated or left running after this function returns.
    while not events.empty() and callbacks_enabled and on_stdout_line is not None and not timed_out:
        line = events.get_nowait()
        try:
            invoke_observation(on_stdout_line, line, deadline)
        except CallbackDeadline as exc:
            remember_termination(exc)
            callback_error = exc
            errors.append('provider observation exceeded invocation deadline')
            timed_out = True
            break
        except BaseException as exc:
            remember_termination(exc)
            callback_error = exc
            errors.append(f'provider observation failed: {type(exc).__name__}: {exc}')
            break
    output = [drain.text() for drain in drains]
    quiescent = all(drain.completed.is_set() and not drain.thread.is_alive() for drain in drains)
    for drain in drains:
        if drain.error:
            errors.append(f'{drain.name} collection failed: {type(drain.error).__name__}: {drain.error}')
        if not drain.eof:
            errors.append(f'{drain.name} collection did not reach EOF')
    if not quiescent:
        errors.append('provider output readers did not become quiescent')
    return CollectionResult(*output, process.returncode, tuple(errors), timed_out, quiescent,
                            drains[0].eof, drains[1].eof, closure, callback_error, closure_error, started, deadline, collection_error, first_termination_error)
