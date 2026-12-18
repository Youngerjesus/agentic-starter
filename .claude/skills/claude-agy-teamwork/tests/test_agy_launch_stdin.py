"""How this skill starts agy without losing the machine's shared agy login (scripts/agy_login, 2026-12-02): stdin a pipe
whose write end is closed, never /dev/null (a character device agy takes for a terminal, answering a lost login with
a browser login), in a session of its own; HOME stays the caller's real one. A fake agy only; no real agy, no clock.
The source scan fails when a new start of a child in the package takes /dev/null or hands it a HOME of its own."""
from __future__ import annotations

import ast
import json
import os
import sys
from pathlib import Path

import claude_agy_teamwork
from claude_agy_teamwork import flutter_sdk
from claude_agy_teamwork.local_db import _native_compatibility
from claude_agy_teamwork.provider_runtime import build_agy_argv, run_agy_process

PACKAGE = Path(claude_agy_teamwork.__file__).resolve().parent
# The only functions of the package that start a child with stdin /dev/null: the process observer's ps / lsof.
DEVNULL_SITES = {("execution_observer.py", "_run")}
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
RECORDER = ("import json, os, stat, sys\n"
            "mode = os.fstat(0).st_mode\n"
            "facts = {'fifo': stat.S_ISFIFO(mode), 'chr': stat.S_ISCHR(mode),\n"
            "         'eof': stat.S_ISFIFO(mode) and os.read(0, 1) == b'', 'own_session': os.getsid(0) == os.getpid(),\n"
            "         'home': os.environ.get('HOME')}\n"
            "open(MARKER, 'w').write(json.dumps(facts))\n")
STARTED_RIGHT = {"fifo": True, "chr": False, "eof": True, "own_session": True}


def _fake_agy(tmp_path: Path, tail: str = "") -> tuple[Path, Path]:
    marker, exe = tmp_path / "launch.json", tmp_path / "fake-agy"
    exe.write_text(f"#!{sys.executable}\nMARKER = {str(marker)!r}\n" + RECORDER + tail, encoding="utf-8")
    exe.chmod(0o755)
    return exe, marker


def _under_dev_null(call):
    """Run `call` with this process's stdin /dev/null, as under an agent's shell."""
    with open(os.devnull, "rb") as null:
        saved = os.dup(0)
        os.dup2(null.fileno(), 0)
        try:
            return call()
        finally:
            os.dup2(saved, 0)
            os.close(saved)


def test_the_provider_process_starts_agy_with_a_closed_pipe_in_its_own_session(tmp_path):
    workspace = tmp_path / "candidate"
    workspace.mkdir()
    exe, marker = _fake_agy(tmp_path, "raise SystemExit(3)\n")
    try:
        _under_dev_null(lambda: run_agy_process(build_agy_argv(str(exe), "work", timeout_seconds=30), cwd=workspace,
                                                evidence_root=tmp_path / "evidence", hard_timeout_seconds=30))
    except Exception:  # the fake prints no stream: whatever the runtime makes of that, the start is what is checked
        pass
    facts = json.loads(marker.read_text(encoding="utf-8"))
    assert {k: facts[k] for k in STARTED_RIGHT} == STARTED_RIGHT
    assert facts["home"] == os.environ.get("HOME")  # the caller's real HOME, nothing made in it


def test_the_local_db_flag_check_starts_agy_with_a_closed_pipe_in_its_own_session(tmp_path, monkeypatch):
    exe, marker = _fake_agy(tmp_path)
    monkeypatch.setattr(flutter_sdk, "trusted_host_executable", lambda name, workspace: str(exe))
    monkeypatch.setattr(flutter_sdk, "_trusted_host_path", lambda workspace: "/usr/bin:/bin")
    _under_dev_null(lambda: _native_compatibility("00000000-0000-4000-8000-000000000001", tmp_path / "controls",
                                                  tmp_path))
    facts = json.loads(marker.read_text(encoding="utf-8"))
    assert {k: facts[k] for k in STARTED_RIGHT} == STARTED_RIGHT


def _own_nodes(scope: ast.AST):
    stack = list(scope.body)
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, FUNCTION):
            stack.extend(ast.iter_child_nodes(node))


def test_source_scan_no_child_takes_dev_null_or_a_home_of_its_own():
    devnulls, homes = set(), set()
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        rel = path.relative_to(PACKAGE).as_posix()
        for name, scope in [("<module>", tree), *((f.name, f) for f in ast.walk(tree) if isinstance(f, FUNCTION))]:
            for node in _own_nodes(scope):
                if isinstance(node, ast.Call) and any(k.arg == "stdin" and isinstance(k.value, ast.Attribute)
                                                      and k.value.attr == "DEVNULL" for k in node.keywords):
                    devnulls.add((rel, name))
                if (isinstance(node, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == "HOME"
                                                       for k in node.keys)) or (
                        isinstance(node, ast.Call) and any(k.arg == "HOME" for k in node.keywords)) or (
                        isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Store)
                        and isinstance(node.slice, ast.Constant) and node.slice.value == "HOME"):
                    homes.add((rel, name))
    assert devnulls == DEVNULL_SITES, f"a new start with stdin /dev/null: {devnulls - DEVNULL_SITES}"
    # a HOME of the skill's own for agy would need agy's token paths blocked first (scripts/agy_login.block_token_files)
    assert homes == set(), f"a child given a HOME of its own: {homes}"
