"""Render the agy tool hook and locate its conversation transcript."""
import json
import shlex
from pathlib import Path

GATE_SHELL = "/bin/sh"
GATE_PARSER = "/usr/bin/plutil"  # reads toolCall.name (and stepIdx) from the hook's JSON payload (macOS)
GATE_HEX, GATE_TR = "/usr/bin/od", "/usr/bin/tr"  # the name's bytes as hex, compared whole


def hooks_text(hook: str, script: Path) -> str:
    """hooks.json of the call's own home: one named hook whose PreToolUse handler runs the gate for every tool."""
    handler = {"type": "command", "command": f"{GATE_SHELL} {shlex.quote(str(script))}", "timeout": 30}
    return json.dumps({hook: {"PreToolUse": [{"matcher": "*", "hooks": [handler]}]}}, indent=2) + "\n"


TRANSCRIPT_ROOTS = (".gemini/antigravity-cli/brain", ".gemini/antigravity/brain")
TRANSCRIPT_FULL = ".system_generated/logs/transcript_full.jsonl"


def full_record(home: Path, conversation_id: str | None) -> tuple[str | None, str]:
    """agy's full record of the conversation under the call's HOME: (its text, "") or (None, why it was not read).
    Never raises."""
    if not isinstance(conversation_id, str) or not conversation_id or "/" in conversation_id \
            or conversation_id in (".", ".."):
        return None, "the call's output names no usable conversation id"
    found = [path for path in (Path(home, root, conversation_id, TRANSCRIPT_FULL) for root in TRANSCRIPT_ROOTS)
             if path.is_file()]
    if not found:
        return None, "agy's full record of the call was not found"
    try:
        return found[0].read_text(encoding="utf-8", errors="surrogateescape"), ""
    except OSError as exc:
        return None, f"agy's full record could not be read: {exc}"
