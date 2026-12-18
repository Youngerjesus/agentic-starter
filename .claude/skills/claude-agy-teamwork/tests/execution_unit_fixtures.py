"""Canonical durable execution-unit evidence for transaction tests."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path


def attach_quiescent_execution_unit(writer, round_number: int, receipt):
    """Bind a synthetic Agy receipt to exact durable round evidence."""
    capsule = writer.load(round_number)
    evidence = writer.path_for(round_number).parent / "evidence"
    evidence.mkdir(parents=True, exist_ok=True)
    closure_path = evidence / "execution-unit-closure.json"
    closure = {
        "schema_version": "agy-execution-unit-closure-v1",
        "unit_id": capsule.correlation_id,
        "quarantine_path": str(Path(capsule.quarantine_path).resolve()),
        "direct_identity": {
            "pid": receipt.parent.pid,
            "os_start_identity": receipt.parent.start_identity,
        },
        "observed_owned_identities": [
            {
                "pid": receipt.parent.pid,
                "os_start_identity": receipt.parent.start_identity,
            }
        ],
        "observed_owned_count": 1,
        "signal_stages": [],
        "observer_errors": [],
        "unresolved_identities": [],
        "consecutive_empty_evidence": [
            {"ordinal": 1, "observed_at": 1.0, "live_owned_count": 0},
            {"ordinal": 2, "observed_at": 1.25, "live_owned_count": 0},
        ],
        "quiescent": True,
        "backend": "test-observer",
        "backend_version": "posix-process-observer-v1",
        "registry_path": str((evidence / "execution-unit-registry.json").resolve()),
    }
    raw = (
        json.dumps(closure, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    closure_path.write_bytes(raw)
    return replace(
        receipt,
        artifact_refs=[*receipt.artifact_refs, str(closure_path.resolve())],
        execution_unit_closure=closure,
        execution_unit_closure_sha256=hashlib.sha256(raw).hexdigest(),
    )


class DirectProcessObserver:
    """Observe only the real direct children launched by semantic test providers.

    These providers do not launch descendants. OS descendant discovery belongs
    to lifecycle tests; absence here still requires each real child to exit.
    """

    backend = "test-direct-process"
    version = "posix-process-observer-v1"

    def __init__(self):
        self.processes = {}
        self.records = {}
        self.now = 0.0

    def bind(self, process, quarantine_path):
        import os
        from claude_agy_teamwork.execution_unit import ProcessIdentity, ProcessRecord

        self.processes[process.pid] = process
        self.records[process.pid] = ProcessRecord(
            ProcessIdentity(process.pid, f"direct-child-{len(self.records)}"),
            ppid=os.getpid(), pgid=process.pid, cwd=str(quarantine_path),
        )

    def inspect_pid(self, pid, *, deadline=None):
        # Attachment observes the launch identity even for an already exited child.
        return self.records.get(pid)

    def snapshot(self, *, deadline=None):
        return tuple(
            self.records[pid] for pid, process in self.processes.items()
            if process.poll() is None
        )

    def identity_for_pid(self, pid, *, deadline=None):
        process = self.processes.get(pid)
        return (
            self.records[pid].identity
            if process is not None and process.poll() is None else None
        )

    def clock(self):
        return self.now

    def sleep(self, duration):
        self.now += duration
