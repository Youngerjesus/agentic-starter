import json
from pathlib import Path

import pytest

from codex_agy_teamwork.provider_runtime import _quota_failure, parse_agy_stream, extract_root_native_finish
from tests.test_provider_runtime_simple import _valid_child_logs, _work_stream, _teamwork_finish, _subagent_event


def review_stream(tmp_path, message=None):
    worker, reviewer = _valid_child_logs(tmp_path)
    path = Path(reviewer.removeprefix('file://'))
    records = [json.loads(line) for line in path.read_text().splitlines()]
    args = records[1]['tool_calls'][0]['args']
    args['Recipient'] = 'conversation-1'
    args['Message'] = message or json.dumps({'role': 'Review Orchestrator', 'verdict': 'PASS', 'unresolved_blockers': [], 'diagnostics': '한' * 3000})
    path.with_name('transcript_full.jsonl').write_text('\n'.join(json.dumps(r) for r in records) + '\n')
    args['Message'] = args['Message'][:2048] + '\n<truncated display>'
    records[1]['truncated_fields'] = ['tool_calls']
    path.write_text('\n'.join(json.dumps(r) for r in records) + '\n')
    return path, _work_stream(_teamwork_finish(), _subagent_event(10, 'Implementation Worker', 'worker-1', worker), _subagent_event(20, 'Review Orchestrator', 'reviewer-1', reviewer))


def engine_attempt(tmp_path, *, algorithm=None):
    from codex_agy_teamwork.engine import SimpleHarnessEngine
    from codex_agy_teamwork.round_state import RoundStateStore
    import shutil
    workspace = tmp_path / 'host'
    (workspace / 'src').mkdir(parents=True)
    (workspace / 'src' / 'value.py').write_text('value = 1\n')
    def project(source, destination, scopes):
        shutil.copytree(source / 'src', destination / 'src')
        return destination
    engine = SimpleHarnessEngine(workspace, projector=project)
    options = {'candidate_identity_algorithm': algorithm} if algorithm is not None else {}
    config = engine.init_task('task', goal='Implement value', scopes=('src',), **options)
    live = Path(config['canonical_workspace_path'])
    store = engine._store('task', 1)
    import hashlib
    store.create(conversation_id='conversation-1', scope_digest=hashlib.sha256(json.dumps(['src'], separators=(',', ':')).encode()).hexdigest(), predecessor_digest=None)
    path, stream = review_stream(tmp_path / 'children', 'PASS. Current candidate has no unresolved findings.')
    evidence = engine._task_dir('task') / 'provider-evidence' / 'work-test'
    evidence.mkdir(parents=True)
    (evidence / 'agy.stdout.ndjson').write_text(stream)
    digest = engine._candidate_digest(live)
    (evidence / 'outcome.json').write_text(json.dumps(dict(conversation_id='conversation-1', candidate_digest=digest, finish_error='format failure')))
    return engine, live, evidence, {}


def test_recover_finish_freezes_existing_candidate_without_provider_rerun(tmp_path):
    engine, live, evidence, d = engine_attempt(tmp_path)
    # Quiescence is covered by the real execution-unit suite; this unit fixture
    # has no launched provider process and exercises the recovery state boundary.
    engine._assert_handoff_quiescent = lambda task, workspace: None
    state = engine.recover_finish('task', provider_evidence=evidence)
    assert state.phase == 'FROZEN'
    assert state.finish.internal_review_completed
    assert Path(state.candidate_path, 'src/value.py').read_text() == 'value = 1\n'


def test_recover_finish_rejects_candidate_change_since_review(tmp_path):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, live, evidence, d = engine_attempt(tmp_path)
    engine._assert_handoff_quiescent = lambda task, workspace: None
    (live / 'src/value.py').write_text('value = 2\n')
    with pytest.raises(EngineExecutionError, match='candidate changed'):
        engine.recover_finish('task', provider_evidence=evidence)


def test_generated_cleanup_keeps_review_valid_when_scoped_source_unchanged(tmp_path):
    engine, live, evidence, d = engine_attempt(tmp_path)
    engine._assert_handoff_quiescent = lambda task, workspace: None
    (live / 'temporary-report.txt').write_text('generated report')
    original_digest = engine._candidate_digest(live)
    outcome = dict(conversation_id='conversation-1', candidate_digest=original_digest,
                   source_scope_digest=engine._source_scope_digest(live, ('src',)), finish_error='format')
    (evidence / 'outcome.json').write_text(json.dumps(outcome))
    d['candidate_digest'] = original_digest
    (live / 'temporary-report.txt').unlink()
    state = engine.recover_finish('task', provider_evidence=evidence)
    assert state.phase == 'FROZEN'
    # Out-of-scope generated entries were never part of the candidate identity.
    assert state.candidate_digest == original_digest


def test_source_change_is_rejected_even_with_scoped_completion_binding(tmp_path):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, live, evidence, d = engine_attempt(tmp_path)
    engine._assert_handoff_quiescent = lambda task, workspace: None
    outcome = json.loads((evidence / 'outcome.json').read_text())
    outcome['source_scope_digest'] = engine._source_scope_digest(live, ('src',))
    (evidence / 'outcome.json').write_text(json.dumps(outcome))
    (live / 'src/value.py').write_text('value = 2\n')
    with pytest.raises(EngineExecutionError, match='candidate changed'):
        engine.recover_finish('task', provider_evidence=evidence)


def test_settled_provider_outcome_survives_strict_candidate_capture_failure(tmp_path, monkeypatch):
    from codex_agy_teamwork import engine as module
    from codex_agy_teamwork.provider_runtime import AgyProcessResult
    from codex_agy_teamwork.security import CandidateIdentityError
    engine, live, _evidence, _d = engine_attempt(tmp_path)
    _, stream = review_stream(tmp_path / 'settled-children')
    records = [json.loads(line) for line in stream.splitlines()]
    records[0]["init"] = {"expanded_commands": [{"name": "boost", "type": "system"}]}
    records[-1]["result"]["structured_output"].pop("teamwork")
    parent = tmp_path / 'settled-children/conversation-1/.system_generated/logs/transcript_full.jsonl'
    raw = [json.loads(line) for line in parent.read_text().splitlines()]
    raw[0]['tool_calls'][0]['args'].pop('teamwork')
    parent.write_text('\n'.join(map(json.dumps,raw)))
    stream = "\n".join(json.dumps(record) for record in records)
    finish, _ = parse_agy_stream(stream, native_boost=True)
    def settled(argv, *, evidence_root, **kwargs):
        evidence_root.mkdir(parents=True, exist_ok=True)
        (evidence_root / 'agy.stdout.ndjson').write_text(stream)
        (live / '.ios').mkdir()
        module.os.mkfifo(live / '.ios' / 'Flutter')
        return AgyProcessResult('conversation-1', finish, None)
    monkeypatch.setattr(module.shutil, 'which', lambda _: '/fixture/agy')
    monkeypatch.setattr(module, 'run_agy_process', settled)
    with pytest.raises(CandidateIdentityError):
        engine._execute_agy('WORK', 'Produce', live, 'conversation-1', lambda _: None)
    records = list((live.parent / 'provider-evidence').glob('work-*/outcome.json'))
    records.remove(_evidence / 'outcome.json')
    assert len(records) == 1
    outcome = json.loads(records[0].read_text())
    assert outcome['candidate_digest'] is None
    assert outcome['candidate_capture_error']
    assert outcome['source_scope_digest'] == engine._source_scope_digest(live, ('src',))
    assert outcome['finish']['internal_review_completed'] is True
    assert outcome['conversation_id'] == 'conversation-1'
    assert outcome['task_id'] == 'task' and outcome['round_number'] == 1
    assert engine.status('task').phase == 'PRODUCING'
    # The fixture's explicit generated relocation leaves scoped source intact.
    (live / '.ios/Flutter').unlink(); (live / '.ios').rmdir()
    engine._assert_handoff_quiescent = lambda *args: None
    recovered = engine.recover_finish('task', provider_evidence=records[0].parent,
        root_recovery_exception=True, current_candidate_review=current_review(engine, live))
    assert recovered.phase == 'REVIEWED'


def current_review(engine, live, *, findings=False):
    from tests.review_fixtures import codex_pass, codex_findings
    from codex_agy_teamwork.current_checkpoint import requirements_digest
    digest = engine._candidate_digest(live)
    review = codex_findings(dict(finding_id='F-current', status='NEW', severity='major',
        description='Current candidate still misses an accepted behavior',
        evidence_refs=['src/value.py:1']), candidate_digest=digest) if findings else codex_pass(candidate_digest=digest)
    review['current_confirmation'] = dict(round_number=1,
        requirements_digest=requirements_digest(engine._config('task'), live),
        check_ids=[], confirmed_case_ids=[], full_requirements_review=True)
    return review


def exception_attempt(tmp_path, *, findings=False):
    engine, live, evidence, _d = engine_attempt(tmp_path)
    _, stream = review_stream(tmp_path / 'actual-pass')
    (evidence / 'agy.stdout.ndjson').write_text(stream)
    (evidence / 'outcome.json').unlink()
    engine._assert_handoff_quiescent = lambda task, workspace: None
    return engine, live, evidence, current_review(engine, live, findings=findings)


def root_native_finish_stream(tmp_path):
    """A current original finish with actual terminal child and bound raw ACK."""
    from tests.test_native_boost import _native_stream
    records = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    payload = dict(work_summary='Current repair completed', tests_run=['focused checks'],
        repair_evidence=['current result delivered'], internal_review_completed=True,
        unresolved_blockers=[])
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    raw = [json.loads(line) for line in parent.read_text().splitlines()]
    raw[0]['tool_calls'][0]['args'] = payload
    parent.write_text('\n'.join(map(json.dumps,raw)))
    records[-1]['result'].update(status='ERROR', error='API error (attempt 1): UNAVAILABLE',structured_output=payload)
    return records,parent


def test_root_native_finish_extracts_exact_acknowledged_current_payload(tmp_path):
    records, _parent = root_native_finish_stream(tmp_path)
    stream = '\n'.join(json.dumps(record) for record in records)
    parse_agy_stream(stream, native_boost=True)
    finish, conversation = extract_root_native_finish(stream)
    assert conversation == 'conversation-1'
    assert list(finish.repair_evidence) == ['current result delivered']


@pytest.mark.parametrize('mutation', ['no-finish', 'no-ack', 'wrong-payload', 'wrong-conversation', 'naked-result'])
def test_root_native_finish_rejects_unbound_terminal(tmp_path, mutation):
    records, parent = root_native_finish_stream(tmp_path)
    transcript = [json.loads(line) for line in parent.read_text().splitlines()]
    if mutation == 'no-finish': records.pop(-2)
    elif mutation == 'no-ack': transcript.pop()
    elif mutation == 'wrong-payload': transcript[0]['tool_calls'][0]['args']['work_summary'] = 'different'
    elif mutation == 'wrong-conversation': records[-1]['result']['conversation_id'] = 'other'
    elif mutation == 'naked-result': records.pop(-2); transcript.clear()
    parent.write_text('\n'.join(json.dumps(record) for record in transcript) + '\n')
    with pytest.raises(ValueError):
        extract_root_native_finish('\n'.join(json.dumps(record) for record in records))


@pytest.mark.parametrize('mutation', ['unknown', 'old-finish'])
def test_root_native_finish_requires_current_settlement_and_finish(tmp_path, mutation):
    records, parent = root_native_finish_stream(tmp_path)
    if mutation == 'unknown':
        records[-2]['step_update']['state'] = 'UNKNOWN'
    else:
        transcript = [json.loads(line) for line in parent.read_text().splitlines()]
        prior = [dict(record, step_index=index) for index, record in enumerate(transcript)]
        parent.write_text('\n'.join(json.dumps(record) for record in prior + transcript) + '\n')
        records[-2]['step_update']['step_index'] = 1
    with pytest.raises(ValueError):
        extract_root_native_finish('\n'.join(json.dumps(record) for record in records))


def test_root_native_finish_preserves_report_with_parent_work_after_ack(tmp_path):
    records, parent = root_native_finish_stream(tmp_path)
    transcript = [json.loads(line) for line in parent.read_text().splitlines()]
    transcript.extend([
        dict(step_index=6, source='MODEL', type='PLANNER_RESPONSE', status='DONE',
            created_at='2026-10-07T03:52:10Z', tool_calls=[dict(name='run_command', args={'Command': 'echo ongoing'})]),
        dict(step_index=7, source='MODEL', type='GENERIC', status='RUNNING',
            created_at='2026-10-07T03:52:11Z', content='still running'),
    ])
    parent.write_text('\n'.join(json.dumps(record) for record in transcript) + '\n')
    finish, conversation = extract_root_native_finish('\n'.join(json.dumps(record) for record in records))
    assert conversation == 'conversation-1' and finish.work_summary == 'Current repair completed'


def test_root_native_finish_allows_no_tool_terminal_cleanup(tmp_path):
    records, parent = root_native_finish_stream(tmp_path)
    transcript = [json.loads(line) for line in parent.read_text().splitlines()]
    transcript.append(dict(step_index=100, source='SYSTEM_SDK', type='SYSTEM_MESSAGE',
        status='DONE', created_at='2026-10-07T03:52:10Z', content='provider transport closed'))
    parent.write_text('\n'.join(json.dumps(record) for record in transcript) + '\n')
    finish, conversation = extract_root_native_finish('\n'.join(json.dumps(record) for record in records))
    assert conversation == 'conversation-1' and finish.internal_review_completed


def root_native_recovery_attempt(tmp_path):
    engine, live, evidence, _ = engine_attempt(tmp_path)
    records, _parent = root_native_finish_stream(tmp_path)
    (evidence / 'agy.stdout.ndjson').write_text('\n'.join(json.dumps(record) for record in records))
    outcome_path = evidence / 'outcome.json'
    outcome = json.loads(outcome_path.read_text())
    outcome.update(execution_mode='native-boost', settled=True, finish=None,
        native_prior_refs=[])
    outcome_path.write_text(json.dumps(outcome))
    engine._assert_handoff_quiescent = lambda *args: None
    return engine, live, evidence, current_review(engine, live)


def test_root_current_review_recovers_only_acknowledged_native_finish(tmp_path):
    engine, live, evidence, review = root_native_recovery_attempt(tmp_path)
    state = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review)
    assert state.phase == 'REVIEWED'
    assert state.finish.repair_evidence == ('current result delivered',)
    assert state.candidate_digest == engine._candidate_digest(live)


@pytest.mark.parametrize('mutation', ['review', 'source', 'requirements',
    'conversation', 'unsettled', 'prior', 'quiescence'])
def test_root_native_recovery_keeps_current_guards(tmp_path, mutation):
    engine, live, evidence, review = root_native_recovery_attempt(tmp_path)
    kwargs = dict(root_recovery_exception=True, current_candidate_review=review)
    outcome_path = evidence / 'outcome.json'
    outcome = json.loads(outcome_path.read_text())
    if mutation == 'no-root': kwargs = {}
    elif mutation == 'review': review['disposition'] = 'NON_SUCCESS'
    elif mutation == 'source': (live / 'src/value.py').write_text('changed')
    elif mutation == 'requirements': review['current_confirmation']['requirements_digest'] = 'a' * 64
    elif mutation == 'conversation': outcome['conversation_id'] = 'other'
    elif mutation == 'unsettled': outcome['settled'] = False
    elif mutation == 'mode': outcome['execution_mode'] = 'plain'
    elif mutation == 'prior': outcome['native_prior_refs'] = ['old']
    elif mutation == 'stream-override':
        selected = evidence / 'override.ndjson'
        selected.write_bytes((evidence / 'agy.stdout.ndjson').read_bytes())
        kwargs['provider_stream'] = selected
    elif mutation == 'quiescence':
        from codex_agy_teamwork.engine import EngineExecutionError
        def active(*_args): raise EngineExecutionError('active owned work')
        engine._assert_handoff_quiescent = active
    outcome_path.write_text(json.dumps(outcome))
    from codex_agy_teamwork.engine import EngineExecutionError
    with pytest.raises((ValueError, EngineExecutionError)):
        engine.recover_finish('task', provider_evidence=evidence, **kwargs)


@pytest.mark.parametrize('findings', [False, True])
def test_root_current_review_exception_recovers_missing_binding_and_imports_review(tmp_path, findings):
    engine, live, evidence, review = exception_attempt(tmp_path, findings=findings)
    engine.agy_executor = lambda *args: pytest.fail('Recovery must not rerun provider')
    state = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review)
    assert state.phase == 'REVIEWED'
    assert state.finish.internal_review_completed
    assert state.candidate_digest == engine._candidate_digest(live)
    assert engine._store('task', 1).review_findings() == tuple(review['findings'])
    again = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review)
    assert again == state


@pytest.mark.parametrize('findings', [False, True])
def test_root_current_review_exception_recovers_changed_historical_binding(tmp_path, findings):
    engine, live, evidence, _disposition = engine_attempt(tmp_path)
    reviewer_path, stream = review_stream(tmp_path / 'actual-current-pass')
    (evidence / 'agy.stdout.ndjson').write_text(stream)
    (live / 'generated-report.txt').write_text('generated')
    outcome = json.loads((evidence / 'outcome.json').read_text())
    outcome['candidate_digest'] = engine._candidate_digest(live)
    outcome['source_scope_digest'] = engine._source_scope_digest(live, ('src',))
    (evidence / 'outcome.json').write_text(json.dumps(outcome))
    original_outcome = (evidence / 'outcome.json').read_bytes()
    (live / 'generated-report.txt').unlink()
    review = current_review(engine, live, findings=findings)
    engine._assert_handoff_quiescent = lambda *args: None
    state = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review)
    assert state.phase == 'REVIEWED'
    assert engine._store('task', 1).review_findings() == tuple(review['findings'])
    assert (evidence / 'outcome.json').read_bytes() == original_outcome


@pytest.mark.parametrize('binding', ['nonnull', 'null'])
@pytest.mark.parametrize('findings', [False, True])
@pytest.mark.parametrize('algorithm', ['codex-agy-candidate-v1', 'codex-agy-candidate-v2-pyc'])
def test_generated_relocation_then_current_review_recovery_composes(tmp_path, binding, findings, algorithm):
    engine, live, evidence, _ = engine_attempt(tmp_path, algorithm=algorithm)
    reviewer_path, stream = review_stream(tmp_path / 'composition-review')
    (evidence / 'agy.stdout.ndjson').write_text(stream)
    generated = live / 'src/generated.sh'
    generated.write_text('generated source-like artifact')
    paths = ['src/generated.sh']
    if binding == 'null':
        external = tmp_path / 'external-private'; external.write_text('must stay private')
        (live / 'src/external-link').symlink_to(external)
        paths.append('src/external-link')
    outcome = json.loads((evidence / 'outcome.json').read_text())
    outcome['candidate_digest'] = engine._candidate_digest(live) if binding == 'nonnull' else None
    outcome['source_scope_digest'] = engine._source_scope_digest(live, ('src',))
    (evidence / 'outcome.json').write_text(json.dumps(outcome))
    original_outcome = (evidence / 'outcome.json').read_bytes()
    engine._assert_handoff_quiescent = lambda *args: None
    state = engine.status('task')
    moved = engine.recover_generated('task', paths=tuple(paths), expected_round=state.round_number,
        expected_revision=state.revision, provider_generated_confirmed=True,
        root_recovery_exception=True)
    assert moved['recovered_paths'] == paths
    destination = Path(moved['destination'])
    assert (destination / 'src/generated.sh').read_text() == 'generated source-like artifact'
    if binding == 'null':
        assert (destination / 'src/external-link').is_symlink()
        assert external.read_text() == 'must stay private'
    review = current_review(engine, live, findings=findings)
    result = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review)
    assert result.phase == 'REVIEWED'
    assert engine._store('task', 1).review_findings() == tuple(review['findings'])
    assert (evidence / 'outcome.json').read_bytes() == original_outcome


@pytest.mark.parametrize('mutation', ['protected', 'host-drift', 'host-link', 'missing-root', 'missing-confirmation'])
def test_root_generated_recovery_rejects_unsafe_inputs_without_partial_move(tmp_path, mutation):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, live, _evidence, _ = engine_attempt(tmp_path)
    generated = live / 'src/generated.sh'; generated.write_text('generated')
    engine._assert_handoff_quiescent = lambda *args: None
    state = engine.status('task')
    paths = ('src/generated.sh', 'src/value.py') if mutation == 'protected' else ('src/generated.sh',)
    kwargs = dict(paths=paths, expected_round=state.round_number,
        expected_revision=state.revision, provider_generated_confirmed=True,
        root_recovery_exception=True)
    if mutation == 'host-drift':
        (engine.workspace / 'src/value.py').write_text('host changed')
    elif mutation == 'host-link':
        (engine.workspace / 'src/linked').symlink_to(tmp_path / 'elsewhere')
    elif mutation == 'missing-root':
        kwargs['root_recovery_exception'] = False
    elif mutation == 'missing-confirmation':
        kwargs['provider_generated_confirmed'] = False
    with pytest.raises(EngineExecutionError):
        engine.recover_generated('task', **kwargs)
    assert generated.read_text() == 'generated'
    assert not (live.parent / 'recovered-generated').exists()


@pytest.mark.parametrize('mutation', ['digest', 'requirements', 'round', 'inspection', 'non-success', 'scope', 'conversation', 'missing-parent-finish', 'terminal'])
def test_current_review_exception_rejects_invalid_bindings_and_provider_evidence(tmp_path, mutation):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, live, evidence, review = exception_attempt(tmp_path)
    if mutation == 'digest': review['candidate_digest'] = 'b' * 64
    elif mutation == 'requirements': review['current_confirmation']['requirements_digest'] = 'b' * 64
    elif mutation == 'round': review['current_confirmation']['round_number'] = 2
    elif mutation == 'inspection': review['current_confirmation']['full_requirements_review'] = False
    elif mutation == 'non-success': review['disposition'] = 'NON_SUCCESS'
    elif mutation == 'scope':
        config = engine._config('task'); config['scopes'] = ['src/value.py']
        (live.parent / 'task.json').write_text(json.dumps(config))
    elif mutation == 'missing-parent-finish':
        path = evidence/'agy.stdout.ndjson'
        records = [json.loads(line) for line in path.read_text().splitlines()]
        records = [record for record in records if record.get('step_update',{}).get('step_type') != 'finish']
        path.write_text('\n'.join(map(json.dumps,records)))
    else:
        records = [json.loads(line) for line in (evidence / 'agy.stdout.ndjson').read_text().splitlines()]
        if mutation == 'conversation': records[0]['conversation_id'] = 'stale-conversation'
        else: records[-1]['result']['status'] = 'ERROR'
        (evidence / 'agy.stdout.ndjson').write_text('\n'.join(json.dumps(record) for record in records))
    with pytest.raises((EngineExecutionError, ValueError, OSError)):
        engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review)
    assert engine.status('task').phase == 'PRODUCING'


def test_exception_requires_both_root_flag_and_current_review_and_rejects_provider(tmp_path, monkeypatch):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, live, evidence, review = exception_attempt(tmp_path)
    for kwargs in ({}, {'root_recovery_exception': True}, {'current_candidate_review': review}):
        with pytest.raises(EngineExecutionError):
            engine.recover_finish('task', provider_evidence=evidence, **kwargs)
    monkeypatch.setenv('CODEX_AGY_PROVIDER_CONTEXT', '1')
    with pytest.raises(EngineExecutionError, match='provider invocation'):
        engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review)


def test_general_recovery_identical_frozen_replay_is_noop(tmp_path):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, _live, evidence, d = engine_attempt(tmp_path)
    engine._assert_handoff_quiescent = lambda *args: None
    initial = engine.recover_finish('task', provider_evidence=evidence)
    state_bytes = engine._store('task', 1).state_path.read_bytes()
    replay = engine.recover_finish('task', provider_evidence=evidence)
    assert replay == initial
    assert engine._store('task', 1).state_path.read_bytes() == state_bytes


@pytest.mark.parametrize('after_commit', [False, True])
def test_exception_publication_is_atomic_and_exactly_replayable_after_interruption(tmp_path, monkeypatch, after_commit):
    from codex_agy_teamwork.round_state import RoundStateStore
    engine, _live, evidence, review = exception_attempt(tmp_path, findings=True)
    original = RoundStateStore._write_state
    def interrupted(store, state):
        if after_commit: original(store, state)
        raise OSError('injected state publication interruption')
    monkeypatch.setattr(RoundStateStore, '_write_state', interrupted)
    with pytest.raises(OSError):
        engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review)
    interim = engine.status('task')
    published = list((engine._store('task', 1).round_dir / 'snapshots').glob('snapshot-*'))
    assert len(published) == 1
    assert interim.phase == ('REVIEWED' if after_commit else 'PRODUCING')
    if not after_commit:
        assert interim.finish is None and interim.candidate_path is None and interim.codex_review_ref is None
    monkeypatch.setattr(RoundStateStore, '_write_state', original)
    final = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review)
    assert final.phase == 'REVIEWED'
    assert Path(final.candidate_path) == published[0]
    assert list(published[0].parent.glob('snapshot-*')) == published
    assert engine._store('task', 1).review_findings() == tuple(review['findings'])
    if after_commit: assert final == interim


def test_interrupted_recovery_cannot_overwrite_retained_findings(tmp_path, monkeypatch):
    from codex_agy_teamwork.round_state import RoundStateStore, RoundStateError
    engine, live, evidence, review = exception_attempt(tmp_path, findings=True)
    original = RoundStateStore._write_state
    monkeypatch.setattr(RoundStateStore, '_write_state', lambda *_: (_ for _ in ()).throw(OSError('interruption')))
    with pytest.raises(OSError):
        engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review)
    retained = engine._store('task', 1).round_dir / 'codex-review.json'
    before = retained.read_bytes()
    monkeypatch.setattr(RoundStateStore, '_write_state', original)
    with pytest.raises(RoundStateError, match='retained'):
        engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=current_review(engine, live))
    assert retained.read_bytes() == before
    assert engine.status('task').phase == 'PRODUCING'


def test_current_exception_preserves_strict_generated_link_gate(tmp_path):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, live, evidence, review = exception_attempt(tmp_path)
    (live / '.ios').mkdir(); (live / '.ios/Flutter').symlink_to(tmp_path / 'sdk')
    with pytest.raises(EngineExecutionError):
        engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review)


def test_current_recovery_does_not_replace_prior_checkpoint_history(tmp_path):
    engine, live, evidence, review = exception_attempt(tmp_path)
    store = engine._store('task', 1)
    store.install_latest_basis(store.load(), {'requirements_digest': review['current_confirmation']['requirements_digest']})
    prior = store.round_dir / 'codex-review-old.json'
    old_review = json.loads(json.dumps(review))
    old_review['current_confirmation']['requirements_digest'] = 'c' * 64
    prior.write_text(json.dumps(old_review)); before = prior.read_bytes()
    snapshot, digest = engine._publish_snapshot(live, store.round_dir / 'snapshots', ('src',), identity_root='candidate')
    finish, conversation = parse_agy_stream((evidence / 'agy.stdout.ndjson').read_text(), require_teamwork=True)
    state = store.recover_submission(candidate_digest=digest, candidate_path=str(snapshot),
        conversation_id=conversation, finish=finish, review=review)
    assert state.codex_review_ref.path != prior.name
    assert state.codex_review_ref.path != 'codex-review.json'
    assert prior.read_bytes() == before


def test_exception_recovery_keeps_current_quiescence_gate(tmp_path):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, _live, evidence, review = exception_attempt(tmp_path)
    def unproven(*args): raise EngineExecutionError('current quiescence unproven')
    engine._assert_handoff_quiescent = unproven
    with pytest.raises(EngineExecutionError, match='quiescence'):
        engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review)


@pytest.mark.parametrize('field,value', [('task_id', 'other-task'), ('round_number', 2), ('conversation_id', 'stale'), ('settled', False)])
def test_available_outcome_metadata_must_match_current_recovery(tmp_path, field, value):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, _live, evidence, review = exception_attempt(tmp_path)
    outcome = dict(task_id='task', round_number=1, conversation_id='conversation-1', settled=True, candidate_digest=None)
    outcome[field] = value
    (evidence / 'outcome.json').write_text(json.dumps(outcome))
    with pytest.raises(EngineExecutionError):
        engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review)


def test_cli_exposes_explicit_root_exception_with_current_review():
    from codex_agy_teamwork.cli import build_parser
    args = build_parser().parse_args(['recover-finish', '--task-id', 'task', '--provider-evidence', '/tmp/work-fixture',
        '--root-recovery-exception', '--current-candidate-review', '/tmp/current-review.json',
        '--provider-stream', '/tmp/work-fixture/agy.sanitized.ndjson'])
    assert args.root_recovery_exception is True and args.current_candidate_review == '/tmp/current-review.json'
    assert args.provider_stream == '/tmp/work-fixture/agy.sanitized.ndjson'


def test_root_stream_override_uses_plain_sanitized_derivative_preserving_original(tmp_path):
    engine, _live, evidence, review = exception_attempt(tmp_path, findings=True)
    original = evidence / 'agy.stdout.ndjson'
    derivative = evidence / 'agy.sanitized.ndjson'
    derivative.write_bytes(original.read_bytes())
    original.write_text('! original damaged redacted record\n')
    before = original.read_bytes()
    state = engine.recover_finish('task', provider_evidence=evidence,
        root_recovery_exception=True, current_candidate_review=review, provider_stream=derivative)
    assert state.phase == 'REVIEWED'
    assert engine._store('task', 1).review_findings() == tuple(review['findings'])
    assert original.read_bytes() == before


@pytest.mark.parametrize('kind', ['outside', 'directory', 'symlink', 'non-exception', 'missing-parent-finish', 'stale-conversation'])
def test_provider_stream_override_preserves_path_and_original_provider_gates(tmp_path, kind):
    from codex_agy_teamwork.engine import EngineExecutionError
    engine, _live, evidence, review = exception_attempt(tmp_path)
    derivative = evidence / 'agy.sanitized.ndjson'
    derivative.write_bytes((evidence / 'agy.stdout.ndjson').read_bytes())
    kwargs = dict(root_recovery_exception=True, current_candidate_review=review)
    if kind == 'outside':
        derivative = tmp_path / 'outside.ndjson'; derivative.write_bytes((evidence / 'agy.stdout.ndjson').read_bytes())
    elif kind == 'directory': derivative = evidence
    elif kind == 'symlink':
        derivative.unlink(); derivative.symlink_to(evidence / 'agy.stdout.ndjson')
    elif kind == 'non-exception': kwargs = {}
    elif kind == 'missing-parent-finish':
        records = [json.loads(line) for line in derivative.read_text().splitlines()]
        records = [record for record in records if record.get('step_update',{}).get('step_type') != 'finish']
        derivative.write_text('\n'.join(map(json.dumps,records)))
    else:
        records = [json.loads(line) for line in derivative.read_text().splitlines()]
        records[0]['conversation_id'] = 'stale'
        derivative.write_text('\n'.join(json.dumps(record) for record in records))
    with pytest.raises((EngineExecutionError, ValueError, OSError)):
        engine.recover_finish('task', provider_evidence=evidence, provider_stream=derivative, **kwargs)
    assert engine.status('task').phase == 'PRODUCING'


@pytest.mark.parametrize('mutation', ['unsealed', 'live-drift'])
def test_retained_snapshot_reuse_requires_sealing_and_stable_live_candidate(tmp_path, mutation):
    from codex_agy_teamwork.engine import EngineExecutionError
    from codex_agy_teamwork.security import CandidateIdentityError
    engine, live, evidence, review = exception_attempt(tmp_path)
    store = engine._store('task', 1)
    snapshot, _ = engine._publish_snapshot(live, store.round_dir / 'snapshots', ('src',), identity_root='candidate')
    if mutation == 'unsealed':
        (snapshot / 'src/value.py').chmod(0o600)
    else:
        original = engine._candidate_digest
        def drift(path):
            digest = original(path)
            if path == snapshot: (live / 'src/value.py').write_text('value = 2\n')
            return digest
        engine._candidate_digest = drift
    if mutation == 'unsealed':
        held = engine.recover_finish('task', provider_evidence=evidence,
            root_recovery_exception=True, current_candidate_review=review)
        assert held.phase == 'PRODUCING'
        assert engine._config('task')['safety_warning']['warnings']
    else:
        with pytest.raises((EngineExecutionError, CandidateIdentityError)):
            engine.recover_finish('task', provider_evidence=evidence,
                root_recovery_exception=True, current_candidate_review=review)
    assert engine.status('task').phase == 'PRODUCING'

@pytest.mark.parametrize('fault', ['readonly', 'snapshot'])
@pytest.mark.parametrize('previous_warning', [False, True])
def test_finish_recovery_tail_snapshot_warning_preserves_raw_finish_and_waits_for_to(tmp_path, monkeypatch, fault, previous_warning):
    from codex_agy_teamwork import engine as module
    from tests.review_fixtures import codex_pass
    engine, live, evidence, disposition_record = engine_attempt(tmp_path)
    engine._assert_handoff_quiescent = lambda *_: None
    if previous_warning:
        engine._record_warning('task', ['host drift before finish recovery'], engine.status('task'))
        engine.resolve_safety_warning('task', decision='recover', reason='recover original settled finish evidence')
    original = module.require_tree_read_only
    observations = []
    def observed(root):
        observations.append(root)
        if len(observations) == 2:
            if fault == 'readonly':
                raise module.SecurityError('read-only guarantee lost after publication')
            engine._make_owner_writable(root)
            (root / 'src' / 'value.py').write_text('changed selected snapshot\n')
        return original(root) if fault == 'readonly' or len(observations) != 2 else None
    monkeypatch.setattr(module, 'require_tree_read_only', observed)
    stream_before = (evidence / 'agy.stdout.ndjson').read_bytes()
    outcome_before = (evidence / 'outcome.json').read_bytes()
    held = engine.recover_finish('task', provider_evidence=evidence)
    assert held.phase == 'FROZEN' and held.finish.internal_review_completed
    warning = engine._config('task')['safety_warning']
    assert warning['finish']['work_summary'] == held.finish.work_summary
    assert warning['candidate_digest'] == engine._candidate_digest(Path(held.candidate_path))
    with pytest.raises(module.EngineExecutionError, match='TO'):
        engine.import_review('task', review=codex_pass(candidate_digest=warning['candidate_digest']))
    chosen = engine.resolve_safety_warning('task', decision='continue', reason='inspected actual selected snapshot and settled finish')
    assert chosen.phase == 'FROZEN' and chosen.finish == held.finish
    assert chosen.candidate_digest == warning['candidate_digest']
    assert engine.import_review('task', review=codex_pass(candidate_digest=chosen.candidate_digest)).phase == 'REVIEWED'
    assert (evidence / 'agy.stdout.ndjson').read_bytes() == stream_before
    assert (evidence / 'outcome.json').read_bytes() == outcome_before


@pytest.mark.lifecycle
@pytest.mark.parametrize('operation_status', [None, 'ACKED'])
@pytest.mark.parametrize('entry', ['resume', 'recover'])
def test_frozen_without_finish_recovers_original_report_without_finalizer(tmp_path, monkeypatch, record_property, operation_status, entry):
    import time
    from dataclasses import replace
    from codex_agy_teamwork.round_state import OperationState
    engine, live, evidence, calls = _launched_current_completion(tmp_path, monkeypatch, publication_fault=True, current_child_timestamps=True)
    outcome = json.loads((evidence / 'outcome.json').read_text())
    closure = json.loads((evidence / 'execution-unit/execution-unit-closure.json').read_text())
    store = engine._store('task', 1)
    snapshot, digest = engine._publish_snapshot(live, store.round_dir / 'snapshots', ('src',), identity_root='candidate')
    store.freeze(candidate_digest=digest, candidate_path=str(snapshot), conversation_id='conversation-1')
    # Reproduce persisted migration states after a genuine acquired completion;
    # this seeding changes only the historical state, never provider authority.
    if operation_status:
        store._write_state(replace(store.load(), active_operation=OperationState(
            kind='FINALIZE_ONLY', status=operation_status, attempt_id='original-finalizer')))
    assert store.load().finish is None
    before = (evidence / 'agy.stdout.ndjson').read_bytes()
    start = time.monotonic()
    result = engine.run('task') if entry == 'resume' else engine.recover_finish('task', provider_evidence=evidence)
    end = time.monotonic()
    assert result.phase == 'FROZEN'
    assert result.finish == engine._restore_finish(outcome['finish'])
    assert result.active_operation is None
    assert result.candidate_path == str(snapshot)
    assert result.candidate_digest == digest == outcome['candidate_digest']
    assert calls.read_text().splitlines() == ['dispatch']
    assert (evidence / 'agy.stdout.ndjson').read_bytes() == before
    assert closure['quiescent'] is True
    from datetime import datetime
    child_records = [json.loads(line) for line in engine.fixture_child.read_text().splitlines()]
    stamps = [datetime.fromisoformat(record['created_at']) for record in child_records]
    assert datetime.fromisoformat(outcome['invocation_started_at']) <= min(stamps) <= max(stamps) <= datetime.fromisoformat(outcome['finish_ack_time'])
    record_property('080_named_endpoint', json.dumps(dict(
        case='missing-finish-' + str(operation_status) + '-' + entry,
        evidence=str(evidence), expected='FROZEN', observed=result.phase,
        finish_ack_time=outcome['finish_ack_time'], candidate_digest=digest,
        operation_start=start, operation_end=end, closure=closure,
        provider_dispatches=1)))


def _launched_current_completion(tmp_path, monkeypatch, *, partial_original=False, publication_fault=False, current_child_timestamps=False):
    """External provider fixture; every harness and OS execution boundary remains real."""
    import shutil
    from urllib.parse import unquote, urlparse
    from tests.test_native_boost import _native_stream
    from tests.test_provider_runtime_simple import _current_parent_finish_script
    from codex_agy_teamwork import engine as module
    engine, live, old, _ = engine_attempt(tmp_path)
    shutil.rmtree(old)
    stream = _native_stream(tmp_path / 'current-provider')
    records = [json.loads(line) for line in stream.splitlines()]
    uri = next(child['log_uri'] for record in records
               for child in record.get('step_update', {}).get('subagent_info', {}).get('subagents', []))
    parent = Path(unquote(urlparse(uri).path)).parents[3] / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    calls = tmp_path / 'provider-dispatches'
    backup = tmp_path / 'complete-original.jsonl'
    engine.fixture_original = parent
    engine.fixture_original_backup = backup
    engine.fixture_child = Path(unquote(urlparse(uri).path))
    child_stamp_script = (
        'from datetime import datetime,timezone\n'
        + f'child=Path({str(engine.fixture_child)!r})\n'
        + "records=[json.loads(line) for line in child.read_text().splitlines()]\n"
        + "for record in records:record['created_at']=datetime.now(timezone.utc).isoformat()\n"
        + "child.write_text('\\n'.join(map(json.dumps,records)))\n"
    ) if current_child_timestamps else ''
    executable = tmp_path / 'current-agy'
    executable.write_text('#!/usr/bin/env python3\nimport json,sys\nfrom pathlib import Path\n'
        + child_stamp_script + _current_parent_finish_script(parent)
        + (f'Path({str(backup)!r}).write_bytes(Path({str(parent)!r}).read_bytes())\nPath({str(parent)!r}).write_bytes(Path({str(parent)!r}).read_bytes()[:-20])\n' if partial_original else '')
        + 'with Path(' + repr(str(calls)) + ').open("a") as f: f.write("dispatch\\n")\n'
        + 'print(' + repr(stream) + ')\n')
    executable.chmod(0o755)
    monkeypatch.setattr(module.shutil, 'which', lambda _: str(executable))
    original_save = engine._atomic_json
    if publication_fault:
        original_publish = engine._publish_snapshot
        monkeypatch.setattr(engine, '_publish_snapshot', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('candidate publication unavailable')))
        with pytest.raises(OSError, match='candidate publication'):
            engine.run('task')
        monkeypatch.setattr(engine, '_publish_snapshot', original_publish)
    else:
        def fail_settlement(path, value):
            if path.name == 'outcome.json' and value.get('settled') is True:
                raise OSError('settled outcome destination unavailable')
            return original_save(path, value)
        monkeypatch.setattr(engine, '_atomic_json', fail_settlement)
        with pytest.raises(OSError, match='settled outcome'):
            engine.run('task')
    evidence = next((live.parent / 'provider-evidence').glob('work-*'))
    assert (json.loads((evidence / 'outcome.json').read_text())['finish'] is not None) is (not partial_original)
    assert json.loads((evidence / 'execution-unit/execution-unit-closure.json').read_text())['quiescent'] is True
    return engine, live, evidence, calls


def _recovery_cli(engine, evidence, command='recover-finish'):
    import os
    import sys
    root = Path(__file__).resolve().parents[1] / 'scripts'
    argv = [sys.executable, '-m', 'codex_agy_teamwork.cli', '--workspace', str(engine.workspace), command, '--task-id', 'task']
    if command == 'recover-finish': argv += ['--provider-evidence', str(evidence)]
    return argv, {**os.environ, 'PYTHONPATH': str(root)}


@pytest.mark.lifecycle
@pytest.mark.parametrize('fault', ['snapshot-postcheck', 'warning-clear'])
@pytest.mark.parametrize('authority', ['general', 'root'])
def test_general_recovery_own_postcommit_failure_reenters_in_fresh_cli(tmp_path, monkeypatch, fault, authority):
    import subprocess
    import time
    from codex_agy_teamwork import engine as module
    engine, live, evidence, calls = _launched_current_completion(tmp_path, monkeypatch)
    recovery_options = dict(root_recovery_exception=True, current_candidate_review=current_review(engine, live)) if authority == 'root' else {}
    expected_phase = 'REVIEWED' if authority == 'root' else 'FROZEN'
    if fault == 'snapshot-postcheck':
        original = engine._candidate_digest
        def fail_postcheck(path):
            if engine.status('task').phase == expected_phase: raise OSError('snapshot postcheck failed')
            return original(path)
        monkeypatch.setattr(engine, '_candidate_digest', fail_postcheck)
    else:
        config = engine._config('task')
        config['safety_warning'] = dict(decision='recover', warnings=['previous acquisition fault'])
        engine._atomic_json(live.parent / 'task.json', config)
        original = engine._atomic_json
        def fail_clear(path, value):
            if path.name == 'task.json' and 'safety_warning' not in value:
                raise OSError('warning clear failed')
            return original(path, value)
        monkeypatch.setattr(engine, '_atomic_json', fail_clear)
    start = time.monotonic()
    with pytest.raises(OSError, match='postcheck|warning clear'):
        engine.recover_finish('task', provider_evidence=evidence, **recovery_options)
    hold_ms = (time.monotonic() - start) * 1000
    committed = engine.status('task')
    assert committed.phase == expected_phase and committed.finish is not None
    argv, env = _recovery_cli(engine, evidence)
    if authority == 'root':
        review_file = tmp_path / 'current-review.json'
        review_file.write_text(json.dumps(recovery_options['current_candidate_review']))
        argv += ['--root-recovery-exception', '--current-candidate-review', str(review_file)]
    start = time.monotonic()
    result = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=20)
    recover_ms = (time.monotonic() - start) * 1000
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['phase'] == expected_phase
    assert engine.status('task') == committed
    assert calls.read_text().splitlines() == ['dispatch']
    print(f'080 endpoint authority={authority} recovery_fault={fault} hold_ms={hold_ms:.3f} fresh_cli_recover_ms={recover_ms:.3f}')


@pytest.mark.lifecycle
@pytest.mark.parametrize('other', ['recover-finish', 'resume'])
def test_two_recovery_clis_serialize_and_recheck_successor_without_redispatch(tmp_path, monkeypatch, other):
    import fcntl
    import os
    import subprocess
    import time
    engine, live, evidence, calls = _launched_current_completion(tmp_path, monkeypatch)
    descriptor = os.open(live.parent / '.task-operation.lock', os.O_RDWR)
    fcntl.flock(descriptor, fcntl.LOCK_EX)
    children = []
    try:
        for command in ('recover-finish', other):
            argv, env = _recovery_cli(engine, evidence, command)
            children.append(subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        time.sleep(0.2)
        assert all(child.poll() is None for child in children)
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        results = [child.communicate(timeout=20) for child in children]
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
        for child in children:
            if child.poll() is None: child.kill(); child.wait()
    assert children[0].returncode == 0, results[0][1]
    assert children[1].returncode in ((0,) if other == 'recover-finish' else (0, 2)), results[1][1]
    assert engine.status('task').phase == 'FROZEN'
    assert calls.read_text().splitlines() == ['dispatch']
    if other == 'recover-finish': assert json.loads(results[0][0]) == json.loads(results[1][0])


@pytest.mark.lifecycle
@pytest.mark.parametrize('original', ['complete', 'permanent-damage', 'candidate-change', 'late-work'])
def test_partial_original_completion_recovers_only_after_current_stable_ack(tmp_path, monkeypatch, original):
    import subprocess
    from tests.test_provider_runtime_simple import _record_native_parent_finish
    engine, live, evidence, calls = _launched_current_completion(tmp_path, monkeypatch, partial_original=True)
    assert engine.status('task').phase == 'PRODUCING'
    assert json.loads((evidence / 'outcome.json').read_text())['finish'] is None
    if original != 'permanent-damage': engine.fixture_original.write_bytes(engine.fixture_original_backup.read_bytes())
    if original == 'candidate-change': (live / 'src/value.py').write_text('late candidate\n')
    elif original == 'late-work':
        raw = [json.loads(line) for line in engine.fixture_original.read_text().splitlines()]
        timestamp = raw[-1]['created_at']
        step = max(record['step_index'] for record in raw) + 1
        raw += [dict(step_index=step, source='MODEL', type='PLANNER_RESPONSE', status='DONE', created_at=timestamp,
                    tool_calls=[dict(name='run_command', args={'Command': 'echo new-work'})]),
                dict(step_index=step + 1, source='MODEL', type='GENERIC', status='DONE', created_at=timestamp)]
        engine.fixture_original.write_text('\n'.join(map(json.dumps, raw)))
    argv, env = _recovery_cli(engine, evidence)
    result = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=20)
    if original in {'complete', 'late-work'}:
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)['phase'] == 'FROZEN'
        assert engine.status('task').finish is not None
    else:
        assert result.returncode == 2 and engine.status('task').phase == 'PRODUCING'
    assert calls.read_text().splitlines() == ['dispatch']


@pytest.mark.lifecycle
@pytest.mark.parametrize('authority', ['general', 'root'])
def test_current_public_recovery_replay_preserves_review_and_rejects_conflict(tmp_path, monkeypatch, authority):
    from codex_agy_teamwork.engine import EngineExecutionError
    import time
    engine, live, evidence, calls = _launched_current_completion(tmp_path, monkeypatch)
    options = dict(root_recovery_exception=True, current_candidate_review=current_review(engine, live)) if authority == 'root' else {}
    start = time.monotonic()
    recovered = engine.recover_finish('task', provider_evidence=evidence, **options)
    first_ms = (time.monotonic() - start) * 1000
    state_path = engine._store('task', 1).state_path
    before = state_path.read_bytes()
    start = time.monotonic()
    assert engine.recover_finish('task', provider_evidence=evidence, **options) == recovered
    replay_ms = (time.monotonic() - start) * 1000
    assert state_path.read_bytes() == before
    outcome_path = evidence / 'outcome.json'
    outcome = json.loads(outcome_path.read_text())
    outcome['finish']['work_summary'] = 'conflicting acquired report'
    outcome_path.write_text(json.dumps(outcome))
    start = time.monotonic()
    with pytest.raises(EngineExecutionError, match='conflict'):
        engine.recover_finish('task', provider_evidence=evidence, **options)
    conflict_ms = (time.monotonic() - start) * 1000
    assert state_path.read_bytes() == before
    assert calls.read_text().splitlines() == ['dispatch']
    print(f'080 endpoint authority={authority} first_ms={first_ms:.3f} replay_ms={replay_ms:.3f} conflict_ms={conflict_ms:.3f}')
