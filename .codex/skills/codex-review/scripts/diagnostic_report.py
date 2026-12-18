"""Reporting-only projection of retained review diagnostics; never edits raw evidence."""
from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any

# These event/item kinds already have runtime or review-report consumers.
_LIFECYCLE = {"thread.started", "turn.started", "turn.completed", "turn.diff.updated", "turn.plan.updated"}
_ITEM_EVENTS = {"item.started", "item.updated", "item.completed", "item"}
_KNOWN_ITEMS = {"agent_message", "reasoning", "command_execution", "file_change", "mcp_tool_call", "web_search", "todo_list"}


_LOG_RECORD = re.compile(r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z)(?P<spacing> +)(?P<severity>TRACE|DEBUG|INFO|WARN|ERROR) (?P<logger>[A-Za-z0-9_:]+): (?P<message>.*)$")


def _stderr_record(text: str) -> dict[str, str] | None:
    ending = "\r\n" if text.endswith("\r\n") else "\n" if text.endswith("\n") else ""
    body = text[:-len(ending)] if ending else text
    match = _LOG_RECORD.fullmatch(body)
    if match is None:
        return None
    record = match.groupdict()
    try:
        datetime.datetime.fromisoformat(record["timestamp"])
    except ValueError:
        return None
    record["ending"] = ending
    return record


def build_diagnostic_report(events: list[dict[str, Any]], stderr_text: str, bundle_dir: Path) -> dict[str, Any]:
    """Aggregate exact payloads, retaining per-source occurrence order and locations.

    Non-diagnostic known events remain in events.jsonl. Unknown event/item
    payloads are included whole, without classifying their content as irrelevant.
    Only the observed item identity is moved from an error payload to locations.
    """
    groups: list[dict[str, Any]] = []
    indices: dict[str, int] = {}
    stderr_lines = stderr_text.splitlines(keepends=True)
    records = [_stderr_record(text) for text in stderr_lines]
    message_identities: dict[str, set[tuple[str, str]]] = {}
    for record in records:
        if record is not None:
            message_identities.setdefault(record["message"], set()).add((record["severity"], record["logger"]))
    event_order: list[int] = []
    stderr_order: list[int] = []
    known_count = 0
    unknown_count = 0

    def add(source: str, payload: Any, location: dict[str, Any], order: list[int], *, identity: Any = None, severity: str | None = None, logger: str | None = None, category: str = "diagnostic") -> None:
        key = json.dumps(identity if identity is not None else [source, payload], ensure_ascii=False, sort_keys=True)
        if key not in indices:
            indices[key] = len(groups)
            group = {"id": len(groups), "source": source, "payload": payload, "count": 0, "source_counts": {}, "locations": [], "category": category}
            if severity is not None:
                group.update(severity=severity, logger=logger)
            groups.append(group)
        index = indices[key]
        groups[index]["count"] += 1
        counts = groups[index]["source_counts"]
        counts[source] = counts.get(source, 0) + 1
        groups[index]["locations"].append(dict(location, source=source))
        order.append(index)

    for line, event in enumerate(events, 1):
        identity = None
        severity = logger = None
        kind = event.get("type")
        item = event.get("item")
        location: dict[str, Any] = {"line": line}
        if isinstance(item, dict) and "id" in item:
            location["item_id"] = item["id"]
        if kind in _ITEM_EVENTS and isinstance(item, dict) and item.get("type") == "error":
            payload = dict(event)
            payload["item"] = {k: v for k, v in item.items() if k != "id"}
            # Only the demonstrated message-only completed-error wire shape can
            # match stderr. Ambiguous logger/severity matches stay separate.
            message = item.get("message")
            if set(event) == {"type", "item"} and kind == "item.completed" and set(payload["item"]) == {"type", "message"} and isinstance(message, str):
                diagnostic_text = message[:-1] if message.endswith("\n") else message
                matches = message_identities.get(diagnostic_text, set())
                if len(matches) == 1:
                    severity, logger = next(iter(matches))
                    identity = [severity, logger, diagnostic_text]
                    payload = {"message": diagnostic_text}
                    location["event_payload"] = event
        elif kind in {"error", "turn.failed", "turn.interrupted"} or event.get("error") is not None or event.get("status") == "failed":
            payload = event
        elif kind in _ITEM_EVENTS and isinstance(item, dict) and item.get("type") in _KNOWN_ITEMS:
            if (item.get("error") is not None or item.get("status") == "failed"
                    or (item.get("exit_code") is not None and item.get("exit_code") != 0)):
                payload = event
            else:
                known_count += 1
                continue
        elif kind in _LIFECYCLE:
            known_count += 1
            continue
        else:
            payload = event
            unknown_count += 1
        add("events.jsonl", payload, location, event_order, identity=identity, severity=severity, logger=logger)

    for line, (text, record) in enumerate(zip(stderr_lines, records), 1):
        if record is not None:
            payload = {"message": record["message"]}
            location = {"line": line, "timestamp": record["timestamp"], "spacing": record["spacing"], "ending": record["ending"]}
            add("stderr.log", payload, location, stderr_order, identity=[record["severity"], record["logger"], record["message"]], severity=record["severity"], logger=record["logger"])
        else:
            category = "blank" if text in {"\n", "\r\n"} else "progress" if text in {"Reading additional input from stdin...\n", "Reading additional input from stdin...\r\n", "Reading additional input from stdin..."} else "diagnostic"
            add("stderr.log", text, {"line": line}, stderr_order, category=category)

    raw_count = len(event_order) + len(stderr_order)
    return {
        "available": True,
        "raw_count": raw_count,
        "distinct_count": len(groups),
        "repeated_count": raw_count - len(groups),
        "retained_event_count": len(events),
        "known_nondiagnostic_event_count": known_count,
        "unknown_event_count": unknown_count,
        "blank_line_count": sum(g["count"] for g in groups if g["category"] == "blank"),
        "progress_line_count": sum(g["count"] for g in groups if g["category"] == "progress"),
        "groups": groups,
        "event_order": event_order,
        "stderr_order": stderr_order,
        "detail": {"events": str(bundle_dir / "events.jsonl"), "stderr": str(bundle_dir / "stderr.log")},
        "scope": "Retained error/failed/interrupted and unknown events, plus every stderr line. Supported timestamped records group by severity/logger/exact message; unambiguous message-only errors can share their group. Blank/progress counts are explicit. Locations and per-source order are available through --diagnostic-bundle with --diagnostic-group or --diagnostic-source. Known progress/tool/review events remain in events.jsonl. Order is per source; cross-stream chronology is unavailable. Non-object/malformed stdout discarded by the existing parser is not retained or recoverable here.",
    }


def compact_diagnostic_report(report: dict[str, Any]) -> dict[str, Any]:
    """Default consumer content without repeated locations or occurrence arrays."""
    if not report.get("available"):
        return report
    compact = {k: v for k, v in report.items() if k not in {"groups", "event_order", "stderr_order"}}
    compact["groups"] = [dict({k: v for k, v in group.items() if k != "locations"}, detail_selector=group["id"]) for group in report["groups"] if group["category"] == "diagnostic"]
    compact["summarized_group_count"] = len(report["groups"]) - len(compact["groups"])
    return compact


def diagnostic_detail(report: dict[str, Any], group_id: int | None = None, source: str | None = None) -> dict[str, Any]:
    """Select one diagnostic group or source from the existing bundle report."""
    if not report.get("available"):
        raise ValueError("Diagnostic projection unavailable")
    groups = report["groups"]
    if group_id is not None:
        if group_id < 0 or group_id >= len(groups):
            raise ValueError(f"Unknown diagnostic group {group_id}")
        return groups[group_id]
    if source not in {"events.jsonl", "stderr.log"}:
        raise ValueError("Select --diagnostic-group or --diagnostic-source")
    occurrences = []
    for group in groups:
        for location in group["locations"]:
            if location["source"] != source:
                continue
            if source == "stderr.log":
                raw = (location["timestamp"] + location["spacing"] + group["severity"] + " " + group["logger"] + ": " + group["payload"]["message"] + location["ending"]) if "timestamp" in location else group["payload"]
            else:
                raw = location.get("event_payload", group["payload"])
                if "item_id" in location and isinstance(raw.get("item"), dict):
                    raw = dict(raw, item=dict(raw["item"], id=location["item_id"]))
            occurrences.append(dict(location, group_id=group["id"], raw=raw))
    return {"source": source, "occurrences": sorted(occurrences, key=lambda x: x["line"])}
