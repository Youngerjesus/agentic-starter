"""Validate the step registry used to finish and audit historical requirement 038 runs."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[4]
NEON = REPO / ".claude" / "skills" / "neon-mode"
STEPS_DIR = NEON / "steps"

TARGET_SKILLS = [
    "requirement-clarifier",
    "grill-me",
    "problem-solution-fit",
    "solution-refiner",
    "architecture",
    "system-design",
    "ai-agent-system-design",
    "brainstorm",
    "root-cause-solution",
    "scenario-brake",
    "requirement-stress-questioner",
    "performance-engineering",
    "systematic-debugging",
]
QUESTION_SKILLS = ["grill-me", "requirement-stress-questioner", "requirement-clarifier"]
# hierarchical skill -> (actor name, id prefix of actor-performed rows)
HIERARCHICAL = {
    "systematic-debugging": ("debug-parent-orchestrator", "parent-"),
    "performance-engineering": ("performance-root", "search-root-"),
}
CLASSES = {"main_author", "helper", "hands_on", "owner_dialogue"}
KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
# A row "names question generation" when it is main_author, its step or id contains the word
# "question", its output contains "question" too, and its output does not start with "relay"
# (relaying is owner dialogue, not writing the questions).
QUESTION_WORD = re.compile(r"question", re.IGNORECASE)


def _steps_path(skill: str) -> Path:
    return STEPS_DIR / f"{skill}.yaml"


def _load_steps(skill: str) -> dict:
    path = _steps_path(skill)
    if not path.is_file():
        pytest.fail(f"missing steps file: {path.relative_to(REPO)}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_steps_file_set_is_fixed():
    stems = {p.stem for p in STEPS_DIR.glob("*.yaml")}
    assert stems == set(TARGET_SKILLS), (
        f"missing: {sorted(set(TARGET_SKILLS) - stems)}; extra: {sorted(stems - set(TARGET_SKILLS))}"
    )


@pytest.mark.parametrize("skill", TARGET_SKILLS)
def test_steps_file_schema(skill):
    data = _load_steps(skill)
    assert isinstance(data, dict) and set(data) == {"skill", "sources", "final_steps", "sections"}, (
        f"{skill}: top keys must be exactly skill, sources, final_steps, sections"
    )
    assert data["skill"] == skill
    sources = data["sources"]
    assert isinstance(sources, list) and sources, f"{skill}: sources must be a non-empty list"
    assert f".claude/skills/{skill}/SKILL.md" in sources
    for src in sources:
        assert (REPO / src).is_file(), f"{skill}: source path does not exist: {src}"
    sections = data["sections"]
    assert isinstance(sections, list) and sections, f"{skill}: sections must be a non-empty list"
    ids: list[str] = []
    steps: list[str] = []
    for row in sections:
        assert isinstance(row, dict), f"{skill}: section row is not a mapping: {row!r}"
        rid = row.get("id")
        assert isinstance(rid, str) and KEBAB.match(rid), f"{skill}: bad id {rid!r}"
        ids.append(rid)
        assert row.get("class") in CLASSES, f"{skill}/{rid}: bad class {row.get('class')!r}"
        assert isinstance(row.get("output"), str) and row["output"].strip(), f"{skill}/{rid}: empty output"
        if row["class"] == "main_author":
            assert set(row) == {"id", "class", "output", "step", "references"}, f"{skill}/{rid}: keys {sorted(row)}"
            step = row["step"]
            assert isinstance(step, str) and KEBAB.match(step), f"{skill}/{rid}: bad step {step!r}"
            steps.append(step)
            refs = row["references"]
            assert isinstance(refs, list), f"{skill}/{rid}: references must be a list"
            for ref in refs:
                assert isinstance(ref, str) and (REPO / ref).is_file(), f"{skill}/{rid}: reference missing: {ref}"
        else:
            assert set(row) == {"id", "class", "output"}, f"{skill}/{rid}: non-main_author row keys {sorted(row)}"
    assert len(ids) == len(set(ids)), f"{skill}: duplicate ids {sorted({i for i in ids if ids.count(i) > 1})}"
    assert len(steps) == len(set(steps)), f"{skill}: duplicate steps {sorted({s for s in steps if steps.count(s) > 1})}"
    assert steps, f"{skill}: no main_author rows"
    final = data["final_steps"]
    assert final and len(set(final)) == len(final) and set(final) <= set(steps), f"{skill}: final_steps {final}"
    assert final == FINAL_STEPS[skill]


# The steps that write each skill's final owner-facing output first, then the gates that may end the skill early.
FINAL_STEPS = {
    "ai-agent-system-design": ["synthesis-and-answer", "route-choice"],
    "architecture": ["write-adr-or-evaluation", "route-choice"],
    "brainstorm": ["capture", "route-check"],
    "grill-me": ["handoff-review-handling", "route-next-skill"],
    "performance-engineering": ["conclude-report"],
    "problem-solution-fit": ["user-facing-output"],
    "requirement-clarifier": ["requirement-report"],
    "requirement-stress-questioner": ["recommend-next-step"],
    "root-cause-solution": ["final-report", "route-check", "evidence-gate"],
    "scenario-brake": ["verdict-report", "route-check"],
    "solution-refiner": ["user-synthesis"],
    "system-design": ["write-design", "route-choice"],
    "systematic-debugging": ["final-response"],
}


@pytest.mark.parametrize("skill", QUESTION_SKILLS)
def test_question_skills_have_question_generation_row(skill):
    rows = [r for r in _load_steps(skill)["sections"] if r.get("class") == "main_author"]
    hits = [
        r["id"]
        for r in rows
        if (QUESTION_WORD.search(r.get("step", "")) or QUESTION_WORD.search(r["id"]))
        and QUESTION_WORD.search(r.get("output", ""))
        and not r.get("output", "").lstrip().lower().startswith("relay")
    ]
    assert hits, f"{skill}: no main_author row naming question generation in step/id and output"


@pytest.mark.parametrize("skill", sorted(HIERARCHICAL))
def test_hierarchical_skills_include_actor(skill):
    actor, prefix = HIERARCHICAL[skill]
    data = _load_steps(skill)
    assert f".claude/agents/{actor}.md" in data["sources"]
    actor_rows = [r for r in data["sections"] if r["class"] == "main_author" and r["id"].startswith(prefix)]
    assert actor_rows, f"{skill}: no main_author row with actor prefix {prefix!r}"
