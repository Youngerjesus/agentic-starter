"""Offline process witnesses for the single-process and xdist pytest event streams."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SMALL = "test_small.py"
LARGE = "test_large.py"
SMALL_ID = f"{SMALL}::test_one"


@pytest.fixture
def project(tmp_path):
    (tmp_path / SMALL).write_text("def test_one(): pass\n")
    (tmp_path / LARGE).write_text(
        "import pytest\n@pytest.mark.parametrize('value', range(19))\n"
        "def test_many(value): assert value >= 0\n"
    )
    return tmp_path


def run(project, name, *, workers=0, mode="full", inventory=None, scopes=(),
        previous=None, candidate="fixture", extra=(), abrupt_exit=None):
    directory = project / name
    directory.mkdir()
    request = directory / "request.json"
    data = {
        "inventory": {"files": [SMALL, LARGE], "errors": [], "scopes": {},
                      **(inventory or {})},
        "mode": mode, "scopes": list(scopes), "seed": 3, "candidate": candidate,
        "previous": str(previous) if previous else None,
    }
    request.write_text(json.dumps(data))
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env.update(PYTHONPATH=os.pathsep.join((str(ROOT), str(project))),
               VERIFY_REGRESSION_REQUEST=str(request), PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    plugins = ["-p", "xdist.plugin", "-n", str(workers), "--dist", "loadfile"] if workers else []
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "-p", "scripts.verification.regression_plugin", "-p", "tests.fast_test_io",
         *plugins, *extra],
        cwd=project, env=env, capture_output=True, text=True, check=False,
    )
    result_path = directory / "result.json"
    assert result_path.is_file(), completed.stdout + completed.stderr
    result = json.loads(result_path.read_text())
    if abrupt_exit is not None:
        assert completed.returncode == abrupt_exit and result["status"] == "running"
        return completed.returncode, result, result_path
    assert result["exitstatus"] == completed.returncode, completed.stdout + completed.stderr
    return completed.returncode, result, result_path


def test_focus_replays_across_worker_counts_and_detects_population_drift(project):
    inventory = {
        "scopes": {"module:small": [SMALL], "requirement:fixture": [SMALL_ID]},
        "scope_reasons": {"module:small": {SMALL: ["fixture mapping"]}},
    }
    scopes = ["module:small", "requirement:fixture"]
    status, original, previous = run(project, "focus", mode="focus", scopes=scopes, inventory=inventory)
    assert status == 0, original["errors"]
    assert len(original["population"]) == 20
    assert len(original["selected"]) == 3
    assert SMALL_ID in original["executed"] == original["selected"]
    assert original["scope_results"]["module:small"]["reasons"] == {SMALL: ["fixture mapping"]}
    assert original["scope_results"]["requirement:fixture"]["executed_count"] == 1

    reordered = {**inventory, "files": [LARGE, SMALL]}
    status, replay, record = run(project, "replay", workers=2, mode="replay",
                                 inventory=reordered, previous=previous)
    assert status == 0, replay["errors"]
    assert replay["workers"] == 2
    assert replay["population"] == original["population"]
    assert replay["selected"] == replay["executed"] == original["selected"]
    assert all((record.parent / f"collection-gw{worker}.json").is_file() for worker in range(2))

    source = project / LARGE
    source.write_text(source.read_text().replace("range(19)", "range(1, 20)"))
    status, drift, _ = run(project, "drift", mode="replay", inventory=inventory, previous=previous)
    assert status != 0
    assert f"replay population: missing {LARGE}::test_many[0]" in drift["errors"]
    assert f"replay population: unexpected {LARGE}::test_many[19]" in drift["errors"]
    assert drift["executed"] == []


def test_xdist_failure_journal_and_exact_recheck(project):
    source = project / SMALL
    source.write_text("def test_one(): assert False, 'original failure'\n")
    status, original, previous = run(project, "broken", workers=2)
    assert status == pytest.ExitCode.TESTS_FAILED
    assert original["execution_count_complete"] is True
    assert original["failed"] == [SMALL_ID]
    journal = [json.loads(line) for line in previous.with_name("failures.jsonl").read_text().splitlines()]
    assert journal == original["failures"]
    assert "original failure" in journal[0]["reason"]
    assert journal[0]["phase"] == "call"

    source.write_text("def test_one(): assert True\n")
    status, checked, _ = run(project, "checked", mode="recheck", previous=previous, candidate="fixed")
    assert status == 0, checked["errors"]
    assert len(checked["population"]) == 20
    assert checked["executed"] == checked["selected"] == [SMALL_ID]
    assert checked["failed"] == []


@pytest.mark.parametrize("workers", [0, 2])
def test_collection_error_has_original_reason_and_does_not_run_partial_population(project, workers):
    (project / SMALL).write_text("raise RuntimeError('collection exploded')\n")
    status, result, _ = run(project, "bad-collection", workers=workers)
    assert status != 0
    assert any(SMALL in error and "collection exploded" in error for error in result["errors"])
    assert result["executed"] == []
    assert not result["selection_valid"]


def test_skip_reasons_and_independent_scope_counts(project):
    (project / SMALL).write_text(
        "import pytest\npytest.skip('dependency unavailable', allow_module_level=True)\n"
    )
    keys = ["module:empty", "module:populated"]
    status, result, _ = run(project, "skipped-scope", mode="focus", scopes=keys,
                            inventory={"scopes": {keys[0]: [SMALL], keys[1]: [LARGE]}})
    assert status != 0
    assert result["scope_results"][keys[0]]["executed_count"] == 0
    assert result["scope_results"][keys[1]]["executed_count"] == 19
    assert "dependency unavailable" in result["collection_skipped"][SMALL]
    assert f"{keys[0]}: zero tests executed" in result["errors"]


def test_unrecognized_scope_selector_blocks_selection(project):
    key = "module:partial"
    absent = f"{SMALL}::test_renamed"
    status, result, _ = run(project, "partial", mode="focus", scopes=[key],
                            inventory={"scopes": {key: [SMALL, absent]}})
    assert status != 0
    assert result["scope_results"][key]["unresolved"] == [absent]
    assert result["executed"] == []


def test_migration_ids_are_checked_before_selection(project):
    replacement = f"{LARGE}::test_many[3]"
    inventory = {"omit_ids": [SMALL_ID], "required_ids": [replacement]}
    status, result, _ = run(project, "valid-migration", inventory=inventory)
    assert status == 0, result["errors"]
    assert SMALL_ID not in result["population"]
    assert replacement in result["executed"]

    inventory["required_ids"] = [SMALL_ID]
    status, result, _ = run(project, "invalid-migration", inventory=inventory)
    assert status != 0
    assert f"required migration ID missing from population: {SMALL_ID}" in result["errors"]
    assert result["executed"] == []


def test_recheck_with_one_skipped_failure_remains_unverified(project):
    source = project / SMALL
    source.write_text("def test_one(): assert False\ndef test_two(): assert False\n")
    inventory = {"files": [SMALL]}
    _, _, previous = run(project, "first", inventory=inventory)
    source.write_text(
        "import pytest\ndef test_one(): pass\ndef test_two(): pytest.skip('fixture skipped')\n"
    )
    status, result, _ = run(project, "again", mode="recheck", inventory=inventory, previous=previous)
    skipped = f"{SMALL}::test_two"
    assert status != 0
    assert result["executed"] == [SMALL_ID]
    assert "fixture skipped" in result["skipped"][skipped]
    assert result["unverified"] == {skipped: result["skipped"][skipped]}
    assert f"recheck: prior failed ID still unverified: {skipped}" in result["errors"]


def test_deselection_by_pytest_cannot_reduce_population(project):
    status, result, _ = run(project, "filtered", extra=("-k", "test_one"))
    assert status != 0
    assert len(result["population"]) == 20
    assert result["executed"] == []
    assert f"collection before selection: missing {LARGE}::test_many[0]" in result["errors"]


@pytest.mark.parametrize("workers", [0, 2])
def test_deselection_before_item_collected_blocks_execution(project, workers):
    (project / SMALL).write_text(
        "from pathlib import Path\n"
        "def test_one(): Path('executed').touch()\n"
        "def test_bad(): assert False\n"
    )
    (project / "conftest.py").write_text(
        "import pytest\n"
        "@pytest.hookimpl(wrapper=True)\n"
        "def pytest_make_collect_report(collector):\n"
        "    report = yield\n"
        "    if isinstance(collector, pytest.File) and report.passed:\n"
        "        removed = [item for item in report.result if item.name == 'test_bad']\n"
        "        if removed:\n"
        "            collector.config.hook.pytest_deselected(items=removed)\n"
        "            report.result = [item for item in report.result if item not in removed]\n"
        "    return report\n"
    )
    status, result, _ = run(project, "early-deselection", workers=workers,
                            inventory={"files": [SMALL]})
    assert status != 0
    assert result["status"] == "failed"
    assert f"unexpected deselection: {SMALL}::test_bad" in result["errors"]
    assert not result["selection_valid"]
    assert result["executed"] == []
    assert not (project / "executed").exists()


def test_worker_failure_status_is_reported_even_with_complete_test_reports(project):
    (project / "conftest.py").write_text(
        "import pytest\n"
        "@pytest.hookimpl(wrapper=True)\n"
        "def pytest_runtestloop(session):\n"
        "    result = yield\n"
        "    worker = getattr(session.config, 'workerinput', {}).get('workerid')\n"
        "    if worker == 'gw0':\n"
        "        session.testsfailed += 1\n"
        "    return result\n"
    )
    status, result, _ = run(project, "worker-exit-status", workers=2)
    assert status == pytest.ExitCode.TESTS_FAILED
    assert result["status"] == "failed"
    assert result["selection_valid"]
    assert len(result["executed"]) == 20
    assert result["executed"] == result["selected"]
    assert result["failed"] == []
    assert result["execution_count_complete"] is False
    assert result["related_executed_count"] is None
    assert result["errors"] == ["worker gw0 exited with status 1"]


def test_all_skipped_and_missing_call_report_fail(project):
    source = project / SMALL
    source.write_text("import pytest\ndef test_one(): pytest.skip('fixture skipped')\n")
    inventory = {"files": [SMALL]}
    status, result, _ = run(project, "all-skipped", inventory=inventory)
    assert status != 0
    assert result["skipped"] == {SMALL_ID: "Skipped: fixture skipped"}
    assert result["executed"] == []

    (project / "conftest.py").write_text(
        "def pytest_runtest_protocol(item, nextitem): return True\n"
    )
    status, result, _ = run(project, "missing-protocol", inventory=inventory)
    assert status != 0
    assert f"test result: missing {SMALL_ID}" in result["errors"]


def test_distributed_rejects_different_unselected_population(project):
    (project / SMALL).write_text(
        "import os\nfrom pathlib import Path\n"
        "def test_one(): Path('executed').touch()\n"
        "if os.environ['PYTEST_XDIST_WORKER'] == 'gw0':\n"
        "    def test_variant_zero(): pass\n"
        "else:\n"
        "    def test_variant_one(): pass\n"
    )
    status, result, record = run(project, "worker-drift", workers=2, mode="fast",
                                 inventory={"files": [SMALL]})
    witnesses = [json.loads((record.parent / f"collection-gw{id}.json").read_text())
                 for id in range(2)]
    assert witnesses[0]["selected"] == witnesses[1]["selected"] == [SMALL_ID]
    assert status != 0
    assert len([error for error in result["errors"] if " population:" in error]) == 2
    assert not (project / "executed").exists()


def test_unexpected_duplicate_id_blocks_execution(project):
    (project / "conftest.py").write_text(
        "def pytest_collection_modifyitems(items): items.append(items[0])\n"
    )
    status, result, _ = run(project, "duplicate", inventory={"files": [SMALL]})
    assert status != 0
    assert f"duplicate collected ID: {SMALL_ID}" in result["errors"]
    assert result["executed"] == []


def test_empty_file_is_distinguished_from_a_file_without_a_collector(project):
    (project / SMALL).write_text("def helper(): pass\n")
    status, result, _ = run(project, "empty-file", inventory={"files": [SMALL, LARGE]})
    assert status != 0
    assert f"collected file yielded no tests or module skip: {SMALL}" in result["errors"]

    non_test_file = "unclaimed.py"
    (project / non_test_file).write_text("def helper(): pass\n")
    # An explicit .py file normally gets a collector regardless of its name.
    # Disable the default Python collector in this fixture for that path only.
    (project / "conftest.py").write_text(
        "import pytest\n@pytest.hookimpl(wrapper=True)\n"
        "def pytest_collect_file(file_path):\n"
        "    result = yield\n"
        "    return [] if file_path.name == 'unclaimed.py' else result\n"
    )
    status, result, _ = run(project, "uncollected", inventory={"files": [SMALL, non_test_file]})
    assert status != 0
    assert f"file collection started: missing {non_test_file}" in result["errors"]


def test_focused_scope_can_include_a_file_with_only_approved_omissions(project):
    scope = "module:migrated"
    inventory = {"scopes": {scope: [SMALL, LARGE]}, "omit_ids": [SMALL_ID]}
    status, result, _ = run(project, "migrated", mode="focus", scopes=[scope], inventory=inventory)
    assert status == 0, result["errors"]
    assert result["scope_results"][scope]["omitted_files"][SMALL]["ids"] == [SMALL_ID]
    assert result["scope_results"][scope]["executed_count"] == 19

    inventory["scopes"][scope] = [SMALL_ID, LARGE]
    status, result, _ = run(project, "explicit-omission", mode="focus", scopes=[scope],
                            inventory=inventory)
    assert status != 0
    assert result["scope_results"][scope]["unresolved"] == [SMALL_ID]


@pytest.fixture
def retirement(project):
    from hashlib import sha256

    import yaml

    from scripts.verification.regression_inventory import discover

    group = "999-example"
    path = f"requirements/{group}/tests/test_old.py"
    (project / "obsolete.py").write_text("ready = True\n")
    source = project / path
    source.parent.mkdir(parents=True)
    source.write_text(
        "import obsolete\nimport pytest\n@pytest.mark.parametrize('x', ['A', 'B'])\n"
        "def test_old(x): assert obsolete.ready and x\n"
    )
    ids = [f"{path}::test_old[{x}]" for x in "AB"]
    (project / "config").mkdir()
    (project / "tests").mkdir()
    (project / "tests/test_current.py").write_text("def test_current(): pass\n")
    record = {
        "state": "pending", "reason": "obsolete", "decision": "fixture",
        "source_files": {path: sha256(source.read_bytes()).hexdigest()},
        "shared_inputs": {}, "source_ids": ids.copy(), "retired": ids.copy(), "migrations": [],
    }

    def inventory():
        (project / "config/regression.yaml").write_text(yaml.safe_dump({"approvals": {group: record}}))
        return discover(project)

    return group, record, ids, inventory


@pytest.mark.parametrize("state", ["pending", "rejected", "reactivated", "withdrawn"])
def test_original_collection_must_match_both_lists_exactly(project, retirement, state):
    group, record, ids, inventory = retirement
    record["state"] = state
    for key in ("source_ids", "retired"):
        record[key].pop()
    status, result, _ = run(project, "missing-b", inventory=inventory())
    assert status != 0
    assert f"approval {group} source_ids: unexpected {ids[1]}" in result["errors"]
    assert result["executed"] == []
    assert result["approval_collections"] == {}


@pytest.mark.parametrize("workers", [0, 2])
def test_pending_collection_proof_round_trip(project, retirement, workers):
    group, record, ids, inventory = retirement
    status, result, _ = run(project, "pending", workers=workers, inventory=inventory())
    assert status == 0, result["errors"]
    proof = result["approval_collections"][group]
    assert proof["source_ids"] == ids
    record.update(state="approved", collection_proof=proof)
    (project / "obsolete.py").unlink()
    status, result, _ = run(project, "approved", inventory=inventory())
    assert status == 0, result["errors"]
    assert result["executed"] == ["tests/test_current.py::test_current"]
    for key in ("source_ids", "retired"):
        record[key].pop()
    assert inventory()["errors"]


def test_uncollected_declared_id_cannot_issue_proof(project, retirement):
    group, record, ids, inventory = retirement
    extra = ids[0].replace("[A]", "[C]")
    for key in ("source_ids", "retired"):
        record[key].append(extra)
    status, result, _ = run(project, "extra", inventory=inventory())
    assert status != 0
    assert f"approval {group} source_ids: missing {extra}" in result["errors"]
    assert result["approval_collections"] == {}


@pytest.mark.parametrize("workers", [0, 2])
def test_body_failure_preserves_collection_but_not_success(project, retirement, workers):
    group, _, ids, inventory = retirement
    (project / "obsolete.py").write_text("ready = False\n")
    status, result, _ = run(project, "failed-body", workers=workers, inventory=inventory())
    assert status == pytest.ExitCode.TESTS_FAILED
    assert result["failed"] == ids
    assert result["status"] == "failed"
    assert result["errors"]
    assert result["approval_collections"][group]["source_ids"] == ids


@pytest.mark.parametrize(("phase", "count"), [("setup", 0), ("teardown", 1)])
def test_xdist_fixture_failure_keeps_counts_without_approval(project, retirement, phase, count):
    _, _, ids, inventory = retirement
    current = "tests/test_current.py"
    nodeid = f"{current}::test_current"
    (project / current).write_text(
        f"def {phase}_function(): raise RuntimeError('fixture failure')\n"
        "def test_current(): pass\n"
    )
    key = "module:current"
    data = inventory()
    data["scopes"][key] = [current]
    status, result, _ = run(project, "fixture-failure", workers=2, mode="focus",
                            scopes=[key], inventory=data)
    assert status == pytest.ExitCode.TESTS_FAILED
    assert result["failed"] == [nodeid]
    failure, = result["failures"]
    assert failure["phase"] == phase
    assert "fixture failure" in failure["reason"]
    assert result["execution_count_complete"] is True
    assert result["scope_results"][key]["executed_count"] == count
    assert result["related_executed_count"] == count
    assert (nodeid in result["executed"]) == bool(count)
    assert set(ids) & set(result["executed"]) == set(ids) & set(result["selected"])
    assert result["approval_collections"] == {}


def test_changed_collection_rules_require_new_real_collection(project, retirement):
    from hashlib import sha256

    group, record, ids, inventory = retirement
    path = next(iter(record["source_files"]))
    source = project / path
    with source.open("a") as stream:
        stream.write("\nclass SpecRunner:\n    def test_new(self): assert False\n")
    record["source_files"][path] = sha256(source.read_bytes()).hexdigest()
    status, result, _ = run(project, "original", inventory=inventory())
    assert status == 0
    record.update(state="approved", collection_proof=result["approval_collections"][group])
    settings = project / "pytest.ini"
    settings.write_text("[pytest]\npython_classes = Test Spec\n")
    changed = inventory()
    assert path in changed["files"]
    assert any("pytest.ini" in error for error in changed["errors"])
    settings.unlink()
    restored = inventory()
    assert restored["errors"] == []
    assert path not in restored["files"]

    settings.write_text("[pytest]\npython_classes = Test Spec\n")
    record["shared_inputs"][settings.name] = sha256(settings.read_bytes()).hexdigest()
    assert any("invalid collection_proof" in error for error in inventory()["errors"])
    record["state"] = "pending"
    record.pop("collection_proof")
    new = f"{path}::SpecRunner::test_new"
    status, result, _ = run(project, "unexpected", inventory=inventory())
    assert status != 0
    assert f"approval {group} source_ids: unexpected {new}" in result["errors"]
    assert result["approval_collections"] == {}

    for key in ("source_ids", "retired"):
        record[key].append(new)
    status, result, _ = run(project, "recollect", inventory=inventory())
    assert status == pytest.ExitCode.TESTS_FAILED
    assert result["failed"] == [new]
    assert result["status"] == "failed"
    proof = result["approval_collections"][group]
    assert proof["source_ids"] == sorted([*ids, new])
    record.update(state="approved", collection_proof=proof)
    (project / "obsolete.py").unlink()
    status, result, _ = run(project, "approved", inventory=inventory())
    assert status == 0
    assert result["executed"] == ["tests/test_current.py::test_current"]


def test_missing_protocol_reports_prevent_confirming_zero(project):
    (project / "conftest.py").write_text(
        "def pytest_runtest_protocol(item, nextitem):\n"
        "    if item.nodeid == 'test_small.py::test_one': return True\n"
    )
    key = "module:small"
    status, result, _ = run(project, "missing", mode="focus", scopes=[key],
                            inventory={"scopes": {key: [SMALL]}})
    assert status == pytest.ExitCode.TESTS_FAILED
    assert f"test result: missing {SMALL_ID}" in result["errors"]
    assert result["execution_count_complete"] is False
    assert result["scope_results"][key]["executed_count"] is None
    assert f"{key}: zero tests executed" not in result["errors"]
