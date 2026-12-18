"""The Neon prompt (AC-002 (가), AC-004, AC-010).

The first message of a conversation = the fixed role-boundary preamble + every skill text of the steps file, whole
+ the step's reference files, whole + (when a retry opens a new conversation) the owner answers and Root decisions
saved earlier in the run + this call's materials. A later message of the same conversation (`-r`) = the step header
+ the step's references not yet sent in that conversation + the materials: the skill text is already in it.
Materials are only the AC-010 kinds; a repo-path material sends the path, never a file's content.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import PACKAGE_DIR
from .steps import Section, Steps

PREAMBLE = (PACKAGE_DIR / "preamble.md").read_text(encoding="utf-8")
REPLAYED = ("owner-answer", "root-decision")


@dataclass(frozen=True)
class Material:
    kind: str
    origin: str  # the path the caller named
    saved: str  # the copy kept in the run folder ("" for repo-path)

    def text(self) -> str:
        return self.origin if self.kind == "repo-path" else Path(self.saved).read_text(encoding="utf-8")


def _block(title: str, body: str) -> str:
    return f"=== {title} ===\n{body}\n=== end {title.split(':')[0]} ===\n"


def visible(text: str) -> str:
    """Characters agy drops from a prompt (measured on agy 2026-11-26: format, control and unassigned characters such
    as U+FEFF and U+200B; it keeps the whitespace controls) written as "<U+FEFF>". Dropped silently they would make
    the recorded message differ from the sent one, and the truncation check would fail the call."""
    return "".join(
        f"<U+{ord(c):04X}>" if c not in "\t\n\x0b\x0c\r\x85" and unicodedata.category(c) in ("Cc", "Cf", "Cn") else c
        for c in text)


def assemble(steps: Steps, section: Section, materials: list[Material], repo: Path, first: bool,
             refs_sent: set[str], replay: list[Material]) -> tuple[str, list[str]]:
    """(the message, the reference paths it carries)."""
    parts = []
    if first:
        parts.append(PREAMBLE)
        for source in steps.sources:
            parts.append(_block(f"skill text: {source}", (repo / source).read_text(encoding="utf-8")))
    parts.append(f"=== STEP: {section.step} (section {section.id}; output: {section.output}) ===\n")
    refs = [r for r in section.references if first or r not in refs_sent]
    for ref in refs:
        parts.append(_block(f"reference: {ref}", (repo / ref).read_text(encoding="utf-8")))
    if first and replay:
        parts.append("=== The owner answers and Root decisions given earlier in this run, in order ===\n")
        for item in replay:
            parts.append(_block(f"replayed {item.kind}: {item.origin}", item.text()))
    for item in materials:
        parts.append(_block(f"material {item.kind}: {item.origin}", item.text()))
    return visible("\n".join(parts)), refs
