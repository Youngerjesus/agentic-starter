#!/usr/bin/env python3
"""Verify context-proportional policy contracts for the three core reviewers."""

from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = ROOT / ".codex/agents"

REVIEWERS = {
    "security-reviewer": AGENTS_DIR / "security-reviewer.toml",
    "reviewer": AGENTS_DIR / "reviewer.toml",
    "performance-reviewer": AGENTS_DIR / "performance-reviewer.toml",
}


# These canonical clauses check retained instruction serialization only.
# Independent direct review, rather than this static check, evaluates meaning.
COMMON_CLAUSES = {
    "Treat the accepted requirement intent and current operating context as the review authority.",
    "Calibrate findings for local-only or single-user execution when that is the accepted context.",
    "Do not weaken current accepted behavior, compatibility-sensitive contracts, or required invariants in the name of simplification.",
}

ROLE_CLAUSES = {
    "security-reviewer": {
        "State material assumptions and uncertainty; use NEEDS JUDGMENT in DIFF_SECURITY_REVIEW_V1, and use only the existing typed status and requirement_impact contracts in PRE_PLAN_EVALUATION_CONTRACT_REVIEW_V1 when missing context could change the finding or remediation.",
        "Local-only or single-user execution does not make real external inputs trusted; files, API responses, repositories, browser input, and shell-bound values can remain security risks when they cross an actual boundary."
    },
    "reviewer": {
        "State material assumptions and uncertainty; use NEEDS JUDGMENT when missing context could change the finding or remediation.",
    },
    "performance-reviewer": {
        "State material assumptions and uncertainty; use NEEDS JUDGMENT when missing context could change the finding or remediation.",
    },
}


def read_instructions(name: str, path: Path) -> str:
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AssertionError(f"{name}: missing reviewer config {path.relative_to(ROOT)}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise AssertionError(f"{name}: reviewer config is not valid TOML: {exc}") from exc

    instructions = document.get("developer_instructions")
    if not isinstance(instructions, str) or not instructions.strip():
        raise AssertionError(f"{name}: developer_instructions must be a non-empty string")
    return instructions




def assert_policy_contract(name: str, instructions: str) -> None:
    required = COMMON_CLAUSES | ROLE_CLAUSES[name]
    missing = sorted(clause for clause in required if clause not in instructions)
    if missing:
        rendered = "\n  - ".join(missing)
        raise AssertionError(
            f"{name}: missing canonical policy clauses:\n  - {rendered}"
        )


def main() -> int:
    for name, path in REVIEWERS.items():
        assert_policy_contract(name, read_instructions(name, path))
    print("context-proportional reviewer policy verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
