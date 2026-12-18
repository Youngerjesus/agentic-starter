#!/usr/bin/env python3
"""
Verification runner for claude-review skill tests (AC-001 through AC-007).
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
SKILL_TESTS_DIR = ROOT / ".claude" / "skills" / "claude-review" / "tests"


import signal


def main() -> int:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        str(SKILL_TESTS_DIR),
        "-q",
    ]
    proc = subprocess.Popen(cmd, cwd=str(ROOT))

    def _forward_signal(signum: int, frame: object) -> None:
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        sys.exit(128 + signum)

    signal.signal(signal.SIGTERM, _forward_signal)
    signal.signal(signal.SIGINT, _forward_signal)

    res = proc.wait()
    if res != 0:
        print(f"claude-review test suite failed with return code {res}", file=sys.stderr)
        return res
    print("claude-review skill verification passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
