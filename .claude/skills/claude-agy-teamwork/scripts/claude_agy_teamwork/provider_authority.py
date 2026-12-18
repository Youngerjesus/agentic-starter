"""Current parent finish reconciliation against original records."""
from __future__ import annotations

from datetime import (datetime)
from typing import (Any, Optional)

from claude_agy_teamwork.provider_settlement import (
    _native_tail_safe,
    _require_native_background_settled,
)
from claude_agy_teamwork.provider_transcript import (
    _stream_records,
    _NativeEvidence,
    _native_failed_tool_event,
    _native_management_or_display,
    _native_parent_records,
    _native_delegation_receipt_pairs,
    _native_projected_equal,
    _native_receipt_evidence,
    _native_structured_failure,
    _provider_timestamp,
)


def _current_finish_evidence(text: str, payload: dict[str, Any], *, finish_not_before: Optional[datetime] = None, require_window: bool = False) -> _NativeEvidence:
    """Bind only this parent's current finish to its own successful receipt.

    Provider batches place receipts in call order. The finish ordinal locates
    its receipt; unrelated call arguments, statuses and step arithmetic have no
    authority over completion registration.
    """
    from claude_agy_teamwork.provider_controls import AGY_FINISH_SCHEMA
    events = _stream_records(text)
    conversation = events[0]['conversation_id']
    paths = []
    updates = {}
    finish_steps = set()
    for event in events:
        update = event.get('step_update')
        if not isinstance(update, dict):
            continue
        if update.get('step_type') == 'finish' and update.get('state') == 'DONE':
            if type(update.get('step_index')) is not int:
                raise ValueError('current finish has invalid ACK step identity')
            finish_steps.add(update['step_index'])
            updates[update['step_index']] = (update,)
        info = update.get('subagent_info')
        children = info.get('subagents') if isinstance(info, dict) else None
        if isinstance(children, list):
            for child in children:
                if isinstance(child, dict) and all(isinstance(child.get(k), str) for k in ('conversation_id', 'log_uri')):
                    paths.append((child.get('role', ''), child['conversation_id'], child['log_uri'], child.get('initial_prompt', '')))
    if require_window and finish_not_before is None:
        raise ValueError('Agy finish payload missing current transcript invocation time boundary')
    records = _native_parent_records(paths, conversation) or []
    candidates = [(index, ordinal) for index, record in enumerate(records)
                  if isinstance(record.get('tool_calls'), list)
                  for ordinal, call in enumerate(record['tool_calls'])
                  if isinstance(call, dict) and call.get('name') == 'finish']
    latest = candidates[-1] if candidates else None
    matches = []
    for index, record in enumerate(records):
        calls = record.get('tool_calls')
        if not isinstance(calls, list):
            continue
        for ordinal, call in enumerate(calls):
            if (index, ordinal) != latest:
                continue
            position = index + ordinal + 1
            ack = records[position] if position < len(records) else {}
            label = f'current finish planner={record.get("step_index")} ACK={ack.get("step_index")} status={ack.get("status", "missing")}'
            if finish_steps and ack.get('step_index') not in finish_steps:
                raise ValueError(label + ': successful own acknowledgement missing or stream identity misbound')
            created = _provider_timestamp(record.get('created_at'))
            if finish_not_before is not None and created < finish_not_before:
                raise ValueError(label + ': finish precedes current invocation')
            if record.get('status') != 'DONE' or _native_structured_failure(record):
                raise ValueError(label + ': finish call was rejected or failed')
            if (not ack or ack.get('status') != 'DONE' or ack.get('tool_calls')
                    or type(ack.get('step_index')) is not int or _native_structured_failure(ack)):
                raise ValueError(label + ': successful own acknowledgement unavailable')
            if any(item.get('conversation_id', conversation) != conversation for item in (record, ack)):
                raise ValueError(label + ': acknowledgement belongs to another conversation')
            acknowledged = _provider_timestamp(ack.get('created_at'))
            if acknowledged < created or (finish_not_before is not None and acknowledged < finish_not_before):
                raise ValueError(label + ': acknowledgement precedes current invocation or call')
            args = call.get('args')
            if not isinstance(args, dict) or any(not _native_projected_equal(payload.get(key), args.get(key)) for key in AGY_FINISH_SCHEMA['required']):
                raise ValueError(label + ': actual report contradicts acknowledged finish')
            from claude_agy_teamwork.provider_transcript import _NativeCallEvidence
            matches.append((_NativeCallEvidence(index, ordinal, call, position, ack), acknowledged))
    if len(matches) != 1:
        raise ValueError('current finish successful own ACK is missing, ambiguous or precedes current invocation')
    fact, acknowledged = matches[0]
    return _NativeEvidence(conversation, records, (fact,), updates, fact.receipt_index, acknowledged)


def _current_transcript_finish(text: str, payload: dict[str, Any], invocation_started_at: Optional[str]) -> int:
    evidence = _current_finish_evidence(text, payload,
        finish_not_before=_provider_timestamp(invocation_started_at) if invocation_started_at is not None else None,
        require_window=True)
    return evidence.records[evidence.finish_index]['step_index']


def _index_parent_records(records: list[dict[str, Any]], finish_step: Optional[int]) -> tuple[dict[int, int], Optional[int]]:
    positions = {}
    for index, record in enumerate(records):
        step = record.get('step_index')
        if type(step) is not int or step in positions:
            raise ValueError('native parent transcript has ambiguous step identity')
        positions[step] = index
        calls = record.get('tool_calls')
        if calls:
            if not isinstance(calls, list):
                raise ValueError('native original tool calls are malformed')
            for ordinal in range(len(calls)):
                _native_receipt_evidence(records, index + ordinal + 1, allow_background=True, allow_failed=True)
    finish_index = positions.get(finish_step)
    if finish_step is not None and finish_index is None:
        raise ValueError('native parent finish lacks exact transcript binding')
    return positions, finish_index


def _group_and_validate_stream_events(events: list[dict[str, Any]], conversation: str) -> tuple[dict[int, list[dict[str, Any]]], set[int]]:
    groups: dict[int, list[dict[str, Any]]] = {}
    finish_position = next((index for index, event in enumerate(events) if event.get('step_update', {}).get('step_type') == 'finish' and event['step_update'].get('state') == 'DONE'), None)
    tail_steps = {event['step_update']['step_index'] for event in events[finish_position + 1:] if event.get('event') == 'step_update'} if finish_position is not None else set()
    for event in events:
        if event.get('event') != 'step_update':
            continue
        update = event['step_update']
        step, state = update.get('step_index'), update.get('state')
        if (type(step) is not int or state not in {'ACTIVE', 'DONE', 'ERROR'}
                or event.get('conversation_id', conversation) != conversation
                or update.get('conversation_id', conversation) != conversation):
            raise ValueError('native event has invalid identity or provider error state')
        info = update.get('tool_info')
        for fields in (event, update, info if isinstance(info, dict) else {}):
            failed_info = fields is info and state == 'ERROR' and not fields.get('error_info')
            if _native_structured_failure(fields) and not failed_info:
                raise ValueError('native event contains structured provider error')
        prior = groups.setdefault(step, [])
        if prior and prior[-1]['state'] in {'DONE', 'ERROR'} and state != prior[-1]['state']:
            raise ValueError('native event regressed after terminal receipt')
        prior.append(update)
    return groups, tail_steps


def _validate_delegation_event(
    fact: Any,
    update: dict[str, Any],
    updates: list[dict[str, Any]],
    expected_args: Optional[dict[str, Any]],
    delegation_tool_precursor: bool,
) -> None:
    pairs = _native_delegation_receipt_pairs(fact.call, fact.receipt)
    actual = [invocation for invocation, _declaration in pairs]
    if delegation_tool_precursor:
        _native_management_or_display(fact, update)
        tool_info = update.get('tool_info')
        parameters = tool_info.get('parameters') if isinstance(tool_info, dict) else None
        declarations = parameters.get('Subagents') if isinstance(parameters, dict) else None
        # Prompt prose is display-only; the original planner supplies its authority.
        if (not isinstance(tool_info, dict) or tool_info.get('name') != 'invoke_subagent'
                or not isinstance(parameters, dict) or set(parameters) != set(expected_args)
                or any(not _native_projected_equal(value, expected_args[key]) for key, value in parameters.items() if key != 'Subagents')
                or not isinstance(declarations, list) or len(declarations) != len(pairs)
                or any(not isinstance(observed, dict) or not _native_projected_equal(
                    {key: value for key, value in observed.items() if key != 'Prompt'},
                    {key: value for key, value in declaration.items() if key != 'Prompt'})
                    for observed, (_invocation, declaration) in zip(declarations, pairs))):
            raise ValueError('native delegation precursor arguments conflict with original declarations')
    info = update.get('subagent_info')
    observed = info.get('subagents') if isinstance(info, dict) else None
    if not (delegation_tool_precursor and 'subagent_info' not in update) and (not isinstance(observed, list) or len(observed) != len(actual)
            or any(not isinstance(child, dict) or (child.get('conversation_id') != invocation[1]
                       and not (update['state'] == 'ACTIVE' and (child.get('conversation_id') is None or child.get('conversation_id') == '')))
                   or (child.get('log_uri') != invocation[2]
                       and not (update['state'] == 'ACTIVE' and (child.get('log_uri') is None or child.get('log_uri') == ''))) for child, invocation in zip(observed, actual))):
        raise ValueError('native child identity contradicts its original creation receipt')


def _validate_tool_event(
    fact: Any,
    update: dict[str, Any],
    expected_type: Optional[str],
    expected_args: Optional[dict[str, Any]],
) -> None:
    if update.get('tool_name') != fact.call['name']:
        raise ValueError('native event action conflicts with normalized receipt')
    info = update.get('tool_info')
    if expected_type == 'tool':
        parameters = info.get('parameters') if isinstance(info, dict) else None
        if fact.call['name'] in {'manage_task', 'manage_subagents', 'send_message'}:
            lifecycle_args = expected_args
            lifecycle_parameters = parameters
            if fact.call['name'] == 'send_message':
                if not isinstance(expected_args.get('Message'), str) or not expected_args['Message']:
                    raise ValueError('native original message is empty or invalid')
                # Message prose is display only; Recipient and other lifecycle identity remain exact.
                lifecycle_args = {key: value for key, value in expected_args.items() if key != 'Message'}
                if isinstance(parameters, dict):
                    lifecycle_parameters = {key: value for key, value in parameters.items() if key != 'Message'}
            if (not isinstance(info, dict) or info.get('name') != fact.call['name']
                    or not isinstance(parameters, dict)
                    or any(key not in lifecycle_args or not _native_projected_equal(value, lifecycle_args[key])
                           for key, value in lifecycle_parameters.items())
                    or not set(lifecycle_args) <= lifecycle_parameters.keys()):
                raise ValueError('native event arguments conflict with normalized receipt')
    if update['state'] == 'ERROR':
        _native_failed_tool_event(fact, update)
    elif update['state'] == 'DONE':
        if fact.receipt.get('status') == 'ERROR':
            raise ValueError('native successful event contradicts failed receipt')
        _native_management_or_display(fact, update)


def _validate_step_update(
    update: dict[str, Any],
    updates: list[dict[str, Any]],
    record: dict[str, Any],
    fact: Any,
    expected_type: Optional[str],
    expected_args: Optional[dict[str, Any]],
) -> None:
    finish_tool_precursor = (
        fact is not None and fact.call['name'] == 'finish'
        and fact.receipt.get('status') == 'DONE'
        and update['state'] == 'ACTIVE' and update.get('step_type') == 'tool'
        and update.get('tool_name') == 'finish'
        and updates[-1]['state'] == 'DONE' and updates[-1].get('step_type') == 'finish'
    )
    delegation_tool_precursor = (
        fact is not None and fact.call['name'] == 'invoke_subagent'
        and fact.receipt.get('status') == 'DONE'
        and update['state'] == 'ACTIVE' and update.get('step_type') == 'tool'
        and update.get('tool_name') == 'invoke_subagent'
        and updates[-1]['state'] == 'DONE' and updates[-1].get('step_type') == 'subagent'
        and updates[-1].get('tool_name') == 'invoke_subagent'
    )
    if update['state'] == 'ERROR' and (fact is None or expected_type != 'tool'):
        raise ValueError('native ERROR state is not an acknowledged failed tool')
    if ((update.get('step_type') != expected_type and not finish_tool_precursor and not delegation_tool_precursor)
            or ('source' in update and update['source'] != record.get('source'))
            or ('type' in update and update['type'] != record.get('type'))
            or ('ordinal' in update and (fact is None or type(update['ordinal']) is not int or update['ordinal'] != fact.ordinal))):
        raise ValueError('native event conflicts with normalized receipt identity')
    if fact and fact.call['name'] == 'invoke_subagent':
        _validate_delegation_event(fact, update, updates, expected_args, delegation_tool_precursor)
    if fact and fact.call['name'] != 'finish':
        _validate_tool_event(fact, update, expected_type, expected_args)
    elif update.get('tool_name') and (fact is None or update['tool_name'] != fact.call['name']):
        raise ValueError('native event unexpected tool identity')


def _reconcile_stream_groups(
    groups: dict[int, list[dict[str, Any]]],
    records: list[dict[str, Any]],
    positions: dict[int, int],
    tail_steps: set[int],
) -> dict[int, Any]:
    calls = {}
    type_mapping = {
        ('MODEL', 'PLANNER_RESPONSE'): 'agent_response',
        ('SYSTEM', 'SYSTEM_MESSAGE'): 'system_message',
        ('SYSTEM_SDK', 'SYSTEM_MESSAGE'): 'system_message',
        ('SYSTEM_SDK', 'EPHEMERAL_MESSAGE'): 'unknown',
        ('SYSTEM', 'CHECKPOINT'): 'checkpoint',
        ('USER_EXPLICIT', 'USER_INPUT'): 'user_input',
    }
    for step, updates in groups.items():
        failed = updates[-1]['state'] == 'ERROR'
        if updates[-1]['state'] not in {'DONE', 'ERROR'}:
            raise ValueError('native completion lacks terminal event progression')
        position = positions.get(step)
        tail = step in tail_steps
        management = any(update.get('tool_name') in {'manage_task', 'manage_subagents'} for update in updates)
        if position is None:
            if failed or tail or management:
                raise ValueError('native event lacks authoritative transcript binding')
            # Compact prefinish updates may omit original receipt indexes.
            continue
        record = records[position]
        if _native_structured_failure(record) and record.get('status') != 'ERROR':
            raise ValueError('native full transcript contains structured provider error')
        fact = None
        if record.get('source') == 'MODEL' and record.get('type') == 'GENERIC':
            fact = _native_receipt_evidence(records, position, allow_background=not tail, allow_failed=True)
            calls[step] = fact
            expected_type = 'finish' if fact.call['name'] == 'finish' else 'subagent' if fact.call['name'] == 'invoke_subagent' else 'tool'
        else:
            expected_type = type_mapping.get((record.get('source'), record.get('type')))
            if record.get('status') != 'DONE' or expected_type is None:
                raise ValueError('native event disagrees with full transcript state/source/type')
        if expected_type == 'unknown' and (tail or record.get('tool_calls')
                or any(update['state'] != 'DONE' or any(key in update for key in ('tool_name', 'tool_info', 'subagent_info', 'ordinal')) for update in updates)):
            raise ValueError('native SDK informational event contains operation identity or invalid progression')
        expected_args = {key: value for key, value in fact.call['args'].items() if key not in {'toolAction', 'toolSummary'}} if fact else None
        for update in updates:
            _validate_step_update(update, updates, record, fact, expected_type, expected_args)
    return calls


def _validate_finish_and_tail(
    records: list[dict[str, Any]],
    conversation: str,
    finish_index: Optional[int],
    finish_step: Optional[int],
    calls: dict[int, Any],
    payload: Optional[dict[str, Any]],
    finish_not_before: Optional[datetime],
    children: list[dict[str, Any]],
    notice_dispositions: Optional[dict[int, dict[str, Any]]],
) -> Optional[datetime]:
    if records:
        lifecycle_finish = finish_index if finish_index is not None else len(records)
        _require_native_background_settled(records, conversation, lifecycle_finish)
    if finish_index is None:
        return None
    fact = calls.get(finish_step)
    projected = {key: value for key, value in fact.call['args'].items() if key not in {'toolAction', 'toolSummary'}} if fact and fact.call['name'] == 'finish' else None
    if not _native_projected_equal(payload, projected):
        raise ValueError('native parent terminal report changed from acknowledged finish')
    finish_at = _provider_timestamp(records[finish_index].get('created_at'))
    if finish_not_before is not None and (finish_at < finish_not_before
            or _provider_timestamp(records[fact.planner_index].get('created_at')) < finish_not_before):
        raise ValueError('native original finish or ACK precedes current invocation')
    for index in range(finish_index + 1, len(records)):
        for ordinal in range(len(records[index].get('tool_calls', []))):
            tail_fact = _native_receipt_evidence(records, index + ordinal + 1, allow_failed=True)
            calls[tail_fact.receipt['step_index']] = tail_fact
    _native_tail_safe(
        records,
        finish_index + 1,
        child_ids={c['conversation_id'] for c in children},
        task_ids={f"{conversation}/task-{r['step_index']}" for r in records if r.get('status') == 'RUNNING'},
        facts=tuple(calls.values()),
        notice_dispositions=notice_dispositions,
    )
    return finish_at


def _execution_parent_evidence(
    text: str,
    payload: Optional[dict[str, Any]] = None,
    *,
    historical_cutoff: Optional[datetime] = None,
    notice_dispositions: Optional[dict[int, dict[str, Any]]] = None,
    finish_not_before: Optional[datetime] = None,
) -> _NativeEvidence:
    events = _stream_records(text)
    conversation = events[0]['conversation_id']
    finish_events = [e['step_update'] for e in events if e.get('step_update', {}).get('step_type') == 'finish' and e['step_update'].get('state') == 'DONE']
    finish_step = finish_events[0]['step_index'] if finish_events else None
    children = [c for e in events for c in e.get('step_update', {}).get('subagent_info', {}).get('subagents', []) if 'log_uri' in c]
    paths = [(c.get('role', ''), c['conversation_id'], c['log_uri'], c.get('initial_prompt', '')) for c in children]
    records = _native_parent_records(paths, conversation) or []
    if historical_cutoff is not None:
        records = [record for record in records if _provider_timestamp(record.get('created_at')) < historical_cutoff]
    if finish_step is not None and not records:
        raise ValueError('native finish lacks bound parent transcript')

    positions, finish_index = _index_parent_records(records, finish_step)
    groups, tail_steps = _group_and_validate_stream_events(events, conversation)
    calls = _reconcile_stream_groups(groups, records, positions, tail_steps)
    finish_at = _validate_finish_and_tail(
        records,
        conversation,
        finish_index,
        finish_step,
        calls,
        payload,
        finish_not_before,
        children,
        notice_dispositions,
    )
    return _NativeEvidence(
        conversation,
        records,
        tuple(calls.values()),
        {step: tuple(updates) for step, updates in groups.items()},
        finish_index,
        finish_at,
    )


def _native_parent_evidence(text: str, payload: Optional[dict[str, Any]] = None, *, historical_cutoff: Optional[datetime] = None, notice_dispositions: Optional[dict[int, dict[str, Any]]] = None, finish_not_before: Optional[datetime] = None) -> _NativeEvidence:
    """Current finish registration, or unfinished execution reconciliation."""
    if payload is not None:
        return _current_finish_evidence(text, payload, finish_not_before=finish_not_before)
    return _execution_parent_evidence(text, historical_cutoff=historical_cutoff,
        notice_dispositions=notice_dispositions, finish_not_before=finish_not_before)
