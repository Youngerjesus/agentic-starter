"""Offline first-attempt partial recovery; no provider/model success is inferred."""
import json
import shutil
import sys
from pathlib import Path

import pytest
from claude_agy_teamwork import engine, provider_runtime as runtime
from tests.test_native_boost import (_native_stream, _interrupted_current_stream,
                                     independent_parent_transcript_root)
from tests.test_provider_runtime_simple import _current_parent_finish_script
from tests.test_parent_records_only import _deny_descendant_reads


def _partial(tmp_path, state='idle'):
    events = list(map(json.loads, _native_stream(tmp_path).splitlines()))[:-2]
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records = list(map(json.loads, parent.read_text().splitlines()))
    child=events[1]['step_update']['subagent_info']['subagents'][0]
    declaration={'Role':child['role'],'Prompt':child['initial_prompt'],'Model':'inherit','Workspace':'inherit'}
    records=[dict(step_index=0,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at='2026-01-01T00:00:00Z',tool_calls=[dict(name='invoke_subagent',args={'Subagents':[declaration]})]),
             dict(step_index=1,source='MODEL',type='GENERIC',status='DONE',created_at='2026-01-01T00:00:00Z',content='Created At: 2026-01-01T00:00:00Z\nCompleted At: 2026-01-01T00:00:00Z\nCreated the following subagents:\n'+json.dumps({'conversationId':child['conversation_id'],'logAbsoluteUri':child['log_uri'],'workspaceUris':['file:///workspace']}))]
    stamp='2026-01-01T00:00:03Z'
    body='You have 1 active subagent(s):\n'+json.dumps([{'conversationId':'native-child','state':state}])
    records.extend([
        dict(step_index=4,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at=stamp,
             tool_calls=[dict(name='manage_subagents',args={'Action':'list'})]),
        dict(step_index=5,source='MODEL',type='GENERIC',status='DONE',created_at=stamp,
             content=f'Created At: {stamp}\nCompleted At: {stamp}\n'+body),
    ])
    parent.write_text('\n'.join(map(json.dumps,records)))
    return '\n'.join(map(json.dumps,events)),parent




@pytest.mark.parametrize('identity',[None,'', 'wrong'])
def test_unallocated_active_then_exact_done_identity(tmp_path,identity):
    old,_=_partial(tmp_path)
    events=list(map(json.loads,old.splitlines()))
    active=json.loads(json.dumps(events[1]));active['step_update']['state']='ACTIVE'
    child=active['step_update']['subagent_info']['subagents'][0]
    child['conversation_id']=identity;child['log_uri']=identity
    events.insert(1,active)
    stream='\n'.join(map(json.dumps,events))
    if identity=='wrong':
        with pytest.raises(ValueError,match='identity'):runtime._native_parent_evidence(stream)
    else:assert runtime._native_parent_evidence(stream).conversation=='conversation-1'


def test_background_command_notice_parses_log_uri():
    assert runtime._native_command_finished('Task id "conversation-1/task-2" finished with result:\n\nThe command exited with code 0.\nOutput:\nok\nLog: file:///tmp/log', 'conversation-1/task-2', {})


@pytest.mark.parametrize('state',['idle','running','unknown'])
def test_partial_parent_admission_requires_settled_delegation(tmp_path,state):
    old,_=_partial(tmp_path,state)
    if state=='idle':assert runtime.require_interrupted_native_boost_stop(old,'conversation-1')
    else:
        with pytest.raises(ValueError,match='delegation'):runtime.require_interrupted_native_boost_stop(old,'conversation-1')




@pytest.mark.parametrize('status',['empty','malformed','unbound'])
def test_partial_without_delegation_rejects_unknown_management_observation(tmp_path,status):
    old,parent=_partial(tmp_path)
    first=json.loads(old.splitlines()[0])
    records=list(map(json.loads,parent.read_text().splitlines()))[-2:]
    body=('You have 0 active subagent(s):\n[]' if status=='empty' else
          'Unrecognized provider status' if status=='malformed' else
          'You have 1 active subagent(s):\n'+json.dumps([{'conversationId':'unbound','state':'idle'}]))
    records[-1]['content']='Created At: 2026-01-01T00:00:03Z\nCompleted At: 2026-01-01T00:00:03Z\n'+body
    parent.write_text('\n'.join(map(json.dumps,records)))
    if status=='empty':assert runtime.require_interrupted_native_boost_stop(json.dumps(first),'conversation-1')
    else:
        with pytest.raises(ValueError,match='delegation'):
            runtime.require_interrupted_native_boost_stop(json.dumps(first),'conversation-1')




@pytest.mark.parametrize('recipient',['native-child','unknown-external-producer'])
def test_partial_message_recipient_needs_exact_post_message_status(tmp_path,recipient):
    old,parent=_partial(tmp_path)
    records=list(map(json.loads,parent.read_text().splitlines()))
    records.extend([
        dict(step_index=6,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at='2026-01-01T00:00:04Z',tool_calls=[dict(name='send_message',args={'Recipient':recipient,'Message':'Continue work'})]),
        dict(step_index=7,source='MODEL',type='GENERIC',status='DONE',created_at='2026-01-01T00:00:04Z',content='Created At: 2026-01-01T00:00:04Z\nCompleted At: 2026-01-01T00:00:04Z\nMessage sent successfully.'),
        dict(step_index=8,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at='2026-01-01T00:00:05Z',tool_calls=[dict(name='manage_subagents',args={'Action':'list'})]),
        dict(step_index=9,source='MODEL',type='GENERIC',status='DONE',created_at='2026-01-01T00:00:05Z',content='Created At: 2026-01-01T00:00:05Z\nCompleted At: 2026-01-01T00:00:05Z\nYou have 1 active subagent(s):\n'+json.dumps([{'conversationId':'native-child','state':'idle'}])),
    ])
    parent.write_text('\n'.join(map(json.dumps,records)))
    if recipient=='native-child':assert runtime.require_interrupted_native_boost_stop(old,'conversation-1')
    else:
        with pytest.raises(ValueError,match='delegation'):runtime.require_interrupted_native_boost_stop(old,'conversation-1')





def _binding_owner_case(tmp_path,successor,latest=True):
    if successor:
        from tests.test_producing_handoff import _prepared,_bindings
        harness,_,_,state,_=_prepared(tmp_path)
        (harness._task_dir('task')/'provider-evidence').mkdir(exist_ok=True)
        harness.prepare_handoff('task',**_bindings(harness,state))
        store=harness._store('task',state.round_number);store.reserve_handoff_start()
        return harness,'task',store
    source=tmp_path/'source';source.mkdir();(source/'value.txt').write_text('partial')
    def project(root,dest,scopes):
        dest.mkdir(parents=True);shutil.copyfile(source/'value.txt',dest/'value.txt');return dest
    harness=engine.SimpleHarnessEngine(source,projector=project)
    harness.init_task('task',goal='Work',scopes=('value.txt',),latest_checkpoint=latest)
    def before_init(*_):raise RuntimeError('before init')
    harness.agy_executor=before_init
    with pytest.raises(RuntimeError,match='before init'):harness.run('task')
    return harness,'task',harness._store('task',1)


@pytest.mark.usefixtures('owned_process_inventory')
@pytest.mark.parametrize('successor',[False,True])
@pytest.mark.parametrize('fault',['task-before','task-after','round-after'])
def test_binding_receipt_restores_actual_partial_write(tmp_path,monkeypatch,successor,fault):
    harness,task_id,store=_binding_owner_case(tmp_path,successor)
    before=store.load();task_before=harness._config(task_id).get('conversation_id');receipt={};fired=[]
    atomic=harness._atomic_json;write=store._write_state
    def task_write(path,value):
        if path.name=='task.json' and value.get('conversation_id')=='new-parent' and not fired:
            fired.append(fault)
            if fault=='task-after':atomic(path,value)
            raise OSError('injected task write')
        return atomic(path,value)
    def round_write(state):
        result=write(state)
        if state.conversation_id=='new-parent' and not fired:
            fired.append(fault);raise OSError('injected round write')
        return result
    if fault.startswith('task'):monkeypatch.setattr(harness,'_atomic_json',task_write)
    else:monkeypatch.setattr(store,'_write_state',round_write)
    with harness._task_operation(task_id):
        with pytest.raises(OSError,match='injected'):
            harness._bind_observed_conversation(task_id,store,'new-parent',replace_task_binding=successor,receipt=receipt)
        assert receipt['round_status']=='committed'
        assert receipt['task_status']==('committed' if fault=='task-after' else 'unchanged')
        harness._restore_observed_conversation(task_id,store,receipt)
    actual=store.load()
    assert actual.conversation_id==before.conversation_id
    assert actual.active_operation==before.active_operation
    assert actual.revision>before.revision
    assert harness._config(task_id).get('conversation_id')==task_before
    assert actual.repair_obligations==before.repair_obligations
    assert actual.production_handoff==before.production_handoff


@pytest.mark.usefixtures('owned_process_inventory')
@pytest.mark.parametrize('successor',[False,True])
def test_binding_restoration_rejects_owner_drift(tmp_path,successor):
    harness,task_id,store=_binding_owner_case(tmp_path,successor);receipt={}
    with harness._task_operation(task_id):
        harness._bind_observed_conversation(task_id,store,'new-parent',replace_task_binding=successor,receipt=receipt)
        path=harness._task_dir(task_id)/'task.json';changed=json.loads(path.read_text());changed['conversation_id']='competing';path.write_text(json.dumps(changed))
        before=store.state_path.read_bytes()
        with pytest.raises(engine.EngineExecutionError,match='drift'):
            harness._restore_observed_conversation(task_id,store,receipt)
        assert path.read_text()==json.dumps(changed) and store.state_path.read_bytes()==before




@pytest.mark.usefixtures('owned_process_inventory')
@pytest.mark.parametrize('successor',[False,True])
@pytest.mark.parametrize('fault',['task','round'])
def test_restoration_committed_but_raised_retains_owned_delta(tmp_path,monkeypatch,successor,fault):
    harness,task_id,store=_binding_owner_case(tmp_path,successor);receipt={};before=store.load();task_before=harness._config(task_id)['conversation_id']
    with harness._task_operation(task_id):
        harness._bind_observed_conversation(task_id,store,'new-parent',replace_task_binding=successor,receipt=receipt)
        atomic=harness._atomic_json;write=store._write_state
        def task_write(path,value):
            result=atomic(path,value)
            if path.name=='task.json':raise OSError('restore committed task')
            return result
        def round_write(state):
            result=write(state);raise OSError('restore committed round')
        if fault=='task':monkeypatch.setattr(harness,'_atomic_json',task_write)
        else:monkeypatch.setattr(store,'_write_state',round_write)
        with pytest.raises(OSError,match='restore committed'):
            harness._restore_observed_conversation(task_id,store,receipt)
    assert receipt['round_restore_status']=='committed'
    assert store.load().conversation_id==before.conversation_id
    assert store.load().active_operation==before.active_operation
    if fault=='task':
        assert receipt['task_restore_status']=='committed' and harness._config(task_id)['conversation_id']==task_before
    else:
        assert harness._config(task_id)['conversation_id']=='new-parent' # Explicit storage failure, never fabricate cross-file success.


@pytest.mark.usefixtures('owned_process_inventory')
@pytest.mark.parametrize('drift',['revision','unreadable'])
def test_round_restore_drift_or_unreadable_never_overwrites(tmp_path,drift):
    harness,task_id,store=_binding_owner_case(tmp_path,False);receipt={}
    with harness._task_operation(task_id):
        harness._bind_observed_conversation(task_id,store,'new-parent',receipt=receipt)
        content=json.loads(store.state_path.read_text());content['revision']+=1
        store.state_path.write_text(json.dumps(content) if drift=='revision' else '{broken')
        before=store.state_path.read_bytes();task_before=(harness._task_dir(task_id)/'task.json').read_bytes()
        with pytest.raises(Exception):harness._restore_observed_conversation(task_id,store,receipt)
        assert store.state_path.read_bytes()==before and (harness._task_dir(task_id)/'task.json').read_bytes()==task_before


@pytest.mark.usefixtures('owned_process_inventory')
def test_preexisting_binding_is_not_owned_by_invalid_attempt(tmp_path):
    harness,task_id,store=_binding_owner_case(tmp_path,False)
    with harness._task_operation(task_id):
        harness._bind_observed_conversation(task_id,store,'established')
        before=store.state_path.read_bytes();task_before=(harness._task_dir(task_id)/'task.json').read_bytes();receipt={}
        harness._bind_observed_conversation(task_id,store,'established',receipt=receipt)
        harness._restore_observed_conversation(task_id,store,receipt)
        assert receipt['round_status']==receipt['task_status']=='unchanged'
        assert store.state_path.read_bytes()==before and (harness._task_dir(task_id)/'task.json').read_bytes()==task_before











@pytest.mark.parametrize('state',['idle','running','unknown'])
def test_partial_recovery_uses_exact_bound_event_format_authority(tmp_path,state):
    from tests.test_native_boost import _exact_bound_event_format_stream
    path,parent,events=_exact_bound_event_format_stream(tmp_path,'req057-remove-general-ui')
    stamp='2026-01-01T00:00:03Z'
    body='You have 1 active subagent(s):\n'+json.dumps([{'conversationId':'native-child','state':state}])
    parent=parent[:-2]+[
        dict(step_index=4,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at=stamp,tool_calls=[dict(name='manage_subagents',args={'Action':'list'})]),
        dict(step_index=5,source='MODEL',type='GENERIC',status='DONE',created_at=stamp,content=f'Created At: {stamp}\nCompleted At: {stamp}\n'+body),
    ]
    path.write_text('\n'.join(map(json.dumps,parent)))
    stream='\n'.join(map(json.dumps,events[:-2]))
    if state=='idle': assert runtime.require_interrupted_native_boost_stop(stream,'conversation-1')
    else:
        with pytest.raises(ValueError,match='delegation'): runtime.require_interrupted_native_boost_stop(stream,'conversation-1')
