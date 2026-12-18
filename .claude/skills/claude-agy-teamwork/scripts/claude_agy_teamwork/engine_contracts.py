"""Public engine result, executor contracts and boundary error."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional


from claude_agy_teamwork.round_state import FinishResult, AuditExecutionResult, FindingArbiterResult


class EngineExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class AgyExecutionResult:
    finish: Optional[FinishResult]
    conversation_id: str


ConversationObserver = Callable[[str], None]


AgyExecutor = Callable[
    [str, str, Path, Optional[str], ConversationObserver], AgyExecutionResult
]


AuditExecutor = Callable[[Path, str, str], AuditExecutionResult | dict[str, Any]]


ArbiterExecutor = Callable[
    ..., FindingArbiterResult
]


Projector = Callable[[Path, Path, tuple[str, ...]], Path]
