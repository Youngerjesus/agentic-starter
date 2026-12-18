from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from claude_agy_teamwork import provider_runtime
from claude_agy_teamwork.provider_runtime import (
    build_agy_argv,
    build_execution_leaf_spec,
    run_finding_arbiter,
    run_read_only_audit,
)


def test_bounded_execution_leaf_uses_sonnet_high_without_changing_agy_provider(
    tmp_path: Path,
) -> None:
    spec = build_execution_leaf_spec(
        command="python -V",
        scratch_dir=tmp_path / "scratch",
        candidate_path=tmp_path / "candidate",
    )
    agy_argv = build_agy_argv("agy", "Do work", timeout_seconds=60)

    assert spec["model"] == "sonnet"
    assert spec["effort"] == "high"
    assert spec["role"] == "read-only execution leaf"
    assert spec["subagent_type"] == "general-purpose"
    assert "--model=gemini-4-argon-high" in agy_argv
    assert "--effort=high" in agy_argv
    assert "--effort=medium" not in agy_argv


def _fake_claude(tmp_path: Path, response: dict) -> tuple[Path, Path]:
    executable = tmp_path / "fake-claude"
    args_path = tmp_path / "argv.json"
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        f"Path({str(args_path)!r}).write_text(json.dumps(args), encoding='utf-8')\n"
        "assert '-p' in args and '--json-schema' in args\n"
        f"print(json.dumps({{'type': 'result', 'subtype': 'success', 'is_error': False, 'result': '', 'structured_output': {response!r}}}))\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return executable, args_path


def _assert_claude_model_args(args: list[str], *, effort: str, ephemeral: bool, cwd: Path) -> None:
    assert args[0] == "-p"
    assert args[args.index("--model") + 1] == "opus"
    assert args[args.index("--effort") + 1] == effort
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert set(args[args.index("--disallowedTools") + 1].split(",")) == {"Edit", "Write", "NotebookEdit"}
    assert args[args.index("--output-format") + 1] == "json"
    json.loads(args[args.index("--json-schema") + 1])
    assert ("--no-session-persistence" in args) is ephemeral
    assert args[args.index("--setting-sources") + 1] == ""
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings["sandbox"]["enabled"] is True
    assert settings["sandbox"]["autoAllowBashIfSandboxed"] is True
    assert settings["sandbox"]["allowUnsandboxedCommands"] is False
    assert str(cwd.resolve()) in settings["sandbox"]["filesystem"]["denyWrite"]
    assert settings["sandbox"]["network"]["allowedDomains"] == []
    assert {"Edit", "Write", "NotebookEdit"} <= set(settings["permissions"]["deny"])
    for codex_only in ("exec", "-c", "--sandbox", "--cd", "--output-schema", "--output-last-message"):
        assert codex_only not in args


@pytest.fixture
def isolated_supervisor(monkeypatch):
    # Model-argument tests execute a fake Claude binary; process ownership and
    # closure behavior are covered by execution-unit tests.
    class Supervisor:
        def __init__(self, **kwargs):
            pass

        def establish_baseline(self):
            pass

        def attach_direct_parent(self, process):
            assert process.pid > 0

        def close(self, process, *, forced):
            assert process.returncode == 0 and not forced
            return SimpleNamespace(quiescent=True)

    monkeypatch.setattr(provider_runtime, "ExecutionUnitSupervisor", Supervisor)


def test_read_only_audit_launches_claude_with_explicit_model_and_effort(tmp_path: Path, isolated_supervisor) -> None:
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    executable, args_path = _fake_claude(tmp_path, {"disposition": "PASS", "findings": []})

    result = run_read_only_audit(
        str(executable), candidate_path=candidate, prompt="Audit",
        evidence_root=tmp_path / "audit-evidence", timeout_seconds=30,
    )

    assert result.disposition == "PASS"
    _assert_claude_model_args(json.loads(args_path.read_text(encoding="utf-8")), effort="high", ephemeral=False, cwd=candidate)


def test_finding_arbiter_launches_claude_with_explicit_model_and_effort(tmp_path: Path, isolated_supervisor) -> None:
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    executable, args_path = _fake_claude(tmp_path, {
        "decisions": [{
            "finding_id": "F-1", "disposition": "REJECT", "blocking": False,
            "evidence_refs": [], "duplicate_of": None,
            "rationale": "No reproduced defect.", "closure_criterion": None,
        }],
    })

    result = run_finding_arbiter(
        str(executable), candidate_path=candidate, candidate_digest="a" * 64,
        review_generation=3, findings=({
            "finding_id": "F-1", "description": "Claim", "evidence_refs": ["test::claim"],
        },), goal="Goal", evidence_root=tmp_path / "arbiter-evidence", timeout_seconds=30,
    )

    assert result.decisions[0].disposition == "REJECT"
    _assert_claude_model_args(json.loads(args_path.read_text(encoding="utf-8")), effort="high", ephemeral=True, cwd=candidate)


@pytest.mark.parametrize('model, effort', [
    ('claude-sonnet-5-5-medium', 'medium'),
    ('claude-sonnet-5-5-high', 'high'),
    ('gemini-4-argon-medium', 'medium'),
    ('gemini-4-argon-high', 'high'),
    ('gemini-3.8-flash-high', 'high'),
])
@pytest.mark.parametrize('continuation', [False, True])
def test_agy_selected_model_has_matching_native_effort(model, effort, continuation):
    argv = build_agy_argv('agy', 'Do work', timeout_seconds=60, model=model,
                          conversation_id='conversation' if continuation else None,
                          boost_continuation=continuation)
    assert f'--model={model}' in argv
    assert [item for item in argv if item.startswith('--effort=')] == [f'--effort={effort}']
    assert '--conversation=conversation' in argv if continuation else '--new-project' in argv
    assert next(item for item in argv if item.startswith('--print=')) == (
        '--print=Do work' if continuation else '--print=/boost Do work')


def test_read_only_audit_rejects_claude_error_result_without_structured_output(tmp_path: Path, isolated_supervisor) -> None:
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    executable = tmp_path / "fake-claude-error"
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "print(json.dumps({'type': 'result', 'subtype': 'error_max_structured_output_retries', "
        "'is_error': True, 'result': 'schema mismatch'}))\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)

    with pytest.raises(RuntimeError, match="did not complete"):
        run_read_only_audit(
            str(executable), candidate_path=candidate, prompt="Audit",
            evidence_root=tmp_path / "audit-evidence", timeout_seconds=30,
        )
    assert not (tmp_path / "audit-evidence" / "claude-audit-output.json").exists()
