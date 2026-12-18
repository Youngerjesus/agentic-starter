"""Read-only handoff checks against historical and current execution evidence."""
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from claude_agy_teamwork import execution_unit as eu


@pytest.fixture
def evidence(tmp_path):
    root = tmp_path / 'provider-evidence'
    root.mkdir()
    quarantine = tmp_path / 'workspace'
    quarantine.mkdir()
    return root, quarantine


def attempt(evidence, name='work-first', state='CLOSED'):
    root, quarantine = evidence
    folder = root / name / 'execution-unit'
    folder.mkdir(parents=True)
    registry = folder / 'execution-unit-registry.json'
    direct = eu.ProcessIdentity(123, 'original')
    child = eu.ProcessIdentity(124, 'child')
    value = dict(schema_version=eu.EXECUTION_UNIT_REGISTRY_SCHEMA,
                 unit_id=name, state=state, quarantine_path=str(quarantine),
                 direct_identity=direct.to_dict(),
                 owned_identities=[dict(**p.to_dict(), depth=i) for i, p in enumerate((direct, child))],
                 baseline_identities=[], baseline_observed_at=1.0,
                 backend='fake', backend_version='v1')
    write(registry, value)
    receipt = eu.ExecutionUnitClosureReceipt(
        eu.EXECUTION_UNIT_RECEIPT_SCHEMA, name, str(quarantine), direct,
        (direct, child), 2, (), (), (),
        ({'ordinal': 1, 'observed_at': 1.0, 'live_owned_count': 0},
         {'ordinal': 2, 'observed_at': 1.25, 'live_owned_count': 0}),
        True, 'fake', 'v1', str(registry))
    if state == 'CLOSED':
        write(folder / 'execution-unit-closure.json', receipt.to_dict())
    return registry


def write(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')


def abandon(registry):
    value = json.loads(registry.read_text())
    owned = [{k: row[k] for k in ('pid', 'os_start_identity')} for row in value['owned_identities']]
    result = dict(schema_version=eu.EXECUTION_UNIT_ABANDONMENT_SCHEMA,
                  status='ABANDONED_UNKNOWN', quiescent=False,
                  unit_id=value['unit_id'], quarantine_path=value['quarantine_path'],
                  direct_identity=value['direct_identity'], owned_identities=owned,
                  registry_path=str(registry),
                  registry_digest=hashlib.sha256(registry.read_bytes()).hexdigest(),
                  observer_backend='fake', observer_version='v1')
    path = registry.with_name('execution-unit-abandonment.json')
    write(path, result)
    return path


def check(evidence, records=()):
    observer = Mock(spec=eu.ProcessObserver)
    observer.snapshot.return_value = records
    helper = getattr(eu, 'assert_provider_handoff_quiescent', None)
    assert callable(helper), 'read-only handoff helper is missing'
    result = helper(evidence[0], expected_quarantine=evidence[1], observer=observer)
    observer.snapshot.assert_called_once()
    observer.identity_for_pid.assert_not_called()
    return result


def record(pid=999, start='new', cwd='/unrelated'):
    return eu.ProcessRecord(eu.ProcessIdentity(pid, start), 1, pid, cwd)


def test_closed_and_empty_inventory_are_read_only(evidence):
    assert check(evidence) is None
    attempt(evidence)
    before = {p: p.read_bytes() for p in evidence[0].rglob('*') if p.is_file()}
    with patch.object(eu, '_atomic_json', side_effect=AssertionError('write')), \
         patch.object(eu.os, 'kill', side_effect=AssertionError('signal')):
        assert check(evidence) is None
    assert before == {p: p.read_bytes() for p in evidence[0].rglob('*') if p.is_file()}


@pytest.mark.parametrize('state', ['BASELINED', 'ACTIVE', 'UNCERTAIN', 'UNKNOWN'])
def test_unsettled_attempt_blocks_even_with_later_closed(evidence, state):
    attempt(evidence, state=state)
    attempt(evidence, 'work-later')
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence)


@pytest.mark.parametrize('pid,start', [(123, 'original'), (124, 'child')])
def test_stale_closed_receipt_does_not_hide_live_identity(evidence, pid, start):
    attempt(evidence)
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence, (record(pid, start),))


@pytest.mark.parametrize('suffix', ['', '/nested'])
def test_unrecorded_live_quarantine_process_blocks(evidence, suffix):
    attempt(evidence)
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence, (record(cwd=str(evidence[1]) + suffix),))


def test_pid_reuse_outside_quarantine_is_absent_but_inside_blocks(evidence):
    attempt(evidence)
    check(evidence, (record(123, cwd=str(evidence[1]) + '-other'),))
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence, (record(123, cwd=str(evidence[1])),))


@pytest.mark.parametrize('part', ['registry', 'closure'])
@pytest.mark.parametrize('content', [None, '{', '[]', '{}'])
def test_missing_or_malformed_evidence_blocks(evidence, part, content):
    registry = attempt(evidence)
    path = registry if part == 'registry' else registry.with_name('execution-unit-closure.json')
    if content is None:
        path.unlink()
    else:
        path.write_text(content)
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence)


@pytest.mark.parametrize('field,value', [
    ('unit_id', 'other'), ('quarantine_path', '/other'), ('registry_path', '/other'),
    ('direct_identity', {'pid': 124, 'os_start_identity': 'child'}),
    ('observed_owned_identities', [{'pid': 123, 'os_start_identity': 'original'}]),
    ('quiescent', False), ('consecutive_empty_evidence', []), ('extra', True),
])
def test_closure_requires_strict_binding(evidence, field, value):
    registry = attempt(evidence)
    path = registry.with_name('execution-unit-closure.json')
    data = json.loads(path.read_text())
    data[field] = value
    if field == 'observed_owned_identities':
        data['observed_owned_count'] = len(value)
    write(path, data)
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence)


@pytest.mark.parametrize('field,value', [
    ('quarantine_path', '/other'), ('owned_identities', []),
    ('owned_identities', [None]), ('direct_identity', None), ('unit_id', ''),
])
def test_registry_partial_or_wrong_binding_blocks(evidence, field, value):
    registry = attempt(evidence)
    data = json.loads(registry.read_text()); data[field] = value
    write(registry, data)
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence)


@pytest.mark.parametrize('kind', ['root', 'attempt', 'unit', 'registry', 'closure', 'dangling-abandonment'])
def test_symlinks_block(evidence, kind):
    registry = attempt(evidence)
    path = {'root': evidence[0], 'attempt': registry.parent.parent,
            'unit': registry.parent, 'registry': registry,
            'closure': registry.with_name('execution-unit-closure.json'),
            'dangling-abandonment': registry.with_name('execution-unit-abandonment.json')}[kind]
    destination = path.with_name(path.name + '-target')
    if path.exists():
        path.rename(destination)
    path.symlink_to(destination, target_is_directory=destination.is_dir())
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence)


def test_partial_attempt_and_non_directory_attempt_block(evidence):
    path = evidence[0] / 'work-partial'
    path.mkdir()
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence)
    path.rmdir(); path.write_text('partial')
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence)


def test_bound_historical_abandonment_requires_fresh_absence(evidence):
    registry = attempt(evidence, state='ACTIVE'); abandon(registry)
    attempt(evidence, 'work-later')
    check(evidence)
    check(evidence, (record(123),))
    for live in (record(123, 'original'), record(124, 'child'), record(cwd=str(evidence[1]))):
        with pytest.raises(eu.ExecutionUnitError):
            check(evidence, (live,))


@pytest.mark.parametrize('field,value', [
    ('registry_digest', '0' * 64), ('registry_path', '/other'), ('unit_id', 'other'),
    ('direct_identity', {'pid': 125, 'os_start_identity': 'other'}),
    ('owned_identities', []), ('quarantine_path', '/other'),
    ('status', 'CLOSED'), ('quiescent', True), ('schema_version', 'bad'),
])
def test_abandonment_must_be_exactly_bound(evidence, field, value):
    registry = attempt(evidence, state='ACTIVE'); path = abandon(registry)
    data = json.loads(path.read_text()); data[field] = value
    write(path, data)
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence)


@pytest.mark.parametrize('snapshot', [None, [], (object(),), (record(cwd=None),)])
def test_invalid_or_unobservable_snapshot_blocks(evidence, snapshot):
    attempt(evidence)
    with pytest.raises(eu.ExecutionUnitError):
        check(evidence, snapshot)


@pytest.mark.parametrize('error', [OSError('denied'), RuntimeError('observer failed')])
def test_observer_failure_is_execution_unit_error(evidence, error):
    attempt(evidence)
    observer = Mock(spec=eu.ProcessObserver)
    observer.snapshot.side_effect = error
    with pytest.raises(eu.ExecutionUnitError):
        eu.assert_provider_handoff_quiescent(evidence[0], expected_quarantine=evidence[1], observer=observer)


def test_oserror_reading_evidence_fails_closed(evidence):
    attempt(evidence)
    with patch.object(Path, 'read_bytes', side_effect=PermissionError('denied')):
        with pytest.raises(eu.ExecutionUnitError):
            check(evidence)


def test_other_user_system_process_without_cwd_does_not_block(evidence):
    attempt(evidence)
    system = eu.ProcessRecord(eu.ProcessIdentity(1, 'system'), 0, 1, None, uid=0)
    with patch.object(eu.os, 'geteuid', return_value=501):
        assert check(evidence, (system,)) is None


@pytest.mark.parametrize('uid', [0, 501, None])
@pytest.mark.parametrize('pid,start', [(123, 'original'), (124, 'child')])
def test_recorded_identity_blocks_regardless_of_uid_or_missing_cwd(evidence, uid, pid, start):
    registry = attempt(evidence, state='ACTIVE')
    abandon(registry)
    live = eu.ProcessRecord(eu.ProcessIdentity(pid, start), 1, pid, None, uid=uid)
    with patch.object(eu.os, 'geteuid', return_value=501):
        with pytest.raises(eu.ExecutionUnitError, match='recorded process is still live'):
            check(evidence, (live,))


@pytest.mark.parametrize('uid', [501, None])
def test_same_or_unknown_user_missing_cwd_still_fails_closed(evidence, uid):
    attempt(evidence)
    live = eu.ProcessRecord(eu.ProcessIdentity(999, 'new'), 1, 999, None, uid=uid)
    with patch.object(eu.os, 'geteuid', return_value=501):
        with pytest.raises(eu.ExecutionUnitError, match='cwd is unobservable'):
            check(evidence, (live,))


def test_system_process_does_not_hide_same_user_quarantine_process(evidence):
    attempt(evidence)
    system = eu.ProcessRecord(eu.ProcessIdentity(1, 'system'), 0, 1, None, uid=0)
    provider = eu.ProcessRecord(eu.ProcessIdentity(999, 'new'), 1, 999,
                                str(evidence[1] / 'nested'), uid=501)
    with patch.object(eu.os, 'geteuid', return_value=501):
        with pytest.raises(eu.ExecutionUnitError, match='quarantine process is still live'):
            check(evidence, (system, provider))


class StateObserver:
    """Snapshot plus kernel state lookup for unreadable-cwd classification."""

    def __init__(self, records, states):
        self.records, self.states, self.state_calls = tuple(records), states, []
        self.state_deadlines = []

    def snapshot(self, *, deadline=None):
        return self.records

    def identity_for_pid(self, pid, *, deadline=None):
        raise AssertionError('handoff check must not re-identify processes')

    def process_state(self, pid, *, deadline=None):
        self.state_calls.append(pid)
        self.state_deadlines.append(deadline)
        state = self.states[pid]
        if isinstance(state, Exception):
            raise state
        return state


def check_states(evidence, records, states):
    observer = StateObserver(records, states)
    with patch.object(eu.os, 'geteuid', return_value=501):
        result = eu.assert_provider_handoff_quiescent(
            evidence[0], expected_quarantine=evidence[1], observer=observer)
    return result, observer


# Linux: Z zombie, X/x dead. Darwin ps: Z zombie, E flag (P_WEXIT) after the
# run-state letter means the process is exiting.
@pytest.mark.parametrize('state', ['Z', 'X', 'x', 'Z+', 'RE', 'SE', 'UE', 'IEs', '?E'])
@pytest.mark.parametrize('uid', [501, None])
def test_same_user_dead_or_exiting_process_without_cwd_does_not_block(evidence, state, uid):
    attempt(evidence)
    dying = eu.ProcessRecord(eu.ProcessIdentity(999, 'new'), 1, 999, None, uid=uid)
    result, observer = check_states(evidence, (dying,), {999: state})
    assert result is None
    assert observer.state_calls == [999]
    # The handoff observation deadline bounds the state lookup too.
    assert len(observer.state_deadlines) == 1
    assert isinstance(observer.state_deadlines[0], float)


# Darwin 'X' after the run state means traced, and 'S' means FIFO paging;
# neither is an exit, so only a leading Z/X/x or a trailing E is accepted.
@pytest.mark.parametrize('state', [
    'S', 'R', 'R+', 'Ss', 'U', 'I', 'T', 'SX', 'RS', 'E', '', None, 7,
    eu.ExecutionUnitError('process state observation failed'), OSError('denied'),
])
def test_same_user_live_or_unknown_state_without_cwd_still_blocks(evidence, state):
    attempt(evidence)
    live = eu.ProcessRecord(eu.ProcessIdentity(999, 'new'), 1, 999, None, uid=501)
    with pytest.raises(eu.ExecutionUnitError, match='cwd is unobservable'):
        check_states(evidence, (live,), {999: state})


def test_exiting_state_does_not_hide_recorded_identity(evidence):
    registry = attempt(evidence, state='ACTIVE')
    abandon(registry)
    provider = eu.ProcessRecord(eu.ProcessIdentity(123, 'original'), 1, 123, None, uid=501)
    with pytest.raises(eu.ExecutionUnitError, match='recorded process is still live'):
        check_states(evidence, (provider,), {123: 'Z'})


def test_exiting_state_is_not_consulted_for_readable_quarantine_cwd(evidence):
    attempt(evidence)
    provider = eu.ProcessRecord(eu.ProcessIdentity(999, 'new'), 1, 999,
                                str(evidence[1]), uid=501)
    with pytest.raises(eu.ExecutionUnitError, match='quarantine process is still live'):
        check_states(evidence, (provider,), {999: 'RE'})


def test_posix_observer_reads_linux_proc_state(tmp_path):
    from claude_agy_teamwork.execution_observer import PosixProcessObserver
    proc = tmp_path / '4242'
    proc.mkdir()
    (proc / 'stat').write_text('4242 (odd ) name) Z 1 4242 4242 0 -1', encoding='utf-8')
    with patch('claude_agy_teamwork.execution_observer.platform.system', return_value='Linux'), \
         patch('claude_agy_teamwork.execution_observer._PROC_ROOT', tmp_path):
        observer = PosixProcessObserver()
        assert observer.process_state(4242) == 'Z'
        assert observer.process_state(4243) is None


def test_posix_observer_reads_darwin_ps_state():
    from claude_agy_teamwork.execution_observer import PosixProcessObserver
    with patch('claude_agy_teamwork.execution_observer.platform.system', return_value='Darwin'), \
         patch.object(PosixProcessObserver, '_darwin_pid_states',
                      return_value={4242: 'UE'}) as states:
        observer = PosixProcessObserver()
        assert observer.process_state(4242) == 'UE'
        assert observer.process_state(4243) is None
    assert states.call_args_list[0].args[0] == {4242}


def test_darwin_ps_output_exiting_state_is_skipped_end_to_end(evidence):
    """Real ``ps -o pid=,state=`` shape as seen on macOS ('?E': unknown run
    letter plus the P_WEXIT flag) flows through to a handoff skip."""
    from claude_agy_teamwork.execution_observer import PosixProcessObserver
    attempt(evidence)
    dying = eu.ProcessRecord(eu.ProcessIdentity(4242, 'new'), 1, 4242, None, uid=501)
    observer = PosixProcessObserver()
    with patch('claude_agy_teamwork.execution_observer.platform.system', return_value='Darwin'), \
         patch.object(PosixProcessObserver, '_run', return_value=(0, '  4242 ?E\n')) as run, \
         patch.object(PosixProcessObserver, 'snapshot', return_value=(dying,)), \
         patch.object(eu.os, 'geteuid', return_value=501):
        assert observer.process_state(4242) == '?E'
        assert eu.assert_provider_handoff_quiescent(
            evidence[0], expected_quarantine=evidence[1], observer=observer) is None
    assert run.call_args_list[0].args[0] == ['ps', '-p', '4242', '-o', 'pid=,state=']
