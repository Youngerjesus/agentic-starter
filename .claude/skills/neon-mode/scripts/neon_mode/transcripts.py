"""Discover local sessions and parse Claude events for a requested Neon audit."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Any, Iterator

_UUID_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.jsonl$")


@dataclass(frozen=True)
class Sources:
    claude_root: Path
    codex_root: Path

    @classmethod
    def default(cls) -> "Sources":
        return cls(
            claude_root=Path(os.environ.get("AM_CLAUDE_PROJECTS_DIR", "~/.claude/projects")).expanduser(),
            codex_root=Path(os.environ.get("AM_CODEX_SESSIONS_DIR", "~/.codex/sessions")).expanduser(),
        )


@dataclass
class SourceFile:
    cli: str
    session_id: str
    path: Path
    size: int
    mtime: float
    parent_session_id: str | None = None
    children: list["SourceFile"] = field(default_factory=list)

    @property
    def last_activity(self) -> float:
        """Latest write of this file and, for a parent, of all its child transcripts."""
        return max([self.mtime, *(c.mtime for c in self.children)])


def _stat(path: Path) -> tuple[int, float] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime


def discover(sources: Sources) -> list[SourceFile]:
    """Every top-level session plus every child transcript (children are also attached to their parent)."""
    found: list[SourceFile] = []
    root = sources.claude_root
    if root.is_dir():
        for project_dir in sorted(p for p in root.iterdir() if p.is_dir()):
            parents: dict[str, SourceFile] = {}
            for path in sorted(project_dir.glob("*.jsonl")):
                st = _stat(path)
                if st:
                    parents[path.stem] = SourceFile("claude", path.stem, path, st[0], st[1])
            for path in sorted(project_dir.glob("*/subagents/*.jsonl")):
                st = _stat(path)
                if not st:
                    continue
                parent_id = path.parent.parent.name
                child = SourceFile("claude", f"{parent_id}/{path.stem}", path, st[0], st[1], parent_session_id=parent_id)
                found.append(child)
                if parent_id in parents:
                    parents[parent_id].children.append(child)
            found.extend(parents.values())
    root = sources.codex_root
    if root.is_dir():
        for path in sorted(root.glob("*/*/*/rollout-*.jsonl")):
            m = _UUID_RE.search(path.name)
            st = _stat(path)
            if m and st:
                found.append(SourceFile("codex", m.group(1), path, st[0], st[1]))
    return found


def parse_time(value: Any) -> datetime | None:
    """A transcript `timestamp` (ISO 8601, `Z` allowed; no zone = UTC), or None when absent or unreadable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        out = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return out if out.tzinfo else out.replace(tzinfo=timezone.utc)


def iter_lines(data: bytes, base_offset: int) -> Iterator[tuple[int, dict | None, int]]:
    """(absolute byte offset, parsed record or None when unparseable, byte length) per line."""
    pos = 0
    while pos < len(data):
        nl = data.find(b"\n", pos)
        end = len(data) if nl < 0 else nl + 1
        line = data[pos:end]
        if line.strip():
            try:
                record = json.loads(line)
            except ValueError:
                record = None
            yield base_offset + pos, record if isinstance(record, dict) else None, len(line)
        pos = end


# --- parsing to raw events ------------------------------------------------------------------------

@dataclass
class RawEvent:
    role: str  # user | assistant | tool_call | tool_output | agent_message | unparseable
    text: str
    src_offset: int
    # A call's tool and id; on a tool output, the tool and id of the call it answers: matched by call id within
    # the parsed range (058 T19), None when that call is not in it - never the latest earlier call's.
    tool_name: str | None = None
    tool_id: str | None = None
    tool_input: dict | str | None = None
    is_error: bool = False
    # Working directory the record says the call ran in (Claude: each record's `cwd`, which follows Bash `cd`;
    # Codex: the latest session_meta / turn_context `cwd`). None when the record carries none.
    cwd: str | None = None
    # When the turn was said or produced: its own record's top-level `timestamp` (both formats; every turn of
    # one record shares it). None when the record has no readable one; never a neighbour's time or the clock.
    at: datetime | None = None


@dataclass
class Parsed:
    events: list[RawEvent]
    records: int = 0
    conversational_records: int = 0
    discarded_records: int = 0
    unknown_types: dict[str, int] = field(default_factory=dict)
    unparseable_lines: int = 0
    models: set[str] = field(default_factory=set)


# Record types that only carry metadata (regenerable noise: retention class `discard`).
CLAUDE_METADATA_TYPES = frozenset({
    "attachment", "api-request", "api-request-blob", "api-request-shape", "custom-title", "queue-operation",
    "last-prompt", "atis-latch", "agent-name", "bridge-session", "tools-used", "file-history-snapshot",
    "system", "summary", "progress", "permission-mode", "worktree-state",
})


def _blocks_text(content: Any, kinds: tuple[str, ...] = ("text", "input_text", "output_text")) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict):
            if block.get("type") in kinds and isinstance(block.get("text"), str):
                parts.append(block["text"])
            elif block.get("type") in ("image", "input_image"):
                parts.append("[image omitted]")
        elif isinstance(block, str):
            parts.append(block)
    return "\n".join(parts)


def _tool_result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                if isinstance(block.get("text"), str):
                    parts.append(block["text"])
                elif block.get("type") == "tool_reference":
                    parts.append(f"[tool reference {block.get('tool_name')}]")
                elif block.get("type") == "image":
                    parts.append("[image omitted]")
                else:
                    # Whole block: the renderer redacts it before capping, so no cut can split a secret.
                    parts.append(json.dumps(block, ensure_ascii=False))
        return "\n".join(parts)
    return "" if content is None else json.dumps(content, ensure_ascii=False)


def _remember(called: dict[Any, str | None], call_id: Any, name: Any) -> None:
    if isinstance(call_id, str) and call_id:
        called[call_id] = name if isinstance(name, str) and name else None


def _answered(called: dict[Any, str | None], call_id: Any) -> str | None:
    """The name of the tool whose call (by id, within the parsed range) an output answers; None when unknown."""
    return called.get(call_id) if isinstance(call_id, str) else None


def _record_cwd(rec: dict) -> str | None:
    cwd = rec.get("cwd")
    return cwd if isinstance(cwd, str) and cwd.strip() else None


def parse_claude(data: bytes, base_offset: int) -> Parsed:
    out = Parsed(events=[])
    called: dict[Any, str | None] = {}  # tool_use id -> tool name: what each tool_result answers
    for offset, rec, _ in iter_lines(data, base_offset):
        out.records += 1
        if rec is None:
            out.unparseable_lines += 1
            out.events.append(RawEvent("unparseable", "", offset))
            continue
        kind = rec.get("type")
        if kind not in ("user", "assistant"):
            if kind in CLAUDE_METADATA_TYPES:
                out.discarded_records += 1
            else:
                out.unknown_types[str(kind)] = out.unknown_types.get(str(kind), 0) + 1
            continue
        out.conversational_records += 1
        at = parse_time(rec.get("timestamp"))
        message = rec.get("message") if isinstance(rec.get("message"), dict) else {}
        content = message.get("content")
        if kind == "user":
            if rec.get("isMeta") or rec.get("isCompactSummary"):
                out.discarded_records += 1
                continue
            if isinstance(content, str):
                if content.strip():
                    out.events.append(RawEvent("user", content, offset, at=at))
                continue
            text_parts = []
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_result":
                    tool_id = block.get("tool_use_id")
                    out.events.append(RawEvent(
                        "tool_output", _tool_result_text(block.get("content")), offset,
                        tool_name=_answered(called, tool_id), tool_id=tool_id,
                        is_error=bool(block.get("is_error")), at=at,
                    ))
                elif block.get("type") == "text" and isinstance(block.get("text"), str):
                    text_parts.append(block["text"])
                elif block.get("type") == "image":
                    text_parts.append("[image omitted]")
            if "".join(text_parts).strip():
                out.events.append(RawEvent("user", "\n".join(text_parts), offset, at=at))
            continue
        if isinstance(message.get("model"), str) and not message["model"].startswith("<"):
            out.models.add(message["model"])
        for block in content if isinstance(content, list) else [{"type": "text", "text": content or ""}]:
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text" and str(block.get("text", "")).strip():
                out.events.append(RawEvent("assistant", block["text"], offset, at=at))
            elif btype == "thinking" and str(block.get("thinking", "")).strip():
                out.events.append(RawEvent("assistant", "[thinking]\n" + block["thinking"], offset, at=at))
            elif btype == "tool_use":
                tool_input = block.get("input") if isinstance(block.get("input"), (dict, str)) else {}
                text = tool_input if isinstance(tool_input, str) else json.dumps(tool_input, ensure_ascii=False)
                _remember(called, block.get("id"), block.get("name"))
                out.events.append(RawEvent("tool_call", f"{block.get('name')} {text}", offset,
                                           tool_name=block.get("name"), tool_id=block.get("id"),
                                           tool_input=tool_input, cwd=_record_cwd(rec), at=at))
    return out
