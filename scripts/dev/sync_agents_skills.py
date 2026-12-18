#!/usr/bin/env python3
"""Rebuild `.agents/skills` as a real folder of links to the `.codex`-only skills.

Who reads what:
  - agy reads `.agents/skills` plus `.agents/skills.json`, whose entry points to `../.claude/skills`. So agy sees the
    `.claude` version of every skill through the json, and the `.codex`-only skills through this folder.
  - Codex reads `.agents/skills` plus `.codex/skills`. Any link in `.agents/skills` resolves to the same
    skill directory Codex reads directly.

The folder holds one relative link per skill folder (a directory with SKILL.md) of `.codex/skills` whose name is not
a skill folder of `.claude/skills`: `<name> -> ../../.codex/skills/<name>`. Support folders such as `_shared` get no
link: skill support files are read in place via the linked skill directory or its skill root.

Idempotent: removes stale or wrong links (including the earlier per-`.claude`-skill links), creates missing ones, and
leaves correct links alone. It never deletes anything that is not a symlink: a real file or folder inside
`.agents/skills` (or `.agents/skills` being a plain file) stops it with exit 1. A legacy `.agents/skills` symlink
(the old `-> ../.codex/skills`) is replaced by a folder.

Usage: scripts/dev/sync_agents_skills.py [--check] [--root REPO]
  --check  report what would change and exit 1 if anything would; writes nothing.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def is_skill_dir(path: Path) -> bool:
    return path.is_dir() and (path / "SKILL.md").is_file()


def skill_names(folder: Path) -> set[str]:
    if not folder.is_dir():
        return set()
    return {entry.name for entry in folder.iterdir() if is_skill_dir(entry)}


def desired_links(root: Path) -> dict[str, str]:
    """Link name -> relative target, as seen from `.agents/skills`."""
    codex_only = skill_names(root / ".codex/skills") - skill_names(root / ".claude/skills")
    return {name: f"../../.codex/skills/{name}" for name in sorted(codex_only)}


def plan(root: Path) -> tuple[list[str], list[str], list[tuple[str, str]], list[str]]:
    """Returns (errors, to_remove, to_create, notes) without touching the filesystem."""
    folder = root / ".agents/skills"
    want = desired_links(root)
    errors: list[str] = []
    remove: list[str] = []
    notes: list[str] = []
    have: dict[str, str] = {}
    if folder.is_symlink():
        notes.append(f"replace legacy symlink .agents/skills -> {os.readlink(folder)} with a folder")
    elif folder.exists() and not folder.is_dir():
        errors.append(".agents/skills exists and is not a folder or symlink; refusing to touch it")
    elif folder.is_dir():
        for entry in sorted(folder.iterdir(), key=lambda p: p.name):
            if not entry.is_symlink():
                errors.append(f".agents/skills/{entry.name} is not a symlink; refusing to delete it")
                continue
            target = os.readlink(entry)
            if want.get(entry.name) == target:
                have[entry.name] = target
            else:
                remove.append(entry.name)
    create = [(name, target) for name, target in want.items() if have.get(name) != target]
    return errors, remove, create, notes


def sync(root: Path, check: bool) -> int:
    errors, remove, create, notes = plan(root)
    for error in errors:
        print(f"sync_agents_skills: error: {error}", file=sys.stderr)
    if errors:
        return 1
    for note in notes:
        print(f"sync_agents_skills: {note}")
    for name in remove:
        print(f"sync_agents_skills: remove stale link {name}")
    for name, target in create:
        print(f"sync_agents_skills: link {name} -> {target}")
    changed = bool(notes or remove or create)
    if check:
        print(f"sync_agents_skills: {'out of sync' if changed else 'in sync'}")
        return 1 if changed else 0
    folder = root / ".agents/skills"
    if folder.is_symlink():
        folder.unlink()
    folder.mkdir(parents=True, exist_ok=True)
    for name in remove:
        (folder / name).unlink()
    for name, target in create:
        (folder / name).symlink_to(target)
    print(f"sync_agents_skills: {'updated' if changed else 'already in sync'} ({len(desired_links(root))} links)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report differences, exit 1 if any; write nothing")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root (default: this checkout)")
    args = parser.parse_args(argv)
    return sync(args.root.resolve(), args.check)


if __name__ == "__main__":
    sys.exit(main())
