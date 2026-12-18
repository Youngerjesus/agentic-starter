from __future__ import annotations

import json

import pytest

from claude_agy_teamwork.cli import (
    _load_decision,
    _load_reframe,
    _load_review,
    build_parser,
    main,
)
from claude_agy_teamwork.engine import EngineExecutionError


def test_cli_exposes_only_the_simple_round_workflow_commands():
    parser = build_parser()
    for command in ("preflight", "init", "run", "resume", "repair", "reframe", "decide", "status", "audit", "reopen", "admit"):
        if command == "preflight":
            args = [command]
        else:
            args = [command, "--task-id", "task-1"]
        parsed = parser.parse_args(args)
        assert parsed.command == command

    with pytest.raises(SystemExit):
        parser.parse_args(["adopt-legacy-hybrid-repair", "--task-id", "task-1"])
    with pytest.raises(SystemExit):
        parser.parse_args(["record-finding-admission", "--task-id", "task-1"])
    with pytest.raises(SystemExit):
        parser.parse_args(["audit", "--task-id", "task-1", "--audit-file", "audit.json"])

    parsed = parser.parse_args([
        "import-review",
        "--task-id", "task-1",
        "--review-file", "/tmp/review.json",
    ])
    assert parsed.command == "import-review"

    prepared = parser.parse_args([
        "prepare-repair", "--task-id", "task-1", "--predecessor-digest", "a" * 64,
    ])
    assert prepared.command == "prepare-repair"
    with pytest.raises(SystemExit):
        parser.parse_args(["prepare-repair", "--task-id", "task-1"])


def test_review_file_loads_one_structured_bundle(tmp_path):
    path = tmp_path / "review.json"
    expected = {"candidate_digest": "a" * 64, "disposition": "PASS"}
    path.write_text(json.dumps(expected), encoding="utf-8")
    assert _load_review(str(path)) == expected

    path.write_text(json.dumps([]), encoding="utf-8")
    with pytest.raises(EngineExecutionError, match="one review object"):
        _load_review(str(path))


def test_preflight_requires_agy_but_not_a_headless_claude_executable(monkeypatch, capsys):
    monkeypatch.setattr(
        "claude_agy_teamwork.cli.shutil.which",
        lambda name: "/usr/bin/agy" if name == "agy" else None,
    )

    assert main(["preflight"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["claude_review"] == "ROOT_COLLABORATION"
    assert "claude" not in output


def test_decision_file_cannot_self_declare_task_orchestrator_authority(tmp_path):
    path = tmp_path / "decision.json"
    path.write_text(
        json.dumps({
            "authority": {
                "kind": "TASK_ORCHESTRATOR",
                "execution_id": "made-up",
            },
            "decisions": [],
        }),
        encoding="utf-8",
    )
    with pytest.raises(EngineExecutionError, match="only decisions"):
        _load_decision(str(path))


def test_reframe_file_contains_only_human_directive_and_outcomes(tmp_path):
    path = tmp_path / "reframe.json"
    expected = (
        "Use direct reviewer execution first.",
        {"F-1": "Independent smoke passes or the candidate is NON_SUCCESS."},
    )
    path.write_text(json.dumps({
        "directive": expected[0],
        "finding_outcomes": expected[1],
    }), encoding="utf-8")
    assert _load_reframe(str(path)) == expected

    path.write_text(json.dumps({
        "directive": expected[0], "finding_outcomes": {},
    }), encoding="utf-8")
    assert _load_reframe(str(path)) == (expected[0], {})

    for forbidden in ("decisions", "authority", "resolution"):
        path.write_text(json.dumps({
            "directive": expected[0],
            "finding_outcomes": expected[1],
            forbidden: [],
        }), encoding="utf-8")
        with pytest.raises(EngineExecutionError, match="only directive and finding_outcomes"):
            _load_reframe(str(path))


def test_reframe_cli_accepts_explicit_single_registry_binding():
    parsed = build_parser().parse_args([
        "reframe",
        "--task-id", "task-1",
        "--reframe-file", "/tmp/reframe.json",
        "--abandoned-registry", "/tmp/provider/work-1/execution-unit/execution-unit-registry.json",
        "--abandoned-registry-digest", "a" * 64,
        "--abandoned-unit-id", "agy-123",
        "--abandoned-pid", "123",
        "--abandoned-start-identity", "Sun Sep 20 19:43:56 2026",
    ])
    assert parsed.abandoned_registry.endswith("execution-unit-registry.json")
    assert parsed.abandoned_registry_digest == "a" * 64
    assert parsed.abandoned_unit_id == "agy-123"
    assert parsed.abandoned_pid == 123
    assert parsed.abandoned_start_identity == "Sun Sep 20 19:43:56 2026"


def test_init_cli_accepts_optional_requirements_path():
    parsed = build_parser().parse_args([
        "init",
        "--task-id", "task-1",
        "--requirements-path", "requirements/feature/requirements.md",
    ])

    assert parsed.requirements_path == "requirements/feature/requirements.md"


def test_withdraw_finish_cli_requires_all_exact_bindings():
    argv=['withdraw-finish','--task-id','task','--provider-evidence','/tmp/work-attempt',
          '--expected-round','1','--expected-revision','3','--conversation-id','conversation',
          '--expected-finish-step','99','--candidate-digest','candidate']
    parsed=build_parser().parse_args(argv)
    assert parsed.command=='withdraw-finish' and parsed.expected_finish_step==99
    for flag in ['--expected-round','--expected-revision','--conversation-id','--expected-finish-step','--candidate-digest']:
        index=argv.index(flag)
        with pytest.raises(SystemExit):build_parser().parse_args(argv[:index]+argv[index+2:])


def test_cli_routes_explicit_to_warning_and_bounded_retry_decisions(monkeypatch, capsys):
    calls = []
    class Engine:
        def resolve_safety_warning(self, task_id, **kwargs):
            calls.append((task_id, kwargs))
            return {"decision": kwargs["decision"]}
        def approve_finalize_retry(self, task_id, **kwargs):
            calls.append((task_id, kwargs))
            return {"additional_attempts": kwargs["additional_attempts"]}
    monkeypatch.setattr("claude_agy_teamwork.cli._engine", lambda _args: Engine())
    assert main(["resolve-safety-warning", "--task-id", "task", "--decision", "continue", "--reason", "files inspected"]) == 0
    assert calls[-1] == ("task", {"decision": "continue", "reason": "files inspected"})
    capsys.readouterr()
    assert main(["approve-finalize-retry", "--task-id", "task", "--conversation-id", "agy-1",
                 "--candidate-digest", "a" * 64, "--additional-attempts", "2", "--cause-resolution", "transport repaired"]) == 0
    assert calls[-1] == ("task", {"conversation_id": "agy-1", "candidate_digest": "a" * 64,
                                 "additional_attempts": 2, "cause_resolution": "transport repaired"})
    with pytest.raises(SystemExit):
        build_parser().parse_args(["approve-finalize-retry", "--task-id", "task"])
    with pytest.raises(SystemExit):
        build_parser().parse_args(["resolve-safety-warning", "--task-id", "task", "--decision", "continue"])


def test_status_reports_retained_pending_safety_observation(monkeypatch, capsys):
    warning = {"warnings": ["host source changed"], "candidate_path": "/candidate", "decision": None}
    class Engine:
        def status(self, task_id):
            return {"phase": "PRODUCING", "finish": None}
        def _config(self, task_id):
            return {"safety_warning": warning}
    monkeypatch.setattr("claude_agy_teamwork.cli._engine", lambda _args: Engine())
    assert main(["status", "--task-id", "task"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["state"]["phase"] == "PRODUCING"
    assert result["safety_warning"] == warning
