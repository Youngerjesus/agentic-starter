"""Dispatch-boundary characterization for the native invocation history pilot."""
import json
from types import SimpleNamespace

import pytest

from claude_agy_teamwork import engine, provider_runtime as runtime
from tests.test_agy_model_routing import _executor


@pytest.fixture
def history_dispatch(tmp_path, monkeypatch):
    harness, cwd, calls = _executor(tmp_path, monkeypatch, [])
    config_path = tmp_path / 'task.json'
    config = json.loads(config_path.read_text())
    config.update(task_id='history', scopes=['src'])
    config_path.write_text(json.dumps(config))
    current = SimpleNamespace(round_number=1, revision=7)
    monkeypatch.setattr(harness, '_status_unchecked', lambda _: current)
    evidence = tmp_path / 'provider-evidence'
    evidence.mkdir()

    def save(name, **fields):
        attempt = evidence / name
        attempt.mkdir()
        outcome = dict(execution_mode='native-boost', settled=True, task_id='history',
                       conversation_id='conv', round_number=1, finish=None,
                       native_prior_refs=[])
        outcome.update(fields)
        (attempt / 'outcome.json').write_text(json.dumps(outcome))
        (attempt / 'agy.stdout.ndjson').write_text(name)
        return attempt

    def dispatch():
        return harness._execute_agy('WORK', 'Implement', cwd, 'conv', lambda _: None)

    return harness, cwd, current, calls, save, dispatch


@pytest.mark.parametrize('case,message', [
    ('unfinished', 'interrupted Agy invocation'),
    ('interrupted', 'interrupted native Boost invocation'),
    ('ambiguous', 'ambiguous pending invocation'),
    ('finish', 'existing finish requires recover-finish'),
])
def test_native_history_rejects_unresolved_evidence_before_provider(history_dispatch, case, message):
    _, _, _, calls, save, dispatch = history_dispatch
    first = save('work-first')
    if case == 'unfinished':
        (first / 'outcome.json').unlink()
    elif case == 'interrupted':
        outcome = json.loads((first / 'outcome.json').read_text())
        outcome['settled'] = False
        (first / 'outcome.json').write_text(json.dumps(outcome))
    elif case == 'ambiguous':
        save('work-second')
    else:
        outcome = json.loads((first / 'outcome.json').read_text())
        outcome['finish'] = {'work_summary': 'Complete'}
        (first / 'outcome.json').write_text(json.dumps(outcome))
    with pytest.raises(engine.EngineExecutionError, match=message):
        dispatch()
    assert calls == []


def disposition(reference, **changes):
    value = dict(state='withdrawn', provider_evidence=str(reference), task_id='history',
                 round_number=1, conversation_id='conv', finish_step=99,
                 withdrawn_at='2026-01-02T00:00:00Z', revision=7,
                 candidate_digest='candidate', source_scope_digest='source')
    value.update(changes)
    return value


@pytest.mark.parametrize('changes', [dict(revision=8), dict(revision=True),
    dict(candidate_digest='changed'), dict(source_scope_digest='changed')])
def test_consumed_withdrawal_requires_current_revision_candidate_and_source(history_dispatch, changes):
    _, _, _, calls, save, dispatch = history_dispatch
    attempt = save('work-withdrawn', finish={'work_summary': 'Complete'})
    outcome = json.loads((attempt / 'outcome.json').read_text())
    outcome['finish_disposition'] = disposition(attempt, **changes)
    (attempt / 'outcome.json').write_text(json.dumps(outcome))
    with pytest.raises(engine.EngineExecutionError, match='current revision/candidate/source'):
        dispatch()
    assert calls == []


@pytest.mark.parametrize('changes', [dict(state='accepted'), dict(task_id='other'),
    dict(round_number=2), dict(conversation_id='other'), dict(finish_step=True),
    dict(provider_evidence='/other/work-withdrawn')])
def test_withdrawal_receipt_binding_is_checked_before_provider(history_dispatch, changes):
    _, _, _, calls, save, dispatch = history_dispatch
    attempt = save('work-withdrawn')
    outcome = json.loads((attempt / 'outcome.json').read_text())
    outcome['finish_disposition'] = disposition(attempt, **changes)
    (attempt / 'outcome.json').write_text(json.dumps(outcome))
    with pytest.raises(engine.EngineExecutionError, match='withdrawn finish binding is invalid'):
        dispatch()
    assert calls == []


def test_historical_withdrawal_keeps_original_binding_and_reference_chronology(history_dispatch, monkeypatch):
    _, _, _, calls, save, dispatch = history_dispatch
    old = save('work-old', finish={'work_summary': 'old'})
    old_outcome = json.loads((old / 'outcome.json').read_text())
    old_outcome['finish_disposition'] = disposition(old, revision=1,
        candidate_digest='old-candidate', source_scope_digest='old-source',
        withdrawn_at='2026-01-01T00:00:00Z', finish_step=12)
    (old / 'outcome.json').write_text(json.dumps(old_outcome))
    latest = save('work-latest', native_prior_refs=[str(old)], finish={'work_summary': 'new'})
    latest_outcome = json.loads((latest / 'outcome.json').read_text())
    latest_outcome['finish_disposition'] = disposition(latest)
    (latest / 'outcome.json').write_text(json.dumps(latest_outcome))
    observed = []
    def stop_at_combination(prior, current, **options):
        observed.append((prior, current, options))
        raise RuntimeError('HISTORY_READY')
    monkeypatch.setattr(runtime, 'combine_native_boost_streams', stop_at_combination)
    with pytest.raises(RuntimeError, match='HISTORY_READY'):
        dispatch()
    assert observed == [(['work-old'], 'work-latest', dict(
        withdrawn_finish_steps={0: 12, 1: 99},
        production_epoch_started_at='2026-01-02T00:00:00Z'))]
    assert calls == []


@pytest.mark.parametrize('missing', ['outcome.json', 'agy.stdout.ndjson'])
def test_history_reference_read_failure_preserves_exception_before_escape_check(history_dispatch, missing):
    _, cwd, _, calls, save, dispatch = history_dispatch
    outside = cwd.parent / 'outside' / 'work-escaped'
    outside.mkdir(parents=True)
    (outside / 'outcome.json').write_text('{}')
    (outside / 'agy.stdout.ndjson').write_text('outside')
    (outside / missing).unlink()
    save('work-pending', native_prior_refs=[str(outside)])
    expected = FileNotFoundError if missing == 'outcome.json' else engine.EngineExecutionError
    message = 'outcome.json' if missing == 'outcome.json' else 'escapes this task'
    with pytest.raises(expected, match=message):
        dispatch()
    assert calls == []
