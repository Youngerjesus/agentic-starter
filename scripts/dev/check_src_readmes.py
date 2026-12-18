#!/usr/bin/env python3
"""Module README check (docs/rules/repo-layout.md).

An agent that has never seen this repository finds its way docs/document-map.md -> src/README.md ->
src/<module>/README.md -> source. This check keeps that path from rotting; it does not judge what the text says:

(a) every top-level module under src/ (a folder holding .py files; `__pycache__` and dot folders skipped) has a
    README.md;
(b) src/README.md names every module's `src/<module>/README.md`;
(c) every module README has the eight section headings, in order (a `## ` line that starts with the title);
(d) every repository path written in backticks in src/README.md and the module READMEs exists. A backtick text is
    taken as a path when its first segment is an entry at the repository root (`.runtime` and `.git` excepted) and it
    holds no `<`, `*`, `{` or space; a trailing `:line` or `#anchor` is dropped first. The test is a heuristic: text
    whose first segment merely collides with a root folder name (for example a path inside another tool's own
    `config/` folder) is treated as a repository path and reported when missing. Write such a path with a prefix
    (`~/.config/...`) or without backticks.

Standard library only. Prints every problem (file and path) and exits 1 when any is found.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SECTIONS = (
    "목적",
    "책임",
    "위치",
    "인터페이스",
    "관계",
    "제약·불변조건",
    "쓰는 때와 쓰면 안 되는 때",
    "기준(Source of Truth)",
)
SKIPPED_ROOT_ENTRIES = {".runtime", ".git"}
BACKTICK = re.compile(r"`([^`\n]+)`")
SUFFIX = re.compile(r"(:\d[\d,\-]*|#.*)$")


def modules(root: Path) -> list[str]:
    src = root / "src"
    found = []
    for child in sorted(src.iterdir()):
        if not child.is_dir() or child.name == "__pycache__" or child.name.startswith("."):
            continue
        if (child / "__init__.py").is_file() or any(child.glob("*.py")):
            found.append(child.name)
    return found


def section_problems(text: str) -> list[str]:
    lines = text.splitlines()
    problems = []
    last = -1
    for title in SECTIONS:
        index = next((i for i, line in enumerate(lines) if line.startswith(f"## {title}")), None)
        if index is None:
            problems.append(f"section missing: ## {title}")
        elif index < last:
            problems.append(f"section out of order: ## {title}")
        else:
            last = index
    return problems


def path_candidates(text: str, root_entries: set[str]) -> list[str]:
    paths = []
    for raw in BACKTICK.findall(text):
        if any(mark in raw for mark in "<*{ "):
            continue
        path = SUFFIX.sub("", raw)
        first = path.split("/", 1)[0]
        if first in root_entries and first not in SKIPPED_ROOT_ENTRIES:
            paths.append(path)
    return paths


def check(root: Path) -> list[str]:
    root = root.resolve()
    problems = []
    names = modules(root)
    index_path = root / "src" / "README.md"
    index_text = index_path.read_text(encoding="utf-8") if index_path.is_file() else None
    if index_text is None:
        problems.append("src/README.md: missing")
    readmes = [index_path] if index_text is not None else []
    for name in names:
        readme = root / "src" / name / "README.md"
        if not readme.is_file():
            problems.append(f"src/{name}/README.md: missing")
        else:
            readmes.append(readme)
            for problem in section_problems(readme.read_text(encoding="utf-8")):
                problems.append(f"src/{name}/README.md: {problem}")
        if index_text is not None and f"src/{name}/README.md" not in index_text:
            problems.append(f"src/README.md: module not indexed: src/{name}/README.md")
    root_entries = {entry.name for entry in root.iterdir()}
    for readme in readmes:
        relative = readme.relative_to(root).as_posix()
        for path in path_candidates(readme.read_text(encoding="utf-8"), root_entries):
            if not (root / path).exists():
                problems.append(f"{relative}: path does not exist: {path}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args(argv)
    problems = check(args.root)
    for problem in problems:
        print(problem)
    if problems:
        print(f"check_src_readmes: {len(problems)} problem(s)", file=sys.stderr)
        return 1
    print("check_src_readmes: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
