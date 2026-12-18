#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys


def write_record(path: Path, **extra: object) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "pgid": os.getpgrp(),
                "tmpdir": os.environ["TMPDIR"],
                **extra,
            }
        ),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def descendant(ignore_term: bool) -> int:
    if ignore_term:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    else:
        signal.signal(signal.SIGTERM, lambda _signum, _frame: sys.exit(0))
    print("READY", flush=True)
    while True:
        signal.pause()


def seal_immutable_tree(run_tmpdir: Path) -> tuple[Path, Path]:
    nested = run_tmpdir / "snapshot" / "evidence"
    nested.mkdir(parents=True)
    artifact = nested / "result.json"
    artifact.write_text('{"status":"sealed"}\n', encoding="utf-8")
    artifact.chmod(0o444)
    nested.chmod(0o555)
    nested.parent.chmod(0o555)
    return nested, artifact


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode")
    parser.add_argument("record", type=Path)
    parser.add_argument("--code", type=int, default=0)
    args = parser.parse_args()

    if args.mode == "exit":
        write_record(args.record)
        return args.code

    if args.mode in {"hold", "hold-with-ignore-descendant", "immutable-hold"}:
        signal.signal(signal.SIGTERM, lambda _signum, _frame: sys.exit(0))
        extra: dict[str, object] = {}
        if args.mode == "immutable-hold":
            nested, artifact = seal_immutable_tree(Path(os.environ["TMPDIR"]))
            extra.update(
                artifact=str(artifact),
                artifact_mode=artifact.stat().st_mode & 0o777,
                nested_mode=nested.stat().st_mode & 0o777,
            )
        if args.mode == "hold-with-ignore-descendant":
            child = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "descendant-ignore", args.record],
                stdout=subprocess.PIPE,
                text=True,
            )
            assert child.stdout is not None
            if child.stdout.readline().strip() != "READY":
                return 92
            extra["descendant_pid"] = child.pid
        write_record(args.record, **extra)
        while True:
            signal.pause()

    if args.mode in {"linger", "ignore-term"}:
        child = subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "descendant-ignore" if args.mode == "ignore-term" else "descendant",
                args.record,
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert child.stdout is not None
        if child.stdout.readline().strip() != "READY":
            return 91
        write_record(args.record, descendant_pid=child.pid)
        return args.code

    if args.mode == "replace-tmpdir-with-symlink":
        run_tmpdir = Path(os.environ["TMPDIR"])
        target = args.record.parent / "unrelated-target"
        target.mkdir()
        marker = target / "must-survive"
        marker.write_text("owned elsewhere", encoding="utf-8")
        shutil.rmtree(run_tmpdir)
        run_tmpdir.symlink_to(target, target_is_directory=True)
        write_record(args.record, target=str(target), marker=str(marker))
        return args.code

    if args.mode == "replace-tmpdir-with-directory":
        run_tmpdir = Path(os.environ["TMPDIR"])
        shutil.rmtree(run_tmpdir)
        run_tmpdir.mkdir()
        write_record(args.record)
        return args.code

    if args.mode == "immutable-tree":
        run_tmpdir = Path(os.environ["TMPDIR"])
        nested, artifact = seal_immutable_tree(run_tmpdir)
        write_record(
            args.record,
            artifact=str(artifact),
            artifact_mode=artifact.stat().st_mode & 0o777,
            nested_mode=nested.stat().st_mode & 0o777,
        )
        return args.code

    if args.mode == "signal-self":
        write_record(args.record)
        os.kill(os.getpid(), signal.SIGUSR1)
        return 99

    if args.mode == "descendant":
        return descendant(ignore_term=False)
    if args.mode == "descendant-ignore":
        return descendant(ignore_term=True)
    raise AssertionError(f"unknown fixture mode: {args.mode}")


if __name__ == "__main__":
    raise SystemExit(main())
