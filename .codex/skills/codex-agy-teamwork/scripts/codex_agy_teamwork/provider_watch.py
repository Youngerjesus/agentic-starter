"""Deterministic, read-only provider watch that returns on the first material event.

The Task Orchestrator runs ``watch`` as a background shell command and is woken
by its completion. It replaces the LLM Watchdog: it never mutates Harness
state, signals a process, or resumes work; it only reports what it observed.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path
from typing import Any, Callable, Optional

from codex_agy_teamwork.execution_identity import ProcessIdentity

PARTIAL_STREAM = "agy.stdout.partial.ndjson"
FINAL_STREAM = "agy.stdout.ndjson"


def _read_json(path: Path) -> Optional[dict]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _latest_attempt(evidence_root: Path) -> Optional[Path]:
    if not evidence_root.is_dir():
        return None
    attempts = [path for path in evidence_root.iterdir()
                if path.name.startswith("work-") and path.is_dir() and not path.is_symlink()]
    if not attempts:
        return None
    return max(attempts, key=lambda path: (path.stat().st_mtime, path.name))


def _stream_tail(attempt: Path) -> tuple[int, Optional[str], bool]:
    """Size, last record event and whether a parse error was seen (tail only)."""
    for name in (FINAL_STREAM, PARTIAL_STREAM):
        path = attempt / name
        if path.is_file() and not path.is_symlink():
            try:
                size = path.stat().st_size
                with path.open("rb") as handle:
                    handle.seek(max(0, size - 65536))
                    lines = handle.read(65536).decode("utf-8", errors="replace").splitlines()
            except OSError:
                continue  # The partial stream is removed once the final one exists.
            event, parse_error = None, False
            for line in reversed(lines[1:] if size > 65536 else lines):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    parse_error = True
                    continue
                if isinstance(record, dict):
                    event = record.get("event") or (record.get("step_update") or {}).get("step_type")
                break
            return size, event, parse_error
    return 0, None, False


def observe(engine, task_id: str, observer) -> dict[str, Any]:
    """One read-only snapshot of round state and the latest provider attempt."""
    state = engine._status_unchecked(task_id)
    operation = state.active_operation if state is not None else None
    snapshot: dict[str, Any] = {
        "phase": state.phase if state is not None else None,
        "round_number": state.round_number if state is not None else None,
        "revision": state.revision if state is not None else None,
        "active_operation": ({"kind": operation.kind, "status": operation.status}
                             if operation is not None else None),
        "safety_warning": engine._config(task_id).get("safety_warning") is not None,
        "attempt": None,
    }
    attempt = _latest_attempt(engine._task_dir(task_id) / "provider-evidence")
    if attempt is None:
        return snapshot
    registry = _read_json(attempt / "execution-unit" / "execution-unit-registry.json") or {}
    outcome = _read_json(attempt / "outcome.json") or {}
    live = None
    if registry.get("state") == "ACTIVE":
        live = False
        for row in registry.get("owned_identities") or ():
            try:
                identity = ProcessIdentity.from_dict(
                    {"pid": row.get("pid"), "os_start_identity": row.get("os_start_identity")})
            except (AttributeError, TypeError, ValueError):
                continue
            try:
                if observer.identity_for_pid(identity.pid) == identity:
                    live = True
                    break
            except Exception:
                live = None  # Unobservable: never reported as dead.
                break
    size, event, parse_error = _stream_tail(attempt)
    snapshot["attempt"] = {
        "path": str(attempt),
        "registry_state": registry.get("state"),
        "abandoned": (attempt / "execution-unit" / "execution-unit-abandonment.json").is_file(),
        "owned_process_live": live,
        "settled": outcome.get("settled"),
        "finish": outcome.get("finish") is not None,
        "finish_observed": isinstance(outcome.get("finish_observation"), dict)
                            and bool(outcome.get("finish_observation")),
        "recovery_of": list(outcome.get("recovery_of") or ()),
        "stream_bytes": size,
        "last_event": event,
        "stream_parse_error": parse_error,
    }
    return snapshot


def _lifecycle(snapshot: dict) -> tuple:
    attempt = snapshot.get("attempt") or {}
    return (snapshot.get("phase"), snapshot.get("round_number"), snapshot.get("revision"),
            json.dumps(snapshot.get("active_operation"), sort_keys=True), snapshot.get("safety_warning"),
            attempt.get("path"), attempt.get("registry_state"), attempt.get("abandoned"),
            attempt.get("settled"), attempt.get("finish"), attempt.get("finish_observed"))


def _classify(previous: dict, current: dict, dead_streak: int) -> Optional[str]:
    attempt = current.get("attempt") or {}
    before = previous.get("attempt") or {}
    if attempt.get("finish_observed") and not before.get("finish_observed"):
        return "FINISH_OBSERVED"
    if attempt.get("stream_parse_error") and not before.get("stream_parse_error"):
        return "STREAM_PARSE_ERROR"
    if dead_streak >= 2:
        return "PROVIDER_DEAD"
    if _lifecycle(previous) != _lifecycle(current):
        return "TRANSITION"
    return None


def watch(engine, task_id: str, *, observer, interval_seconds: float = 15.0,
          no_progress_seconds: float = 600.0, no_progress_reported: bool = False,
          max_seconds: Optional[float] = None, start_grace_seconds: float = 0.0,
          clock: Callable[[], float] = time.monotonic,
          sleep: Callable[[float], None] = time.sleep) -> dict[str, Any]:
    """Block until a material event and return it; never mutates Harness state.

    Events: IDLE (no live provider round to watch), FINISH_OBSERVED,
    STREAM_PARSE_ERROR, PROVIDER_DEAD (ACTIVE unit whose recorded processes are
    gone on two consecutive observations: the harness parent died),
    TRANSITION (phase/operation/registry/outcome lifecycle change), NO_PROGRESS
    (once per episode unless ``no_progress_reported``), TIMEOUT.
    Stream growth alone is liveness, not progress, and never ends the watch.
    """
    if not math.isfinite(interval_seconds) or not 0 < interval_seconds <= 60:
        raise ValueError("interval_seconds must be finite and greater than 0, at most 60")
    started = clock()

    def provider_round(snapshot: dict) -> bool:
        attempt = snapshot.get("attempt") or {}
        return ((attempt.get("registry_state") == "ACTIVE" and not attempt.get("abandoned"))
                or (snapshot.get("active_operation") or {}).get("status") == "RUNNING")

    first = observe(engine, task_id, observer)
    # A watch launched alongside run/resume/repair may start before the provider.
    while not provider_round(first) or first.get("phase") != "PRODUCING":
        if first.get("phase") not in (None, "PRODUCING"):
            return {"event": "IDLE", "snapshot": first}
        if clock() - started >= start_grace_seconds:
            return {"event": "IDLE", "snapshot": first}
        sleep(min(interval_seconds, 5.0))
        first = observe(engine, task_id, observer)
    previous, episode_start, dead_streak = first, clock(), 0
    while True:
        sleep(interval_seconds)
        current = observe(engine, task_id, observer)
        attempt = current.get("attempt") or {}
        dead = (attempt.get("registry_state") == "ACTIVE" and not attempt.get("abandoned")
                and attempt.get("owned_process_live") is False)
        dead_streak = dead_streak + 1 if dead else 0
        event = _classify(previous, current, dead_streak)
        if event is not None:
            return {"event": event, "snapshot": current, "previous": previous,
                    "elapsed_seconds": round(clock() - started, 1)}
        if not no_progress_reported and clock() - episode_start >= no_progress_seconds:
            return {"event": "NO_PROGRESS", "snapshot": current,
                    "no_progress_seconds": round(clock() - episode_start, 1)}
        if max_seconds is not None and clock() - started >= max_seconds:
            return {"event": "TIMEOUT", "snapshot": current}
        previous = current
