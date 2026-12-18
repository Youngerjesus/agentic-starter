"""Executable external-CRO configuration and process boundary checks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tomllib

import pytest


SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

import supervisor
from supervisor import CodexSupervisor, TimerConfig


ROOT = Path(__file__).resolve().parents[4]
CRO_PATH = ROOT / ".codex" / "agents" / "codex-review-orchestrator.toml"


def _fake_codex(tmp_path: Path, body: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    executable = tmp_path / "codex"
    executable.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    return executable


def test_command_reaches_contained_process_with_canonical_cro_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture = tmp_path / "invocation.json"
    monkeypatch.setenv("CRO_TEST_CAPTURE", str(capture))
    _fake_codex(
        tmp_path,
        "import json, os, pathlib, sys\n"
        "pathlib.Path(os.environ['CRO_TEST_CAPTURE']).write_text(json.dumps(sys.argv[1:]))\n"
        "print(json.dumps({'type':'turn.started'}))\n"
        "print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Inspected.'}}))\n"
        "print(json.dumps({'type':'turn.completed'}))\n",
        monkeypatch,
    )
    agenda = '검토 질문: preserve "quotes", \\slashes, and newlines.\nSecond question.'
    metadata, findings, bundle = CodexSupervisor(output_base_dir=tmp_path / "runs").run_review(
        agenda,
        cwd=tmp_path,
    )
    args = json.loads(capture.read_text(encoding="utf-8"))
    overrides = {}
    for i, arg in enumerate(args):
        if arg == "-c":
            key, value = args[i + 1].split("=", 1)
            try:
                overrides[key] = tomllib.loads("value=" + value)["value"]
            except tomllib.TOMLDecodeError:
                overrides[key] = value
    canonical = tomllib.loads(CRO_PATH.read_text(encoding="utf-8"))

    assert overrides["developer_instructions"].startswith(canonical["developer_instructions"])
    assert overrides["model_reasoning_effort"] == canonical["model_reasoning_effort"]
    assert args[args.index("--model") + 1] == canonical["model"]
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert args[args.index("--enable") + 1] == "multi_agent"
    assert args[-1].count(agenda) == 1
    assert metadata.supervisor_status == "COMPLETED"
    assert metadata.pid is not None and metadata.pgid == metadata.pid
    assert findings is None
    assert (bundle / "review_report.md").read_text() == "Inspected."


@pytest.mark.parametrize(
    "role_contents",
    [
        None,
        "invalid = [",
        'sandbox_mode = "read-only"\nmodel = "gpt-6.2-sol"\nmodel_reasoning_effort = "high"',
        'sandbox_mode = "read-only"\nmodel = "gpt-6.2-sol"\nmodel_reasoning_effort = "high"\ndeveloper_instructions = "  "',
        'sandbox_mode = "read-only"\nmodel = "gpt-6.2-sol"\nmodel_reasoning_effort = "high"\ndeveloper_instructions = ["wrong type"]',
        'sandbox_mode = "workspace-write"\nmodel = "gpt-6.2-sol"\nmodel_reasoning_effort = "high"\ndeveloper_instructions = "Review."',
        'sandbox_mode = "read-only"\nmodel_reasoning_effort = "high"\ndeveloper_instructions = "Review."',
        'sandbox_mode = "read-only"\nmodel = "gpt-6.2-sol"\nmodel_reasoning_effort = 42\ndeveloper_instructions = "Review."',
    ],
)
def test_missing_or_malformed_canonical_role_fails_without_starting_legacy_review(
    role_contents: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    role = tmp_path / "codex-review-orchestrator.toml"
    if role_contents is not None:
        role.write_text(role_contents, encoding="utf-8")
    monkeypatch.setattr(supervisor, "CRO_ROLE_PATH", role, raising=False)

    def must_not_start(*args, **kwargs):
        pytest.fail("invalid canonical CRO role must not launch a legacy solo review")

    monkeypatch.setattr(supervisor.subprocess, "Popen", must_not_start)
    metadata, findings, bundle = CodexSupervisor(output_base_dir=tmp_path / "runs").run_review(
        "Review the workspace."
    )

    assert metadata.supervisor_status == "FAILED"
    assert metadata.supervisor_failure_reason == supervisor.FAIL_CONFIG
    assert metadata.pid is None
    assert findings is None
    assert (bundle / "events.jsonl").read_text() == ""
    assert str(role) in (bundle / "stderr.log").read_text()
    assert json.loads((bundle / "metadata.json").read_text())["supervisor_failure_reason"] == supervisor.FAIL_CONFIG


def test_cli_rejection_of_native_multi_agent_is_visible_without_retrying_solo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture = tmp_path / "invocations.jsonl"
    monkeypatch.setenv("CRO_TEST_CAPTURE", str(capture))
    _fake_codex(
        tmp_path,
        "import json, os, pathlib, sys\n"
        "with pathlib.Path(os.environ['CRO_TEST_CAPTURE']).open('a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n"
        "print('multi_agent unavailable in this CLI', file=sys.stderr)\n"
        "raise SystemExit(2)\n",
        monkeypatch,
    )
    metadata, _, bundle = CodexSupervisor(
        output_base_dir=tmp_path / "runs", timer_config=TimerConfig(interrupt_deadline=0.2)
    ).run_review("Review this with an independent child when needed.", cwd=tmp_path)

    invocation_lines = capture.read_text().splitlines()
    assert len(invocation_lines) == 1
    args = json.loads(invocation_lines[0])
    assert args[args.index("--enable") + 1] == "multi_agent"
    assert metadata.supervisor_status == "FAILED"
    assert metadata.exit_code == 2
    assert "multi_agent unavailable" in (bundle / "stderr.log").read_text()


def test_external_target_binds_canonical_read_only_review_leaves_and_shared_guideline() -> None:
    command = supervisor.build_codex_command("Review a separate target workspace.")
    overrides = {}
    for i, argument in enumerate(command):
        if argument == "-c":
            key, value = command[i + 1].split("=", 1)
            overrides[key] = tomllib.loads("value=" + value)["value"]

    for agent_id in (
        "testing-reviewer", "reviewer", "review-scope-arbiter", "oac-verifier",
        "security-reviewer", "performance-reviewer", "visual-qa-reviewer",
        "reference-fidelity-reviewer", "requirement-outcome-reviewer",
    ):
        path = Path(overrides[f"agents.{agent_id}.config_file"])
        assert path == (ROOT / ".codex" / "agents" / f"{agent_id}.toml").resolve()
        canonical = tomllib.loads(path.read_text(encoding="utf-8"))
        assert canonical["sandbox_mode"] == "read-only"
        assert canonical["model"]
        assert canonical["model_reasoning_effort"]
        assert overrides[f"agents.{agent_id}.description"] == canonical["description"]

    assert "agents.codex-review-orchestrator.config_file" not in overrides
    guideline = (ROOT / ".codex" / "skills" / "review-guidelines" / "references" / "effective-test-review.md").resolve()
    assert str(guideline) in overrides["developer_instructions"]
    perspectives = guideline.with_name("review-perspectives.md")
    assert perspectives.is_file()
    assert str(perspectives) in overrides["developer_instructions"]


def test_unavailable_oac_role_fails_configuration_without_launching_cro(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_loader = supervisor.load_read_only_role

    def unavailable_oac(role_path: Path):
        if role_path.name == "oac-verifier.toml":
            raise supervisor.ReviewConfigurationError("OAC Verifier unavailable")
        return original_loader(role_path)

    monkeypatch.setattr(supervisor, "load_read_only_role", unavailable_oac)

    def must_not_start(*args, **kwargs):
        pytest.fail("incomplete canonical review configuration must not launch CRO")

    monkeypatch.setattr(supervisor.subprocess, "Popen", must_not_start)
    metadata, findings, bundle = CodexSupervisor(output_base_dir=tmp_path / "runs").run_review(
        "Review the accepted runtime OAC.", cwd=tmp_path
    )
    assert metadata.supervisor_failure_reason == supervisor.FAIL_CONFIG
    assert metadata.pid is None
    assert findings is None
    assert "OAC Verifier unavailable" in (bundle / "stderr.log").read_text()


def test_removed_role_files_are_not_adapter_startup_dependencies(tmp_path, monkeypatch):
    removed = {"implementation-expansion-risk-reviewer", "requirement-constraint-cost-reviewer",
        "project-reviewer", "code-quality-reviewer", "implementation-shortcut-bypass-reviewer",
        "code-reviewer", "requirement-conformance-reviewer", "core-goal-outcome-reviewer"}
    original = supervisor.load_read_only_role
    loaded = []
    def retained_only(path):
        assert path.stem not in removed
        loaded.append(path.stem)
        return original(path)
    monkeypatch.setattr(supervisor, "load_read_only_role", retained_only)
    _fake_codex(tmp_path, "import json\nprint(json.dumps({'type':'turn.started'}))\nprint(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Inspected consolidated bindings.'}}))\nprint(json.dumps({'type':'turn.completed'}))\n", monkeypatch)
    metadata, _, _ = CodexSupervisor(output_base_dir=tmp_path / "runs").run_review(
        "Review requirement completion.", cwd=tmp_path)
    assert metadata.supervisor_status == "COMPLETED"
    assert loaded.count("reviewer") == 1
    assert loaded.count("requirement-outcome-reviewer") == 1
    assert loaded.count("oac-verifier") == 1
    config = tomllib.loads((ROOT / ".codex/config.toml").read_text())
    assert removed.isdisjoint(config["agents"])
    for entry in config["agents"].values():
        if isinstance(entry, dict) and "config_file" in entry:
            tomllib.loads((ROOT / ".codex" / entry["config_file"]).read_text())
