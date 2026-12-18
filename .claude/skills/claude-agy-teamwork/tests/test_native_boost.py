import json
import sys

import pytest

from claude_agy_teamwork import provider_runtime as runtime
from claude_agy_teamwork.execution_unit import ExecutionUnitClosureReceipt
from tests.test_provider_runtime_simple import _child_transcript, _subagent_event, _work_stream, _record_native_parent_finish
from tests.linux_known_defects import skip_linux_orphan_attribution


@pytest.mark.parametrize('conversation', [None, 'existing'])
def test_work_dispatch_activates_native_boost(conversation):
    argv = runtime.build_agy_argv('agy', 'Implement the task', timeout_seconds=60,
                                  conversation_id=conversation)
    assert '--print=/boost Implement the task' in argv
    assert '--disable-slash-commands' not in argv
    schema = json.loads(next(a.split('=', 1)[1] for a in argv if a.startswith('--json-schema=')))
    assert schema == runtime.AGY_FINISH_SCHEMA
    assert '--sandbox' in argv


def test_finalize_does_not_activate_boost():
    argv = runtime.build_agy_argv('agy', 'Finalize', timeout_seconds=60,
                                  conversation_id='existing', finalize_only=True)
    assert '--print=Finalize' in argv
    assert '--disable-slash-commands' in argv
    assert '--mode=plan' in argv


@pytest.fixture(autouse=True)
def independent_parent_transcript_root(tmp_path, monkeypatch):
    from pathlib import Path
    brain = tmp_path/'.gemini/antigravity/brain'
    brain.parent.mkdir(parents=True, exist_ok=True)
    brain.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setenv('HOME', str(tmp_path))


def _native_stream(tmp_path, *, terminal=True, role='DeepCoder'):
    uri = _child_transcript(tmp_path, 'native-child', role,
                            started_at='2026-01-01T00:00:00Z',
                            finished_at='2026-01-01T00:00:01Z', terminal=terminal)
    payload = {'work_summary': 'Implemented', 'tests_run': [], 'repair_evidence': [],
               'internal_review_completed': True, 'unresolved_blockers': []}
    records = [json.loads(line) for line in _work_stream(payload, _subagent_event(1, role, 'native-child', uri)).splitlines()]
    records[0]['init'] = {'expanded_commands': [{'name': 'boost', 'type': 'system'}]}
    return '\n'.join(json.dumps(record) for record in records)






def test_native_boost_accepts_provider_managed_roles_and_terminal_children(tmp_path):
    finish, conversation = runtime.parse_agy_stream(_native_stream(tmp_path), native_boost=True)
    assert finish.internal_review_completed
    assert conversation == 'conversation-1'


def test_native_boost_requires_provider_slash_expansion_attestation(tmp_path):
    records = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    del records[0]['init']
    stream = '\n'.join(json.dumps(record) for record in records)
    with pytest.raises(ValueError, match='expansion'):
        runtime.parse_agy_stream(stream, native_boost=True)


def _reactivated_native_stream(tmp_path):
    from pathlib import Path
    from urllib.parse import urlparse

    original = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    uri = original[1]['step_update']['subagent_info']['subagents'][0]['log_uri']
    path = Path(urlparse(uri).path)
    parent_path = path.parents[3] / 'conversation-1' / '.system_generated' / 'logs' / 'transcript_full.jsonl'
    parent_path.parent.mkdir(parents=True, exist_ok=True)
    nested_uri = _child_transcript(tmp_path, 'new-nested', 'DeepCoder Worker L0',
        started_at='2026-01-01T00:00:03Z', finished_at='2026-01-01T00:00:04Z')
    message = 'Repair the current findings.'
    envelope = ('The following is a <SYSTEM_MESSAGE> not actually sent by the user. '
        'It is provided by the system as important information to pay attention to.\n\n'
        '<SYSTEM_MESSAGE>\n')
    declaration = {'Role': 'DeepCoder', 'Prompt': 'Original work',
                   'Model': 'inherit', 'Workspace': 'inherit'}
    spawned = {'conversationId': 'native-child', 'logAbsoluteUri': uri,
               'workspaceUris': ['file:///workspace']}
    footer = ('The subagents will send you a message when they have completed their task '
              'or require guidance. There is no need to poll for their responses.')
    def call(index, name, args, when):
        return {'step_index': index, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE',
                'status': 'DONE', 'created_at': when,
                'tool_calls': [{'name': name, 'args': args}]}
    def answer(index, content, when):
        return {'step_index': index, 'source': 'MODEL', 'type': 'GENERIC',
                'status': 'DONE', 'created_at': when, 'content': content}
    parent = [
        {'step_index': 0, 'source': 'USER_EXPLICIT', 'type': 'USER_INPUT',
         'status': 'DONE', 'created_at': '2026-01-01T00:00:00Z', 'content': 'Original work'},
        call(1, 'invoke_subagent', {'Subagents': [declaration]}, '2026-01-01T00:00:00Z'),
        answer(2, 'Created At: now\nCompleted At: now\nCreated the following subagents:\n'
               + json.dumps(spawned) + '\n' + footer, '2026-01-01T00:00:00Z'),
        call(3, 'send_message', {'Recipient': 'native-child', 'Message': message},
             '2026-01-01T00:00:02Z'),
        answer(4, 'Message sent to "native-child".', '2026-01-01T00:00:02Z'),
    ]
    parent_path.write_text('\n'.join(json.dumps(item) for item in parent))
    child = [json.loads(line) for line in path.read_text().splitlines()]
    nested_declaration = {'Role': 'DeepCoder Worker L0', 'Prompt': 'Current repair',
                          'Model': 'inherit', 'Workspace': 'inherit'}
    nested = {'conversationId': 'new-nested', 'logAbsoluteUri': nested_uri,
              'workspaceUris': ['file:///workspace']}
    child.extend([
        {'step_index': 3, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'status': 'DONE',
         'created_at': '2026-01-01T00:00:02Z', 'content': envelope
         + '[Message] timestamp=2026-01-01T00:00:02Z sender=conversation-1 '
         + 'priority=MESSAGE_PRIORITY_HIGH content=' + message + '\n</SYSTEM_MESSAGE>'},
        {'step_index': 4, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE', 'status': 'DONE',
         'created_at': '2026-01-01T00:00:02Z', 'content': envelope
         + '[Message] timestamp=2026-01-01T00:00:02Z sender=system '
         + 'priority=MESSAGE_PRIORITY_LOW content=' + runtime.RESTART_STOP_NOTICE
         + '\n</SYSTEM_MESSAGE>'},
        call(5, 'invoke_subagent', {'Subagents': [nested_declaration]}, '2026-01-01T00:00:03Z'),
        answer(6, 'Created At: now\nCompleted At: now\nCreated the following subagents:\n'
               + json.dumps(nested) + '\n' + footer, '2026-01-01T00:00:03Z'),
        call(7, 'manage_subagents', {'Action': 'list'}, '2026-01-01T00:00:04Z'),
        answer(8, 'You have 1 active subagent(s):\n'
               + json.dumps([{'conversationId': 'new-nested', 'state': 'idle'}]),
               '2026-01-01T00:00:04Z'),
        call(9, 'send_message', {'Recipient': 'conversation-1', 'Message': 'Current result.'},
             '2026-01-01T00:00:05Z'),
        answer(10, 'Message sent to "conversation-1".', '2026-01-01T00:00:05Z'),
    ])
    path.write_text('\n'.join(json.dumps(item) for item in child))
    path.with_name('transcript_full.jsonl').write_text(path.read_text())
    payload = {'work_summary': 'Current repair', 'tests_run': [], 'repair_evidence': [],
               'internal_review_completed': True, 'unresolved_blockers': []}
    records = [json.loads(line) for line in _work_stream(payload).splitlines()]
    records[0]['init'] = {'expanded_commands': [{'name': 'boost', 'type': 'system'}]}
    def status(index, state):
        return {'event': 'step_update', 'step_update': {
            'conversation_id': 'conversation-1', 'step_index': index, 'state': 'DONE',
            'step_type': 'tool', 'tool_name': 'manage_subagents', 'tool_info': {
                'name': 'manage_subagents', 'parameters': {'Action': 'list'}, 'output': 'You have 1 active subagent(s):\n'
                + json.dumps([{'conversationId': 'native-child', 'state': state,
                               'role': 'DeepCoder', 'transcript': uri}])}}}
    records[1:1] = [
        status(4, 'idle'),
        {'event': 'step_update', 'step_update': {
            'conversation_id': 'conversation-1', 'step_index': 6, 'state': 'DONE',
            'step_type': 'tool', 'tool_name': 'send_message', 'tool_info': {
                'name': 'send_message', 'parameters': {'Recipient': 'native-child', 'Message': message},
                'output': 'Message sent to "native-child".'}}},
        status(8, 'running'), status(10, 'idle'),
        {'event': 'step_update', 'step_update': {
            'conversation_id': 'conversation-1', 'step_index': 12, 'state': 'DONE',
            'step_type': 'tool', 'tool_name': 'manage_task', 'tool_info': {
                'name': 'manage_task', 'parameters': {'Action': 'list'},
                'output': 'No background tasks are currently running.'}}},
    ]
    parent = parent[:3]
    for event, stamp in zip(records[1:6], (
        '2026-01-01T00:00:01Z', '2026-01-01T00:00:02Z',
        '2026-01-01T00:00:03Z', '2026-01-01T00:00:05Z',
        '2026-01-01T00:00:05Z',
    )):
        update = event['step_update']
        info = update['tool_info']
        step = update['step_index']
        parent.extend([
            call(step - 1, update['tool_name'], info['parameters'], stamp),
            answer(step, f'Created At: {stamp}\nCompleted At: {stamp}\n'
                   + info['output'], stamp),
        ])
    parent.extend([
        call(98, 'finish', payload, '2026-01-01T00:00:06Z'),
        answer(99, 'Task is complete.', '2026-01-01T00:00:06Z'),
    ])
    parent_path.write_text('\n'.join(json.dumps(item) for item in parent))
    return records, parent_path, path


def test_native_plain_continuation_preserves_activation_and_requires_final_finish(tmp_path):
    first = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    del first[-2]
    first[-1]['result'].pop('structured_output')
    final = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    del final[0]['init']
    del final[1]
    combined = runtime.combine_native_boost_streams(
        ['\n'.join(json.dumps(record) for record in first)],
        '\n'.join(json.dumps(record) for record in final))
    runtime.parse_agy_stream(combined, native_boost=True)
    argv = runtime.build_agy_argv('agy', 'Continue existing task', timeout_seconds=60,
        conversation_id='conversation-1', boost_continuation=True)
    assert '--print=Continue existing task' in argv
    assert '--conversation=conversation-1' in argv
    assert '--sandbox' in argv




@pytest.fixture(autouse=True)
def independent_parent_transcript_root(tmp_path, monkeypatch):
    from pathlib import Path
    brain = tmp_path/'.gemini/antigravity/brain'
    brain.parent.mkdir(parents=True, exist_ok=True)
    brain.symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setenv('HOME', str(tmp_path))


def _native_stream_with_parent_idle_notice(tmp_path, *, child_id='native-child', terminal=True):
    records = [json.loads(line) for line in _native_stream(tmp_path, terminal=terminal).splitlines()]
    parent_log = tmp_path / 'conversation-1' / '.system_generated' / 'logs' / 'transcript_full.jsonl'
    parent_log.parent.mkdir(parents=True, exist_ok=True)
    notice = ("[Message] timestamp=2026-01-01T00:00:02Z sender=system "
              "priority=MESSAGE_PRIORITY_HIGH content=Subagent " + child_id
              + " has gone idle. This was the subagent's most recent response: "
              "The final worker report has been communicated to the parent coordinator.")
    parent_log.write_text(json.dumps({
        'step_index': 2, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
        'status': 'DONE',
        'content': ('The following is a <SYSTEM_MESSAGE> not actually sent by the user. '
                    'It is provided by the system as important information to pay attention to.\n\n'
                    '<SYSTEM_MESSAGE>\n' + notice + '\n</SYSTEM_MESSAGE>'),
    }) + '\n')
    records[-2]['step_update']['step_index'] = 4
    with parent_log.open('a') as handle:
        for record in [
            {'step_index': 3, 'source':'MODEL', 'type':'PLANNER_RESPONSE', 'status':'DONE',
             'created_at':'2026-01-01T00:00:03Z', 'tool_calls':[{'name':'finish','args':records[-1]['result']['structured_output']}]},
            {'step_index': 4, 'source':'MODEL', 'type':'GENERIC', 'status':'DONE','created_at':'2026-01-01T00:00:03Z'}]:
            handle.write(json.dumps(record) + '\n')
    records.insert(2, {'event': 'step_update', 'step_update': {
        'conversation_id': 'conversation-1', 'step_index': 2, 'state': 'DONE',
        'step_type': 'system_message'}})
    return '\n'.join(json.dumps(record) for record in records)


def test_native_parent_idle_notice_for_bound_child_allows_complete_lifecycle(tmp_path):
    finish, conversation = runtime.parse_agy_stream(
        _native_stream_with_parent_idle_notice(tmp_path), native_boost=True)
    assert conversation == 'conversation-1'
    assert finish.internal_review_completed




@pytest.mark.usefixtures('semantic_process_observer')
def test_engine_continues_partial_boost_in_same_conversation_before_returning_finish(tmp_path, monkeypatch):
    from claude_agy_teamwork import engine
    from tests.test_agy_model_routing import _executor
    harness, cwd, _calls = _executor(tmp_path, monkeypatch, [])
    # Both fake agy launches exit at once; 10 s leaves a loaded host time to start Python twice.
    harness.agy_timeout_seconds = 10
    from claude_agy_teamwork.engine_production import ProductionRunner
    harness.production = ProductionRunner(harness)
    complete = _native_stream(tmp_path)
    partial = [json.loads(line) for line in complete.splitlines()]
    del partial[-2]
    partial[-1]['result'].pop('structured_output')
    partial = '\n'.join(json.dumps(record) for record in partial)
    continued = [json.loads(line) for line in complete.splitlines()]
    del continued[0]['init']
    del continued[1]
    continued = '\n'.join(json.dumps(record) for record in continued)
    executable = tmp_path / 'fake-native-agy'
    call_log = tmp_path / 'calls.json'
    from tests.test_provider_runtime_simple import _current_parent_finish_script
    executable.write_text('#!/usr/bin/env python3\nimport json, sys\nfrom pathlib import Path\n'
        + _current_parent_finish_script(tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl')
        + 'path = Path(' + repr(str(call_log)) + ')\n'
        + 'calls = json.loads(path.read_text()) if path.exists() else []\n'
        + 'calls.append(sys.argv[1:]); path.write_text(json.dumps(calls))\n'
        + 'print(' + repr(partial) + ' if len(calls) == 1 else ' + repr(continued) + ')\n')
    executable.chmod(0o755)
    monkeypatch.setattr(engine.shutil, 'which', lambda _: str(executable))
    original = runtime.run_agy_process
    def run(argv, **kwargs):
        kwargs['repository_git_dir'] = None
        return original(argv, **kwargs)
    monkeypatch.setattr(engine, 'run_agy_process', run)
    result = harness._execute_agy('WORK', 'Implement', cwd, None, lambda _: None)
    assert result.finish.internal_review_completed
    calls = json.loads(call_log.read_text())
    assert len(calls) == 2
    assert next(arg for arg in calls[0] if arg.startswith('--print=')).startswith('--print=/boost ')
    assert '--conversation=conversation-1' in calls[1]
    assert not next(arg for arg in calls[1] if arg.startswith('--print=')).startswith('--print=/boost ')
    outcomes = [json.loads(path.read_text()) for path in (tmp_path / 'provider-evidence').glob('work-*/outcome.json')]
    assert sorted(len(outcome['native_prior_refs']) for outcome in outcomes) == [0, 1]


def test_native_message_inspection_accepts_child_delivery_but_rejects_restart_notice():
    prefix = ('The following is a <SYSTEM_MESSAGE> not actually sent by the user. It is provided by the system as important information to pay attention to.\n\n<SYSTEM_MESSAGE>\n')
    def record(sender, text):
        return {'content': prefix + '[Message] timestamp=2026-01-01T00:00:00Z sender='
                + sender + ' priority=MESSAGE_PRIORITY_LOW content=' + text + '\n</SYSTEM_MESSAGE>'}
    runtime._require_native_system_message_safe(record('native-child', 'Completed task and sent results.'))
    with pytest.raises(ValueError, match='operational recovery'):
        runtime._require_native_system_message_safe(record('system', '[Notice] All your subagents and background tasks have been stopped due to server restart.'))

@pytest.mark.usefixtures('semantic_process_observer')
def test_interrupted_native_launch_cannot_dispatch_boost_twice(tmp_path, monkeypatch):
    from claude_agy_teamwork import engine
    import shutil
    source = tmp_path / 'source'
    (source / 'src').mkdir(parents=True)
    (source / 'src/value.txt').write_text('original')
    def project(source_root, destination, scopes):
        destination.mkdir(parents=True)
        shutil.copytree(source / 'src', destination / 'src')
        return destination
    # The fake agy sleeps 60 s, so the timeout always fires; 10 s leaves a loaded host time to emit the stream first.
    harness = engine.SimpleHarnessEngine(source, projector=project, agy_timeout_seconds=10)
    harness.init_task('interrupted', goal='Work', scopes=('src',), latest_checkpoint=True)
    stream = _native_stream(tmp_path)
    executable = tmp_path / 'timed-out-agy'
    call_log = tmp_path / 'calls.json'
    executable.write_text('#!/usr/bin/env python3\nimport json, sys, time\nfrom pathlib import Path\n'
        + 'path = Path(' + repr(str(call_log)) + ')\n'
        + 'calls = json.loads(path.read_text()) if path.exists() else []\n'
        + 'calls.append(sys.argv[1:]); path.write_text(json.dumps(calls))\n'
        + 'print(' + repr(stream) + ', flush=True)\ntime.sleep(60)\n')
    executable.chmod(0o755)
    original_which = shutil.which
    monkeypatch.setattr(engine.shutil, 'which', lambda name: str(executable) if name == 'agy' else original_which(name))
    with pytest.raises(RuntimeError, match='did not complete successfully'):
        harness.run('interrupted')
    state = harness.status('interrupted')
    assert state.conversation_id == 'conversation-1'
    pending = [json.loads(path.read_text()) for path in harness._task_dir('interrupted').glob('provider-evidence/work-*/outcome.json')]
    assert len(pending) == 1 and pending[0]['execution_mode'] == 'native-boost'
    assert pending[0]['settled'] is False
    with pytest.raises(engine.EngineExecutionError, match='interrupted.*operational recovery|handoff provider unit is UNCERTAIN'):
        harness.run('interrupted')
    assert len(json.loads(call_log.read_text())) == 1


@pytest.mark.usefixtures('semantic_process_observer')
def test_attachment_failure_stops_spawned_process_and_records_ambiguity(tmp_path, monkeypatch):
    import os
    import sys
    import time
    from claude_agy_teamwork.execution_unit import ExecutionUnitError
    pid_file = tmp_path / 'pid.txt'
    provider = tmp_path / 'provider.py'
    # Publish the pid atomically so a reader never sees an empty, half-written file.
    provider.write_text('import os, time\nfrom pathlib import Path\nPath('
                        + repr(str(pid_file) + '.tmp') + ').write_text(str(os.getpid()))\nos.replace('
                        + repr(str(pid_file) + '.tmp') + ', ' + repr(str(pid_file)) + ')\ntime.sleep(60)\n')
    def fail_attachment(self, process):
        deadline = time.monotonic() + 30
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        raise ExecutionUnitError('cwd observer failed after launch')
    monkeypatch.setattr(runtime.ExecutionUnitSupervisor, 'attach_direct_parent', fail_attachment)
    with pytest.raises(RuntimeError, match='attachment.*operational recovery'):
        runtime.run_agy_process((sys.executable, str(provider)), cwd=tmp_path,
                                evidence_root=tmp_path / 'evidence', hard_timeout_seconds=10)
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    closure = json.loads((tmp_path / 'evidence/execution-unit/execution-unit-closure.json').read_text())
    assert not closure['quiescent']
    assert any('cwd observer failed after launch' in error for error in closure['observer_errors'])
    registry = json.loads((tmp_path / 'evidence/execution-unit/execution-unit-registry.json').read_text())
    assert registry['state'] == 'UNCERTAIN'


def test_rejected_acknowledged_finish_never_dispatches_automatic_continuation(tmp_path, monkeypatch):
    from claude_agy_teamwork import engine
    from tests.test_agy_model_routing import _executor
    harness, cwd, _ = _executor(tmp_path, monkeypatch, [])
    from claude_agy_teamwork.engine_production import ProductionRunner
    harness.production = ProductionRunner(harness)
    records = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    del records[-1]['result']['structured_output']['tests_run']
    stream = '\n'.join(json.dumps(record) for record in records)
    calls = []
    def run(argv, **kwargs):
        calls.append(argv)
        assert len(calls) == 1, 'rejected acknowledged finish must not dispatch continuation'
        kwargs['evidence_root'].mkdir(parents=True, exist_ok=True)
        (kwargs['evidence_root'] / 'agy.stdout.ndjson').write_text(stream)
        with pytest.raises(ValueError, match='finish payload is missing or invalid'):
            runtime._parse_agy_stream(stream, native_boost=True)
        return runtime.AgyProcessResult('conversation-1', None, 'Agy finish payload is missing or invalid')
    monkeypatch.setattr(engine, 'run_agy_process', run)
    with pytest.raises(engine.EngineExecutionError, match='current finish was rejected'):
        harness._execute_agy('WORK', 'Implement', cwd, None, lambda _: None)
    assert len(calls) == 1


def test_authentic_stop_hook_control_notice_is_not_result_delivery():
    from pathlib import Path
    record = json.loads((Path(__file__).parent / 'fixtures/native_boost_stop_hook_message.json').read_text())
    runtime._require_native_system_message_safe(record)
    assert 'tool_calls' not in record


@pytest.mark.parametrize('message', [
    'All your subagents and background tasks have been stopped due to server restart.',
    'Stop hook blocked termination: Unknown producer lifecycle.',
])
def test_plain_unknown_or_interruption_system_notices_remain_rejected(message):
    from pathlib import Path
    record = json.loads((Path(__file__).parent / 'fixtures/native_boost_stop_hook_message.json').read_text())
    prefix, _body = record['content'].split('<SYSTEM_MESSAGE>\n', 1)
    record['content'] = prefix + '<SYSTEM_MESSAGE>\n' + message + '\n</SYSTEM_MESSAGE>'
    with pytest.raises(ValueError, match='envelope is unsupported'):
        runtime._require_native_system_message_safe(record)


def _interrupted_restart_stream(tmp_path, *, stopped=True, idle=True):
    from pathlib import Path
    from urllib.parse import urlparse
    records = [json.loads(line) for line in _native_stream(tmp_path, terminal=False).splitlines()]
    del records[-2]
    records.insert(-1, {'event': 'step_update', 'conversation_id': 'conversation-1',
        'step_update': {'conversation_id': 'conversation-1', 'step_index': 50,
                        'state': 'ACTIVE', 'step_type': 'tool'}})
    records[-1]['result'] = {'conversation_id': 'conversation-1', 'status': 'ERROR',
                              'error': 'interrupted'}
    uri = records[1]['step_update']['subagent_info']['subagents'][0]['log_uri']
    child_path = Path(urlparse(uri).path)
    parent_path = child_path.parents[3] / 'conversation-1' / '.system_generated' / 'logs' / 'transcript_full.jsonl'
    parent_path.parent.mkdir(parents=True, exist_ok=True)
    marker = ('The following is a <SYSTEM_MESSAGE> not actually sent by the user. '
              'It is provided by the system as important information to pay attention to.\n\n'
              '<SYSTEM_MESSAGE>\n[Message] timestamp=2026-01-01T00:00:00Z sender=system '
              'priority=MESSAGE_PRIORITY_LOW content=' + runtime.RESTART_STOP_NOTICE
              + '\n</SYSTEM_MESSAGE>')
    parent_records = [
        {'step_index': 1, 'source': 'SYSTEM', 'type': 'SYSTEM_MESSAGE',
         'status': 'DONE', 'content': marker if stopped else 'unrelated'},
        {'step_index': 2, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE',
         'tool_calls': [{'name': 'manage_subagents', 'args': {'Action': 'list'}}]},
        {'step_index': 3, 'source': 'MODEL', 'type': 'GENERIC', 'status': 'DONE',
         'content': 'You have 1 active subagent(s):\n' + json.dumps([
             {'conversationId': 'native-child', 'state': 'idle' if idle else 'working'}])},
        {'step_index': 4, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE',
         'tool_calls': [{'name': 'manage_subagents', 'args': {'Action': 'list'}}]},
        {'step_index': 5, 'source': 'MODEL', 'type': 'GENERIC', 'status': 'DONE',
         'content': 'You have 1 active subagent(s):\n' + json.dumps([
             {'conversationId': 'native-child', 'state': 'idle' if idle else 'working'}])},
        {'step_index': 6, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE',
         'tool_calls': [{'name': 'manage_task', 'args': {'Action': 'list'}}]},
        {'step_index': 7, 'source': 'MODEL', 'type': 'GENERIC', 'status': 'DONE',
         'content': 'No background tasks are currently running.'},
    ]
    for record in parent_records:
        record['created_at'] = '2026-01-01T00:00:00Z'
    for record in parent_records:
        if record.get('type') == 'GENERIC':
            record['content'] = ('Created At: 2026-01-01T00:00:00Z\n'
                'Completed At: 2026-01-01T00:00:00Z\n' + record['content'])
    parent_path.write_text('\n'.join(json.dumps(record) for record in parent_records))
    return '\n'.join(json.dumps(record) for record in records)


def _interrupted_current_stream(tmp_path):
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    stopped = parent.read_text()
    current = [json.loads(line) for line in _native_stream(tmp_path / 'fresh').splitlines()]
    child = current[1]['step_update']['subagent_info']['subagents'][0]
    child['conversation_id'] = 'new-child'
    child['log_uri'] = _child_transcript(tmp_path, 'new-child', 'DeepCoder',
        started_at='2026-01-02T00:00:00Z', finished_at='2026-01-02T00:00:01Z')
    current[1]['step_update']['step_index'] = 9
    current[0]['init'] = {'expanded_commands': []}
    _record_native_parent_finish(child['log_uri'], current[-1]['result']['structured_output'])
    invocation = [
        dict(step_index=8, source='MODEL', type='PLANNER_RESPONSE', status='DONE',
             created_at='2026-01-02T00:00:00Z', tool_calls=[dict(name='invoke_subagent', args={
                 'Subagents': [dict(Role='DeepCoder', Prompt=child['initial_prompt'],
                                    Workspace='inherit', Model='inherit')]} )]),
        dict(step_index=9, source='MODEL', type='GENERIC', status='DONE',
             created_at='2026-01-02T00:00:00Z', content=(
                 'Created At: 2026-01-02T00:00:00Z\nCompleted At: 2026-01-02T00:00:00Z\n'
                 'Created the following subagents:\n' + json.dumps(dict(
                     conversationId='new-child', logAbsoluteUri=child['log_uri'],
                     workspaceUris=['file:///workspace'])) + '\nThe subagents will send you a message when '
                 'they have completed their task or require guidance. There is no need to poll for their responses.')),
    ]
    parent.write_text(stopped + '\n' + '\n'.join(json.dumps(record) for record in invocation)
                      + '\n' + parent.read_text())
    return current


def test_interrupted_restart_requires_parent_stop_and_current_finish(tmp_path):
    old = _interrupted_restart_stream(tmp_path)
    runtime.require_interrupted_native_boost_stop(old, 'conversation-1')
    with pytest.raises(ValueError, match='restart|idle'):
        runtime.require_interrupted_native_boost_stop(
            _interrupted_restart_stream(tmp_path, stopped=False), 'conversation-1')
    runtime.require_interrupted_native_boost_stop(
        _interrupted_restart_stream(tmp_path, idle=False), 'conversation-1')
    old = _interrupted_restart_stream(tmp_path)
    stopped_at = runtime.require_interrupted_native_boost_stop(old, 'conversation-1')
    current = _interrupted_current_stream(tmp_path)
    stream = '\n'.join(json.dumps(record) for record in current)
    combined = runtime.combine_interrupted_native_boost_stream(old, stream, stopped_at=stopped_at)
    runtime.parse_agy_stream(combined, native_boost=True)
    prior_only = [current[0], current[-2], current[-1]]
    assert runtime.parse_agy_stream(runtime.combine_interrupted_native_boost_stream(
        old, '\n'.join(json.dumps(record) for record in prior_only), stopped_at=stopped_at), native_boost=True)[1] == 'conversation-1'
    no_finish = [record for record in current if record.get('step_update', {}).get('step_type') != 'finish']
    with pytest.raises(ValueError, match='finish'):
        runtime.parse_agy_stream(runtime.combine_interrupted_native_boost_stream(
            old, '\n'.join(json.dumps(record) for record in no_finish), stopped_at=stopped_at), native_boost=True)
    current[1]['step_update']['subagent_info']['subagents'][0]['conversation_id'] = 'native-child'
    reused = runtime.combine_interrupted_native_boost_stream(
        old, '\n'.join(json.dumps(record) for record in current), stopped_at=stopped_at)
    assert runtime.parse_agy_stream(reused, native_boost=True)[1] == 'conversation-1'


def test_completed_interrupted_history_reconstructs_for_finish_recovery_and_withdrawal(tmp_path):
    old = _interrupted_restart_stream(tmp_path)
    current = _interrupted_current_stream(tmp_path)
    stream = '\n'.join(json.dumps(record) for record in current)
    reconstructed = runtime.combine_native_boost_streams([old], stream)
    finish, conversation = runtime.parse_agy_stream(reconstructed, native_boost=True)
    assert finish.internal_review_completed and conversation == 'conversation-1'
    # Withdraw the recovered finish and preserve its activation for later work.
    later = [current[0], current[-1]]
    later[-1] = {'event': 'result', 'result': {
        'conversation_id': 'conversation-1', 'status': 'SUCCESS'}}
    projected = runtime.combine_native_boost_streams([old, stream],
        '\n'.join(json.dumps(record) for record in later), withdrawn_finish_steps={1: 99})
    events = [json.loads(line) for line in projected.splitlines()]
    assert events[0] == json.loads(old.splitlines()[0])
    assert not any(event.get('step_update', {}).get('step_type') == 'finish' for event in events)
    assert {child['conversation_id'] for event in events
        for child in event.get('step_update', {}).get('subagent_info', {}).get('subagents', [])} == {'new-child'}


def test_withdrawn_interrupted_recovery_preserves_historical_boundary(tmp_path):
    old = _interrupted_restart_stream(tmp_path)
    current = _interrupted_current_stream(tmp_path)
    stream = '\n'.join(json.dumps(record) for record in current)
    parent = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    later_work = dict(step_index=100, source='MODEL', type='PLANNER_RESPONSE',
        status='DONE', created_at='2026-01-03T00:00:00Z', tool_calls=[
            dict(name='view_file', args={'AbsolutePath': '/workspace/source'})])
    parent.write_text(parent.read_text() + '\n' + json.dumps(later_work))
    finish = current[-1]['result']['structured_output']
    runtime.require_completed_interrupted_native_boost(old, stream, 'conversation-1', finish)
    runtime.require_completed_interrupted_native_boost(old, stream, 'conversation-1', finish,
        completed_round=True)
    runtime.require_completed_interrupted_native_boost(old, stream, 'conversation-1', finish,
        withdrawn_at='2026-01-02T01:00:00Z')
    projected = runtime.combine_native_boost_streams([old, stream],
        '\n'.join(json.dumps(record) for record in [current[0], {
            'event': 'result', 'result': {'conversation_id': 'conversation-1', 'status': 'SUCCESS'}}]),
        withdrawn_finish_steps={1: 99})
    assert not any(record.get('step_update', {}).get('step_type') == 'finish'
                   for record in map(json.loads, projected.splitlines()))


def test_interrupted_restart_ignores_child_state_but_rejects_parent_invocation(tmp_path):
    from pathlib import Path
    from urllib.parse import urlparse
    old = _interrupted_restart_stream(tmp_path)
    records = [json.loads(line) for line in old.splitlines()]
    uri = records[1]['step_update']['subagent_info']['subagents'][0]['log_uri']
    child_path = Path(urlparse(uri).path)
    parent_path = child_path.parents[3] / 'conversation-1' / '.system_generated' / 'logs' / 'transcript_full.jsonl'
    parent = [json.loads(line) for line in parent_path.read_text().splitlines()]
    parent.extend((
        {'step_index': 8, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE',
         'created_at':'2026-01-01T00:00:10Z', 'tool_calls': [{'name': 'manage_subagents', 'args': {'Action': 'list'}}]},
        {'step_index': 9, 'source': 'MODEL', 'type': 'GENERIC', 'status': 'DONE',
         'created_at':'2026-01-01T00:00:11Z', 'content': 'You have 1 active subagent(s):\n' + json.dumps([
             {'conversationId': 'native-child', 'state': 'working'}])},
    ))
    parent_path.write_text('\n'.join(json.dumps(record) for record in parent))
    runtime.require_interrupted_native_boost_stop(old, 'conversation-1')
    parent[-2]['tool_calls'] = [{'name': 'invoke_subagent', 'args': {'Subagents': []}}]
    parent_path.write_text('\n'.join(json.dumps(record) for record in parent))
    with pytest.raises(ValueError, match='post-restart invocation'):
        runtime.require_interrupted_native_boost_stop(old, 'conversation-1')


def test_interrupted_attempt_cli_is_resume_only():
    from claude_agy_teamwork.cli import build_parser
    bindings = ['--continue-interrupted-attempt', 'work-interrupted',
                '--expected-round', '1', '--expected-revision', '2',
                '--expected-conversation', 'conversation-1']
    parsed = build_parser().parse_args(['resume', '--task-id', 'task-1', *bindings])
    assert parsed.continue_interrupted_attempt == 'work-interrupted'
    assert parsed.expected_round == 1 and parsed.expected_revision == 2
    assert parsed.expected_conversation == 'conversation-1'
    for command in ('run', 'repair'):
        with pytest.raises(SystemExit):
            build_parser().parse_args([command, '--task-id', 'task-1', *bindings])






def _provider_frame(body, stamp='2026-01-01T00:00:03Z'):
    return 'Created At: '+stamp+'\nCompleted At: '+stamp+'\n'+body


def _bind_parent_list(tmp_path, events):
    path = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records = [json.loads(line) for line in path.read_text().splitlines()]
    update = events[2]['step_update']
    update['tool_info']['name'] = 'manage_subagents'
    stamp = '2026-01-01T00:00:01Z'
    records[:0] = [dict(step_index=2,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at=stamp,tool_calls=[dict(name='manage_subagents',args={'Action':'list'})]),
                  dict(step_index=3,source='MODEL',type='GENERIC',status='DONE',created_at=stamp,content=_provider_frame(update['tool_info']['output'],stamp))]
    path.write_text('\n'.join(json.dumps(record) for record in records))


def _native_parent_tail(tmp_path, *, name='view_file', args=None, mutate_report=False, incomplete=False):
    stream = _native_stream(tmp_path)
    events = [json.loads(line) for line in stream.splitlines()]
    finish_step = events[-2]['step_update']['step_index']
    payload = events[-1]['result']['structured_output']
    args = args or {'AbsolutePath': '/workspace/file'}
    body = 'Observed current file.'
    if name == 'manage_subagents':
        body = 'You have 1 active subagent(s):\n'+json.dumps([{'conversationId':'native-child','state':'idle'}]) if args.get('Action') == 'list' else 'Successfully killed 1 subagent(s) and their descendants.\nKilled roles: DeepCoder'
    elif name == 'manage_task':body = 'No background tasks are currently running.'
    elif name == 'view_file':body = 'File Path: `file://'+args['AbsolutePath']+'`\nTotal Lines: 1\nTotal Bytes: 3\nShowing lines 1 to 1\n1: x'
    display = '1 lines, 3 bytes' if name == 'view_file' else body
    records = [
        {'step_index': finish_step - 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE',
         'created_at': '2026-01-01T00:00:02Z', 'tool_calls': [{'name': 'finish', 'args': dict(payload)}]},
        {'step_index': finish_step, 'source': 'MODEL', 'type': 'GENERIC', 'status': 'DONE', 'created_at': '2026-01-01T00:00:02Z'},
        {'step_index': finish_step + 1, 'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE',
         'created_at': '2026-01-01T00:00:03Z', 'tool_calls': [{'name': name, 'args': args or {'AbsolutePath': '/workspace/file'}}]},
        {'step_index': finish_step + 2, 'source': 'MODEL', 'type': 'GENERIC', 'status': 'RUNNING' if incomplete else 'DONE',
         'created_at': '2026-01-01T00:00:03Z', 'content': _provider_frame(body)}]
    path = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('\n'.join(json.dumps(record) for record in records))
    events.insert(-1, {'event': 'step_update', 'step_update': {'conversation_id': 'conversation-1',
        'step_index': finish_step+2, 'step_type': 'tool', 'state': 'ACTIVE' if incomplete else 'DONE', 'tool_name': name,
        'tool_info': {'name': name, 'parameters': args, 'output': display}}})
    if mutate_report: events[-1]['result']['structured_output']['work_summary'] = 'Changed report'
    return '\n'.join(json.dumps(event) for event in events)


@pytest.mark.parametrize('name,args', [('view_file', {'AbsolutePath': '/workspace/f'}),
    ('list_dir', {'DirectoryPath': '/workspace'}), ('grep_search', {'SearchPath': '/workspace', 'Query': 'text'}),
    ('find_by_name', {'SearchDirectory': '/workspace', 'Pattern': '*.py'}), ('manage_task', {'Action': 'list'}),
    ('manage_subagents', {'Action': 'list'})])
def test_native_finish_accepts_completed_observational_tail(tmp_path, name, args):
    runtime.parse_agy_stream(_native_parent_tail(tmp_path, name=name, args=args), native_boost=True)


def test_native_finish_rejects_changed_actual_report(tmp_path):
    with pytest.raises(ValueError):
        runtime.parse_agy_stream(_native_parent_tail(tmp_path, mutate_report=True), native_boost=True)


def test_native_parent_tail_accepts_mixed_completed_reads(tmp_path):
    stream=_native_parent_tail(tmp_path)
    path=tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records=[json.loads(line) for line in path.read_text().splitlines()]
    records[2]['tool_calls'] += [{'name':'grep_search','args':{'SearchPath':'/workspace','Query':'term'}},
                               {'name':'manage_task','args':{'Action':'list'}}]
    for ordinal in (1, 2):
        records.append(dict(records[3], step_index=records[3]['step_index']+ordinal))
    path.write_text('\n'.join(json.dumps(record) for record in records))
    runtime.parse_agy_stream(stream,native_boost=True)
    records[2]['tool_calls'].append({'name':'run_command','args':{'CommandLine':'cat file'}})
    path.write_text('\n'.join(json.dumps(record) for record in records))
    runtime.parse_agy_stream(stream,native_boost=True)






def test_native_finish_binding_preserves_native_string_values(tmp_path):
    stream=_native_parent_tail(tmp_path)
    events=[json.loads(line) for line in stream.splitlines()]
    events[-1]['result']['structured_output']['work_summary']='123'
    path=tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records=[json.loads(line) for line in path.read_text().splitlines()]
    records[0]['tool_calls'][0]['args']['work_summary']='123'
    path.write_text('\n'.join(json.dumps(record) for record in records))
    runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events),native_boost=True)


def test_native_finish_requires_bound_original_parent(tmp_path):
    events = [json.loads(line) for line in _native_parent_tail(tmp_path).splitlines()]
    (tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl').unlink()
    with pytest.raises(ValueError):
        runtime.parse_agy_stream('\n'.join(map(json.dumps, events)), native_boost=True)




def test_native_batched_cleanup_uses_its_own_receipt_for_killed_child(tmp_path):
    stream = _native_parent_tail(tmp_path, name='view_file')
    path = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records = [json.loads(line) for line in path.read_text().splitlines()]
    kill = {'name':'manage_subagents','args':{'Action':'kill','ConversationIds':['native-child']}}
    records[2]['tool_calls'].append(kill)
    records.append(dict(records[3], step_index=102, content=_provider_frame('Successfully killed 1 subagent(s) and their descendants.\nKilled roles: DeepCoder')))
    records += [dict(step_index=103,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at='2026-01-01T00:00:04Z',tool_calls=[{'name':'manage_subagents','args':{'Action':'list'}}]),
                dict(step_index=104,source='MODEL',type='GENERIC',status='DONE',created_at='2026-01-01T00:00:04Z',content=_provider_frame('You have 1 active subagent(s):\n'+json.dumps([{'conversationId':'native-child','state':'killed'}]),'2026-01-01T00:00:04Z'))]
    events = [json.loads(line) for line in stream.splitlines()]
    for step,call in [(102,kill),(104,{'name':'manage_subagents','args':{'Action':'list'}})]:
        events.insert(-1,dict(event='step_update',step_update=dict(conversation_id='conversation-1',step_index=step,state='DONE',step_type='tool',tool_name=call['name'],tool_info=dict(name=call['name'],parameters=call['args'],output='You have 1 active subagent(s):\n'+json.dumps([{'conversationId':'native-child','state':'killed'}]) if step==104 else records[4]['content'].split('\n',2)[2]))))
    path.write_text('\n'.join(json.dumps(record) for record in records))
    runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events),native_boost=True)


def _paired_management_tail(tmp_path):
    stream = _native_parent_tail(tmp_path, name='manage_subagents', args={'Action':'list'})
    path = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records = [json.loads(line) for line in path.read_text().splitlines()]
    body = 'You have 1 active subagent(s):\n'+json.dumps([{'conversationId':'native-child','state':'idle'}])
    records[3]['content'] = 'Created At: 2026-01-01T00:00:03Z\nCompleted At: 2026-01-01T00:00:03Z\n'+body
    events = [json.loads(line) for line in stream.splitlines()]
    events[-2]['step_update']['tool_info']['output'] = body
    return path, records, events




def test_native_known_view_count_projection_is_informational(tmp_path):
    stream = _native_parent_tail(tmp_path)
    path = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records = [json.loads(line) for line in path.read_text().splitlines()]
    records[3]['content']='Created At: 2026-01-01T00:00:03Z\nCompleted At: 2026-01-01T00:00:03Z\nFile Path: `file:///workspace/file`\nTotal Lines: 3\nTotal Bytes: 10\nShowing lines 1 to 2\nERROR is ordinary file data.'
    events = [json.loads(line) for line in stream.splitlines()]
    events[-2]['step_update']['tool_info']['output']='2 lines, 10 bytes'
    path.write_text('\n'.join(json.dumps(record) for record in records))
    runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events),native_boost=True)




@pytest.mark.parametrize('name,args', [('view_file',{'AbsolutePath':'/workspace/file'}),('list_dir',{'DirectoryPath':'/workspace'}),('grep_search',{'SearchPath':'/workspace','Query':'text'}),('find_by_name',{'SearchDirectory':'/workspace','Pattern':'*.py'})])
def test_native_unknown_read_display_is_informational_not_lifecycle_authority(tmp_path,name,args):
    stream=_native_parent_tail(tmp_path,name=name,args=args)
    events=[json.loads(line) for line in stream.splitlines()]
    events[-2]['step_update']['tool_info']['output']='Different display summary containing ERROR, idle and completion words.'
    runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events),native_boost=True)


def test_native_view_partial_read_count_projection_and_argument_projection(tmp_path):
    stream=_native_parent_tail(tmp_path)
    path=tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records=[json.loads(line) for line in path.read_text().splitlines()]
    records[2]['tool_calls'][0]['args'].update(StartLine=25,EndLine=33,ContentOffset=0)
    records[3]['content']=_provider_frame('File Path: `file:///workspace/file`\nTotal Lines: 33\nTotal Bytes: 27167\nShowing lines 25 to 33\n25: ERROR is ordinary file data.')
    path.write_text('\n'.join(json.dumps(record) for record in records))
    events=[json.loads(line) for line in stream.splitlines()]
    events[-2]['step_update']['tool_info']['output']='33 lines, 27167 bytes'
    runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events),native_boost=True)
    events[-2]['step_update']['tool_info']['parameters']['StartLine']=24
    runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events),native_boost=True)


def test_native_recovery_uses_existing_secret_projection_without_claiming_hidden_equality(tmp_path):
    from claude_agy_teamwork.security import SecurityGuard
    path, records, events=_paired_management_tail(tmp_path)
    body='You have 1 active subagent(s):\n'+json.dumps([{'conversationId':'native-child','state':'idle','role':'TOKEN=original-secret'}])
    records[3]['content']=_provider_frame(body)
    records[0]['tool_calls'][0]['args']['repair_evidence']=['TOKEN=report-secret']
    events[-2]['step_update']['tool_info']['output']=body
    events[-1]['result']['structured_output']['repair_evidence']=['TOKEN=report-secret']
    path.write_text('\n'.join(json.dumps(record) for record in records))
    stream='\n'.join(json.dumps(event) for event in events)
    saved=runtime.redact_agy_stream(stream,SecurityGuard(str(tmp_path)))
    assert 'original-secret' not in saved and 'report-secret' not in saved
    runtime.parse_agy_stream(saved,native_boost=True)
    events[-2]['step_update']['tool_info']['output']=body.replace('original-secret','different-secret')
    runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events),native_boost=True)




def _native_tool_result(name, args, status='DONE', body='Completed.'):
    return [
        {'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE',
         'created_at': '2026-01-01T00:00:00Z',
         'tool_calls': [{'name': name, 'args': args}]},
        {'source': 'MODEL', 'type': 'GENERIC', 'status': status,
         'created_at': '2026-01-01T00:00:00Z',
         'content': 'Created At: 2026-01-01T00:00:00Z\n'
             + ('' if status == 'RUNNING' else 'Completed At: 2026-01-01T00:00:00Z\n') + body},
    ]


def _native_background_start(task='native-child/task-2', name='run_command'):
    return _native_tool_result(name, {'CommandLine': 'test-command'} if name == 'run_command' else {'Prompt': 'Check progress', 'DurationSeconds': 30}, 'RUNNING',
        'Tool is running as a background task with task id: ' + task + '\nTask Description: synthetic')


def _paired_parent_failed_tool(tmp_path):
    stream = _native_parent_tail(tmp_path)
    events = [json.loads(line) for line in stream.splitlines()]
    path = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records = [json.loads(line) for line in path.read_text().splitlines()]
    message = 'failed to read file: missing file'
    planner = dict(records[2], step_index=2, created_at='2026-01-01T00:00:00Z')
    receipt = dict(records[3], step_index=3, status='ERROR', error=message, created_at='2026-01-01T00:00:00Z',
                   content=_provider_frame('Encountered error in step execution: '+message,'2026-01-01T00:00:00Z'))
    records = [planner, receipt]+records[:2]
    update = dict(events[-2]['step_update'], step_index=3, state='ERROR')
    update['tool_info'] = {'name':'view_file','parameters':{'AbsolutePath':'/workspace/file'},
                           'error':{'type':'TOOL_ERROR','message':message}}
    events[-2] = dict(event='step_update',step_update=update)
    active = json.loads(json.dumps(events[-2])); active['step_update']['state']='ACTIVE'; del active['step_update']['tool_info']['error']
    events[2:2] = [active, events.pop(-2)]
    path.write_text('\n'.join(json.dumps(r) for r in records))
    return path, records, events




@pytest.mark.parametrize('size',[511,512,513,700])
def test_native_command_display_uses_observed_unicode_projection(tmp_path,size):
    stream=_native_parent_tail(tmp_path,name='run_command',args={'CommandLine':'α😀'*(size//2)+'α'*(size%2)})
    path=tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records=[json.loads(l) for l in path.read_text().splitlines()]
    events=[json.loads(l) for l in stream.splitlines()]
    # Production command completed before the report, not an allowed read tail.
    records=[dict(records[2],step_index=2),dict(records[3],step_index=3)]+records[:2]
    for r in records[:2]:r['created_at']='2026-01-01T00:00:00Z'
    full=records[0]['tool_calls'][0]['args']['CommandLine']
    update=events.pop(-2);update['step_update']['step_index']=3
    update['step_update']['tool_info']['parameters']['CommandLine']=full[:512]+'…' if len(full)>512 else full
    events.insert(2,update)
    path.write_text('\n'.join(json.dumps(r) for r in records))
    runtime.parse_agy_stream('\n'.join(json.dumps(e) for e in events),native_boost=True)
    assert records[0]['tool_calls'][0]['args']['CommandLine']==full




@pytest.mark.parametrize('defect',['prefix','ascii-marker','511-prefix','missing-marker','short-full','wrong-key','wrong-tool'])
def test_native_command_display_is_informational_for_all_projection_shapes(tmp_path,defect):
    name='view_file' if defect=='wrong-tool' else 'run_command'
    key='AbsolutePath' if defect=='wrong-tool' else 'Cwd' if defect=='wrong-key' else 'CommandLine'
    full='α😀'*350 if defect!='short-full' else 'α'*512
    args={key:full}
    if key=='Cwd':args['CommandLine']='pwd'
    stream=_native_parent_tail(tmp_path,name=name,args=args)
    events=[json.loads(l) for l in stream.splitlines()]
    path=tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records=[json.loads(l) for l in path.read_text().splitlines()]
    records=[dict(records[2],step_index=2),dict(records[3],step_index=3)]+records[:2]
    for r in records[:2]:r['created_at']='2026-01-01T00:00:00Z'
    update=events.pop(-2);update['step_update']['step_index']=3
    display=full[:512]+'…'
    if defect=='prefix':display='β'+display[1:]
    elif defect=='ascii-marker':display=full[:512]+'...'
    elif defect=='511-prefix':display=full[:511]+'…'
    elif defect=='missing-marker':display=full[:512]
    update['step_update']['tool_info']['parameters'][key]=display
    events.insert(2,update);path.write_text('\n'.join(json.dumps(r) for r in records))
    runtime.parse_agy_stream('\n'.join(json.dumps(e) for e in events),native_boost=True)




def _childless_current_stream(tmp_path, monkeypatch, *, finish_event=True):
    monkeypatch.setenv('HOME', str(tmp_path))
    payload = {'work_summary': '', 'tests_run': ['', 'x'*1025],
               'repair_evidence': ['same', 'same'], 'internal_review_completed': False,
               'unresolved_blockers': ['blocked', 'blocked'], 'task_id': 'untrusted'}
    path = tmp_path / '.gemini/antigravity/brain/conversation-1/.system_generated/logs/transcript_full.jsonl'
    path.parent.mkdir(parents=True)
    path.write_text('\n'.join(json.dumps(r) for r in [
        dict(step_index=98, source='MODEL', type='PLANNER_RESPONSE', status='DONE',
             created_at='2026-01-01T00:00:02Z', tool_calls=[dict(name='finish', args=payload)]),
        dict(step_index=99, source='MODEL', type='GENERIC', status='DONE', created_at='2026-01-01T00:00:03Z')]))
    records = [json.loads(line) for line in _work_stream(payload).splitlines()]
    records[0]['init'] = {'expanded_commands':[{'name':'boost','type':'system'}]}
    if not finish_event: del records[1]
    return records, path


@pytest.mark.parametrize('native', [True, False])
@pytest.mark.parametrize('finish_event', [True, False])
def test_current_raw_finish_accepts_zero_children_and_relaxed_report(tmp_path, monkeypatch, native, finish_event):
    records, _ = _childless_current_stream(tmp_path, monkeypatch, finish_event=finish_event)
    finish, conversation = runtime.parse_agy_stream('\n'.join(map(json.dumps, records)), native_boost=native,
        require_teamwork=not native, invocation_started_at='2026-01-01T00:00:01Z')
    assert conversation == 'conversation-1'
    assert finish.work_summary == '' and finish.unresolved_blockers == ('blocked','blocked')
    assert finish.extra_fields['task_id'] == 'untrusted'


@pytest.mark.parametrize('defect', ['stale', 'no-ack', 'wrong-payload', 'no-window'])
def test_raw_finish_fallback_keeps_current_call_and_ack_boundary(tmp_path, monkeypatch, defect):
    records, path = _childless_current_stream(tmp_path, monkeypatch, finish_event=False)
    raw = [json.loads(line) for line in path.read_text().splitlines()]
    started = '2026-01-01T00:00:01Z'
    if defect == 'stale': started = '2026-01-01T00:00:04Z'
    elif defect == 'no-ack': raw.pop()
    elif defect == 'wrong-payload': raw[0]['tool_calls'][0]['args']['work_summary'] = 'replaced'
    elif defect == 'no-window': started = None
    path.write_text('\n'.join(map(json.dumps, raw)))
    with pytest.raises(ValueError):
        runtime.parse_agy_stream('\n'.join(map(json.dumps, records)), native_boost=True, invocation_started_at=started)


def test_native_display_arguments_and_view_counts_do_not_override_raw_receipt(tmp_path):
    stream = _native_parent_tail(tmp_path)
    records = [json.loads(line) for line in stream.splitlines()]
    info = records[-2]['step_update']['tool_info']
    info['parameters'] = {'AbsolutePath':'clipped-or-other-display'}
    info['output'] = '999 lines, 999 bytes'
    finish, _ = runtime.parse_agy_stream('\n'.join(map(json.dumps, records)), native_boost=True)
    assert finish.work_summary


def test_completed_read_failure_after_finish_is_preserved_and_settled(tmp_path):
    stream = _native_parent_tail(tmp_path)
    from pathlib import Path
    path=tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    raw=[json.loads(line) for line in path.read_text().splitlines()]
    raw[-1]['status']='ERROR';raw[-1]['error']='missing file'
    raw[-1]['content']=_provider_frame('Encountered error in step execution: missing file')
    path.write_text('\n'.join(map(json.dumps,raw)))
    events=[json.loads(line) for line in stream.splitlines()]
    update=events[-2]['step_update'];update['state']='ERROR'
    update['tool_info'].pop('output');update['tool_info']['error']={'type':'TOOL_ERROR','message':'missing file'}
    runtime.parse_agy_stream('\n'.join(map(json.dumps,events)),native_boost=True)
    assert json.loads(path.read_text().splitlines()[-1])['status']=='ERROR'




@pytest.mark.parametrize('defect',[None,'semantic-failure','missing-finish'])
def test_unknown_terminal_error_uses_current_finish_and_settlement_not_error_words(tmp_path,defect):
    events=[json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    result=events[-1]['result']; result.update(status='ERROR',error='Remote stream socket was unexpectedly retired: provider code 9007')
    if defect=='semantic-failure':result['semantic_failure']={'reason':'execution aborted before finish'}
    elif defect=='missing-finish':events.pop(-2)
    stream='\n'.join(map(json.dumps,events)); warnings=[]
    if defect:
        with pytest.raises(ValueError):runtime._parse_agy_stream(stream,native_boost=True,warnings=warnings)
    else:
        finish,_,error=runtime._parse_agy_stream(stream,native_boost=True,warnings=warnings)
        assert finish and error==result['error'] and any(error in w for w in warnings)


@pytest.mark.parametrize('start,accepted',[
    ('2026-01-01T00:00:01Z',True),
    ('2026-01-01T00:00:04Z',False),
])
@pytest.mark.parametrize('native',[True,False])
def test_stream_finish_done_still_requires_current_original_finish_ack(tmp_path,monkeypatch,start,accepted,native):
    events,_path=_childless_current_stream(tmp_path,monkeypatch,finish_event=True)
    stream='\n'.join(map(json.dumps,events))
    if accepted:
        finish,_=runtime.parse_agy_stream(stream,native_boost=native,require_teamwork=not native,invocation_started_at=start)
        assert finish.work_summary==''
    else:
        with pytest.raises(ValueError,match='current invocation|precedes'):
            runtime.parse_agy_stream(stream,native_boost=native,require_teamwork=not native,invocation_started_at=start)


def _two_reactivated_current_children(tmp_path):
    events,parent_path,child_path=_reactivated_native_stream(tmp_path)
    parent=[json.loads(line) for line in parent_path.read_text().splitlines()]
    child=[json.loads(line) for line in child_path.read_text().splitlines()]
    del child[5:9]  # Existing children can finish directly without new descendants.
    child_path.with_name('transcript_full.jsonl').write_text('\n'.join(map(json.dumps,child)))
    second_path=tmp_path/'native-second/.system_generated/logs/transcript.jsonl'
    second_path.parent.mkdir(parents=True)
    second=json.loads(json.dumps(child).replace('native-child','native-second'))
    for record in second:
        if record['step_index'] in {3,4}:
            record['created_at']='2026-01-01T00:00:03Z'
            record['content']=record['content'].replace('00:00:02Z','00:00:03Z')
    second_path.write_text('\n'.join(map(json.dumps,second)))
    second_path.with_name('transcript_full.jsonl').write_text(second_path.read_text())
    declaration=dict(parent[1]['tool_calls'][0]['args']['Subagents'][0],Role='Other Specialist',Prompt='Other original work')
    parent[1]['tool_calls'][0]['args']['Subagents'].append(declaration)
    first_spawn={'conversationId':'native-child','logAbsoluteUri':child_path.as_uri(),'workspaceUris':['file:///workspace']}
    second_spawn={**first_spawn,'conversationId':'native-second','logAbsoluteUri':second_path.as_uri()}
    footer='The subagents will send you a message when they have completed their task or require guidance. There is no need to poll for their responses.'
    parent[2]['content']='Created At: now\nCompleted At: now\nCreated the following subagents:\n'+json.dumps(first_spawn)+'\n'+json.dumps(second_spawn)+'\n'+footer
    args={'Recipient':'native-second','Message':'Repair the current findings.'}
    parent[7]['tool_calls']=[{'name':'send_message','args':args}]
    parent[8]['content']=_provider_frame('Message sent to "native-second".','2026-01-01T00:00:03Z')
    events[3]['step_update'].update(tool_name='send_message',tool_info={'name':'send_message','parameters':args,'output':'Message sent to "native-second".'})
    entries=[{'conversationId':'native-child','state':'idle','role':'DeepCoder','transcript':child_path.as_uri()},
             {'conversationId':'native-second','state':'idle','role':'Other Specialist','transcript':second_path.as_uri()}]
    for event in (events[1],events[4]):
        output='You have 2 active subagent(s):\n'+json.dumps(entries)
        event['step_update']['tool_info']['output']=output
        raw=next(r for r in parent if r['step_index']==event['step_update']['step_index'])
        raw['content']=_provider_frame(output,raw['created_at'])
    parent_path.write_text('\n'.join(map(json.dumps,parent)))
    return events,parent_path,second_path


@pytest.mark.parametrize('display', ['clipped', 'different', 'omitted', 'empty'])
@pytest.mark.parametrize('entry', ['parse', 'extract'])
def test_message_display_is_informational_with_exact_current_delivery(tmp_path, display, entry):
    events, _parent, _child = _reactivated_native_stream(tmp_path)
    parameters = events[2]['step_update']['tool_info']['parameters']
    if display == 'omitted':
        parameters.pop('Message')
    else:
        parameters['Message'] = {'clipped': 'Repair...', 'different': 'Another task.', 'empty': ''}[display]
    stream = '\n'.join(map(json.dumps, events))
    finish, conversation = (runtime.parse_agy_stream(stream, native_boost=True)
                            if entry == 'parse' else runtime.extract_root_native_finish(stream))
    assert conversation == 'conversation-1' and finish.work_summary == 'Current repair'


@pytest.mark.parametrize('defect', [None, 'ack', 'payload', 'stale'])
def test_finish_tool_active_precursor_requires_current_own_ack(tmp_path, monkeypatch, defect):
    events, path = _childless_current_stream(tmp_path, monkeypatch)
    active = json.loads(json.dumps(events[1]))
    active['step_update'].update(state='ACTIVE', step_type='tool', tool_name='finish')
    events.insert(1, active)
    raw = [json.loads(line) for line in path.read_text().splitlines()]
    started = '2026-01-01T00:00:01Z'
    if defect == 'ack': raw[1]['status'] = 'RUNNING'
    elif defect == 'payload': raw[0]['tool_calls'][0]['args']['work_summary'] = 'forged'
    elif defect == 'stale': started = '2026-01-01T00:00:04Z'
    path.write_text('\n'.join(map(json.dumps, raw)))
    stream = '\n'.join(map(json.dumps, events))
    if defect is None:
        finish, conversation = runtime.extract_root_native_finish(stream, invocation_started_at=started)
        assert finish.work_summary == '' and conversation == 'conversation-1'
    else:
        with pytest.raises(ValueError):
            runtime.extract_root_native_finish(stream, invocation_started_at=started)

@pytest.mark.parametrize('native', [True, False])
@pytest.mark.parametrize('finish_event', [True, False])
@pytest.mark.parametrize('finish_ordinal', [0, 1])
@pytest.mark.parametrize('tail_name', ['view_file', 'run_command'])
def test_current_finish_batch_uses_only_own_ack_with_legacy_tail_contract(tmp_path, monkeypatch, native, finish_event, finish_ordinal, tail_name):
    events, path = _childless_current_stream(tmp_path, monkeypatch, finish_event=finish_event)
    raw = [json.loads(line) for line in path.read_text().splitlines()]
    finish_call = raw[0]['tool_calls'][0]
    read = {'name':tail_name, 'args':{'AbsolutePath':'/workspace/file'} if tail_name == 'view_file' else {'CommandLine':'echo late'}}
    raw[0]['tool_calls'] = [finish_call, read] if finish_ordinal == 0 else [read, finish_call]
    raw.append(dict(raw[1], step_index=100))
    path.write_text('\n'.join(map(json.dumps, raw)))
    if finish_event: events[1]['step_update']['step_index'] = 99 + finish_ordinal
    text = '\n'.join(map(json.dumps, events))
    if not native and finish_ordinal == 0 and tail_name == 'run_command':
        with pytest.raises(ValueError):
            runtime.parse_agy_stream(text, native_boost=native, require_teamwork=not native, invocation_started_at='2026-01-01T00:00:01Z')
    else:
        finish, conversation = runtime.parse_agy_stream(text, native_boost=native, require_teamwork=not native, invocation_started_at='2026-01-01T00:00:01Z')
        assert conversation == 'conversation-1' and finish.work_summary == ''


def test_080_boost_metadata_and_blank_record_are_informational(tmp_path):
    stream = _native_stream(tmp_path)
    events = [json.loads(line) for line in stream.splitlines()]
    events[0]['init']['expanded_commands'][0]['provider_version'] = 'new'
    finish, conversation = runtime.parse_agy_stream('\n\n'.join(map(json.dumps, events)) + '\n\n', native_boost=True)
    assert conversation == 'conversation-1' and finish is not None



@pytest.mark.parametrize('timing', ['partial','during-read','stable'])
def test_080_original_fallback_never_accepts_partial_or_changing_prefix(tmp_path,monkeypatch,timing):
    from pathlib import Path
    events,path=_childless_current_stream(tmp_path,monkeypatch,finish_event=False)
    complete=path.read_text();raw=[json.loads(line) for line in complete.splitlines()]
    if timing=='partial':path.write_text(json.dumps(raw[0])+'\n'+json.dumps(raw[1])[:12])
    actual_read=Path.read_text
    def read(file,*args,**kwargs):
        text=actual_read(file,*args,**kwargs)
        if file==path and timing=='during-read':file.write_text(text+'\n')
        return text
    monkeypatch.setattr(Path,'read_text',read)
    text='\n'.join(map(json.dumps,events))
    if timing=='stable':assert runtime.parse_agy_stream(text,native_boost=True,invocation_started_at='2026-01-01T00:00:01Z')[0]
    else:
        with pytest.raises(ValueError):runtime.parse_agy_stream(text,native_boost=True,invocation_started_at='2026-01-01T00:00:01Z')
        monkeypatch.setattr(Path,'read_text',actual_read)
        path.write_text(complete)
        assert runtime.parse_agy_stream(text,native_boost=True,invocation_started_at='2026-01-01T00:00:01Z')[0]



@pytest.mark.parametrize('consumer',['parse','extract','settlement','messages','interrupted-stop','interrupted-combine','quota'])
def test_080_blank_records_are_shared_across_all_provider_consumers(tmp_path,consumer):
    def spaced(text):return '\n\n'+text.replace('\n','\n\n')+'\n\n'
    if consumer.startswith('interrupted'):
        old=_interrupted_restart_stream(tmp_path)
        current=_interrupted_current_stream(tmp_path) if consumer=='interrupted-combine' else None
        parent=tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
        parent.write_text(spaced(parent.read_text()))
        if consumer=='interrupted-stop':runtime.require_interrupted_native_boost_stop(spaced(old),'conversation-1')
        else:
            combined=runtime.combine_native_boost_streams([spaced(old)],spaced('\n'.join(map(json.dumps,current))))
            assert runtime.parse_agy_stream(combined,native_boost=True)[0]
        return
    stream=_native_stream(tmp_path)
    for path in tmp_path.rglob('transcript*.jsonl'):path.write_text(spaced(path.read_text()))
    if consumer=='parse':assert runtime.parse_agy_stream(spaced(stream),native_boost=True)[0]
    elif consumer=='extract':assert runtime.extract_root_native_finish(spaced(stream))[0]
    elif consumer=='settlement':runtime.require_native_boost_settled(spaced(stream))
    elif consumer=='messages':runtime.require_native_boost_messages_safe(spaced(stream))
    else:
        events=[json.loads(line) for line in stream.splitlines()]
        events=[e for e in events if e.get('step_update',{}).get('step_type')!='finish']
        events[-1]['result']={'conversation_id':'conversation-1','status':'ERROR','error':'API error (attempt 1): RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 21s.'}
        result=runtime._quota_failure(spaced('\n'.join(map(json.dumps,events))),native_boost=True)
        assert result==('conversation-1','API error (attempt 1): RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 21s.',True)




@pytest.mark.parametrize('defect',['missing','duplicate','wrong-conversation'])
@pytest.mark.parametrize('native',[True,False])
def test_080_init_identity_remains_authoritative(tmp_path,monkeypatch,defect,native):
    events,path=_childless_current_stream(tmp_path,monkeypatch)
    if defect=='missing':events.pop(0)
    elif defect=='duplicate':events.insert(1,dict(events[0]))
    else:events[0]['conversation_id']='other-parent'
    with pytest.raises(ValueError):runtime.parse_agy_stream('\n'.join(map(json.dumps,events)),native_boost=native)

@pytest.mark.parametrize('role',['','omitted'])
@pytest.mark.parametrize('consumer',['parse','quota'])
def test_080_optional_child_role_and_prompt_display_do_not_gate_consumers(tmp_path,role,consumer):
    events=[json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    info=events[1]['step_update']['subagent_info']['subagents'][0]
    if role=='omitted':info.pop('role',None)
    else:info['role']=role
    info.pop('initial_prompt',None)
    if consumer=='parse':assert runtime.parse_agy_stream('\n'.join(map(json.dumps,events)),native_boost=True)[0]
    else:
        events=[e for e in events if e.get('step_update',{}).get('step_type')!='finish']
        events[-1]['result']={'conversation_id':'conversation-1','status':'ERROR','error':'API error (attempt 1): RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 21s.'}
        assert runtime._quota_failure('\n'.join(map(json.dumps,events)),native_boost=True)[2] is True




@pytest.mark.parametrize('original_metadata', [False, True])
@pytest.mark.parametrize('repeat', ['none', 'exact', 'metadata'])
def test_interrupted_boost_metadata_preserves_activation_and_repeat_guard(tmp_path, original_metadata, repeat):
    old = [json.loads(line) for line in _interrupted_restart_stream(tmp_path).splitlines()]
    current = _interrupted_current_stream(tmp_path)
    if original_metadata:
        old[0]['init']['expanded_commands'][0]['provider_metadata'] = {'version': 2}
    if repeat != 'none':
        current[0]['init']['expanded_commands'] = [dict(name='boost', type='system')]
        if repeat == 'metadata':
            current[0]['init']['expanded_commands'][0]['provider_metadata'] = {'version': 3}
    previous, fresh = ('\n'.join(map(json.dumps, records)) for records in (old, current))
    if repeat != 'none':
        with pytest.raises(ValueError, match='reactivated Boost'):
            runtime.combine_native_boost_streams([previous], fresh)
    else:
        combined = runtime.combine_native_boost_streams([previous], fresh)
        finish, conversation = runtime.parse_agy_stream(combined, native_boost=True)
        assert finish.work_summary == 'Implemented' and conversation == 'conversation-1'


@pytest.mark.parametrize('case', [
    'done', 'error', 'fallback', 'no-boost', 'wrong-step', 'wrong-tool',
    'wrong-ordinal', 'wrong-ack', 'active', 'unsafe-original', 'missing-original', 'boolean-step',
])
def test_080_legacy_parent_tail_uses_exact_original_authority(tmp_path, case):
    events = [json.loads(line) for line in _native_parent_tail(tmp_path).splitlines()]
    path = tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    records = [json.loads(line) for line in path.read_text().splitlines()]
    # Authentic original batch: finish ordinal 0 / ACK 99, read ordinal 1 / ACK 100.
    records[0]['tool_calls'].append(records[2]['tool_calls'][0])
    records = records[:2] + [dict(records[3], step_index=100)]
    update = events[-2]['step_update']
    update.update(step_index=100, ordinal=1)
    if case == 'error':
        message = 'failed to read file: missing file'
        records[-1].update(status='ERROR', error=message,
                             content=_provider_frame('Encountered error in step execution: '+message))
        update['state'] = 'ERROR'
        update['tool_info'] = {'name':'view_file', 'parameters':{'AbsolutePath':'/workspace/file'},
                               'error':{'type':'TOOL_ERROR', 'message':message}}
    elif case == 'wrong-step': update['step_index'] = 101
    elif case == 'boolean-step': update['step_index'] = True
    elif case == 'wrong-tool': update['tool_name'] = 'write_to_file'
    elif case == 'wrong-ordinal': update['ordinal'] = 0
    elif case == 'wrong-ack': records[-1]['source'] = 'SYSTEM'
    elif case == 'active': update['state'] = 'ACTIVE'
    elif case == 'unsafe-original':
        records += [dict(records[0], step_index=101, tool_calls=[{'name':'write_to_file','args':{'TargetFile':'/workspace/f','CodeContent':'x'}}]),
                    dict(records[-1], step_index=102)]
    if case == 'no-boost': events[0].pop('init')
    if case == 'fallback': events.pop(-3)
    path.write_text('\n'.join(json.dumps(record) for record in records))
    if case == 'missing-original': path.unlink()
    stream = '\n'.join(json.dumps(event) for event in events)
    kwargs = {'invocation_started_at':'2026-01-01T00:00:00Z'} if case == 'fallback' else {}
    if case in {'done','error','fallback','no-boost'}:
        finish, conversation = runtime.parse_agy_stream(stream, **kwargs)
        assert finish.internal_review_completed
        assert conversation == 'conversation-1'
    else:
        with pytest.raises(ValueError): runtime.parse_agy_stream(stream, **kwargs)


def test_080_legacy_no_tail_keeps_no_original_compatibility(tmp_path):
    events = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    (tmp_path / 'conversation-1/.system_generated/logs/transcript_full.jsonl').unlink()
    finish, conversation = runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events))
    assert finish.internal_review_completed
    assert conversation == 'conversation-1'


@pytest.mark.parametrize('update', [None, []])
def test_080_legacy_parent_tail_rejects_malformed_update(tmp_path, update):
    events = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    events.insert(-1, {'event':'step_update', 'step_update':update})
    with pytest.raises(ValueError, match='invalid step identity'):
        runtime.parse_agy_stream('\n'.join(json.dumps(event) for event in events))


@pytest.mark.parametrize('case', [
    'old', 'cli', 'missing', 'collision', 'corrupt', 'unstable', 'unreadable',
    'wrong-conversation', 'missing-ack', 'wrong-source', 'stale', 'wrong-payload',
])
def test_080_childless_original_known_roots(tmp_path, monkeypatch, case):
    from pathlib import Path
    events, old = _childless_current_stream(tmp_path, monkeypatch)
    cli = tmp_path / '.gemini/antigravity-cli/brain/conversation-1/.system_generated/logs/transcript_full.jsonl'
    cli.parent.mkdir(parents=True)
    cli.write_bytes(old.read_bytes())
    if case != 'collision': old.unlink()
    path = cli
    if case == 'old':
        cli.rename(old)
        path = old
    elif case == 'missing': cli.unlink()
    elif case == 'corrupt': cli.write_text('{incomplete')
    elif case in {'unstable', 'unreadable'}:
        read_text = Path.read_text
        def altered_read(target, *args, **kwargs):
            if target == cli:
                if case == 'unreadable': raise PermissionError('blocked original')
                text = read_text(target, *args, **kwargs)
                target.write_text(text+'\n')
                return text
            return read_text(target, *args, **kwargs)
        monkeypatch.setattr(Path, 'read_text', altered_read)
    elif case == 'wrong-conversation': events[0]['conversation_id'] = 'other-parent'
    elif case in {'missing-ack','wrong-source','stale','wrong-payload'}:
        records = [json.loads(line) for line in path.read_text().splitlines()]
        if case == 'missing-ack': records.pop()
        elif case == 'wrong-source': records[-1]['source'] = 'SYSTEM'
        elif case == 'stale':
            for record in records: record['created_at'] = '2025-01-01T00:00:00Z'
        elif case == 'wrong-payload': records[0]['tool_calls'][0]['args']['work_summary'] = 'different'
        path.write_text('\n'.join(map(json.dumps, records)))
    stream = '\n'.join(map(json.dumps, events))
    kwargs = {'native_boost':True, 'invocation_started_at':'2026-01-01T00:00:01Z'}
    if case in {'old','cli','wrong-source'}:
        assert runtime.parse_agy_stream(stream, **kwargs)[1] == 'conversation-1'
    else:
        with pytest.raises(ValueError): runtime.parse_agy_stream(stream, **kwargs)


@pytest.mark.parametrize('missing_bound', [False, True])
def test_080_child_hint_can_fall_back_to_independent_parent_root(tmp_path, monkeypatch, missing_bound):
    events, home_path = _childless_current_stream(tmp_path / 'home', monkeypatch)
    stream = _native_stream(tmp_path / 'observed')
    bound = tmp_path / 'observed/conversation-1/.system_generated/logs/transcript_full.jsonl'
    home_path.write_bytes(bound.read_bytes())
    cli = tmp_path / 'home/.gemini/antigravity-cli/brain/conversation-1/.system_generated/logs/transcript_full.jsonl'
    cli.parent.mkdir(parents=True)
    cli.write_bytes(bound.read_bytes())
    if missing_bound:
        bound.unlink()
        with pytest.raises(ValueError, match='ambiguous'):
            runtime.parse_agy_stream(stream, native_boost=True)
    else:
        assert runtime.parse_agy_stream(stream, native_boost=True)[1] == 'conversation-1'



def _exact_bound_event_format_stream(tmp_path, incident):
    """Sanitized provider shapes; all new updates bind original receipt indexes."""
    events = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    path = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
    parent = [json.loads(line) for line in path.read_text().splitlines()]
    role = 'Implementation Specialist' if incident == 'product-review-crud' else 'Implementation Worker'
    declaration = dict(Model='inherit', Prompt='Authorized work. '*1400,
                       Role=role, TypeName='DeepCoder', Workspace='inherit')
    child = events[1]['step_update']['subagent_info']['subagents'][0]
    child.update(role=role, type_name='DeepCoder', initial_prompt=declaration['Prompt'])
    events[1]['step_update']['step_index'] = 3
    stamp = '2026-01-01T00:00:00Z'
    parent[:0] = [
        dict(step_index=1,source='SYSTEM_SDK',type='EPHEMERAL_MESSAGE',status='DONE',created_at=stamp,content='Provider informational notice.'),
        dict(step_index=2,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at=stamp,tool_calls=[dict(name='invoke_subagent',args={'Subagents':[declaration]})]),
        dict(step_index=3,source='MODEL',type='GENERIC',status='DONE',created_at=stamp,content=_provider_frame('Created the following subagents:\n'+json.dumps(dict(conversationId=child['conversation_id'],logAbsoluteUri=child['log_uri']))+'\nThe subagents will send you a message.',stamp)),
    ]
    active = dict(event='step_update',step_update=dict(conversation_id='conversation-1',step_index=3,state='ACTIVE',step_type='tool',tool_name='invoke_subagent',tool_info=dict(name='invoke_subagent',parameters={'Subagents':[dict(declaration,Prompt=declaration['Prompt'][:512]+'…')]})))
    sdk = dict(event='step_update',step_update=dict(conversation_id='conversation-1',step_index=1,state='DONE',step_type='unknown'))
    events[1:1] = [sdk,active]
    return path,parent,events


@pytest.mark.parametrize('incident', ['product-review-crud','req057-remove-general-ui'])
@pytest.mark.parametrize('format_case', ['sdk','precursor','both','active-child'])
def test_native_exact_bound_provider_event_formats(tmp_path, incident, format_case):
    path,parent,events = _exact_bound_event_format_stream(tmp_path,incident)
    if format_case == 'sdk': events.pop(2)
    elif format_case == 'precursor': events.pop(1)
    elif format_case == 'active-child':
        events[2]['step_update']['subagent_info'] = events[3]['step_update']['subagent_info']
    path.write_text('\n'.join(map(json.dumps,parent)))
    stream = '\n'.join(map(json.dumps,events))
    finish,conversation = runtime.parse_agy_stream(stream,native_boost=True)
    assert finish.internal_review_completed and conversation == 'conversation-1'
    runtime.require_native_boost_settled(stream)







@pytest.mark.parametrize('variation', ['invalid-history', 'error-history', 'unknown-event', 'result-middle', 'active-history', 'broken-delegation', 'invalid-sibling', 'display-metadata', 'extra-report-fields', 'unrelated-conversation', 'later-error-result', 'old-finish-event'])
def test_current_finish_own_ack_tolerates_unrelated_history(tmp_path, monkeypatch, variation):
    events, path = _childless_current_stream(tmp_path, monkeypatch)
    raw = [json.loads(line) for line in path.read_text().splitlines()]
    if variation in {'invalid-history', 'error-history'}:
        raw[:0] = [dict(step_index=530, source='MODEL', type='PLANNER_RESPONSE', status='DONE', created_at='2026-01-01T00:00:00Z', tool_calls=[dict(name='run_command', args={'Command': 'pwd'})]), dict(step_index=531, source='MODEL', type='GENERIC', status='INVALID' if variation == 'invalid-history' else 'ERROR', created_at='2026-01-01T00:00:00Z', error='missing Cwd')]
    elif variation == 'unknown-event': events.append({'event': 'informational', 'message': 'diagnostic'})
    elif variation == 'result-middle': events.append({'event': 'step_summary', 'step_summary': {'message': 'after result'}})
    elif variation == 'active-history': events.insert(1, {'event':'step_update','step_update':{'step_index':8,'state':'ACTIVE','step_type':'tool'}})
    elif variation == 'broken-delegation': events.insert(1, {'event':'step_update','step_update':{'step_index':8,'state':'DONE','step_type':'subagent','tool_name':'invoke_subagent','subagent_info':{'subagents':[{}]}}})
    elif variation == 'invalid-sibling':
        raw[0]['tool_calls'].insert(0, {'name': 'run_command', 'args': {}})
        raw.insert(1, dict(step_index=97, source='MODEL', type='GENERIC', status='INVALID', created_at='2026-01-01T00:00:02Z', error='missing Cwd'))
    elif variation == 'display-metadata': events[1]['step_update'].update(source='display', type='display', ordinal=500)
    elif variation == 'unrelated-conversation': events.insert(1, {'event':'step_update','conversation_id':'other','step_update':{'conversation_id':'other','state':'ACTIVE','step_type':'tool'}})
    elif variation == 'later-error-result': events.append({'event':'result','result':{'conversation_id':'conversation-1','status':'ERROR','error':'stream closed'}})
    elif variation == 'old-finish-event': events.insert(1, {'event':'step_update','step_update':{'conversation_id':'conversation-1','step_index':30,'state':'DONE','step_type':'finish'}})
    else: events[-1]['result']['structured_output']['task_id'] = 'display-only'
    path.write_text('\n'.join(map(json.dumps,raw)))
    finish, conversation = runtime.parse_agy_stream('\n'.join(map(json.dumps,events)), native_boost=True, invocation_started_at='2026-01-01T00:00:01Z')
    assert conversation == 'conversation-1' and finish.internal_review_completed is False


@pytest.mark.parametrize('defect', ['missing-ack', 'failed-ack', 'invalid-ack', 'misbound-step', 'other-conversation', 'stale-call', 'stale-ack', 'failed-call', 'ack-error-field'])
def test_current_finish_own_ack_rejects_current_identity_or_failure(tmp_path, monkeypatch, defect):
    events, path = _childless_current_stream(tmp_path, monkeypatch)
    raw = [json.loads(line) for line in path.read_text().splitlines()]
    if defect == 'missing-ack': raw.pop()
    elif defect == 'failed-ack': raw[1]['status'] = 'ERROR'
    elif defect == 'invalid-ack': raw[1]['status'] = 'INVALID'
    elif defect == 'misbound-step': raw[1]['step_index'] = 500
    elif defect == 'other-conversation': raw[1]['conversation_id'] = 'other'
    elif defect == 'stale-call': raw[0]['created_at'] = '2025-01-01T00:00:00Z'
    elif defect == 'stale-ack': raw[1]['created_at'] = '2025-01-01T00:00:00Z'
    elif defect == 'failed-call': raw[0]['status'] = 'INVALID'
    else: raw[1]['error'] = 'finish argument rejection'
    path.write_text('\n'.join(map(json.dumps, raw)))
    with pytest.raises(ValueError, match='current finish'):
        runtime.parse_agy_stream('\n'.join(map(json.dumps, events)), native_boost=True, invocation_started_at='2026-01-01T00:00:01Z')


@pytest.mark.parametrize('variation', ['unbound-child', 'malformed-envelope', 'restart-notice', 'write-tail', 'unfinished-tail', 'management-args', 'native-arg-rejection', 'delegation-metadata'])
def test_current_finish_registration_ignores_history_and_tail_policy(tmp_path, variation):
    if variation in {'unbound-child', 'malformed-envelope', 'restart-notice'}:
        stream = _native_stream_with_parent_idle_notice(tmp_path, child_id='other-child')
        path = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
        raw = [json.loads(line) for line in path.read_text().splitlines()]
        if variation == 'malformed-envelope': raw[0]['content'] = 'no system envelope'
        elif variation == 'restart-notice': raw[0]['content'] = runtime.RESTART_STOP_NOTICE
    elif variation == 'delegation-metadata':
        path, raw, events = _exact_bound_event_format_stream(tmp_path, 'product-review-crud')
        events[2]['step_update']['tool_info']['parameters']['Subagents'] = [{}]
        events[3]['step_update']['subagent_info']['subagents'] = [{'conversation_id': 'other', 'log_uri': 'invalid'}]
        stream = '\n'.join(map(json.dumps, events))
    else:
        stream = _native_parent_tail(tmp_path, name='write_to_file' if variation == 'write-tail' else 'manage_task', args={'Action': 'list'}, incomplete=variation == 'unfinished-tail')
        path = tmp_path/'conversation-1/.system_generated/logs/transcript_full.jsonl'
        raw = [json.loads(line) for line in path.read_text().splitlines()]
        if variation == 'management-args': raw[-2]['tool_calls'][0]['args'] = {'Action': 'kill', 'Extra': 'display'}
        elif variation == 'native-arg-rejection': raw[-1]['status'] = 'INVALID'; raw[-1]['error'] = 'missing argument'
    path.write_text('\n'.join(map(json.dumps, raw)))
    assert runtime.parse_agy_stream(stream, native_boost=True)[1] == 'conversation-1'
    runtime.require_native_boost_settled(stream)


def test_native_continuation_keeps_informational_records_after_result(tmp_path):
    prior = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    prior.pop(-2)
    prior[-1]['result'].pop('structured_output')
    prior.append({'event': 'informational', 'message': 'prior transport closed'})
    current = [json.loads(line) for line in _native_stream(tmp_path).splitlines()]
    current[0].pop('init')
    current.append({'event': 'informational', 'message': 'current transport closed'})
    combined = runtime.combine_native_boost_streams(['\n'.join(map(json.dumps, prior))], '\n'.join(map(json.dumps, current)))
    assert runtime.parse_agy_stream(combined, native_boost=True)[1] == 'conversation-1'


def test_current_finish_event_cannot_select_earlier_finish_in_parent(tmp_path, monkeypatch):
    events, path = _childless_current_stream(tmp_path, monkeypatch)
    raw = [json.loads(line) for line in path.read_text().splitlines()]
    old = [dict(record, step_index=number) for number, record in enumerate(raw)]
    path.write_text('\n'.join(map(json.dumps, [*old, *raw])))
    events[1]['step_update']['step_index'] = 1
    with pytest.raises(ValueError, match='current finish'):
        runtime.parse_agy_stream('\n'.join(map(json.dumps, events)), native_boost=True, invocation_started_at='2026-01-01T00:00:01Z')
