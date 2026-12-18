"""Prepare a clean regression environment and Python startup checks.

These checks catch accidental access. Native programs and interpreters that
disable Python startup need a separate host boundary for strong isolation.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
from tempfile import mkdtemp


_RUN_VARIABLES = (
    "VERIFY_REGRESSION_REQUEST",
    "VERIFY_WORKER_BUDGET",
)


def isolated_command(
    command: list[str], *, root: Path, output: Path, cache: Path, temp: Path
) -> tuple[list[str], dict[str, str]]:
    """Prepare a command for the guardian, with the staged root as cwd."""
    if not command or not Path(command[0]).is_absolute():
        raise ValueError("offline regression requires an absolute executable path")

    root, output, cache, temp = (
        directory.resolve() for directory in (root, output, cache, temp)
    )
    writable = (output, cache, temp)
    directories = (root, *writable)
    if not root.is_dir() or any(
        a.is_relative_to(b) or b.is_relative_to(a)
        for index, a in enumerate(directories)
        for b in directories[index + 1 :]
    ):
        raise ValueError("the staged root, output, cache and scratch must be separate directories")

    home = temp / "home"
    if home.is_symlink():
        raise ValueError("the regression home must not be a symlink")
    for directory in (*writable, home):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    system_path = os.pathsep.join((str(Path(sys.executable).parent), "/usr/bin", "/bin",
                                   "/usr/sbin", "/sbin", "/opt/homebrew/bin", "/usr/local/bin"))
    git = shutil.which("git", path=system_path)
    if not git:
        raise ValueError("offline regression requires Git on the controlled PATH")
    if Path(command[0]).name == "git":
        command = [git, *command[1:]]

    startup = Path(mkdtemp(prefix="python-", dir=temp))
    if os.pathsep in str(startup):
        raise ValueError("regression startup must be a single Python search path")
    shutil.copyfile(root / "scripts/verification/regression_guard.py", startup / "regression_guard.py")
    # site normally swallows import errors and runs user code. Make any
    # installation error fatal, even when a worker starts in a different cwd.
    (startup / "sitecustomize.py").write_text(
        "try:\n"
        "    from regression_guard import install\n"
        f"    install({tuple(map(str, directories))!r}, {str(startup)!r})\n"
        "except BaseException as error:\n"
        "    raise SystemExit('offline regression guard failed') from error\n",
        encoding="utf-8",
    )
    environment = {key: os.environ[key] for key in _RUN_VARIABLES if key in os.environ}
    environment.update(
        PATH=system_path,
        HOME=str(home),
        TMPDIR=str(temp),
        PYTHONPYCACHEPREFIX=str(cache),
        PYTHONPATH=str(startup),
        PYTHONNOUSERSITE="1",
        PYTHONUTF8="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        LC_ALL="C",
    )
    return command, environment
