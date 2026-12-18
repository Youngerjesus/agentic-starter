"""Executable external-CRO configuration and process boundary checks."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import pytest


SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

import supervisor
from supervisor import ClaudeSupervisor, TimerConfig


ROOT = Path(__file__).resolve().parents[4]
CRO_PATH = ROOT / ".claude" / "agents" / "claude-review-orchestrator.md"
LEAVES = (
    "testing-reviewer", "reviewer", "review-scope-arbiter", "oac-verifier",
    "security-reviewer", "performance-reviewer", "visual-qa-reviewer",
    "reference-fidelity-reviewer",
    "requirement-outcome-reviewer",
)


def _value(args: list[str], flag: str) -> str:
    return args[args.index(flag) + 1]



def _fake_claude(tmp_path: Path, body: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    executable = tmp_path / "claude"
    executable.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ.get("PATH", ""))
    return executable


def test_command_reaches_contained_process_with_canonical_cro_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture = tmp_path / "invocation.json"
    monkeypatch.setenv("CRO_TEST_CAPTURE", str(capture))
    monkeypatch.delenv("CLAUDE_BIN", raising=False)
    _fake_claude(
        tmp_path,
        "import json, os, pathlib, sys\n"
        "pathlib.Path(os.environ['CRO_TEST_CAPTURE']).write_text(json.dumps(sys.argv[1:]))\n"
        "print(json.dumps({'type':'system','subtype':'init','session_id':'s1'}))\n"
        "print(json.dumps({'type':'assistant','parent_tool_use_id':None,'message':{'role':'assistant','content':[{'type':'text','text':'Inspected.'}]}}))\n"
        "print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':'Inspected.'}))\n",
        monkeypatch,
    )
    agenda = '검토 질문: preserve "quotes", \\slashes, and newlines.\nSecond question.'
    metadata, findings, bundle = ClaudeSupervisor(output_base_dir=tmp_path / "runs").run_review(
        agenda,
        cwd=tmp_path,
    )
    args = json.loads(capture.read_text(encoding="utf-8"))
    canonical = supervisor.load_read_only_role(CRO_PATH)

    assert args[0] == "-p"
    assert _value(args, "--append-system-prompt").startswith(canonical["prompt"])
    assert _value(args, "--effort") == canonical["effort"] == "high"
    assert _value(args, "--model") == canonical["external_model"]
    assert {"Edit", "Write", "NotebookEdit"} <= set(_value(args, "--disallowedTools").split(","))
    assert _value(args, "--output-format") == "stream-json"
    assert args[-1].count(agenda) == 1
    assert metadata.supervisor_status == "COMPLETED"
    assert metadata.pid is not None and metadata.pgid == metadata.pid
    assert findings is None
    assert (bundle / "review_report.md").read_text() == "Inspected."


@pytest.mark.parametrize(
    "role_contents",
    [
        None,
        "no frontmatter\n",
        *[
            f"---\nmodel: opus\neffort: high\n{field}disallowedTools: Edit, Write\n---\nReview.\n"
            for field in ("", "external_model: '  '\n", "external_model: 42\n")
        ],
        "---\nmodel: opus\neffort: high\ndisallowedTools: Edit, Write\nunterminated: [\n",
        "---\nmodel: opus\neffort: high\ndisallowedTools: Edit, Write, NotebookEdit\n---\n",
        "---\nmodel: opus\neffort: high\ndisallowedTools: Edit, Write, NotebookEdit\n---\n   \n",
        "---\n- not\n- a mapping\n---\nReview.\n",
        "---\nmodel: opus\neffort: high\n---\nReview.\n",
        "---\nmodel: opus\neffort: high\ndisallowedTools: Write\n---\nReview.\n",
        "---\nmodel: opus\neffort: high\ntools: Read, Edit\n---\nReview.\n",
        "---\neffort: high\ndisallowedTools: Edit, Write\n---\nReview.\n",
        "---\nmodel: opus\neffort: 42\ndisallowedTools: Edit, Write\n---\nReview.\n",
        "---\nmodel: opus\neffort: ultra\ndisallowedTools: Edit, Write\n---\nReview.\n",
    ],
)
def test_missing_or_malformed_canonical_role_fails_without_starting_legacy_review(
    role_contents: str | None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    role = tmp_path / "claude-review-orchestrator.md"
    if role_contents is not None:
        role.write_text(role_contents, encoding="utf-8")
    monkeypatch.setattr(supervisor, "CRO_ROLE_PATH", role, raising=False)

    def must_not_start(*args, **kwargs):
        pytest.fail("invalid canonical CRO role must not launch a legacy solo review")

    monkeypatch.setattr(supervisor.subprocess, "Popen", must_not_start)
    metadata, findings, bundle = ClaudeSupervisor(output_base_dir=tmp_path / "runs").run_review(
        "Review the workspace."
    )

    assert metadata.supervisor_status == "FAILED"
    assert metadata.supervisor_failure_reason == supervisor.FAIL_CONFIG
    assert metadata.pid is None
    assert findings is None
    assert (bundle / "events.jsonl").read_text() == ""
    assert str(role) in (bundle / "stderr.log").read_text()
    assert json.loads((bundle / "metadata.json").read_text())["supervisor_failure_reason"] == supervisor.FAIL_CONFIG


def test_cli_rejection_of_subagent_configuration_is_visible_without_retrying_solo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    capture = tmp_path / "invocations.jsonl"
    monkeypatch.setenv("CRO_TEST_CAPTURE", str(capture))
    monkeypatch.delenv("CLAUDE_BIN", raising=False)
    _fake_claude(
        tmp_path,
        "import json, os, pathlib, sys\n"
        "with pathlib.Path(os.environ['CRO_TEST_CAPTURE']).open('a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n"
        "print('error: --agents subagent definitions unavailable in this CLI', file=sys.stderr)\n"
        "raise SystemExit(2)\n",
        monkeypatch,
    )
    metadata, _, bundle = ClaudeSupervisor(
        output_base_dir=tmp_path / "runs", timer_config=TimerConfig(interrupt_deadline=0.2)
    ).run_review("Review this with an independent child when needed.", cwd=tmp_path)

    invocation_lines = capture.read_text().splitlines()
    assert len(invocation_lines) == 1
    args = json.loads(invocation_lines[0])
    assert set(json.loads(_value(args, "--agents"))) == set(LEAVES)
    assert metadata.supervisor_status == "FAILED"
    assert metadata.exit_code == 2
    assert "subagent definitions unavailable" in (bundle / "stderr.log").read_text()


def test_external_target_binds_canonical_read_only_review_leaves_and_shared_guideline() -> None:
    command = supervisor.build_claude_command("Review a separate target workspace.")
    agents = json.loads(_value(command, "--agents"))

    assert set(agents) == set(LEAVES)
    for agent_id in LEAVES:
        canonical = supervisor.load_read_only_role(ROOT / ".claude" / "agents" / f"{agent_id}.md")
        definition = agents[agent_id]
        assert definition["description"] == canonical["description"]
        assert definition["prompt"] == canonical["prompt"] and definition["prompt"]
        assert definition["model"] == _value(command, "--model")
        assert definition["effort"] == _value(command, "--effort")
        # Read-only and unable to delegate further.
        assert {"Edit", "Write", "NotebookEdit", "Agent"} <= set(definition["disallowedTools"])

    assert "claude-review-orchestrator" not in agents
    assert _value(command, "--add-dir") == str(ROOT.resolve())
    instructions = _value(command, "--append-system-prompt")
    guideline = (ROOT / ".claude" / "skills" / "review-guidelines" / "references" / "effective-test-review.md").resolve()
    assert str(guideline) in instructions
    perspectives = guideline.with_name("review-perspectives.md")
    assert perspectives.is_file()
    assert str(perspectives) in instructions


def test_canonical_review_roles_are_read_only_opus_with_bodies() -> None:
    for agent_id in ("claude-review-orchestrator",) + LEAVES:
        role = supervisor.load_read_only_role(ROOT / ".claude" / "agents" / f"{agent_id}.md")
        assert role["name"] == agent_id
        assert role["model"] == "opus"
        assert role["effort"] == "high"
        assert role["prompt"].strip()


def test_unavailable_oac_role_fails_configuration_without_launching_cro(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original_loader = supervisor.load_read_only_role

    def unavailable_oac(role_path: Path):
        if role_path.name == "oac-verifier.md":
            raise supervisor.ReviewConfigurationError("OAC Verifier unavailable")
        return original_loader(role_path)

    monkeypatch.setattr(supervisor, "load_read_only_role", unavailable_oac)

    def must_not_start(*args, **kwargs):
        pytest.fail("incomplete canonical review configuration must not launch CRO")

    monkeypatch.setattr(supervisor.subprocess, "Popen", must_not_start)
    metadata, findings, bundle = ClaudeSupervisor(output_base_dir=tmp_path / "runs").run_review(
        "Review the accepted runtime OAC.", cwd=tmp_path
    )
    assert metadata.supervisor_failure_reason == supervisor.FAIL_CONFIG
    assert metadata.pid is None
    assert findings is None
    assert "OAC Verifier unavailable" in (bundle / "stderr.log").read_text()


@pytest.mark.parametrize("agent_id", ["reviewer", "requirement-outcome-reviewer"])
def test_review_role_is_a_read_only_canonical_leaf_dispatchable_by_cro(agent_id: str) -> None:
    role = supervisor.load_read_only_role(ROOT / ".claude" / "agents" / f"{agent_id}.md")
    assert role["name"] == agent_id
    assert {"Edit", "Write", "NotebookEdit"} <= set(role["disallowedTools"])

    leaf = supervisor.build_review_agents()[agent_id]
    assert {"Edit", "Write", "NotebookEdit", "Agent", "Task"} <= set(leaf["disallowedTools"])
    assert leaf["prompt"] == role["prompt"]


def test_deleted_optional_roles_are_not_adapter_startup_dependencies(monkeypatch):
    original = supervisor.load_read_only_role
    loaded = []
    def retained_only(path):
        loaded.append(path.stem)
        if path.stem not in {"claude-review-orchestrator", *LEAVES}:
            raise supervisor.ReviewConfigurationError("obsolete dependency")
        return original(path)
    monkeypatch.setattr(supervisor, "load_read_only_role", retained_only)
    agents = json.loads(_value(supervisor.build_claude_command("Review current candidate."), "--agents"))
    assert set(agents) == set(LEAVES)
    assert set(loaded) == {"claude-review-orchestrator", *LEAVES}
