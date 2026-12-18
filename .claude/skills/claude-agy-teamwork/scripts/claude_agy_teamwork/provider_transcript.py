"""Original transcript identities and per-call acknowledgement authority."""
from __future__ import annotations

import json
from dataclasses import (dataclass)
from datetime import (datetime)
from pathlib import Path
from typing import (Any, Optional)
from urllib.parse import unquote, urlparse
from claude_agy_teamwork.security import (SecurityGuard)


def _provider_timestamp(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError("provider transcript has an invalid lifecycle timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError("provider transcript lifecycle timestamp must include a timezone")
    return parsed


def _transcript_record(physical_line: str) -> dict[str, Any]:
    try:
        record = json.loads(physical_line)
    except json.JSONDecodeError as exc:
        raise ValueError("provider transcript boundary record is malformed") from exc
    if not isinstance(record, dict):
        raise ValueError("provider transcript boundary record is invalid")
    return record


def _stream_records(text: str) -> list[dict[str,Any]]:
    records = []
    for line in text.splitlines():
        if not line.strip(): continue
        try: record = json.loads(line)
        except json.JSONDecodeError as exc: raise ValueError("Agy stream contains malformed JSON") from exc
        if not isinstance(record,dict): raise ValueError("Agy stream contains an unknown record")
        records.append(record)
    return records


def _native_boost_activated(init: Any) -> bool:
    """Classify the provider's slash expansion by its semantic name and type."""
    if init is None:
        return False
    if not isinstance(init, dict):
        raise ValueError("native Boost init metadata is invalid")
    commands = init.get("expanded_commands", [])
    if not isinstance(commands, list):
        raise ValueError("native Boost expanded commands are invalid")
    return any(isinstance(command, dict) and command.get("name") == "boost"
               and command.get("type") == "system" for command in commands)


def _read_transcript_records(path: Path) -> list[dict[str, Any]]:
    """Accept one complete stable original file; never bless a captured prefix."""
    before = path.stat()
    text = path.read_text(encoding="utf-8")
    after = path.stat()
    identity = lambda stat: (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    if identity(before) != identity(after):
        raise ValueError("original transcript changed during lifecycle observation")
    return [_transcript_record(line) for line in text.splitlines() if line.strip()]


def _provider_json_arg(value: Any) -> Any:
    if not isinstance(value, str):
        raise ValueError("provider tool argument must be JSON-encoded")
    try:
        decoded = json.loads(value)
        if isinstance(decoded, str):
            try:
                return json.loads(decoded)
            except json.JSONDecodeError:
                return decoded
        return decoded
    except json.JSONDecodeError as exc:
        raise ValueError("provider tool argument must be JSON-encoded") from exc


def _transcript_arg(value: Any) -> Any:
    """Full provider transcripts use native args; older exports encode them."""
    if not isinstance(value, str):
        return value
    try:
        return _provider_json_arg(value)
    except ValueError:
        return value


def _model_tool_ordinal(record: dict[str, Any], name: str) -> Optional[int]:
    calls = record.get("tool_calls")
    if (record.get("source") != "MODEL" or record.get("type") != "PLANNER_RESPONSE"
            or record.get("status") != "DONE" or not isinstance(calls, list)):
        return None
    ordinals = [ordinal for ordinal, call in enumerate(calls)
                if isinstance(call, dict) and call.get("name") == name]
    if len(ordinals) > 1:
        raise ValueError("native planner has ambiguous repeated lifecycle call")
    return ordinals[0] if ordinals else None


def _exact_model_tool(record: dict[str, Any], name: str) -> Optional[dict[str, Any]]:
    ordinal = _model_tool_ordinal(record, name)
    if ordinal is None:
        return None
    args = record["tool_calls"][ordinal].get("args")
    return args if isinstance(args, dict) else {}


def _child_receipt_index(records: list[dict[str, Any]], index: int, name: str) -> int:
    ordinal = _model_tool_ordinal(records[index], name)
    if ordinal is None:
        raise ValueError("native lifecycle call is unavailable")
    _native_ack_call(records, index + ordinal + 1,allow_failed=True,allow_background=True)
    return index + ordinal + 1


def _acknowledged_child_tool(records: list[dict[str, Any]], index: int, name: str) -> Optional[dict[str, Any]]:
    args = _exact_model_tool(records[index], name)
    if args is None:
        return None
    ordinal = _model_tool_ordinal(records[index],name)
    position = index + ordinal + 1
    if position >= len(records) or records[position].get("status") != "DONE":
        return None
    _child_receipt_index(records,index,name)
    return args


def _native_parent_path(children: list[tuple[str, str, str, str]], conversation: str) -> Optional[Path]:
    """Locate this parent; delegation paths are optional directory hints only."""
    if not conversation or Path(conversation).name != conversation or conversation in {'.', '..'}:
        raise ValueError("native parent conversation identity is invalid")
    paths = set()
    for _role, child_id, uri, _prompt in children:
        parsed = urlparse(uri)
        path = Path(unquote(parsed.path))
        if (parsed.scheme != "file" or parsed.netloc not in {"", "localhost"}
                or parsed.params or parsed.query or parsed.fragment or not path.is_absolute()
                or path.name != "transcript.jsonl" or path.parent.name != "logs"
                or path.parent.parent.name != ".system_generated" or path.parent.parent.parent.name != child_id):
            continue  # Malformed delegation hints never authorize child inspection.
        paths.add(path.parents[3] / conversation / ".system_generated/logs/transcript_full.jsonl")
    paths = {path for path in paths if path.exists()}
    if not paths:
        paths = {Path.home() / root / conversation / '.system_generated/logs/transcript_full.jsonl'
                 for root in ('.gemini/antigravity/brain', '.gemini/antigravity-cli/brain')}
        paths = {path for path in paths if path.exists()}
        if not paths:
            return None
    if len(paths) != 1:
        raise ValueError("native parent transcript is ambiguous")
    parent = next(iter(paths))
    if not parent.exists():
        return None
    return parent


def _native_parent_records(children: list[tuple[str, str, str, str]], conversation: str) -> Optional[list[dict[str, Any]]]:
    """Read only the current parent's original export."""
    parent = _native_parent_path(children, conversation)
    if parent is None:
        return None
    try:
        return _read_transcript_records(parent)
    except (OSError, UnicodeError) as exc:
        raise ValueError("native parent transcript is unavailable") from exc


def _native_call_ack(records: list[dict[str, Any]], index: int, ordinal: int, *, allow_failed: bool = False, allow_background: bool = False) -> dict[str, Any]:
    """Native planner batches receive one ordered GENERIC receipt per call."""
    position = index + ordinal + 1
    planner = records[index]
    if (planner.get("source") != "MODEL" or planner.get("type") != "PLANNER_RESPONSE"
            or planner.get("status") != "DONE" or position >= len(records)):
        raise ValueError("native completion tail lacks completed provider acknowledgement")
    ack = records[position]
    calls = planner.get("tool_calls")
    if not isinstance(calls,list) or ordinal >= len(calls) or not isinstance(calls[ordinal],dict):
        raise ValueError("native acknowledgement lacks exact call ordinal")
    allowed = {"DONE"}
    if allow_failed: allowed.add("ERROR")
    if allow_background and calls[ordinal].get("name") in {"run_command","schedule"}: allowed.add("RUNNING")
    if (ack.get("source") != "MODEL" or ack.get("type") != "GENERIC" or ack.get("status") not in allowed
            or _native_structured_failure(planner) or (ack.get("status") != "ERROR" and _native_structured_failure(ack))
            or type(planner.get("step_index")) is not int or type(ack.get("step_index")) is not int
            or ack["step_index"] != planner["step_index"] + ordinal + 1
            or _provider_timestamp(ack.get("created_at")) < _provider_timestamp(planner.get("created_at"))):
        raise ValueError("native completion tail lacks completed provider acknowledgement")
    return ack


def _native_ack_call(records: list[dict[str, Any]], position: int, *, allow_failed: bool = False, allow_background: bool = False) -> dict[str, Any]:
    if type(position) is not int or not 0 <= position < len(records):
        raise ValueError("native acknowledgement is unavailable")
    index = position - 1
    while index >= 0 and records[index].get("type") == "GENERIC":
        index -= 1
    if index < 0:
        raise ValueError("native acknowledgement lacks planner call")
    calls = records[index].get("tool_calls")
    ordinal = position - index - 1
    if not isinstance(calls, list) or ordinal >= len(calls):
        raise ValueError("native acknowledgement lacks exact call ordinal")
    for receipt_ordinal in range(len(calls)):
        _native_call_ack(records, index, receipt_ordinal, allow_failed=allow_failed, allow_background=allow_background)
    call = calls[ordinal]
    if not isinstance(call, dict) or not isinstance(call.get("args"), dict):
        raise ValueError("native acknowledgement has invalid call")
    return call


def _native_tool_receipts(records: list[dict[str, Any]], name: str, *, allow_failed: bool = False) -> dict[int, tuple[int, dict[str, Any]]]:
    receipts = {}
    for index, record in enumerate(records):
        calls = record.get("tool_calls")
        if not isinstance(calls, list):
            continue
        for ordinal, call in enumerate(calls):
            if isinstance(call, dict) and call.get("name") == name:
                position = index + ordinal + 1
                bound = _native_ack_call(records, position, allow_failed=allow_failed,allow_background=True)
                if records[position].get("status") == "ERROR":
                    continue  # Failed observations cannot settle another task.
                receipts[position] = (index, bound["args"])
    return receipts


@dataclass(frozen=True)
class _NativeCallEvidence:
    planner_index: int
    ordinal: int
    call: dict[str, Any]
    receipt_index: int
    receipt: dict[str, Any]


@dataclass(frozen=True)
class _NativeEvidence:
    conversation: str
    records: list[dict[str, Any]]
    calls: tuple[_NativeCallEvidence, ...]
    updates: dict[int, tuple[dict[str, Any], ...]]
    finish_index: Optional[int]
    finish_at: Optional[datetime]


def _native_projected_equal(observed: Any, authoritative: Any) -> bool:
    """A saved stream may use the existing one-way secret projection."""
    if observed == authoritative:
        return True
    if isinstance(authoritative, str) and isinstance(observed, str):
        return observed == SecurityGuard('/').redact_secrets(authoritative)
    if isinstance(authoritative, dict) and isinstance(observed, dict) and observed.keys() == authoritative.keys():
        return all(_native_projected_equal(observed[key], value) for key, value in authoritative.items())
    if isinstance(authoritative, list) and isinstance(observed, list) and len(observed) == len(authoritative):
        return all(_native_projected_equal(left, right) for left, right in zip(observed, authoritative))
    return False


def _native_structured_failure(fields: dict[str, Any]) -> bool:
    return any(fields.get(key) not in (None, '', {}, []) for key in ('error', 'error_info'))


def _native_receipt_body(receipt: dict[str, Any]) -> str:
    content = receipt.get('content')
    lines = content.split('\n', 2) if isinstance(content, str) else []
    if not isinstance(content,str):
        raise ValueError('native receipt content is unavailable')
    if len(lines) != 3 or not lines[0].startswith('Created At: ') or not lines[1].startswith('Completed At: '):
        return content
    if _provider_timestamp(lines[1][len('Completed At: '):]) < _provider_timestamp(lines[0][len('Created At: '):]):
        raise ValueError('native receipt completion precedes creation')
    return lines[2]


def _native_task_status_fields(receipt: dict[str, Any]) -> dict[str, str]:
    if not isinstance(receipt.get('content'),str):
        raise ValueError('native background task status content is unavailable')
    fields={}
    for line in _native_receipt_body(receipt).splitlines():
        if line=='Log output:':break
        name,separator,value=line.partition(': ')
        if separator and name in {'Task','Status'}:
            if name in fields:
                raise ValueError('native task status has ambiguous fields')
            fields[name]=value
    return fields


def _native_receipt_evidence(records: list[dict[str, Any]], position: int, *, allow_background: bool = False, allow_failed: bool = False) -> _NativeCallEvidence:
    if type(position) is not int or not 0 <= position < len(records):
        raise ValueError('native receipt is unavailable')
    index = position - 1
    while index >= 0 and records[index].get('type') == 'GENERIC':
        index -= 1
    if index < 0:
        raise ValueError('native receipt lacks its planner')
    ordinal = position - index - 1
    calls = records[index].get('tool_calls')
    if not isinstance(calls, list) or ordinal >= len(calls):
        raise ValueError('native receipt lacks exact call ordinal')
    call = _native_ack_call(records, position, allow_failed=allow_failed, allow_background=allow_background)
    return _NativeCallEvidence(index, ordinal, call, position, records[position])


def _native_management_or_display(fact: _NativeCallEvidence, update: dict[str, Any]) -> None:
    info = update.get('tool_info')
    name = fact.call['name']
    if isinstance(info, dict):
        task_id = info.get('task_id')
        status = info.get('status')
        expected_task = fact.call['args'].get('TaskId') if name == 'manage_task' else None
        if fact.receipt.get('status') == 'RUNNING':
            lines = fact.receipt.get('content', '').split('\n')
            lead = 'Tool is running as a background task with task id: '
            expected_task = lines[1][len(lead):] if len(lines) > 1 and lines[1].startswith(lead) else None
        expected_status = fact.receipt.get('status')
        if name == 'manage_task' and fact.call['args'].get('Action') == 'status':
            expected_status = _native_task_status_fields(fact.receipt).get('Status')
        if ((task_id is not None and (expected_task is None or task_id != expected_task))
                or (status is not None and status != expected_status)):
            raise ValueError('native task metadata contradicts authoritative receipt')
    # Display output does not supply lifecycle authority.


def _native_failed_tool_event(fact: _NativeCallEvidence, update: dict[str, Any]) -> None:
    info = update.get('tool_info')
    error = info.get('error') if isinstance(info, dict) else None
    full_error = fact.receipt.get('error')
    if (update.get('state') != 'ERROR' or fact.receipt.get('status') != 'ERROR'
            or fact.call['name'] in {'finish', 'invoke_subagent'}
            or not isinstance(full_error, str) or not full_error or fact.receipt.get('error_info') not in (None, '', {}, [])
            or (error is not None and (not isinstance(error, dict) or error.get('type') != 'TOOL_ERROR'))
            or info.get('status') not in (None, 'ERROR') or info.get('task_id') is not None):
        raise ValueError('native failed tool event conflicts with acknowledged failure receipt')


def _native_delegation_receipt_pairs(call: dict[str,Any], receipt: dict[str,Any]) -> list[tuple[tuple[str,str,str,str],dict[str,Any]]]:
    declarations = _transcript_arg(call["args"].get("Subagents"))
    if not isinstance(declarations,list) or not declarations:
        raise ValueError("native Boost delegation invocation lacks acknowledged declarations")
    content = receipt.get("content")
    if not isinstance(content,str):
        raise ValueError("native Boost delegation acknowledgement lacks provider child records")
    position = content.find("{")
    remaining = content[position:].strip() if position >= 0 else ""
    decoder = json.JSONDecoder()
    pairs = []
    for declaration in declarations:
        try:
            child,length = decoder.raw_decode(remaining)
        except ValueError as exc:
            raise ValueError("native Boost delegation acknowledgement has invalid child JSON") from exc
        remaining = remaining[length:].strip()
        if (not isinstance(declaration,dict) or not isinstance(child,dict)
                or not all(isinstance(child.get(key),str) and child[key].strip() for key in ("conversationId","logAbsoluteUri"))):
            raise ValueError("native Boost delegation identity is invalid")
        pairs.append(((declaration.get("Role",""),child["conversationId"],child["logAbsoluteUri"],declaration.get("Prompt","")),declaration))
    try:
        decoder.raw_decode(remaining)
    except ValueError:
        pass  # Remaining provider framing prose has no lifecycle authority.
    else:
        raise ValueError("native Boost delegation acknowledgement has ambiguous extra records")
    return pairs
