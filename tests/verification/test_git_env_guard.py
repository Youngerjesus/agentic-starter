"""The repository-wide conftest removes the variables that would point a test's git calls at the real repository."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROBE = Path(__file__).with_name("git_env_probe.py")


def test_a_run_started_with_git_dir_set_does_not_pass_it_on(tmp_path: Path) -> None:
    env = dict(os.environ, GIT_DIR=str(tmp_path / "elsewhere.git"), GIT_WORK_TREE=str(tmp_path))
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(PROBE)],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
