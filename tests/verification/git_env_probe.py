"""Run only by test_git_env_guard.py, in a child pytest started with GIT_DIR and GIT_WORK_TREE set."""
import os


def test_probe() -> None:
    assert "GIT_DIR" not in os.environ
    assert "GIT_WORK_TREE" not in os.environ
