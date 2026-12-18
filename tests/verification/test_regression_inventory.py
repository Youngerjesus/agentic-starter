from pathlib import Path

import pytest
import yaml

from scripts.verification.regression_inventory import discover


def write(root, path, source="def test_example():\n    assert True\n"):
    local = root / path
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_text(source)
    return local


def configure(root, **config):
    write(root, "config/regression.yaml", yaml.safe_dump(config))


@pytest.mark.parametrize("config", [None, {"approvals": {}}])
def test_verify_requires_each_app_root_even_without_configuration(tmp_path, config):
    write(tmp_path, "scripts/verify", "")
    if config is not None:
        configure(tmp_path, **config)
    requirement = "requirements/999-example/tests/test_remaining.py"
    write(tmp_path, requirement)
    assert discover(tmp_path)["errors"] == ["tests: required directory is missing or contains no app test files"]
    write(tmp_path, "tests/verification/test_tool.py")
    assert discover(tmp_path)["errors"] == ["tests: required directory is missing or contains no app test files"]
    app = "tests/new_module/test_new.py"
    write(tmp_path, app)
    assert discover(tmp_path)["errors"] == []
    assert discover(tmp_path)["files"] == sorted([requirement, app])


def test_minimal_fixture_still_discovers_apps_and_separates_tooling(tmp_path):
    write(tmp_path, "scripts/verify", "")
    configure(tmp_path, required_roots=[])
    app = "tests/new_module/test_new.py"
    tool = "tests/codex/test_tool.py"
    write(tmp_path, app)
    write(tmp_path, tool)
    found = discover(tmp_path)
    assert found["errors"] == []
    assert found["files"] == [app]
    assert [entry["path"] for entry in found["separate"]] == [tool]


@pytest.mark.parametrize("value", [None, False, 0, "", {}, ["tests"], [[]]])
def test_rejects_malformed_required_roots(tmp_path, value):
    configure(tmp_path, required_roots=value)
    with pytest.raises(ValueError, match="required_roots"):
        discover(tmp_path)


def test_discovers_new_nested_untracked_tests_and_renames(tmp_path):
    top = "tests/brand_new/nested/test_same.py"
    req = "requirements/999-new/tests/subdir/test_same.py"
    other = "tests/regression/brand_new/also/example_test.py"
    root = "tests/test_on_the_root.py"
    for path in (top, req, other, root):
        write(tmp_path, path)
    write(tmp_path, "requirements/999-new/reports/tests/test_report.py")
    write(tmp_path, "benchmarks/manual/test_paid.py")
    first = discover(tmp_path)
    assert first["files"] == sorted([top, req, other, root])
    assert first["scopes"]["module:brand_new"] == sorted([top, other])
    assert first["scopes"]["requirement:999-new"] == [req]
    assert first["errors"] == []

    renamed = "tests/brand_new/nested/test_renamed.py"
    (tmp_path / top).rename(tmp_path / renamed)
    (tmp_path / req).unlink()
    later = discover(tmp_path)
    assert later["files"] == sorted([renamed, other, root])
    assert "requirement:999-new" not in later["scopes"]


def test_distinguishes_side_modes_helpers_data_and_unknown_before_import(tmp_path):
    for name in ("codex", "claude", "verification", "dev"):
        write(tmp_path, f"tests/{name}/nested/test_tool.py", "raise RuntimeError('no imports')\n")
    write(tmp_path, "tests/a/test_example.py", "raise RuntimeError('no imports')\n")
    write(tmp_path, "tests/a/fixture.py", "RUNTIME = 'fake'\n")
    write(tmp_path, "tests/a/test_payload.json", "{}")
    write(tmp_path, "tests/a/manual_probe.py", "def test_named_the_wrong_way(): pass\n")
    write(tmp_path, "tests/a/another_probe.sh", "#!/bin/sh\nexit 1\n")
    external = "tests/a/test_external.py"
    write(tmp_path, external, "import pytest\n@pytest.mark.external\ndef test_case(): pass\n")

    found = discover(tmp_path)
    by_path = {entry["path"]: entry for entry in found["separate"]}
    assert found["files"] == ["tests/a/test_example.py"]
    assert by_path["tests/a/fixture.py"]["category"] == "helper"
    assert by_path["tests/a/test_payload.json"]["category"] == "data"
    assert by_path["tests/verification/nested/test_tool.py"]["category"] == "shared-tooling"
    for name in ("codex", "claude"):
        assert by_path[f"tests/{name}/nested/test_tool.py"]["command"] == f"scripts/verify --{name}-tooling"
    assert by_path["tests/dev/nested/test_tool.py"]["category"] == "dev"
    assert len(found["errors"]) == 3
    assert by_path[external]["category"] == "unknown"

    configure(tmp_path, classifications={
        external: {"category": "external", "reason": "Opt-in sandbox", "command": "manual sandbox job"},
        "tests/a/manual_probe.py": {"category": "manual", "reason": "Investigative", "command": "python standalone"},
        "tests/a/another_probe.sh": {"category": "paid", "reason": "Usage billed", "command": "owner run"},
    })
    found = discover(tmp_path)
    assert found["errors"] == []
    assert {item["category"] for item in found["separate"]} >= {"external", "manual", "paid"}


def test_shared_scope_matches_exact_selectors_and_records_partial_resolution(tmp_path):
    shared = "requirements/123-coverage/tests/test_same.py"
    file_scope = "tests/strategy/test_step.py"
    missing = "tests/strategy/test_missing.py"
    write(tmp_path, shared)
    write(tmp_path, file_scope)
    key = "module:strategy"
    exact = shared + "::test_example"
    configure(tmp_path, scopes={key: [
        {"target": exact, "reason": "shared entry behavior"},
        {"target": missing, "reason": "former entry behavior"},
    ]})
    found = discover(tmp_path)
    assert found["files"] == sorted([file_scope, shared])
    assert found["errors"] == []
    assert found["scopes"][key] == sorted([file_scope, exact])
    assert found["scope_reasons"][key][exact] == ["shared entry behavior"]
    assert missing in found["scope_errors"][key][0]


def test_unknown_scope_config_reports_actionable_error(tmp_path):
    configure(tmp_path, scopes={"module:": [{"target": "tests/test_main.py", "reason": "entry"}]})
    with pytest.raises(ValueError, match="use module:NAME"):
        discover(tmp_path)


def test_does_not_follow_symlink_files_or_directories(tmp_path):
    source = write(tmp_path, "elsewhere/test_example.py")
    outside = source.parent
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_external.py").symlink_to(source)
    (tmp_path / "tests/linked").symlink_to(outside, target_is_directory=True)
    found = discover(tmp_path)
    assert found["files"] == []
    assert {entry["path"] for entry in found["separate"]} == {
        "tests/test_external.py", "tests/linked",
    }
    assert len(found["errors"]) == 2


def test_config_rejects_duplicate_keys_before_applying_decisions(tmp_path):
    write(tmp_path, "config/regression.yaml", "approvals: {}\napprovals: {}\n")
    with pytest.raises(ValueError, match="duplicate key 'approvals'"):
        discover(tmp_path)


@pytest.mark.parametrize("directory", [
    "tests/example/promptfoo",
    "requirements/011-rejudge-aware-review/tests/ac010-promptfoo",
])
def test_directory_classification_requires_exact_evidence_for_pytest_candidates(tmp_path, directory):
    test_path = f"{directory}/nested/test_offline.py"
    paid_path = f"{directory}/nested/test_paid.py"
    driver_path = f"{directory}/run.sh"
    write(tmp_path, test_path, "def test_offline(): assert False\n")
    write(tmp_path, paid_path, "import pytest\n@pytest.mark.paid\ndef test_paid(): pass\n")
    write(tmp_path, driver_path, "exit 1\n")
    rule = {"category": "paid", "reason": "Provider evaluation", "command": "owner run"}
    configure(tmp_path, classifications={directory: rule})

    found = discover(tmp_path)
    assert found["files"] == [test_path]
    assert {entry["path"]: entry["category"] for entry in found["separate"]} == {
        driver_path: "paid", paid_path: "unknown",
    }
    assert len(found["errors"]) == 1
    assert paid_path in found["errors"][0]

    configure(tmp_path, classifications={directory: rule, paid_path: rule})
    found = discover(tmp_path)
    assert found["files"] == [test_path]
    assert found["errors"] == []
    assert {entry["path"]: entry["category"] for entry in found["separate"]} == {
        driver_path: "paid", paid_path: "paid",
    }


@pytest.mark.parametrize("opt_in", [False, True])
@pytest.mark.parametrize(("declaration", "mark"), [
    ("import pytest", "pytest.mark.external"),
    ("from pytest import mark as m", "m.operational"),
    ("import pytest\nmarkers = pytest.mark", "markers.paid"),
    ("import pytest as pt\nmarkers = pt.mark", "markers.production"),
    ("from pytest import mark as m\nmarkers = m", "markers.external"),
    ("import pytest as pt", "pt.mark.live"),
    ("from pytest import mark", "mark.network"),
    ("from pytest import fixture, mark as m", "m.paid"),
    ("from pytest import mark as m", "m.production"),
])
def test_external_mark_alias_is_quarantined_before_import(tmp_path, declaration, mark, opt_in):
    path = "tests/new_module/test_marked.py"
    write(tmp_path, path, f"{declaration}\nraise RuntimeError('no imports')\n@{mark}\ndef test_case(): pass\n")
    if opt_in:
        configure(tmp_path, classifications={
            path: {"category": "app-opt-in", "reason": "Mixed checks", "command": "owner run"},
        })

    found = discover(tmp_path)
    assert found["files"] == []
    assert found["separate"][0]["path"] == path
    assert found["separate"][0]["category"] == "unknown"
    assert f"pytest {mark.rsplit('.', 1)[1]} mark" in found["errors"][0]


def test_app_opt_in_preserves_offline_checks_and_separate_instructions(tmp_path):
    path = "requirements/999-new/tests/test_mixed.py"
    rule = {"category": "app-opt-in", "reason": "Mixed checks", "command": "owner run"}
    configure(tmp_path, classifications={path: rule})
    write(tmp_path, path, "import pytest\ndef test_offline(): pass\n"
          "@pytest.mark.skip(reason='requires supplied data')\ndef test_optional(): pass\n")
    found = discover(tmp_path)
    assert found["errors"] == []
    assert found["files"] == [path]
    assert found["separate"] == [dict(rule, path=path)]


def test_app_opt_in_requires_pytest_filename(tmp_path):
    path = "tests/new_module/manual.py"
    write(tmp_path, path)
    configure(tmp_path, classifications={
        path: {"category": "app-opt-in", "reason": "Mixed checks", "command": "owner run"},
    })
    with pytest.raises(ValueError, match="app-opt-in requires an exact pytest filename"):
        discover(tmp_path)


@pytest.mark.parametrize("declaration", [
    "import pytest\npt = pytest\npytestmark = pt.mark.paid",
    "from pytest import *\npytestmark = mark.paid",
])
def test_module_paid_mark_is_quarantined_before_import(tmp_path, declaration):
    path = "tests/new_module/test_marked.py"
    write(tmp_path, path, f"{declaration}\ndef test_case(): pass\n")
    found = discover(tmp_path)
    assert found["files"] == []
    assert "pytest paid mark" in found["errors"][0]


@pytest.mark.parametrize("attribute", ["mark.paid", "item.mark.paid"])
def test_ordinary_mark_attribute_does_not_exclude_offline_test(tmp_path, attribute):
    path = "tests/new_module/test_offline.py"
    write(tmp_path, path, "import pytest\nclass Item: paid = False\nmark = Item()\nitem = Item()\n"
          f"item.mark = mark\ndef test_case(): assert not {attribute}\n")
    found = discover(tmp_path)
    assert found["files"] == [path]
    assert found["errors"] == []


@pytest.mark.parametrize(("test_path", "setup_path", "classification"), [
    ("requirements/999-new/tests/test_offline.py", "requirements/__init__.py", False),
    ("requirements/999-new/tests/test_offline.py", "requirements/__init__.py", True),
    ("requirements/999-new/tests/test_offline.py", "requirements/999-new/__init__.py", False),
    ("requirements/999-new/tests/test_offline.py", "requirements/999-new/__init__.py", True),
    ("requirements/999-new/tests/test_offline.py", "tests_extra/conftest.py", False),
    ("requirements/999-new/tests/test_offline.py", "tests_extra/conftest.py", True),
    ("tests/example/promptfoo/test_offline.py", "tests/example/promptfoo/conftest.py", False),
    ("tests/example/promptfoo/test_offline.py", "tests/example/promptfoo/__init__.py", False),
    ("tests/example/promptfoo/test_offline.py", "tests/example/promptfoo/__init__.py", True),
    ("requirements/999-new/tests/test_offline.py", "requirements/999-new/conftest.py", False),
    ("requirements/999-new/tests/test_offline.py", "conftest.py", False),
    ("requirements/999-new/tests/test_offline.py", "conftest.py", True),
])
def test_active_pytest_setup_is_checked_before_collection(tmp_path, test_path, setup_path, classification):
    write(tmp_path, test_path)
    rule = {"category": "paid", "reason": "Provider evaluation", "command": "owner run"}
    directory = "tests/example/promptfoo"
    configure(tmp_path, classifications={directory: rule})
    write(tmp_path, setup_path, "# offline setup\n")

    safe = discover(tmp_path)
    assert safe["files"] == [test_path]
    assert safe["errors"] == []

    if classification:
        configure(tmp_path, classifications={directory: rule, setup_path: rule})
    else:
        write(tmp_path, setup_path, "from pytest import mark as m\npytestmark = m.paid\n"
              "raise RuntimeError('PAID_SETUP_IMPORTED')\n")

    errors = discover(tmp_path)["errors"]
    assert len(errors) == 1
    assert setup_path in errors[0] and "paid" in errors[0]


@pytest.mark.parametrize("setup_path", ["requirements/__init__.py", "tests_extra/conftest.py"])
def test_operational_setup_is_blocked_before_collection(tmp_path, setup_path):
    write(tmp_path, "requirements/999-new/tests/test_offline.py")
    write(tmp_path, setup_path, "import pytest\npytestmark = pytest.mark.operational\n")
    errors = discover(tmp_path)["errors"]
    assert len(errors) == 1
    assert setup_path in errors[0] and "pytest operational mark" in errors[0]


def test_does_not_consider_unrelated_sibling_setup_an_automatic_import(tmp_path):
    path = "requirements/999-new/tests/test_offline.py"
    write(tmp_path, path)
    for setup in ("other/conftest.py", "requirements/998-other/conftest.py", "requirements/998-other/__init__.py"):
        write(tmp_path, setup, "from pytest import mark as m\npytestmark = m.paid\n")

    found = discover(tmp_path)
    assert found["files"] == [path]
    assert found["errors"] == []


def test_duplicate_test_loader_checks_package_across_namespace_directory(tmp_path):
    tests = ["tests/group/nested/test_same.py", "tests/other/test_same.py"]
    setup = "tests/group/__init__.py"
    for path in tests:
        write(tmp_path, path)
    write(tmp_path, setup, "from pytest import mark as m\npytestmark = m.paid\n")

    found = discover(tmp_path)
    assert found["files"] == tests
    assert len(found["errors"]) == 1
    assert setup in found["errors"][0] and "paid" in found["errors"][0]
