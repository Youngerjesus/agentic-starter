"""Regression CLI orchestration, including common checks and parent result validation."""
from __future__ import annotations

from contextlib import contextmanager, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import pytest

from scripts.verification import regression_candidate, regression_entry, regression_isolation


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("argv", [
    ["--module", "alpha"],
    ["--fast", "--requirement", ""],
    ["--fast", "--recheck", "abc"],
    ["--replay", "abc", "--recheck", "abc"],
])
def test_invalid_command_has_usage_status(argv):
    with pytest.raises(SystemExit) as error:
        regression_entry.parse_args(argv)
    assert error.value.code == 2


def test_pytest_runs_from_inventory_and_receives_worker_options(tmp_path):
    checks, command = regression_entry.pytest_commands(tmp_path, 2)
    assert [check[-1] for check in checks] == [
        "--check", ".claude/skills/neon-mode/tests/test_import_contract.py",
        "tests/dev/test_agents_skills_links.py", "tests/dev/test_check_src_readmes.py",
    ]
    assert command[command.index("--rootdir") + 1] == str(tmp_path)
    assert command[command.index("-n") + 1] == "2"
    assert "scripts.verification.regression_plugin" in command
    assert "scripts.verification.regression_imports" in command
    assert not any(arg.startswith(("tests/", "requirements/", "benchmarks/")) for arg in command)


@pytest.mark.parametrize("as_directory", [False, True])
def test_previous_accepts_legacy_parent_and_rejects_child(tmp_path, as_directory):
    result = {"status": "failed", "population": ["case"], "candidate_setup_seconds": 1,
              "inventory_seconds": 1, "common_checks_seconds": 1}
    child = tmp_path / "pytest"
    child.mkdir()
    for directory in (tmp_path, child):
        path = directory / "result.json"
        path.write_text(json.dumps(result))
        previous = regression_entry.previous_result(str(directory if as_directory else path), tmp_path)
        if directory == tmp_path:
            assert regression_entry.read_parent_result(previous) == result
        else:
            with pytest.raises(ValueError, match="최종 result.json"):
                regression_entry.read_parent_result(previous)


def stop_if_interrupted(runner):
    if runner.signum is not None:
        pytest.exit(f"received {signal.Signals(runner.signum).name}", returncode=runner.interruption)


def run_child(runner, command, **kwargs):
    stop_if_interrupted(runner)
    with subprocess.Popen(command, **kwargs) as child:
        runner.child = child
        try:
            if runner.signum is not None:
                child.send_signal(runner.signum)
            stdout, stderr = child.communicate()
        except BaseException:
            if child.poll() is None:
                child.terminate()
            child.communicate()
            raise
        finally:
            runner.child = None
    return subprocess.CompletedProcess(command, child.returncode, stdout, stderr)


@pytest.fixture(scope="module")
def pending_termination():
    # Stay registered through workspace creation, Git setup and all finalizers.
    runner = regression_entry.ChildRunner()
    try:
        with runner.handle_signals():
            yield runner
    finally:
        if runner.signum is not None:
            try:
                signal.raise_signal(runner.signum)
            except KeyboardInterrupt:
                # Teardown may already be running inside pytest_sessionfinish.
                pytest.exit("interrupted", returncode=pytest.ExitCode.INTERRUPTED)


@pytest.fixture(scope="module")
def mini_workspace(pending_termination):
    # Keep the staged bytecode slot warm. Each invocation still gets a fresh checkout.
    with TemporaryDirectory(prefix="mini-entry-") as base:
        workspace = Path(base).resolve()
        template = workspace / "template"
        template.mkdir()
        prepare_template(template, pending_termination)
        stop_if_interrupted(pending_termination)
        yield workspace


def prepare_template(root, runner):
    for path in [
        "scripts/verify", "scripts/verification/pipe_capacity.py",
        "scripts/verification/process_guardian.py", "scripts/verification/regression_runs.py",
        "tests/fast_test_io.py",
        *[str(path.relative_to(ROOT)) for path in (ROOT / "scripts/verification").glob("regression_*.py")],
    ]:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / path, root / path)
    files = {
        "config/regression.yaml": "required_roots: []\n",
        ".claude/skills/neon-mode/tests/test_import_contract.py": "def test_common(): pass\n",
        "tests/dev/test_agents_skills_links.py": ("import os\nassert 'VERIFY_UNSAFE_TEST_TOKEN' not in os.environ\n"
                                               "print('mini skills check')\n"),
        "tests/dev/test_check_src_readmes.py": "print('mini README check')\n",
        "tests/alpha/test_same.py": "def test_alpha(): pass\n",
        "requirements/001-example/tests/test_same.py": "def test_example(): pass\n",
        "conftest.py": "import os\nassert 'VERIFY_UNSAFE_TEST_TOKEN' not in os.environ\n",
    }
    for path, contents in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(contents, encoding="utf-8")
    env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for git in [("init", "-q", "--template="), ("add", "."), ("-c", "user.name=Probe", "-c", "user.email=probe@example.invalid",
                                              "-c", "commit.gpgsign=false", "commit", "-qm", "miniature")]:
        result = run_child(runner, ["git", *git], cwd=root, env=env)
        stop_if_interrupted(runner)
        result.check_returncode()


@pytest.fixture
def mini_repo(mini_workspace, monkeypatch):
    for key in tuple(os.environ):
        if key.startswith(("GIT_", "VERIFY_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = mini_workspace / "repo"
    root.mkdir()
    try:
        shutil.copytree(mini_workspace / "template", root, dirs_exist_ok=True)
        yield root
    finally:
        shutil.rmtree(root)


def limit_mini_plugins(monkeypatch):
    isolated = regression_isolation.isolated_command

    def local_command(command, **paths):
        wrapped, env = isolated(command, **paths)
        if command[1:3] == ["-m", "pytest"] and "-n" not in command:
            # The single-worker mini checkout needs only explicitly loaded plugins.
            env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
        return wrapped, env

    monkeypatch.setattr(regression_isolation, "isolated_command", local_command)


@pytest.fixture
def mini_environment(mini_repo, mini_workspace, monkeypatch):
    with TemporaryDirectory(dir=mini_workspace) as directory:
        tmp_path = Path(directory)
        artifacts = tmp_path / "out"
        configure_environment(monkeypatch, tmp_path, mini_workspace / "cache", artifacts)
        yield artifacts


def configure_environment(monkeypatch, tmp_path, cache, artifacts):
    monkeypatch.setenv("PYTHON", sys.executable)
    monkeypatch.setenv("VERIFY_PYCACHE_DIR", str(cache))
    monkeypatch.setenv("VERIFY_REGRESSION_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("VERIFY_REGRESSION_OUTPUT_DIR", str(artifacts))
    monkeypatch.setenv("VERIFY_WORKER_BUDGET", "1")
    monkeypatch.setenv("VERIFY_UNSAFE_TEST_TOKEN", "fixture")


def result_from_output(stdout, artifacts):
    line = next(line for line in stdout.splitlines() if line.startswith("[verify] run_dir="))
    location = Path(line.partition("=")[2])
    assert location.is_relative_to(artifacts)
    return location, json.loads((location / "result.json").read_text())


@contextmanager
def relay_interruption(pending_termination):
    stop_if_interrupted(pending_termination)
    runner = regression_entry.ChildRunner()
    try:
        yield runner
    finally:
        # Only a signal received here sets signum. A child may independently
        # exit with 128 + signum, which must remain an ordinary test result.
        if runner.signum is not None:
            regression_entry.signal.raise_signal(runner.signum)
        stop_if_interrupted(pending_termination)


@pytest.fixture
def entry_main(mini_repo, mini_environment, monkeypatch, pending_termination):
    def run(*args, expected_status=0):
        previous = os.environ.copy()
        cwd = Path.cwd()
        handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        with relay_interruption(pending_termination) as runner:
            with monkeypatch.context() as local, redirect_stdout(StringIO()) as output:
                local.chdir(mini_repo)
                local.setattr(os, "environ", previous.copy())
                limit_mini_plugins(local)
                local.setattr(regression_entry, "ChildRunner", lambda: runner)
                candidate = regression_entry.run_candidate

                def guarded_candidate(*candidate_args):
                    # main installs its handlers after creating the run directory.
                    stop_if_interrupted(pending_termination)
                    return candidate(*candidate_args)

                local.setattr(regression_entry, "run_candidate", guarded_candidate)
                status = regression_entry.main(list(args))
        assert Path.cwd() == cwd and os.environ == previous
        assert all(signal.getsignal(sig) == handler for sig, handler in handlers.items())
        print(output.getvalue(), end="")
        assert status == expected_status
        return result_from_output(output.getvalue(), mini_environment)

    return run


@pytest.fixture
def mini_cli(entry_main, monkeypatch):
    # The focus/replay and socket tests run all four external checks. Here only
    # the application pytest child needs a real guardian, exit code and journal.
    original = regression_entry.ChildRunner.run

    def run(self, command, **kwargs):
        if command[-1] in {
            "--check", ".claude/skills/neon-mode/tests/test_import_contract.py",
            "tests/dev/test_agents_skills_links.py", "tests/dev/test_check_src_readmes.py",
        }:
            return 0
        return original(self, command, **kwargs)

    # The miniature has a self-contained .git directory, no ignore rules and
    # no Git commands during its pytest run. Read the index and walk files anew
    # at each check so changes in either tree are still visible.
    def copy_git(root, stage, _commit):
        shutil.copytree(root / ".git", stage / ".git", symlinks=True)

    def index_bytes(root):
        return (root / ".git/index").read_bytes()

    def source_paths(root):
        return {
            path for path in regression_candidate._snapshot_paths(root)
            if not regression_candidate._excluded(Path(path))
        }

    monkeypatch.setattr(regression_candidate, "_copy_git", copy_git)
    monkeypatch.setattr(regression_candidate, "_tracked", index_bytes)
    monkeypatch.setattr(regression_candidate, "_source_paths", source_paths)
    monkeypatch.setattr(regression_entry.ChildRunner, "run", run)
    return entry_main


@pytest.fixture
def verify_cli(mini_repo, pending_termination):
    def run(*args):
        command = ["scripts/verify", "--regression", *args]
        with relay_interruption(pending_termination) as runner, runner.handle_signals():
            stop_if_interrupted(pending_termination)
            return run_child(
                runner, command, cwd=mini_repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )


    return run


def test_verify_returns_python_failure_for_missing_run(verify_cli, mini_environment):
    cli = verify_cli("--replay", "missing")
    _, result = result_from_output(cli.stdout, mini_environment)
    assert result["parent_final"] is True
    assert result["mode"] == "replay" and result["status"] == "failed"
    assert result["errors"] == ["이전 result.json을 찾을 수 없습니다: missing"]
    assert cli.returncode == result["exitstatus"] == 1


@pytest.mark.parametrize("args", [
    ["--replay", "prior run/result.json"],
    ["--recheck", "prior run/result.json"],
    ["--fast", "--module", "alpha"],
])
def test_verify_forwards_regression_arguments_and_failure(verify_cli, mini_environment, monkeypatch, args):
    # Exercise the real Bash boundary. Only its Python subprocesses are stubs.
    python = mini_environment.parent / "python"
    python.write_text(
        "#!/bin/sh\n"
        'case "$1" in */regression_runs.py) echo 1; exit 0;; esac\n'
        'printf "%s\\n" "$@" > "$0.args"\n'
        "exit 17\n"
    )
    python.chmod(0o700)
    monkeypatch.setenv("PYTHON", str(python))
    result = verify_cli(*args)
    assert result.returncode == 17
    assert python.with_suffix(".args").read_text().splitlines() == [
        "-m", "scripts.verification.regression_entry", *args,
    ]


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP])
def test_entry_main_relays_parent_signal_after_restoration(entry_main, monkeypatch, sig):
    cwd = Path.cwd()
    environ = os.environ
    relayed = []

    def interrupted(number, frame):
        assert Path.cwd() == cwd and os.environ is environ
        relayed.append(number)

    # Only the synthetic signal uses these handlers. Real interrupts keep
    # reaching pending_termination throughout main and its cleanup.
    original = dict.fromkeys((signal.SIGINT, signal.SIGTERM, signal.SIGHUP), interrupted)
    handlers = original.copy()

    def install(number, handler):
        previous = handlers[number]
        handlers[number] = handler
        return previous

    synthetic = SimpleNamespace(
        SIGINT=signal.SIGINT, SIGTERM=signal.SIGTERM, SIGHUP=signal.SIGHUP,
        signal=install, raise_signal=lambda number: handlers[number](number, None),
    )

    def send_signal(*args):
        synthetic.raise_signal(sig)
        return 0

    monkeypatch.setattr(regression_entry, "signal", synthetic)
    monkeypatch.setattr(regression_entry, "run_candidate", send_signal)
    entry_main(expected_status=128 + sig)
    assert handlers == original
    assert relayed == [sig]


def test_mini_cli_reports_incomplete_migration_and_runs_original(mini_repo, mini_cli, capsys, pending_termination):
    source = "requirements/001-example/tests/test_same.py"
    target = "tests/alpha/test_same.py"
    original = source + "::test_example"
    destination = target + "::test_alpha"

    def digest(path):
        return sha256((mini_repo / path).read_bytes()).hexdigest()

    record = {
        "state": "pending", "decision": "fixture", "reason": "중복 검사 이관",
        "source_files": {source: digest(source)}, "source_ids": [original],
        "shared_inputs": {"conftest.py": digest("conftest.py")}, "retired": [],
        "migrations": [{"source": original, "destination": destination, "staged": True,
                        "destination_sha256": digest(target), "evidence": {"fault": "MISSED"}}],
    }
    config = mini_repo / "config/regression.yaml"
    config.write_text(json.dumps({"required_roots": [], "approvals": {"001-example": record}}))
    staged = run_child(pending_termination, ["git", "add", "config/regression.yaml"], cwd=mini_repo)
    stop_if_interrupted(pending_termination)
    staged.check_returncode()

    _, pending_result = mini_cli()
    assert pending_result["incomplete_approvals"]["001-example"]["state"] == "pending"
    record["collection_proof"] = pending_result["approval_collections"]["001-example"]
    record["state"] = "approved"
    config.write_text(json.dumps({"required_roots": [], "approvals": {"001-example": record}}))
    capsys.readouterr()

    _, result = mini_cli()
    assert result["status"] == "passed"
    assert result["population"] == result["executed"] == [original]
    diagnostic = f"migration proof incomplete: {original} -> {destination}"
    assert result["incomplete_approvals"] == {
        "001-example": {"state": "approved", "effective": "original", "reason": record["reason"],
                        "diagnostics": [diagnostic]},
    }
    output = capsys.readouterr().out
    assert "001-example 제외 미완료" in output
    assert "원본 유지" in output and record["reason"] in output and diagnostic in output


def test_mini_cli_runs_common_checks_and_replays_focus(entry_main):
    location, result = entry_main("--fast", "--module", "alpha")
    assert result["population"] == [
        "requirements/001-example/tests/test_same.py::test_example", "tests/alpha/test_same.py::test_alpha",
    ]
    assert result["status"] == "passed"
    assert result["population"] == result["selected"] == result["executed"]
    assert result["scope_results"]["module:alpha"]["executed_count"] == 1

    assert result["parent_final"] is True
    _, replay = entry_main("--replay", location.name)
    assert replay["status"] == "passed"
    assert replay["candidate"] == result["candidate"]
    assert replay["seed"] == result["seed"]
    assert replay["selected"] == result["selected"]
    assert replay["previous"] == str(location / "result.json")


def test_requirement_scope_runs_all_matches_and_samples_the_rest(mini_repo, mini_cli):
    requirement = "requirements/001-example/tests/test_same.py"
    app = "tests/alpha/test_same.py"
    (mini_repo / requirement).write_text("def test_one(): pass\ndef test_two(): pass\n")
    (mini_repo / app).write_text("".join(f"def test_app_{index}(): pass\n" for index in range(11)))

    _, result = mini_cli("--fast", "--requirement", "001-example")

    scoped_ids = {f"{requirement}::test_one", f"{requirement}::test_two"}
    assert len(result["population"]) == 13
    assert len(result["executed"]) == 4
    assert scoped_ids <= set(result["executed"])
    assert result["scope_results"]["requirement:001-example"]["executed_count"] == 2


def test_mini_cli_keeps_guardian_unix_sockets_in_private_scratch(mini_repo, mini_environment, monkeypatch, verify_cli):
    tmp_path = mini_environment.parent
    long_temp = tmp_path / "long" / ("parent-" + "x" * 96)
    long_temp.mkdir(parents=True)
    monkeypatch.setenv("TMPDIR", str(long_temp))
    with TemporaryDirectory(prefix="verify-sibling-", dir="/tmp") as sibling:
        (mini_repo / "tests/alpha/test_same.py").write_text(
            f"""
import os
from pathlib import Path
import socket
import stat
import tempfile

import pytest


def test_alpha():
    run_temp = Path(tempfile.gettempdir())
    assert run_temp == Path(os.environ["TMPDIR"])
    assert run_temp.name.startswith("guardian-run-")
    scratch = run_temp.parent
    assert scratch.parent == Path("/tmp").resolve()
    assert stat.S_IMODE(scratch.stat().st_mode) == 0o700
    assert scratch.stat().st_uid == os.getuid()
    # Judgment's conftest inserts another temporary directory under xdist.
    with tempfile.TemporaryDirectory(prefix="pytest-gw99-") as worker_temp:
        with tempfile.TemporaryDirectory(prefix="worker-scratch-", dir=worker_temp) as directory:
            address = str(Path(directory) / "quotes.sock")
            assert len(os.fsencode(address)) <= 103
            with socket.socket(socket.AF_UNIX) as listener, socket.socket(socket.AF_UNIX) as client:
                listener.bind(address)
                listener.listen()
                client.connect(address)
                connection, _ = listener.accept()
                connection.close()
    with pytest.raises(PermissionError):
        (Path({sibling!r}) / "denied").touch()
    output = Path(os.environ["VERIFY_REGRESSION_REQUEST"]).parent
    (output / "scratch-path").write_text(str(scratch))
""",
            encoding="utf-8",
        )
        cli = verify_cli("--fast", "--module", "alpha")
        stdout, stderr = cli.stdout, cli.stderr
        assert cli.returncode == 0, stdout + stderr
        location, result = result_from_output(stdout, mini_environment)
        assert "mini skills check" not in stdout and "mini README check" not in stdout
        assert "mini skills check" in (location / "common-2.log").read_text()
        assert "mini README check" in (location / "common-3.log").read_text()
        assert "tests/alpha/test_same.py::test_alpha" in result["executed"]
        assert not (Path(sibling) / "denied").exists()

    scratch = Path((location / "pytest" / "scratch-path").read_text(encoding="utf-8"))
    assert not scratch.exists()


def test_mini_cli_final_write_failure_keeps_only_running_public_result(mini_cli, monkeypatch):
    replace = Path.replace

    def fail_final_replace(source, target):
        if (source.name == ".result.json.parent"
                and json.loads(source.read_text())["status"] == "passed"):
            raise OSError("injected final result write failure")
        return replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_final_replace)
        location, result = mini_cli("--fast", "--module", "alpha", expected_status=1)
    assert result["status"] == "running"
    assert result["exitstatus"] is None
    assert not (location / ".result.json.parent").exists()

    pytest_result = location / "pytest" / "result.json"
    child = json.loads(pytest_result.read_text(encoding="utf-8"))
    assert child["status"] == "passed"
    assert child["selected"] == child["executed"]
    assert "tests/alpha/test_same.py::test_alpha" in child["executed"]

    aliases = [("--replay", pytest_result), ("--recheck", pytest_result.parent)]
    upper = location / "PYTEST"
    if upper.is_dir():
        aliases.extend([("--replay", upper / "result.json"), ("--recheck", upper),
                        ("--recheck", upper / "RESULT.JSON"), ("--replay", upper)])
    copied = location / "copy" / "result.json"
    copied.parent.mkdir()
    shutil.copyfile(pytest_result, copied)
    aliases.append(("--replay", copied))
    for option, previous in aliases:
        _, rejected = mini_cli(option, str(previous), expected_status=1)
        assert rejected["status"] == "failed"
        assert any("최종 result.json" in error for error in rejected["errors"])


def test_mini_cli_rechecks_failure_recorded_before_abrupt_exit(mini_repo, mini_cli, capsys):
    tests = mini_repo / "tests/alpha/test_same.py"
    tests.write_text(
        "import os\n"
        "def test_alpha(): assert False, 'recorded before interruption'\n"
        "def test_exit(): os._exit(17)\n",
        encoding="utf-8",
    )
    location, interrupted = mini_cli("--fast", "--module", "alpha", expected_status=17)
    failed_id = "tests/alpha/test_same.py::test_alpha"
    exit_id = "tests/alpha/test_same.py::test_exit"
    assert interrupted["status"] == "failed"
    assert interrupted["exitstatus"] == 17
    assert interrupted["population"] == interrupted["selected"] == [
        "requirements/001-example/tests/test_same.py::test_example", failed_id, exit_id,
    ]
    assert interrupted["executed"] == []
    assert interrupted["execution_count_complete"] is False
    assert interrupted["related_executed_count"] is None
    assert interrupted["scope_results"]["module:alpha"]["executed_count"] is None
    output = capsys.readouterr().out
    for prefix in ("[verify] 관련 검사", "[verify] module:alpha:", "[verify] mode=focus"):
        summary = next(line for line in output.splitlines() if line.startswith(prefix))
        assert "중단으로 실행 수 미확정" in summary
        assert "executed=0" not in summary and "실행 0건" not in summary and "0건 실행" not in summary
    assert interrupted["failed"] == [failed_id]
    assert len(interrupted["failures"]) == 1
    failure = interrupted["failures"][0]
    assert failure["id"] == failed_id and failure["phase"] == "call"
    assert "recorded before interruption" in failure["reason"]
    journal = (location / "pytest" / "failures.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in journal] == [failure]

    tests.write_text("def test_alpha(): pass\ndef test_exit(): assert False\n", encoding="utf-8")
    _, recheck = mini_cli("--recheck", location.name)
    assert recheck["status"] == "passed"
    assert recheck["selected"] == recheck["executed"] == [failed_id]
    assert recheck["failed"] == []
    assert recheck["previous"] == str(location / "result.json")
    assert recheck["execution_count_complete"] is True
    assert "executed=1" in capsys.readouterr().out


def test_mini_cli_completed_failure_reports_zero_executions(mini_repo, mini_cli, capsys):
    for path in mini_repo.rglob("test_same.py"):
        path.write_text("import pytest\ndef test_skip(): pytest.skip('fixture')\n", encoding="utf-8")
    _, result = mini_cli("--fast", "--module", "alpha", expected_status=1)
    assert result["status"] == "failed"
    assert result["execution_count_complete"] is True
    assert result["executed"] == []
    assert len(result["skipped"]) == 2
    output = capsys.readouterr().out
    assert "executed=0" in output and "실행 0건" in output
    assert "미확정" not in output


@pytest.mark.parametrize("plugin_status, child_status", [("running", 124), ("passed", 0)])
def test_invalid_failure_journal_is_reported_with_valid_records_retained_on_timeout(
    tmp_path, plugin_status, child_status,
):
    nodeid = "tests/alpha/test_same.py::test_alpha"
    request = {"candidate": "test-candidate", "mode": "full", "scopes": [], "seed": 0}
    snapshot = {
        "execution_count_complete": plugin_status == "passed", "unverified": {},
        **request, "status": plugin_status, "exitstatus": child_status,
        "approval_collections": {"invalid": {"source_ids": [nodeid]}},
        "population": [nodeid], "selected": [nodeid], "failed": [], "errors": [],
        "executed": [nodeid] if plugin_status == "passed" else [],
    }
    regression_entry.write_json(tmp_path / "result.json", snapshot)
    failure = {"id": nodeid, "phase": "call", "reason": "failed"}
    outside_selection = {**failure, "id": "tests/alpha/test_same.py::test_other"}
    (tmp_path / "failures.jsonl").write_text(
        "\n".join([json.dumps(failure), json.dumps(failure), json.dumps(outside_selection), "{"]),
        encoding="utf-8",
    )
    result = {**request, "errors": []}
    assert not regression_entry.collect_pytest_result(tmp_path, request, result, child_status)
    assert not result.get("approval_collections")
    assert result["population"] == result["selected"] == [nodeid]
    assert any("중복 실패 기록" in error for error in result["errors"])
    assert any("선택되지 않은 검사 ID" in error for error in result["errors"])
    assert any("failures.jsonl 4번째 줄" in error for error in result["errors"])
    if plugin_status == "running":
        assert result["failed"] == [nodeid]
        assert result["failures"] == [failure]
    else:
        assert any("최종 결과와 실패 기록이 일치하지 않습니다" in error for error in result["errors"])
        assert result["failed"] == snapshot["failed"]


def test_verified_collection_survives_test_body_failure(tmp_path):
    request = {"candidate": "test-candidate", "mode": "full", "scopes": [], "seed": 0}
    nodeid = "requirements/001-example/tests/test_same.py::test_example"
    failure = {"id": nodeid, "phase": "call", "reason": "assert False"}
    proofs = {"001-example": {"source_ids": [nodeid]}}
    snapshot = {
        "execution_count_complete": True, "unverified": {},
        **request, "status": "failed", "exitstatus": 1, "errors": ["pytest exited with status 1"],
        "population": [nodeid], "selected": [nodeid], "executed": [nodeid],
        "failed": [nodeid], "failures": [failure], "approval_collections": proofs,
    }
    regression_entry.write_json(tmp_path / "result.json", snapshot)
    (tmp_path / "failures.jsonl").write_text(json.dumps(failure) + "\n", encoding="utf-8")
    result = {**request, "errors": []}
    assert regression_entry.collect_pytest_result(tmp_path, request, result, 1) == proofs
    assert result["failed"] == [nodeid]
    assert not result.get("approval_collections")  # Publication awaits the candidate check.


@pytest.mark.parametrize(("stop", "status"), [
    ("raise KeyboardInterrupt", 2),
    ("raise KeyboardInterrupt", 1),
    ("pytest.exit('halt', returncode=1)", 1),
])
def test_mini_cli_keyboard_interrupt_does_not_confirm_zero(mini_repo, mini_cli, capsys, stop, status):
    if status == 1 and stop == "raise KeyboardInterrupt":
        with (mini_repo / "conftest.py").open("a") as stream:
            stream.write("def pytest_sessionfinish(session, exitstatus):\n"
                         "    if exitstatus == 2: session.exitstatus = 1\n")
    for path in mini_repo.rglob("test_same.py") if status == 2 else [mini_repo / "tests/alpha/test_same.py"]:
        path.write_text(f"import pytest\ndef test_stop(): {stop}\n", encoding="utf-8")
    directory, result = mini_cli("--fast", "--module", "alpha", expected_status=status)
    assert result["status"] == "failed"
    if status == 2:
        assert result["executed"] == []
    child = json.loads((directory / "pytest/result.json").read_text())
    for record in (result, child):
        assert record["execution_count_complete"] is False
        assert record["related_executed_count"] is None
        assert record["scope_results"]["module:alpha"]["executed_count"] is None
        assert any("pytest interrupted" in error for error in record["errors"])
        assert not any("zero tests executed" in error for error in record["errors"])
    output, errors = capsys.readouterr()
    assert "중단으로 실행 수 미확정" in output
    assert "pytest interrupted" in errors
    assert "zero tests executed" not in output + errors
    assert "executed=0" not in output and "실행 0건" not in output and "0건 실행" not in output


@pytest.mark.parametrize("target", ["", ".", "tests", "../tests/alpha", "--fast", "@args", "/tmp/test_a.py"])
def test_focus_rejects_unsafe_or_implicit_inputs(target):
    with pytest.raises(SystemExit) as usage:
        regression_entry.parse_args(["--focus", target])
    assert usage.value.code == 2


def test_focus_limits_collection_and_execution(mini_repo, mini_cli, capsys):
    (mini_repo / "src").mkdir()
    (mini_repo / "src/probe.py").write_text("VALUE = 7\n")
    path = "tests/alpha/test_same.py"
    (mini_repo / path).write_text(
        "import probe\n"
        "def test_ok(): assert probe.VALUE == 7\n"
        "def test_wrong(): assert False, 'selected failure'\n"
    )
    other = mini_repo / "requirements/001-example/tests/test_same.py"
    other.write_text("invalid syntax in unrelated test\n")
    location, result = mini_cli("--focus", path + "::test_ok")
    assert result["mode"] == "targeted"
    assert result["selected"] == result["executed"] == [path + "::test_ok"]
    assert result["collection_files"] == [path]
    assert not list(location.glob("common-*.log"))
    assert (location / "pytest.log").is_file()
    assert not location.stat().st_mode & 0o077
    with pytest.raises(ValueError, match="--focus"):
        regression_entry.read_parent_result(location / "result.json")
    capsys.readouterr()
    location, result = mini_cli("--focus", "tests/alpha", expected_status=1)
    assert result["failed"] == [path + "::test_wrong"]
    out, err = capsys.readouterr()
    assert path + "::test_wrong" in err and "selected failure" in err
    assert "exit=1" in out and "failed=1" in out
    assert "selected failure" in (location / "pytest.log").read_text()
    assert len((out + err).splitlines()) <= 20


def test_focus_rejects_separate_or_missing_targets(mini_cli):
    _, result = mini_cli("--focus", "tests/dev/test_check_src_readmes.py", "tests/absent", expected_status=1)
    assert result["executed"] == []
    assert all(any(name in error for error in result["errors"]) for name in ("tests/dev", "tests/absent"))


def test_focus_inspects_automatically_imported_setup(mini_repo, mini_cli):
    (mini_repo / "tests/conftest.py").write_text("raise RuntimeError('must not import')")
    (mini_repo / "config/regression.yaml").write_text(
        "classifications:\n  tests/conftest.py:\n    category: external\n"
        "    reason: external setup\n    command: separate run\n"
    )
    directory, result = mini_cli("--focus", "tests/alpha/test_same.py", expected_status=1)
    assert any("tests/conftest.py" in reason and "external" in reason for reason in result["errors"])
    assert not (directory / "pytest.log").exists()


@pytest.mark.parametrize(("alias", "filename"), [
    ("tests/fast_test_io", "__init__.py"),
    ("test_extra", "conftest.py"),
    ("tests/unrelated", "__init__.py"),
])
def test_focus_rejects_setup_alias_before_pytest(mini_repo, mini_cli, monkeypatch, alias, filename):
    from scripts.verification.regression_inventory import discover

    real = mini_repo / "src/example_module"
    real.mkdir(parents=True)
    (real / filename).write_text("raise RuntimeError('must not import')")
    (mini_repo / "config/regression.yaml").write_text(
        f"classifications:\n  src/example_module/{filename}:\n    category: external\n"
        "    reason: external setup\n    command: separate run\n"
    )
    control = discover(mini_repo, targets=("tests/alpha",))
    assert control["errors"] == []
    assert control["files"] == ["tests/alpha/test_same.py"]
    link = mini_repo / alias
    link.symlink_to(os.path.relpath(real, link.parent))

    def unexpected_child(*args, **kwargs):
        pytest.fail("pytest launch attempted through a setup alias")

    monkeypatch.setattr(regression_entry.ChildRunner, "run", unexpected_child)
    directory, result = mini_cli("--focus", "tests/alpha", expected_status=1)
    assert any(alias in error for error in result["errors"])
    assert not (directory / "pytest.log").exists()


@pytest.mark.parametrize("category", ["paid", "external"])
@pytest.mark.parametrize("plugin", [
    "tests/fast_test_io.py", "tests/fast_test_io/__init__.py",
])
def test_focus_checks_mandatory_plugin_before_pytest(mini_repo, mini_cli, category, plugin):
    (mini_repo / plugin).parent.mkdir(exist_ok=True)
    (mini_repo / plugin).write_text("raise RuntimeError('must not import')")
    if category == "paid":
        (mini_repo / plugin).write_text("import pytest\npytestmark = pytest.mark.paid\n")
    else:
        (mini_repo / "config/regression.yaml").write_text(
            f"classifications:\n  {plugin}:\n    category: external\n"
            "    reason: external setup\n    command: separate run\n"
        )
    directory, result = mini_cli("--focus", "tests/alpha", expected_status=1)
    assert any(plugin in error and category in error for error in result["errors"])
    assert not (directory / "pytest.log").exists()


@pytest.mark.parametrize("diagnostic", [
    "src/example.py:17: trailing whitespace.",
    "공통 검사 실패: config/check.yaml",
    "[guardian] absolute timeout expired",
])
def test_common_failure_shows_reason_after_spawn(entry_main, monkeypatch, capsys, diagnostic):
    def fail(self, command, **kwargs):
        self.log.write_text(f"[guardian] spawned pid=123\n{diagnostic}\n[guardian] exiting status=1\n")
        return 1

    monkeypatch.setattr(regression_entry.ChildRunner, "run", fail)
    entry_main("--fast", expected_status=1)
    err = capsys.readouterr().err
    assert diagnostic in err and "spawned" not in err


@pytest.mark.parametrize("cause", ["ModuleNotFoundError: No module named 'missing'", "SyntaxError: invalid syntax"])
def test_collection_summary_names_file_and_exception(entry_main, monkeypatch, capsys, cause):
    path = "tests/alpha/test_same.py"
    staged = "/regression-candidates-v1/" + "a" * 64 + "/1/source/" + path
    trace = f"collection error {path}: ImportError while importing test module '{staged}'.\n"
    trace += f'/importlib/__init__.py:90: in import_module\nE     File "{staged}", line 1\nE   {cause}'

    def run(self, command, **kwargs):
        self.log.write_text(trace)
        return 2

    def collect(directory, request, result, status):
        result["errors"].append(trace)

    monkeypatch.setattr(regression_entry.ChildRunner, "run", run)
    monkeypatch.setattr(regression_entry, "collect_pytest_result", collect)
    directory, result = entry_main("--focus", path, expected_status=2)
    err = capsys.readouterr().err
    assert f"collection error {path}: E   {cause}" in err and "importlib" not in err
    assert trace in result["errors"] and (directory / "pytest.log").read_text() == trace


@pytest.mark.parametrize("stage", ["common", "pytest"])
def test_success_log_never_reported_as_failure(entry_main, monkeypatch, capsys, stage):
    def run(self, command, **kwargs):
        self.log.write_text("unrelated success output")
        return 0

    def abort(*args, **kwargs):
        raise ValueError("later stage failed")

    monkeypatch.setattr(regression_entry.ChildRunner, "run", run)
    if stage == "common":
        monkeypatch.setattr(regression_entry, "pytest_commands", lambda *args: ([["check"]], ["pytest"]))
        monkeypatch.setattr(regression_isolation, "isolated_command",
                            lambda command, **kwargs: (command, {}) if command == ["check"] else abort())
    else:
        monkeypatch.setattr(regression_entry, "collect_pytest_result", abort)
    directory, _ = entry_main("--fast", expected_status=1)
    err = capsys.readouterr().err
    assert "later stage failed" in err and "unrelated success output" not in err
    assert (directory / ("common-0.log" if stage == "common" else "pytest.log")).is_file()


@pytest.mark.parametrize("operation", ["read", "stat"])
def test_unreadable_failure_log_preserves_exit(entry_main, monkeypatch, capsys, operation):
    original_open = Path.open
    original_is_file = Path.is_file

    def fail(self, command, **kwargs):
        self.log.write_bytes(b"original evidence")
        return 130

    def deny_read(path, mode="r", *args, **kwargs):
        if path.name == "common-0.log" and mode == "r":
            assert kwargs.get("encoding") == "utf-8"
            raise PermissionError("injected read failure")
        return original_open(path, mode, *args, **kwargs)

    def deny_stat(path):
        if path.name == "common-0.log":
            raise PermissionError("injected stat failure")
        return original_is_file(path)

    monkeypatch.setattr(regression_entry.ChildRunner, "run", fail)
    if operation == "read":
        monkeypatch.setattr(Path, "open", deny_read)
    else:
        monkeypatch.setattr(Path, "is_file", deny_stat)
    directory, result = entry_main("--fast", expected_status=130)
    captured = capsys.readouterr()
    assert f"injected {operation} failure" in captured.err and "common-0.log" in captured.err
    assert "exit=130" in captured.out and result["exitstatus"] == 130
    assert (directory / "common-0.log").read_bytes() == b"original evidence"
