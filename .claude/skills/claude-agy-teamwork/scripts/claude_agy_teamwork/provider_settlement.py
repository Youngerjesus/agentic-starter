"""Post-finish tool policy and background lifecycle settlement."""
from __future__ import annotations

import json
from urllib.parse import urlparse
from typing import (Any, Optional)

from claude_agy_teamwork.provider_controls import (
    STOP_HOOK_REASON,
)
from claude_agy_teamwork.provider_controls import RESTART_STOP_NOTICE
from claude_agy_teamwork.provider_transcript import (_NativeCallEvidence, _native_ack_call, _native_call_ack, _native_parent_records, _native_receipt_body, _native_task_status_fields, _native_receipt_evidence, _native_structured_failure, _native_tool_receipts, _provider_timestamp, _transcript_arg)


def _native_child_cleanup(records: list[dict[str, Any]], index: int, ordinal: int = 0) -> Optional[list[str]]:
    calls = records[index].get("tool_calls")
    if not isinstance(calls, list) or ordinal >= len(calls) or not isinstance(calls[ordinal], dict):
        return None
    call = calls[ordinal]
    args = call.get("args")
    if call.get("name") != "manage_subagents" or not isinstance(args, dict) or _transcript_arg(args.get("Action")) != "kill":
        return None
    try:
        ack = _native_call_ack(records, index, ordinal)
    except ValueError:
        return None
    ids = _transcript_arg(args.get("ConversationIds"))
    if not isinstance(ids, list) or not ids or any(not isinstance(cid, str) or not cid for cid in ids) or len(set(ids)) != len(ids):
        return None
    output = ack.get("content")
    lines = output.rstrip("\n").split("\n") if isinstance(output, str) else []
    if len(lines) >= 2 and lines[0].startswith("Created At: ") and lines[1].startswith("Completed At: "):
        lines = lines[2:]
    if (len(lines) != 2 or lines[0] != f"Successfully killed {len(ids)} subagent(s) and their descendants."
            or not lines[1].startswith("Killed roles: ") or not lines[1][len("Killed roles: "):].strip()):
        return None
    return ids


def _native_tail_safe(records: list[dict[str, Any]], start: int, *, child_ids: set[str], task_ids: set[str], facts: Optional[tuple[_NativeCallEvidence, ...]] = None, notice_dispositions: Optional[dict[int, dict[str, Any]]] = None) -> None:
    required = {"view_file": {"AbsolutePath"}, "list_dir": {"DirectoryPath"},
                "grep_search": {"SearchPath", "Query"}, "find_by_name": {"SearchDirectory", "Pattern"}}
    normalized = {(fact.planner_index, fact.ordinal):fact for fact in facts or ()}
    # A finish receipt can sit inside a planner batch. Later ordinals in that
    # same planner are post-finish work even though its record precedes start.
    first = start
    if 0 < start <= len(records) and records[start - 1].get("type") == "GENERIC":
        first = start - 2
        while first >= 0 and records[first].get("type") == "GENERIC":
            first -= 1
        first = max(first, 0)
    for index in range(first, len(records)):
        if index < start and records[index].get("type") != "PLANNER_RESPONSE":
            continue
        record = records[index]
        if record.get("status") not in {"DONE", "ERROR"} or (_native_structured_failure(record) and record.get("status") != "ERROR"):
            raise ValueError("native completion tail contains unsettled provider record")
        calls = record.get("tool_calls")
        if not calls:
            if record.get('source') == 'SYSTEM' and record.get('type') == 'SYSTEM_MESSAGE':
                _require_native_system_message_safe(record, child_ids=child_ids, disposition=(notice_dispositions or {}).get(record.get("step_index")))
            elif record.get('source') == 'SYSTEM_SDK' and record.get('type') == 'SYSTEM_MESSAGE':
                # Provider control/reminders are informational. They cannot
                # supply result/status authority or authorize new production.
                pass
            elif record.get('source') == 'MODEL' and record.get('type') == 'GENERIC':
                _native_ack_call(records, index, allow_failed=True)
            elif record.get('source') != 'MODEL' or record.get('type') != 'PLANNER_RESPONSE':
                raise ValueError('native completion tail contains unaccounted provider record')
            continue
        if not isinstance(calls, list):
            raise ValueError("native completion tail lacks completed provider acknowledgement")
        for ordinal, call in enumerate(calls):
            if index + ordinal + 1 < start:
                continue
            fact = normalized.get((index, ordinal)) or _native_receipt_evidence(records, index+ordinal+1, allow_failed=True)
            call = fact.call
            args = call.get("args") if isinstance(call, dict) else None
            name = call.get("name") if isinstance(call, dict) else None
            if not isinstance(args, dict):
                raise ValueError("native completion tail has invalid tool arguments")
            if name in required:
                continue  # A completed query, including missing-argument failure, is observational.
            elif name in {"manage_task", "manage_subagents"}:
                action = _transcript_arg(args.get("Action"))
                if fact.receipt.get("status") == "ERROR" and action != "list":
                    raise ValueError("failed cleanup or lifecycle observation cannot establish settlement")
                if action == "list":
                    continue
                if name == "manage_task":
                    identity = _transcript_arg(args.get("TaskId"))
                    if isinstance(identity, str) and identity in task_ids and action in {"status", "kill"}:
                        continue
                elif action == "kill":
                    # Reuse exact cleanup parsing against this call's receipt,
                    # including when it is one member of a native batch.
                    cleaned = _native_child_cleanup(records, index, ordinal)
                    if cleaned is not None and set(cleaned) <= child_ids:
                        continue
            raise ValueError("native completion tail changes report or performs unapproved work; withdraw finish first")


def _native_message_fields(header: str, separator: str) -> dict[str, str]:
    if not separator or not header.startswith("[Message] "):
        raise ValueError("native system message envelope is unsupported")
    parts = header[len("[Message] "):].split(" ")
    fields: dict[str, str] = {}
    for part in parts:
        key, equals, value = part.partition("=")
        if not equals or not value or key in fields:
            raise ValueError("native system message envelope is unsupported")
        fields[key] = value
    if not {"timestamp", "sender", "priority"} <= fields.keys():
        raise ValueError("native system message envelope is unsupported")
    _provider_timestamp(fields["timestamp"])
    return fields


def _native_notice_body(content: Any) -> str:
    """Discard presentation prose while preserving the native message fields."""
    if not isinstance(content,str):
        raise ValueError("native system message is unavailable for interruption inspection")
    opening = "<SYSTEM_MESSAGE>\n"
    closing = "\n</SYSTEM_MESSAGE>"
    if opening not in content or closing not in content:
        raise ValueError("native system message envelope is unsupported")
    before, _separator, body = content.partition(opening)
    body, _separator, after = body.partition(closing)
    if opening in body or closing in after or opening in after:
        raise ValueError("native system message envelope is ambiguous")
    return body


def _native_notice_parts(record: dict[str,Any]) -> tuple[dict[str,str],str]:
    body = _native_notice_body(record.get("content"))
    header,separator,message = body.partition(" content=")
    return _native_message_fields(header,separator), message


def _native_background_notice(record: dict[str, Any]) -> Optional[tuple[dict[str, str], str]]:
    if record.get("source") != "SYSTEM" or record.get("type") != "SYSTEM_MESSAGE":
        return None
    try:
        return _native_notice_parts(record)
    except ValueError:
        return None


def _native_command_finished(message: str, task_id: str, launch: dict[str, Any]) -> bool:
    lead = f'Task id "{task_id}" finished with result:\n\nThe command exited with code '
    if not message.startswith(lead):
        return False
    code, separator, body = message[len(lead):].partition('.\n')
    if not separator or not code.isascii() or not code.removeprefix('-').isdigit():
        return False
    output, separator, log = body.rpartition('\nLog: ')
    parsed = urlparse(log.rstrip('\n'))
    if (not separator or '\n' in log.rstrip('\n') or parsed.scheme != 'file'
            or parsed.netloc not in {'', 'localhost'} or not parsed.path.startswith('/')
            or parsed.query or parsed.fragment or parsed.params):
        return False
    launch_content = launch.get('content', '')
    launch_logs = [line[len('Task logs are available at: '):] for line in launch_content.split('\n')
                   if line.startswith('Task logs are available at: ')]
    if launch_logs and launch_logs != [log.rstrip('\n')]:
        return False
    return output.startswith('Output:\n') or (output.startswith('Stdout:\n') and '\nStderr:\n' in output)


def _native_background_identity(record: dict[str, Any]) -> Optional[str]:
    """Read the native task identity field, independent of wrapper prose."""
    content=record.get('content')
    if not isinstance(content,str):return None
    lead='Tool is running as a background task with task id: '
    fields=[line[len(lead):] for line in content.splitlines() if line.startswith(lead)]
    if len(fields)>1:
        raise ValueError('native background receipt has ambiguous task identity')
    return fields[0] if fields else None


def _require_native_background_settled(records: list[dict[str, Any]], conversation: str,
                                      terminal_index: int) -> None:
    """Reconcile immutable launch receipts with ordered provider terminal facts.

    DONE task status and command exit (including nonzero exit) establish only
    settlement. They never establish execution success or semantic acceptance.
    """
    tasks: dict[str, tuple[int, str, dict[str, Any]]] = {}
    unresolved: set[str] = set()
    for index, record in enumerate(records):
        if record.get("status") == "ERROR":
            # A completed failed historical tool is terminal, not successful.
            # The same strict native ordinal binding applies; failure cannot
            # supply status evidence or authorize a completion followup.
            call = _native_ack_call(records, index, allow_failed=True)
            if not isinstance(call.get("name"), str) or not call["name"].strip() or record.get("tool_calls"):
                raise ValueError("native failed tool has malformed lifecycle binding")
            _native_receipt_body(record)
            # A failed launch can still expose a concrete acquired background
            # identity. Retain it until an independent same-task stop follows.
            if not _native_background_identity(record):
                continue
        elif _native_structured_failure(record):
            raise ValueError('native lifecycle contains structured provider error')
        if record.get("status") == "DONE":
            continue
        if (record.get("status") not in {"RUNNING","ERROR"} or record.get("source") != "MODEL"
                or record.get("type") != "GENERIC" or index == 0):
            raise ValueError("native parent has unsettled lifecycle records")
        fact = _native_receipt_evidence(records,index,allow_background=True,allow_failed=True)
        launch = records[fact.planner_index]
        name = fact.call.get("name")
        args = fact.call.get("args") if name in {"run_command","schedule"} else None
        content = record.get("content")
        lines = content.split("\n") if isinstance(content, str) else []
        task_id = f"{conversation}/task-{record['step_index']}"
        if (args is None or _native_background_identity(record) != task_id
                or _provider_timestamp(record.get("created_at")) < _provider_timestamp(launch.get("created_at"))):
            raise ValueError("native Boost background receipt lacks bound launch identity")
        launch_input = _transcript_arg(args.get("Prompt" if name == "schedule" else "CommandLine"))
        if not isinstance(launch_input, str) or not launch_input.strip():
            raise ValueError("native Boost background task lacks launch input")
        tasks[task_id] = (index, name, args)
        unresolved.add(task_id)

    status_calls = _native_tool_receipts(records, "manage_task", allow_failed=True)
    for index, record in enumerate(records):
        observed: Optional[tuple[str, bool]] = None
        call_index, args = status_calls.get(index, (index, None))
        if args is not None and _transcript_arg(args.get("Action")) == "list":
            if _native_receipt_body(record) == "No background tasks are currently running.":
                unresolved.difference_update({task_id for task_id in unresolved
                                              if tasks[task_id][0] < call_index})
            continue
        if args is not None and _transcript_arg(args.get("Action")) in {"status", "kill"}:
            task_id = _transcript_arg(args.get("TaskId"))
            ack = record
            content = ack.get("content")
            lines = content.split("\n") if isinstance(content, str) else []
            # Provider task fields bind identity/state; surrounding prose and
            # command log output cannot supply or replace those fields.
            if _transcript_arg(args.get("Action")) == "kill":
                if _native_receipt_body(record) == f'Task "{task_id}" cancelled.':
                    observed = (task_id, True)
            else:
                fields=_native_task_status_fields(record)
                if fields.get('Task')==task_id and fields.get('Status') in {'DONE','RUNNING'}:
                    observed=(task_id,fields['Status']=='DONE')
            evidence_index = index
        else:
            evidence_index = index
            notice = _native_background_notice(record)
            if notice is not None:
                fields, message = notice
                task_id = fields["sender"]
                if task_id in tasks:
                    launch_index, name, launch_args = tasks[task_id]
                    if name == "schedule":
                        settled = message == _transcript_arg(launch_args.get("Prompt"))
                    else:
                        settled = _native_command_finished(message, task_id, records[launch_index])
                    if settled:
                        if _provider_timestamp(fields["timestamp"]) < _provider_timestamp(records[launch_index].get("created_at")):
                            raise ValueError("native Boost background notice precedes launch")
                        observed = (task_id, True)
        if observed is None or observed[0] not in tasks:
            continue
        task_id, settled = observed
        launch_index = tasks[task_id][0]
        launch_at = _provider_timestamp(records[launch_index].get("created_at"))
        call_at = _provider_timestamp(records[call_index].get("created_at"))
        if (call_index <= launch_index or call_at < launch_at
                or _provider_timestamp(records[evidence_index].get("created_at")) < call_at):
            raise ValueError("native Boost background settlement precedes launch")
        if settled:
            unresolved.discard(task_id)
        else:
            unresolved.add(task_id)
    if unresolved:
        raise ValueError("native parent has unsettled background tasks")


def _require_native_system_message_safe(record: dict[str, Any], *, child_ids: frozenset[str] | set[str] = frozenset(), allow_restart_notice: bool = False, disposition: Optional[dict[str, Any]] = None) -> None:
    content = record.get("content")
    body = _native_notice_body(content)
    if body == "Stop hook blocked termination: " + STOP_HOOK_REASON:
        # This is our native stop hook's continue decision, not child result
        # delivery or terminal evidence. Later lifecycle checks still gate finish.
        return
    header, separator, message = body.partition(" content=")
    fields = _native_message_fields(header, separator)
    if fields["sender"] == "system":
        if allow_restart_notice and message == RESTART_STOP_NOTICE:
            return
        lead = "Subagent "
        child_id, idle_separator, response = message.removeprefix(lead).partition(
            " has gone idle. This was the subagent's most recent response: ")
        if (message.startswith(lead) and idle_separator and child_id in child_ids
            and response and fields["priority"] == "MESSAGE_PRIORITY_HIGH"):
            # Only a notice naming a provider-observed child is routine. Its
            # prose is diagnostic only and never authorizes child transcript reads.
            return
        if (message != RESTART_STOP_NOTICE and record.get('status') == 'DONE'
                and not record.get('tool_calls') and not _native_structured_failure(record)
                and isinstance(disposition, dict)
                and disposition.get('original_content') == content
                and disposition.get('disposition') == 'informational'
                and isinstance(disposition.get('rationale'), str) and disposition['rationale'].strip()):
            # A TO's direct raw-record/lifecycle judgment authorizes only this
            # diagnostic notice. Actual work and restart checks remain separate.
            return
        raise ValueError("native Boost system notice requires operational recovery; idle does not prove completion")


def _require_parent_messages_safe(indexes: set[int], children: list[tuple[str, str, str, str]], conversation: str, records: Optional[list[dict[str, Any]]] = None, *, restart_notice_before: Optional[int] = None, notice_dispositions: Optional[dict[int, dict[str, Any]]] = None) -> None:
    if not indexes:
        return
    if records is None:
        records = _native_parent_records(children, conversation)
    if records is None:
        raise ValueError("native system messages lack bound parent transcript")
    by_index = {record.get("step_index"): record for record in records}
    for index in indexes:
        record = by_index.get(index)
        if (not isinstance(record, dict) or record.get("source") not in {"SYSTEM", "SYSTEM_SDK"}
                or record.get("type") != "SYSTEM_MESSAGE" or record.get("status") != "DONE"
                or record.get('tool_calls') or _native_structured_failure(record)):
            raise ValueError("native system message is not bound to the current parent record")
        if record['source'] == 'SYSTEM':
            _require_native_system_message_safe(record, child_ids={child[1] for child in children},
                                                allow_restart_notice=(restart_notice_before is not None
                                                                      and index < restart_notice_before),
                                                disposition=(notice_dispositions or {}).get(index))
