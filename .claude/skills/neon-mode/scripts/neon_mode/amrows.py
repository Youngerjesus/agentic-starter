"""`scripts/am-rows CONVERSATION_ID`: the number of agent-memory rows written under a conversation or session id, over
all projects, read only (the config's `snapshot.am_rows_command`, AC-004 (b)). Prints one integer; when the store
cannot be read it prints nothing on stdout, says why on stderr and exits 1, so it never looks like 0 rows.

Counted, exactly the four columns of KEY_COLUMNS (`<cli>:<id>` or the bare id): decision_records.writer_session_key
(`am decision record` in an agy shell keeps `agy:<conversation id>` from $ANTIGRAVITY_CONVERSATION_ID),
evidence.session_key, deliveries.session_key and session_loads.session_key.

Not read, because they name the session a row is ABOUT, not one that wrote it: decision_records.source_session_key (the
session the decision was made in; in a live record it equals the writer, in a later extraction the writer is the night
job), analysis_candidates.session_key and memories.scope_key (the transcript the Memory Analyzer read), and the l0_*
tables with every l0_session_id reference (transcripts `am ingest` copied).

A row of `am write`, `am evidence add`, `am link` or `am tag` carries no session of its writer (only the actor name,
default `am-cli`), so it is seen here only when it names the conversation as its `session:` evidence.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Any


def open_store(*, read_only: bool):
    root = Path(os.environ.get("AGENT_MEMORY_SKILL_DIR", ""))
    if not root.is_absolute() or not (root / "agent_memory/__init__.py").is_file():
        raise RuntimeError("set AGENT_MEMORY_SKILL_DIR to an installed Agent Memory skill")
    sys.path.insert(0, str(root))
    from agent_memory import config, db
    return db.connect(config.load_config(), read_only=read_only)


CLIS = ("agy", "claude", "codex")
KEY_COLUMNS = (("decision_records", "writer_session_key"), ("evidence", "session_key"),
               ("deliveries", "session_key"), ("session_loads", "session_key"))


def count_rows(conn: Any, conversation: str) -> int:
    keys = [conversation, *(f"{cli}:{conversation}" for cli in CLIS)]
    marks = ", ".join(["%s"] * len(keys))
    return sum(int(conn.execute(f"SELECT count(*) FROM {table} WHERE {column} IN ({marks})", keys).fetchone()[0])
               for table, column in KEY_COLUMNS)


def main(argv: list[str]) -> int:
    if len(argv) != 1 or not argv[0].strip():
        print("usage: am-rows CONVERSATION_ID", file=sys.stderr)
        return 2
    try:
        with open_store(read_only=True) as conn:
            total = count_rows(conn, argv[0].strip())
    except Exception as exc:  # noqa: BLE001 - any failure is "not read", reported as such
        print(f"agent memory not read: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(total)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
