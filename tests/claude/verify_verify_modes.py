#!/usr/bin/env python3
from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
VERIFY = ROOT / "scripts" / "verify"

CLAUDE_TOOLING_TESTS = {
    "tests/verification",
    ".claude/skills/claude-agy-teamwork/tests/verify.py",
    "tests/claude/verify_artifact_diff_policy.py",
    "tests/claude/verify_agent_model_policy.py",
    "tests/claude/verify_evaluation_contract_obligations.py",
    "tests/claude/verify_evaluation_gate_separation.py",
    "tests/claude/verify_evaluation_adapter_v2.py",
    "tests/claude/verify_worktree_path_policy.py",
    "tests/claude/verify_worktree_preflight.py",
    "tests/claude/verify_removed_artifact_contract.py",
    "tests/claude/verify_requirement_stress_questioner_skill_contract.py",
    "tests/claude/verify_requirement_stress_questioner_output_validator.py",
    "tests/claude/verify_gstack_skill_contracts.py",
    "tests/claude/verify_gbrain_protocol_skill_contract.py",
    "tests/claude/verify_subagent_lifecycle.py",
    ".claude/skills/systematic-debugging/tests/test_hierarchical_orchestration.py",
    ".claude/skills/finding-arbitration/tests/test_finding_arbitration.py",
    "tests/claude/verify_verify_modes.py",
    ".claude/skills/skillpack-check/tests/test_skillpack_check.py",
    ".claude/skills/skillpack-harvest/tests/test_skillpack_harvest.py",
    "tests/claude/verify_claude_review_skill.py",
    ".claude/skills/claude-review/scripts/quality_report.py",
    "tests/claude/verify_skill_test_suites.py",
    ".claude/skills/performance-engineering/tests/test_role_wiring.py",
}

# The signal tests run under macOS's /bin/bash 3.2 and under the bash found first on PATH.
SHELLS = list(dict.fromkeys(shell for shell in ("/bin/bash", shutil.which("bash")) if shell and os.path.exists(shell)))
STARTUP_SIGNAL_REPEATS = int(os.environ.get("VERIFY_STARTUP_SIGNAL_REPEATS", "3"))
# Waits for progress (checks starting, the script exiting after a signal) under heavy host load; they bound
# a hang, not the promptness these tests assert.
# It stays below the fake checks' 300 s sleep, so a check that was never stopped fails the wait.
PROGRESS_TIMEOUT = 180


def default_signal_dispositions() -> None:
    """Child preexec: undo dispositions inherited from the caller, such as SIGHUP ignored under nohup or
    SIGINT ignored in a non-interactive background job. bash cannot trap a signal ignored on entry, so
    without this the signal tests would depend on how the test run itself was launched."""
    for signum in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(signum, signal.SIG_DFL)


class VerifyModesTest(unittest.TestCase):
    def run_verify(self, *args: str) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            capture = temporary / "commands.log"
            fake_python = temporary / "python"
            fake_python.write_text(
                "#!/usr/bin/env bash\n"
                "if [[ \"$1\" == \"-m\" && \"$2\" == \"pytest\" ]]; then\n"
                "  printf '%s\\n' \"$3\" >> \"$VERIFY_CAPTURE_PATH\"\n"
                "else\n"
                "  printf '%s\\n' \"$1\" >> \"$VERIFY_CAPTURE_PATH\"\n"
                "fi\n",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            environment = os.environ.copy()
            environment["PYTHON"] = str(fake_python)
            environment["VERIFY_CAPTURE_PATH"] = str(capture)
            environment["VERIFY_REGRESSION_OUTPUT_DIR"] = str(temporary / "output")
            environment["VERIFY_REGRESSION_RUNS_DIR"] = str(temporary / "runs")
            result = subprocess.run(
                [str(VERIFY), *args],
                cwd=ROOT,
                env=environment,
                text=True,
                capture_output=True,
                check=False,
            )
            commands = capture.read_text(encoding="utf-8").splitlines() if capture.exists() else []
            return result, commands

    def test_default_is_only_the_fast_project_baseline(self) -> None:
        result, commands = self.run_verify()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(commands, [
            ".claude/skills/neon-mode/tests/test_import_contract.py",
            "tests/dev/test_agents_skills_links.py",
            "tests/dev/test_check_src_readmes.py",
        ])

    def test_regression_does_not_run_claude_tooling_or_external_checks(self) -> None:
        result, commands = self.run_verify("--regression")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("-m", commands)
        self.assertTrue(all(cmd not in CLAUDE_TOOLING_TESTS for cmd in commands))

    def test_claude_tooling_runs_the_complete_offline_tooling_suite(self) -> None:
        result, commands = self.run_verify("--claude-tooling")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set(commands), CLAUDE_TOOLING_TESTS)
        self.assertEqual(len(commands), len(CLAUDE_TOOLING_TESTS))

    @staticmethod
    def started_processes(marker: str) -> list[int]:
        """Live (non-zombie) processes whose command line contains marker."""
        listing = subprocess.run(["ps", "-axo", "pid=,stat=,args="], capture_output=True, text=True, check=True)
        found = []
        for line in listing.stdout.splitlines():
            pid, stat, args = (line.split(None, 2) + ["", ""])[:3]
            if marker in args and not stat.startswith("Z") and int(pid) != os.getpid():
                found.append(int(pid))
        return found

    def stop_claude_tooling(self, shell: str, signum: int, whole_group: bool) -> tuple[int, list[int]]:
        """Signal a --claude-tooling run whose checks each own a descendant; return exit code and survivors."""
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            marker = str(temporary)
            pid_dir = temporary / "pids"
            pid_dir.mkdir()
            sleeper = temporary / "sleep"
            sleeper.symlink_to(shutil.which("sleep") or "/bin/sleep")
            fake_python = temporary / "python"
            # Each check starts a background descendant (which ignores SIGINT, like any background job of
            # a non-interactive shell) and then blocks; both would outlive the test if never stopped. Every
            # process a check starts carries the temporary directory in its command line.
            fake_python.write_text(
                "#!/usr/bin/env bash\n"
                "\"$VERIFY_SLEEP\" 300 &\n"
                "printf '%s %s\\n' \"$$\" \"$!\" > \"$VERIFY_PID_DIR/$$.tmp\"\n"
                "mv \"$VERIFY_PID_DIR/$$.tmp\" \"$VERIFY_PID_DIR/$$\"\n"
                "exec \"$VERIFY_SLEEP\" 300\n",
                encoding="utf-8",
            )
            fake_python.chmod(0o755)
            environment = os.environ.copy()
            environment.update(
                PYTHON=str(fake_python),
                VERIFY_PID_DIR=str(pid_dir),
                VERIFY_REGRESSION_OUTPUT_DIR=str(temporary / "output"),
                VERIFY_SLEEP=str(sleeper),
            )
            process = subprocess.Popen(
                [shell, str(VERIFY), "--claude-tooling"],
                cwd=ROOT,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                preexec_fn=default_signal_dispositions,
            )
            try:
                deadline = time.monotonic() + PROGRESS_TIMEOUT
                while len(self.published(pid_dir)) < len(CLAUDE_TOOLING_TESTS) and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(len(self.published(pid_dir)), len(CLAUDE_TOOLING_TESTS), "checks did not all start")
                if whole_group:
                    os.killpg(process.pid, signum)
                else:
                    os.kill(process.pid, signum)
                returncode = process.wait(timeout=PROGRESS_TIMEOUT)
                return returncode, self.started_processes(marker)
            finally:
                self.kill_started(process, marker)

    def kill_started(self, process: subprocess.Popen[bytes], marker: str) -> None:
        """Stop everything a test started: the script's process group (it leads its own session) and every
        process whose command line carries the test's temporary directory, signalling only live processes."""
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=PROGRESS_TIMEOUT)
        for pid in self.started_processes(marker):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    @staticmethod
    def published(pid_dir: Path) -> list[Path]:
        return [path for path in pid_dir.iterdir() if path.name.isdigit()]

    def assert_stops_every_check(self, signum: int, whole_group: bool) -> None:
        for shell in SHELLS:
            with self.subTest(shell=shell):
                returncode, survivors = self.stop_claude_tooling(shell, signum, whole_group)
                self.assertEqual(returncode, 128 + signum)
                self.assertEqual(survivors, [])

    def test_interrupt_to_the_process_group_stops_every_check(self) -> None:
        self.assert_stops_every_check(signal.SIGINT, whole_group=True)

    def test_terminate_to_the_script_alone_stops_every_check(self) -> None:
        self.assert_stops_every_check(signal.SIGTERM, whole_group=False)

    def test_hangup_to_the_process_group_stops_every_check(self) -> None:
        self.assert_stops_every_check(signal.SIGHUP, whole_group=True)

    def run_sourced(self, shell: str, script: str) -> tuple[int, float, list[int]]:
        """Run script in shell after sourcing scripts/verify; return exit code, seconds taken and survivors.

        The script finds a sleep binary that only this run uses in $SLEEP; survivors are live processes
        whose command line names it."""
        with tempfile.TemporaryDirectory() as directory:
            temporary = Path(directory)
            sleeper = temporary / "sleep"
            sleeper.symlink_to(shutil.which("sleep") or "/bin/sleep")
            environment = os.environ.copy()
            environment["SLEEP"] = str(sleeper)
            environment["VERIFY_REGRESSION_OUTPUT_DIR"] = str(temporary / "output")
            started = time.monotonic()
            process = subprocess.Popen(
                [shell, "-c", f'verify="$1"; shift; source "$verify"\n{script}', "verify-test", str(VERIFY)],
                cwd=ROOT,
                env=environment,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                preexec_fn=default_signal_dispositions,
            )
            try:
                returncode = process.wait(timeout=PROGRESS_TIMEOUT)
                return returncode, time.monotonic() - started, self.started_processes(str(temporary))
            finally:
                self.kill_started(process, str(temporary))

    def test_signal_while_checks_are_starting_stops_every_started_check_promptly(self) -> None:
        # The first check signals the script ($$ in a subshell) while it is still starting the other
        # checks; every check started must be stopped at once, without waiting for any check to end.
        script = (
            "commands=('kill -TERM $$; exec \"$SLEEP\" 300')\n"
            "for i in $(seq 2 300); do commands+=('\"$SLEEP\" 300 & exec \"$SLEEP\" 300'); done\n"
            'run_concurrently "${commands[@]}"\n'
        )
        for shell in SHELLS:
            for attempt in range(STARTUP_SIGNAL_REPEATS):
                with self.subTest(shell=shell, attempt=attempt):
                    returncode, seconds, survivors = self.run_sourced(shell, script)
                    self.assertEqual(returncode, 128 + signal.SIGTERM)
                    self.assertEqual(survivors, [])
                    self.assertLess(seconds, 30)

    def test_stopping_before_any_check_is_recorded_exits_with_the_signal(self) -> None:
        # Under set -u (bash 3.2) stopping with no check started yet (an empty job list) must still
        # exit 128 + the signal number.
        script = (
            "stop_checks INT 2\n"
            "exit 99\n"
        )
        for shell in SHELLS:
            with self.subTest(shell=shell):
                returncode, _, survivors = self.run_sourced(shell, script)
                self.assertEqual(returncode, 128 + signal.SIGINT)
                self.assertEqual(survivors, [])

    def test_external_does_not_run_offline_regression_or_claude_tooling(self) -> None:
        result, commands = self.run_verify("--external")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(commands, [])

    def test_unknown_modes_name_the_rejected_option(self) -> None:
        for option in ("--all", "--unknown"):
            with self.subTest(option=option):
                result, commands = self.run_verify(option)
                self.assertEqual(result.returncode, 2)
                self.assertIn(f"error: unknown verification mode: {option}", result.stderr)
                self.assertEqual(commands, [])

    def test_conflicting_mode_flags_fail_fast(self) -> None:
        result, commands = self.run_verify("--regression", "--claude-tooling")
        self.assertEqual(result.returncode, 2)
        self.assertIn("error: choose exactly one verification mode", result.stderr)
        self.assertEqual(commands, [])


if __name__ == "__main__":
    unittest.main()
