"""Validate agy stream output and verify delivery against the provider transcript."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .agy_io import full_record


STREAM_EVENTS = frozenset({"init", "step_update", "result"})


@dataclass(frozen=True)
class AgyReply:
    text: str
    conversation_id: str | None
    usage: Any
    transport_succeeded: bool = False


class EnvelopeError(ValueError):
    """agy's printed output could not be read as the expected envelope."""


def _reply(envelope: dict[str, Any]) -> AgyReply:
    text = next((envelope[k] for k in ("result", "response") if isinstance(envelope.get(k), str)), None)
    if text is None:
        raise EnvelopeError("agy output has no answer text field")
    return AgyReply(text, _conversation_id(envelope), envelope.get("usage"), envelope.get("status") == "SUCCESS")


def _conversation_id(holder: Any) -> str | None:
    if not isinstance(holder, dict):
        return None
    return next((holder[k] for k in ("conversation_id", "conversationId")
                 if isinstance(holder.get(k), str) and holder[k].strip()), None)


@dataclass(frozen=True)
class StreamRead:
    """What an agy `--output-format stream-json` output says. Observed 2026-11-17 on real agy: one JSON object per
    line, {"event": "init", ...}, {"event": "step_update", "step_update": {"step_index", "state", "step_type"
    (user_input | agent_response | tool | unknown), "tool_name", "tool_info"}} and a last {"event": "result",
    "result": <the same envelope as --output-format json, with "denied_actions" when agy refused a tool>}.
    Every real run, with or without tools, had one `unknown` step (index 1) with no tool name."""
    events: int  # lines read as stream events
    tool_steps: int  # distinct steps that used a tool, in any state
    tool_names: list[str]
    denied_actions: list[Any]
    reply: AgyReply | None  # the result event's envelope, when the stream is whole
    problem: str | None  # why the stream is not whole: an unreadable line, no or two result events, a bad envelope
    # Read even from a stream that is not whole (cut by the time limit, a stray line): the conversation id of the
    # first result event that names one, else of the init event; the usage of the first result event that has one.
    conversation_id: str | None = None
    usage: Any = None
    # Tool steps whose name is in the caller's allowed list (the research call's web search, AC-020): not tool use.
    # One entry per step, {"tool_name", "parameters"} as the step's last update gave them, in step order.
    allowed_calls: list[dict[str, Any]] = field(default_factory=list)
    # agy error steps (`error_step_types`) of a stream agy finished anyway with a SUCCESS result (`read_agy_stream`).
    recovered_error_steps: int = 0

    @property
    def complete(self) -> bool:
        return self.problem is None and self.reply is not None

    @property
    def used_tools(self) -> bool:
        return bool(self.tool_steps or self.denied_actions)


def _is_clean_step(step: Any, clean: frozenset[str]) -> bool:
    """Fail closed: a step is clean only when its step_type (stripped, any case) is in the clean list and it names no
    tool. A step that is not an object or has no step_type counts as a tool step."""
    if not isinstance(step, dict):
        return False
    kind = step.get("step_type")
    return (isinstance(kind, str) and kind.strip().lower() in clean
            and step.get("tool_name") is None and step.get("tool_info") is None)


def _tool_name(step: Any) -> str:
    if not isinstance(step, dict):
        return "unreadable step"
    info = step.get("tool_info")
    name = step.get("tool_name") or (info.get("name") if isinstance(info, dict) else None)
    return str(name) if name else f"unnamed step (step_type {step.get('step_type')!r})"


def _event_tool_name(event: Any) -> str:
    """The tool name of an event outside the allowlist: a name inside the object under its event name, else the
    event name itself."""
    if not isinstance(event, dict):
        return "unreadable event"
    name = event.get("event")
    inner = event.get(name) if isinstance(name, str) else None
    if isinstance(inner, dict):
        found = inner.get("tool_name") or inner.get("name")
        if isinstance(found, str) and found:
            return found
    return f"event {name!r}" if isinstance(name, str) else "event without a name"


def _allowed_tool(step: Any, allowed: frozenset[str]) -> str | None:
    """The tool name of a step of step_type "tool" (stripped, any case) whose tool_name is exactly one of `allowed`;
    None for any other step (a step with no or another name, in any state, stays tool use)."""
    if not allowed or not isinstance(step, dict):
        return None
    kind, name = step.get("step_type"), step.get("tool_name")
    if isinstance(kind, str) and kind.strip().lower() == "tool" and isinstance(name, str) and name in allowed:
        return name
    return None


def read_agy_stream(stdout: str, clean_step_types: tuple[str, ...] = (),
                    error_step_types: tuple[str, ...] = (), allowed_tool_names: tuple[str, ...] = ()) -> StreamRead:
    """Read a stream-json output; never raises. Every line must be a JSON object with an "event" name; exactly one
    "result" event must hold the envelope. Tool use is read from every line, whole stream or not, failing closed:
    - every step_update whose step is not clean (`_is_clean_step` against `clean_step_types`) is a tool step; with no
      clean list every step counts as a tool step;
    - a JSON line that is not an object, has no string "event" name, or names an event outside STREAM_EVENTS is a
      tool step (agy may report tool use under an event this code has never seen);
    - "denied_actions" of every result event that is an object, however many result events there are, counts when
      it is anything but absent, null or an empty list.
    A line that is not JSON at all (e.g. cut by the time limit) only makes the stream incomplete.
    A step whose step_type is in `error_step_types` and that names no tool is agy reporting its own failure (seen
    2026-11-17: step_type "error_message" with result error "The stream was interrupted"): it is not a tool step.
    It makes the stream incomplete (a call failure, its answer never used) unless agy recovered and finished the turn
    (seen 2026-12-07, j-20261207T001427-a28eefeb: an error step mid-call, then the answer): nothing else is wrong
    with the stream, exactly one result event, it comes after the last error step (a SUCCESS printed before an error
    step finished nothing), its envelope reads (`_reply`), its status is "SUCCESS" and its "error"
    is absent, null or empty (a blank text, an empty list or object; any other value - a text, a non-empty list or
    object, a boolean, a number - refuses the recovery). Such steps are counted in `recovered_error_steps`.
    A step of step_type "tool" whose tool_name is in `allowed_tool_names` (for example, a read-only lookup) is
    not a tool step: it is listed in `allowed_calls`."""
    clean = frozenset(x.strip().lower() for x in clean_step_types)
    allowed = frozenset(allowed_tool_names)
    allowed_steps: dict[Any, dict[str, Any]] = {}
    errors = frozenset(x.strip().lower() for x in error_step_types) - clean - {"tool"}
    events, tool_keys, names, problem = 0, set(), [], None
    error_keys: set[Any] = set()
    error_problem = None  # the error step's text and whether no other problem came before it
    last_error_line = result_line = 0  # line numbers of the last error step and of the last result event
    results: list[Any] = []
    denied: list[Any] = []
    init_conversation = None

    def tool(key: Any, name: str) -> None:
        if key not in tool_keys:
            tool_keys.add(key)
            names.append(name)
    for number, line in enumerate(stdout.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            problem = problem or f"line {number} is not JSON"
            continue
        if not isinstance(event, dict) or not isinstance(event.get("event"), str):
            problem = problem or f"line {number} is not a stream event"
            tool(f"line-{number}", _event_tool_name(event))
            continue
        events += 1
        if event["event"] not in STREAM_EVENTS:
            tool(f"line-{number}", _event_tool_name(event))
            continue
        if event["event"] == "init" and init_conversation is None:
            init_conversation = _conversation_id(event) or _conversation_id(event.get("init"))
        if event["event"] == "result":
            result = event.get("result")
            results.append(result)
            result_line = number
            raw_denied = result.get("denied_actions") if isinstance(result, dict) else None
            if raw_denied is not None and raw_denied != []:
                denied += raw_denied if isinstance(raw_denied, list) else [raw_denied]
        if event["event"] != "step_update" and "step_update" not in event:
            continue
        step = event.get("step_update")
        if errors and _is_clean_step(step, errors):
            index = step.get("step_index")
            error_keys.add(index if isinstance(index, int) and not isinstance(index, bool) else f"line-{number}")
            last_error_line = number
            if error_problem is None:
                error_problem = (f"agy reported an error step ({step.get('step_type')})", problem is None)
            continue
        if not _is_clean_step(step, clean):
            index = step.get("step_index") if isinstance(step, dict) else None
            key = index if isinstance(index, int) and not isinstance(index, bool) else f"line-{number}"
            name = _allowed_tool(step, allowed)
            if name is None:
                tool(key, _tool_name(step))
            else:
                info = step.get("tool_info")
                params = info.get("parameters") if isinstance(info, dict) else None
                allowed_steps[key] = {"tool_name": name, "parameters": params if isinstance(params, dict) else {}}
    reply = None
    if len(results) != 1:
        problem = problem or ("no result event" if not results else f"{len(results)} result events")
    elif not isinstance(results[0], dict):
        problem = problem or "the result event holds no envelope"
    else:
        try:
            reply = _reply(results[0])
        except EnvelopeError as exc:
            problem = problem or str(exc)
    recovered = 0
    if error_problem is not None:
        error = results[0].get("error") if len(results) == 1 and isinstance(results[0], dict) else None
        no_error = error is None or (isinstance(error, (str, list, dict))
                                     and not (error.strip() if isinstance(error, str) else error))
        if (problem is None and reply is not None and reply.transport_succeeded and no_error
                and result_line > last_error_line):
            recovered = len(error_keys)
        elif error_problem[1]:
            problem = error_problem[0]  # the first problem of the stream, as before
    conversation = next((c for c in map(_conversation_id, results) if c), None) or init_conversation
    usage = next((r["usage"] for r in results if isinstance(r, dict) and r.get("usage") is not None), None)
    # A step index seen both as an allowed tool and as another tool (a name changed between its updates) is tool use.
    return StreamRead(events, len(tool_keys), names, denied, reply if problem is None else None, problem,
                      conversation, usage, [call for key, call in allowed_steps.items() if key not in tool_keys],
                      recovered)


TRUNCATION_CHECKED_NONE = "checked_not_truncated"


TRUNCATION_CHECKED_CUT = "checked_truncated"


TRUNCATION_UNCONFIRMED = "unconfirmed"


TRANSCRIPT_USER_TYPE = "USER_INPUT"  # a full-record line {"type": "USER_INPUT", "content": <the user message>, ...}


TRUNCATION_MARK = re.compile(r"<truncated ([0-9]+) bytes>")


TRUNCATION_NOTICE_MAX_BYTES = 1024


TRUNCATION_WRAPPER_MAX_BYTES = 1024


WRAPPER_HEAD = "<USER_REQUEST>\n"


WRAPPER_TAIL = re.compile(r"\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nThe current local time is: "
                          r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})"
                          r"\.\n</ADDITIONAL_METADATA>(?:\n<USER_SETTINGS_CHANGE>\n[^<>]*\n</USER_SETTINGS_CHANGE>)?")


def _size(text: str) -> int:
    return len(text.encode("utf-8", "surrogateescape"))


def _wrapped_whole(content: str, sent: str, truncation_bytes: int) -> bool:
    """The recorded user message is the whole sent text inside agy's observed wrapper (WRAPPER_HEAD, the sent text
    unchanged, a WRAPPER_TAIL): the wrapper is at most TRUNCATION_WRAPPER_MAX_BYTES and the wrapped message is not
    longer than the truncation size (a longer one would have been cut)."""
    start = len(WRAPPER_HEAD)
    end = start + len(sent)
    if not content.startswith(WRAPPER_HEAD) or content[start:end] != sent or not WRAPPER_TAIL.fullmatch(content, end):
        return False
    size = _size(content)
    return size - _size(sent) <= TRUNCATION_WRAPPER_MAX_BYTES and size <= truncation_bytes


def _turn_check(content: str, sent: str, truncation_bytes: int) -> tuple[str, int | None, str]:
    """(state, N, why) for one sent message and the user message agy recorded for it (module constants). The record is
    not cut when it is the sent text itself or the whole sent text in agy's observed wrapper (`_wrapped_whole`), whatever
    marks the text holds. Else, with a mark at the end, N alone decides (what comes before the mark carries agy's
    wrapper); without one it cannot be checked."""
    if content == sent and _size(sent) <= truncation_bytes:  # a sent text over the size ending in a mark may be a cut one
        return TRUNCATION_CHECKED_NONE, None, "the recorded user message is the sent text"
    if _wrapped_whole(content, sent, truncation_bytes):
        return (TRUNCATION_CHECKED_NONE, None,
                f"the recorded user message is the whole sent text in agy's wrapper ({_size(content) - _size(sent)} "
                f"bytes)")
    marks = list(TRUNCATION_MARK.finditer(content))
    if not marks or _size(content[marks[-1].end():]) > TRUNCATION_NOTICE_MAX_BYTES:
        return (TRUNCATION_UNCONFIRMED, None,
                "the recorded user message is not the sent text, alone or in agy's observed wrapper, and has no "
                "truncation mark at its end")
    sent_bytes = _size(sent)
    n = int(marks[-1].group(1))
    low = sent_bytes - truncation_bytes
    if n > 0 and low <= n <= low + TRUNCATION_WRAPPER_MAX_BYTES:
        return TRUNCATION_CHECKED_CUT, n, f"<truncated {n} bytes> at the end of the user message matches the sent size"
    return (TRUNCATION_UNCONFIRMED, n,
            f"<truncated {n} bytes> at the end of the user message does not match the sent size ({sent_bytes} bytes, "
            f"truncation size {truncation_bytes}, wrapper up to {TRUNCATION_WRAPPER_MAX_BYTES})")


def check_truncation(home: Path, conversation_id: str | None, sent: list[str], truncation_bytes: int
                     ) -> dict[str, Any]:
    """010 AC-006: did agy cut what this call sent? Read from the call's own full record under its HOME (module
    constants), never from the answer; never raises. The user messages of the record are matched to `sent` (one per
    turn, in order). Returns {"state" (one of schema.TRUNCATION_STATES), "truncated_bytes" (the sum of N over the cut
    turns; None when none was cut), "turns": [{"turn", "sent_bytes", "state", "truncated_bytes"}], "detail"}. A turn
    cut makes the call cut; else a turn that could not be checked (its recorded message is not of the sent text, or its
    mark's N does not match), or no record at all, makes it unconfirmed (never "not cut")."""
    try:
        sizes = [_size(text) for text in sent]
    except UnicodeEncodeError:  # a lone surrogate that is not a byte escaped from invalid UTF-8
        return {"state": TRUNCATION_UNCONFIRMED, "truncated_bytes": None,
                "turns": [{"turn": k, "sent_bytes": None, "state": TRUNCATION_UNCONFIRMED, "truncated_bytes": None}
                          for k in range(1, len(sent) + 1)],
                "detail": "a sent text cannot be encoded to UTF-8 bytes, so its size is unknown"}

    def unconfirmed(detail: str) -> dict[str, Any]:
        return {"state": TRUNCATION_UNCONFIRMED, "truncated_bytes": None,
                "turns": [{"turn": k, "sent_bytes": size, "state": TRUNCATION_UNCONFIRMED, "truncated_bytes": None}
                          for k, size in enumerate(sizes, start=1)], "detail": detail}
    text, problem = full_record(home, conversation_id)
    if text is None:
        return unconfirmed(problem)
    users = []
    for line in text.split("\n"):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and record.get("type") == TRANSCRIPT_USER_TYPE and isinstance(record.get("content"),
                                                                                                  str):
            users.append(record["content"])
    if len(users) != len(sent):
        return unconfirmed(f"agy's full record holds {len(users)} user message(s) for {len(sent)} sent")
    turns, details = [], []
    for k, (content, text, size) in enumerate(zip(users, sent, sizes), start=1):
        try:
            state, n, why = _turn_check(content, text, truncation_bytes)
        except UnicodeEncodeError:  # the recorded message holds such a surrogate
            state, n, why = TRUNCATION_UNCONFIRMED, None, "the recorded user message cannot be encoded to UTF-8 bytes"
        turns.append({"turn": k, "sent_bytes": size, "state": state,
                      "truncated_bytes": n if state == TRUNCATION_CHECKED_CUT else None})
        details.append(f"turn {k}: {why}")
    states = {t["state"] for t in turns}
    state = (TRUNCATION_CHECKED_CUT if TRUNCATION_CHECKED_CUT in states
             else TRUNCATION_UNCONFIRMED if TRUNCATION_UNCONFIRMED in states else TRUNCATION_CHECKED_NONE)
    cut = [t["truncated_bytes"] for t in turns if t["truncated_bytes"] is not None]
    return {"state": state, "truncated_bytes": sum(cut) if cut else None, "turns": turns, "detail": "; ".join(details)}
