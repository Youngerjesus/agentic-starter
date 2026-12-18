"""Deterministic provider watch: event-first, read-only replacement for the LLM Watchdog."""
from __future__ import annotations

import json
import os

import pytest

from claude_agy_teamwork.execution_unit import ProcessIdentity, ProcessRecord
from claude_agy_teamwork.provider_watch import watch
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
    from claude_agy_teamwork import cli
    engine, state, canonical, attempt, registry, observer, calls = killed
    monkeypatch.setattr(cli, '_engine', lambda args: engine)
    monkeypatch.setattr('claude_agy_teamwork.provider_watch.time.sleep', lambda _: None)
    assert cli.main(['watch', '--task-id', 'task-1', '--interval-seconds', '0']) == 0
    assert json.loads(capsys.readouterr().out)['event'] == 'PROVIDER_DEAD'
