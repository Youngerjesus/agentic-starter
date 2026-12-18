"""Reporting-only projection of retained review diagnostics; never edits raw evidence."""
from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any

# Claude Code stream-json event kinds that already have runtime or review-report
# consumers. Per-event `uuid` identity moves to locations so repeats can group.
_KNOWN_SYSTEM_SUBTYPES = {"init", "compact_boundary"}
_KNOWN_KINDS = {"assistant", "user", "stream_event", "rate_limit_event"}


def _is_failure(event: dict[str, Any]) -> bool:
    """A failed terminal result, an error-tagged message, or a failed tool result."""
    if event.get("error") is not None or event.get("is_error") is True:
        return True
    kind = event.get("type")
    if kind == "result" and event.get("subtype") != "success":
        return True
    if kind == "user":
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            return any(isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error") is True for b in content)
    return False


def _is_known_nondiagnostic(event: dict[str, Any]) -> bool:
    kind = event.get("type")
    if kind == "system":
        return event.get("subtype") in _KNOWN_SYSTEM_SUBTYPES
    if kind == "result":
        return event.get("subtype") == "success"
    if kind in {"assistant", "user"}:
        return isinstance(event.get("message"), dict)
    return kind in _KNOWN_KINDS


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

    Non-diagnostic known stream-json events remain in events.jsonl. Failed and
    unknown event payloads are included whole, without classifying their content
    as irrelevant. Only the per-event ``uuid`` is moved to locations.
    """
    groups: list[dict[str, Any]] = []
    indices: dict[str, int] = {}
    stderr_lines = stderr_text.splitlines(keepends=True)
    records = [_stderr_record(text) for text in stderr_lines]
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
        location: dict[str, Any] = {"line": line}
        payload: Any = event
        if "uuid" in event:
            location["uuid"] = event["uuid"]
            payload = {k: v for k, v in event.items() if k != "uuid"}
        if not _is_failure(event):
            if _is_known_nondiagnostic(event):
                known_count += 1
                continue
            unknown_count += 1
        add("events.jsonl", payload, location, event_order)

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
        "scope": "Retained failed/error stream-json events (non-success results, error-tagged messages, failed tool results) and unknown events, plus every stderr line. Supported timestamped records group by severity/logger/exact message. Blank/progress counts are explicit. Locations and per-source order are available through --diagnostic-bundle with --diagnostic-group or --diagnostic-source. Known progress/tool/review events remain in events.jsonl. Order is per source; cross-stream chronology is unavailable. Non-object/malformed stdout discarded by the existing parser is not retained or recoverable here.",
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
                raw = group["payload"]
                if "uuid" in location:
                    raw = dict(raw, uuid=location["uuid"])
            occurrences.append(dict(location, group_id=group["id"], raw=raw))
    return {"source": source, "occurrences": sorted(occurrences, key=lambda x: x["line"])}
