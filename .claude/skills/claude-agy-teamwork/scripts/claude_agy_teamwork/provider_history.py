"""Interrupted and resumed native conversation reconciliation."""
from __future__ import annotations

import json
from dataclasses import (asdict)
from datetime import (datetime)
from pathlib import Path
from typing import (Any, Optional, Sequence)

from claude_agy_teamwork.provider_authority import (
    _native_parent_evidence,
)
from claude_agy_teamwork.provider_settlement import (
    _require_parent_messages_safe,
)
from claude_agy_teamwork.provider_transcript import (
    _stream_records,
    _native_boost_activated,
    _NativeEvidence,
    _native_parent_path,
    _acknowledged_child_tool,
    _provider_timestamp,
    _transcript_arg,
    _transcript_record,
)


def combine_native_boost_streams(prior_streams: Sequence[str], current: str, *, withdrawn_finish_steps: Optional[dict[int, int]] = None, production_epoch_started_at: Optional[str] = None) -> str:
    """Continue one attested native conversation without launching another Boost."""
    from claude_agy_teamwork.provider_parser import _parse_agy_stream
    if not prior_streams:
        return current
    first_result = next((r.get('result', {}) for r in reversed(_stream_records(prior_streams[0])) if r.get('event') == 'result'), {})
    if (not first_result or
        (first_result.get('status') == 'ERROR' and first_result.get('error') == 'interrupted')):
        # Reuse the strict restart projection before withdrawal or recovery.
        # Old active steps/children cannot become current completion evidence.
        streams = [*prior_streams, current]
        _original, parent = _interrupted_native_records(streams[0], _stream_records(streams[0])[0]['conversation_id'])
        transcript = [_transcript_record(line) for line in parent.read_text().splitlines() if line.strip()]
        stopped_at = (_partial_stop_before_current(streams[0], streams[1], conversation=_original[0]['conversation_id'])
                      if _original[-1].get('event') != 'result' else _restart_stop_marker(transcript)[1])
        recovered = combine_interrupted_native_boost_stream(streams[0], streams[1], stopped_at=stopped_at, production_epoch_started_at=_provider_timestamp(production_epoch_started_at) if production_epoch_started_at is not None else None)
        if 1 not in (withdrawn_finish_steps or {}):
            _parse_agy_stream(recovered, native_boost=True)
        if 0 in (withdrawn_finish_steps or {}):
            raise ValueError("interrupted activation has no finish to withdraw")
        shifted = {number - 1: step for number, step in (withdrawn_finish_steps or {}).items()}
        streams = [recovered, *streams[2:]]
        return combine_native_boost_streams(streams[:-1], streams[-1], withdrawn_finish_steps=shifted, production_epoch_started_at=production_epoch_started_at)
    combined = []
    conversation = None
    for number, stream in enumerate([*prior_streams, current]):
        records = _stream_records(stream)
        terminals = [record for record in records if record.get("event") == "result"]
        if not records or records[0].get("event") != "init" or not terminals:
            raise ValueError("native Boost continuation has incomplete invocation evidence")
        terminal = terminals[-1]
        identity = records[0].get("conversation_id")
        if conversation is None:
            conversation = identity
            combined.append(records[0])
        if (not isinstance(identity, str) or not identity or identity != conversation
            or terminal.get("result", {}).get("conversation_id") != conversation):
            raise ValueError("native Boost continuation conversation binding changed")
        withdrawn = (withdrawn_finish_steps or {}).get(number)
        finish_steps = [r["step_update"]["step_index"] for r in records if r.get("step_update", {}).get("step_type") == "finish" and r["step_update"].get("state") == "DONE"]
        if withdrawn is not None:
            if type(withdrawn) is not int or finish_steps != [withdrawn]:
                raise ValueError("native withdrawn finish does not bind exact prior epoch")
            # Projection only: immutable provider history is retained on disk.
            records = [r for r in records if r.get("step_update", {}).get("step_type") != "finish"]
        elif number < len(prior_streams) and finish_steps:
            raise ValueError("native Boost cannot continue an already finished invocation")
        combined.extend(record for record in records[1:] if record.get("event") != "result")
    combined.append(terminal)
    return "\n".join(json.dumps(record) for record in combined)


from claude_agy_teamwork.provider_controls import RESTART_STOP_NOTICE


def _interrupted_native_records(text: str, conversation: str) -> tuple[list[dict[str, Any]], Path]:
    try:
        records = _stream_records(text)
    except json.JSONDecodeError as exc:
        raise ValueError("interrupted native stream is malformed") from exc
    if not records or any(not isinstance(record, dict) for record in records):
        raise ValueError("interrupted native stream is malformed")
    first, last = records[0], records[-1]
    if (first.get("event") != "init" or first.get("conversation_id") != conversation
        or not _native_boost_activated(first.get("init"))
        or (last.get("event") == "result" and
            (not isinstance(last.get("result"), dict) or last["result"].get("conversation_id") != conversation
             or last["result"].get("status") != "ERROR" or last["result"].get("error") != "interrupted"))
        or any(record.get("step_update", {}).get("step_type") == "finish" for record in records[1:])):
        raise ValueError("interrupted native Boost activation, terminal, or finish is invalid")
    partial = last.get('event') != 'result'
    for record in records[1:] if partial else records[1:-1]:
        kind = record.get('event')
        nested = record.get(kind) if isinstance(kind, str) else None
        if (kind not in {'step_update', 'step_summary'} or not isinstance(nested, dict)
            or record.get('conversation_id', conversation) != conversation
            or nested.get('conversation_id', conversation) != conversation):
            raise ValueError('interrupted native stream has ambiguous acquisition binding')
    children = []
    for record in records[1:] if partial else records[1:-1]:
        update = record.get("step_update", {})
        if update.get("tool_name") == "invoke_subagent" and update.get("state") == "DONE":
            children.extend(update.get("subagent_info", {}).get("subagents", []))
    hints = [(child.get("role", ""), child.get("conversation_id", ""),
              child.get("log_uri", ""), child.get("initial_prompt", ""))
             for child in children if isinstance(child, dict)]
    parent_path = _native_parent_path(hints, conversation)
    if parent_path is None:
        raise ValueError("interrupted native Boost parent transcript is unavailable")
    return records, parent_path


def _restart_stop_marker(transcript: list[dict[str, Any]]) -> tuple[int, datetime]:
    marker = None
    marker_time = None
    for offset, record in enumerate(transcript):
        if record.get("source") != "SYSTEM" or record.get("type") != "SYSTEM_MESSAGE":
            continue
        content = record.get("content")
        if not isinstance(content, str):
            continue
        prefix = ("The following is a <SYSTEM_MESSAGE> not actually sent by the user. "
                  "It is provided by the system as important information to pay attention to.\n\n<SYSTEM_MESSAGE>\n")
        suffix = "\n</SYSTEM_MESSAGE>"
        if not content.startswith(prefix) or not content.endswith(suffix):
            continue
        body = content[len(prefix):-len(suffix)]
        header, separator, message = body.partition(" content=")
        fields = dict(item.split("=", 1) for item in header.removeprefix("[Message] ").split(" ") if "=" in item)
        if (separator and set(fields) == {"timestamp", "sender", "priority"}
            and fields["sender"] == "system" and message == RESTART_STOP_NOTICE):
            marker = offset
            marker_time = _provider_timestamp(fields["timestamp"])
    if marker is None:
        raise ValueError("interrupted native Boost lacks provider restart-stop notice")
    assert marker_time is not None
    return marker, marker_time


def _require_partial_parent_stop(text: str, conversation: str, *, historical_cutoff=None) -> datetime:
    """Closed partial admission uses parent acknowledgements and management facts only."""
    from claude_agy_teamwork.provider_transcript import (
        _native_tool_receipts, _native_receipt_body, _native_delegation_receipt_pairs)
    evidence = _native_parent_evidence(text, historical_cutoff=historical_cutoff)
    records = evidence.records
    if not records or evidence.conversation != conversation:
        raise ValueError('partial native continuation lacks exact original parent records')
    if any(call.get('name') == 'finish' for record in records for call in record.get('tool_calls', [])):
        raise ValueError('historical parent finish requires recovery or withdrawal')
    require_native_boost_messages_safe(text)
    known = set()
    for fact in evidence.calls:
        if fact.call['name'] == 'invoke_subagent':
            known.update(pair[0][1] for pair in _native_delegation_receipt_pairs(fact.call, fact.receipt))
    # Also include acknowledged parent declarations absent from compact stdout.
    delegation_receipts = _native_tool_receipts(records, 'invoke_subagent')
    for index, (_planner, args) in delegation_receipts.items():
        known.update(pair[0][1] for pair in _native_delegation_receipt_pairs(
            {'args': args}, records[index]))
    message_receipts = _native_tool_receipts(records, 'send_message')
    for _planner, args in message_receipts.values():
        recipient = _transcript_arg(args.get('Recipient'))
        if not isinstance(recipient, str) or not recipient:
            raise ValueError('partial native continuation has unknown message recipient delegation')
        # An acknowledged message can reactivate a producer that was not created
        # in this stream. Its exact target must appear in the post-send status.
        known.add(recipient)
    statuses = None
    observed_status = False
    last_launch = max((planner for planner, _args in [
        *delegation_receipts.values(), *message_receipts.values()]), default=-1)
    for index, (planner, args) in _native_tool_receipts(records, 'manage_subagents').items():
        if _transcript_arg(args.get('Action')) != 'list' or planner <= last_launch: continue
        observed_status = True
        body = _native_receipt_body(records[index])
        lead, separator, data = body.partition('\n')
        statuses = None
        if separator and lead.startswith('You have ') and lead.endswith(' active subagent(s):'):
            count = lead[len('You have '):-len(' active subagent(s):')]
            try: rows = json.loads(data)
            except ValueError: continue
            if (not count.isdecimal() or not isinstance(rows, list) or int(count) != len(rows)
                or any(not isinstance(row, dict) or not isinstance(row.get('conversationId'), str)
                       or not row['conversationId'] for row in rows)):
                continue
            if len({row['conversationId'] for row in rows}) != len(rows): continue
            statuses = {row['conversationId']:row.get('state') for row in rows}
    if (((known or observed_status) and (statuses is None or set(statuses) != known))
        or (statuses is not None and any(state != 'idle' for state in statuses.values()))):
        raise ValueError('partial native continuation has running or unknown provider delegation')
    return max(_provider_timestamp(record.get('created_at')) for record in records)


def _partial_stop_before_current(original: str, current: str, *, conversation: str) -> datetime:
    """Revalidate the settled prefix before the genuine current invocation's first receipt."""
    _events, parent = _interrupted_native_records(original, conversation)
    transcript = [_transcript_record(line) for line in parent.read_text().splitlines() if line.strip()]
    steps = {event['step_update']['step_index'] for event in _stream_records(current)
             if event.get('event') == 'step_update'}
    bound = [record for record in transcript if record.get('step_index') in steps]
    if not bound: raise ValueError('completed partial recovery lacks current receipt boundary')
    first = min(_provider_timestamp(record.get('created_at')) for record in bound)
    return _require_partial_parent_stop(original, conversation, historical_cutoff=first)


def require_interrupted_native_boost_stop(text: str, conversation: str) -> datetime:
    """Verify provider restart stop and terminal parent work before continuation."""
    _records, parent_path = _interrupted_native_records(text, conversation)
    if _records[-1].get('event') != 'result':
        return _require_partial_parent_stop(text, conversation)
    try:
        with parent_path.open(encoding="utf-8") as stream:
            transcript = [_transcript_record(line) for line in stream if line.strip()]
    except (OSError, UnicodeError) as exc:
        raise ValueError("interrupted native Boost parent transcript is unavailable") from exc
    marker, marker_time = _restart_stop_marker(transcript)
    no_background = False
    for offset in range(marker + 1, len(transcript)):
        record = transcript[offset]
        if record.get("status") != "DONE":
            raise ValueError("interrupted native Boost has unsettled post-restart parent records")
        calls = record.get("tool_calls")
        if isinstance(calls, list):
            for call in calls:
                if not isinstance(call, dict):
                    raise ValueError("interrupted native Boost has ambiguous post-restart tool call")
                name, args = call.get("name"), call.get("args")
                if name in {"invoke_subagent", "send_message", "define_subagent",
                            "write_to_file", "replace_file_content", "multi_replace_file_content",
                            "notebook_edit", "delete_knowledge"} or (
                    name in {"manage_subagents", "manage_task"} and
                    (not isinstance(args, dict) or _transcript_arg(args.get("Action")) != "list")
                ):
                    raise ValueError("interrupted native Boost has a new post-restart invocation")
        task_args = _acknowledged_child_tool(transcript, offset, "manage_task")
        if task_args is not None and _transcript_arg(task_args.get("Action")) == "list":
            from claude_agy_teamwork.provider_transcript import _native_receipt_body, _child_receipt_index
            receipt = transcript[_child_receipt_index(transcript, offset, "manage_task")]
            no_background = _native_receipt_body(receipt) == "No background tasks are currently running."
    if not no_background:
        raise ValueError("interrupted native Boost lacks parent background stop observation")
    return marker_time


def require_completed_interrupted_native_boost(
    interrupted: str, current: str, conversation: str, recorded_finish: dict[str, Any],
    *, withdrawn_at: Optional[str] = None, completed_round: bool = False,
) -> None:
    """Recheck stored current parent finish before consuming a pending history ref."""
    from claude_agy_teamwork.provider_parser import _parse_agy_stream
    _original, parent_path = _interrupted_native_records(interrupted, conversation)
    try:
        with parent_path.open(encoding="utf-8") as stream:
            transcript = [_transcript_record(line) for line in stream if line.strip()]
    except (OSError, UnicodeError) as exc:
        raise ValueError("completed interrupted recovery parent transcript is unavailable") from exc
    stopped_at = (_partial_stop_before_current(interrupted, current, conversation=conversation)
                  if _original[-1].get('event') != 'result' else _restart_stop_marker(transcript)[1])
    cutoff = withdrawn_at
    if cutoff is None and completed_round:
        # A later authorized round may append to these same provider transcripts.
        # Recheck the old invocation through its last actually streamed receipt.
        from datetime import timedelta
        events = _stream_records(current)
        steps = {event['step_update']['step_index'] for event in events
                 if event.get('event') == 'step_update'}
        bound = [record for record in transcript if record.get('step_index') in steps]
        if not bound or {record['step_index'] for record in bound} != steps:
            raise ValueError("completed recovery lacks its historical receipt boundary")
        cutoff = (max(_provider_timestamp(record.get('created_at')) for record in bound)
                  + timedelta(microseconds=1)).isoformat()
    combined = combine_interrupted_native_boost_stream(interrupted, current, stopped_at=stopped_at, historical_cutoff=_provider_timestamp(cutoff) if cutoff is not None else None)
    finish, observed_conversation, finish_error = _parse_agy_stream(combined, native_boost=True, historical_cutoff=cutoff)
    if (observed_conversation != conversation or finish_error is not None
        or json.loads(json.dumps(asdict(finish))) != {**recorded_finish, "extra_fields":recorded_finish.get("extra_fields", {})}):
        raise ValueError("completed interrupted recovery current finish binding changed")


def combine_interrupted_native_boost_stream(
    interrupted: str, current: str, *, stopped_at: Optional[datetime] = None,
    production_epoch_started_at: Optional[datetime] = None,
    historical_cutoff: Optional[datetime] = None,
) -> str:
    """Keep original Boost attestation, count only current plain work toward finish."""
    original, _path = _interrupted_native_records(
        interrupted, _stream_records(interrupted)[0]["conversation_id"])
    if stopped_at is None:
        stopped_at = require_interrupted_native_boost_stop(interrupted, original[0]["conversation_id"])
    try:
        fresh = _stream_records(current)
    except json.JSONDecodeError as exc:
        raise ValueError("native plain continuation stream is malformed") from exc
    conversation = original[0]["conversation_id"]
    if (not fresh or fresh[0].get("event") != "init" or fresh[0].get("conversation_id") != conversation
        or fresh[-1].get("event") != "result" or fresh[-1].get("result", {}).get("conversation_id") != conversation
        or _native_boost_activated(fresh[0].get("init"))):
        raise ValueError("native plain continuation changed conversation or reactivated Boost")
    return "\n".join(json.dumps(record) for record in [original[0], *fresh[1:]])


def require_native_boost_messages_safe(text: str) -> None:
    records = _stream_records(text)
    conversation = records[0].get("conversation_id")
    indexes = set()
    children = []
    for record in records:
        update = record.get("step_update", {})
        if update.get("step_type") == "system_message":
            indexes.add(update.get("step_index"))
        if update.get("tool_name") == "invoke_subagent" and update.get("state") == "DONE":
            for child in update.get("subagent_info", {}).get("subagents", []):
                children.append((child.get("role",""), child["conversation_id"], child["log_uri"], child.get("initial_prompt","")))
    _require_parent_messages_safe(indexes, children, conversation)


def require_native_boost_settled(text: str, *, production_epoch_started_at: Optional[datetime] = None, _evidence: Optional[_NativeEvidence] = None, historical_cutoff: Optional[datetime] = None, notice_dispositions: Optional[dict[int, dict[str, Any]]] = None) -> None:
    """Reconcile only parent stream/original receipts and parent-owned tasks."""
    records = _stream_records(text)
    # Completed reports are registered through their own finish ACK. Process
    # settlement is independently enforced by execution-unit closure before
    # freeze/takeover; informational history is not a completion gate. The
    # parser retains a report-bearing result across later diagnostics; use
    # that same completed/unfinished boundary here.
    results = [r.get('result') for r in records if r.get('event') == 'result' and isinstance(r.get('result'), dict)]
    if any(isinstance(result.get('structured_output'), dict) for result in results):
        from claude_agy_teamwork.provider_parser import _parse_agy_stream
        _parse_agy_stream(text, native_boost=True,
            production_epoch_started_at=production_epoch_started_at.isoformat() if production_epoch_started_at is not None else None)
        return
    if not records or not all(isinstance(record, dict) for record in records):
        raise ValueError("native Boost settlement stream is malformed")
    first, last = records[0], records[-1]
    conversation = first.get("conversation_id")
    init = first.get("init")
    if (first.get("event") != "init" or not isinstance(conversation, str) or not conversation
        or not _native_boost_activated(init)):
        raise ValueError("native Boost slash expansion is not provider-attested")
    if last.get("event") != "result" or not isinstance(last.get("result"), dict) or last["result"].get("conversation_id") != conversation:
        raise ValueError("native Boost settlement lacks bound terminal result")
    for record in records[1:-1]:
        kind = record.get('event')
        nested = record.get(kind)
        if (kind not in {'step_update','step_summary'} or not isinstance(nested, dict)
                or record.get('conversation_id', conversation) != conversation
                or nested.get('conversation_id', conversation) != conversation):
            raise ValueError('native Boost settlement has ambiguous records')
    if _evidence is None:
        has_finish = any(record.get('step_update', {}).get('step_type') == 'finish' and record['step_update'].get('state') == 'DONE' for record in records)
        _evidence = _native_parent_evidence(text, last['result'].get('structured_output') if has_finish else None, historical_cutoff=historical_cutoff, notice_dispositions=notice_dispositions, finish_not_before=production_epoch_started_at)
    children = [(child.get('role', ''), child.get('conversation_id', ''),
                 child.get('log_uri', ''), child.get('initial_prompt', ''))
                for event in records
                for child in event.get('step_update', {}).get('subagent_info', {}).get('subagents', [])
                if isinstance(child, dict)]
    system_indexes = {index for index, updates in _evidence.updates.items()
                      if updates[-1].get('step_type') == 'system_message'}
    # A current acknowledged parent message can follow a provider restart
    # notice. No recipient transcript or result is consulted.
    restart_notice_before = next((index for index, updates in _evidence.updates.items()
                                  if updates[-1].get('tool_name') == 'send_message'
                                  and updates[-1].get('state') == 'DONE'), None)
    _require_parent_messages_safe(system_indexes, children, conversation, _evidence.records,
                                  restart_notice_before=restart_notice_before,
                                  notice_dispositions=notice_dispositions)
