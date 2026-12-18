from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from scripts.verification import pipe_capacity, regression_candidate, regression_entry as entry
from scripts.verification import regression_isolation


@pytest.mark.parametrize("failure, miniature", [("공통 점검", False), ("pytest", False), (None, True), (None, False)])
def test_regression_diagnostics(tmp_path, monkeypatch, capsys, failure, miniature):
    def write(path, text=""):
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    write("scripts/verify")
    write("tests/app/test_a.py", "def test_a(): pass")
    if miniature:
        write("config/regression.yaml", "required_roots: []")

    staged = SimpleNamespace(root=tmp_path, cache=tmp_path, candidate="test", commit="test", verify=lambda: None)
    monkeypatch.setattr(regression_candidate, "snapshot", lambda root: nullcontext(staged))
    monkeypatch.setattr(pipe_capacity, "capacity", lambda: 0)
    monkeypatch.setattr(regression_isolation, "isolated_command", lambda cmd, **kwargs: (cmd, {}))
    monkeypatch.setattr(entry, "pytest_commands", lambda root, workers: ([["공통 점검"]], ["pytest"]))
    output = tmp_path / "output"
    monkeypatch.setattr(entry.os, "environ", {"VERIFY_WORKER_BUDGET": "1", "VERIFY_REGRESSION_OUTPUT_DIR": str(output)})

    def run(self, command, **kwargs):
        status = int(pytest.ExitCode.INTERNAL_ERROR) if command == [failure] else 0
        if command == ["pytest"]:
            request = next(output.glob("*/*/pytest/request.json"))
            data = entry.read_json(request)
            ids = data["inventory"]["files"]
            entry.write_json(request.with_name("result.json"), {
                **{key: data[key] for key in ("candidate", "mode", "scopes", "seed")},
                "status": "failed" if status else "passed", "exitstatus": status,
                "population": ids, "selected": ids, "executed": ids, "failed": [], "errors": [], "unverified": {},
                "execution_count_complete": True, "required_roots_disabled": not miniature,
            })
        return status

    monkeypatch.setattr(entry.ChildRunner, "run", run)
    status = entry.main([])
    result = entry.read_json(next(output.glob("*/*/result.json")))
    stderr = capsys.readouterr().err
    assert status == result["exitstatus"] == (3 if failure else 0)
    assert result["status"] == ("failed" if failure else "passed")
    if failure:
        assert failure in stderr and "실행 오류" in stderr
    else:
        assert "실행 오류" not in stderr
    assert ("required_roots: []" in stderr) is miniature
    assert result["required_roots_disabled"] is miniature
