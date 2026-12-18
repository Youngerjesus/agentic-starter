"""How neon-mode starts agy without losing the machine's shared agy login (scripts/agy_login, 2026-12-02): stdin a closed
pipe (never /dev/null, which agy reads as a terminal and answers with a browser login), a session of its own, and a
HOME whose token paths are blocked folders (agy's file fallback cannot write a token there, so it never deletes the
keychain login). The source scan fails when a new start of agy in this package takes /dev/null or a HOME made
elsewhere."""
from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from neon_mode import companion

import agy_login

PACKAGE = Path(__file__).resolve().parents[1] / "scripts" / "neon_mode"
# The only functions of the package that hand a child a HOME, and where that HOME comes from (each made by
# neon_mode.agy_home.make_plain_home = agy_login.make_login_home, so its token paths are blocked).
HOME_SITES = {("agyexec.py", "run_agy"): "runs.py: make_plain_home",
              ("companion.py", "run_process"): "companion.run: make_plain_home",
              ("quota.py", "quota_left"): "quota.quota_left: make_plain_home (agy usage, no model call)"}
# The only functions that may start a child with stdin /dev/null: none of them starts agy.
DEVNULL_SITES = {("runtime.py", "spawn_worker"): "python -m neon_mode _worker"}
# Where the package makes an agy HOME: through agy_home.make_plain_home only.
HOME_MAKERS = {"runs.py", "companion.py", "quota.py"}


def test_a_call_starts_agy_with_a_closed_pipe_its_own_session_and_a_blocked_home(env):
    env.plan(["ok"])
    run_id = env.start()["run_id"]
    code, out = env.neon("call", "--run", run_id, "--step", "draft")
    assert code == 0 and out["state"] == "done"
    [call] = env.agy_calls()
    assert (call["stdin"], call["stdin_eof"], call["own_session"], call["token_blocked"]) == ("fifo", True, True, True)


def test_the_companion_starts_agy_with_a_closed_pipe_and_its_own_session(tmp_path):
    script = tmp_path / "agy.py"
    script.write_text("import json, os, stat, sys\n"
                      "mode = os.fstat(0).st_mode\n"
                      "print(json.dumps({'fifo': stat.S_ISFIFO(mode), 'chr': stat.S_ISCHR(mode),\n"
                      "                  'eof': stat.S_ISFIFO(mode) and os.read(0, 1) == b'',\n"
                      "                  'own_session': os.getsid(0) == os.getpid()}))\n")
    scratch, phase = tmp_path / "scratch", tmp_path / "phase"
    scratch.mkdir()
    phase.mkdir()
    home = agy_login.make_login_home(scratch / "home", str(tmp_path / "login"))
    code, timed_out = companion.run_process([sys.executable, str(script)], scratch, home, phase, 60)
    assert (code, timed_out) == (0, False)
    facts = json.loads((phase / "agy.jsonl").read_text())
    assert facts == {"fifo": True, "chr": False, "eof": True, "own_session": True}


FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


def _own_nodes(fn: ast.AST):
    """The nodes of a function's body, not descending into a function defined inside it."""
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, FUNCTION):
            stack.extend(ast.iter_child_nodes(node))


def _sets_home(node: ast.AST) -> bool:
    """A dict literal with the key "HOME", or a call with the keyword HOME= (env.update(HOME=...))."""
    if isinstance(node, ast.Dict):
        return any(isinstance(k, ast.Constant) and k.value == "HOME" for k in node.keys)
    return isinstance(node, ast.Call) and any(k.arg == "HOME" for k in node.keywords)


def _devnull_stdin(node: ast.AST) -> bool:
    return isinstance(node, ast.Call) and any(
        k.arg == "stdin" and isinstance(k.value, ast.Attribute) and k.value.attr == "DEVNULL" for k in node.keywords)


def _innermost(tree: ast.AST, test) -> set[str]:
    """Names of the functions whose own body (not a nested function's) holds a node passing `test`; module-level
    code counts as "<module>"."""
    found = {fn.name for fn in ast.walk(tree) if isinstance(fn, FUNCTION) and any(map(test, _own_nodes(fn)))}
    return found | ({"<module>"} if any(map(test, _own_nodes(tree))) else set())


def test_source_scan_no_agy_start_takes_dev_null_or_a_home_made_elsewhere():
    homes, devnulls, makers = set(), set(), set()
    for path in sorted(PACKAGE.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        homes |= {(path.name, name) for name in _innermost(tree, _sets_home)}
        devnulls |= {(path.name, name) for name in _innermost(tree, _devnull_stdin)}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and any(a.name == "make_plain_home" for a in node.names):
                assert node.module == "agy_home" and node.level == 1, f"{path.name} takes make_plain_home from {node.module}"
                makers.add(path.name)
            if isinstance(node, ast.Attribute) and node.attr == "symlink_to":
                raise AssertionError(f"{path.name} makes a HOME link itself; use agy_home.make_plain_home")
    assert homes == set(HOME_SITES), f"a new HOME for a child: {homes - set(HOME_SITES)}"
    assert devnulls == set(DEVNULL_SITES), f"a new start with stdin /dev/null: {devnulls - set(DEVNULL_SITES)}"
    assert makers == HOME_MAKERS


def test_the_home_maker_neon_mode_uses_blocks_the_token_paths(tmp_path):
    from neon_mode.agy_home import make_plain_home

    home = make_plain_home(tmp_path / "call", str(tmp_path / "login"))
    assert agy_login.token_blocked(home)
