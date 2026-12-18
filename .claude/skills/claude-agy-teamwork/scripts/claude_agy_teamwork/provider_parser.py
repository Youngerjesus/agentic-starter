"""Provider stream parsing and completion validation."""
from __future__ import annotations

import json
from typing import (Any, Optional)
from claude_agy_teamwork.round_state import (FinishResult)

from claude_agy_teamwork.provider_authority import (
    _current_transcript_finish,
    _execution_parent_evidence,
    _native_parent_evidence,
)
from claude_agy_teamwork.provider_controls import (
    AGY_FINISH_SCHEMA,
    _FINISH_VALIDATOR,
    _recoverable_agy_error,
)
from claude_agy_teamwork.provider_transcript import (
    _stream_records,
    _native_boost_activated,
    _native_parent_records,
    _provider_timestamp,
)


def _extract_subagent_invocations(
    update: dict[str, Any],
    valid_step_index: bool,
    native_boost: bool,
    local_db_configured: bool,
    subagent_invocations: list[tuple[str, str, str, str]],
) -> None:
    subagent_info = update.get("subagent_info")
    subagents = subagent_info.get("subagents") if isinstance(subagent_info, dict) else None
    if not valid_step_index or not isinstance(subagents, list) or not subagents:
        raise ValueError("DONE invoke_subagent event is missing structured child data")
    for child in subagents:
        if not isinstance(child, dict):
            raise ValueError("DONE invoke_subagent child data is invalid")
        role, child_id, log_uri, initial_prompt = (
            child.get("role"),
            child.get("conversation_id"),
            child.get("log_uri"),
            child.get("initial_prompt"),
        )
        if not all(isinstance(item, str) and item for item in (child_id, log_uri)):
            raise ValueError("DONE invoke_subagent child role or identity is invalid")
        if local_db_configured and not native_boost and role == "Implementation Worker" and child.get("type_name") != "self":
            raise ValueError("local DB workers require native self type for MCP inheritance")
        subagent_invocations.append((role, child_id, log_uri, initial_prompt))


def _process_stream_step_update(
    update: Any,
    conversation: str,
    nested_conversation: Optional[str],
    native_boost: bool,
    require_teamwork: bool,
    local_db_configured: bool,
    active_step_indexes: set[int],
    pending_native_delegations: set[int],
    subagent_invocations: list[tuple[str, str, str, str]],
) -> bool:
    finish_completed = False
    if isinstance(update, dict):
        step_index = update.get("step_index")
        state = update.get("state")
        valid_step_index = (
            isinstance(step_index, int) and not isinstance(step_index, bool)
        )
        if state == "ACTIVE":
            if not valid_step_index:
                raise ValueError("Agy stream has an invalid active step index")
            active_step_indexes.add(step_index)
        elif state in {"DONE", "ERROR"} and valid_step_index:
            active_step_indexes.discard(step_index)
        if native_boost and (update.get("step_type") == "subagent" or update.get("tool_name") == "invoke_subagent"):
            if not valid_step_index:
                raise ValueError("native Boost delegation has invalid step identity")
            pending_native_delegations.add(step_index)
        if (
            (require_teamwork or native_boost)
            and update.get("step_type") == "subagent"
            and update.get("tool_name") == "invoke_subagent"
            and state == "DONE"
        ):
            _extract_subagent_invocations(
                update, valid_step_index, native_boost, local_db_configured, subagent_invocations
            )
            pending_native_delegations.discard(step_index)
        if update.get("step_type") == "finish" and update.get("state") == "DONE":
            if nested_conversation != conversation:
                raise ValueError("Agy stream conversation binding changed")
            if active_step_indexes and not native_boost:
                raise ValueError("Agy stream has unresolved active steps at finish")
            finish_completed = True
    return finish_completed


def _scan_agy_stream_lines(
    text: str,
    *,
    require_teamwork: bool = False,
    local_db_configured: bool = False,
    native_boost: bool = False,
) -> tuple[str, dict[str, Any], bool, bool, set[int], set[int], list[tuple[str, str, str, str]]]:
    conversation: Optional[str] = None
    terminal: Optional[dict[str, Any]] = None
    seen_result = False
    finish_completed = False
    legacy_post_finish_updates = False
    active_step_indexes: set[int] = set()
    pending_native_delegations: set[int] = set()
    subagent_invocations: list[tuple[str, str, str, str]] = []

    for physical_line in text.splitlines():
        if not physical_line.strip():
            raise ValueError("Agy stream contains a blank record")
        try:
            event = json.loads(physical_line)
        except json.JSONDecodeError as exc:
            raise ValueError("Agy stream contains malformed JSON") from exc
        if native_boost and isinstance(event, dict) and event.get("event") not in {"init", "step_update", "step_summary", "result"}:
            continue
        if not isinstance(event, dict) or event.get("event") not in {
            "init", "step_update", "step_summary", "result"
        }:
            raise ValueError("Agy stream contains an unknown record")
        event_kind = event["event"]
        event_conversation = event.get("conversation_id")
        if seen_result and not native_boost:
            raise ValueError("Agy stream contains records after its result")
        if finish_completed and event_kind == "step_update" and not native_boost:
            legacy_post_finish_updates = True
        if event_kind == "init":
            if conversation is not None or not isinstance(event_conversation, str) or not event_conversation:
                raise ValueError("Agy stream has an invalid init")
            if native_boost:
                init = event.get("init")
                if not _native_boost_activated(init):
                    raise ValueError("native Boost slash expansion is not provider-attested")
            conversation = event_conversation
            continue
        if conversation is None:
            raise ValueError("Agy stream conversation binding changed")
        if native_boost and event_kind in {"step_update", "step_summary"}:
            update = event.get("step_update")
            is_finish = isinstance(update, dict) and update.get("step_type") == "finish" and update.get("state") == "DONE"
            if not is_finish:
                continue  # History/display lifecycle identity is not this finish's identity.
        if "conversation_id" in event and (
            not isinstance(event_conversation, str)
            or not event_conversation
            or event_conversation != conversation
        ):
            raise ValueError("Agy stream conversation binding changed")

        nested = event.get(event_kind)
        nested_conversation = (
            nested.get("conversation_id") if isinstance(nested, dict) else None
        )
        if isinstance(nested, dict) and "conversation_id" in nested and (
            not isinstance(nested_conversation, str)
            or not nested_conversation
            or nested_conversation != conversation
        ):
            raise ValueError("Agy stream conversation binding changed")

        if native_boost and event_kind == "step_update":
            update = event.get("step_update")
            if isinstance(update, dict) and update.get("step_type") == "finish" and update.get("state") == "DONE":
                if nested_conversation != conversation:
                    raise ValueError("Agy current finish conversation binding changed")
                finish_completed = True
            continue
        if event_kind == "step_update":
            step_finish = _process_stream_step_update(
                event.get("step_update"),
                conversation,
                nested_conversation,
                native_boost,
                require_teamwork,
                local_db_configured,
                active_step_indexes,
                pending_native_delegations,
                subagent_invocations,
            )
            if step_finish:
                finish_completed = True
        elif event_kind == "result":
            if nested_conversation != conversation:
                raise ValueError("Agy stream conversation binding changed")
            seen_result = True
            if not native_boost or terminal is None or isinstance(event.get("result", {}).get("structured_output"), dict):
                terminal = event

    if conversation is None or terminal is None:
        raise ValueError("Agy stream is missing init or result")
    return (
        conversation,
        terminal,
        finish_completed,
        legacy_post_finish_updates,
        active_step_indexes,
        pending_native_delegations,
        subagent_invocations,
    )


def _extract_and_validate_payload(
    terminal: dict[str, Any],
    finish_completed: bool,
    text: str,
    conversation: str,
    invocation_started_at: Optional[str],
    active_step_indexes: set[int],
    warnings: Optional[list[str]],
) -> tuple[dict[str, Any], str, bool, Optional[str]]:
    result = terminal.get("result")
    payload = result.get("structured_output") if isinstance(result, dict) else None
    validator = _FINISH_VALIDATOR
    errors = list(validator.iter_errors(payload))
    status = result.get("status") if isinstance(result, dict) else None
    transcript_finish_used = False

    if not errors and not finish_completed:
        step = _current_transcript_finish(text, payload, invocation_started_at)
        events = _stream_records(text)
        events.insert(-1, {
            'event': 'step_update',
            'step_update': {
                'conversation_id': conversation,
                'step_index': step,
                'step_type': 'finish',
                'state': 'DONE',
            },
        })
        text = '\n'.join(map(json.dumps, events))
        active_step_indexes.discard(step)
        finish_completed = True
        transcript_finish_used = True
        if warnings is not None:
            warnings.append("stream finish/DONE missing; current original finish and ACK verified")

    finish_error = None
    if isinstance(result, dict) and any(result.get(key) not in (None, False, "", {}, []) for key in ("error_info", "semantic_failure", "failure")):
        raise ValueError("Agy terminal has a semantic failure or contradictory result")
    if status == "ERROR" and isinstance(result, dict):
        finish_error = _recoverable_agy_error(result.get("error"))
        if finish_error is None and isinstance(result.get("error"), str) and result["error"].strip():
            finish_error = result["error"]
    terminal_accepted = bool(
        isinstance(result, dict)
        and finish_completed
        and (status == "SUCCESS" or (status == "ERROR" and finish_error))
    )
    if not terminal_accepted or errors or not isinstance(payload, dict):
        raise ValueError("Agy finish payload is missing or invalid")
    return payload, text, transcript_finish_used, finish_error


def _verify_stream_settlement(
    text: str,
    payload: dict[str, Any],
    native_boost: bool,
    pending_native_delegations: set[int],
    active_step_indexes: set[int],
    historical_cutoff: Optional[str],
    parent_notice_dispositions: Optional[dict[int, dict[str, Any]]],
    invocation_started_at: Optional[str],
    production_epoch_started_at: Optional[str],
    legacy_post_finish_updates: bool,
    transcript_finish_used: bool,
    subagent_invocations: list[tuple[str, str, str, str]],
    conversation: str,
    warnings: Optional[list[str]],
) -> None:
    if native_boost:
        cutoff = _provider_timestamp(historical_cutoff) if historical_cutoff is not None else None
        evidence = _native_parent_evidence(
            text,
            payload,
            historical_cutoff=cutoff,
            notice_dispositions=parent_notice_dispositions,
            finish_not_before=max(
                (_provider_timestamp(value) for value in (invocation_started_at, production_epoch_started_at) if value is not None),
                default=None,
            ),
        )
    else:
        finish_not_before = max(
            (_provider_timestamp(value) for value in (invocation_started_at, production_epoch_started_at) if value is not None),
            default=None,
        )
        if legacy_post_finish_updates and any(
            not isinstance(event.get("step_update"), dict)
            or type(event["step_update"].get("step_index")) is not int
            for event in _stream_records(text) if event.get("event") == "step_update"
        ):
            raise ValueError("legacy completion tail has invalid step identity")
        if legacy_post_finish_updates or transcript_finish_used or (finish_not_before is not None and _native_parent_records(subagent_invocations, conversation)):
            _execution_parent_evidence(text, payload, notice_dispositions=parent_notice_dispositions, finish_not_before=finish_not_before)


def _parse_agy_stream(
    text: str,
    *,
    require_teamwork: bool = False,
    local_db_configured: bool = False,
    candidate_digest: Optional[str] = None,
    native_boost: bool = False,
    production_epoch_started_at: Optional[str] = None,
    historical_cutoff: Optional[str] = None,
    invocation_started_at: Optional[str] = None,
    parent_notice_dispositions: Optional[dict[int, dict[str, Any]]] = None,
    warnings: Optional[list[str]] = None,
) -> tuple[FinishResult, str, Optional[str]]:
    text = "\n".join(line for line in text.splitlines() if line.strip())
    (
        conversation,
        terminal,
        finish_completed,
        legacy_post_finish_updates,
        active_step_indexes,
        pending_native_delegations,
        subagent_invocations,
    ) = _scan_agy_stream_lines(
        text,
        require_teamwork=require_teamwork,
        local_db_configured=local_db_configured,
        native_boost=native_boost,
    )
    payload, text, transcript_finish_used, finish_error = _extract_and_validate_payload(
        terminal,
        finish_completed,
        text,
        conversation,
        invocation_started_at,
        active_step_indexes,
        warnings,
    )
    _verify_stream_settlement(
        text,
        payload,
        native_boost,
        pending_native_delegations,
        active_step_indexes,
        historical_cutoff,
        parent_notice_dispositions,
        invocation_started_at,
        production_epoch_started_at,
        legacy_post_finish_updates,
        transcript_finish_used,
        subagent_invocations,
        conversation,
        warnings,
    )
    if warnings is not None and finish_error is not None:
        warnings.append("post-finish terminal error retained: " + finish_error)
    finish = FinishResult(
        work_summary=payload["work_summary"],
        tests_run=tuple(payload["tests_run"]),
        repair_evidence=tuple(payload["repair_evidence"]),
        internal_review_completed=payload["internal_review_completed"],
        unresolved_blockers=tuple(payload["unresolved_blockers"]),
        extra_fields={key: value for key, value in payload.items() if key not in AGY_FINISH_SCHEMA["required"]},
    )
    finish.validate()
    return finish, conversation, finish_error


def parse_agy_stream(
    text: str,
    *,
    require_teamwork: bool = False,
    local_db_configured: bool = False,
    candidate_digest: Optional[str] = None,
    native_boost: bool = False,
    production_epoch_started_at: Optional[str] = None,
    invocation_started_at: Optional[str] = None,
    parent_notice_dispositions: Optional[dict[int, dict[str, Any]]] = None,
) -> tuple[FinishResult, str]:
    finish, conversation, _finish_error = _parse_agy_stream(
        text,
        require_teamwork=require_teamwork,
        local_db_configured=local_db_configured,
        candidate_digest=candidate_digest, native_boost=native_boost,
        production_epoch_started_at=production_epoch_started_at, invocation_started_at=invocation_started_at,
        parent_notice_dispositions=parent_notice_dispositions,
    )
    return finish, conversation


def extract_root_native_finish(text: str, *, invocation_started_at: Optional[str] = None,
                               parent_notice_dispositions: Optional[dict[int, dict[str, Any]]] = None) -> tuple[FinishResult, str]:
    """Recover current finish only after the same payload/ACK/settlement checks."""
    finish, conversation, _error = _parse_agy_stream(text, native_boost=True,
        invocation_started_at=invocation_started_at, parent_notice_dispositions=parent_notice_dispositions)
    return finish, conversation
