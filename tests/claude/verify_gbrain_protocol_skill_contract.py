#!/usr/bin/env python3
from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / ".claude" / "skills" / "gbrain-protocol"
SKILL = SKILL_DIR / "SKILL.md"
REFERENCES = [
    "cli-and-mcp.md",
    "decision-pages.md",
    "page-writing.md",
    "project-task-cards.md",
    "source-path-patterns.md",
]


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def assert_contains(text: str, needle: str, label: str) -> None:
    if needle not in text:
        raise AssertionError(f"{label} missing {needle!r}")


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise AssertionError("gbrain-protocol missing frontmatter start")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise AssertionError("gbrain-protocol missing frontmatter end")
    result: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        result[key.strip()] = value.strip().strip("'\"")
    return result


def assert_skill_shape() -> None:
    text = read(SKILL)
    frontmatter = parse_frontmatter(text)
    if frontmatter.get("name") != "gbrain-protocol":
        raise AssertionError("gbrain-protocol frontmatter name mismatch")
    if not frontmatter.get("description"):
        raise AssertionError("gbrain-protocol frontmatter description missing")


def assert_references_are_one_hop() -> None:
    text = read(SKILL)
    for _, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", text):
        if "://" in target or target.startswith("#"):
            continue
        if not target.startswith("./references/"):
            raise AssertionError(f"local reference must use ./references/: {target}")
        relative = Path(target.removeprefix("./"))
        if len(relative.parts) != 2:
            raise AssertionError(f"local reference must be one hop: {target}")
        if not (SKILL_DIR / relative).is_file():
            raise AssertionError(f"local reference target missing: {target}")


def assert_reference_files_exist() -> None:
    for name in REFERENCES:
        path = SKILL_DIR / "references" / name
        if not path.is_file():
            raise AssertionError(f"missing gbrain-protocol reference: {name}")


def assert_repo_verify_runs_this_contract() -> None:
    verify = read(ROOT / "scripts" / "verify")
    assert_contains(
        verify,
        '"$PYTHON" tests/claude/verify_gbrain_protocol_skill_contract.py',
        "scripts/verify",
    )


def main() -> None:
    assert_skill_shape()
    assert_references_are_one_hop()
    assert_reference_files_exist()
    assert_repo_verify_runs_this_contract()
    print("OK gbrain-protocol skill contract")


if __name__ == "__main__":
    main()
