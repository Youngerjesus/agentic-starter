"""Conservative currentness checks for observations delivered after the original ACK."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from claude_agy_teamwork.security import is_runtime_cache_artifact


def require_finish_candidate_current(workspace: Path, ack_time: str | None):
    """A late digest cannot bless a file created, removed, or changed after its ACK.

    Both mtime and ctime matter: restoring mtime cannot restore inode change time.
    Directory metadata accounts for removed entries. Missing/ambiguous timestamps
    remain a hold rather than being presented as an observation at finish time.
    """
    if not ack_time:
        return 'finish candidate binding lacks original ACK time'
    try:
        ack = datetime.fromisoformat(ack_time.replace('Z', '+00:00'))
        if ack.tzinfo is None or ack > datetime.now(timezone.utc):
            return 'finish candidate binding has ambiguous original ACK clock'
        boundary_ns = int(ack.timestamp() * 1_000_000_000)
        for path in (workspace, *workspace.rglob('*')):
            if is_runtime_cache_artifact(path):
                continue
            metadata = path.lstat()
            if metadata.st_mtime_ns > boundary_ns or metadata.st_ctime_ns > boundary_ns:
                return 'finish candidate changed after original ACK or timestamp precision cannot establish currentness'
    except (OSError, ValueError, TypeError):
        return 'finish candidate timestamp observation unavailable'
    return None
