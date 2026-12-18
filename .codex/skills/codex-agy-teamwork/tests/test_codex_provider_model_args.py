from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from codex_agy_teamwork import provider_runtime
from codex_agy_teamwork.provider_runtime import (
    build_agy_argv,
    build_execution_leaf_spec,
    run_finding_arbiter,
    run_read_only_audit,
)


def test_bounded_execution_leaf_uses_luna_high_without_changing_agy_provider(
    tmp_path: Path,
) -> None:
    spec = build_execution_leaf_spec(
        command="python -V",
        scratch_dir=tmp_path / "scratch",
        candidate_path=tmp_path / "candidate",
    )
    agy_argv = build_agy_argv("agy", "Do work", timeout_seconds=60)

    assert spec["model"] == "gpt-6-luna"
    assert spec["reasoning_effort"] == "high"
    assert spec["agent_type"] == "read-only execution leaf"
    assert "--model=gemini-4-argon-high" in agy_argv
    assert "--effort=high" in agy_argv
    assert "--effort=medium" not in agy_argv


def _fake_codex(tmp_path: Path, response: dict) -> tuple[Path, Path]:
    executable = tmp_path / "fake-codex"
    args_path = tmp_path / "argv.json"
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        f"Path({str(args_path)!r}).write_text(json.dumps(args), encoding='utf-8')\n"
        "output = Path(args[args.index('--output-last-message') + 1])\n"
        f"output.write_text(json.dumps({response!r}), encoding='utf-8')\n",
        encoding="utf-8",
    )
    executable.chmod(0o755)
    return executable, args_path


def _assert_codex_model_args(args: list[str], *, reasoning_effort: str) -> None:
    assert args[args.index("--model") + 1] == "gpt-5.6-sol"
    assert args[args.index("-c") + 1] == f"model_reasoning_effort={reasoning_effort}"
    assert args[args.index("--sandbox") + 1] == "read-only"


@pytest.fixture
def isolated_supervisor(monkeypatch):
    # Model-argument tests execute a fake Codex binary; process ownership and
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


def test_read_only_audit_launches_codex_with_explicit_model_and_effort(tmp_path: Path, isolated_supervisor) -> None:
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    executable, args_path = _fake_codex(tmp_path, {"disposition": "PASS", "findings": []})

    result = run_read_only_audit(
        str(executable), candidate_path=candidate, prompt="Audit",
        evidence_root=tmp_path / "audit-evidence", timeout_seconds=30,
    )

    assert result.disposition == "PASS"
    _assert_codex_model_args(json.loads(args_path.read_text(encoding="utf-8")), reasoning_effort="high")


def test_finding_arbiter_launches_codex_with_explicit_model_and_effort(tmp_path: Path, isolated_supervisor) -> None:
    candidate = tmp_path / "candidate"
    candidate.mkdir()
    executable, args_path = _fake_codex(tmp_path, {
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
    _assert_codex_model_args(json.loads(args_path.read_text(encoding="utf-8")), reasoning_effort="medium")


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
