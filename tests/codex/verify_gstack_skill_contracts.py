#!/usr/bin/env python3
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]

SKILLS = [
    "benchmark",
    "devex-review",
    "plan-devex-review",
    "plan-ux-review",
    "ux-review",
]


def read(relative_path: str) -> str:
    return (ROOT / relative_path).read_text(encoding="utf-8")


def assert_contains(text: str, needle: str, label: str) -> None:
    if needle not in text:
        raise AssertionError(f"{label} missing {needle!r}")


def assert_not_contains(text: str, needle: str, label: str) -> None:
    if needle in text:
        raise AssertionError(f"{label} still contains {needle!r}")


def assert_skill_frontmatter() -> None:
    for skill in SKILLS:
        text = read(f".codex/skills/{skill}/SKILL.md")
        if not text.startswith("---\n"):
            raise AssertionError(f"{skill} missing frontmatter start")
        end = text.find("\n---\n", 4)
        if end == -1:
            raise AssertionError(f"{skill} missing frontmatter end")
        frontmatter = text[4:end]
        assert_contains(frontmatter, f"name: {skill}", skill)
        assert_contains(frontmatter, "description: ", skill)


def assert_references_exist() -> None:
    required = [
        ".codex/skills/devex-review/references/review-sections.md",
        ".codex/skills/devex-review/references/dx-hall-of-fame.md",
        ".codex/skills/plan-devex-review/references/review-sections.md",
        ".codex/skills/plan-devex-review/references/dx-hall-of-fame.md",
        ".codex/skills/plan-ux-review/references/review-sections.md",
        ".codex/skills/ux-review/references/review-sections.md",
    ]
    for relative_path in required:
        if not (ROOT / relative_path).is_file():
            raise AssertionError(f"missing required skill asset: {relative_path}")


def assert_no_machine_specific_paths() -> None:
    for skill in SKILLS:
        skill_dir = ROOT / ".codex" / "skills" / skill
        for path in iter_installable_skill_files(skill_dir):
            text = path.read_text(encoding="utf-8")
            assert_not_contains(text, "/Users/", str(path))
            assert_not_contains(text, "Downloads/projects/gstack", str(path))
            assert_not_contains(text, ".claude/skills", str(path))
            assert_not_contains(text, "Claude Code (local)", str(path))
            assert_not_contains(text, "tag:claude", str(path))


def assert_skill_local_references_are_one_hop(skill: str) -> None:
    skill_dir = ROOT / ".codex" / "skills" / skill
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    for label, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", text):
        if "://" in target or target.startswith("#"):
            continue
        if not target.startswith("./references/"):
            raise AssertionError(f"{skill} local reference {label!r} must be one-hop ./references path, got {target}")
        relative = Path(target.removeprefix("./"))
        if len(relative.parts) != 2:
            raise AssertionError(f"{skill} local reference {target} must not be deeper than one hop")
        if not (skill_dir / relative).is_file():
            raise AssertionError(f"{skill} local reference target does not exist: {target}")


def iter_installable_skill_files(skill_dir: Path) -> list[Path]:
    files = []
    for path in skill_dir.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(skill_dir)
        if relative.parts and relative.parts[0] == "skillopt":
            continue
        if relative == Path("proposed.md"):
            continue
        files.append(path)
    return sorted(files)


def assert_review_skill_references_are_one_hop() -> None:
    for skill in ["plan-devex-review", "devex-review", "plan-ux-review", "ux-review"]:
        assert_skill_local_references_are_one_hop(skill)




def assert_repo_verify_runs_this_contract() -> None:
    verify = read("scripts/verify")
    assert_contains(verify, '"$PYTHON" tests/codex/verify_gstack_skill_contracts.py', "scripts/verify")


def main() -> None:
    assert_skill_frontmatter()
    assert_references_exist()
    assert_no_machine_specific_paths()
    assert_review_skill_references_are_one_hop()
    assert_repo_verify_runs_this_contract()


if __name__ == "__main__":
    main()
