#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import os
import subprocess
import sys


import tempfile


SKILL_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    worker_budget = os.environ.get("VERIFY_WORKER_BUDGET", "1")
    try:
        workers = int(worker_budget)
    except ValueError:
        print("VERIFY_WORKER_BUDGET must be a positive integer", file=sys.stderr)
        return 2
    if workers <= 0 or str(workers) != worker_budget:
        print("VERIFY_WORKER_BUDGET must be a positive integer", file=sys.stderr)
        return 2
    clean_env = os.environ.copy()
    clean_env.pop("CODEX_AGY_PROVIDER_CONTEXT", None)
    clean_env.pop("GIT_DIR", None)
    clean_env.pop("GIT_WORK_TREE", None)
    with tempfile.TemporaryDirectory(prefix="agy-verify-") as tmpdir:
        junit_path = Path(tmpdir) / "junit-report.xml"
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                str(SKILL_ROOT / "tests"),
                "-n",
                str(workers),
                "-o",
                "addopts=",
                "-o",
                f"rootdir={SKILL_ROOT}",
                "-o",
                f"cache_dir={tmpdir}/.cache",
                "--basetemp",
                f"{tmpdir}/basetemp",
                "--junitxml",
                str(junit_path),
                "-m",
                "not live_external and not lifecycle",
                "-p",
                "no:cacheprovider",
                "-q",
            ],
            cwd=SKILL_ROOT,
            env=clean_env,
            check=False,
        )
        if result.returncode:
            return result.returncode

        if not junit_path.exists():
            print("Verification failed closed: pytest junit report missing", file=sys.stderr)
            return 1

        import xml.etree.ElementTree as ET
        try:
            tree = ET.parse(junit_path)
        except Exception as exc:
            print(f"Verification failed closed: invalid junit report: {exc}", file=sys.stderr)
            return 1

    print("codex-agy-teamwork skill verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
