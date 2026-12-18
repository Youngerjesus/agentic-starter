from __future__ import annotations

import json

import pytest
from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
from claude_agy_teamwork.round_state import FindingDecision
from tests.test_prepare_repair import _repair_ready
from tests.review_fixtures import claude_findings, claude_pass


def progress(judgment='STAGNATION', *, critical=False, comparison=None):
    return {'judgment':judgment, 'rationale':
        'TO compares independent CRO executed cases by severity, impact and cause resolution',
        'critical_regression':critical, 'comparison':comparison}


def record(engine, state, condition='value-closure', finding='F-1', *, judgment='STAGNATION', critical=False):
    prior = engine._config('task').get('cro_loop')
    comparison = None
    if prior and 'progress' in prior and state.round_number > prior['round_number']:
        comparison = {'before_round':prior['round_number'],
            'before_candidate_digest':prior['candidate_digest'],
            'after_candidate_digest':state.candidate_digest,
            'before_evidence_refs':[engine._store('task',prior['round_number']).load().claude_review_ref.path],
            'after_evidence_refs':[state.claude_review_ref.path]}
    elif prior and prior['round_number'] == state.round_number and 'progress' in prior:
        comparison = prior['progress'].get('comparison')
        if comparison is None and judgment != 'UNKNOWN' and state.round_number > 1:
            before = engine._store('task',state.round_number-1).load()
            comparison = {'before_round':before.round_number,
                'before_candidate_digest':before.candidate_digest,
                'after_candidate_digest':state.candidate_digest,
                'before_evidence_refs':[before.claude_review_ref.path],
                'after_evidence_refs':[state.claude_review_ref.path]}
    elif not critical:
        judgment = 'UNKNOWN'
    return engine.record_loop('task', expected_round=state.round_number,
        expected_revision=state.revision, candidate_digest=state.candidate_digest,
        failures=[] if finding is None else [{'condition_id':condition,'finding_ids':[finding],
            'rationale':'Independent CRO freshly reproduced the accepted closure failure'}],
        progress=progress(judgment, critical=critical, comparison=comparison))


def repair(engine, *, finding='F-1', new=False):
    state = engine.run('task')
    engine.import_review('task', review=claude_findings({'finding_id':finding,
        'status':'NEW' if new else 'REOPENED', 'severity':'major',
        'description':'observable accepted condition fails', 'evidence_refs':['value.txt']},
        candidate_digest=state.candidate_digest))
    decisions = [FindingDecision('F-1','CARRY',True)]
    if new:
        decisions.append(FindingDecision(finding,'DUPLICATE',False,duplicate_of='F-1'))
    return engine.decide('task', decisions=tuple(decisions))


def test_initial_baseline_does_not_consume_stagnant_repair(tmp_path):
    engine, _, state, calls = _repair_ready(tmp_path)
    loop = record(engine,state)
    assert loop['stagnant_repair_streak'] == 0
    assert loop['fallback_reason'] is None
    state = repair(engine)
    loop = record(engine,state)
    assert loop['stagnant_repair_streak'] == 1 and loop['fallback_reason'] is None
    assert calls == ['WORK','WORK']


@pytest.mark.usefixtures('owned_process_inventory')
def test_two_stagnant_repairs_transfer_and_block_dispatch_after_restart(tmp_path):
    engine, _, state, calls = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine,finding='renamed',new=True)
    assert record(engine,state,finding='renamed')['fallback_reason'] is None
    state = repair(engine)
    loop = record(engine,state)
    assert loop['stagnant_repair_streak'] == 2 and loop['fallback_reason'] == 'stagnation'
    with pytest.raises(EngineExecutionError, match='Claude'):
        engine.run('task')
    (engine._task_dir('task') / 'provider-evidence').mkdir()
    result = engine.handoff_claude('task',expected_round=3,expected_revision=state.revision,
        candidate_digest=state.candidate_digest)
    assert result['orchestration_owner'] == 'CLAUDE'
    engine = SimpleHarnessEngine(engine.workspace,agy_executor=engine.agy_executor)
    for action in (lambda:engine.run('task'), lambda:engine.run('task',new_conversation=True),
                   lambda:engine.prepare_repair('task',predecessor_digest=state.candidate_digest),
                   lambda:engine.audit('task')):
        with pytest.raises(EngineExecutionError,match='Claude'):
            action()
    assert calls == ['WORK','WORK','WORK']


@pytest.mark.parametrize('interruption', ['UNKNOWN','REGRESSION'])
def test_unknown_or_noncritical_regression_preserves_streak(tmp_path, interruption):
    engine, _, state, _ = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine)
    assert record(engine,state)['stagnant_repair_streak'] == 1
    state = repair(engine)
    loop = record(engine,state,judgment=interruption)
    assert loop['stagnant_repair_streak'] == 1 and loop['fallback_reason'] is None
    assert loop['root_escalation_required'] is False
    state = repair(engine)
    assert record(engine,state)['fallback_reason'] == 'stagnation'


def test_net_progress_resets_even_with_same_unresolved_condition(tmp_path):
    engine, _, state, _ = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine)
    record(engine,state)
    state = repair(engine)
    loop = record(engine,state,judgment='NET_PROGRESS')
    assert loop['stagnant_repair_streak'] == 0 and loop['fallback_reason'] is None
    state = repair(engine)
    assert record(engine,state)['stagnant_repair_streak'] == 1
    state = repair(engine)
    assert record(engine,state)['fallback_reason'] == 'stagnation'


def test_new_condition_does_not_reset_confirmed_stagnation(tmp_path):
    engine, _, state, _ = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine)
    record(engine,state)
    state = repair(engine,finding='F-2',new=True)
    assert record(engine,state,condition='different-label',finding='F-2')['fallback_reason'] == 'stagnation'


def test_critical_regression_escalates_and_cannot_be_offset_as_progress(tmp_path):
    engine, _, state, _ = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine)
    record(engine,state)
    state = repair(engine)
    with pytest.raises(EngineExecutionError,match='critical'):
        record(engine,state,judgment='NET_PROGRESS',critical=True)
    loop = record(engine,state,judgment='REGRESSION',critical=True)
    assert state.phase == 'REPAIR_REQUIRED'
    assert loop['root_escalation_required'] is True
    assert loop['stagnant_repair_streak'] == 1 and loop['fallback_reason'] is None
    with pytest.raises(EngineExecutionError,match='eligible'):
        engine.handoff_claude('task',expected_round=3,expected_revision=state.revision,
            candidate_digest=state.candidate_digest)


def test_handoff_requires_eligibility_and_fresh_binding(tmp_path):
    engine, _, state, calls = _repair_ready(tmp_path)
    record(engine,state)
    with pytest.raises(EngineExecutionError,match='eligible'):
        engine.handoff_claude('task',expected_round=1,expected_revision=state.revision,
            candidate_digest=state.candidate_digest)
    with pytest.raises(EngineExecutionError,match='stale'):
        engine.record_loop('task',expected_round=1,expected_revision=state.revision+1,
            candidate_digest=state.candidate_digest,failures=[],progress=progress())
    assert calls == ['WORK']


def test_ten_unresolved_rounds_forbid_eleventh_without_fake_progress(tmp_path):
    engine, _, state, calls = _repair_ready(tmp_path)
    record(engine,state)
    for number in range(2,11):
        state = engine.run('task')
        engine.import_review('task',review=claude_pass(candidate_digest=state.candidate_digest))
        state = engine.decide('task',decisions=(FindingDecision('F-1','CARRY',True),))
        loop = record(engine,state,finding=None,judgment='UNKNOWN')
        assert loop['fallback_reason'] == ('round-limit' if number == 10 else None)
        assert loop['stagnant_repair_streak'] == 0
    with pytest.raises(EngineExecutionError,match='Claude'):
        engine.run('task')
    assert len(calls) == 10


@pytest.mark.parametrize('bad', [
    [{'condition_id':'value','finding_ids':['missing'],'rationale':'inspected'}],
    [{'condition_id':'value','finding_ids':['F-1'],'rationale':''}],
    [{'condition_id':'value','finding_ids':['F-1','F-1'],'rationale':'inspected'}], [],
])
def test_false_stale_or_missing_failure_associations_rejected(tmp_path,bad):
    engine, _, state, _ = _repair_ready(tmp_path)
    with pytest.raises(EngineExecutionError):
        engine.record_loop('task',expected_round=1,expected_revision=state.revision,
            candidate_digest=state.candidate_digest,failures=bad,progress=progress())


@pytest.mark.parametrize('bad', [
    {}, {'judgment':'PASS','rationale':'observed','critical_regression':False},
    {'judgment':'STAGNATION','rationale':'','critical_regression':False},
    {'judgment':'STAGNATION','rationale':'observed','critical_regression':1},
    {'judgment':'STAGNATION','rationale':'observed','critical_regression':False,'score':3},
])
def test_missing_or_invalid_progress_is_not_guessed(tmp_path,bad):
    engine, _, state, _ = _repair_ready(tmp_path)
    with pytest.raises(EngineExecutionError):
        engine.record_loop('task',expected_round=1,expected_revision=state.revision,
            candidate_digest=state.candidate_digest,failures=[{'condition_id':'value',
                'finding_ids':['F-1'],'rationale':'observed'}],progress=bad)


def test_replay_restart_and_reclassification_do_not_consume_extra_round(tmp_path):
    engine, _, state, calls = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine)
    assert record(engine,state) == record(engine,state)
    restarted = SimpleHarnessEngine(engine.workspace,agy_executor=engine.agy_executor)
    assert restarted._config('task')['cro_loop']['stagnant_repair_streak'] == 1
    assert record(restarted,state)['stagnant_repair_streak'] == 1
    with pytest.raises(EngineExecutionError,match='reclassified'):
        record(restarted,state,judgment='NET_PROGRESS')
    assert calls == ['WORK','WORK']


def test_quiescence_unknown_cannot_transfer(tmp_path, monkeypatch):
    engine, _, state, _ = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine)
    record(engine,state)
    state = repair(engine)
    record(engine,state)
    def unknown(*args):
        raise EngineExecutionError('provider outcome unknown')
    monkeypatch.setattr(engine,'_assert_handoff_quiescent',unknown)
    with pytest.raises(EngineExecutionError,match='unknown'):
        engine.handoff_claude('task',expected_round=3,expected_revision=state.revision,
            candidate_digest=state.candidate_digest)
    assert engine._config('task').get('orchestration_owner','AGY') == 'AGY'


def test_tenth_clean_cycle_keeps_agy_owner(tmp_path):
    engine, _, state, calls = _repair_ready(tmp_path)
    record(engine,state)
    for number in range(2,11):
        state = engine.run('task')
        engine.import_review('task',review=claude_pass(candidate_digest=state.candidate_digest))
        disposition = 'RESOLVED' if number == 10 else 'CARRY'
        state = engine.decide('task',decisions=(FindingDecision('F-1',disposition,number != 10,
            ('value.txt',) if number == 10 else ()),))
        loop = record(engine,state,finding=None,judgment='UNKNOWN')
    assert state.phase == 'CLEAN' and loop['fallback_reason'] is None
    assert engine._config('task').get('orchestration_owner','AGY') == 'AGY'
    with pytest.raises(EngineExecutionError,match='eligible'):
        engine.handoff_claude('task',expected_round=10,expected_revision=state.revision,
            candidate_digest=state.candidate_digest)
    assert len(calls) == 10


def test_critical_regression_requires_admitted_blocker_not_clean(tmp_path):
    engine, _, state, _ = _repair_ready(tmp_path)
    record(engine,state)
    state = engine.run('task')
    engine.import_review('task',review=claude_pass(candidate_digest=state.candidate_digest))
    state = engine.decide('task',decisions=(FindingDecision('F-1','RESOLVED',False,('value.txt',)),))
    with pytest.raises(EngineExecutionError,match='critical'):
        record(engine,state,finding=None,judgment='REGRESSION',critical=True)


@pytest.mark.usefixtures('owned_process_inventory')
def test_current_checkpoint_requires_classification_before_dispatch(tmp_path):
    from pathlib import Path
    engine, config, first, calls = _repair_ready(tmp_path)
    (engine._task_dir('task') / 'provider-evidence').mkdir()
    first = engine.migrate_checkpoint('task',expected_round=first.round_number,
        expected_revision=first.revision,live_workspace_digest=engine._candidate_digest(
            Path(config['canonical_workspace_path'])))
    with pytest.raises(EngineExecutionError,match='classify'):
        engine.run('task')
    record(engine,first)
    assert engine.run('task').round_number == 2
    assert calls == ['WORK','WORK']


def test_cli_progress_contract_binds_real_engine_and_rejects_legacy_payload(tmp_path, monkeypatch):
    from claude_agy_teamwork import cli
    engine, _, state, calls = _repair_ready(tmp_path)
    monkeypatch.setattr(cli,'_engine',lambda _:engine)
    decision_file = tmp_path / 'loop-decision.json'
    failures = [{'condition_id':'value-closure','finding_ids':['F-1'],'rationale':'independent reproduction'}]
    binding = ['--task-id','task','--expected-round','1','--expected-revision',str(state.revision),
        '--candidate-digest',state.candidate_digest]
    decision_file.write_text(json.dumps({'failures':failures}))
    assert cli.main(['record-loop',*binding,'--decision-file',str(decision_file)]) == 2
    decision_file.write_text(json.dumps({'failures':failures,'progress':progress('UNKNOWN')}))
    assert cli.main(['record-loop',*binding,'--decision-file',str(decision_file)]) == 0
    assert cli.main(['handoff-claude',*binding]) == 2
    assert calls == ['WORK']


def legacy_loop(engine, state, *, reason=None):
    config = engine._config('task')
    config['cro_loop'] = {'round_number':state.round_number,'revision':state.revision,
        'candidate_digest':state.candidate_digest,
        'observation_basis':[state.claude_review_ref.digest],
        'failures':[{'condition_id':'value-closure','finding_ids':['F-1'],'rationale':'old association'}],
        'first_failed_round':{'value-closure':1},'condition_findings':{'value-closure':['F-1']},
        'fallback_reason':reason}
    engine._atomic_json(engine._task_dir('task') / 'task.json',config)


def test_old_agy_loop_starts_zero_baseline_without_retroactive_stagnation(tmp_path):
    engine, _, state, _ = _repair_ready(tmp_path)
    state = repair(engine)
    legacy_loop(engine,state,reason='repeated-closure')
    with pytest.raises(EngineExecutionError,match='classify'):
        engine.run('task')
    loop = record(engine,state,judgment='UNKNOWN')
    assert loop['stagnant_repair_streak'] == 0 and loop['fallback_reason'] is None
    assert 'first_failed_round' not in loop
    state = repair(engine)
    assert record(engine,state)['stagnant_repair_streak'] == 1


def test_old_claude_ownership_remains_sticky(tmp_path):
    engine, _, state, _ = _repair_ready(tmp_path)
    legacy_loop(engine,state,reason='repeated-closure')
    engine._atomic_json(engine._task_dir('task') / 'task.json',
        engine._config('task') | {'orchestration_owner':'CLAUDE'})
    with pytest.raises(EngineExecutionError,match='Claude'):
        record(engine,state,judgment='UNKNOWN')
    with pytest.raises(EngineExecutionError,match='Claude'):
        engine.run('task')
    assert engine._config('task')['orchestration_owner'] == 'CLAUDE'


def test_old_agy_round_ten_keeps_completed_round_cap(tmp_path):
    engine, _, state, calls = _repair_ready(tmp_path)
    for number in range(2,11):
        state = engine.run('task')
        engine.import_review('task',review=claude_pass(candidate_digest=state.candidate_digest))
        state = engine.decide('task',decisions=(FindingDecision('F-1','CARRY',True),))
    legacy_loop(engine,state,reason='round-limit')
    loop = record(engine,state,finding=None,judgment='UNKNOWN')
    assert loop['stagnant_repair_streak'] == 0 and loop['fallback_reason'] == 'round-limit'
    with pytest.raises(EngineExecutionError,match='Claude'):
        engine.run('task')
    assert len(calls) == 10



def test_unavailable_comparison_cannot_increment_or_reset_streak(tmp_path):
    engine, _, state, _ = _repair_ready(tmp_path)
    record(engine,state)
    state = repair(engine)
    record(engine,state)
    state = repair(engine)
    for judgment in ('NET_PROGRESS','STAGNATION','REGRESSION'):
        with pytest.raises(EngineExecutionError,match='comparison'):
            engine.record_loop('task',expected_round=state.round_number,
                expected_revision=state.revision,candidate_digest=state.candidate_digest,
                failures=[{'condition_id':'value-closure','finding_ids':['F-1'],'rationale':'observed'}],
                progress=progress(judgment))
    loop = record(engine,state,judgment='UNKNOWN')
    assert loop['stagnant_repair_streak'] == 1


def test_comparison_rejects_unowned_refs_and_stale_before_candidate(tmp_path):
    engine, _, state, _ = _repair_ready(tmp_path)
    record(engine,state)
    prior = engine._config('task')['cro_loop']
    state = repair(engine)
    comparison = {'before_round':1, 'before_candidate_digest':prior['candidate_digest'],
        'after_candidate_digest':state.candidate_digest,
        'before_evidence_refs':['unowned-command-output.json'],
        'after_evidence_refs':[state.claude_review_ref.path]}
    failures = [{'condition_id':'value','finding_ids':['F-1'],'rationale':'observed'}]
    for mutation in (comparison, comparison | {'before_evidence_refs':[
            engine._store('task',1).load().claude_review_ref.path],
            'before_candidate_digest':'0'*64}):
        with pytest.raises(EngineExecutionError,match='comparison'):
            engine.record_loop('task',expected_round=2,expected_revision=state.revision,
                candidate_digest=state.candidate_digest,failures=failures,
                progress=progress(comparison=mutation))



@pytest.mark.parametrize('initial_judgment', ['NET_PROGRESS', 'UNKNOWN'])
def test_same_work_round_audit_replaces_judgment_without_double_stagnation(tmp_path, initial_judgment):
    from tests.test_simple_engine import _make_audit_result
    engine, _, state, calls = _repair_ready(tmp_path)
    record(engine,state)
    state = engine.run('task')
    engine.import_review('task',review=claude_pass(candidate_digest=state.candidate_digest))
    state = engine.decide('task',decisions=(FindingDecision('F-1','RESOLVED',False,('value.txt',)),))
    if initial_judgment == 'UNKNOWN':
        loop = engine.record_loop('task',expected_round=state.round_number,
            expected_revision=state.revision,candidate_digest=state.candidate_digest,
            failures=[],progress=progress('UNKNOWN'))
    else:
        loop = record(engine,state,finding=None,judgment=initial_judgment)
    assert loop['stagnant_repair_streak'] == 0
    engine.audit_executor = lambda *_: _make_audit_result(tmp_path / 'audit-evidence','AUDIT-1')
    engine.audit('task')
    state = engine.reopen('task',decisions=(FindingDecision('AUDIT-1','UPHOLD',True,
        rationale='Independent audit execution found accepted failure',closure_criterion='case passes'),))
    loop = record(engine,state,condition='audited-closure',finding='AUDIT-1')
    assert loop['stagnant_repair_streak_before'] == 0
    assert loop['stagnant_repair_streak'] == 1
    assert record(engine,state,condition='audited-closure',finding='AUDIT-1') == loop
    assert loop['fallback_reason'] is None
    assert calls == ['WORK','WORK']
