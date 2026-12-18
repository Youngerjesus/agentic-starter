"""Sandbox availability and regression result accounting across worker counts."""

import json
import subprocess

import pytest

from tests.verification.test_regression_plugin import LARGE, SMALL, SMALL_ID, project, retirement, run


@pytest.mark.parametrize("workers,mode", [(0, "full"), (2, "focus")])
def test_unavailable_sandbox_keeps_selected_ids_and_blocks_mixed_success(project, workers, mode):
    (project / "conftest.py").write_text(
        "from scripts.verification import regression_plugin\n"
        "regression_plugin._sandbox_unavailable = lambda: 'macOS sandbox-exec denied'\n"
    )
    (project / SMALL).write_text(
        "import pytest\n"
        "@pytest.mark.requires_macos_sandbox\n"
        "@pytest.mark.skipif(True, reason='agy is not installed')\n"
        "def test_one(): assert False, 'must not run'\n"
        "def test_optional(): pytest.skip('optional')\n"
        "def test_ok(): pass\n"
    )
    scopes = ["module:small"] if mode == "focus" else []
    status, result, previous = run(project, mode, mode=mode, workers=workers, scopes=scopes,
                                   inventory={"scopes": {"module:small": [SMALL]}},
                                   extra=("--strict-markers",))
    assert status == pytest.ExitCode.TESTS_FAILED
    assert result["selection_valid"] and result["execution_count_complete"]
    assert len(result["population"]) == 22
    assert len(result["selected"]) == (5 if scopes else 22)
    assert SMALL_ID in result["selected"] and SMALL_ID not in result["executed"]
    assert result["failed"] == []
    assert result["unverified"] == {SMALL_ID: result["skipped"][SMALL_ID]}
    assert "macOS sandbox-exec denied" in result["unverified"][SMALL_ID]
    assert "optional" in result["skipped"][f"{SMALL}::test_optional"]
    if scopes:
        detail = result["scope_results"][scopes[0]]
        assert detail["executed_count"] == detail["unverified_count"] == detail["allowed_skipped_count"] == 1
    else:
        status, again, _ = run(project, "again", mode="recheck", previous=previous)
        assert status != 0 and again["selected"] == [SMALL_ID]
        assert again["unverified"] == result["unverified"]


def test_sandbox_runtime_skip_and_real_failure_rechecked_together(project):
    (project / "conftest.py").write_text(
        "import pytest\n"
        "from scripts.verification import regression_plugin\n"
        "regression_plugin._sandbox_unavailable = lambda: None\n"
        "@pytest.hookimpl(tryfirst=True)\n"
        "def pytest_configure(config):\n"
        "    config.addinivalue_line('markers', 'requires_macos_sandbox: from project')\n"
        "def pytest_sessionstart(session):\n"
        "    markers = session.config.getini('markers')\n"
        "    assert sum(x.startswith('requires_macos_sandbox:') for x in markers) == 1\n"
    )
    source = project / SMALL
    source.write_text(
        "import pytest\npytestmark = pytest.mark.requires_macos_sandbox\n"
        "def test_one(): pytest.skip('Seatbelt only')\n"
        "def test_two(): assert False\n"
        "def test_three(): pass\n"
        "@pytest.mark.skipif(True, reason='agy is not installed')\n"
        "def test_optional(): pass\n"
    )
    status, result, previous = run(project, "broken", workers=2)
    failure = f"{SMALL}::test_two"
    assert status == pytest.ExitCode.TESTS_FAILED
    assert result["failed"] == [failure]
    assert "agy is not installed" in result["skipped"][f"{SMALL}::test_optional"]
    optional = f"{SMALL}::test_optional"
    assert result["unverified"] == {SMALL_ID: "Skipped: Seatbelt only", optional: result["skipped"][optional]}
    source.write_text(source.read_text().replace("pytest.skip('Seatbelt only')", "pass")
                      .replace("assert False", "assert True").replace("skipif(True", "skipif(False"))
    status, checked, _ = run(project, "fixed", mode="recheck", previous=previous)
    assert status == 0, checked["errors"]
    assert checked["selected"] == checked["executed"] == sorted([SMALL_ID, failure, optional])
    assert not checked["unverified"]


def test_missing_plutil_is_unverified_when_other_tests_pass(project):
    (project / "conftest.py").write_text(
        "from scripts.verification import regression_plugin\n"
        "regression_plugin._plutil_unavailable = lambda: 'macOS plutil required'\n"
    )
    (project / SMALL).write_text(
        "import pytest\n@pytest.mark.requires_macos_plutil\ndef test_one(): assert False\n"
    )
    status, result, previous = run(project, "missing", extra=("--strict-markers",))
    assert status == pytest.ExitCode.TESTS_FAILED
    assert result["unverified"] == {SMALL_ID: "Skipped: macOS plutil required"}
    assert len(result["executed"]) == 19 and not result["failed"]
    (project / SMALL).write_text("def test_one(): pass\n")
    status, checked, _ = run(project, "available", mode="recheck", previous=previous)
    assert status == 0 and checked["executed"] == [SMALL_ID] and not checked["unverified"]


def test_sandbox_capability_needs_a_usable_command(monkeypatch):
    from scripts.verification import regression_plugin as plugin

    def probe(command, **kwargs):
        assert command[0] == "/usr/bin/sandbox-exec" and command[-1] == "/usr/bin/true"
        return subprocess.CompletedProcess(command, 1, stderr="denied")

    monkeypatch.setattr(plugin.sys, "platform", "linux")
    assert "macOS" in plugin._sandbox_unavailable()
    monkeypatch.setattr(plugin.sys, "platform", "darwin")
    monkeypatch.setattr(plugin.subprocess, "run", probe)
    assert "denied" in plugin._sandbox_unavailable()


@pytest.mark.parametrize("omit_final", [False, True])
def test_parent_rejects_unverified_success_and_prints_count(tmp_path, monkeypatch, capsys, omit_final):
    from scripts.verification import regression_entry as entry, regression_plugin as plugin

    def candidate(root, run_dir, request, result, runner):
        pytest_dir = run_dir / "pytest"
        passed = f"{LARGE}::test_many[1]"
        entry.write_json(pytest_dir / "result.json", {
            **result, "population": [SMALL_ID, passed], "selected": [SMALL_ID, passed],
            "executed": [passed], "unverified": {} if omit_final else {SMALL_ID: "no sandbox"},
            "skipped": {SMALL_ID: "no sandbox"}, "status": "passed", "exitstatus": 0,
        })
        (pytest_dir / "unverified.jsonl").write_text(
            json.dumps({"id": SMALL_ID, "phase": "setup", "reason": "no sandbox"}) + "\n"
        )
        assert entry.collect_pytest_result(pytest_dir, request, result, 0) is None
        return int(bool(result["errors"]))

    monkeypatch.setenv("VERIFY_REGRESSION_OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(entry, "run_candidate", candidate)
    assert entry.main([]) == 1
    assert "allowed_skipped=0 unverified=1" in capsys.readouterr().out
    record = json.loads(next(tmp_path.glob("*/*/result.json")).read_text())
    assert record["unverified"] == record["skipped"] == {SMALL_ID: "no sandbox"}
    assert record["status"] == "failed"
    if omit_final:
        assert "pytest 최종 결과와 미검증 기록이 일치하지 않습니다" in record["errors"]
    errors = []
    recheck = {"mode": "recheck", "seed": record["seed"]}
    assert plugin._select(recheck, record, set(record["population"]), {}, errors) == {SMALL_ID}
    assert not errors


def test_unverified_keeps_unrelated_pending_collection(project, retirement):
    group, _, ids, inventory = retirement
    (project / "tests/conftest.py").write_text(
        "from scripts.verification import regression_plugin\n"
        "regression_plugin._sandbox_unavailable = lambda: 'macOS sandbox-exec denied'\n"
    )
    (project / "tests/test_current.py").write_text(
        "import pytest\n@pytest.mark.requires_macos_sandbox\ndef test_current(): pass\n"
    )
    status, result, _ = run(project, "pending", inventory=inventory())
    assert status == pytest.ExitCode.TESTS_FAILED and result["unverified"]
    assert result["approval_collections"][group]["source_ids"] == ids


def test_abrupt_exit_recovers_unverified_and_failure_for_recheck(project):
    from scripts.verification.regression_entry import collect_pytest_result

    (project / "conftest.py").write_text(
        "from scripts.verification import regression_plugin\n"
        "regression_plugin._sandbox_unavailable = lambda: 'macOS sandbox-exec denied'\n"
    )
    source = project / SMALL
    source.write_text(
        "import os, pytest\n@pytest.mark.requires_macos_sandbox\n"
        "def test_one(): pass\ndef test_two(): assert False\ndef test_exit(): os._exit(17)\n"
    )
    status, _, path = run(project, "abrupt", abrupt_exit=17)
    request = json.loads(path.with_name("request.json").read_text())
    result = {"mode": request["mode"], "errors": []}
    assert collect_pytest_result(path.parent, request, result, status) is None
    failure = f"{SMALL}::test_two"
    assert result["failed"] == [failure] and not result["execution_count_complete"]
    assert result["unverified"] == result["skipped"] == {SMALL_ID: "Skipped: macOS sandbox-exec denied"}
    previous = project / "parent.json"
    previous.write_text(json.dumps(result))
    source.write_text(source.read_text().replace("test_two(): assert False", "test_two(): os._exit(17)  # interrupted"))
    status, _, path = run(project, "interrupted", mode="recheck", previous=previous, abrupt_exit=17)
    request = json.loads(path.with_name("request.json").read_text())
    interrupted = {"mode": request["mode"], "errors": []}
    assert collect_pytest_result(path.parent, request, interrupted, status) is None
    assert interrupted["selection_valid"] and not interrupted["execution_count_complete"]
    assert interrupted["selected"] == [SMALL_ID, failure]
    assert interrupted["unverified"] == result["unverified"] and not interrupted["failed"]
    previous = project / "interrupted.json"
    previous.write_text(json.dumps(interrupted))
    source.write_text("def test_one(): pass\ndef test_two(): pass\ndef test_exit(): assert False\n")
    status, checked, _ = run(project, "recovered", mode="recheck", previous=previous)
    assert status == 0 and checked["selected"] == checked["executed"] == [SMALL_ID, failure]

_record = {"id": SMALL_ID, "phase": "setup", "reason": "no sandbox"}


@pytest.mark.parametrize("fields,records,expected", [
    ({"unverified": {}}, [], True),
    ({"unverified": {SMALL_ID: "no sandbox"}}, [_record], True),
    ({}, [], False),
    ({"unverified": []}, [], False),
    ({"unverified": {SMALL_ID: 42}}, [], False),
    ({"unverified": {}}, [_record], False),
    ({"unverified": {SMALL_ID: "no sandbox"}}, [], False),
    ({"unverified": {SMALL_ID: "other"}}, [_record], False),
    ({"unverified": {"outside": "no sandbox"}}, [{**_record, "id": "outside"}], False),
    ({"unverified": {SMALL_ID: "no sandbox"}}, [_record, _record], False),
    ({"unverified": {SMALL_ID: "no sandbox"}}, [_record, {**_record, "phase": "teardown"}], False),
    ({"unverified": {}}, [{**_record, "phase": "unknown"}], False),
    ({"unverified": {}}, ["{"], False),
])
def test_complete_unverified_evidence(tmp_path, fields, records, expected):
    from scripts.verification import regression_entry as entry

    request = {"candidate": "test", "mode": "full", "scopes": [], "seed": 0}
    passed = f"{LARGE}::test_many[1]"
    ids = [SMALL_ID, passed]
    proofs = {"group": {"source_ids": [passed]}}
    status = int(bool(fields.get("unverified")))
    entry.write_json(tmp_path / "result.json", {
        **request, **fields, "population": ids, "selected": ids, "executed": [passed],
        "skipped": {SMALL_ID: "no sandbox"}, "execution_count_complete": True,
        "status": "failed" if status else "passed", "exitstatus": status,
        "failed": [], "errors": [], "approval_collections": proofs,
    })
    if records:
        (tmp_path / "unverified.jsonl").write_text(
            "".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in records)
        )
    result = {"errors": [], "unverified": {}}
    assert entry.collect_pytest_result(tmp_path, request, result, status) == (proofs if expected else None)
    assert bool(result["errors"]) is not expected
    assert isinstance(result["unverified"], dict)
    assert all(isinstance(reason, str) for reason in result["unverified"].values())


@pytest.mark.parametrize("workers", [0, 2])
def test_strict_skip_guard_keeps_native_skip_evidence_for_recheck(project, workers):
    from scripts.verification.regression_entry import read_phase_journal

    guard = project / "conftest.py"
    guard.write_text(
        "import pytest\n"
        "@pytest.hookimpl(wrapper=True)\n"
        "def pytest_runtest_makereport(item, call):\n"
        "    report = yield\n"
        "    if report.skipped:\n"
        "        report.outcome = 'failed'\n"
        "        report.longrepr = f'skip forbidden: {item.nodeid}'\n"
        "    return report\n"
        "from scripts.verification import regression_plugin\n"
        "regression_plugin._plutil_unavailable = lambda: 'macOS plutil required'\n"
        "regression_plugin._sandbox_unavailable = lambda: None\n"
    )
    source = project / SMALL
    source.write_text(
        "import pytest\n"
        "@pytest.mark.requires_macos_plutil\n"
        "@pytest.mark.skipif(True, reason='plutil is a macOS tool')\n"
        "@pytest.mark.parametrize('plist', ['run', 'restart'])\n"
        "def test_each_template_passes_plutil_lint(plist): pass\n"
        "@pytest.fixture\n"
        "def cleanup():\n"
        "    yield\n"
        "    pytest.skip('cleanup unavailable')\n"
        "@pytest.mark.requires_macos_sandbox\n"
        "def test_one(cleanup): pytest.skip('Seatbelt only')\n"
        "@pytest.mark.requires_macos_sandbox\n"
        "def test_failure(): assert False\n"
    )
    pair = {f"{SMALL}::test_each_template_passes_plutil_lint[{name}]" for name in ("run", "restart")}
    failure = f"{SMALL}::test_failure"
    pending = sorted(pair | {SMALL_ID, failure})
    status, result, previous = run(project, "blocked", workers=workers)
    assert status == pytest.ExitCode.TESTS_FAILED and result["status"] == "failed"
    assert result["selection_valid"] and result["execution_count_complete"]
    assert result["selected"] == result["population"] and result["failed"] == pending
    reasons = {nodeid: "Skipped: macOS plutil required" for nodeid in pair}
    reasons[SMALL_ID] = "Skipped: Seatbelt only"
    assert result["unverified"] == result["skipped"] == reasons
    assert set(result["executed"]) == set(result["selected"]) - reasons.keys()
    errors = []
    selected = set(result["selected"])
    records = read_phase_journal(previous.with_name("unverified.jsonl"), selected, errors, unverified=True)
    assert {r["id"]: r["reason"] for r in records} == reasons
    failures = read_phase_journal(previous.with_name("failures.jsonl"), selected, errors)
    assert not errors and failures == result["failures"]
    assert {(r["id"], r["phase"]) for r in failures if "skip forbidden:" in r["reason"]} == (
        {(nodeid, "setup") for nodeid in pair} | {(SMALL_ID, "call"), (SMALL_ID, "teardown")}
    )
    guard.write_text(guard.read_text().replace("'macOS plutil required'", "None"))
    source.write_text(source.read_text().replace("skipif(True", "skipif(False")
                      .replace("pytest.skip('Seatbelt only')", "pass")
                      .replace("pytest.skip('cleanup unavailable')", "pass").replace("assert False", "pass"))
    status, checked, _ = run(project, "restored", mode="recheck", previous=previous)
    assert status == 0 and checked["selected"] == checked["executed"] == pending
    assert not checked["unverified"] and not checked["failed"]
