from __future__ import annotations

import concurrent.futures
import errno
import fcntl
from contextlib import redirect_stderr
import importlib.util
import io
import json
import hashlib
import os
from pathlib import Path
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
GUARDIAN = ROOT / "scripts" / "verification" / "process_guardian.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "process_tree_fixture.py"


def wait_until(predicate, *, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            raise AssertionError("condition was not satisfied before timeout")
        time.sleep(0.01)


def wait_for_json(record: Path, *, timeout: float = 10.0) -> dict[str, object]:
    payload: dict[str, object] = {}

    def ready() -> bool:
        nonlocal payload
        try:
            payload = json.loads(record.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return True

    wait_until(ready, timeout=timeout)
    return payload


def group_is_absent(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def process_is_absent(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def read_process_stderr_until(
    process: subprocess.Popen[str], marker: str, *, timeout: float
) -> str:
    assert process.stderr is not None
    selector = selectors.DefaultSelector()
    selector.register(process.stderr, selectors.EVENT_READ)
    deadline = time.monotonic() + timeout
    observed = ""
    try:
        while marker not in observed:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"stderr marker was not observed: {marker}")
            events = selector.select(remaining)
            if not events:
                raise TimeoutError(f"stderr marker was not observed: {marker}")
            chunk = os.read(process.stderr.fileno(), 4096)
            if not chunk:
                raise RuntimeError(f"process stderr closed before marker: {marker}")
            observed += chunk.decode(errors="replace")
        return observed
    finally:
        selector.close()


def terminate_and_reap(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
    try:
        process.communicate(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate(timeout=2)


def load_guardian_module():
    spec = importlib.util.spec_from_file_location("process_guardian", GUARDIAN)
    if spec is None or spec.loader is None:
        raise AssertionError("guardian module could not be loaded")
    guardian = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = guardian
    spec.loader.exec_module(guardian)
    return guardian


class GuardianIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.tmp_parent = self.root / "guardian-runs"
        self.tmp_parent.mkdir()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def stop_guardian(self, process: subprocess.Popen[str], record: Path) -> None:
        if process.poll() is None:
            process.send_signal(signal.SIGTERM)
        try:
            process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            pass

        payload: dict[str, object] | None = None
        if record.exists():
            payload = json.loads(record.read_text(encoding="utf-8"))
            pgid = int(payload["pgid"])
            if (
                pgid > 0
                and pgid == int(payload["pid"])
                and pgid != os.getpgrp()
            ):
                try:
                    os.killpg(pgid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                else:
                    deadline = time.monotonic() + 0.5
                    while not group_is_absent(pgid) and time.monotonic() < deadline:
                        time.sleep(0.01)
                    if not group_is_absent(pgid):
                        os.killpg(pgid, signal.SIGKILL)
                        wait_until(lambda: group_is_absent(pgid))

        if process.poll() is None:
            process.kill()
        if payload is not None and "guardian_pid" in payload:
            guardian_pid = int(payload["guardian_pid"])
            if guardian_pid > 0 and guardian_pid != os.getpid() and not process_is_absent(guardian_pid):
                try:
                    os.kill(guardian_pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                deadline = time.monotonic() + 0.3
                while not process_is_absent(guardian_pid) and time.monotonic() < deadline:
                    time.sleep(0.01)
                if not process_is_absent(guardian_pid):
                    try:
                        os.kill(guardian_pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    wait_until(lambda: process_is_absent(guardian_pid))
        if payload is not None and "descendant_pid" in payload:
            descendant_pid = int(payload["descendant_pid"])
            if descendant_pid > 0 and descendant_pid != os.getpid() and not process_is_absent(descendant_pid):
                try:
                    os.kill(descendant_pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        try:
            process.communicate(timeout=2)
        except Exception:
            pass

        if payload is not None:
            run_tmpdir = Path(str(payload["tmpdir"]))
            allowed_parents = {self.tmp_parent.resolve(), Path(tempfile.gettempdir()).resolve()}
            if (
                (run_tmpdir.exists() or run_tmpdir.is_symlink())
                and run_tmpdir.parent.resolve() in allowed_parents
                and run_tmpdir.name.startswith("guardian-run-")
            ):
                if run_tmpdir.is_symlink():
                    run_tmpdir.unlink()
                else:
                    shutil.rmtree(run_tmpdir)

    def guardian_command(
        self,
        mode: str,
        record: Path,
        *,
        code: int = 0,
        timeout: float = 5.0,
        grace: float = 0.15,
        ready_file: Path | None = None,
    ) -> list[str]:
        command = [
            sys.executable,
            str(GUARDIAN),
            "--timeout-seconds",
            str(timeout),
            "--term-grace-seconds",
            str(grace),
            "--poll-interval-seconds",
            "0.01",
            "--tmp-parent",
            str(self.tmp_parent),
        ]
        if ready_file is not None:
            command.extend(
                [
                    "--ready-file",
                    str(ready_file),
                    "--readiness-timeout-seconds",
                    "5",
                ]
            )
        command.extend([
            "--",
            sys.executable,
            str(FIXTURE),
            mode,
            str(record),
            "--code",
            str(code),
        ])
        return command

    def run_guardian(
        self,
        mode: str,
        *,
        code: int = 0,
        timeout: float = 5.0,
        process_timeout: float = 10.0,
        record: Path | None = None,
        wait_for_record_before_timeout: bool = False,
        arm_timeout_after_record: bool = False,
    ):
        record = record or self.root / f"{mode}-{time.monotonic_ns()}.json"
        process = subprocess.Popen(
            self.guardian_command(
                mode,
                record,
                code=code,
                timeout=timeout,
                ready_file=record if arm_timeout_after_record else None,
            ),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_guardian, process, record)
        try:
            if wait_for_record_before_timeout:
                wait_for_json(record, timeout=5.0)
            stdout, stderr = process.communicate(timeout=process_timeout)
        except BaseException:
            self.stop_guardian(process, record)
            raise
        result = subprocess.CompletedProcess(
            process.args, process.returncode, stdout=stdout, stderr=stderr
        )
        payload = json.loads(record.read_text(encoding="utf-8"))
        return result, payload

    def wait_payload(self, record: Path, timeout: float = 10.0) -> dict[str, object]:
        return wait_for_json(record, timeout=timeout)

    def assert_run_tmp_removed(self, payload: dict[str, object]) -> None:
        self.assertFalse(Path(str(payload["tmpdir"])).exists())

    def assert_group_absent(self, payload: dict[str, object]) -> None:
        self.assertTrue(group_is_absent(int(payload["pgid"])), payload)

    def test_normal_success_preserves_status_and_removes_run_tmpdir(self) -> None:
        result, payload = self.run_guardian("exit")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_run_tmp_removed(payload)
        self.assert_group_absent(payload)

    def test_child_nonzero_status_is_preserved(self) -> None:
        result, payload = self.run_guardian("exit", code=23)
        self.assertEqual(result.returncode, 23, result.stderr)
        self.assert_run_tmp_removed(payload)
        self.assert_group_absent(payload)

    def test_nested_read_only_tree_is_removed_and_success_status_is_preserved(self) -> None:
        result, payload = self.run_guardian("immutable-tree")
        self.assertEqual(payload["artifact_mode"], 0o444)
        self.assertEqual(payload["nested_mode"], 0o555)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_run_tmp_removed(payload)
        self.assert_group_absent(payload)

    def test_nested_read_only_tree_is_removed_and_nonzero_status_is_preserved(self) -> None:
        result, payload = self.run_guardian("immutable-tree", code=41)
        self.assertEqual(payload["artifact_mode"], 0o444)
        self.assertEqual(payload["nested_mode"], 0o555)
        self.assertEqual(result.returncode, 41, result.stderr)
        self.assert_run_tmp_removed(payload)
        self.assert_group_absent(payload)

    def test_fast_exit_is_race_free_across_repeated_real_processes(self) -> None:
        def run_iteration(iteration: int) -> tuple[int, int, str]:
            result = subprocess.run(
                [
                    sys.executable,
                    str(GUARDIAN),
                    "--timeout-seconds",
                    "2",
                    "--tmp-parent",
                    str(self.tmp_parent),
                    "--",
                    "/usr/bin/true",
                ],
                text=True,
                capture_output=True,
                check=False,
                timeout=5,
            )
            return iteration, result.returncode, result.stderr

        workers = min(24, max(4, (os.cpu_count() or 4) * 2))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(run_iteration, i) for i in range(200)]
            for future in concurrent.futures.as_completed(futures):
                iteration, returncode, stderr = future.result()
                self.assertEqual(returncode, 0, f"iteration={iteration}: {stderr}")
        self.assertEqual(list(self.tmp_parent.iterdir()), [])

    def test_leader_exit_before_pgid_discovery_still_cleans_same_group_descendant(self) -> None:
        guardian = load_guardian_module()
        record = self.root / "leader-before-capture.json"
        real_getpgid = guardian.os.getpgid

        def fail_child_discovery(pid: int) -> int:
            if pid == os.getppid():
                return real_getpgid(pid)
            raise ProcessLookupError(errno.ESRCH, "leader already exited")

        try:
            with mock.patch.object(guardian.os, "getpgid", side_effect=fail_child_discovery):
                result = guardian.main(
                    self.guardian_command("linger", record, code=17)[2:]
                )
        finally:
            if record.exists():
                payload = json.loads(record.read_text(encoding="utf-8"))
                pgid = int(payload["pgid"])
                if not group_is_absent(pgid):
                    os.killpg(pgid, signal.SIGKILL)
                    wait_until(lambda: group_is_absent(pgid))
        self.assertEqual(result, 17)
        self.assertTrue(record.exists())
        self.assert_group_absent(json.loads(record.read_text(encoding="utf-8")))

    def test_leader_exit_with_lingering_descendant_cleans_the_group(self) -> None:
        result, payload = self.run_guardian("linger", code=17)
        self.assertEqual(result.returncode, 17, result.stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_term_ignoring_descendant_forces_kill(self) -> None:
        result, payload = self.run_guardian("ignore-term", code=19)
        self.assertEqual(result.returncode, 19, result.stderr)
        self.assertIn("escalating to SIGKILL", result.stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_absolute_timeout_returns_124_and_leaves_no_owned_group(self) -> None:
        result, payload = self.run_guardian(
            "hold", timeout=0.15, arm_timeout_after_record=True
        )
        self.assertEqual(result.returncode, 124, result.stderr)
        self.assertIn("absolute timeout", result.stderr)
        self.assertIn("readiness observed", result.stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_timeout_removes_nested_read_only_tree(self) -> None:
        result, payload = self.run_guardian(
            "immutable-hold", timeout=0.15, arm_timeout_after_record=True
        )
        self.assertEqual(payload["artifact_mode"], 0o444)
        self.assertEqual(payload["nested_mode"], 0o555)
        self.assertEqual(result.returncode, 124, result.stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_run_guardian_timeout_cleans_owned_group_before_reraising(self) -> None:
        record = self.root / "test-harness-timeout.json"
        with self.assertRaises(subprocess.TimeoutExpired):
            self.run_guardian(
                "hold",
                timeout=30,
                process_timeout=0.2,
                record=record,
                wait_for_record_before_timeout=True,
            )
        payload = json.loads(record.read_text(encoding="utf-8"))
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_original_parent_loss_cleans_the_owned_group(self) -> None:
        record = self.root / "parent-loss.json"
        guardian_pid_file = self.root / "guardian.pid"
        guardian_log = self.root / "guardian.log"
        launcher = subprocess.Popen(
            [
                sys.executable,
                "-c",
                (
                    "import pathlib,subprocess,sys,time; "
                    "log=open(sys.argv[2], 'w'); "
                    "p=subprocess.Popen(sys.argv[3:], stdout=log, stderr=subprocess.STDOUT); "
                    "pathlib.Path(sys.argv[1]).write_text(str(p.pid)); "
                    "time.sleep(60)"
                ),
                str(guardian_pid_file),
                str(guardian_log),
                *self.guardian_command("immutable-hold", record, timeout=30),
            ],
        )
        payload = wait_for_json(record)
        wait_until(guardian_pid_file.exists)
        guardian_pid = int(guardian_pid_file.read_text(encoding="utf-8"))
        launcher.kill()
        launcher.wait(timeout=3)
        wait_until(lambda: group_is_absent(int(payload["pgid"])))
        wait_until(lambda: not Path(str(payload["tmpdir"])).exists())
        wait_until(lambda: process_is_absent(guardian_pid))
        log = guardian_log.read_text(encoding="utf-8")
        self.assertIn("original parent was lost", log)
        self.assertIn("cleanup started (original status 125)", log)
        self.assertIn("exiting status=125", log)

    def test_repeated_cooperative_signal_cleanup_is_idempotent(self) -> None:
        record = self.root / "repeated-signal.json"
        process = subprocess.Popen(
            self.guardian_command("hold", record),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_guardian, process, record)
        payload = self.wait_payload(record)
        os.kill(process.pid, signal.SIGTERM)
        try:
            os.kill(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        _, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM, stderr)
        self.assertEqual(stderr.count("cleanup started"), 1, stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_concurrent_runs_are_isolated_and_cancellation_does_not_cross_kill(self) -> None:
        records = [self.root / "concurrent-a.json", self.root / "concurrent-b.json"]
        processes = [
            subprocess.Popen(
                self.guardian_command("hold", record),
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            for record in records
        ]
        for process, record in zip(processes, records, strict=True):
            self.addCleanup(self.stop_guardian, process, record)
        payloads = [self.wait_payload(record) for record in records]
        self.assertNotEqual(payloads[0]["pgid"], payloads[1]["pgid"])
        self.assertNotEqual(payloads[0]["tmpdir"], payloads[1]["tmpdir"])

        processes[0].send_signal(signal.SIGTERM)
        processes[0].communicate(timeout=5)
        self.assertEqual(processes[0].returncode, 128 + signal.SIGTERM)
        self.assertIsNone(processes[1].poll())
        self.assertFalse(group_is_absent(int(payloads[1]["pgid"])))

        processes[1].send_signal(signal.SIGTERM)
        processes[1].communicate(timeout=5)
        self.assertEqual(processes[1].returncode, 128 + signal.SIGTERM)
        for payload in payloads:
            self.assert_group_absent(payload)
            self.assert_run_tmp_removed(payload)

    def test_tmpdir_cleanup_failure_is_explicit_and_does_not_follow_symlink(self) -> None:
        result, payload = self.run_guardian("replace-tmpdir-with-symlink")
        self.assertEqual(result.returncode, 70, result.stderr)
        self.assertIn("original status 0", result.stderr)
        self.assertIn("run TMPDIR cleanup failed", result.stderr)
        self.assertTrue(Path(str(payload["marker"])).exists())

    def test_tmpdir_inode_replacement_overrides_nonzero_and_reports_original_status(self) -> None:
        result, payload = self.run_guardian("replace-tmpdir-with-directory", code=31)
        self.assertEqual(result.returncode, 70, result.stderr)
        self.assertIn("original status 31", result.stderr)
        self.assertIn("run TMPDIR cleanup failed", result.stderr)
        self.assertTrue(Path(str(payload["tmpdir"])).is_dir())

    def test_signal_status_uses_shell_compatible_mapping(self) -> None:
        record = self.root / "signal-status.json"
        process = subprocess.Popen(
            self.guardian_command("hold", record),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_guardian, process, record)
        wait_for_json(record)
        process.send_signal(signal.SIGHUP)
        _, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 128 + signal.SIGHUP, stderr)

    def test_signal_removes_nested_read_only_tree(self) -> None:
        record = self.root / "immutable-signal.json"
        process = subprocess.Popen(
            self.guardian_command("immutable-hold", record),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_guardian, process, record)
        payload = wait_for_json(record)
        process.send_signal(signal.SIGTERM)
        _, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 128 + signal.SIGTERM, stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_child_signal_uses_shell_compatible_mapping(self) -> None:
        result, payload = self.run_guardian("signal-self")
        self.assertEqual(result.returncode, 128 + signal.SIGUSR1, result.stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_spawn_failure_returns_127_without_a_temp_leak(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(GUARDIAN),
                "--timeout-seconds",
                "2",
                "--tmp-parent",
                str(self.tmp_parent),
                "--",
                str(self.root / "missing-executable"),
            ],
            text=True,
            capture_output=True,
            check=False,
            timeout=3,
        )
        self.assertEqual(result.returncode, 127, result.stderr)
        self.assertIn("child spawn failed", result.stderr)
        self.assertEqual(list(self.tmp_parent.iterdir()), [])

    def test_verify_parent_loss_triggers_guardian_cleanup(self) -> None:
        self.check_verify_guardian_exit(signal.SIGKILL, -signal.SIGKILL, 125)

    def test_verify_termination_forwards_signal_and_cleans_guardian_group(self) -> None:
        self.check_verify_guardian_exit(signal.SIGTERM, 128 + signal.SIGTERM, 128 + signal.SIGTERM)

    def test_verify_preserves_nonzero_status_and_cleans_guardian_group(self) -> None:
        self.check_verify_guardian_exit(None, 37, 37)

    def check_verify_guardian_exit(self, signum: int | None, verify_status: int, guardian_status: int) -> None:
        record = self.root / "verify-exit.json"
        shim = self.root / "python-parent-loss-shim"
        shim.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, pathlib, signal, subprocess, sys\n"
            "real_python = os.environ['REAL_PYTHON']\n"
            "if sys.argv[1:3] == ['-m', 'scripts.verification.regression_entry']:\n"
            "    sys.path.insert(0, os.getcwd())\n"
            "    from scripts.verification import regression_entry\n"
            "    sys.executable = sys.argv[0]\n"
            "    def run_probe(root, run_dir, request, result, runner):\n"
            "        return runner.run([sys.executable, 'pytest-probe'], root=root, env=os.environ.copy(),\n"
            "                          temp=run_dir, guardian=root / 'scripts/verification/process_guardian.py')\n"
            "    regression_entry.run_candidate = run_probe\n"
            "    raise SystemExit(regression_entry.main(sys.argv[3:]))\n"
            f"guardian = {str(GUARDIAN)!r}\n"
            f"fixture = {str(FIXTURE)!r}\n"
            f"record = pathlib.Path({str(record)!r})\n"
            "if len(sys.argv) > 1 and str(pathlib.Path(sys.argv[1]).resolve()) == guardian:\n"
            "    os.execv(real_python, [real_python, *sys.argv[1:]])\n"
            "if sys.argv[1:] == ['pytest-probe']:\n"
            "    child = subprocess.Popen([real_python, fixture, 'descendant-ignore', str(record)], stdout=subprocess.PIPE, text=True)\n"
            "    assert child.stdout is not None\n"
            "    assert child.stdout.readline().strip() == 'READY'\n"
            "    record.write_text(json.dumps({'pid': os.getpid(), 'pgid': os.getpgrp(), 'tmpdir': os.environ['TMPDIR'], 'descendant_pid': child.pid, 'guardian_pid': os.getppid()}))\n"
            f"    if {signum is None!r}: raise SystemExit(37)\n"
            "    while True:\n"
            "        signal.pause()\n"
            "raise SystemExit(0)\n",
            encoding="utf-8",
        )
        shim.chmod(0o755)
        environment = os.environ.copy()
        environment["PYTHON"] = str(shim)
        environment["REAL_PYTHON"] = sys.executable
        environment["VERIFY_REGRESSION_RUNS_DIR"] = str(record.parent / "runs")
        environment["VERIFY_REGRESSION_OUTPUT_DIR"] = str(record.parent / "output")
        environment["VERIFY_REGRESSION_TIMEOUT_SECONDS"] = "30"
        environment["VERIFY_REGRESSION_TERM_GRACE_SECONDS"] = "0.2"
        process = subprocess.Popen(
            [str(ROOT / "scripts" / "verify"), "--regression"],
            cwd=ROOT,
            env=environment,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        self.addCleanup(self.stop_guardian, process, record)
        payload = self.wait_payload(record, timeout=25)
        guardian_pid = int(payload["guardian_pid"])
        self.assertNotEqual(process.pid, guardian_pid)

        if signum is not None:
            process.send_signal(signum)
        stdout, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, verify_status, stdout + stderr)
        wait_until(lambda: process_is_absent(guardian_pid))
        if signum == signal.SIGKILL:
            self.assertIn("original parent was lost", stderr)
        self.assertIn(f"exiting status={guardian_status}", stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_repeated_signals_during_active_cleanup_remain_idempotent(self) -> None:
        record = self.root / "active-cleanup-signal.json"
        process = subprocess.Popen(
            self.guardian_command(
                "hold-with-ignore-descendant", record, grace=0.15
            ),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.stop_guardian, process, record)
        payload = wait_for_json(record)
        process.send_signal(signal.SIGTERM)
        observed = read_process_stderr_until(
            process, "cleanup started", timeout=2.0
        )
        process.send_signal(signal.SIGHUP)
        process.send_signal(signal.SIGTERM)
        _, remaining_stderr = process.communicate(timeout=5)
        stderr = observed + remaining_stderr
        self.assertEqual(process.returncode, 128 + signal.SIGTERM, stderr)
        self.assertEqual(stderr.count("cleanup started"), 1, stderr)
        self.assert_group_absent(payload)
        self.assert_run_tmp_removed(payload)

    def test_bounded_stderr_observation_times_out_on_partial_line(self) -> None:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys,time; sys.stderr.write('partial'); sys.stderr.flush(); time.sleep(5)",
            ],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(terminate_and_reap, process)
        started = time.monotonic()
        with self.assertRaises(TimeoutError):
            read_process_stderr_until(process, "never", timeout=0.1)
        self.assertLess(time.monotonic() - started, 1.0)
        process.kill()
        process.communicate(timeout=3)

    def test_non_finite_timeout_is_rejected_before_spawn(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                str(GUARDIAN),
                "--timeout-seconds",
                "nan",
                "--tmp-parent",
                str(self.tmp_parent),
                "--",
                "/usr/bin/true",
            ],
            text=True,
            capture_output=True,
            check=False,
            timeout=3,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("must be finite", result.stderr)
        self.assertEqual(list(self.tmp_parent.iterdir()), [])


class GuardianSafetyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.guardian = load_guardian_module()

    def test_unsafe_identity_fails_before_any_group_signal(self) -> None:
        cases = {
            "nonpositive-child-pid": (0, 43210, 43211, 43212),
            "nonpositive-child-pgid": (43210, 0, 43211, 43212),
            "pgid-not-child-pid": (43210, 43213, 43211, 43212),
            "guardian-overlap": (43210, 43210, 43210, 43212),
            "caller-overlap": (43210, 43210, 43211, 43210),
        }
        for name, values in cases.items():
            with self.subTest(name=name):
                identity = self.guardian.SpawnIdentity(*values)
                with mock.patch.object(self.guardian.os, "killpg") as killpg:
                    result = self.guardian.cleanup_owned_group(
                        identity, term_grace=0.01, poll_interval=0.001
                    )
                self.assertEqual(result.status, 126)
                killpg.assert_not_called()

    def test_darwin_zombie_after_term_is_reaped_and_proved_absent_without_kill(self) -> None:
        identity = self.guardian.SpawnIdentity(43210, 43210, 43211, 43212)
        reap = mock.Mock(return_value=0)
        with mock.patch.object(
            self.guardian.os,
            "killpg",
            side_effect=[
                None,
                None,
                PermissionError(errno.EPERM, "zombie leader"),
                ProcessLookupError(errno.ESRCH, "group absent"),
            ],
        ) as killpg:
            result = self.guardian.cleanup_owned_group(
                identity,
                term_grace=0.01,
                poll_interval=0.001,
                reap_direct_child=reap,
            )
        self.assertIsNone(result.status)
        self.assertEqual(
            [call.args[1] for call in killpg.call_args_list],
            [0, signal.SIGTERM, 0, 0],
        )

    def test_read_only_preflight_error_reports_original_status_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned"
            path.mkdir()
            marker = path / "marker"
            marker.write_bytes(b"unchanged")
            temp_identity = self.guardian._capture_temp_identity(path)
            child = mock.Mock()
            child.poll.return_value = 29
            coordinator = self.guardian.CleanupCoordinator(
                child=child,
                spawn_identity=self.guardian.SpawnIdentity(
                    43210, 43210, 43211, 43212
                ),
                temp_identity=temp_identity,
                term_grace=0.01,
                poll_interval=0.001,
            )
            stderr = io.StringIO()
            try:
                with (
                    mock.patch.object(
                        self.guardian.os,
                        "killpg",
                        side_effect=ProcessLookupError(errno.ESRCH, "absent"),
                    ),
                    mock.patch.object(
                        self.guardian.os,
                        "listdir",
                        side_effect=PermissionError(errno.EACCES, "list denied"),
                    ),
                    redirect_stderr(stderr),
                ):
                    status = coordinator.run_once(29)
                self.assertEqual(status, 70)
                self.assertEqual(marker.read_bytes(), b"unchanged")
                self.assertIn("run TMPDIR cleanup failed", stderr.getvalue())
                self.assertIn("original status 29", stderr.getvalue())
            finally:
                self.guardian._close_temp_identity(temp_identity)

    def test_probe_permission_error_fails_without_sending_term_or_kill(self) -> None:
        identity = self.guardian.SpawnIdentity(
            child_pid=43210,
            child_pgid=43210,
            guardian_pgid=43211,
            caller_pgid=43212,
        )
        with mock.patch.object(
            self.guardian.os,
            "killpg",
            side_effect=PermissionError(errno.EPERM, "not permitted"),
        ) as killpg:
            result = self.guardian.cleanup_owned_group(identity, term_grace=0.01, poll_interval=0.001)
        self.assertEqual(result.status, 126)
        self.assertEqual([call.args[1] for call in killpg.call_args_list], [0])

    def test_group_absence_proof_failure_does_not_mutate_tmpdir(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned"
            path.mkdir()
            marker = path / "marker"
            marker.write_bytes(b"must remain byte-for-byte intact")
            metadata = path.lstat()
            identity = self.guardian.TempIdentity(path, metadata.st_dev, metadata.st_ino)
            child = mock.Mock()
            child.poll.return_value = None
            coordinator = self.guardian.CleanupCoordinator(
                child=child,
                spawn_identity=self.guardian.SpawnIdentity(
                    43210, 43210, 43211, 43212
                ),
                temp_identity=identity,
                term_grace=0.01,
                poll_interval=0.001,
            )
            before = (metadata.st_mode, marker.read_bytes(), marker.stat().st_ino)
            with mock.patch.object(
                self.guardian.os,
                "killpg",
                side_effect=PermissionError(errno.EPERM, "probe denied"),
            ):
                status = coordinator.run_once(23)
            after = (path.lstat().st_mode, marker.read_bytes(), marker.stat().st_ino)
            self.assertEqual(status, 126)
            self.assertEqual(after, before)

    def test_moved_away_live_tmpdir_is_not_treated_as_already_removed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned"
            moved = Path(directory) / "moved"
            path.mkdir()
            marker = path / "marker"
            marker.write_bytes(b"live owned inode")
            identity = self.guardian._capture_temp_identity(path)
            try:
                path.rename(moved)
                result = self.guardian._cleanup_run_tmpdir(identity)
                self.assertEqual(result.status, 70)
                self.assertTrue(moved.is_dir())
                self.assertEqual((moved / "marker").read_bytes(), b"live owned inode")
            finally:
                self.guardian._close_temp_identity(identity)

    def test_symlink_target_and_external_hardlink_are_never_followed_or_modified(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            external = base / "external"
            external.mkdir()
            target = external / "target"
            target.write_bytes(b"external bytes")
            target.chmod(0o440)
            root = base / "owned"
            root.mkdir()
            (root / "link").symlink_to(target)
            os.link(target, root / "hardlink")
            before = (
                hashlib.sha256(target.read_bytes()).digest(),
                stat.S_IMODE(target.stat().st_mode),
                target.stat().st_ino,
                target.stat().st_nlink,
            )
            identity = self.guardian._capture_temp_identity(root)
            try:
                result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            after = (
                hashlib.sha256(target.read_bytes()).digest(),
                stat.S_IMODE(target.stat().st_mode),
                target.stat().st_ino,
                target.stat().st_nlink,
            )
            self.assertIsNone(result.status)
            self.assertFalse(root.exists())
            self.assertEqual(after[:3], before[:3])
            self.assertEqual(after[3], before[3] - 1)

    def test_unreadable_directories_are_removed_without_following_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            external = base / "external"
            external.mkdir(mode=0o500)
            root = base / "owned"
            for mode in (0o000, 0o200, 0o600):
                sealed = root / f"sealed-{mode:o}"
                (sealed / "inner").mkdir(parents=True)
                (sealed / "inner" / "link").symlink_to(external)
                sealed.chmod(mode)
            identity = self.guardian._capture_temp_identity(root)
            try:
                result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            self.assertIsNone(result.status, result.detail)
            self.assertFalse(root.exists())
            self.assertEqual(stat.S_IMODE(external.stat().st_mode), 0o500)


    def test_entries_added_or_removed_by_an_escaped_process_do_not_leave_the_tree(self) -> None:
        def add(base: Path) -> None:
            (next(base.glob(".owned.guardian-*")) / "b" / "late").write_bytes(b"late")

        def remove(base: Path) -> None:
            (next(base.glob(".owned.guardian-*")) / "b" / "file").unlink()

        for change in (add, remove):
            with self.subTest(change=change.__name__), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                root = base / "owned"
                (root / "a").mkdir(parents=True)
                (root / "b").mkdir()
                (root / "b" / "file").write_bytes(b"file")
                identity = self.guardian._capture_temp_identity(root)
                real_rmdir = self.guardian.os.rmdir
                changed = False

                def change_on_rmdir(path, *args, **kwargs):
                    nonlocal changed
                    if path == "a" and not changed:
                        changed = True
                        change(base)
                    return real_rmdir(path, *args, **kwargs)

                try:
                    with mock.patch.object(self.guardian.os, "rmdir", side_effect=change_on_rmdir):
                        result = self.guardian._cleanup_run_tmpdir(identity)
                finally:
                    self.guardian._close_temp_identity(identity)
                self.assertTrue(changed)
                self.assertIsNone(result.status, result.detail)
                self.assertEqual(list(base.iterdir()), [])


    def test_unlink_failure_restores_directory_modes_and_preserves_quarantine(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "owned"
            child = root / "child"
            child.mkdir(parents=True)
            (child / "marker").write_bytes(b"residue")
            child.chmod(0o555)
            identity = self.guardian._capture_temp_identity(root)
            try:
                with mock.patch.object(
                    self.guardian.os,
                    "unlink",
                    side_effect=PermissionError(errno.EACCES, "unlink denied"),
                ):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            residues = list(Path(directory).glob(".owned.guardian-*"))
            self.assertEqual(result.status, 70)
            self.assertEqual(len(residues), 1)
            self.assertEqual(stat.S_IMODE(residues[0].stat().st_mode), 0o755)
            self.assertEqual(stat.S_IMODE((residues[0] / "child").stat().st_mode), 0o555)
            self.assertEqual((residues[0] / "child" / "marker").read_bytes(), b"residue")

    def test_pre_quarantine_root_swap_fails_without_deleting_either_inode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "owned"
            root.mkdir()
            (root / "original").write_bytes(b"original")
            identity = self.guardian._capture_temp_identity(root)
            real_quarantine_name = self.guardian._quarantine_name

            def swap_before_name(active_identity):
                root.rename(base / "moved-original")
                root.mkdir()
                (root / "replacement").write_bytes(b"replacement")
                return real_quarantine_name(active_identity)

            try:
                with mock.patch.object(
                    self.guardian,
                    "_quarantine_name",
                    side_effect=swap_before_name,
                ):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            self.assertEqual(result.status, 70)
            self.assertEqual((base / "moved-original" / "original").read_bytes(), b"original")
            self.assertEqual((root / "replacement").read_bytes(), b"replacement")

    def test_post_rename_root_swap_fails_before_destructive_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "owned"
            root.mkdir()
            (root / "original").write_bytes(b"original")
            identity = self.guardian._capture_temp_identity(root)
            real_rename = self.guardian.os.rename

            def swap_after_rename(src, dst, **kwargs):
                real_rename(src, dst, **kwargs)
                real_rename(dst, "moved-original", **kwargs)
                os.mkdir(dst, dir_fd=kwargs["dst_dir_fd"])
                quarantine_fd = os.open(
                    dst,
                    self.guardian._directory_open_flags(),
                    dir_fd=kwargs["dst_dir_fd"],
                )
                try:
                    fd = os.open(
                        "replacement",
                        os.O_WRONLY | os.O_CREAT,
                        0o600,
                        dir_fd=quarantine_fd,
                    )
                    try:
                        os.write(fd, b"replacement")
                    finally:
                        os.close(fd)
                finally:
                    os.close(quarantine_fd)

            try:
                with mock.patch.object(self.guardian.os, "rename", side_effect=swap_after_rename):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            self.assertEqual(result.status, 70)
            self.assertEqual((base / "moved-original" / "original").read_bytes(), b"original")
            replacements = list(base.glob(".owned.guardian-*/replacement"))
            self.assertEqual(len(replacements), 1)
            self.assertEqual(replacements[0].read_bytes(), b"replacement")

    def test_cross_device_entry_is_rejected_before_quarantine_or_chmod(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "owned"
            root.mkdir()
            marker = root / "marker"
            marker.write_bytes(b"same filesystem")
            identity = self.guardian._capture_temp_identity(root)
            real_stat = self.guardian.os.stat

            def cross_device_stat(path, *args, **kwargs):
                value = real_stat(path, *args, **kwargs)
                if path == "marker" and kwargs.get("dir_fd") is not None:
                    fields = list(value)
                    fields[2] = value.st_dev + 1
                    return os.stat_result(fields)
                return value

            try:
                with (
                    mock.patch.object(self.guardian.os, "stat", side_effect=cross_device_stat),
                    mock.patch.object(self.guardian.os, "rename", wraps=self.guardian.os.rename) as rename,
                    mock.patch.object(self.guardian.os, "fchmod", wraps=self.guardian.os.fchmod) as fchmod,
                ):
                    result = self.guardian._cleanup_run_tmpdir(identity)
                rename.assert_not_called()
                fchmod.assert_not_called()
            finally:
                self.guardian._close_temp_identity(identity)
            self.assertEqual(result.status, 70)
            self.assertEqual(marker.read_bytes(), b"same filesystem")

    def test_capability_failure_occurs_before_tmpdir_or_spawn(self) -> None:
        with (
            mock.patch.object(self.guardian, "_platform_capability_error", return_value="missing"),
            mock.patch.object(self.guardian.tempfile, "mkdtemp") as mkdtemp,
            mock.patch.object(self.guardian.subprocess, "Popen") as popen,
        ):
            status = self.guardian.main(["--timeout-seconds", "1", "--", "/usr/bin/true"])
        self.assertEqual(status, 126)
        mkdtemp.assert_not_called()
        popen.assert_not_called()

    def test_root_fd_capture_failure_preserves_replacement_and_never_spawns(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)

            def replace_then_fail(path: Path):
                path.rename(base / "moved-original")
                path.mkdir()
                raise OSError(errno.EMFILE, "descriptor unavailable")

            with (
                mock.patch.object(
                    self.guardian,
                    "_capture_temp_identity",
                    side_effect=replace_then_fail,
                ),
                mock.patch.object(self.guardian.subprocess, "Popen") as popen,
                mock.patch.object(self.guardian.os, "killpg") as killpg,
            ):
                status = self.guardian.main(
                    [
                        "--timeout-seconds",
                        "1",
                        "--tmp-parent",
                        directory,
                        "--",
                        "/usr/bin/true",
                    ]
                )
            self.assertEqual(status, 70)
            popen.assert_not_called()
            killpg.assert_not_called()
            self.assertTrue((base / "moved-original").is_dir())
            replacements = [p for p in base.iterdir() if p.name.startswith("guardian-run-")]
            self.assertEqual(len(replacements), 1)

    def test_partial_fchmod_failure_restores_prior_directory_modes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "owned"
            child = root / "child"
            child.mkdir(parents=True)
            (child / "marker").write_bytes(b"residue")
            child.chmod(0o555)
            identity = self.guardian._capture_temp_identity(root)
            real_fchmod = self.guardian.os.fchmod
            calls = 0

            def fail_first_change(fd: int, mode: int):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise PermissionError(errno.EACCES, "fchmod denied")
                return real_fchmod(fd, mode)

            try:
                with mock.patch.object(self.guardian.os, "fchmod", side_effect=fail_first_change):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            residues = list(Path(directory).glob(".owned.guardian-*"))
            self.assertEqual(result.status, 70)
            self.assertEqual(len(residues), 1)
            self.assertEqual(stat.S_IMODE((residues[0] / "child").stat().st_mode), 0o555)
            self.assertEqual((residues[0] / "child" / "marker").read_bytes(), b"residue")

    def test_rmdir_failure_restores_surviving_same_inode_directory_modes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "owned"
            child = root / "child"
            child.mkdir(parents=True)
            child.chmod(0o555)
            identity = self.guardian._capture_temp_identity(root)
            real_rmdir = self.guardian.os.rmdir

            def fail_child_rmdir(path, *args, **kwargs):
                if path == "child":
                    raise PermissionError(errno.EACCES, "rmdir denied")
                return real_rmdir(path, *args, **kwargs)

            try:
                with mock.patch.object(self.guardian.os, "rmdir", side_effect=fail_child_rmdir):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            residues = list(Path(directory).glob(".owned.guardian-*"))
            self.assertEqual(result.status, 70)
            self.assertEqual(len(residues), 1)
            self.assertEqual(stat.S_IMODE((residues[0] / "child").stat().st_mode), 0o555)

    def test_failed_cleanup_restores_mode_opened_during_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            child = base / "owned" / "sealed"
            child.mkdir(parents=True)
            child.chmod(0)
            identity = self.guardian._capture_temp_identity(child.parent)
            real_rmdir = self.guardian.os.rmdir

            def deny_sealed_removal(path, *args, **kwargs):
                if path == child.name:
                    raise PermissionError(errno.EACCES, "sealed rmdir denied")
                return real_rmdir(path, *args, **kwargs)

            try:
                with mock.patch.object(self.guardian.os, "rmdir", side_effect=deny_sealed_removal):
                    result = self.guardian._cleanup_run_tmpdir(identity)
                self.assertEqual(result.status, 70)
                self.assertIn("sealed rmdir denied", result.detail)
                residue, = base.glob(".owned.guardian-*/sealed")
                self.assertEqual(stat.S_IMODE(residue.stat().st_mode), 0)
            finally:
                self.guardian._close_temp_identity(identity)
                for sealed in base.glob("*/sealed"):
                    sealed.chmod(0o700)

    def test_final_quarantine_rmdir_failure_restores_root_mode(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "owned"
            root.mkdir()
            root.chmod(0o711)
            identity = self.guardian._capture_temp_identity(root)
            real_rmdir = self.guardian.os.rmdir

            def simulate_deleted_contents(root_fd: int, snapshot):
                expected = snapshot.entries[()]
                os.fchmod(root_fd, 0o700)
                return [((), expected)]

            def fail_final_rmdir(path, *args, **kwargs):
                if isinstance(path, str) and path.startswith(".owned.guardian-"):
                    raise PermissionError(errno.EACCES, "final rmdir denied")
                return real_rmdir(path, *args, **kwargs)

            try:
                with (
                    mock.patch.object(
                        self.guardian,
                        "_delete_snapshot_tree",
                        side_effect=simulate_deleted_contents,
                    ),
                    mock.patch.object(self.guardian.os, "rmdir", side_effect=fail_final_rmdir),
                ):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            residues = list(Path(directory).glob(".owned.guardian-*"))
            self.assertEqual(result.status, 70)
            self.assertEqual(len(residues), 1)
            self.assertEqual(stat.S_IMODE(residues[0].stat().st_mode), 0o711)

    def test_catchable_monitor_exception_cleans_once_then_reraises(self) -> None:
        fake_child = mock.Mock()
        fake_child.pid = 54321
        poll_count = 0

        def poll():
            nonlocal poll_count
            poll_count += 1
            if poll_count == 1:
                raise RuntimeError("monitor failed")
            return 0

        fake_child.poll.side_effect = poll
        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(self.guardian.subprocess, "Popen", return_value=fake_child),
                mock.patch.object(
                    self.guardian.os,
                    "killpg",
                    side_effect=ProcessLookupError(errno.ESRCH, "absent"),
                ) as killpg,
            ):
                with self.assertRaisesRegex(RuntimeError, "monitor failed"):
                    self.guardian.main(
                        [
                            "--timeout-seconds",
                            "1",
                            "--tmp-parent",
                            directory,
                            "--",
                            "/usr/bin/true",
                        ]
                    )
            self.assertEqual(len(killpg.call_args_list), 1)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_cleanup_wait_exception_resumes_without_duplicate_start_or_term(self) -> None:
        fake_child = mock.Mock()
        fake_child.pid = 54321
        fake_child.poll.return_value = 0
        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(self.guardian.subprocess, "Popen", return_value=fake_child),
                mock.patch.object(self.guardian.os, "killpg", return_value=None) as killpg,
                mock.patch.object(
                    self.guardian,
                    "_wait_for_group_empty",
                    side_effect=[
                        RuntimeError("wait probe failed"),
                        self.guardian.CleanupResult(None),
                    ],
                ) as wait_for_empty,
                redirect_stderr(stderr),
            ):
                with self.assertRaisesRegex(RuntimeError, "wait probe failed"):
                    self.guardian.main(
                        [
                            "--timeout-seconds",
                            "1",
                            "--tmp-parent",
                            directory,
                            "--",
                            "/usr/bin/true",
                        ]
                    )
            self.assertEqual(stderr.getvalue().count("cleanup started"), 1)
            self.assertEqual(
                [call.args[1] for call in killpg.call_args_list].count(signal.SIGTERM),
                1,
            )
            self.assertEqual(wait_for_empty.call_count, 2)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_descendant_swap_between_stat_and_open_is_detected_before_quarantine(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "owned"
            child = root / "child"
            child.mkdir(parents=True)
            (child / "original").write_bytes(b"original")
            identity = self.guardian._capture_temp_identity(root)
            real_open = self.guardian.os.open
            swapped = False

            def swap_on_open(path, flags, *args, **kwargs):
                nonlocal swapped
                if path == "child" and kwargs.get("dir_fd") is not None and not swapped:
                    swapped = True
                    child.rename(root / "moved-child")
                    child.mkdir()
                    (child / "replacement").write_bytes(b"replacement")
                return real_open(path, flags, *args, **kwargs)

            try:
                with mock.patch.object(self.guardian.os, "open", side_effect=swap_on_open):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            self.assertEqual(result.status, 70)
            self.assertTrue(root.is_dir())
            self.assertEqual((root / "moved-child" / "original").read_bytes(), b"original")
            self.assertEqual((root / "child" / "replacement").read_bytes(), b"replacement")
            self.assertEqual(list(base.glob(".owned.guardian-*")), [])

    def test_descriptor_use_is_bounded_by_depth_and_all_opened_fds_close(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "owned"
            root.mkdir()
            for index in range(64):
                leaf = root / f"sibling-{index:02d}"
                leaf.mkdir()
                (leaf / "marker").write_bytes(str(index).encode())
            identity = self.guardian._capture_temp_identity(root)
            real_open = self.guardian.os.open
            real_close = self.guardian.os.close
            tracked: set[int] = set()
            maximum = 0

            def tracking_open(*args, **kwargs):
                nonlocal maximum
                fd = real_open(*args, **kwargs)
                tracked.add(fd)
                maximum = max(maximum, len(tracked))
                return fd

            def tracking_close(fd: int):
                tracked.discard(fd)
                return real_close(fd)

            try:
                with (
                    mock.patch.object(self.guardian.os, "open", side_effect=tracking_open),
                    mock.patch.object(self.guardian.os, "close", side_effect=tracking_close),
                ):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            self.assertIsNone(result.status)
            self.assertLessEqual(maximum, 2)
            self.assertEqual(tracked, set())

    def test_permission_repair_never_targets_a_nondirectory_fd(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "owned"
            child = root / "child"
            child.mkdir(parents=True)
            marker = child / "marker"
            marker.write_bytes(b"read only")
            marker.chmod(0o444)
            child.chmod(0o555)
            identity = self.guardian._capture_temp_identity(root)
            real_fchmod = self.guardian.os.fchmod
            observed_types: list[int] = []

            def record_type(fd: int, mode: int):
                observed_types.append(stat.S_IFMT(os.fstat(fd).st_mode))
                return real_fchmod(fd, mode)

            try:
                with mock.patch.object(self.guardian.os, "fchmod", side_effect=record_type):
                    result = self.guardian._cleanup_run_tmpdir(identity)
            finally:
                self.guardian._close_temp_identity(identity)
            self.assertIsNone(result.status)
            self.assertEqual(observed_types, [stat.S_IFDIR])

    def test_non_file_not_found_spawn_failure_returns_126_and_closes_bound_fds(self) -> None:
        captured = None
        real_capture = self.guardian._capture_temp_identity
        watched_signals = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
        previous_handlers = {signum: signal.getsignal(signum) for signum in watched_signals}

        def capture(path: Path):
            nonlocal captured
            captured = real_capture(path)
            return captured

        with tempfile.TemporaryDirectory() as directory:
            with (
                mock.patch.object(self.guardian, "_capture_temp_identity", side_effect=capture),
                mock.patch.object(
                    self.guardian.subprocess,
                    "Popen",
                    side_effect=PermissionError(errno.EACCES, "exec denied"),
                ),
                mock.patch.object(self.guardian.os, "killpg") as killpg,
            ):
                status = self.guardian.main(
                    [
                        "--timeout-seconds",
                        "1",
                        "--tmp-parent",
                        directory,
                        "--",
                        "/usr/bin/true",
                    ]
                )
            self.assertEqual(status, 126)
            killpg.assert_not_called()
            self.assertEqual(list(Path(directory).iterdir()), [])
            self.assertEqual(
                {signum: signal.getsignal(signum) for signum in watched_signals},
                previous_handlers,
            )
            self.assertIsNotNone(captured)
            for fd in (captured.parent_fd, captured.root_fd):
                with self.assertRaises(OSError) as raised:
                    os.fstat(fd)
                self.assertEqual(raised.exception.errno, errno.EBADF)

    def test_main_returns_126_for_unsafe_spawn_identity_without_group_signal(self) -> None:
        fake_child = mock.Mock()
        fake_child.pid = os.getpgrp()
        fake_child.poll.return_value = 0
        with tempfile.TemporaryDirectory() as directory:
            stderr = io.StringIO()
            with (
                mock.patch.object(self.guardian.subprocess, "Popen", return_value=fake_child),
                mock.patch.object(self.guardian.os, "killpg") as killpg,
                redirect_stderr(stderr),
            ):
                status = self.guardian.main(
                    [
                        "--timeout-seconds",
                        "2",
                        "--tmp-parent",
                        directory,
                        "--",
                        "/usr/bin/true",
                    ]
                )
            self.assertEqual(status, 126)
            killpg.assert_not_called()
            self.assertIn("exiting status=126", stderr.getvalue())
            residues = list(Path(directory).iterdir())
            self.assertEqual(len(residues), 1)
            self.assertTrue(residues[0].is_dir())

    def test_owned_child_is_reaped_before_a_transient_zombie_probe_is_classified(self) -> None:
        identity = self.guardian.SpawnIdentity(
            child_pid=43210,
            child_pgid=43210,
            guardian_pgid=43211,
            caller_pgid=43212,
        )
        reap = mock.Mock(return_value=0)
        with mock.patch.object(
            self.guardian.os,
            "killpg",
            side_effect=[
                PermissionError(errno.EPERM, "zombie leader"),
                ProcessLookupError(errno.ESRCH, "group absent"),
            ],
        ) as killpg:
            result = self.guardian.cleanup_owned_group(
                identity,
                term_grace=0.01,
                poll_interval=0.001,
                reap_direct_child=reap,
            )
        self.assertIsNone(result.status)
        self.assertGreaterEqual(reap.call_count, 1)
        self.assertEqual([call.args[1] for call in killpg.call_args_list], [0, 0])


    @staticmethod
    def _exiting_group_killpg(absent_after_kill_probes: int):
        """killpg for a group that answers EPERM while exiting and is gone a few probes after SIGKILL."""
        state = {"termed": False, "killed": False, "probes_after_kill": 0}

        def killpg(_pgid: int, signum: int) -> None:
            if signum == signal.SIGTERM:
                state["termed"] = True
                return None
            if signum == signal.SIGKILL:
                state["killed"] = True
                raise PermissionError(errno.EPERM, "exiting member")
            if not state["termed"]:
                return None  # present before TERM
            if state["killed"]:
                state["probes_after_kill"] += 1
                if state["probes_after_kill"] >= absent_after_kill_probes:
                    raise ProcessLookupError(errno.ESRCH, "group absent")
            raise PermissionError(errno.EPERM, "exiting member")

        return killpg

    def test_group_exiting_past_term_grace_escalates_and_is_proved_absent(self) -> None:
        identity = self.guardian.SpawnIdentity(43210, 43210, 43211, 43212)
        reap = mock.Mock(return_value=None)
        killpg = mock.Mock(side_effect=self._exiting_group_killpg(absent_after_kill_probes=3))
        with mock.patch.object(self.guardian.os, "killpg", killpg), redirect_stderr(io.StringIO()):
            result = self.guardian.cleanup_owned_group(
                identity, term_grace=0.01, poll_interval=0.001, reap_direct_child=reap
            )
        self.assertIsNone(result.status, result.detail)
        self.assertIn(signal.SIGKILL, [call.args[1] for call in killpg.call_args_list])

    def test_exiting_group_past_term_grace_lets_the_coordinator_remove_the_tmpdir(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned"
            path.mkdir()
            (path / "marker").write_bytes(b"x")
            temp_identity = self.guardian._capture_temp_identity(path)
            child = mock.Mock()
            child.poll.return_value = None
            child.wait.return_value = 0
            coordinator = self.guardian.CleanupCoordinator(
                child=child,
                spawn_identity=self.guardian.SpawnIdentity(43210, 43210, 43211, 43212),
                temp_identity=temp_identity,
                term_grace=0.01,
                poll_interval=0.001,
            )
            try:
                with (
                    mock.patch.object(
                        self.guardian.os, "killpg", side_effect=self._exiting_group_killpg(absent_after_kill_probes=3)
                    ),
                    redirect_stderr(io.StringIO()) as stderr,
                ):
                    status = coordinator.run_once(125)
            finally:
                self.guardian._close_temp_identity(temp_identity)
            self.assertEqual(status, 125, stderr.getvalue())
            self.assertFalse(path.exists())

    def test_group_still_denied_after_kill_is_never_treated_as_empty(self) -> None:
        identity = self.guardian.SpawnIdentity(43210, 43210, 43211, 43212)
        killpg = mock.Mock(side_effect=self._exiting_group_killpg(absent_after_kill_probes=10**9))
        with mock.patch.object(self.guardian.os, "killpg", killpg), redirect_stderr(io.StringIO()):
            result = self.guardian.cleanup_owned_group(
                identity,
                term_grace=0.01,
                poll_interval=0.001,
                reap_direct_child=mock.Mock(return_value=None),
                kill_settle=0.01,
            )
        self.assertEqual(result.status, 126)

    def test_kill_settle_is_not_cut_by_a_short_term_grace(self) -> None:
        # Gone only after more probes than a 0.01 s window allows at 1 ms polling, well inside the kill settle.
        identity = self.guardian.SpawnIdentity(43210, 43210, 43211, 43212)
        clock = iter(range(10**6))
        killpg = mock.Mock(side_effect=self._exiting_group_killpg(absent_after_kill_probes=50))
        with (
            mock.patch.object(self.guardian.os, "killpg", killpg),
            mock.patch.object(self.guardian.time, "monotonic", side_effect=lambda: next(clock) * 0.001),
            mock.patch.object(self.guardian.threading.Event, "wait"),
            redirect_stderr(io.StringIO()),
        ):
            result = self.guardian.cleanup_owned_group(
                identity,
                term_grace=0.01,
                poll_interval=0.001,
                reap_direct_child=mock.Mock(return_value=None),
                kill_settle=1.0,
            )
        self.assertIsNone(result.status, result.detail)


# Left-over run TMPDIRs (owner 2026-12-13: a disk full of them failed a regression). No test here rests on a clock:
# a live owner is a held lock, and the age of an unheld folder is set with fixed mtimes far in the past or future.
FAR_PAST = 0.0  # 1970
FAR_FUTURE = 4102444800.0  # 2100
NOW = 2000000000.0  # 2033, the sweep's "now" in these tests


class LeftOverTmpdirSweepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.guardian = load_guardian_module()

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.parent = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def folder(self, name: str, mtime: float) -> Path:
        path = self.parent / name
        (path / "inner").mkdir(parents=True)
        (path / "inner" / "file").write_text("x", encoding="utf-8")
        for item in (path / "inner" / "file", path / "inner", path):
            os.utime(item, (mtime, mtime))
        return path

    def sweep(self) -> str:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            self.guardian._sweep_left_over_run_tmpdirs(self.parent, 3600.0, NOW)
        return stderr.getvalue()

    def test_a_held_folder_whose_guardian_is_gone_is_removed_even_if_just_written(self) -> None:
        dead = self.folder("guardian-run-dead", FAR_FUTURE)
        self.assertIn("removed left-over run TMPDIR", self.sweep())
        self.assertFalse(dead.exists())

    def test_a_held_folder_whose_guardian_holds_the_lock_is_kept_even_if_old(self) -> None:
        live = self.folder("guardian-run-live", FAR_PAST)
        descriptor = os.open(live, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.sweep()
            self.assertTrue((live / "inner" / "file").exists())
        finally:
            os.close(descriptor)

    def test_a_current_quarantine_is_swept_only_after_the_guardian_unlocks_it(self) -> None:
        quarantine = self.folder(".guardian-run-a1b2c3d4.guardian-123-0", FAR_FUTURE)
        malformed = self.folder(".guardian-run-a1b2c3d4.guardian-123-0-notes", FAR_PAST)
        descriptor = os.open(quarantine, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.sweep()
            self.assertTrue((quarantine / "inner" / "file").is_file())
        finally:
            os.close(descriptor)
        self.assertIn("removed left-over run TMPDIR", self.sweep())
        self.assertEqual(set(self.parent.iterdir()), {malformed})

    def test_an_unheld_older_folder_goes_only_when_nothing_in_it_changed_for_the_setting(self) -> None:
        idle = self.folder("verification-old1", FAR_PAST)
        quarantine = self.folder(".verification-old2.guardian-1-0", FAR_PAST)
        busy = self.folder("verification-old3", FAR_PAST)
        os.utime(busy / "inner" / "file", (FAR_FUTURE, FAR_FUTURE))  # one file written lately keeps the whole folder
        self.sweep()
        self.assertFalse(idle.exists())
        self.assertFalse(quarantine.exists())
        self.assertTrue((busy / "inner" / "file").exists())

    def test_other_names_and_plain_files_are_never_touched(self) -> None:
        other = self.folder("pytest-of-someone", FAR_PAST)
        plain = self.parent / "guardian-run-file"
        plain.write_text("x", encoding="utf-8")
        self.sweep()
        self.assertTrue((other / "inner" / "file").exists())
        self.assertTrue(plain.exists())

    def test_default_tmp_parent_preserves_sibling_directories(self) -> None:
        legacy = self.folder("verification-old", FAR_PAST)
        recent = self.folder("guardian-run-recent", FAR_FUTURE)
        with (
            mock.patch.object(self.guardian.tempfile, "gettempdir", return_value=str(self.parent)),
            mock.patch.object(self.guardian.threading.Thread, "start", autospec=True,
                              side_effect=lambda thread: thread.run()),
        ):
            status = self.guardian.main(["--timeout-seconds", "2", "--", "/usr/bin/true"])
        self.assertEqual(status, 0)
        self.assertEqual(set(self.parent.iterdir()), {legacy, recent})

    def test_the_guardian_names_and_holds_its_own_folder_and_a_starting_guardian_keeps_it(self) -> None:
        child = (
            "import fcntl, os, sys, tempfile\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "import process_guardian as g\n"
            "own = tempfile.gettempdir()\n"
            "print(os.path.basename(own))\n"
            "fd = os.open(own, os.O_RDONLY | os.O_DIRECTORY)\n"
            "try:\n"
            "    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
            "    print('free')\n"
            "except OSError:\n"
            "    print('held')\n"
            "g._sweep_left_over_run_tmpdirs(__import__('pathlib').Path(sys.argv[2]), 3600.0, 4102444800.0)\n"
            "print('kept' if os.path.isdir(own) else 'gone')\n"
        )
        result = subprocess.run(
            [sys.executable, str(GUARDIAN), "--timeout-seconds", "600", "--tmp-parent", str(self.parent), "--",
             sys.executable, "-c", child, str(GUARDIAN.parent), str(self.parent)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        name, lock, after = result.stdout.split()
        self.assertTrue(name.startswith("guardian-run-"))
        self.assertEqual((lock, after), ("held", "kept"))
        self.assertEqual(list(self.parent.iterdir()), [])  # and it is gone once the guardian ended


if __name__ == "__main__":
    unittest.main()
