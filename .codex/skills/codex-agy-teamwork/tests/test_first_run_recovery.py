"""Offline first-attempt partial recovery; no provider/model success is inferred."""
import json
import shutil
import sys
from pathlib import Path

import pytest
from codex_agy_teamwork import engine, provider_runtime as runtime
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


@pytest.mark.lifecycle
@pytest.mark.parametrize('case',['nonzero','deadline','no-newline','empty','conflict','malformed','missing-activation','exit-zero'])
def test_partial_error_retains_only_genuine_acquisition(tmp_path,case,record_property):
    workspace=tmp_path/'workspace';workspace.mkdir()
    first={'event':'init','conversation_id':'conversation-1','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}
    stream=json.dumps(first)
    if case=='empty':stream=''
    if case=='missing-activation':stream=json.dumps({**first,'init':{}})
    if case=='conflict':stream+='\n'+json.dumps({**first,'conversation_id':'wrong-parent'})
    if case=='malformed':stream+='\n{broken'
    script='#!'+sys.executable+'\nimport sys,time\nfrom pathlib import Path\nPath("partial.txt").write_text("preserved")\n'
    script+=f'sys.stdout.write({stream!r}'+("" if case=='no-newline' else "+'\\n'")+');sys.stdout.flush()\n'
    script+='time.sleep(5)\n' if case in {'deadline','no-newline'} else ('raise SystemExit(0)\n' if case=='exit-zero' else 'raise SystemExit(23)\n')
    executable=tmp_path/'fake-agy';executable.write_text(script);executable.chmod(0o755)
    with pytest.raises(runtime.ProviderCompletionError) as caught:
        runtime.run_agy_process(runtime.build_agy_argv(str(executable),'work',timeout_seconds=1),
            cwd=workspace,evidence_root=tmp_path/'evidence',hard_timeout_seconds=1)
    error=caught.value
    assert error.invocation_started_at
    assert isinstance(error.returncode,int)
    assert error.termination_reason==('deadline' if case in {'deadline','no-newline'} else 'exit-zero' if case=='exit-zero' else 'nonzero-exit')
    assert error.closure.quiescent
    if case in {'nonzero','deadline','no-newline','exit-zero'}:
        assert error.result.conversation_id=='conversation-1'
        assert error.result.finish is None
    else:assert error.result is None
    assert (workspace/'partial.txt').read_text()=='preserved'
    record_property('acquired_binding',case in {'nonzero','deadline','no-newline','exit-zero'})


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


@pytest.mark.lifecycle
@pytest.mark.parametrize('fresh_defect',['valid','no-newline','missing-finish','wrong-parent','reactivated','stale-finish'])
def test_real_closed_partial_attempt_one_shot_same_parent(tmp_path,monkeypatch,record_property,fresh_defect):
    source=tmp_path/'source';(source/'src').mkdir(parents=True);(source/'src/value.txt').write_text('original')
    def project(root,dest,scopes):
        dest.mkdir(parents=True);shutil.copytree(source/'src',dest/'src');return dest
    harness=engine.SimpleHarnessEngine(source,projector=project,agy_timeout_seconds=1 if fresh_defect=='no-newline' else 10)
    harness.init_task('partial-first',goal='Work',scopes=('src',),latest_checkpoint=True)
    old,parent=_partial(tmp_path)
    saved_parent=parent.read_text()
    fresh=_interrupted_current_stream(tmp_path)
    current_parent=parent.read_text();parent.write_text(saved_parent)
    if fresh_defect=='missing-finish':
        fresh=[e for e in fresh if e.get('step_update',{}).get('step_type')!='finish']
        current_parent='\n'.join(line for line in current_parent.splitlines() if json.loads(line)['step_index']<98)
    if fresh_defect=='wrong-parent':fresh[0]['conversation_id']='wrong-parent'
    if fresh_defect=='reactivated':fresh[0]['init']=json.loads(old.splitlines()[0])['init']
    calls=tmp_path/'calls.json';executable=tmp_path/'fake-agy'
    finish_script='' if fresh_defect=='stale-finish' else _current_parent_finish_script(parent)
    if fresh_defect=='no-newline':old=old.splitlines()[0]
    first_output=(f'    sys.stdout.write({old!r});sys.stdout.flush();time.sleep(5)\n' if fresh_defect=='no-newline' else f'    print({old!r},flush=True)\n    raise SystemExit(23)\n')
    executable.write_text('#!'+sys.executable+'\nimport json,sys,time\nfrom pathlib import Path\n'
        +f'path=Path({str(calls)!r});calls=json.loads(path.read_text()) if path.exists() else []\n'
        +'calls.append(sys.argv[1:]);path.write_text(json.dumps(calls))\n'
        +'if len(calls)==1:\n    Path("src/partial.txt").write_text("preserved")\n'
        +first_output
        +f'Path({str(parent)!r}).write_text({current_parent!r})\n'+finish_script
        +f'print({chr(10).join(map(json.dumps,fresh))!r},flush=True)\n')
    executable.chmod(0o755);original_which=shutil.which
    monkeypatch.setattr(engine.shutil,'which',lambda name:str(executable) if name=='agy' else original_which(name))
    with pytest.raises(RuntimeError,match='did not complete successfully'):harness.run('partial-first')
    state=harness.status('partial-first');workspace=harness._require_canonical_workspace(harness._config('partial-first'))
    original=next(harness._task_dir('partial-first').glob('provider-evidence/work-*'))
    outcome=json.loads((original/'outcome.json').read_text())
    assert outcome['conversation_id']=='conversation-1'
    assert outcome['settled'] is False and outcome['invocation_started_at']
    assert (outcome['termination_reason']=='deadline' and outcome['returncode']<0) if fresh_defect=='no-newline' else outcome['returncode']==23
    before={p.name:p.read_bytes() for p in original.iterdir() if p.is_file()}
    binding=dict(interrupted_attempt=original.name,expected_round=state.round_number,expected_revision=state.revision,expected_conversation=state.conversation_id)
    for changed in ({'expected_revision':state.revision+1},{'expected_round':state.round_number+1},{'expected_conversation':'wrong-parent'}):
        with pytest.raises(engine.EngineExecutionError):harness.run('partial-first',**{**binding,**changed})
    with pytest.raises(engine.EngineExecutionError):harness.run('partial-first')
    assert len(json.loads(calls.read_text()))==1
    if fresh_defect in {'valid','no-newline'}:
        safety_cases=0
        stream_path=original/'agy.stdout.ndjson'
        original_stream=stream_path.read_bytes()
        old_events=list(map(json.loads,original_stream.decode().splitlines()))
        bad_streams=['', '{broken', '\n'.join(map(json.dumps,[{**old_events[0],'init':{}},*old_events[1:]])),
                     '\n'.join(map(json.dumps,[old_events[0],old_events[0],*old_events[1:]]))]
        for bad in bad_streams:
            stream_path.write_text(bad)
            with pytest.raises(engine.EngineExecutionError):harness.run('partial-first',**binding)
            safety_cases+=1
        stream_path.write_bytes(original_stream)
        parent_records=list(map(json.loads,saved_parent.splitlines()))
        for defect in ('running','unknown','missing-ack','finish','background','trailing-call','reactivation'):
            bad=json.loads(json.dumps(parent_records))
            if defect in {'running','unknown'}:
                bad[-1]['content']=bad[-1]['content'].replace('"idle"',json.dumps(defect))
            elif defect=='missing-ack':bad[-1]['status']='RUNNING'
            elif defect=='finish':bad[-2]['tool_calls']=[dict(name='finish',args={})]
            elif defect in {'trailing-call','reactivation'}:
                call=dict(name='send_message',args={'Recipient':'native-child','Message':'Continue work'}) if defect=='reactivation' else dict(name='view_file',args={'AbsolutePath':'/workspace/src/value.txt'})
                bad.append(dict(step_index=6,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at='2026-01-01T00:00:04Z',tool_calls=[call]))
                if defect=='reactivation':
                    bad.append(dict(step_index=7,source='MODEL',type='GENERIC',status='DONE',created_at='2026-01-01T00:00:04Z',content='Created At: 2026-01-01T00:00:04Z\nCompleted At: 2026-01-01T00:00:04Z\nMessage sent successfully.'))
            else:
                bad.extend([dict(step_index=6,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at='2026-01-01T00:00:04Z',tool_calls=[dict(name='run_command',args={'CommandLine':'sleep 60'})]),
                            dict(step_index=7,source='MODEL',type='GENERIC',status='RUNNING',created_at='2026-01-01T00:00:04Z',content='Tool is running as a background task with task id: conversation-1/task-7')])
            parent.write_text('\n'.join(map(json.dumps,bad)))
            with pytest.raises(engine.EngineExecutionError):harness.run('partial-first',**binding)
            safety_cases+=1
        parent.write_text(saved_parent)
        registry=original/'execution-unit/execution-unit-registry.json'
        registry_bytes=registry.read_bytes();closure=original/'execution-unit/execution-unit-closure.json';closure_bytes=closure.read_bytes()
        for changed in ('UNCERTAIN','ACTIVE','missing-closure','wrong-closure'):
            if changed in {'UNCERTAIN','ACTIVE'}:
                value=json.loads(registry_bytes);value['state']=changed;registry.write_text(json.dumps(value))
            elif changed=='missing-closure':closure.unlink()
            else:
                value=json.loads(closure_bytes);value['unit_id']='wrong-unit';closure.write_text(json.dumps(value))
            with pytest.raises(engine.EngineExecutionError):harness.run('partial-first',**binding)
            registry.write_bytes(registry_bytes);closure.write_bytes(closure_bytes);safety_cases+=1
        other=original.parent/('work-'+'0'*32);other.mkdir()
        (other/'outcome.json').write_bytes((original/'outcome.json').read_bytes())
        with pytest.raises(engine.EngineExecutionError):harness.run('partial-first',**binding)
        shutil.rmtree(other);safety_cases+=1
        assert len(json.loads(calls.read_text()))==1
        record_property('predispatch_safety_rejections',safety_cases)
    reads=_deny_descendant_reads(monkeypatch,[tmp_path/'native-child',tmp_path/'new-child',tmp_path/'fresh/native-child'])
    if fresh_defect in {'valid','no-newline'}:
        frozen=harness.run('partial-first',**binding)
        assert frozen.phase=='FROZEN' and frozen.conversation_id=='conversation-1'
        recovered=next(p for p in original.parent.glob('work-*') if p!=original)
        completed=json.loads((recovered/'outcome.json').read_text())
        assert completed['native_prior_refs']==[str(original)] and completed['settled'] is True
        runtime.require_completed_interrupted_native_boost((original/'agy.stdout.ndjson').read_text(),(recovered/'agy.stdout.ndjson').read_text(),'conversation-1',completed['finish'])
        # Ordinary history can reconstruct the genuine partial activation.
        reconstructed=runtime.combine_native_boost_streams([(original/'agy.stdout.ndjson').read_text()],(recovered/'agy.stdout.ndjson').read_text())
        assert runtime.parse_agy_stream(reconstructed,native_boost=True)[0]
        continuation='\n'.join(map(json.dumps,[fresh[0],{'event':'result','result':{'conversation_id':'conversation-1','status':'SUCCESS'}}]))
        withdrawn=runtime.combine_native_boost_streams([(original/'agy.stdout.ndjson').read_text(),(recovered/'agy.stdout.ndjson').read_text()],continuation,withdrawn_finish_steps={1:99})
        assert not any(e.get('step_update',{}).get('step_type')=='finish' for e in map(json.loads,withdrawn.splitlines()))
        # The prior invocation stays recheckable across a later round's unfinished call.
        history=list(map(json.loads,parent.read_text().splitlines()))
        from datetime import timedelta
        later=(max(runtime._provider_timestamp(r['created_at']) for r in history)+timedelta(seconds=1)).isoformat()
        history.append(dict(step_index=100,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at=later,tool_calls=[dict(name='view_file',args={'AbsolutePath':'/workspace/source'})]))
        parent.write_text('\n'.join(map(json.dumps,history)))
        runtime.require_completed_interrupted_native_boost((original/'agy.stdout.ndjson').read_text(),(recovered/'agy.stdout.ndjson').read_text(),'conversation-1',completed['finish'],completed_round=True)
        runtime.require_completed_interrupted_native_boost((original/'agy.stdout.ndjson').read_text(),(recovered/'agy.stdout.ndjson').read_text(),'conversation-1',completed['finish'],withdrawn_at=later)
    else:
        with pytest.raises((RuntimeError,ValueError)):harness.run('partial-first',**binding)
        with pytest.raises((RuntimeError,ValueError)):harness.run('partial-first',**binding)
    assert len(json.loads(calls.read_text()))==2
    assert before=={p.name:p.read_bytes() for p in original.iterdir() if p.is_file()}
    assert (workspace/'src/partial.txt').read_text()=='preserved'
    assert (source/'src/value.txt').read_text()=='original'
    argv=json.loads(calls.read_text());assert sum(any(a.startswith('--print=/boost ') for a in call) for call in argv)==1
    assert '--conversation=conversation-1' in argv[1] and '--new-project' not in argv[1]
    assert reads==[]
    record_property('launches',len(argv));record_property('boost_launches',1);record_property('child_reads',len(reads))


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


@pytest.mark.lifecycle
@pytest.mark.parametrize('case',['valid-newline','no-newline','missing-activation','conflicting-init','malformed-tail'])
def test_engine_commits_only_valid_acquisition_to_task_and_round(tmp_path,monkeypatch,record_property,case):
    source=tmp_path/'source';(source/'src').mkdir(parents=True);(source/'src/value.txt').write_text('original')
    def project(root,dest,scopes):
        dest.mkdir(parents=True);shutil.copytree(source/'src',dest/'src');return dest
    harness=engine.SimpleHarnessEngine(source,projector=project,agy_timeout_seconds=1)
    harness.init_task('binding',goal='Work',scopes=('src',),latest_checkpoint=True)
    init={'event':'init','conversation_id':'original-parent','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}
    if case=='missing-activation':init['init']={}
    stream=json.dumps(init)
    if case=='conflicting-init':stream+='\n'+json.dumps({**init,'conversation_id':'wrong-parent'})
    if case=='malformed-tail':stream+='\n{broken'
    executable=tmp_path/'fake-agy';calls=tmp_path/'calls.json'
    executable.write_text('#!'+sys.executable+'\nimport sys,time,json\nfrom pathlib import Path\n'
        +f'Path({str(calls)!r}).write_text(json.dumps([sys.argv[1:]]))\n'
        +'Path("src/partial.txt").write_text("preserved")\n'
        +f'sys.stdout.write({stream!r}'+("" if case=='no-newline' else "+'\\n'")+');sys.stdout.flush()\n'
        +('time.sleep(5)\n' if case=='no-newline' else 'raise SystemExit(23)\n'))
    executable.chmod(0o755);original_which=shutil.which
    monkeypatch.setattr(engine.shutil,'which',lambda name:str(executable) if name=='agy' else original_which(name))
    with pytest.raises(runtime.ProviderCompletionError) as caught:harness.run('binding')
    state=harness.status('binding');config=harness._config('binding')
    evidence=next(harness._task_dir('binding').glob('provider-evidence/work-*'))
    outcome=json.loads((evidence/'outcome.json').read_text())
    expected='original-parent' if case in {'valid-newline','no-newline'} else None
    assert config.get('conversation_id')==state.conversation_id==outcome.get('conversation_id')==expected
    assert getattr(caught.value.result,'conversation_id',None)==expected
    assert outcome['invocation_started_at'] and isinstance(outcome['returncode'],int)
    assert outcome['settled'] is False and outcome['finish'] is None
    workspace=harness._require_canonical_workspace(config)
    assert (workspace/'src/partial.txt').read_text()=='preserved'
    assert len(json.loads(calls.read_text()))==1
    record_property('acquired_conversation',expected);record_property('durable_task_conversation',config.get('conversation_id'))
    record_property('durable_round_conversation',state.conversation_id);record_property('outcome_conversation',outcome.get('conversation_id'))
    record_property('launches',1);record_property('partial_preserved',True)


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


@pytest.mark.lifecycle
@pytest.mark.parametrize('successor',[False,True])
def test_valid_prefix_visible_while_actual_producer_live(tmp_path,monkeypatch,record_property,successor):
    import threading,time
    if successor:
        from tests.test_producing_handoff import _prepared,_bindings
        harness,_,_,state,_=_prepared(tmp_path)
        (harness._task_dir('task')/'provider-evidence').mkdir(exist_ok=True)
        harness.prepare_handoff('task',**_bindings(harness,state));task_id='task'
        harness.agy_executor=harness._execute_agy
    else:
        source=tmp_path/'source';(source/'src').mkdir(parents=True);(source/'src/value.txt').write_text('original')
        def project(root,dest,scopes):
            dest.mkdir(parents=True);shutil.copytree(source/'src',dest/'src');return dest
        harness=engine.SimpleHarnessEngine(source,projector=project,agy_timeout_seconds=10)
        harness.init_task('live',goal='Work',scopes=('src',),latest_checkpoint=True);task_id='live'
    workspace=harness._require_canonical_workspace(harness._config(task_id))
    marker=tmp_path/'emitted';release=tmp_path/'release';observations={}
    executable=tmp_path/'fake-agy'
    init={'event':'init','conversation_id':'live-parent','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}
    executable.write_text('#!'+sys.executable+'\nimport time\nfrom pathlib import Path\n'
        +f'print({json.dumps(init)!r},flush=True)\nPath({str(marker)!r}).write_text("yes")\n'
        +f'while not Path({str(release)!r}).exists():time.sleep(.02)\nraise SystemExit(23)\n')
    executable.chmod(0o755);which=shutil.which
    monkeypatch.setattr(engine.shutil,'which',lambda name:str(executable) if name=='agy' else which(name))
    def watch():
        until=time.monotonic()+4
        while not marker.exists() and time.monotonic()<until:time.sleep(.02)
        while time.monotonic()<until:
            state=harness._status_unchecked(task_id);config=harness._config(task_id)
            if state and config.get('conversation_id')==state.conversation_id=='live-parent':
                observations.update(task=config.get('conversation_id'),round=state.conversation_id,operation=state.active_operation);break
            time.sleep(.02)
        observations['init_emitted']=marker.exists();release.write_text('release')
    watcher=threading.Thread(target=watch);watcher.start()
    try:
        with pytest.raises(runtime.ProviderCompletionError):harness.run(task_id)
    finally:
        release.write_text('release');watcher.join(timeout=5)
    assert observations.get('task')==observations.get('round')=='live-parent'
    assert observations['operation'] is None
    record_property('live_identity',json.dumps(observations));record_property('launches',1)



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


@pytest.mark.parametrize('successor',[False,True])
@pytest.mark.parametrize('fault',['task-before','task-after','round-after'])
@pytest.mark.usefixtures("semantic_process_observer")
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


@pytest.mark.parametrize('successor',[False,True])
@pytest.mark.usefixtures("semantic_process_observer")
def test_binding_restoration_rejects_owner_drift(tmp_path,successor):
    harness,task_id,store=_binding_owner_case(tmp_path,successor);receipt={}
    with harness._task_operation(task_id):
        harness._bind_observed_conversation(task_id,store,'new-parent',replace_task_binding=successor,receipt=receipt)
        path=harness._task_dir(task_id)/'task.json';changed=json.loads(path.read_text());changed['conversation_id']='competing';path.write_text(json.dumps(changed))
        before=store.state_path.read_bytes()
        with pytest.raises(engine.EngineExecutionError,match='drift'):
            harness._restore_observed_conversation(task_id,store,receipt)
        assert path.read_text()==json.dumps(changed) and store.state_path.read_bytes()==before


@pytest.mark.lifecycle
@pytest.mark.parametrize('case',['malformed','conflicting','no-newline'])
def test_actual_successor_acquisition_reconciliation(tmp_path,monkeypatch,record_property,case):
    from tests.test_producing_handoff import _prepared,_bindings
    harness,_,_,prior,_=_prepared(tmp_path)
    (harness._task_dir('task')/'provider-evidence').mkdir(exist_ok=True)
    harness.prepare_handoff('task',**_bindings(harness,prior))
    before_task=harness._config('task')['conversation_id'];reservations=[]
    original=harness._bind_handoff_observation
    def capture(task,store,observed,predecessor,**kwargs):
        reservations.append(store.load().active_operation)
        return original(task,store,observed,predecessor,**kwargs)
    monkeypatch.setattr(harness,'_bind_handoff_observation',capture)
    init={'event':'init','conversation_id':'successor-parent','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}
    stdout=json.dumps(init)
    if case=='malformed':stdout+='\n{broken'
    if case=='conflicting':stdout+='\n'+json.dumps({**init,'conversation_id':'wrong'})
    executable=tmp_path/'fake-agy';calls=tmp_path/'calls.json'
    executable.write_text('#!'+sys.executable+'\nimport json,time,sys\nfrom pathlib import Path\n'
        +f'Path({str(calls)!r}).write_text(json.dumps([sys.argv[1:]]))\nPath("value.txt").write_text("partial preserved")\n'
        +f'sys.stdout.write({stdout!r}'+("" if case=='no-newline' else "+'\\n'")+');sys.stdout.flush()\n'
        +('time.sleep(5)\n' if case=='no-newline' else 'raise SystemExit(23)\n'))
    executable.chmod(0o755);which=shutil.which
    monkeypatch.setattr(engine.shutil,'which',lambda name:str(executable) if name=='agy' else which(name))
    harness.agy_executor=harness._execute_agy;harness.agy_timeout_seconds=1 if case=='no-newline' else 10
    with pytest.raises(runtime.ProviderCompletionError):harness.run('task')
    state=harness.status('task')
    if case=='no-newline':
        assert state.conversation_id==harness._config('task')['conversation_id']=='successor-parent'
        assert state.active_operation is None
    else:
        assert state.conversation_id is None and harness._config('task')['conversation_id']==before_task
        assert len(reservations)==1 and state.active_operation==reservations[0]
        assert state.active_operation.kind=='HANDOFF_START'
        with pytest.raises(engine.EngineExecutionError,match='unknown'):harness.run('task')
    assert (harness._require_canonical_workspace(harness._config('task'))/'value.txt').read_text()=='partial preserved'
    assert len(json.loads(calls.read_text()))==1
    record_property('launches',1);record_property('restored_unknown',case!='no-newline')


@pytest.mark.parametrize('successor',[False,True])
@pytest.mark.parametrize('fault',['task','round'])
@pytest.mark.usefixtures("semantic_process_observer")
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


@pytest.mark.parametrize('drift',['revision','unreadable'])
@pytest.mark.usefixtures("semantic_process_observer")
def test_round_restore_drift_or_unreadable_never_overwrites(tmp_path,drift):
    harness,task_id,store=_binding_owner_case(tmp_path,False);receipt={}
    with harness._task_operation(task_id):
        harness._bind_observed_conversation(task_id,store,'new-parent',receipt=receipt)
        content=json.loads(store.state_path.read_text());content['revision']+=1
        store.state_path.write_text(json.dumps(content) if drift=='revision' else '{broken')
        before=store.state_path.read_bytes();task_before=(harness._task_dir(task_id)/'task.json').read_bytes()
        with pytest.raises(Exception):harness._restore_observed_conversation(task_id,store,receipt)
        assert store.state_path.read_bytes()==before and (harness._task_dir(task_id)/'task.json').read_bytes()==task_before


@pytest.mark.usefixtures("semantic_process_observer")
def test_preexisting_binding_is_not_owned_by_invalid_attempt(tmp_path):
    harness,task_id,store=_binding_owner_case(tmp_path,False)
    with harness._task_operation(task_id):
        harness._bind_observed_conversation(task_id,store,'established')
        before=store.state_path.read_bytes();task_before=(harness._task_dir(task_id)/'task.json').read_bytes();receipt={}
        harness._bind_observed_conversation(task_id,store,'established',receipt=receipt)
        harness._restore_observed_conversation(task_id,store,receipt)
        assert receipt['round_status']==receipt['task_status']=='unchanged'
        assert store.state_path.read_bytes()==before and (harness._task_dir(task_id)/'task.json').read_bytes()==task_before


@pytest.mark.lifecycle
@pytest.mark.parametrize('latest',[False,True])
@pytest.mark.parametrize('defect',['malformed','conflicting'])
def test_actual_invalid_prebound_attempt_preserves_authoritative_identity(tmp_path,latest,defect,record_property):
    harness,task_id,store=_binding_owner_case(tmp_path,False,latest=latest)
    with harness._task_operation(task_id):harness._bind_observed_conversation(task_id,store,'established')
    before=store.load();before_task=harness._config(task_id)['conversation_id']
    init={'event':'init','conversation_id':'established','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}
    stdout=json.dumps(init)+'\n'+('{broken' if defect=='malformed' else json.dumps({**init,'conversation_id':'wrong'}))
    executable=tmp_path/'fake-agy';executable.write_text('#!'+sys.executable+'\n'+f'print({stdout!r},flush=True)\nraise SystemExit(23)\n');executable.chmod(0o755)
    def actual(kind,prompt,cwd,conversation,observe):
        assert conversation=='established'
        return runtime.run_agy_process(runtime.build_agy_argv(str(executable),prompt,timeout_seconds=10,conversation_id=conversation,boost_continuation=True),cwd=cwd,
            evidence_root=harness._task_dir(task_id)/'provider-evidence'/'prebound-invalid',hard_timeout_seconds=10,on_validated_conversation=observe)
    harness.agy_executor=actual
    with pytest.raises(runtime.ProviderCompletionError) as caught:harness.run(task_id)
    assert caught.value.acquisition_valid is False
    assert store.load().conversation_id==before.conversation_id=='established'
    assert harness._config(task_id)['conversation_id']==before_task=='established'
    assert store.load().revision==before.revision
    record_property('launches',1);record_property('prior_identity_preserved',True)


@pytest.mark.lifecycle
@pytest.mark.parametrize('successor',[False,True])
@pytest.mark.parametrize('fault',['task-before','task-after','round-after'])
def test_actual_invalid_acquisition_after_owner_write_failure(tmp_path,monkeypatch,successor,fault,record_property):
    if successor:
        from tests.test_producing_handoff import _prepared,_bindings
        harness,_,_,prior,_=_prepared(tmp_path)
        (harness._task_dir('task')/'provider-evidence').mkdir(exist_ok=True)
        harness.prepare_handoff('task',**_bindings(harness,prior))
        store=harness._store('task',prior.round_number)
    else:harness,_,store=_binding_owner_case(tmp_path,False)
    before=store.load();task_before=harness._config('task')['conversation_id'];reservations=[];fired=[]
    original=harness._bind_observed_conversation
    def capture(task,current,observed,**kwargs):
        reservations.append(current.load().active_operation)
        return original(task,current,observed,**kwargs)
    monkeypatch.setattr(harness,'_bind_observed_conversation',capture)
    atomic=harness._atomic_json
    from codex_agy_teamwork.round_state import RoundStateStore
    write=RoundStateStore._write_state
    def task_write(path,value):
        if path.name=='task.json' and value.get('conversation_id')=='new-parent' and not fired:
            fired.append(fault)
            if fault=='task-after':atomic(path,value)
            raise OSError('injected actual task')
        return atomic(path,value)
    def round_write(current,state):
        result=write(current,state)
        if state.conversation_id=='new-parent' and not fired:
            fired.append(fault);raise OSError('injected actual round')
        return result
    if fault.startswith('task'):monkeypatch.setattr(harness,'_atomic_json',task_write)
    else:monkeypatch.setattr(RoundStateStore,'_write_state',round_write)
    init={'event':'init','conversation_id':'new-parent','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}
    stdout=json.dumps(init)+'\n{broken';executable=tmp_path/'fake-agy'
    executable.write_text('#!'+sys.executable+'\n'+f'print({stdout!r},flush=True)\nraise SystemExit(23)\n');executable.chmod(0o755)
    def actual(kind,prompt,cwd,conversation,observe):
        return runtime.run_agy_process(runtime.build_agy_argv(str(executable),prompt,timeout_seconds=10),cwd=cwd,
            evidence_root=harness._task_dir('task')/'provider-evidence'/'invalid-owner-write',hard_timeout_seconds=10,on_validated_conversation=observe)
    harness.agy_executor=actual
    with pytest.raises(runtime.ProviderCompletionError) as caught:harness.run('task')
    assert caught.value.acquisition_valid is False and caught.value.returncode==23
    assert isinstance(caught.value.callback_error,OSError) and 'injected actual' in str(caught.value.callback_error)
    after=store.load();assert after.conversation_id==before.conversation_id
    assert harness._config('task')['conversation_id']==task_before
    assert after.active_operation==(reservations[0] if successor else before.active_operation)
    if successor:
        assert after.active_operation.kind=='HANDOFF_START'
        with pytest.raises(engine.EngineExecutionError,match='unknown'):harness.run('task')
    record_property('launches',1);record_property('diagnostic_preserved',True)


@pytest.mark.lifecycle
@pytest.mark.parametrize('successor',[False,True])
def test_invalid_acquisition_keeps_live_finish_observation_and_partial_source(tmp_path,monkeypatch,successor,record_property):
    if successor:
        from tests.test_producing_handoff import _prepared,_bindings
        harness,_,_,prior,_=_prepared(tmp_path)
        (harness._task_dir('task')/'provider-evidence').mkdir(exist_ok=True)
        harness.prepare_handoff('task',**_bindings(harness,prior));store=harness._store('task',prior.round_number)
    else:harness,_,store=_binding_owner_case(tmp_path,False)
    before_task=harness._config('task')['conversation_id'];source_before={str(path.relative_to(harness.workspace)):path.read_bytes() for path in harness.workspace.rglob('*') if path.is_file() and '.codex-agy-teamwork' not in path.parts}
    stdout='\n'.join(map(json.dumps,[{'event':'init','conversation_id':'finish-parent','init':{'expanded_commands':[{'name':'boost','type':'system'}]}},
        {'event':'step_update','step_update':{'conversation_id':'finish-parent','step_type':'finish','step_index':99,'state':'DONE'}}]))+'\n{broken'
    executable=tmp_path/'fake-agy';executable.write_text('#!'+sys.executable+'\nfrom pathlib import Path\nPath("value.txt").write_text("partial-after-finish")\n'+f'print({stdout!r},flush=True)\nraise SystemExit(23)\n');executable.chmod(0o755)
    which=shutil.which;monkeypatch.setattr(engine.shutil,'which',lambda name:str(executable) if name=='agy' else which(name))
    harness.agy_executor=harness._execute_agy
    with pytest.raises(runtime.ProviderCompletionError) as caught:harness.run('task')
    assert caught.value.acquisition_valid is False
    outcome=json.loads(next((harness._task_dir('task')/'provider-evidence').glob('work-*/outcome.json')).read_text())
    assert outcome['finish_observation']['step_index']==99 and outcome['finish_observation']['candidate_digest']
    assert outcome['finish'] is None and outcome['settled'] is False
    assert harness._config('task')['conversation_id']==before_task and store.load().conversation_id is None
    assert (harness._require_canonical_workspace(harness._config('task'))/'value.txt').read_text()=='partial-after-finish'
    assert {str(path.relative_to(harness.workspace)):path.read_bytes() for path in harness.workspace.rglob('*') if path.is_file() and '.codex-agy-teamwork' not in path.parts}==source_before
    record_property('launches',1);record_property('finish_observation_preserved',True);record_property('partial_preserved',True)


@pytest.mark.lifecycle
@pytest.mark.parametrize('context',['fresh','successor','prebound'])
@pytest.mark.parametrize('malformed',[True,False])
def test_terminal_bearing_nested_acquisition_has_factual_envelope(tmp_path,monkeypatch,record_property,context,malformed):
    if context=='successor':
        from tests.test_producing_handoff import _prepared,_bindings
        harness,_,_,prior,_=_prepared(tmp_path)
        (harness._task_dir('task')/'provider-evidence').mkdir(exist_ok=True)
        harness.prepare_handoff('task',**_bindings(harness,prior));task_id='task'
        harness.agy_executor=harness._execute_agy
    else:
        source=tmp_path/'source';(source/'src').mkdir(parents=True);(source/'src/value.txt').write_text('original')
        def project(root,dest,scopes):
            dest.mkdir(parents=True);shutil.copytree(source/'src',dest/'src');return dest
        harness=engine.SimpleHarnessEngine(source,projector=project,agy_timeout_seconds=10)
        harness.init_task('task',goal='Work',scopes=('src',),latest_checkpoint=True);task_id='task'
    old,old_parent=_partial(tmp_path);old_parent_text=old_parent.read_text()
    if context=='prebound':events=_interrupted_current_stream(tmp_path)
    else:events=list(map(json.loads,_native_stream(tmp_path).splitlines()))
    parent=tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl';parent_text=parent.read_text()
    parent.write_text(old_parent_text if context=='prebound' else parent_text)
    if malformed:events.insert(1,{'event':'step_update','step_update':[]})
    stream='\n'.join(map(json.dumps,events))
    finish_script=_current_parent_finish_script(parent)
    executable=tmp_path/'fake-agy';calls=tmp_path/'calls.json'
    executable.write_text('#!'+sys.executable+'\nimport sys,json\nfrom pathlib import Path\n'
        +f'p=Path({str(calls)!r});calls=json.loads(p.read_text()) if p.exists() else [];calls.append(sys.argv[1:]);p.write_text(json.dumps(calls))\n'
        +('Path("value.txt").write_text("preserved")\n' if context=='successor' else 'Path("src/partial.txt").write_text("preserved")\n')
        +(f'if len(calls)==1:\n    print({old!r},flush=True)\n    raise SystemExit(23)\n' if context=='prebound' else '')
        +f'Path({str(parent)!r}).write_text({parent_text!r})\n'+finish_script
        +f'print({stream!r},flush=True)\nraise SystemExit(23)\n')
    executable.chmod(0o755);which=shutil.which
    monkeypatch.setattr(engine.shutil,'which',lambda name:str(executable) if name=='agy' else which(name))
    before_task=harness._config(task_id)['conversation_id'];reservations=[]
    bind=harness._bind_observed_conversation
    def capture(task,store,observed,**kwargs):
        reservations.append(store.load().active_operation)
        return bind(task,store,observed,**kwargs)
    monkeypatch.setattr(harness,'_bind_observed_conversation',capture)
    binding={};original_bytes=None;original=None
    if context=='prebound':
        with pytest.raises(runtime.ProviderCompletionError):harness.run(task_id)
        state=harness.status(task_id);original=next(harness._task_dir(task_id).glob('provider-evidence/work-*'))
        original_bytes={f.name:f.read_bytes() for f in original.iterdir() if f.is_file()}
        binding=dict(interrupted_attempt=original.name,expected_round=state.round_number,expected_revision=state.revision,expected_conversation=state.conversation_id)
        before_task='conversation-1'
    state=harness.run(task_id,**binding)
    assert state.phase=='FROZEN' and state.conversation_id=='conversation-1'
    attempt=next(d for d in harness._task_dir(task_id).glob('provider-evidence/work-*') if d!=original)
    outcome=json.loads((attempt/'outcome.json').read_text())
    assert outcome['invocation_started_at'] and outcome['returncode']==23 and outcome['termination_reason']=='nonzero-exit'
    assert outcome['finish_observation']['step_index']==99
    assert outcome['settled'] is True and outcome['finish']
    workspace=harness._require_canonical_workspace(harness._config(task_id));partial=workspace/('value.txt' if context=='successor' else 'src/partial.txt')
    assert partial.read_text()=='preserved'
    if original:assert original_bytes=={f.name:f.read_bytes() for f in original.iterdir() if f.is_file()}
    assert len(json.loads(calls.read_text()))==(2 if context=='prebound' else 1)
    record_property('launches',len(json.loads(calls.read_text())));record_property('optional_lifecycle_display_tolerated',malformed)
    record_property('context',context);record_property('start_exit_closure_retained',True);record_property('finish_observation_preserved',True)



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
