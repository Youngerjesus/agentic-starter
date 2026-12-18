#!/usr/bin/env python3
"""Run every skill-local test suite under .claude/skills/*/tests.

Suites that already have their own full-suite verify leaf are skipped. A
directory where pytest collects nothing (script-style checks with a main()) has
each of its test_*.py files executed as a script instead, so no skill test is
left unrun when a new one is added.

Suites are independent processes, so they run concurrently; each suite's output
is buffered and printed as one block when it finishes. Suites listed in
XDIST_SUITES are additionally split across pytest-xdist workers.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = ROOT / ".claude" / "skills"
# These suites run in full through their own scripts/verify leaves.
OWN_LEAF_SUITES = {"claude-agy-teamwork", "claude-review"}
# Large suites verified parallel-safe under pytest-xdist (per-test tmp_path, no shared files, ports or cwd).
XDIST_SUITES: set[str] = set()  # skill names whose tests/ are long enough to split
NO_TESTS_COLLECTED = 5

_running: set[subprocess.Popen[bytes]] = set()
_lock = threading.Lock()
_stopping = threading.Event()


def _forward_signal(signum: int, frame: object) -> None:
    _stopping.set()
    with _lock:
        processes = list(_running)
    for process in processes:
        if process.poll() is None:
            process.terminate()
    for process in processes:
        try:
            process.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            process.kill()
    sys.exit(128 + signum)


def worker_budget() -> int:
    budget = os.environ.get("VERIFY_WORKER_BUDGET")
    if budget is None:
        return max(1, (os.cpu_count() or 2) // 2)
    if not budget.isdigit() or int(budget) <= 0:
        raise SystemExit("VERIFY_WORKER_BUDGET must be a positive integer")
    return int(budget)


def _run(cmd: list[str], output: list[bytes]) -> int:
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    # Skill tests may import the repository's own package (src layout), as the regression mode does.
    source = ROOT / "src"
    if source.is_dir():
        environment["PYTHONPATH"] = os.pathsep.join(filter(None, [str(source), os.environ.get("PYTHONPATH")]))
    with _lock:
        if _stopping.is_set():
            return 1
        process = subprocess.Popen(cmd, cwd=ROOT, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        _running.add(process)
    try:
        stdout, _ = process.communicate()
        output.append(stdout)
        return process.returncode
    finally:
        with _lock:
            _running.discard(process)


def suite_dirs() -> list[Path]:
    return sorted(
        path for path in SKILLS_DIR.glob("*/tests")
        # A tests directory holding only caches (no .py files) is a leftover, not a suite.
        if path.is_dir() and path.parent.name not in OWN_LEAF_SUITES and any(path.rglob("*.py"))
    )


def run_suite(tests_dir: Path, workers: int) -> tuple[int, bytes, list[str]]:
    name = tests_dir.relative_to(ROOT)
    output: list[bytes] = []
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "addopts="]
    if tests_dir.parent.name in XDIST_SUITES and workers > 1:
        cmd += ["-n", str(workers)]
    code = _run([*cmd, str(tests_dir)], output)
    if code != NO_TESTS_COLLECTED:
        messages = [f"[skill-tests] {name}: pytest failed with return code {code}"] if code != 0 else []
        return code, b"".join(output), messages
    scripts = sorted(tests_dir.glob("test_*.py"))
    if not scripts:
        return 1, b"".join(output), [f"[skill-tests] {name}: no tests found"]
    status = 0
    messages = []
    for script in scripts:
        script_code = _run([sys.executable, str(script)], output)
        if script_code != 0:
            messages.append(f"[skill-tests] {script.relative_to(ROOT)}: failed with return code {script_code}")
            status = script_code
    return status, b"".join(output), messages


def main() -> int:
    signal.signal(signal.SIGTERM, _forward_signal)
    signal.signal(signal.SIGINT, _forward_signal)
    dirs = suite_dirs()
    if not dirs:
        print("[skill-tests] no skill test suites found", file=sys.stderr)
        return 1
    workers = worker_budget()
    # Submit the xdist suites first: they are the longest, the short suites fill in around them.
    ordered = sorted(dirs, key=lambda path: path.parent.name not in XDIST_SUITES)
    failures = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {tests_dir: pool.submit(run_suite, tests_dir, workers) for tests_dir in ordered}
        for tests_dir in dirs:
            code, output, messages = futures[tests_dir].result()
            print(f"[skill-tests] {tests_dir.relative_to(ROOT)}", flush=True)
            sys.stdout.buffer.write(output)
            sys.stdout.flush()
            for message in messages:
                print(message, file=sys.stderr, flush=True)
            if code != 0:
                failures.append(tests_dir)
    if failures:
        names = ", ".join(str(path.relative_to(ROOT)) for path in failures)
        print(f"skill test suites failed: {names}", file=sys.stderr)
        return 1
    print(f"skill test suites passed ({len(dirs)} suites)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
