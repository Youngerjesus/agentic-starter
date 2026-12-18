"""Repository-wide pytest setup.

Tests here build throwaway git repositories in temp folders. Git reads GIT_DIR / GIT_WORK_TREE / GIT_INDEX_FILE from
the environment before it looks at the folder it runs in, so a test run started with one of them set would commit into
the real repository instead (2026-12-12: six empty commits and three files landed on main that way). They are removed
once, before any test is collected.
"""
from __future__ import annotations

import os

GIT_LOCATION_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY")

for _name in GIT_LOCATION_VARIABLES:
    os.environ.pop(_name, None)

def pytest_configure(config):
    # The regression plugin handles unavailable cases. Direct pytest runs
    # also need the marker definition, including under --strict-markers.
    known = {mark.partition(":")[0].strip() for mark in config.getini("markers")}
    for name, tool in (("requires_macos_sandbox", "sandbox-exec"), ("requires_macos_plutil", "plutil")):
        if name not in known:
            config.addinivalue_line("markers", f"{name}: exercises real macOS {tool}")
