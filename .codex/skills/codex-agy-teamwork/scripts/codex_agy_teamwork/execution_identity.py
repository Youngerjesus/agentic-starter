"""Execution identity, serialized closure contracts and numeric policies."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Optional, Protocol


EXECUTION_UNIT_BACKEND_VERSION = "posix-process-observer-v1"
EXECUTION_UNIT_RECEIPT_SCHEMA = "agy-execution-unit-closure-v1"
EXECUTION_UNIT_REGISTRY_SCHEMA = "agy-execution-unit-registry-v1"
EXECUTION_UNIT_CLOSURE_BOUND_SECONDS = 7.0
EXECUTION_UNIT_ABANDONMENT_SCHEMA = "agy-execution-unit-abandonment-v1"


class ExecutionUnitError(RuntimeError):
    """Execution-unit ownership or observation could not be proven."""


@dataclass(frozen=True, order=True)
class ProcessIdentity:
    pid: int
    os_start_identity: str

    def __post_init__(self) -> None:
        if isinstance(self.pid, bool) or not isinstance(self.pid, int) or self.pid <= 0:
            raise ValueError("process pid must be a positive integer")
        if not isinstance(self.os_start_identity, str) or not self.os_start_identity.strip():
            raise ValueError("process start token must be non-empty")

    def to_dict(self) -> dict[str, object]:
        return {"pid": self.pid, "os_start_identity": self.os_start_identity}

    @classmethod
    def from_dict(cls, value: object) -> "ProcessIdentity":
        if not isinstance(value, dict) or set(value) != {"pid", "os_start_identity"}:
            raise ValueError("process identity is malformed")
        return cls(pid=value["pid"], os_start_identity=value["os_start_identity"])


@dataclass(frozen=True)
class ProcessRecord:
    identity: ProcessIdentity
    ppid: int
    pgid: int
    cwd: Optional[str]
    uid: Optional[int] = None
    start_epoch_seconds: Optional[float] = None


class ProcessObserver(Protocol):
    backend: str
    version: str

    def snapshot(
        self, *, deadline: Optional[float] = None
    ) -> tuple[ProcessRecord, ...]: ...

    def identity_for_pid(
        self, pid: int, *, deadline: Optional[float] = None
    ) -> Optional[ProcessIdentity]: ...


@dataclass(frozen=True)
class ExecutionUnitClosureReceipt:
    schema_version: str
    unit_id: str
    quarantine_path: str
    direct_identity: Optional[ProcessIdentity]
    observed_owned_identities: tuple[ProcessIdentity, ...]
    observed_owned_count: int
    signal_stages: tuple[dict[str, object], ...]
    observer_errors: tuple[str, ...]
    unresolved_identities: tuple[ProcessIdentity, ...]
    consecutive_empty_evidence: tuple[dict[str, object], ...]
    quiescent: bool
    backend: str
    backend_version: str
    registry_path: str

    def to_dict(self) -> dict[str, object]:
        value = asdict(self)
        value["direct_identity"] = (
            self.direct_identity.to_dict() if self.direct_identity is not None else None
        )
        value["observed_owned_identities"] = [
            identity.to_dict() for identity in self.observed_owned_identities
        ]
        value["unresolved_identities"] = [
            identity.to_dict() for identity in self.unresolved_identities
        ]
        value["signal_stages"] = [dict(item) for item in self.signal_stages]
        value["observer_errors"] = list(self.observer_errors)
        value["consecutive_empty_evidence"] = [
            dict(item) for item in self.consecutive_empty_evidence
        ]
        return value

    @classmethod
    def from_dict(cls, value: object) -> "ExecutionUnitClosureReceipt":
        if not isinstance(value, dict):
            raise ValueError("execution-unit receipt must be an object")
        expected = {
            "schema_version", "unit_id", "quarantine_path", "direct_identity",
            "observed_owned_identities", "observed_owned_count", "signal_stages",
            "observer_errors", "unresolved_identities", "consecutive_empty_evidence",
            "quiescent", "backend", "backend_version", "registry_path",
        }
        if set(value) != expected:
            raise ValueError("execution-unit receipt schema fields are invalid")
        parsed = dict(value)
        parsed["direct_identity"] = (
            ProcessIdentity.from_dict(parsed["direct_identity"])
            if parsed.get("direct_identity") is not None
            else None
        )
        parsed["observed_owned_identities"] = tuple(
            ProcessIdentity.from_dict(item)
            for item in parsed.get("observed_owned_identities", [])
        )
        parsed["unresolved_identities"] = tuple(
            ProcessIdentity.from_dict(item)
            for item in parsed.get("unresolved_identities", [])
        )
        parsed["signal_stages"] = tuple(parsed.get("signal_stages", []))
        parsed["observer_errors"] = tuple(parsed.get("observer_errors", []))
        parsed["consecutive_empty_evidence"] = tuple(
            parsed.get("consecutive_empty_evidence", [])
        )
        receipt = cls(**parsed)
        if receipt.schema_version != EXECUTION_UNIT_RECEIPT_SCHEMA:
            raise ValueError("execution-unit receipt schema is unsupported")
        if (
            not isinstance(receipt.unit_id, str)
            or not receipt.unit_id.strip()
            or not isinstance(receipt.quarantine_path, str)
            or not receipt.quarantine_path.strip()
            or not Path(receipt.quarantine_path).is_absolute()
        ):
            raise ValueError("execution-unit receipt binding is invalid")
        if (
            not isinstance(receipt.backend, str)
            or not receipt.backend.strip()
            or not isinstance(receipt.backend_version, str)
            or not receipt.backend_version.strip()
            or not isinstance(receipt.registry_path, str)
            or not receipt.registry_path.strip()
            or not Path(receipt.registry_path).is_absolute()
        ):
            raise ValueError("execution-unit receipt identity/backend is invalid")
        if (
            isinstance(receipt.observed_owned_count, bool)
            or not isinstance(receipt.observed_owned_count, int)
            or receipt.observed_owned_count < 0
            or receipt.observed_owned_count != len(receipt.observed_owned_identities)
        ):
            raise ValueError("execution-unit owned count is inconsistent")
        if (
            len(set(receipt.observed_owned_identities)) != len(receipt.observed_owned_identities)
            or (
                receipt.direct_identity is not None
                and receipt.direct_identity not in receipt.observed_owned_identities
            )
            or any(item not in receipt.observed_owned_identities for item in receipt.unresolved_identities)
            or not isinstance(receipt.quiescent, bool)
            or any(not isinstance(item, str) or not item for item in receipt.observer_errors)
            or any(not isinstance(item, dict) for item in receipt.signal_stages)
        ):
            raise ValueError("execution-unit receipt ownership semantics are invalid")
        if receipt.quiescent and (
            receipt.direct_identity is None
            or receipt.observer_errors
            or receipt.unresolved_identities
            or len(receipt.consecutive_empty_evidence) != 2
        ):
            raise ValueError("execution-unit quiescence proof is inconsistent")
        if receipt.quiescent:
            observations = receipt.consecutive_empty_evidence
            for ordinal, item in enumerate(observations, 1):
                if set(item) != {"ordinal", "observed_at", "live_owned_count"}:
                    raise ValueError("execution-unit empty evidence is malformed")
                when = item["observed_at"]
                if (
                    item["ordinal"] != ordinal
                    or item["live_owned_count"] != 0
                    or isinstance(when, bool)
                    or not isinstance(when, (int, float))
                    or not math.isfinite(float(when))
                ):
                    raise ValueError("execution-unit empty evidence is inconsistent")
            if float(observations[1]["observed_at"]) - float(observations[0]["observed_at"]) < 0.25:
                raise ValueError("execution-unit empty evidence interval is too short")
        return receipt


@dataclass(frozen=True)
class AbandonedExecutionReceiptRef:
    path: str
    digest: str


@dataclass(frozen=True)
class ActiveProviderRegistry:
    path: str
    digest: str
    unit_id: str
    direct_identity: ProcessIdentity
