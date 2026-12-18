"""Bounded read-only subprocess execution and explicit Python inventory (POSIX)."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


# Share the original aggregate observation budget across rounds. A loaded
# host can take longer than 0.2 s for a single snapshot.
PS_TRY_TIMEOUT_SECONDS = 1.2
PS_OBSERVATION_BUDGET_SECONDS = 2.4


def terminate_tree(process):
    """Freeze and observe this tool's descendants; never signal the caller's group."""
    owned = {process.pid}
    errors = []
    ps = next((path for path in ('/bin/ps', '/usr/bin/ps') if Path(path).is_file()), None)
    def send(pid, signum):
        try:
            os.kill(pid, signum)
        except ProcessLookupError:
            pass
    send(process.pid, signal.SIGSTOP)
    observation_deadline = time.monotonic() + PS_OBSERVATION_BUDGET_SECONDS
    try:
        for _ in range(4):
            if ps is None:
                raise OSError('POSIX process-tree observation unavailable: ps missing')
            # A transient observer timeout must not abandon undiscovered children.
            # Keep both retries and discovery rounds finite; permanent errors fail immediately.
            for attempt in range(3):
                remaining = observation_deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired([ps], PS_OBSERVATION_BUDGET_SECONDS)
                try:
                    snapshot = subprocess.run([ps, '-axo', 'pid=,ppid='], capture_output=True,
                                              text=True, timeout=min(PS_TRY_TIMEOUT_SECONDS, remaining),
                                              check=True)
                    break
                except subprocess.TimeoutExpired:
                    if attempt == 2:
                        raise
            parents = {}
            for line in snapshot.stdout.splitlines():
                pid, parent = map(int, line.split())
                parents[pid] = parent
            expanded = set(owned)
            while True:
                children = {pid for pid, parent in parents.items() if parent in expanded}
                if children <= expanded:
                    break
                expanded.update(children)
            for pid in expanded:
                send(pid, signal.SIGSTOP)
            if expanded == owned:
                break
            owned = expanded
        else:
            errors.append('Process-tree did not stabilize within bounded cleanup observations')
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        errors.append(f'Process-tree cleanup observation failed: {error}')
    finally:
        for pid in owned - {process.pid}:
            send(pid, signal.SIGKILL)
        send(process.pid, signal.SIGKILL)
    try:
        stdout, stderr = process.communicate(timeout=0.2)
    except subprocess.TimeoutExpired:
        errors.append('Tool output pipes did not close after cleanup; descendant coverage unverified')
        process.stdout.close()
        process.stderr.close()
        process.wait(timeout=0.2)
        stdout, stderr = '', ''
    return stdout, stderr, errors


class Runner:
    def __init__(self, root, timeout):
        self.root = root
        self.started = time.monotonic()
        self.deadline = self.started + timeout

    def run(self, command, allowed=(0,)):
        record = {'arguments': command, 'status': 'not_run', 'raw_stdout': '', 'raw_stderr': ''}
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            record.update(status='timeout', error='Whole-run deadline exhausted')
            return record
        started = time.monotonic()
        process = None
        pending_signal = None

        def interrupted(signum, frame):
            nonlocal pending_signal
            if process is None:
                # Popen may already have started the child without returning its handle.
                pending_signal = signum
                return
            _, _, errors = terminate_tree(process)
            if errors:
                print('; '.join(errors), file=sys.stderr)
            raise SystemExit(128 + signum)

        previous = {signum: signal.signal(signum, interrupted) for signum in (signal.SIGTERM, signal.SIGINT)}
        try:
            try:
                process = subprocess.Popen(command, cwd=self.root, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True)
            except OSError as error:
                if pending_signal is not None:
                    raise SystemExit(128 + pending_signal)
                record.update(status='missing' if isinstance(error, FileNotFoundError) else 'failed', error=str(error))
                return record
            if pending_signal is not None:
                interrupted(pending_signal, None)
            stdout, stderr = process.communicate(timeout=remaining)
            record.update(status='complete' if process.returncode in allowed else 'failed',
                          returncode=process.returncode, raw_stdout=stdout, raw_stderr=stderr)
        except subprocess.TimeoutExpired as error:
            stdout, stderr, cleanup_errors = terminate_tree(process)
            # communicate() preserves bytes buffered before the timeout on supported Python versions.
            record.update(status='timeout', returncode=process.returncode,
                          raw_stdout=stdout or (error.stdout or b'').decode(),
                          raw_stderr=stderr or (error.stderr or b'').decode(),
                          cleanup_errors=cleanup_errors,
                          error='Whole-run deadline reached; owned tool tree terminated')
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
        record['elapsed_seconds'] = time.monotonic() - started
        return record


def parse_json(record, expected):
    if record['status'] != 'complete':
        return None
    try:
        value = json.loads(record['raw_stdout'])
        if not isinstance(value, expected):
            raise TypeError('Unexpected JSON result shape')
        record['results'] = value
        return value
    except (ValueError, TypeError) as error:
        record.update(status='malformed', error=str(error))
        return None


def inventory(root, scopes, deadline):
    files, errors, exclusions = set(), [], []
    for scope in scopes:
        path = Path(scope)
        path = path if path.is_absolute() else root / path
        path = path.resolve()
        if not path.exists():
            errors.append(f'Scope does not exist: {scope}')
            continue
        if path.is_file():
            if path.suffix == '.py':
                files.add(path.absolute())
            else:
                exclusions.append({'path': str(path), 'reason': 'Not a Python source file'})
            continue
        def walk_error(error):
            errors.append(str(error))
        for directory, folders, names in os.walk(path, onerror=walk_error, followlinks=False):
            if time.monotonic() >= deadline:
                errors.append('Whole-run deadline exhausted during inventory')
                return sorted(files), errors, exclusions
            for folder in folders[:]:
                candidate = Path(directory) / folder
                if candidate.is_symlink():
                    folders.remove(folder)
                    exclusions.append({'path': str(candidate), 'reason': 'Symlink directory not traversed'})
            for name in names:
                if name.endswith('.py'):
                    files.add((Path(directory) / name).absolute())
    if not files:
        errors.append('No Python files selected')
    return sorted(files), errors, exclusions


def relative(path, root):
    return os.path.relpath(path, root)


def role(path):
    return 'test' if ('tests' in path.parts or path.name.startswith('test_')
                      or path.name.endswith('_test.py')) else 'production_or_tooling'
