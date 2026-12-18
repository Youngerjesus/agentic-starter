from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("semantic_process_observer")

from tests.review_fixtures import codex_pass
from codex_agy_teamwork.provider_runtime import (
    AGY_FINISH_SCHEMA,
    CODEX_AUDIT_SCHEMA,
    build_agy_argv,
    build_codex_audit_prompt,
    parse_agy_stream,
    run_agy_process,
    run_finding_arbiter,
    run_read_only_audit,
)


def test_agy_argv_uses_accept_edits_for_work_and_plan_for_finalize_only():
    work = build_agy_argv("/bin/agy", "do work", timeout_seconds=60)
    final = build_agy_argv(
        "/bin/agy",
        "submit finish",
        timeout_seconds=60,
        conversation_id="conversation-1",
        finalize_only=True,
    )

    assert "--mode=accept-edits" in work
    assert "--sandbox" in work
    assert "--new-project" in work
    assert not any(arg.startswith("--conversation=") for arg in work)
    assert "--mode=plan" in final
    assert "--sandbox" in final
    assert "--new-project" not in final
    assert "--conversation=conversation-1" in final
    assert json.loads(next(arg.split("=", 1)[1] for arg in work if arg.startswith("--json-schema="))) == AGY_FINISH_SCHEMA
    assert json.loads(next(arg.split("=", 1)[1] for arg in final if arg.startswith("--json-schema="))) == AGY_FINISH_SCHEMA

    with pytest.raises(ValueError, match="conversation id"):
        build_agy_argv(
            "/bin/agy", "inspect and summarize", timeout_seconds=60,
            finalize_only=True,
        )


def test_native_sandbox_optout_omits_only_sandbox_flag_across_provider_modes():
    for kwargs in ({}, {'conversation_id': 'same'},
                   {'conversation_id': 'same', 'finalize_only': True},
                   {'conversation_id': 'same', 'boost_continuation': True}):
        selected = build_agy_argv('/bin/agy', 'work', timeout_seconds=30,
                                  native_sandbox=False, **kwargs)
        assert '--sandbox' not in selected
        assert '--dangerously-skip-permissions' not in selected
        assert ('--mode=plan' if kwargs.get('finalize_only') else '--mode=accept-edits') in selected
    assert '--sandbox' in build_agy_argv('/bin/agy', 'work', timeout_seconds=30)


def _teamwork_finish(
    *,
    worker_ids=("worker-1",),
    reviewer_ids=("reviewer-1",),
    final_reviewer_id="reviewer-1",
    verdict="PASS",
):
    return {
        "work_summary": "Implemented and independently reviewed the requested behavior.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
        "teamwork": {
            "implementation_worker_ids": list(worker_ids),
            "independent_reviewer_ids": list(reviewer_ids),
            "final_reviewer_id": final_reviewer_id,
            "final_reviewer_verdict": verdict,
        },
    }


def _child_transcript(
    tmp_path,
    child_id,
    role,
    *,
    started_at,
    finished_at,
    verdict=None,
    terminal=True,
    quiescence_check=False,
    intervening_tool=None,
    reverse_terminal_physical_order=False,
    extra_verdict_fields=None,
    start_source="USER_EXPLICIT",
    start_type="USER_INPUT",
    start_content=None,
    truncated_fields=None,
    message_payload=None,
    recipient="conversation-1",
    pass_call_at=None,
    pass_ack_at=None,
    start_record="default",
):
    transcript = tmp_path / child_id / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    if start_record == "default":
        start_record = (start_source, start_type, "DONE")
    records = [] if start_record is None else [{
        "step_index": 0,
        "source": start_record[0],
        "type": start_record[1],
        "status": start_record[2],
        "created_at": started_at,
        "content": (f"Act as the assigned {role}." if start_content is None else start_content),
        "truncated_fields": [] if truncated_fields is None else truncated_fields,
    }]
    if role == "Review Orchestrator" and verdict is not None:
        verdict_payload = {
            "role": "Review Orchestrator",
            "verdict": verdict,
            "unresolved_blockers": [] if verdict == "PASS" else ["repair required"],
        }
        verdict_payload.update(extra_verdict_fields or {})
        message = json.dumps(
            verdict_payload if message_payload is None else message_payload,
            separators=(",", ":"),
        )
        records.extend((
            {
                "step_index": 1,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": pass_call_at or pass_ack_at or finished_at,
                "tool_calls": [{
                    "name": "send_message",
                    "args": {
                        "Message": json.dumps(message),
                        "Recipient": json.dumps(recipient),
                    },
                }],
            },
            {
                "step_index": 2,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": pass_ack_at or finished_at,
            },
        ))
        if quiescence_check or intervening_tool is not None:
            records.extend((
                {
                    "step_index": 3,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "status": "DONE",
                    "created_at": finished_at,
                    "tool_calls": [{
                        "name": intervening_tool or "manage_task",
                        "args": {"Action": json.dumps("list")},
                    }],
                },
                {
                    "step_index": 4,
                    "source": "MODEL",
                    "type": "GENERIC",
                    "status": "DONE",
                    "created_at": finished_at,
                },
            ))
    if terminal:
        next_step_index = max((record["step_index"] for record in records), default=0) + 1
        records.extend((
            {
                "step_index": next_step_index,
                "source": "MODEL",
                "type": "PLANNER_RESPONSE",
                "status": "DONE",
                "created_at": finished_at,
                "tool_calls": [{"name": "finish", "args": {}}],
            },
            {
                "step_index": next_step_index + 1,
                "source": "MODEL",
                "type": "GENERIC",
                "status": "DONE",
                "created_at": finished_at,
            },
        ))
        if reverse_terminal_physical_order:
            records[-2], records[-1] = records[-1], records[-2]
    transcript.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n",
        encoding="utf-8",
    )
    return transcript.as_uri()


def _subagent_event(step_index, role, child_id, log_uri):
    return {
        "event": "step_update",
        "step_update": {
            "conversation_id": "conversation-1",
            "step_index": step_index,
            "step_type": "subagent",
            "state": "DONE",
            "tool_name": "invoke_subagent",
            "subagent_info": {
                "subagents": [
                    {
                        "type_name": "self",
                        "role": role,
                        "initial_prompt": f"Act as the assigned {role}.",
                        "conversation_id": child_id,
                        "log_uri": log_uri,
                    }
                ]
            },
        },
    }


def _current_parent_finish_script(parent_path):
    """Controlled CLI emits its original finish timestamps during this invocation."""
    return ("from pathlib import Path\nfrom datetime import datetime,timezone\nimport json\n"
        + f"parent=Path({str(parent_path)!r})\n"
        + "raw=[json.loads(line) for line in parent.read_text().splitlines()]\n"
        + "indices=[i for i,r in enumerate(raw) if any(c.get('name')=='finish' for c in r.get('tool_calls',[]))]\n"
        + "if indices:\n"
        + "    index=indices[-1];stamp=datetime.now(timezone.utc).isoformat()\n"
        + "    for receipt in raw[index:]:receipt['created_at']=stamp\n"
        + "    parent.write_text('\\n'.join(map(json.dumps,raw)))\n")


def _teamwork_events_script(worker_log_uri, reviewer_log_uri):
    from urllib.parse import unquote,urlparse
    parent=Path(unquote(urlparse(worker_log_uri).path)).parents[3] / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    return (
        "from pathlib import Path\nfrom datetime import datetime,timezone\n"
        + f"parent=Path({str(parent)!r})\n"
        + "raw=[json.loads(line) for line in parent.read_text().splitlines()]\n"
        + "stamp=datetime.now(timezone.utc).isoformat()\n"
        + "for index,record in enumerate(raw):\n"
        + "    if any(call.get('name')=='finish' for call in record.get('tool_calls',[])):\n"
        + "        record['created_at']=stamp\n        raw[index+1]['created_at']=stamp\n"
        + "parent.write_text('\\n'.join(map(json.dumps,raw)))\n"
        +
        f"print(json.dumps({_subagent_event(10, 'Implementation Worker', 'worker-1', worker_log_uri)!r}), flush=True)\n"
        f"print(json.dumps({_subagent_event(20, 'Review Orchestrator', 'reviewer-1', reviewer_log_uri)!r}), flush=True)\n"
    )


def _record_native_parent_finish(log_uri, finish, *, step=99, stamp=None, conversation="conversation-1"):
    from datetime import datetime, timedelta
    from urllib.parse import urlparse, unquote
    child_path = Path(unquote(urlparse(log_uri).path))
    child_records = [json.loads(line) for line in child_path.read_text().splitlines()]
    if stamp is None:
        stamp = (max(datetime.fromisoformat(record['created_at'].replace('Z', '+00:00')) for record in child_records) + timedelta(seconds=1)).isoformat()
    parent = child_path.parents[3] / conversation / '.system_generated/logs/transcript_full.jsonl'
    parent.parent.mkdir(parents=True, exist_ok=True)
    parent.write_text('\n'.join(json.dumps(record) for record in [
        dict(step_index=step-1, source='MODEL', type='PLANNER_RESPONSE', status='DONE', created_at=stamp, tool_calls=[dict(name='finish', args=finish)]),
        dict(step_index=step, source='MODEL', type='GENERIC', status='DONE', created_at=stamp)]))


def _work_stream(finish, *events):
    # Stream output alone is not authoritative native finish evidence.
    from urllib.parse import urlparse, unquote
    children = [child for event in events for child in event.get('step_update', {}).get('subagent_info', {}).get('subagents', [])]
    if children and Path(unquote(urlparse(children[0]['log_uri']).path)).is_file():
        from datetime import datetime, timedelta
        stamps = [datetime.fromisoformat(record['created_at'].replace('Z', '+00:00')) for child in children for record in [json.loads(line) for line in Path(unquote(urlparse(child['log_uri']).path)).read_text().splitlines()]]
        _record_native_parent_finish(children[0]['log_uri'], finish, stamp=(max(stamps) + timedelta(seconds=1)).isoformat())
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        *events,
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_index": 99,
                "step_type": "finish",
                "state": "DONE",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "SUCCESS",
                "structured_output": finish,
            },
        },
    ]
    return "\n".join(json.dumps(item) for item in records)


def _work_error_stream(finish, error, *events, finish_done=True, include_output=True):
    records = [json.loads(line) for line in _work_stream(finish, *events).splitlines()]
    if not finish_done:
        records.pop(-2)
    records[-1]["result"]["status"] = "ERROR"
    records[-1]["result"]["error"] = error
    if not include_output:
        del records[-1]["result"]["structured_output"]
    return "\n".join(json.dumps(item) for item in records)


def _valid_child_logs(tmp_path, *, verdict="PASS"):
    worker = _child_transcript(
        tmp_path,
        "worker-1",
        "Implementation Worker",
        started_at="2026-09-22T01:00:00Z",
        finished_at="2026-09-22T01:01:00Z",
    )
    reviewer = _child_transcript(
        tmp_path,
        "reviewer-1",
        "Review Orchestrator",
        started_at="2026-09-22T01:02:00Z",
        finished_at="2026-09-22T01:03:00Z",
        verdict=verdict,
    )
    return worker, reviewer


def _stream_with_reviewer_post_pass_records(tmp_path, post_pass_records):
    worker, reviewer = _valid_child_logs(tmp_path)
    transcript = Path(reviewer.removeprefix("file://"))
    records = [json.loads(line) for line in transcript.read_text(encoding="utf-8").splitlines()]
    finish_call, finish_ack = records[-2:]
    records[-2:] = [
        {"step_index": index, "source": "MODEL", "type": record_type,
         "status": status, "created_at": finish_call["created_at"],
         **({"tool_calls": calls} if calls is not None else {})}
        for index, (record_type, status, calls) in enumerate(post_pass_records, 3)
    ] + [
        {**finish_call, "step_index": len(post_pass_records) + 3},
        {**finish_ack, "step_index": len(post_pass_records) + 4},
    ]
    transcript.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    return _work_stream(
        _teamwork_finish(),
        _subagent_event(10, "Implementation Worker", "worker-1", worker),
        _subagent_event(20, "Review Orchestrator", "reviewer-1", reviewer),
    )


def _list_call(tool, action="list"):
    return {"name": tool, "args": {"Action": json.dumps(action)}}


def _stream_with_reviewer_terminal_records(tmp_path, terminal_records):
    worker, reviewer = _valid_child_logs(tmp_path)
    transcript = Path(reviewer.removeprefix("file://"))
    records = [json.loads(line) for line in transcript.read_text(encoding="utf-8").splitlines()]
    finished_at = records[-1]["created_at"]
    for index, (source, record_type, status, calls) in enumerate(terminal_records, len(records)):
        records.append({
            "step_index": index, "source": source, "type": record_type,
            "status": status, "created_at": finished_at,
            **({"tool_calls": calls} if calls is not None else {}),
        })
    transcript.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    return _work_stream(
        _teamwork_finish(),
        _subagent_event(10, "Implementation Worker", "worker-1", worker),
        _subagent_event(20, "Review Orchestrator", "reviewer-1", reviewer),
    )


_REPEATED_FINISH = [
    ("MODEL", "PLANNER_RESPONSE", "DONE", [{"name": "finish", "args": {}}]),
    ("MODEL", "GENERIC", "DONE", None),
]


def test_parse_agy_stream_preserves_extra_report_fields_without_authority():
    finish = {
        "work_summary": "Implemented and internally reviewed the requested behavior.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    stream = "\n".join(
        (
            json.dumps({"event": "init", "conversation_id": "conversation-1"}),
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "conversation_id": "conversation-1",
                        "step_type": "finish",
                        "state": "DONE",
                    },
                }
            ),
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": "conversation-1",
                        "status": "SUCCESS",
                        "structured_output": finish,
                    },
                }
            ),
        )
    )
    parsed, conversation = parse_agy_stream(stream)
    assert parsed.work_summary == finish["work_summary"]
    assert conversation == "conversation-1"

    finish["candidate_digest"] = "a" * 64
    invalid = stream.rsplit("\n", 1)[0] + "\n" + json.dumps(
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "SUCCESS",
                "structured_output": finish,
            },
        }
    )
    parsed, _ = parse_agy_stream(invalid)
    assert parsed.extra_fields["candidate_digest"] == "a" * 64


def test_parse_agy_stream_optional_child_display_details_do_not_block_finish(monkeypatch):
    from codex_agy_teamwork import provider_authority, provider_parser

    payload = {
        "work_summary": "synthetic reproduction",
        "tests_run": [],
        "repair_evidence": [],
        "internal_review_completed": False,
        "unresolved_blockers": [],
    }
    parent = [
        dict(
            step_index=97,
            source="MODEL",
            type="PLANNER_RESPONSE",
            status="DONE",
            created_at="2026-01-01T00:00:01Z",
            content="Synthetic evidence record",
        ),
        dict(
            step_index=98,
            source="MODEL",
            type="PLANNER_RESPONSE",
            status="DONE",
            created_at="2026-01-01T00:00:02Z",
            tool_calls=[dict(name="finish", args=payload)],
        ),
        dict(
            step_index=99,
            source="MODEL",
            type="GENERIC",
            status="DONE",
            created_at="2026-01-01T00:00:03Z",
        ),
    ]
    monkeypatch.setattr(provider_authority, "_native_parent_records", lambda *_: parent)
    monkeypatch.setattr(
        provider_parser,
        "_native_parent_evidence",
        provider_authority._native_parent_evidence,
    )

    def build_stream(children):
        events = [
            {
                "event": "init",
                "conversation_id": "conversation-1",
                "init": {"expanded_commands": [{"name": "boost", "type": "system"}]},
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conversation-1",
                    "step_index": 97,
                    "step_type": "agent_response",
                    "state": "DONE",
                    "subagent_info": {"subagents": children},
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "conversation-1",
                    "step_index": 99,
                    "step_type": "finish",
                    "state": "DONE",
                },
            },
            {
                "event": "result",
                "result": {
                    "conversation_id": "conversation-1",
                    "status": "SUCCESS",
                    "structured_output": payload,
                },
            },
        ]
        return "\n".join(map(json.dumps, events))

    finish, conv, _ = provider_parser._parse_agy_stream(
        build_stream([]),
        native_boost=True,
        invocation_started_at="2026-01-01T00:00:00Z",
    )
    assert conv == "conversation-1"

    for children in ([None], ["log_uri"]):
        preserved, conversation, _ = provider_parser._parse_agy_stream(
            build_stream(children), native_boost=True,
            invocation_started_at="2026-01-01T00:00:00Z",
        )
        assert preserved == finish and conversation == conv


def test_parse_agy_stream_rejects_success_without_current_completed_finish():
    finish = {
        "work_summary": "Stale output from an earlier invocation.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["earlier tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    stream = "\n".join(
        (
            json.dumps({"event": "init", "conversation_id": "conversation-1"}),
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": "conversation-1",
                        "status": "SUCCESS",
                        "structured_output": finish,
                    },
                }
            ),
        )
    )

    with pytest.raises(ValueError, match="finish payload"):
        parse_agy_stream(stream)


@pytest.mark.parametrize("finish_conversation", (None, "conversation-2"))
def test_parse_agy_stream_requires_nested_finish_conversation_binding(
    finish_conversation,
):
    finish = {
        "work_summary": "Unbound finish output.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": finish_conversation,
                "step_type": "finish",
                "state": "DONE",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "SUCCESS",
                "structured_output": finish,
            },
        },
    ]

    with pytest.raises(ValueError, match="conversation binding"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


@pytest.mark.parametrize("result_conversation", (None, "conversation-2"))
def test_parse_agy_stream_requires_nested_result_conversation_binding(
    result_conversation,
):
    finish = {
        "work_summary": "Result binding must match init.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "finish",
                "state": "DONE",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": result_conversation,
                "status": "SUCCESS",
                "structured_output": finish,
            },
        },
    ]

    with pytest.raises(ValueError, match="conversation binding"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


@pytest.mark.parametrize("event_kind", ("step_update", "result"))
def test_parse_agy_stream_rejects_top_level_nested_conversation_disagreement(
    event_kind,
):
    finish = {
        "work_summary": "Conflicting envelope binding.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    finish_event = {
        "event": "step_update",
        "step_update": {
            "conversation_id": "conversation-1",
            "step_type": "finish",
            "state": "DONE",
        },
    }
    result_event = {
        "event": "result",
        "result": {
            "conversation_id": "conversation-1",
            "status": "SUCCESS",
            "structured_output": finish,
        },
    }
    selected = finish_event if event_kind == "step_update" else result_event
    selected["conversation_id"] = "conversation-2"
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        finish_event,
        result_event,
    ]

    with pytest.raises(ValueError, match="conversation binding"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


def test_parse_agy_stream_rejects_result_before_finish():
    finish = {
        "work_summary": "Out-of-order finish.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "SUCCESS",
                "structured_output": finish,
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "finish",
                "state": "DONE",
            },
        },
    ]

    with pytest.raises(ValueError, match="records after its result"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


def test_parse_agy_stream_rejects_duplicate_result():
    finish = {
        "work_summary": "Duplicate terminal.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    result = {
        "event": "result",
        "result": {
            "conversation_id": "conversation-1",
            "status": "SUCCESS",
            "structured_output": finish,
        },
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "finish",
                "state": "DONE",
            },
        },
        result,
        result,
    ]

    with pytest.raises(ValueError, match="records after its result"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


def test_parse_agy_stream_recovers_completed_finish_from_terminal_transport_error():
    finish = {
        "work_summary": "Work completed before terminal transport failed.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "finish",
                "state": "DONE",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "ERROR",
                "error": "There was a network issue connecting to the server, please try again.",
                "structured_output": finish,
            },
        },
    ]
    parsed, conversation = parse_agy_stream(
        "\n".join(json.dumps(item) for item in records)
    )
    assert parsed.work_summary == finish["work_summary"]
    assert conversation == "conversation-1"

    records.pop(1)
    with pytest.raises(ValueError, match="finish payload"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


@pytest.mark.parametrize("terminal_state", ("DONE", "ERROR"))
def test_parse_agy_stream_recovers_finish_before_broken_pipe_result_error(
    terminal_state,
):
    finish = {
        "work_summary": "Work completed before the result envelope transport failed.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_index": 18135,
                "step_type": "tool",
                "state": "ACTIVE",
                "tool_name": "manage_task",
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_index": 18135,
                "step_type": "tool",
                "state": terminal_state,
                "tool_name": "manage_task",
                "tool_info": {"output": "No background tasks are currently running."},
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_index": 18137,
                "step_type": "finish",
                "state": "DONE",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "ERROR",
                "error": (
                    "agent executor error: generating and executing: request failed: "
                    'Post "https://daily-cloudcode-pa.googleapis.com/'
                    'v1internal:streamGenerateContent?alt=sse": write tcp '
                    "[2001:db8::1]:56662->[2001:db8::2]:443: write: broken pipe"
                ),
                "structured_output": finish,
            },
        },
    ]

    parsed, conversation = parse_agy_stream(
        "\n".join(json.dumps(item) for item in records)
    )

    assert parsed.work_summary == finish["work_summary"]
    assert conversation == "conversation-1"


def test_parse_agy_stream_rejects_finish_with_unresolved_active_step():
    finish = {
        "work_summary": "An unfinished task must block terminal acceptance.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_index": 18135,
                "step_type": "tool",
                "state": "ACTIVE",
                "tool_name": "manage_task",
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_index": 18137,
                "step_type": "finish",
                "state": "DONE",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "ERROR",
                "error": (
                    "agent executor error: generating and executing: request failed: "
                    'Post "https://daily-cloudcode-pa.googleapis.com/'
                    'v1internal:streamGenerateContent?alt=sse": write tcp '
                    "[2001:db8::1]:56662->[2001:db8::2]:443: write: broken pipe"
                ),
                "structured_output": finish,
            },
        },
    ]

    with pytest.raises(ValueError, match="unresolved active steps"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


def test_parse_agy_stream_rejects_broken_pipe_result_error_before_finish():
    finish = {
        "work_summary": "A later finish cannot repair an earlier terminal result.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "ERROR",
                "error": (
                    "agent executor error: generating and executing: request failed: "
                    'Post "https://daily-cloudcode-pa.googleapis.com/'
                    'v1internal:streamGenerateContent?alt=sse": write tcp '
                    "[2001:db8::1]:56662->[2001:db8::2]:443: write: broken pipe"
                ),
                "structured_output": finish,
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "finish",
                "state": "DONE",
            },
        },
    ]

    with pytest.raises(ValueError, match="records after its result"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


def test_parse_agy_stream_rejects_activity_after_finish_before_result():
    finish = {
        "work_summary": "Finish must be the final meaningful activity.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "finish",
                "state": "DONE",
            },
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "tool",
                "state": "DONE",
                "tool_name": "run_command",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "SUCCESS",
                "structured_output": finish,
            },
        },
    ]

    with pytest.raises(ValueError, match="invalid step identity"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


@pytest.mark.parametrize(
    "error",
    (
        "UNAVAILABLE: provider transport failed",
        "API error (attempt 1): UNAVAILABLE (code 503): The service is currently unavailable.",
        "API error (attempt 1): INTERNAL (code 500): Internal error encountered.",
        'API error (attempt 1): request failed: Post "https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse": read tcp 192.0.2.10:50001->198.51.100.20:443: read: connection reset by peer',
        "API error (attempt 6): RESOURCE_EXHAUSTED (code 429): Individual quota reached. Please upgrade your subscription to increase your limits. Resets in 21s.",
        "RESOURCE_EXHAUSTED: provider capacity exhausted",
        "DEADLINE_EXCEEDED: provider deadline expired",
        "There was a network issue connecting to the server, please try again.",
        "  There  was a network issue connecting to the server, please try again.\n",
        'API error (attempt 1): request failed: Post "https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse": read tcp 192.0.2.10:50001->198.51.100.20:443: read: connection reset by peer',
    ),
)
def test_parse_agy_stream_accepts_only_allowlisted_recoverable_terminal_errors(error):
    finish = {
        "work_summary": "Work completed before recoverable provider failure.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [
        {"event": "init", "conversation_id": "conversation-1"},
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "finish",
                "state": "DONE",
            },
        },
        {
            "event": "result",
            "result": {
                "conversation_id": "conversation-1",
                "status": "ERROR",
                "error": error,
                "structured_output": finish,
            },
        },
    ]

    parsed, conversation = parse_agy_stream(
        "\n".join(json.dumps(item) for item in records)
    )
    assert parsed.work_summary == finish["work_summary"]
    assert conversation == "conversation-1"


UNWRAPPED_QUOTA_ERROR = (
    "Individual quota reached. Please upgrade your subscription to increase "
    "your limits. Resets in 45m7s."
)
HOURLY_UNWRAPPED_QUOTA_ERROR = (
    "Individual quota reached. Please upgrade your subscription to increase "
    "your limits. Resets in 1h58m30s."
)


def test_work_stream_accepts_completed_unwrapped_quota_error(tmp_path):
    worker, reviewer = _valid_child_logs(tmp_path)
    stream = _work_error_stream(
        _teamwork_finish(), UNWRAPPED_QUOTA_ERROR,
        _subagent_event(10, "Implementation Worker", "worker-1", worker),
        _subagent_event(20, "Review Orchestrator", "reviewer-1", reviewer),
    )

    finish, conversation = parse_agy_stream(stream, require_teamwork=True)
    assert finish.internal_review_completed is True
    assert conversation == "conversation-1"


def test_work_stream_accepts_completed_hourly_quota_error(tmp_path):
    worker, reviewer = _valid_child_logs(tmp_path)
    stream = _work_error_stream(
        _teamwork_finish(), HOURLY_UNWRAPPED_QUOTA_ERROR,
        _subagent_event(10, "Implementation Worker", "worker-1", worker),
        _subagent_event(20, "Review Orchestrator", "reviewer-1", reviewer),
    )

    finish, conversation = parse_agy_stream(stream, require_teamwork=True)
    assert finish.internal_review_completed is True
    assert conversation == "conversation-1"


@pytest.mark.parametrize("finish_done,include_output", ((False, True), (True, False)))
def test_work_stream_rejects_unwrapped_quota_without_finish_or_output(
    tmp_path, finish_done, include_output
):
    worker, reviewer = _valid_child_logs(tmp_path)
    stream = _work_error_stream(
        _teamwork_finish(), UNWRAPPED_QUOTA_ERROR,
        _subagent_event(10, "Implementation Worker", "worker-1", worker),
        _subagent_event(20, "Review Orchestrator", "reviewer-1", reviewer),
        finish_done=finish_done, include_output=include_output,
    )
    with pytest.raises(ValueError, match="finish payload"):
        parse_agy_stream(stream, require_teamwork=True)


@pytest.mark.parametrize("error", (
    "API error (attempt 1): UNAVAILABLE (code 503): The service is currently unavailable.",
    "API error (attempt 1): INTERNAL (code 500): Internal error encountered.",
    'API error (attempt 1): request failed: Post "https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse": read tcp 192.0.2.10:50001->198.51.100.20:443: read: connection reset by peer',
    "API error (attempt 6): RESOURCE_EXHAUSTED (code 429): Individual quota reached. Resets in 21s.",
))
@pytest.mark.parametrize("finish_done,include_output", ((False, True), (True, False)))
def test_parse_agy_stream_rejects_wrapped_provider_error_without_completed_finish_and_output(
    error, finish_done, include_output
):
    finish = {
        "work_summary": "Completed work.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    records = [{"event": "init", "conversation_id": "conversation-1"}]
    if finish_done:
        records.append({
            "event": "step_update",
            "step_update": {
                "conversation_id": "conversation-1",
                "step_type": "finish",
                "state": "DONE",
            },
        })
    result = {
        "conversation_id": "conversation-1",
        "status": "ERROR",
        "error": error,
    }
    if include_output:
        result["structured_output"] = finish
    records.append({"event": "result", "result": result})

    with pytest.raises(ValueError, match="finish payload"):
        parse_agy_stream("\n".join(json.dumps(item) for item in records))


def test_agy_process_boundary_records_quiescent_execution_and_redacted_output(tmp_path):
    workspace = tmp_path / "candidate"
    workspace.mkdir()
    executable = tmp_path / "fake-agy"
    observed_marker = tmp_path / "conversation-observed"
    release_pipe = tmp_path / "conversation-release"
    release_receipt = tmp_path / "conversation-release-receipt"
    provider_context_marker = tmp_path / "provider-context"
    os.mkfifo(release_pipe)
    finish = _teamwork_finish(); finish.pop("teamwork")
    finish["repair_evidence"] = ["token=secret-value"]
    worker_log_uri, reviewer_log_uri = _valid_child_logs(tmp_path)
    _work_stream(finish, _subagent_event(10, 'Implementation Worker', 'worker-1', worker_log_uri), _subagent_event(20, 'Review Orchestrator', 'reviewer-1', reviewer_log_uri))
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os\n"
        "from pathlib import Path\n"
        f"Path({str(provider_context_marker)!r}).write_text(os.environ.get('CODEX_AGY_PROVIDER_CONTEXT', ''))\n"
        "print(json.dumps({'event':'init','conversation_id':'conversation-1','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}), flush=True)\n"
        f"with open({str(release_pipe)!r}, 'rb', buffering=0) as release:\n"
        "    assert release.read(1) == b'1'\n"
        f"Path({str(release_receipt)!r}).write_text('released')\n"
        + _teamwork_events_script(worker_log_uri, reviewer_log_uri)
        + "print(json.dumps({'event':'step_update','step_update':{'conversation_id':'conversation-1','step_type':'finish','state':'DONE','step_index':99}}), flush=True)\n"
        f"print(json.dumps({{'event':'result','result':{{'conversation_id':'conversation-1','status':'SUCCESS','structured_output':{finish!r}}}}}), flush=True)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    def observe_conversation(value: str) -> None:
        observed_marker.write_text(value, encoding="utf-8")
        with release_pipe.open("wb", buffering=0) as release:
            release.write(b"1")

    result = run_agy_process(
        build_agy_argv(str(executable), "work", timeout_seconds=30),
        cwd=workspace,
        evidence_root=tmp_path / "evidence",
        hard_timeout_seconds=30,
        on_conversation=observe_conversation,
    )
    assert result.conversation_id == "conversation-1"
    assert result.finish is not None
    assert result.finish_error is None
    assert observed_marker.read_text(encoding="utf-8") == "conversation-1"
    assert release_receipt.read_text(encoding="utf-8") == "released"
    assert provider_context_marker.read_text(encoding="utf-8") == "1"
    assert (tmp_path / "evidence" / "execution-unit" / "execution-unit-closure.json").is_file()
    assert "secret-value" not in (tmp_path / "evidence" / "agy.stdout.ndjson").read_text(encoding="utf-8")


@pytest.mark.parametrize('finalize_only', [False, True])
def test_agy_saved_stream_roundtrips_nested_escaped_secret_output(tmp_path, finalize_only):
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    worker, reviewer = _valid_child_logs(tmp_path)
    finish = _teamwork_finish(); finish.pop("teamwork")

    records = [json.loads(line) for line in _work_stream(finish,
        _subagent_event(10, 'Implementation Worker', 'worker-1', worker),
        _subagent_event(20, 'Review Orchestrator', 'reviewer-1', reviewer)).splitlines()]
    records[0]['init'] = {'expanded_commands': [{'name': 'boost', 'type': 'system'}]}
    records.insert(1, {'event': 'step_summary', 'conversation_id': 'conversation-1',
        'step_summary': {'output': json.dumps({'message': 'TOKEN=dummy-roundtrip',
            'quote': 'a "quote"', 'path': 'C:\\temporary\\file', 'lines': 'one\ntwo'}),
            'nested': [{'value': 'password=dummy-nested', 'number': 3, 'flag': True, 'nothing': None}]}})
    stream = '\n'.join(json.dumps(record) for record in records) + '\n'
    raw_finish, raw_conversation = parse_agy_stream(stream, native_boost=not finalize_only)
    executable = tmp_path / 'fake-agy'
    from urllib.parse import unquote,urlparse
    parent=Path(unquote(urlparse(worker).path)).parents[3] / 'conversation-1/.system_generated/logs/transcript_full.jsonl'
    executable.write_text('#!/usr/bin/env python3\nimport sys\n'+_current_parent_finish_script(parent)+'sys.stdout.write(' + repr(stream) + ')\n')
    executable.chmod(0o755)
    result = run_agy_process(build_agy_argv(str(executable), 'work', timeout_seconds=20,
        finalize_only=finalize_only, conversation_id='conversation-1' if finalize_only else None),
        cwd=workspace, evidence_root=tmp_path / 'evidence', hard_timeout_seconds=20)
    saved = (tmp_path / 'evidence/agy.stdout.ndjson').read_text()
    saved_records = [json.loads(line) for line in saved.splitlines()]
    persisted_finish, persisted_conversation = parse_agy_stream(saved, native_boost=not finalize_only)
    assert result.finish == raw_finish == persisted_finish
    assert raw_conversation == persisted_conversation == 'conversation-1'
    assert saved_records[1]['step_summary']['nested'][0] == dict(value='password=[REDACTED]', number=3, flag=True, nothing=None)
    assert saved_records[0] == records[0] and saved_records[2:] == records[2:]
    assert 'dummy-roundtrip' not in saved and 'dummy-nested' not in saved


@pytest.mark.parametrize('bad_record,expected', [
    ('\n', 'missing init or result'),
    ('{"event":"step_summary","output":"TOKEN=dummy-malformed"', 'malformed JSON'),
    ('{"event":"unknown","output":"TOKEN=dummy-unknown"}', 'unknown record'),
    ('["TOKEN=dummy-array"]', 'unknown record'),
])
def test_agy_redaction_preserves_original_protocol_rejection(bad_record, expected, tmp_path):
    from codex_agy_teamwork.provider_runtime import redact_agy_stream
    from codex_agy_teamwork.security import SecurityGuard
    text = '{"event":"init","conversation_id":"conversation-1"}\n' + bad_record
    sanitized = redact_agy_stream(text, SecurityGuard(str(tmp_path)))
    for stream in (text, sanitized):
        with pytest.raises(ValueError, match=expected): parse_agy_stream(stream)
    assert 'dummy-malformed' not in sanitized and 'dummy-unknown' not in sanitized and 'dummy-array' not in sanitized


def test_agy_redaction_keeps_keys_scalars_order_and_physical_framing(tmp_path):
    from codex_agy_teamwork.provider_runtime import redact_agy_stream
    from codex_agy_teamwork.security import SecurityGuard
    record = {'event': 'step_summary', 'TOKEN=key-is-structural': [3, True, None, {'note': 'password=dummy-value'}]}
    sanitized = redact_agy_stream(json.dumps(record) + '\r\n\r\n', SecurityGuard(str(tmp_path)))
    assert sanitized.endswith('\r\n\r\n')
    decoded = json.loads(sanitized.splitlines()[0])
    assert list(decoded) == list(record)
    assert decoded == {'event': 'step_summary', 'TOKEN=key-is-structural': [3, True, None, {'note': 'password=[REDACTED]'}]}


def test_agy_process_rejects_closure_observation_failure(tmp_path, monkeypatch):
    from dataclasses import replace
    from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

    workspace = tmp_path / "candidate"
    workspace.mkdir()
    executable = tmp_path / "fake-agy"
    finish = {
        "work_summary": "Completed work.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "print(json.dumps({'event':'init','conversation_id':'conversation-1'}), flush=True)\n"
        "print(json.dumps({'event':'step_update','step_update':{'conversation_id':'conversation-1','step_type':'finish','state':'DONE','step_index':99}}), flush=True)\n"
        f"print(json.dumps({{'event':'result','result':{{'conversation_id':'conversation-1','status':'SUCCESS','structured_output':{finish!r}}}}}), flush=True)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    original_close = ExecutionUnitSupervisor.close

    def close_with_observation_failure(self, process, **kwargs):
        receipt = original_close(self, process, **kwargs)
        return replace(
            receipt,
            observer_errors=("process observation failed",),
            quiescent=True,
        )

    monkeypatch.setattr(ExecutionUnitSupervisor, "close", close_with_observation_failure)

    with pytest.raises(RuntimeError, match="closure observation failed"):
        run_agy_process(
            build_agy_argv(str(executable), "work", timeout_seconds=30),
            cwd=workspace,
            evidence_root=tmp_path / "evidence",
            hard_timeout_seconds=30,
        )


def test_cleanup_signal_detection_requires_a_nonempty_target_collection():
    from types import SimpleNamespace
    from codex_agy_teamwork.provider_runtime import _cleanup_delivered_signal

    assert not _cleanup_delivered_signal(
        SimpleNamespace(
            signal_stages=(
                {"stage": "SIGINT_DIRECT", "targets": []},
                {"stage": "SIGTERM_OWNED", "groups": [], "pids": []},
            )
        )
    )
    for key in ("targets", "pids", "groups"):
        assert _cleanup_delivered_signal(
            SimpleNamespace(signal_stages=({"stage": "signal", key: [123]},))
        )


@pytest.mark.parametrize(
    "provider_error",
    (
        "UNAVAILABLE: transport failed",
        "RESOURCE_EXHAUSTED: capacity exhausted",
        "DEADLINE_EXCEEDED: request deadline expired",
        "There was a network issue connecting to the server, please try again.",
        'API error (attempt 1): request failed: Post "https://daily-cloudcode-pa.googleapis.com/v1internal:streamGenerateContent?alt=sse": read tcp 192.0.2.10:50001->198.51.100.20:443: read: connection reset by peer',
    ),
)
def test_agy_process_accepts_completed_finish_before_nonzero_transport_exit(
    tmp_path, provider_error
):
    workspace = tmp_path / "candidate"
    workspace.mkdir()
    executable = tmp_path / "fake-agy"
    finish = _teamwork_finish(); finish.pop("teamwork")
    finish["work_summary"] = "Completed before provider transport failed."
    worker_log_uri, reviewer_log_uri = _valid_child_logs(tmp_path)
    _work_stream(finish, _subagent_event(10, 'Implementation Worker', 'worker-1', worker_log_uri), _subagent_event(20, 'Review Orchestrator', 'reviewer-1', reviewer_log_uri))
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "print(json.dumps({'event':'init','conversation_id':'conversation-1','init':{'expanded_commands':[{'name':'boost','type':'system'}]}}), flush=True)\n"
        + _teamwork_events_script(worker_log_uri, reviewer_log_uri)
        + "print(json.dumps({'event':'step_update','step_update':{'conversation_id':'conversation-1','step_type':'finish','state':'DONE','step_index':99}}), flush=True)\n"
        f"print(json.dumps({{'event':'result','result':{{'conversation_id':'conversation-1','status':'ERROR','error':{provider_error!r},'structured_output':{finish!r}}}}}), flush=True)\n"
        "raise SystemExit(7)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    result = run_agy_process(
        build_agy_argv(str(executable), "work", timeout_seconds=30),
        cwd=workspace,
        evidence_root=tmp_path / "evidence",
        hard_timeout_seconds=30,
    )

    assert result.conversation_id == "conversation-1"
    assert result.finish is not None
    assert result.finish.work_summary == finish["work_summary"]
    assert result.finish_error == provider_error


@pytest.mark.lifecycle
def test_agy_process_rejects_completed_finish_when_cleanup_signals_owned_child(
    tmp_path,
):
    workspace = tmp_path / "candidate"
    workspace.mkdir()
    executable = tmp_path / "fake-agy"
    child_ready_pipe = tmp_path / "owned-child-ready"
    child_release_pipe = tmp_path / "owned-child-release"
    child_started_receipt = tmp_path / "owned-child-started"
    os.mkfifo(child_ready_pipe)
    os.mkfifo(child_release_pipe)
    finish = {
        "work_summary": "Claimed completion while a child remained active.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    child_command = (
        "from pathlib import Path\n"
        f"Path({str(child_started_receipt)!r}).write_text('started')\n"
        f"with open({str(child_ready_pipe)!r}, 'wb', buffering=0) as ready: ready.write(b'1')\n"
        f"with open({str(child_release_pipe)!r}, 'rb', buffering=0) as release: release.read(1)\n"
    )
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, subprocess, sys\n"
        f"subprocess.Popen([sys.executable, '-c', {child_command!r}], "
        "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        f"with open({str(child_ready_pipe)!r}, 'rb', buffering=0) as ready:\n"
        "    assert ready.read(1) == b'1'\n"
        "print(json.dumps({'event':'init','conversation_id':'conversation-1'}), flush=True)\n"
        "print(json.dumps({'event':'step_update','step_update':{'conversation_id':'conversation-1','step_type':'finish','state':'DONE','step_index':99}}), flush=True)\n"
        f"print(json.dumps({{'event':'result','result':{{'conversation_id':'conversation-1','status':'SUCCESS','structured_output':{finish!r}}}}}), flush=True)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    evidence_root = tmp_path / "evidence"
    with pytest.raises(RuntimeError, match="cleanup signaled"):
        run_agy_process(
            build_agy_argv(str(executable), "work", timeout_seconds=30),
            cwd=workspace,
            evidence_root=evidence_root,
            hard_timeout_seconds=30,
        )

    assert child_started_receipt.read_text(encoding="utf-8") == "started"

    closure = json.loads(
        (evidence_root / "execution-unit" / "execution-unit-closure.json").read_text(
            encoding="utf-8"
        )
    )
    assert closure["quiescent"] is True
    assert any(
        stage.get("targets") or stage.get("pids") or stage.get("groups")
        for stage in closure["signal_stages"]
    )


@pytest.mark.parametrize("error", (None, "PERMISSION_DENIED: access denied"))
def test_agy_process_rejects_nonrecoverable_error_after_finish(tmp_path, error):
    workspace = tmp_path / "candidate"
    workspace.mkdir()
    executable = tmp_path / "fake-agy"
    finish = {
        "work_summary": "Provider failed semantically.",
        "tests_run": ["pytest -q"],
        "repair_evidence": ["focused tests passed"],
        "internal_review_completed": True,
        "unresolved_blockers": [],
    }
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "print(json.dumps({'event':'init','conversation_id':'conversation-1'}), flush=True)\n"
        "print(json.dumps({'event':'step_update','step_update':{'conversation_id':'conversation-1','step_type':'finish','state':'DONE','step_index':99}}), flush=True)\n"
        f"print(json.dumps({{'event':'result','result':{{'conversation_id':'conversation-1','status':'ERROR','error':{error!r},'structured_output':{finish!r}}}}}), flush=True)\n"
        "raise SystemExit(7)\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    with pytest.raises(RuntimeError, match="did not complete successfully"):
        run_agy_process(
            build_agy_argv(str(executable), "work", timeout_seconds=30),
            cwd=workspace,
            evidence_root=tmp_path / "evidence",
            hard_timeout_seconds=30,
        )


def test_read_only_audit_boundary_executes_and_validates(tmp_path):
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    (candidate / "value.txt").write_text("frozen", encoding="utf-8")
    executable = tmp_path / "fake-codex"
    audit_output = {
        "disposition": "FINDINGS",
        "findings": [{
            "finding_id": "AUDIT-1",
            "description": "Defect found",
            "violated_obligation": "Obligation 1",
            "evidence_refs": ["test::1"],
        }],
    }
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "output = Path(args[args.index('--output-last-message') + 1])\n"
        f"output.write_text(json.dumps({audit_output!r}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    prompt = build_codex_audit_prompt(
        task_id="task-1",
        goal="Goal",
        candidate_digest="a" * 64,
    )
    from codex_agy_teamwork.round_state import AuditExecutionResult
    result = run_read_only_audit(
        str(executable),
        candidate_path=candidate,
        prompt=prompt,
        evidence_root=tmp_path / "audit-evidence",
        timeout_seconds=30,
    )
    assert isinstance(result, AuditExecutionResult)
    assert result.disposition == "FINDINGS"
    assert len(result.findings) == 1
    assert result.findings[0]["finding_id"] == "AUDIT-1"
    assert result.execution_id.startswith("codex-audit-")
    assert result.evidence_path == str(tmp_path / "audit-evidence")
    assert len(result.evidence_digest) == 64
    assert (
        tmp_path
        / "audit-evidence"
        / "execution-unit"
        / "execution-unit-closure.json"
    ).is_file()


def test_finding_arbiter_binds_audit_digest_and_content_digest(tmp_path):
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    (candidate / "value.txt").write_text("frozen", encoding="utf-8")
    executable = tmp_path / "fake-codex"
    result = {
        "decisions": [{
            "finding_id": "AUDIT-1", "disposition": "UPHOLD", "blocking": True,
            "evidence_refs": ["test::1"], "duplicate_of": None,
            "rationale": "Reproduction confirmed.", "closure_criterion": "Fix bug",
        }]
    }
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "output = Path(args[args.index('--output-last-message') + 1])\n"
        f"output.write_text(json.dumps({result!r}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    adjudicated = run_finding_arbiter(
        str(executable), candidate_path=candidate, candidate_digest="a" * 64,
        review_generation=3,
        findings=({
            "finding_id": "AUDIT-1",
            "description": "Claim", "evidence_refs": ["test::1"],
        },),
        goal="Goal", evidence_root=tmp_path / "arbiter-evidence-audit",
        timeout_seconds=30,
        audit_digest="1" * 64,
        finding_content_digest="2" * 64,
    )
    assert adjudicated.candidate_digest == "a" * 64
    assert adjudicated.review_generation == 3
    assert adjudicated.audit_digest == "1" * 64
    assert adjudicated.finding_content_digest == "2" * 64
    assert adjudicated.decisions[0].disposition == "UPHOLD"


def test_local_db_project_binding_retains_terminal_sandbox_and_resume():
    argv = build_agy_argv('/bin/agy', 'work', timeout_seconds=60, project_id='task-db-project', conversation_id='existing')
    assert '--project=task-db-project' in argv
    assert '--conversation=existing' in argv
    assert '--sandbox' in argv
    assert '--new-project' not in argv


@pytest.mark.parametrize('enabled', [False, True])
def test_db_environment_scrub_is_opt_in_at_real_provider_spawn(tmp_path, monkeypatch, enabled):
    import sys
    workspace = tmp_path / 'candidate'; workspace.mkdir()
    marker = tmp_path / 'env.json'
    executable = tmp_path / 'provider.py'
    finish = _teamwork_finish(); finish.pop('teamwork')
    events = [{'event':'init','conversation_id':'conversation-1'}, {'event':'step_update','step_update':{'conversation_id':'conversation-1','step_type':'finish','state':'DONE','step_index':99}}, {'event':'result','result':{'conversation_id':'conversation-1','status':'SUCCESS','structured_output':finish}}]
    executable.write_text('import os,json\nfrom pathlib import Path\n' + f'Path({str(marker)!r}).write_text(json.dumps({{k:os.environ.get(k) for k in ["CATALOG_DB_PASSWORD","PGPASSWORD","PATH"]}}))\n' + '\n'.join('print('+repr(json.dumps(event))+',flush=True)' for event in events))
    monkeypatch.setenv('CATALOG_DB_PASSWORD','synthetic')
    monkeypatch.setenv('PGPASSWORD','synthetic')
    run_agy_process((sys.executable, str(executable), '--mode=plan'), cwd=workspace, evidence_root=tmp_path/'evidence', hard_timeout_seconds=20, local_db_configured=enabled)
    observed = json.loads(marker.read_text())
    assert observed['CATALOG_DB_PASSWORD'] == (None if enabled else 'synthetic')
    assert observed['PGPASSWORD'] == (None if enabled else 'synthetic')
    assert observed['PATH'] == os.environ['PATH']


def test_real_process_missing_stream_finish_uses_current_raw_ack_and_observer(tmp_path,monkeypatch):
    monkeypatch.setenv('HOME',str(tmp_path))
    workspace=tmp_path/'candidate'; workspace.mkdir()
    raw=tmp_path/'.gemini/antigravity/brain/conversation-1/.system_generated/logs/transcript_full.jsonl'
    executable=tmp_path/'fake-agy'
    payload=dict(work_summary='Finished without stream projection',tests_run=['controlled CLI'],repair_evidence=[],internal_review_completed=False,unresolved_blockers=['retained diagnostic'])
    executable.write_text('#!/usr/bin/env python3\nimport json\nfrom pathlib import Path\nfrom datetime import datetime,timezone\n'
        +f'payload={payload!r}\np=Path({str(raw)!r})\np.parent.mkdir(parents=True)\n'
        +'stamp=datetime.now(timezone.utc).isoformat()\n'
        +"p.write_text('\\n'.join(map(json.dumps,[dict(step_index=98,source='MODEL',type='PLANNER_RESPONSE',status='DONE',created_at=stamp,tool_calls=[dict(name='finish',args=payload)]),dict(step_index=99,source='MODEL',type='GENERIC',status='DONE',created_at=stamp)])))\n"
        +"print(json.dumps(dict(event='init',conversation_id='conversation-1',init=dict(expanded_commands=[dict(name='boost',type='system')]))),flush=True)\n"
        +"print(json.dumps(dict(event='result',result=dict(conversation_id='conversation-1',status='ERROR',error='Remote socket retired, code 9007',structured_output=payload))),flush=True)\nraise SystemExit(7)\n")
    executable.chmod(0o755);steps=[]
    result=run_agy_process(build_agy_argv(str(executable),'work',timeout_seconds=20),cwd=workspace,evidence_root=tmp_path/'evidence',hard_timeout_seconds=20,on_finish=steps.append)
    assert result.finish and not result.finish.internal_review_completed
    assert result.finish.unresolved_blockers==('retained diagnostic',)
    assert steps==[99] and result.invocation_started_at
    assert any('stream finish/DONE missing' in w for w in result.warnings)
    assert result.finish_error=='Remote socket retired, code 9007'
    closure=json.loads((tmp_path/'evidence/execution-unit/execution-unit-closure.json').read_text())
    assert closure['quiescent']
