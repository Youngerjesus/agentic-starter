"""``scripts/verify --regression`` runs side by side without waiting, share the worker budget, and keep their limits.

Nothing here waits for a set time: the shell runs are driven by a socket handshake and process exit. The runs folder
is always a folder of the test, and no real check runs."""
from __future__ import annotations

import fcntl
import importlib
import importlib.util
import json
import os
import socket
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
VERIFY = ROOT / "scripts" / "verify"
HELPER = ROOT / "scripts" / "verification" / "regression_runs.py"
GUARDIAN = ROOT / "scripts" / "verification" / "process_guardian.py"

# Logs every command. The runs helper is real; the guardian is real only with REAL_GUARDIAN; the fake regression
# pytest signals readiness over its stdin socket and lives until EOF. Its stdout goes to pytest.log.
FAKE_PYTHON = f"""#!{sys.executable}
import json, os, sys
argv = sys.argv[1:]
if argv[0] == {str(HELPER)!r}:
    import fcntl, runpy
    # Fail before a blocking flock could wait for the first run to finish.
    def check_lock(event, args):
        if event == "fcntl.flock" and not args[1] & (fcntl.LOCK_NB | fcntl.LOCK_UN):
            raise AssertionError("blocking registration lock")
    sys.addaudithook(check_lock)
    sys.argv = argv
    runpy.run_path(argv[0], run_name="__main__")
if argv[0] == "-c" and len(argv) == 3:
    os.execv(sys.executable, [sys.executable, *argv])
if argv[:2] == ["-m", "scripts.verification.regression_entry"]:
    from contextlib import nullcontext
    from pathlib import Path
    from types import SimpleNamespace
    sys.path.insert(0, os.getcwd())
    from scripts.verification import pipe_capacity, regression_candidate, regression_entry, regression_inventory
    from scripts.verification import regression_isolation

    sys.executable = sys.argv[0]
    original_find_spec = regression_entry.importlib.util.find_spec
    regression_entry.importlib.util.find_spec = (
        lambda name: None if name == "xdist" and os.environ.get("NO_XDIST") else
        True if name == "xdist" else original_find_spec(name))
    pipe_capacity.capacity = lambda: int(os.environ.get("FAKE_PIPE_BYTES", "65536"))
    regression_candidate.snapshot = lambda root: nullcontext(
        SimpleNamespace(root=root, cache=Path(os.environ["VERIFY_PYCACHE_DIR"]),
                        candidate="probe", commit="probe", verify=lambda: None))
    regression_inventory.discover = lambda root: {{
        "files": ["tests/example.py"], "separate": [], "errors": [], "required_roots_disabled": False,
    }}
    regression_isolation.isolated_command = lambda command, **_: (command, os.environ.copy())
    # The common-check commands are covered by the entry-point tests. Only the real worker command can block us.
    commands = regression_entry.pytest_commands
    regression_entry.pytest_commands = lambda root, workers: ([], commands(root, workers)[1])
    try:
        raise SystemExit(regression_entry.main(argv[2:]))
    finally:
        regression_entry.release_registration()
if argv[0] == "-c":
    raise SystemExit(int(os.environ.get("NO_XDIST", "0")))
if argv[0].endswith("/pipe_capacity.py"):
    print(os.environ.get("FAKE_PIPE_BYTES", "65536"))
    raise SystemExit(0)
with open(os.environ["CAPTURE"], "a") as log:
    log.write(json.dumps({{"argv": argv, "budget": os.environ.get("VERIFY_WORKER_BUDGET")}}) + "\\n")
if argv[0] == {str(GUARDIAN)!r} and os.environ.get("REAL_GUARDIAN"):
    os.execv(sys.executable, [sys.executable, *argv])
if "scripts.verification.regression_plugin" in argv and os.environ.get("READY"):
    try:
        os.fstat(9)
        fd9 = True
    except OSError:
        fd9 = False
    ready = json.dumps({{"fd9": fd9}})
    print("READY", ready, flush=True)
    os.write(0, (ready + "\\n").encode())
    sys.stdin.read()
if argv[0] == {str(GUARDIAN)!r} or "scripts.verification.regression_plugin" in argv:
    from pathlib import Path
    request_path = Path(os.environ["VERIFY_REGRESSION_REQUEST"])
    request = json.loads(request_path.read_text())
    result = {{key: request[key] for key in ("mode", "scopes", "seed", "candidate")}}
    tests = ["tests/example.py::test_probe"]
    result.update(status="passed", exitstatus=0, population=tests, selected=tests, executed=tests,
                  execution_count_complete=True, unverified={{}},
                  failed=[], errors=[])
    request_path.with_name("result.json").write_text(json.dumps(result))
"""


def load_helper():
    spec = importlib.util.spec_from_file_location("regression_runs", HELPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HALF = max(1, (os.sysconf("SC_NPROCESSORS_ONLN") or 2) // 2)


class CountTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.runs = load_helper()
        self.folder = Path(directory.name)
        self.own = self.folder / ".verify-regression-run-0000000000"
        self.own.touch(mode=0o600)
        self.fd = os.open(self.own, os.O_RDWR)
        self.addCleanup(os.close, self.fd)

    def open(self, number: int) -> tuple[Path, int]:
        path = self.folder / f".verify-regression-run-{number:010}"
        path.touch(mode=0o600)
        path.write_bytes(self.runs.REGISTRATION_MARKER)
        fd = os.open(path, os.O_RDWR)
        self.addCleanup(os.close, fd)
        return path, fd

    def test_a_run_alone_counts_one(self) -> None:
        self.assertEqual(self.runs.register(self.fd, self.own), 1)

    def test_a_run_holding_its_file_counts_and_an_ended_one_is_removed(self) -> None:
        going, fd = self.open(1)
        fcntl.flock(fd, fcntl.LOCK_EX)
        ended, _ = self.open(2)
        os.utime(ended, (1, 1))
        flock = fcntl.flock

        def nonblocking(fd, flags):
            self.assertTrue(flags & fcntl.LOCK_NB)
            return flock(fd, flags)

        with mock.patch.object(fcntl, "flock", nonblocking):
            self.assertEqual(self.runs.register(self.fd, self.own, now=100), 2)
        self.assertEqual(set(self.folder.iterdir()), {going, self.own})

    def test_a_run_that_is_starting_counts_before_it_holds_its_file(self) -> None:
        starting, _ = self.open(1)
        os.utime(starting, (100, 100))
        self.assertEqual(self.runs.register(self.fd, self.own, now=100), 2)
        self.assertTrue(starting.exists())

    def test_release_keeps_a_link_that_replaced_the_registration_path(self) -> None:
        self.runs.register(self.fd, self.own)
        original = self.own.with_suffix(".moved")
        self.own.rename(original)
        self.own.symlink_to(original)
        self.runs.unlink_registration(self.own, self.fd)
        self.assertTrue(self.own.is_symlink())
        self.assertEqual(original.read_bytes(), self.runs.REGISTRATION_MARKER)


class VerifyRunsTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.runs = self.root / "runs"
        self.python = self.root / "python"
        self.python.write_text(FAKE_PYTHON, encoding="utf-8")
        self.python.chmod(0o755)

    def environment(self, name: str, **extra: str) -> dict[str, str]:
        environment = {key: value for key, value in os.environ.items() if not key.startswith("VERIFY_")}
        environment.update(
            PYTHON=str(self.python), CAPTURE=str(self.root / name), VERIFY_REGRESSION_RUNS_DIR=str(self.runs),
            VERIFY_PYCACHE_DIR=str(self.root / "pycache"), PYTEST_ADDOPTS="",
            VERIFY_REGRESSION_OUTPUT_DIR=str(self.root / "output"))
        environment.update(extra)
        return environment

    def start(self, name: str, **extra: str) -> subprocess.Popen[str]:
        process = subprocess.Popen(
            [str(VERIFY), "--regression"], cwd=ROOT, env=self.environment(name, **extra), text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)

        def stop() -> None:
            # EOF lets fake pytest finish and the guardian reap it even after an assertion.
            if process.returncode is None:
                process.communicate()
            else:
                process.stdin.close()
                process.stdout.close()
        self.addCleanup(stop)
        return process

    def finish(self, process: subprocess.Popen[str], status: int) -> str:
        output, _ = process.communicate()
        self.assertEqual(process.returncode, status, output)
        self.assertNotIn("blocking registration lock", output)
        return output

    def commands(self, name: str) -> list[dict]:
        path = self.root / name
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def guardian_call(self, name: str) -> dict:
        return next(call for call in self.commands(name) if call["argv"][0] == str(GUARDIAN))

    def other_run(self) -> int:
        """A file held as another run's would be."""
        self.runs.mkdir(exist_ok=True)
        path = self.runs / ".verify-regression-run-0123456789"
        path.touch(mode=0o600)
        path.write_bytes(load_helper().REGISTRATION_MARKER)
        fd = os.open(path, os.O_RDWR)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        return fd

    def test_a_second_run_goes_at_once_and_the_two_share_the_budget(self) -> None:
        self.runs.mkdir()
        notes = self.runs / "project-notes.md"
        lookalike = self.runs / ".verify-regression-run-AAAAAAAAAA"
        for path in (notes, lookalike):
            path.touch(mode=0o600)
            path.write_text("keep", encoding="utf-8")
            os.utime(path, (1, 1))
        target = self.root / "target"
        target.touch(mode=0o600)
        target.write_bytes(load_helper().REGISTRATION_MARKER)
        os.utime(target, (1, 1))
        link = self.runs / ".verify-regression-run-BBBBBBBBBB"
        link.symlink_to(target)
        hardlink = self.runs / ".verify-regression-run-CCCCCCCCCC"
        os.link(target, hardlink)

        # Keep launcher output off pipes while waiting for the worker's independent signal.
        log = self.enterContext(tempfile.TemporaryFile(mode="w+t"))
        parent, child = socket.socketpair()
        with parent, child:
            first = self.enterContext(subprocess.Popen(
                [str(VERIFY), "--regression"], cwd=ROOT, start_new_session=True,
                env=self.environment("first", READY="1", REAL_GUARDIAN="1"),
                stdin=child, stdout=log, stderr=subprocess.STDOUT))
            child.close()  # Startup failure must deliver EOF to the reader.
            with parent.makefile("rb") as reader:
                ready = reader.readline()
            if not ready:
                first.wait()
                log.seek(0)
                self.fail(f"first run exited before starting pytest: {log.read()}")
            self.assertFalse(json.loads(ready)["fd9"])
            output = self.finish(self.start("second"), 0)
            self.assertEqual(self.guardian_call("first")["budget"], str(HALF))
            self.assertEqual(self.guardian_call("second")["budget"], str(max(1, HALF // 2)))
            if HALF > 1:
                self.assertIn("다른 회귀 1개와 함께", output)
            self.assertIsNone(first.poll())  # still running when the second finished
        # Closing parent releases pytest before the registered Popen cleanup, even on assertion failure.
        status = first.wait()
        log.seek(0)
        first_output = log.read()
        self.assertEqual(status, 0, first_output)
        self.assertNotIn("blocking registration lock", first_output)
        self.assertEqual(set(self.runs.iterdir()), {notes, lookalike, link, hardlink})
        self.assertEqual(notes.read_text(), "keep")
        self.assertEqual(lookalike.read_text(), "keep")
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_bytes(), load_helper().REGISTRATION_MARKER)

    def test_a_budget_the_caller_set_is_kept_and_the_default_is_shared(self) -> None:
        self.other_run()
        output = self.finish(self.start("caller", VERIFY_WORKER_BUDGET="4"), 0)
        self.assertEqual(self.guardian_call("caller")["budget"], "4")
        self.assertIn("지정값 4 그대로", output)
        self.finish(self.start("default"), 0)
        self.assertEqual(self.guardian_call("default")["budget"], str(max(1, HALF // 2)))

    def test_a_runs_folder_that_cannot_be_written_leaves_the_run_alone(self) -> None:
        self.runs.write_text("")  # a file where the folder should be
        output = self.finish(self.start("alone"), 0)
        self.assertEqual(self.guardian_call("alone")["budget"], str(HALF))
        self.assertIn("혼자 도는 것으로 봅니다", output)

    def test_the_time_limit_is_preserved_with_different_worker_budgets(self) -> None:
        for index, (extra, timeout, budget) in enumerate((
            ({"VERIFY_WORKER_BUDGET": "2"}, "300", "2"),
            ({"VERIFY_WORKER_BUDGET": "1"}, "300", "1"),
            ({"VERIFY_WORKER_BUDGET": "2", "NO_XDIST": "1"}, "300", "1"),
            ({"VERIFY_WORKER_BUDGET": "6"}, "300", "6"),
            ({"VERIFY_WORKER_BUDGET": "20"}, "300", "20"),
            ({"VERIFY_WORKER_BUDGET": "2", "VERIFY_REGRESSION_TIMEOUT_SECONDS": "7"}, "7", "2"),
        )):
            with self.subTest(extra=extra):
                self.finish(self.start(f"run-{index}", **extra), 0)
                call = self.guardian_call(f"run-{index}")
                self.assertEqual(call["argv"][call["argv"].index("--timeout-seconds") + 1], timeout)
                self.assertEqual(call["budget"], budget)

    def test_empty_timeout_and_term_grace_use_the_guardian_defaults(self) -> None:
        process = self.start("empty", VERIFY_REGRESSION_TIMEOUT_SECONDS="",
                             VERIFY_REGRESSION_TERM_GRACE_SECONDS="")
        self.finish(process, 0)
        argv = self.guardian_call("empty")["argv"]
        self.assertEqual(argv[argv.index("--timeout-seconds") + 1], "300")
        self.assertEqual(argv[argv.index("--term-grace-seconds") + 1], "1.0")

    def test_a_machine_short_of_pipe_memory_is_said_and_a_stuck_test_gets_its_stacks_printed(self) -> None:
        for index, (extra, warned, seconds) in enumerate((
            ({}, False, "300"),
            ({"FAKE_PIPE_BYTES": "512", "VERIFY_HANG_TRACE_SECONDS": "45"}, True, "45"),
            ({"FAKE_PIPE_BYTES": "16384"}, False, "300"),
        )):
            with self.subTest(extra=extra):
                process = self.start(f"pipes-{index}", **extra)
                output, _ = process.communicate()
                self.assertEqual(process.returncode, 0, output)
                self.assertEqual("새 파이프가 512바이트만" in output, warned, output)
                argv = self.guardian_call(f"pipes-{index}")["argv"]
                self.assertIn(f"faulthandler_timeout={seconds}", argv)


class PipeCapacityTest(unittest.TestCase):
    def test_the_probe_counts_what_a_new_pipe_takes(self) -> None:
        spec = importlib.util.spec_from_file_location("pipe_capacity", HELPER.with_name("pipe_capacity.py"))
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        taken = module.capacity()
        self.assertTrue(0 < taken <= module.LIMIT, taken)


if __name__ == "__main__":
    unittest.main()
