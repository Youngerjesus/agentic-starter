from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parents[2]


def _pytest(root, monkeypatch, files, *, workers=None, search_path=(), **sources):
    for filename, source in sources.items():
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    request = root / "request.json"
    request.write_text(json.dumps({"inventory": {"files": files}}), encoding="utf-8")
    monkeypatch.setenv("HOME", str(root))
    monkeypatch.setenv("VERIFY_REGRESSION_REQUEST", str(request))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(map(str, (REPO, *search_path))))
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    parallel = [] if workers is None else [
        "-p", "xdist.plugin", "-n", str(workers), "--dist", "loadfile",
    ]
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-v", "-o", "addopts=", "-p", "no:cacheprovider",
         "-p", "scripts.verification.regression_imports", *parallel, *files],
        cwd=root, capture_output=True, text=True, check=False,
    )


def test_duplicate_nonpackage_files_and_bare_imports_keep_path_identity(tmp_path, monkeypatch):
    first = "tests/one/test_shared.py"
    second = "requirements/123-example/tests/test_shared.py"
    first_use = "tests/one/test_consumer.py"
    second_use = "requirements/123-example/tests/test_consumer.py"
    result = _pytest(tmp_path, monkeypatch, [second_use, first_use, first, second], **{
        first: "value = 'first'\ndef test_value():\n    assert value == 'first'\n",
        second: "value = 'second'\ndef test_value():\n    assert value == 'second'\n",
        first_use: (
            "from test_shared import value\n"
            "import helpers\n"
            "def test_import():\n"
            "    import test_shared\n"
            "    assert value + helpers.SUFFIX == 'first!'\n"
            "    assert helpers.__name__ == 'helpers'\n"
            "    assert test_shared is __import__(test_shared.__name__, fromlist=['value'])\n"
        ),
        second_use: "def test_import():\n    from test_shared import value\n    assert value == 'second'\n",
        "tests/one/helpers.py": "SUFFIX = '!'\n",
        "tests/one/do_not_scan.py": "raise AssertionError('arbitrary script was imported')\n",
        "requirements/123-example/tests/do_not_scan.py": "raise AssertionError('unused collision')\n",
        "tests/one/test_unlisted.py": "raise AssertionError('test outside inventory was imported')\n",
    })
    assert result.returncode == 0, result.stdout + result.stderr
    for filename, function in [(first, "test_value"), (second, "test_value"),
                               (first_use, "test_import"), (second_use, "test_import")]:
        assert f"{filename}::{function} PASSED" in result.stdout


def test_failing_bare_dependency_surfaces_on_its_own_collection(tmp_path, monkeypatch):
    consumer = "tests/suite/test_consumer.py"
    broken = "tests/suite/test_broken.py"
    other = "tests/other/test_broken.py"
    result = _pytest(tmp_path, monkeypatch, [consumer, broken, other], **{
        other: "def test_ok():\n    pass\n",
        consumer: "import test_broken\n",
        broken: "def test_partial():\n    pass\nraise RuntimeError('broken dependency')\n",
    })
    assert result.returncode == 2, result.stdout + result.stderr
    assert f"ERROR {consumer} - RuntimeError: broken dependency" in result.stdout
    assert f"ERROR {broken} - RuntimeError: broken dependency" in result.stdout
    assert "::test_partial PASSED" not in result.stdout


def test_duplicate_modules_in_same_named_packages_use_their_own_relative_helpers(tmp_path, monkeypatch):
    first = "tests/one/shared"
    second = "tests/two/shared"
    files = [f"{directory}/test_shared.py" for directory in (first, second)]
    sources = {}
    for directory, value in [(first, "first"), (second, "second")]:
        sources.update({
            f"{directory}/__init__.py": "",
            f"{directory}/helper.py": f"VALUE = {value!r}\n",
            f"{directory}/test_shared.py": (
                f"from .helper import VALUE\ndef test_import():\n    assert VALUE == {value!r}\n"
            ),
        })
    result = _pytest(tmp_path, monkeypatch, files, **sources)
    assert result.returncode == 0, result.stdout + result.stderr
    for filename in files:
        assert f"{filename}::test_import PASSED" in result.stdout


def test_duplicate_modules_preserve_pytest_module_skip_contract(tmp_path, monkeypatch):
    skipped = "tests/accepted/test_shared.py"
    broken = "tests/rejected/test_shared.py"
    result = _pytest(tmp_path, monkeypatch, [skipped, broken], **{
        skipped: "import pytest\npytest.skip('allowed', allow_module_level=True)\n",
        broken: "import pytest\npytest.skip('unexpected')\n",
    })
    assert result.returncode == 2, result.stdout + result.stderr
    assert "ERROR tests/rejected/test_shared.py" in result.stdout
    assert "Use pytest.skip(..., allow_module_level=True)" in result.stdout
    assert "1 skipped, 1 error" in result.stdout


@pytest.mark.parametrize("workers", [1, 2])
def test_duplicate_sibling_helpers_preserve_failure_with_late_imports(tmp_path, monkeypatch, workers):
    first = "tests/one/test_same.py"
    second = "tests/two/test_same.py"
    source = (
        "from helpers import valid\n"
        "def test_same():\n"
        "    assert valid\n"
        "def test_late():\n"
        "    import helpers\n"
        "    assert helpers.valid\n"
    )
    result = _pytest(tmp_path, monkeypatch, [first, second], workers=workers, **{
        first: source,
        second: source,
        "tests/one/helpers.py": "valid = True\n",
        "tests/two/helpers.py": "valid = False\n",
    })
    assert result.returncode == 1, result.stdout + result.stderr
    for function in ("test_same", "test_late"):
        assert f"FAILED {second}::{function}" in result.stdout
    assert "2 failed, 2 passed" in result.stdout


@pytest.mark.parametrize("nested", [False, True])
def test_ambiguous_bare_helper_import_reports_candidate_paths(tmp_path, monkeypatch, nested):
    first = "tests/one/test_one.py"
    second = "tests/two/test_two.py"
    consumer = "tests/third/test_consumer.py"
    one_helper = "tests/one/helpers.py"
    two_helper = "tests/two/helpers.py"
    sources = {
        first: "def test_one():\n    pass\n",
        second: "def test_two():\n    pass\n",
        consumer: "import helpers\n",
        one_helper: "raise AssertionError('ambiguous helper was executed')\n",
        two_helper: "raise AssertionError('ambiguous helper was executed')\n",
    }
    if nested:
        sources[consumer] = "import pytest\npytest.importorskip('optional_wrapper')\n"
        sources["tests/third/optional_wrapper.py"] = "import helpers\n"
    result = _pytest(tmp_path, monkeypatch, [first, second, consumer],
                     search_path=(tmp_path / "tests/third",), **sources)
    assert result.returncode == 2, result.stdout + result.stderr
    assert f"ERROR {consumer}" in result.stdout
    assert "RuntimeError: Ambiguous bare regression helper import 'helpers'" in result.stdout, result.stdout
    assert f"{one_helper}, {two_helper}" in result.stdout
    assert "ambiguous helper was executed" not in result.stdout


@pytest.mark.parametrize("workers", [None, 1, 2])
def test_dynamic_imports_use_sibling_helpers(tmp_path, monkeypatch, workers):
    bad = "requirements/100-new/tests/test_same.py"
    good = "tests/one/test_same.py"
    source = (
        "import importlib\n"
        "def test_manual():\n"
        "    assert __import__('helpers').valid\n"
        "def test_import_module():\n"
        "    assert importlib.import_module('helpers').valid\n"
    )
    result = _pytest(tmp_path, monkeypatch, [bad, good], workers=workers, **{
        bad: source,
        good: source,
        "requirements/100-new/tests/helpers.py": "valid = False\n",
        "tests/one/helpers.py": "valid = True\n",
    })
    assert result.returncode == 1, result.stdout + result.stderr
    for function in ("test_manual", "test_import_module"):
        assert f"FAILED {bad}::{function}" in result.stdout
    assert "2 failed, 2 passed" in result.stdout


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("order", ["cab", "abc", "bac"])
def test_ambiguous_bare_test_import_is_independent_of_collection_order(
    tmp_path, monkeypatch, workers, order,
):
    paths = {"a": "tests/a/test_same.py", "b": "tests/b/test_same.py",
             "c": "tests/c/test_consumer.py"}
    result = _pytest(tmp_path, monkeypatch, [paths[key] for key in order], workers=workers, **{
        paths["a"]: "def test_a():\n    pass\n",
        paths["b"]: "def test_b():\n    pass\n",
        paths["c"]: "import test_same\n",
    })
    assert result.returncode != 0, result.stdout + result.stderr
    assert "ERROR tests/c/test_consumer.py" in result.stdout, result.stdout
    assert "Ambiguous bare regression import 'test_same'" in result.stdout
    assert "tests/a/test_same.py, tests/b/test_same.py" in result.stdout


@pytest.mark.parametrize("directories", [("a",), ("a", "b")])
def test_cross_directory_import_requires_one_explicit_search_path(tmp_path, monkeypatch, directories):
    first = "tests/a/test_same.py"
    second = "tests/b/test_same.py"
    consumer = "tests/c/test_consumer.py"
    search_path = [tmp_path / "tests" / directory for directory in directories]
    result = _pytest(tmp_path, monkeypatch, [first, second, consumer], search_path=search_path, **{
        first: "value = 'a'\n",
        second: "value = 'b'\n",
        consumer: "def test_late():\n    import test_same\n    assert test_same.value == 'a'\n",
    })
    if len(directories) == 1:
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"{consumer}::test_late PASSED" in result.stdout
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert "Ambiguous bare regression import 'test_same'" in result.stdout
        assert f"{first}, {second}" in result.stdout


@pytest.mark.parametrize("expression", [
    "pytest.importorskip('helpers')",
    "pool.submit(importlib.import_module, 'helpers').result()",
    "pool.submit(__import__, 'helpers').result()",
])
def test_indirect_helper_collision_cannot_pass_or_skip(tmp_path, monkeypatch, expression):
    bad = "requirements/100-new/tests/test_same.py"
    good = "tests/one/test_same.py"
    result = _pytest(tmp_path, monkeypatch, [bad, good], **{
        bad: (
            "import pytest, importlib\n"
            "from concurrent.futures import ThreadPoolExecutor\n"
            "def test_indirect():\n"
            "    with ThreadPoolExecutor() as pool:\n"
            f"        assert {expression}.valid\n"
        ),
        good: "def test_ok(): pass\n",
        "requirements/100-new/tests/helpers.py": "valid = False\n",
        "tests/one/helpers.py": "valid = True\n",
    })
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"FAILED {bad}::test_indirect" in result.stdout
    assert "requirements/100-new/tests/helpers.py, tests/one/helpers.py" in result.stdout
    assert "1 failed, 1 passed" in result.stdout


@pytest.mark.parametrize("helper", ["roles", "typing", "cmd", "code"])
def test_relative_helpers_do_not_intercept_standard_imports(tmp_path, monkeypatch, helper):
    sources = {"tests/__init__.py": ""}
    files = []
    for folder in ("a", "b"):
        directory = f"tests/{folder}"
        sources[f"{directory}/__init__.py"] = ""
        sources[f"{directory}/{helper}.py"] = f"VALUE = {folder!r}\n"
        files.append(f"{directory}/test_case.py")
        sources[files[-1]] = (
            f"from .{helper} import VALUE\n"
            f"def test_case(): assert VALUE == {folder!r}\n"
        )
    result = _pytest(tmp_path, monkeypatch, files, **sources)
    assert result.returncode == 0, result.stdout + result.stderr
    for filename in files:
        assert f"{filename}::test_case PASSED" in result.stdout


def test_cached_helper_alias_is_not_a_standard_module(tmp_path, monkeypatch):
    first = "tests/a/test_case.py"
    second = "tests/b/test_case.py"
    result = _pytest(tmp_path, monkeypatch, [first, second], **{
        "tests/__init__.py": "",
        "tests/a/__init__.py": "",
        "tests/b/__init__.py": "",
        "tests/a/typing.py": "valid = True\n",
        "tests/b/typing.py": "valid = False\n",
        first: "def test_ok(): pass\n",
        second: (
            "import pytest, sys\n"
            "from tests.a import typing as other\n"
            "def test_alias():\n"
            "    previous = sys.modules['typing']\n"
            "    try:\n"
            "        sys.modules['typing'] = other\n"
            "        assert pytest.importorskip('typing').valid\n"
            "    finally:\n"
            "        sys.modules['typing'] = previous\n"
        ),
    })
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"FAILED {second}::test_alias" in result.stdout
    assert "tests/a/typing.py, tests/b/typing.py" in result.stdout
    assert "1 failed, 1 passed" in result.stdout


@pytest.mark.parametrize("helper", ["cmd", "code"])
def test_unused_nonpackage_helpers_do_not_break_framework(tmp_path, monkeypatch, helper):
    files = ["tests/a/test_same.py", "tests/b/test_same.py"]
    result = _pytest(tmp_path, monkeypatch, files, **{
        **{path: "def test_ok(): pass\n" for path in files},
        **{f"tests/{folder}/{helper}.py": "raise AssertionError('wrong helper')\n"
           for folder in "ab"},
    })
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 passed" in result.stdout


@pytest.mark.parametrize("expression", [
    "pytest.importorskip('json')",
    "pool.submit(importlib.import_module, 'json').result()",
    "pool.submit(__import__, 'json').result()",
])
def test_cached_dependency_does_not_resolve_unowned_request(tmp_path, monkeypatch, expression):
    files = ["tests/a/test_same.py", "tests/b/test_same.py", "tests/c/test_use.py"]
    result = _pytest(tmp_path, monkeypatch, files, **{
        files[0]: "def test_ok(): pass\n",
        files[1]: "def test_ok(): pass\n",
        files[2]: (
            "import importlib, pytest\n"
            "from concurrent.futures import ThreadPoolExecutor\n"
            "def test_use():\n"
            "    with ThreadPoolExecutor() as pool:\n"
            f"        assert {expression}.loads('1') == 1\n"
        ),
        "tests/a/json.py": "raise AssertionError('wrong helper')\n",
        "tests/b/json.py": "raise AssertionError('wrong helper')\n",
    })
    assert result.returncode == 1, result.stdout + result.stderr
    assert "Ambiguous bare regression helper import 'json'" in result.stdout
    assert "tests/a/json.py, tests/b/json.py" in result.stdout
    assert "1 failed, 2 passed" in result.stdout


@pytest.mark.parametrize(("order", "workers", "expression"), [
    ("abc", None, "pool.submit(importlib.import_module, 'test_same').result()"),
    ("bac", 2, "pool.submit(__import__, 'test_same').result()"),
    ("cab", None, "pytest.importorskip('test_same')"),
])
def test_indirect_test_import_cannot_depend_on_order(tmp_path, monkeypatch, order, workers, expression):
    paths = {folder: f"tests/{folder}/test_same.py" for folder in "ab"}
    paths["c"] = "tests/c/test_use.py"
    result = _pytest(tmp_path, monkeypatch, [paths[key] for key in order], workers=workers, **{
        paths["a"]: "def test_ok(): pass\n",
        paths["b"]: "def test_ok(): pass\n",
        paths["c"]: (
            "import importlib, pytest\n"
            "from concurrent.futures import ThreadPoolExecutor\n"
            "with ThreadPoolExecutor() as pool:\n"
            f"    {expression}\n"
            "def test_use(): pass\n"
        ),
    })
    assert result.returncode != 0, result.stdout + result.stderr
    assert "Ambiguous bare regression import 'test_same'" in result.stdout
    assert "tests/a/test_same.py, tests/b/test_same.py" in result.stdout
    assert "1 skipped" not in result.stdout


@pytest.mark.parametrize("name", ["helpers", "test_same"])
def test_unique_search_path_preserves_indirect_import_identity(tmp_path, monkeypatch, name):
    files = ["tests/a/test_same.py", "tests/b/test_same.py", "tests/c/test_use.py"]
    sources = {path: "def test_ok(): pass\n" for path in files[:2]}
    for folder in "ab":
        path = f"tests/{folder}/{name}.py"
        sources[path] = sources.get(path, "") + (
            "from pathlib import Path\n"
            f"counter = Path({folder!r})\n"
            "assert not counter.exists(), 'module executed twice'\n"
            "counter.touch()\n"
            f"value = {folder!r}\n"
        )
    sources[files[2]] = (
        "import pytest, importlib\n"
        "from concurrent.futures import ThreadPoolExecutor\n"
        "def test_use():\n"
        "    with ThreadPoolExecutor() as pool:\n"
        f"        chosen = pool.submit(importlib.import_module, {name!r}).result()\n"
        f"    assert pytest.importorskip({name!r}) is chosen\n"
        f"    assert __import__({name!r}) is chosen\n"
        "    assert chosen.value == 'a'\n"
    )
    # An equivalent spelling of the configured directory must resolve to
    # the same candidate without making the inventory path itself an alias.
    directory = tmp_path / "tests/a"
    directory.mkdir(parents=True)
    alias = tmp_path / "search-alias"
    alias.symlink_to(directory, target_is_directory=True)
    result = _pytest(tmp_path, monkeypatch, files, search_path=[alias], **sources)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 passed" in result.stdout


def test_ordinary_dependency_uses_original_path_after_prepend(tmp_path, monkeypatch):
    files = ["tests/a/test_same.py", "tests/b/test_same.py", "tests/c/test_use.py"]
    result = _pytest(tmp_path, monkeypatch, files, **{
        files[0]: "def test_ok(): pass\n",
        files[1]: "def test_ok(): pass\n",
        files[2]: (
            "import driver\n"
            "import json.decoder\n"
            "def test_use():\n"
            "    assert driver.fixturedep.VALUE == 'root'\n"
            "    assert json.decoder.JSONDecoder().decode('1') == 1\n"
        ),
        "driver.py": "import fixturedep\n",
        "fixturedep.py": "VALUE = 'root'\n",
        **{f"tests/{folder}/{name}.py": "raise AssertionError('wrong helper')\n"
           for folder in "ab" for name in ("fixturedep", "json")},
    })
    assert result.returncode == 0, result.stdout + result.stderr
    assert "3 passed" in result.stdout



@pytest.mark.parametrize("packaged", [False, True])
def test_duplicate_collection_preserves_actual_package_semantics(tmp_path, monkeypatch, packaged):
    files = ["tests/a/test_same.py", "tests/b/test_same.py"]
    sources = {"tests/__init__.py": ""} if packaged else {}
    for folder, path in zip("ab", files):
        sources[f"tests/{folder}/json.py"] = f"VALUE = {folder!r}\n"
        if packaged:
            sources[f"tests/{folder}/__init__.py"] = ""
            check = f"    assert json.loads('1') == 1 and local_json.VALUE == {folder!r}\n"
            local_import = "from . import json as local_json\n"
        else:
            check = (
                f"    assert json.VALUE == {folder!r}\n"
                "    assert importlib.import_module('json') is json\n"
            )
            local_import = ""
        sources[path] = "import importlib, json\n" + local_import + "def test_use():\n" + check
    result = _pytest(tmp_path, monkeypatch, files, **sources)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 passed" in result.stdout
