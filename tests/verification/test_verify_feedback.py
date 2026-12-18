"""Process boundaries for concise, completion-driven feedback on both supported shells."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys

import pytest

from scripts.verification.regression_entry import compact_reason


VERIFY = Path(__file__).resolve().parents[2] / "scripts/verify"
SHELLS = list(dict.fromkeys(shell for shell in ("/bin/bash", shutil.which("bash")) if shell and Path(shell).exists()))


# A completion record shares the notice pipe. If a failed check returns silently,
# the next read sees "finished" and fails immediately, releasing the blocked job.
PARALLEL_PROBE = """
    verify="$1"; shift; source "$verify"
    exec 7<&0 8>&1
    eval "$(declare -f parallel_check | sed '1s/parallel_check/original_check/')"
    parallel_check() {
      local status=0
      original_check "$@" || status=$?
      echo finished >&8
      return "$status"
    }
"""


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("case", ["unset", "blocked_home", "blocked_override", "mktemp", "override"])
def test_start_logs(shell, tmp_path, case):
    env = dict(os.environ, PYTHON=sys.executable, PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    env.pop("HOME", None)
    env.pop("VERIFY_REGRESSION_OUTPUT_DIR", None)
    blocked = tmp_path / "file"
    blocked.touch()
    if case == "blocked_home":
        env["HOME"] = str(blocked)
    elif case == "blocked_override":
        env.update(HOME=str(tmp_path), VERIFY_REGRESSION_OUTPUT_DIR=str(blocked))
    elif case in {"mktemp", "override"}:
        env["VERIFY_REGRESSION_OUTPUT_DIR"] = str(tmp_path / "logs")
    if case == "mktemp":
        fake = tmp_path / "mktemp"
        fake.write_text("#!/bin/sh\nexit 17\n")
        fake.chmod(0o700)
    git = tmp_path / "git"
    git.write_text('#!/bin/sh\necho started > "$MARKER"\nexit 19\n')
    git.chmod(0o700)
    marker = tmp_path / "started"
    result = subprocess.run(
        [shell, str(VERIFY)], text=True, capture_output=True, env=dict(env, MARKER=str(marker)),
    )
    if case == "override":
        assert marker.exists() and result.returncode == 19
        directory = Path(result.stdout.split("logs=")[1].splitlines()[0])
        assert directory.is_relative_to(tmp_path / "logs") and not directory.stat().st_mode & 0o077
        assert (directory / "run_fast_checks.log").is_file()
    else:
        assert result.returncode != 0 and not marker.exists()
        assert "VERIFY_REGRESSION_OUTPUT_DIR" in result.stderr
        assert "logs=" not in result.stdout
        if case == "mktemp":
            assert result.returncode == 17


@pytest.mark.parametrize("shell", SHELLS)
def test_default_failure_reports_completed_checks(shell, tmp_path):
    for name, body in (("git", "exit 0"), ("python", "echo 'error: injected import error'; exit 17")):
        fake = tmp_path / name
        fake.write_text(f"#!/bin/sh\n{body}\n")
        fake.chmod(0o700)
    result = subprocess.run(
        [shell, str(VERIFY)], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env=dict(os.environ, VERIFY_REGRESSION_OUTPUT_DIR=str(tmp_path), PYTHON=str(tmp_path / "python"),
                 PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}"),
    )
    assert result.returncode == 17
    assert "FAILED (exit 17): run_neon_import_contract" in result.stdout
    assert "1 ok, 1 failed exit=17" in result.stdout
    assert len(result.stdout.splitlines()) <= 20
    directory = Path(next(line.split("logs=", 1)[1] for line in result.stdout.splitlines() if "logs=" in line))
    assert (directory / "run_neon_import_contract.log").read_text().strip() == "error: injected import error"
    assert not (directory / "run_agents_skills_check.log").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_sourced_parallel_logs_are_private_per_call(shell, tmp_path):
    caller = tmp_path / "caller"
    caller.mkdir()
    sentinel = {"0.log": "keep this output", "checks.txt": "keep this index"}
    for name, content in sentinel.items():
        (caller / name).write_text(content)
    logs = tmp_path / "logs"
    script = """
    verify="$1"; shift; source "$verify"
    run_concurrently 'echo first'
    run_concurrently 'echo second'
    """
    result = subprocess.run(
        [shell, "-c", script, "probe", str(VERIFY)], text=True, capture_output=True, check=True,
        env=dict(os.environ, PYTHON=sys.executable, log_dir=str(caller), VERIFY_REGRESSION_OUTPUT_DIR=str(logs)),
    )
    assert {p.name: p.read_text() for p in caller.iterdir()} == sentinel
    directories = [Path(line.removeprefix("[verify] logs=")) for line in result.stdout.splitlines()
                   if line.startswith("[verify] logs=")]
    assert len(directories) == len(set(directories)) == 2
    for directory, message in zip(directories, ("first", "second")):
        assert directory.is_relative_to(logs) and not directory.stat().st_mode & 0o077
        assert (directory / "0.log").read_text().strip() == message
        assert (directory / "checks.txt").read_text().splitlines() == [f"0.log exit=0 echo {message}"]


@pytest.mark.parametrize("shell", SHELLS)
def test_cli_parallel_logs_share_fast_check_directory(shell, tmp_path):
    git = tmp_path / "git"
    git.write_text("#!/bin/sh\nexit 0\n")
    git.chmod(0o700)
    result = subprocess.run(
        [shell, str(VERIFY), "--codex-tooling"], text=True, capture_output=True, check=True,
        env=dict(os.environ, PYTHON=str(git),
                 VERIFY_REGRESSION_OUTPUT_DIR=str(tmp_path), PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}"),
    )
    [directory] = tmp_path.glob("*/*")
    assert result.stdout.count("[verify] logs=") == 1
    assert (directory / "run_fast_checks.log").is_file()
    assert (directory / "0.log").is_file() and (directory / "checks.txt").is_file()


@pytest.mark.parametrize("shell", SHELLS)
def test_parallel_failure_releases_earlier_check(shell, tmp_path):
    # The first command cannot finish until the caller observes the second one's failure.
    script = PARALLEL_PROBE + """
    slow() { read -r reply <&7 && echo "$reply"; }
    broken() {
      echo "diagnostic noise"
      echo "example.py:28: in helper"
      printf 'E   AssertionError: mismatch %01000d END_ARRAY\\n' 1
      echo "FAILED tests/example.py::test_wrong"
      echo "1 failed, 2 passed in test"
      echo "more noise"
      return 17
    }
    run_concurrently slow broken
    """
    with subprocess.Popen(
        [shell, "-c", script, "probe", str(VERIFY)], env=dict(os.environ, VERIFY_REGRESSION_OUTPUT_DIR=str(tmp_path)),
        bufsize=0, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
    ) as child:
        try:
            directory = Path(child.stdout.readline().decode().removeprefix("[verify] logs=").strip())
            assert directory.is_relative_to(tmp_path) and not directory.stat().st_mode & 0o077
            notice = child.stdout.readline().decode()
            assert "FAILED (exit 17): broken" in notice
            output, _ = child.communicate(b"released\n")
            output = output.decode()
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGTERM)
                child.stdout.read()
                child.wait()
    assert child.returncode == 1
    assert "1 ok, 1 failed" in output
    assert "tests/example.py::test_wrong" in output and "AssertionError: mismatch" in output
    assert "noise" not in output and "released" not in output
    assert (directory / "0.log").read_text().strip() == "released"
    log = (directory / "1.log").read_text()
    assert "END_ARRAY" in log and "END_ARRAY" not in output
    assert "diagnostic noise" in log and "more noise" in log
    assert "1.log exit=17 broken" in (directory / "checks.txt").read_text()


def test_long_failure_keeps_the_cause_visible():
    reason = "[" + "1, " * 500 + "]\nE   AssertionError: mismatch " + "0" * 1000
    summary = compact_reason(reason)
    assert summary.startswith("E   AssertionError: mismatch") and len(summary) <= 240


@pytest.mark.parametrize("shell", SHELLS)
def test_interrupted_parallel_keeps_all_completed_results(shell, tmp_path):
    # Wait for the checks to return while the first job is blocked on our pipe.
    script = PARALLEL_PROBE + """
    slow() { read -r reply <&7; }
    finish() { return "$1"; }
    run_concurrently slow 'finish 0' 'finish 1' 'finish 2' 'finish 3' 'finish 4' \
        'finish 5' 'finish 6' 'finish 7' 'finish 8' 'finish 9'
    """
    with subprocess.Popen(
        [shell, "-c", script, "probe", str(VERIFY)], env=dict(os.environ, VERIFY_REGRESSION_OUTPUT_DIR=str(tmp_path)),
        bufsize=0, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
    ) as child:
        try:
            lines = []
            while lines.count("finished") < 10:
                line = child.stdout.readline()
                assert line, lines
                lines.append(line.decode().strip())
            directory = Path(lines[0].removeprefix("[verify] logs="))
            progress = directory / "checks.txt"
            before = progress.read_text() if progress.exists() else ""
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGTERM)
                child.stdout.read()
                child.wait()
    assert child.returncode == 143
    assert set(before.splitlines()) == {f"{i+1}.log exit={i} finish {i}" for i in range(10)}
    assert progress.read_text() == before
    assert any("checks.txt" in line for line in lines)
    assert len(lines) - 10 <= 20


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("invalid, broken", [(False, False), (True, False), (True, True)])
def test_failure_formatter_preserves_status_and_log(shell, tmp_path, invalid, broken):
    raw = b"error: " + (b"\xff" if invalid else "한글".encode()) + b"foo\n"
    (tmp_path / "input").write_bytes(raw)
    script = """
    verify="$1"; shift; source "$verify"
    count=2
    probe() { cat "$log_dir/input"; return 17; }
    run_logged probe
    """
    result = subprocess.run(
        [shell, "-c", script, "probe", str(VERIFY)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        env=dict(os.environ, LC_ALL="C", PYTHON="false" if broken else sys.executable, log_dir=str(tmp_path)),
    )
    assert result.returncode == 17
    assert (tmp_path / "probe.log").read_bytes() == raw
    summary = result.stdout.decode()
    assert "2 ok, 1 failed exit=17" in summary
    if broken:
        assert "formatter failed" in summary
    else:
        assert raw.decode(errors="replace") in summary


@pytest.mark.parametrize("shell", SHELLS)
def test_parallel_spawn_only_filters_job_notices(shell, tmp_path):
    # Inject Bash 3.2 notifications at the last spawn, independent of scheduling.
    script = r"""
    verify="$1"; shift; source "$verify"
    exec 3>&1
    set() {
      if [[ "$1" == +m ]]; then
        echo '[1]   Done                    parallel_check "$index" "$command" < /dev/null' >&2
        echo '[2]+  Exit 1                  parallel_check "$index" "$command" < /dev/null' >&2
        echo 'real spawn warning' >&2
      fi
      builtin set "$@"
    }
    probe() { echo inherited >&3; }
    run_concurrently probe
    echo restored >&3
    """
    result = subprocess.run(
        [shell, "-c", script, "probe", str(VERIFY)], text=True, capture_output=True,
        env=dict(os.environ, VERIFY_REGRESSION_OUTPUT_DIR=str(tmp_path)),
    )
    assert result.returncode == 0 and "inherited" in result.stdout and "restored" in result.stdout
    assert result.stderr.strip() == "real spawn warning"


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("case", ["redirect", "empty", "filter"])
def test_parallel_infrastructure_failure_cannot_pass(shell, tmp_path, case):
    script = """
    verify="$1"; shift; source "$verify"
    start_logs() { log_dir="$VERIFY_REGRESSION_OUTPUT_DIR"; }
    case "$CASE" in
      redirect) mkdir "$VERIFY_REGRESSION_OUTPUT_DIR/spawn.err"; run_concurrently false true ;;
      empty) run_concurrently ;;
      filter)
        set() {
          if [[ "$1" == +m ]]; then echo "real warning" >&2; fi
          builtin set "$@"
        }
        sed() { return 17; }
        run_concurrently true true ;;
    esac
    """
    result = subprocess.run(
        [shell, "-c", script, "probe", str(VERIFY)], text=True, capture_output=True,
        env=dict(os.environ, CASE=case, VERIFY_REGRESSION_OUTPUT_DIR=str(tmp_path)),
    )
    assert result.returncode != 0 and "exit=0" not in result.stdout
    if case == "filter":
        assert "real warning" in result.stderr and "formatter failed" in result.stderr
        assert "real warning" in (tmp_path / "spawn.err").read_text()
        assert "2 ok" in result.stdout and len((tmp_path / "checks.txt").read_text().splitlines()) == 2
    else:
        assert "launched=0 finished=0" in result.stderr
        assert not (tmp_path / "checks.txt").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_group_signal_during_spawn_stops_running_check(shell, tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    script = """
    verify="$1"; shift; source "$verify"
    exec 7<&0 8>&1
    set() {
      if [[ "$1" == +m ]]; then
        echo spawning >&8
        read -r release <&7
      fi
      builtin set "$@"
    }
    slow() {
      trap 'echo stopped >&8; exit 143' TERM
      echo running >&8
      read -r release <&7
    }
    run_concurrently slow
    """
    with subprocess.Popen(
        [shell, "-c", script, "probe", str(VERIFY)], env=dict(os.environ, VERIFY_REGRESSION_OUTPUT_DIR=str(tmp_path)),
        bufsize=0, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True,
    ) as child, ThreadPoolExecutor(max_workers=1) as reader:
        try:
            assert child.stdout.readline().startswith(b"[verify] logs=")
            assert {child.stdout.readline(), child.stdout.readline()} == {b"spawning\n", b"running\n"}
            # A missed TERM leaves slow holding stdout until stdin closes.
            # Drain concurrently, but use the parent's exit to release slow.
            output = reader.submit(child.stdout.read)
            os.killpg(child.pid, signal.SIGTERM)
            child.wait()
        finally:
            child.stdin.close()
    assert child.returncode == 143
    assert output.result().startswith(b"stopped\n")
