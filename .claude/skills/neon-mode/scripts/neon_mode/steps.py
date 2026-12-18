"""The steps files (plan section 3 U1): `steps/<skill>.yaml` =
    skill: <name>
    sources: [<repo path of SKILL.md>, <repo path of a hierarchical actor md>, ...]
    final_steps: [<step name>, ...]  # the main_author steps that write the skill's final owner-facing output, or end it
                                     # early (a route or evidence gate): `neon finish` wants one of them called
    sections:
      - id: <section id>
        class: main_author | helper | hands_on | owner_dialogue
        output: <what the section produces>
        step: <step name>            # main_author only
        references: [<repo path>]    # main_author only (may be empty)
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from . import REPO, SKILL_DIR
from .runtime import NeonError

CLASSES = ("main_author", "helper", "hands_on", "owner_dialogue")


@dataclass(frozen=True)
class Section:
    id: str
    cls: str
    output: str
    step: str | None
    references: tuple[str, ...]


@dataclass(frozen=True)
class Steps:
    skill: str
    sources: tuple[str, ...]
    final_steps: tuple[str, ...]
    sections: tuple[Section, ...]

    @property
    def main_author_steps(self) -> list[str]:
        return [s.step for s in self.sections if s.step is not None]

    def main_author(self, step: str) -> Section:
        for section in self.sections:
            if section.cls == "main_author" and section.step == step:
                return section
        names = ", ".join(self.main_author_steps)
        raise NeonError(f"{self.skill}: no main_author step {step!r} in its steps file (steps: {names})")


def steps_path(config: dict[str, Any], skill: str) -> Path:
    if not skill or "/" in skill or skill.startswith("."):
        raise NeonError(f"bad skill name: {skill!r}")
    return Path(SKILL_DIR, config.get("steps_dir", "steps"), f"{skill}.yaml")


def _strings(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise NeonError(f"{where} must be a list of non-empty strings")
    return tuple(value)


def parse_steps(raw: Any, where: str, repo: Path = REPO) -> Steps:
    """Read and check one steps file's content; NeonError names the first problem."""
    if not isinstance(raw, dict):
        raise NeonError(f"{where}: not a mapping")
    unknown = set(raw) - {"skill", "sources", "final_steps", "sections"}
    if unknown:
        raise NeonError(f"{where}: unknown keys {sorted(unknown)}")
    skill = raw.get("skill")
    if not isinstance(skill, str) or not skill:
        raise NeonError(f"{where}: skill must be a name")
    sources = _strings(raw.get("sources"), f"{where}: sources")
    if not sources:
        raise NeonError(f"{where}: sources is empty")
    sections_raw = raw.get("sections")
    if not isinstance(sections_raw, list) or not sections_raw:
        raise NeonError(f"{where}: sections must be a non-empty list")
    sections, ids, steps = [], set(), set()
    for number, item in enumerate(sections_raw, start=1):
        at = f"{where}: section {number}"
        if not isinstance(item, dict):
            raise NeonError(f"{at}: not a mapping")
        extra = set(item) - {"id", "class", "output", "step", "references"}
        if extra:
            raise NeonError(f"{at}: unknown keys {sorted(extra)}")
        sid, cls, output = item.get("id"), item.get("class"), item.get("output")
        if not isinstance(sid, str) or not sid or sid in ids:
            raise NeonError(f"{at}: id must be a unique name")
        if cls not in CLASSES:
            raise NeonError(f"{at} ({sid}): class must be one of {', '.join(CLASSES)}")
        if not isinstance(output, str) or not output:
            raise NeonError(f"{at} ({sid}): output is required")
        if cls == "main_author":
            step = item.get("step")
            if not isinstance(step, str) or not step or step in steps:
                raise NeonError(f"{at} ({sid}): a main_author section needs a unique step name")
            if "references" not in item:
                raise NeonError(f"{at} ({sid}): a main_author section must list its references (may be [])")
            refs = _strings(item["references"], f"{at} ({sid}): references") if item["references"] else ()
            steps.add(step)
        else:
            if "step" in item or "references" in item:
                raise NeonError(f"{at} ({sid}): only a main_author section has step and references")
            step, refs = None, ()
        ids.add(sid)
        sections.append(Section(sid, cls, output, step, refs))
    for path in (*sources, *(r for s in sections for r in s.references)):
        if Path(path).is_absolute() or ".." in Path(path).parts or not (repo / path).is_file():
            raise NeonError(f"{where}: {path} is not a file under the repository")
    final_steps = _strings(raw.get("final_steps"), f"{where}: final_steps")
    if not final_steps or len(set(final_steps)) != len(final_steps):
        raise NeonError(f"{where}: final_steps must name at least one step, each once")
    for step in final_steps:
        if step not in steps:
            raise NeonError(f"{where}: final_steps names {step!r}, which is not a main_author step")
    return Steps(skill, sources, final_steps, tuple(sections))


def load_steps(config: dict[str, Any], skill: str, repo: Path = REPO) -> Steps:
    path = steps_path(config, skill)
    if not path.is_file():
        raise NeonError(f"no steps file for {skill}: {path}")
    steps = parse_steps(yaml.safe_load(path.read_text(encoding="utf-8")), str(path), repo)
    if steps.skill != skill:
        raise NeonError(f"{path}: names skill {steps.skill!r}, expected {skill!r}")
    return steps
