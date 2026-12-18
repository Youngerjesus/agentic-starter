"""Deterministic provider watch: event-first, read-only replacement for the LLM Watchdog."""
from __future__ import annotations

import json
import os

import pytest

from codex_agy_teamwork.execution_unit import ProcessIdentity, ProcessRecord
from codex_agy_teamwork.provider_watch import watch
from tests.test_dead_provider_reconciliation import PID, START, killed  # noqa: F401


class Clock:
    def __init__(self):
        self.now = 0.0
        self.hooks = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.hooks:
            self.hooks.pop(0)()


def _live(observer):
    observer.records = (ProcessRecord(ProcessIdentity(PID, START), 1, 1, '/tmp', os.geteuid(), 1.0),)


def _tree(path):
    return {item.relative_to(path).as_posix(): item.read_bytes()
            for item in sorted(path.rglob('*')) if item.is_file()}


def test_dead_harness_parent_is_reported_after_two_observations_without_writes(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    task_dir = engine._task_dir('task-1')
    before = _tree(task_dir)
    clock = Clock()
    event = watch(engine, 'task-1', observer=observer, interval_seconds=15,
                  clock=clock, sleep=clock.sleep)
    assert event['event'] == 'PROVIDER_DEAD'
    assert event['snapshot']['attempt']['owned_process_live'] is False
    assert clock.now == 30  # two consecutive dead observations, never one
    assert _tree(task_dir) == before and calls == []


def test_healthy_liveness_is_silent_and_finish_observation_returns(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    _live(observer)
    clock = Clock()

    def finish():
        outcome = json.loads((attempt / 'outcome.json').read_text())
        outcome['finish_observation'] = {'step_index': 3, 'candidate_digest': 'a' * 64,
                                         'source_scope_digest': 'b' * 64}
        (attempt / 'outcome.json').write_text(json.dumps(outcome))
    # Stream growth alone is liveness, not an event.
    clock.hooks = [lambda: (attempt / 'agy.stdout.partial.ndjson').write_text('{"event": "init"}\n'),
                   lambda: None, finish]
    event = watch(engine, 'task-1', observer=observer, interval_seconds=10,
                  clock=clock, sleep=clock.sleep)
    assert event['event'] == 'FINISH_OBSERVED' and clock.now == 30


def test_no_progress_is_reported_once_per_episode(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    _live(observer)
    clock = Clock()
    event = watch(engine, 'task-1', observer=observer, interval_seconds=60,
                  no_progress_seconds=600, clock=clock, sleep=clock.sleep)
    assert event['event'] == 'NO_PROGRESS' and clock.now == 600
    again = watch(engine, 'task-1', observer=observer, interval_seconds=60,
                  no_progress_seconds=600, no_progress_reported=True, max_seconds=1800,
                  clock=clock, sleep=clock.sleep)
    assert again['event'] == 'TIMEOUT'


def test_registry_closure_is_a_transition(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    _live(observer)
    clock = Clock()

    def close():
        value = json.loads(registry.read_text())
        value['state'] = 'CLOSED'
        registry.write_text(json.dumps(value))
    clock.hooks = [close]
    event = watch(engine, 'task-1', observer=observer, clock=clock, sleep=clock.sleep)
    assert event['event'] == 'TRANSITION'
    assert event['snapshot']['attempt']['registry_state'] == 'CLOSED'


def test_stream_parse_error_is_reported(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    _live(observer)
    clock = Clock()
    clock.hooks = [lambda: (attempt / 'agy.stdout.partial.ndjson').write_text('{"event": "init"}\n{broken\n')]
    event = watch(engine, 'task-1', observer=observer, clock=clock, sleep=clock.sleep)
    assert event['event'] == 'STREAM_PARSE_ERROR'


def test_unobservable_process_is_never_reported_dead(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    observer.failure = True
    clock = Clock()
    event = watch(engine, 'task-1', observer=observer, max_seconds=120,
                  no_progress_seconds=10_000, clock=clock, sleep=clock.sleep)
    assert event['event'] == 'TIMEOUT'
    assert event['snapshot']['attempt']['owned_process_live'] is None


def test_abandoned_or_missing_provider_is_idle_after_start_grace(killed):
    engine, state, canonical, attempt, registry, observer, calls = killed
    engine.reconcile_dead_provider('task-1')
    clock = Clock()
    event = watch(engine, 'task-1', observer=observer, start_grace_seconds=20,
                  clock=clock, sleep=clock.sleep)
    assert event['event'] == 'IDLE' and clock.now >= 20


def test_watch_cli_prints_one_event(killed, monkeypatch, capsys):
    from codex_agy_teamwork import cli
    engine, state, canonical, attempt, registry, observer, calls = killed
    monkeypatch.setattr(cli, '_engine', lambda args: engine)
    monkeypatch.setattr('codex_agy_teamwork.provider_watch.time.sleep', lambda _: None)
    assert cli.main(['watch', '--task-id', 'task-1', '--interval-seconds', '0.001']) == 0
    assert json.loads(capsys.readouterr().out)['event'] == 'PROVIDER_DEAD'


@pytest.mark.parametrize('interval', [0, -1, 61, float('inf'), float('nan')])
def test_invalid_observation_intervals_are_rejected_before_reading(killed, interval):
    engine, _, _, _, _, observer, _ = killed
    with pytest.raises(ValueError, match='interval_seconds'):
        watch(engine, 'task-1', observer=observer, interval_seconds=interval,
              max_seconds=0, clock=lambda: 0, sleep=lambda _: None)


@pytest.mark.parametrize('phase', ['FROZEN', 'REVIEWED', 'REPAIR_REQUIRED', 'CLEAN', 'TERMINATED'])
def test_watch_never_runs_outside_production_even_with_a_stale_active_registry(killed, monkeypatch, phase):
    from dataclasses import replace
    engine, state, _, _, _, observer, _ = killed
    monkeypatch.setattr(engine, '_status_unchecked', lambda _: replace(state, phase=phase))
    before = _tree(engine._task_dir('task-1'))
    clock = Clock()
    event = watch(engine, 'task-1', observer=observer, start_grace_seconds=120,
                  max_seconds=30, clock=clock, sleep=clock.sleep)
    assert event['event'] == 'IDLE'
    assert clock.now == 0
    assert _tree(engine._task_dir('task-1')) == before


def test_observation_reads_only_bounded_parent_stream_tail(killed, monkeypatch):
    from pathlib import Path
    from codex_agy_teamwork.provider_watch import observe
    engine, _, _, attempt, _, observer, _ = killed
    stream = attempt / 'agy.stdout.partial.ndjson'
    # Malformed historical content and child records cannot affect observation.
    stream.write_text('malformed history\n' + ' ' * 70000 + '\n{"event":"parent-liveness"}\n')
    child = attempt / 'children' / 'child-1'
    child.mkdir(parents=True)
    (child / 'transcript_full.jsonl').write_text('{broken child record')
    original_open = Path.open
    reads = []
    class TailReader:
        def __init__(self, handle):
            self.handle = handle
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.handle.close()
        def seek(self, offset):
            return self.handle.seek(offset)
        def read(self, size=-1):
            assert 0 < size <= 65536
            return self.handle.read(size)
    def bounded_open(path, *args, **kwargs):
        assert child not in path.parents
        if path == stream:
            assert args == ('rb',)
            reads.append(path)
            return TailReader(original_open(path, *args, **kwargs))
        return original_open(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'open', bounded_open)
    snapshot = observe(engine, 'task-1', observer)
    assert snapshot['attempt']['last_event'] == 'parent-liveness'
    assert snapshot['attempt']['stream_parse_error'] is False
    assert reads == [stream]


def test_repository_launcher_and_module_expose_identical_watch_cli(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    repo = Path(__file__).resolve().parents[4]
    # Make the launcher's default python3 resolve to the interpreter running the module.
    (tmp_path / "python3").symlink_to(sys.executable)
    env = dict(os.environ, PYTHONPATH=str(repo / '.codex/skills/codex-agy-teamwork/scripts'),
               PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    launcher = subprocess.run([str(repo / 'scripts/codex-agy-teamwork'), 'watch', '--help'],
                              cwd=repo, env=env, text=True, capture_output=True)
    module = subprocess.run([sys.executable, '-m', 'codex_agy_teamwork.cli', 'watch', '--help'],
                            cwd=repo, env=env, text=True, capture_output=True)
    assert launcher.returncode == module.returncode == 0
    assert launcher.stdout == module.stdout
    assert launcher.stderr == module.stderr == ''


def test_watch_cli_in_a_real_command_process_returns_one_read_only_event(killed):
    import subprocess
    import sys
    from pathlib import Path
    engine, _, _, _, _, _, calls = killed
    repo = Path(__file__).resolve().parents[4]
    env = dict(os.environ, PYTHONPATH=str(repo / '.codex/skills/codex-agy-teamwork/scripts'))
    before = _tree(engine._task_dir('task-1'))
    result = subprocess.run([
        sys.executable, '-m', 'codex_agy_teamwork.cli', '--workspace', str(engine.workspace),
        'watch', '--task-id', 'task-1', '--interval-seconds', '0.01', '--max-seconds', '5',
    ], env=env, cwd=repo, text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    event = json.loads(result.stdout)  # Rejects trailing extra events as well.
    assert event['event'] == 'PROVIDER_DEAD'
    assert event['snapshot']['attempt']['owned_process_live'] is False
    assert _tree(engine._task_dir('task-1')) == before
    assert calls == []
