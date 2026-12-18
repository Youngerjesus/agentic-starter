import copy
import json
from types import SimpleNamespace
import pytest
from claude_agy_teamwork import cli
from claude_agy_teamwork.current_checkpoint import CurrentCheckpointMixin
from claude_agy_teamwork.round_state import RoundStateError


def decode(value):
    if isinstance(value, str):
        return value
    assert value['format'] == 'exact-line-runs'
    return ''.join(run['text'] * run['count'] for run in value['runs'])


def record(text):
    return dict(check_id='one', round_number=2, candidate_digest='candidate',
        requirements_digest='requirements', argv=['check'], case_ids=['CASE'],
        returncode=125, process_returncode=1, timed_out=True, candidate_preserved=False,
        scratch_changes=[{'path': 'source'}], scratch_change_count=1,
        scratch_changes_truncated=False, scratch_identity_error='unknown identity',
        stdout=text, stderr='distinct stderr')


class Harness(CurrentCheckpointMixin):
    def __init__(self, root, checks):
        self.root = root
        self.state = SimpleNamespace(current_checks=tuple(checks), round_number=2,
            latest_basis={'requirements_digest': 'requirements'}, phase='FROZEN',
            finish=object(), active_operation=None, candidate_digest='candidate',
            candidate_path=str(root), repair_obligations=[])
    def status(self, task_id):
        return self.state
    def _config(self, task_id):
        return {'goal': 'accepted goal', 'requirements_path': 'requirements.md'}
    def _store(self, task_id, round_number):
        return SimpleNamespace(round_dir=self.root)


@pytest.mark.parametrize('text', ['', 'unique unknown', '{malformed\n',
    '{"case":"실패"}\n', '界' * 10000, 'a\r\na\na\r',
    'failure A\n' * 40 + 'failure B\n' + 'failure A\n' * 40,
    '한글 ⚠\r\n' * 100 + '\n\nlast without newline'],
    ids=['empty', 'unknown', 'malformed', 'structured', 'long', 'mixed-endings', 'ordered-repeat', 'unicode'])
def test_lossless_metadata_and_output(tmp_path, text):
    raw = record(text)
    before = copy.deepcopy(raw)
    engine = Harness(tmp_path, [raw])
    projected = engine.review_context('task', full_output=True)['current_checks'][0]
    assert decode(projected['stdout']) == text
    assert decode(projected['stderr']) == raw['stderr']
    assert {k: v for k, v in projected.items() if k not in {'stdout', 'stderr', 'evidence_path'}} == {
        k: v for k, v in raw.items() if k not in {'stdout', 'stderr'}}
    assert projected['evidence_path'] == str(tmp_path / 'check-one.json')
    assert raw == before and engine.state.current_checks == (before,)


def test_large_output_is_bounded_with_pointer(tmp_path):
    text = ''.join(f'line {i} ' + 'x' * 100 + '\n' for i in range(5000))
    projected = Harness(tmp_path, [record(text)]).review_context('task')['current_checks'][0]
    out = projected['stdout']
    assert out['format'] == 'tail-excerpt' and out['truncated'] is True
    assert out['total_bytes'] == len(text.encode()) and out['total_lines'] == 5000
    assert len(out['excerpt'].encode()) <= 16 * 1024 and out['excerpt'].count('\n') <= 200
    assert out['excerpt'].endswith('line 4999 ' + 'x' * 100 + '\n')
    assert projected['evidence_path'] == str(tmp_path / 'check-one.json')
    assert 'check-detail' in out['note']
    # lossless retrieval stays intact
    detail = Harness(tmp_path, [record(text)]).check_detail('task', check_id='one', stream='stdout')
    assert decode(detail['stdout']) == text


def test_repeated_failures_keep_order_and_counts(tmp_path):
    text = 'failure A\n' * 40 + 'failure B\n' + 'failure A\n' * 40
    out = Harness(tmp_path, [record(text)]).review_context('task')['current_checks'][0]['stdout']
    assert out == {'format': 'exact-line-runs', 'runs': [
        {'text': 'failure A\n', 'count': 40}, {'text': 'failure B\n', 'count': 1},
        {'text': 'failure A\n', 'count': 40}]}
    assert len(json.dumps(out).encode()) < len(json.dumps(text).encode())


def test_detail_selects_current_stream(tmp_path):
    engine = Harness(tmp_path, [record('out')])
    detail = engine.check_detail('task', check_id='one', stream='stderr')
    assert 'stdout' not in detail
    assert decode(detail['stderr']) == 'distinct stderr'
    assert detail['case_ids'] == ['CASE'] and detail['returncode'] == 125
    for check_id, stream in [('stale', 'stderr'), ('one', 'unknown')]:
        with pytest.raises(RoundStateError):
            engine.check_detail('task', check_id=check_id, stream=stream)


@pytest.mark.parametrize('exitcode', [0, 1, 125])
def test_cli_only_reports_new_check(tmp_path, monkeypatch, capsys, exitcode):
    engine = Harness(tmp_path, [record('failure\n' * 100)])
    engine.state.current_checks[0]['returncode'] = exitcode
    engine.check = lambda *args, **kwargs: engine.state
    monkeypatch.setattr(cli, '_engine', lambda args: engine)
    result = cli.main(['check', '--task-id', 'task', '--argv-json', '["check"]'])
    payload = json.loads(capsys.readouterr().out)
    assert payload == engine.project_check('task', engine.state.current_checks[-1])
    assert result == (0 if exitcode == 0 else 1)
    assert decode(payload['stdout']) == 'failure\n' * 100


def test_real_store_retains_raw_evidence_and_context_detail(tmp_path, monkeypatch):
    from pathlib import Path
    from claude_agy_teamwork.engine import SimpleHarnessEngine
    from claude_agy_teamwork import current_checkpoint
    from tests.test_prepare_repair import _repair_ready
    from tests.test_latest_checkpoint import migrate
    monkeypatch.setattr(SimpleHarnessEngine, '_assert_handoff_quiescent', lambda *args: None)
    engine, _, first, _ = _repair_ready(tmp_path)
    migrate(engine, first)
    engine.run('task')
    stdout = 'failure A\n' * 100 + 'distinct failure B\n'
    # Substitute only subprocess execution; real engine/store/check projection run.
    monkeypatch.setattr(current_checkpoint, '_run_isolated_check',
        lambda *args, **kwargs: (1, stdout, 'unknown warning', False, 1, [], 0, False, None))
    monkeypatch.setattr(current_checkpoint, '_require_write_boundary', lambda *args: 'test-boundary')
    checked = engine.check('task', argv=['check'], case_ids=['F-1'])
    stored = copy.deepcopy(checked.current_checks[-1])
    context = engine.review_context('task')
    projected = context['current_checks'][-1]
    assert json.loads(Path(projected['evidence_path']).read_text()) == stored
    assert stored['stdout'] == stdout and decode(projected['stdout']) == stdout
    assert engine.status('task').current_checks[-1] == stored
    assert engine.check_detail('task', check_id=stored['check_id'], stream='stderr')['stderr'] == 'unknown warning'
    assert context['open_issues'] and context['instructions']


def test_cli_detail_routes_selected_stream(tmp_path, monkeypatch, capsys):
    engine = Harness(tmp_path, [record('repeated\n' * 100)])
    monkeypatch.setattr(cli, '_engine', lambda args: engine)
    assert cli.main(['check-detail', '--task-id', 'task', '--check-id', 'one', '--stream', 'stderr']) == 0
    assert json.loads(capsys.readouterr().out) == engine.check_detail('task', check_id='one', stream='stderr')



def _stored_reporting_engine(tmp_path, monkeypatch):
    """Real engine/store with explicit synthetic provider/process boundaries."""
    from claude_agy_teamwork.engine import SimpleHarnessEngine
    from claude_agy_teamwork import current_checkpoint
    from tests.test_prepare_repair import _repair_ready
    from tests.test_latest_checkpoint import migrate
    # No native liveness/write-boundary/process evidence is claimed by these tests.
    monkeypatch.setattr(SimpleHarnessEngine, '_assert_handoff_quiescent', lambda *args: None)
    monkeypatch.setattr(current_checkpoint, '_require_write_boundary', lambda *args: 'substituted-boundary')
    engine, _, first, _ = _repair_ready(tmp_path, finding_ids=('F-1', 'F-2'))
    migrate(engine, first)
    engine.run('task')
    return engine


def _packet_confirmation(packet):
    return {'current_confirmation': {
        'round_number': packet['round_number'],
        'requirements_digest': packet['requirements_digest'],
        'check_ids': [check['check_id'] for check in packet['current_checks']],
        'confirmed_case_ids': ['F-1', 'F-2'],
        'full_requirements_review': True,
    }}


@pytest.mark.parametrize('mode', [
    'valid', 'missing-review', 'stale-check', 'missing-full', 'failed',
    'integrity-false', 'missing-coverage', 'missing-independent-case',
    'stale-round', 'stale-requirements', 'missing-checks',
])
def test_compact_packet_real_stored_closure_contract(tmp_path, monkeypatch, mode):
    from pathlib import Path
    from claude_agy_teamwork import current_checkpoint
    from claude_agy_teamwork.round_state import RoundStateStore
    engine = _stored_reporting_engine(tmp_path, monkeypatch)
    stdout = 'ordered diagnostic A\n' * 80 + 'distinct diagnostic B\n'
    observation = {'finished': False}
    native_digest = engine._candidate_digest

    def substituted_execution(*args, **kwargs):
        observation['finished'] = True
        code = 1 if mode == 'failed' else 0
        return (code, stdout, 'unknown diagnostic', False, code, [], 0, False, None)

    monkeypatch.setattr(current_checkpoint, '_run_isolated_check', substituted_execution)
    if mode == 'integrity-false':
        # Simulate only the post-execution identity observation, never mutate source.
        monkeypatch.setattr(engine, '_candidate_digest',
            lambda workspace: 'simulated-changed-identity' if observation['finished'] else native_digest(workspace))
    if mode != 'missing-checks':
        engine.check('task', argv=['synthetic-check'],
            case_ids=['F-1'] if mode == 'missing-coverage' else ['F-1', 'F-2'])
    monkeypatch.setattr(engine, '_candidate_digest', native_digest)
    state = engine.status('task')
    raw_state = copy.deepcopy(state.current_checks)
    store = engine._store('task', state.round_number)
    state_bytes = store.state_path.read_bytes()
    evidence_bytes = {check['check_id']: (store.round_dir / f"check-{check['check_id']}.json").read_bytes()
        for check in raw_state}
    packet = engine.review_context('task')
    assert [check['check_id'] for check in packet['current_checks']] == [check['check_id'] for check in raw_state]
    for check in packet['current_checks']:
        assert decode(check['stdout']) == stdout
        assert isinstance(check['stdout'], dict)
        assert json.loads(Path(check['evidence_path']).read_text()) == raw_state[0]
        assert check['case_ids'] == raw_state[0]['case_ids']
    if mode == 'integrity-false':
        assert raw_state[0]['candidate_preserved'] is False and raw_state[0]['returncode'] == 125
    if mode == 'failed':
        assert raw_state[0]['returncode'] == 1 and raw_state[0]['candidate_preserved'] is True
    review = _packet_confirmation(packet)
    confirmation = review['current_confirmation']
    if mode == 'missing-review':
        review = {}
    elif mode == 'stale-check':
        confirmation['check_ids'] = ['stale-check']
    elif mode == 'missing-full':
        confirmation['full_requirements_review'] = False
    elif mode == 'missing-independent-case':
        confirmation['confirmed_case_ids'] = ['F-1']
    elif mode == 'stale-round':
        confirmation['round_number'] -= 1
    elif mode == 'stale-requirements':
        confirmation['requirements_digest'] = 'stale-requirements'
    if mode == 'valid':
        assert RoundStateStore._confirm_closure(state, review, ['F-1', 'F-2'], final=True) is None
    else:
        with pytest.raises(RoundStateError):
            RoundStateStore._confirm_closure(state, review, ['F-1', 'F-2'], final=True)
    # Reporting and closure observation must not rewrite raw state/evidence.
    assert engine.status('task').current_checks == raw_state
    assert store.state_path.read_bytes() == state_bytes
    for check_id, original in evidence_bytes.items():
        assert (store.round_dir / f'check-{check_id}.json').read_bytes() == original


def test_rerun_compact_packet_current_id_and_original_evidence(tmp_path, monkeypatch):
    from pathlib import Path
    from claude_agy_teamwork import current_checkpoint
    from claude_agy_teamwork.round_state import RoundStateStore
    engine = _stored_reporting_engine(tmp_path, monkeypatch)
    outputs = ['failed distinct case\n' * 80, 'passed distinct case\n' * 80]
    outcomes = iter([(1, outputs[0]), (0, outputs[1])])
    calls = []

    def substituted_execution(argv, **kwargs):
        calls.append(list(argv))
        code, stdout = next(outcomes)
        return (code, stdout, '', False, code, [], 0, False, None)

    monkeypatch.setattr(current_checkpoint, '_run_isolated_check', substituted_execution)
    first = engine.check('task', argv=['synthetic-check'], case_ids=['F-1', 'F-2'])
    first_packet = engine.review_context('task')
    old_check = copy.deepcopy(first.current_checks[0])
    old_path = Path(first_packet['current_checks'][0]['evidence_path'])
    original_old_bytes = old_path.read_bytes()
    assert old_check['returncode'] == 1
    second = engine.check('task', argv=['synthetic-check'], case_ids=['F-2', 'F-1'])
    assert calls == [['synthetic-check'], ['synthetic-check']]
    assert len(second.current_checks) == 1
    new_check = copy.deepcopy(second.current_checks[0])
    assert new_check['returncode'] == 0 and new_check['check_id'] != old_check['check_id']
    assert new_check['case_ids'] == ['F-2', 'F-1']
    packet = engine.review_context('task')
    assert [check['check_id'] for check in packet['current_checks']] == [new_check['check_id']]
    assert decode(packet['current_checks'][0]['stdout']) == outputs[1]
    new_path = Path(packet['current_checks'][0]['evidence_path'])
    original_new_bytes = new_path.read_bytes()
    detail = engine.check_detail('task', check_id=new_check['check_id'], stream='stdout')
    assert decode(detail['stdout']) == outputs[1] and 'stderr' not in detail
    with pytest.raises(RoundStateError):
        engine.check_detail('task', check_id=old_check['check_id'], stream='stdout')
    with pytest.raises(RoundStateError):
        RoundStateStore._confirm_closure(second, _packet_confirmation(first_packet), ['F-1', 'F-2'], final=True)
    assert RoundStateStore._confirm_closure(second, _packet_confirmation(packet), ['F-1', 'F-2'], final=True) is None
    assert engine.status('task').current_checks == (new_check,)
    assert old_path.read_bytes() == original_old_bytes and new_path.read_bytes() == original_new_bytes
    assert json.loads(original_old_bytes) == old_check and json.loads(original_new_bytes) == new_check
    assert old_check['stdout'] == outputs[0] and new_check['stdout'] == outputs[1]
