#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

OK = 0
STOP = 1
DEVIATION = 2

def script_repo_root() -> Path:
    return Path(__file__).resolve().parents[1]

def normalize(path: str | Path) -> Path:
    return Path(path).expanduser().resolve(strict=False)

def resolve_repo_root(path: str | Path) -> Path:
    candidate = normalize(path)
    result = subprocess.run(
        ["git", "-C", str(candidate), "rev-parse", "--show-toplevel"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode == 0 and result.stdout.strip():
        git_root = normalize(result.stdout.strip())
        primary = primary_worktree_root(git_root)
        return primary or git_root
    return candidate

def primary_worktree_root(git_root: Path) -> Path | None:
    result = subprocess.run(
        ["git", "-C", str(git_root), "worktree", "list", "--porcelain"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        return None
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            return normalize(line.removeprefix("worktree "))
    return None

def project_id_for(repo_root: Path) -> str | None:
    if repo_root.parent.name.endswith("-worktree"):
        return None
    return repo_root.name

def default_container(repo_root: Path) -> Path:
    project_id = project_id_for(repo_root)
    if project_id is None:
        return repo_root.parent
    return repo_root.parent / f"{project_id}-worktree"

def emit(payload: dict[str, Any], exit_code: int) -> int:
    print(json.dumps(payload, sort_keys=True))
    return exit_code

def base_payload(repo_root: Path) -> dict[str, Any]:
    project_id = project_id_for(repo_root)
    return {
        "repo_root": str(repo_root),
        "project_id": project_id,
        "container_path": str(default_container(repo_root)) if project_id else None,
    }

def default_actor_payload() -> dict[str, Any]:
    return {
        "selected_by": "agent_default_policy",
        "user_confirmation_required": False,
        "deviation_record_required": False,
    }

def derive(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo_root) if args.repo_root else resolve_repo_root(script_repo_root())
    project_id = project_id_for(repo_root)
    if project_id is None:
        return emit(
            {
                **base_payload(repo_root),
                **default_actor_payload(),
                "status": "stop",
                "path_state": "ambiguous_container_root",
                "task_worktree_path": None,
                "container_created": False,
                "action": "provide_explicit_path",
                "user_confirmation_required": True,
                "deviation_record_required": True,
            },
            STOP,
        )

    container = default_container(repo_root)
    target = container / args.task_name
    if target.exists():
        return emit(
            {
                **base_payload(repo_root),
                **default_actor_payload(),
                "status": "stop",
                "path_state": "target_exists",
                "task_worktree_path": str(target),
                "container_created": False,
                "action": "choose_unique_name_or_block",
            },
            STOP,
        )

    existed = container.exists()
    if args.create_container:
        container.mkdir(parents=True, exist_ok=True)

    return emit(
        {
            **base_payload(repo_root),
            **default_actor_payload(),
            "status": "ok",
            "path_state": "default_container",
            "task_worktree_path": str(target),
            "container_created": bool(args.create_container and not existed),
        },
        OK,
    )

def classify_path(repo_root: Path, candidate: Path) -> str:
    container = default_container(repo_root)
    if repo_root.parent.name.endswith("-worktree"):
        return "ambiguous_container_root"
    if candidate == container or container in candidate.parents:
        return "default_container"
    if candidate.parent == repo_root.parent:
        return "direct_parent_sibling"
    return "outside_container"

def classify(args: argparse.Namespace) -> int:
    repo_root = resolve_repo_root(args.repo_root) if args.repo_root else resolve_repo_root(script_repo_root())
    candidate = normalize(args.path)
    path_state = classify_path(repo_root, candidate)
    payload = {
        **base_payload(repo_root),
        "status": "ok",
        "path_state": path_state,
        "task_worktree_path": str(candidate),
        "selected_by": args.selected_by,
        "user_confirmation_required": False,
        "deviation_record_required": False,
    }

    if path_state == "ambiguous_container_root":
        payload.update(
            {
                "status": "stop",
                "action": "provide_explicit_path",
                "user_confirmation_required": True,
                "deviation_record_required": True,
            }
        )
        return emit(payload, STOP)

    if path_state == "direct_parent_sibling" and args.selected_by != "user_provided":
        payload.update(
            {
                "status": "deviation",
                "action": "ask_user_and_record_deviation",
                "user_confirmation_required": True,
                "deviation_record_required": True,
            }
        )
        return emit(payload, DEVIATION)

    return emit(payload, OK)

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Derive or classify goal-requirements sequence worktree paths.",
        epilog=(
            "Example: python3 scripts/worktree_path_policy.py derive 028-example "
            "--create-container --format json\n"
            "Exit codes: 0 ok, 1 stop, 2 deviation. Common actions: "
            "provide_explicit_path, choose_unique_name_or_block, ask_user_and_record_deviation."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    derive_parser = subparsers.add_parser("derive", help="derive the default sequence worktree path")
    derive_parser.add_argument("task_name")
    derive_parser.add_argument("--repo-root")
    derive_parser.add_argument("--create-container", action="store_true")
    derive_parser.add_argument("--format", choices=["json"], default="json")
    derive_parser.set_defaults(func=derive)
    classify_parser = subparsers.add_parser("classify", help="classify a candidate sequence worktree path")
    classify_parser.add_argument("path")
    classify_parser.add_argument("--repo-root")
    classify_parser.add_argument(
        "--selected-by",
        choices=["agent_default_policy", "user_provided"],
        default="agent_default_policy",
    )
    classify_parser.add_argument("--format", choices=["json"], default="json")
    classify_parser.set_defaults(func=classify)

    return parser

def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))

if __name__ == "__main__":
    sys.exit(main())
