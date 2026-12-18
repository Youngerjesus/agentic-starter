#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / ".claude" / "skills" / "requirement-stress-questioner"
SKILL = SKILL_DIR / "SKILL.md"


def read(path: Path) -> str:
    if not path.is_file():
        raise AssertionError(f"missing file: {path}")
    return path.read_text(encoding="utf-8")


def assert_contains(text: str, needle: str, label: str) -> None:
    if needle not in text:
        raise AssertionError(f"{label} missing {needle!r}")


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise AssertionError("requirement-stress-questioner missing frontmatter start")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise AssertionError("requirement-stress-questioner missing frontmatter end")
    result: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        result[key.strip()] = value.strip().strip("'\"")
    return result


def assert_skill_shape(text: str) -> None:
    frontmatter = parse_frontmatter(text)
    if frontmatter.get("name") != "requirement-stress-questioner":
        raise AssertionError("frontmatter name mismatch")
    if not frontmatter.get("description"):
        raise AssertionError("frontmatter description missing")


def assert_repo_verify_runs_this_contract() -> None:
    verify = read(ROOT / "scripts" / "verify")
    assert_contains(
        verify,
        '"$PYTHON" tests/claude/verify_requirement_stress_questioner_skill_contract.py',
        "scripts/verify",
    )
    assert_contains(
        verify,
        '"$PYTHON" tests/claude/verify_requirement_stress_questioner_output_validator.py',
        "scripts/verify",
    )


def main() -> None:
    text = read(SKILL)
    assert_skill_shape(text)
    assert_repo_verify_runs_this_contract()
    print("OK requirement-stress-questioner skill contract")


if __name__ == "__main__":
    main()
