"""Behavior tests for the free-form Codex review adapter."""

from __future__ import annotations

import json
import io
from pathlib import Path
import sys
from types import SimpleNamespace
import pytest


SKILL_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

import runner
from runner import build_parser, resolve_review_request
import supervisor
from supervisor import CodexSupervisor, build_codex_command, build_review_prompt


def test_direct_supervisor_call_requires_an_explicit_agenda(tmp_path: Path) -> None:
    script = "import json; print(json.dumps({'type': 'turn.completed'}))"

    with pytest.raises(TypeError):
        CodexSupervisor(output_base_dir=tmp_path).run_review(
            diff_content="",
            custom_command=[sys.executable, "-c", script],
        )


def test_direct_supervisor_call_rejects_an_empty_agenda(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="review_request"):
        CodexSupervisor(output_base_dir=tmp_path).run_review(
            review_request="  \n",
            custom_command=[sys.executable, "-c", "raise SystemExit('must not run')"],
        )


def test_cli_accepts_natural_language_as_primary_input_without_diff() -> None:
    agenda = "Review the design and answer my concurrency question before suggesting changes."

    args = build_parser().parse_args([agenda])

    assert args.review_request == agenda
    assert args.diff_file is None
    assert args.schema is None
    assert args.task_name == "codex-review"


def test_prompt_preserves_author_agenda_and_allows_workspace_inspection_without_diff() -> None:
    agenda = "Check whether 범위 축소 and expansion are both controlled.\nKeep my wording exactly."

    prompt = build_review_prompt(
        review_request=agenda,
        sanitized_diff=None,
        diff_attachment_state="absent",
    )

    assert agenda in prompt
    assert prompt.count(agenda) == 1
    assert "inspect the workspace" in prompt.lower()
    assert "no diff attachment" in prompt.lower()
    assert "Author review agenda" in prompt


def test_headless_command_uses_canonical_cro_as_root_and_schema_stays_opt_in() -> None:
    import tomllib

    prompt = "Review this workspace."
    bundled_schema = Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json"
    role_path = Path(__file__).resolve().parents[4] / ".codex" / "agents" / "codex-review-orchestrator.toml"
    role = tomllib.loads(role_path.read_text(encoding="utf-8"))

    unstructured = build_codex_command(prompt, schema_path=None)
    structured = build_codex_command(prompt, schema_path=bundled_schema)
    overrides = [unstructured[i + 1] for i, token in enumerate(unstructured) if token == "-c"]
    config = {}
    for override in overrides:
        key, value = override.split("=", 1)
        try:
            config[key] = tomllib.loads("value=" + value)["value"]
        except tomllib.TOMLDecodeError:
            config[key] = value

    assert unstructured[:3] == ["codex", "exec", "--json"]
    assert unstructured[unstructured.index("--model") + 1] == role["model"]
    assert config["model_reasoning_effort"] == role["model_reasoning_effort"]
    assert config["developer_instructions"].startswith(role["developer_instructions"])
    assert config["features.apps"] is False
    assert config["features.plugins"] is False
    assert unstructured[unstructured.index("--sandbox") + 1] == "read-only"
    assert unstructured[unstructured.index("--enable") + 1] == "multi_agent"
    assert "--disable" not in unstructured
    assert unstructured[-1] == prompt
    assert "--output-schema" not in unstructured
    assert structured[:-3] == unstructured[:-1]
    assert structured[-3:] == ["--output-schema", str(bundled_schema.resolve()), prompt]


def test_schema_accepts_only_bundled_findings_compatibility_and_resolved_alias(
    tmp_path: Path,
) -> None:
    bundled = Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json"
    agents_alias = (
        Path(__file__).resolve().parents[4]
        / ".agents"
        / "skills"
        / "codex-review"
        / "schemas"
        / "finding_schema.json"
    )
    unrelated = tmp_path / "other-schema.json"
    unrelated.write_text("{}", encoding="utf-8")

    assert supervisor.resolve_bundled_schema_path(bundled) == bundled.resolve()
    assert supervisor.resolve_bundled_schema_path(agents_alias) == bundled.resolve()
    with pytest.raises(ValueError, match="bundled findings compatibility schema"):
        supervisor.resolve_bundled_schema_path(unrelated)


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("absent", "No diff attachment was supplied"),
        ("explicit_empty", "explicitly supplied, but it was empty"),
        ("fully_filtered", "fully removed by the configured safety or path filters"),
    ],
)
def test_prompt_distinguishes_diff_attachment_provenance(state: str, expected: str) -> None:
    prompt = build_review_prompt(
        "Review the workspace.",
        sanitized_diff="" if state != "absent" else None,
        diff_attachment_state=state,
    )

    assert expected in prompt


def test_supervisor_persists_fully_filtered_attachment_state(tmp_path: Path) -> None:
    diff = "diff --git a/package-lock.json b/package-lock.json\n+generated\n"
    events = [
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Reviewed."}},
        {"type": "turn.completed", "status": "completed"},
    ]
    script = "import json\n" + "\n".join(f"print(json.dumps({event!r}))" for event in events)

    metadata, _, _ = CodexSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Review the workspace.",
        diff_content=diff,
        custom_command=[sys.executable, "-c", script],
    )

    assert metadata.diff_attachment_state == "fully_filtered"


def test_empty_diff_does_not_bypass_a_free_form_review(tmp_path: Path) -> None:
    events = [
        {"type": "turn.started"},
        {
            "type": "item.completed",
            "item": {
                "type": "agent_message",
                "text": "Reviewed the workspace without relying on a diff.",
            },
        },
        {"type": "turn.completed", "status": "completed"},
    ]
    script = "import json\n" + "\n".join(
        f"print(json.dumps({event!r}))" for event in events
    )
    supervisor = CodexSupervisor(output_base_dir=tmp_path)

    metadata, findings, bundle_dir = supervisor.run_review(
        review_request="Review the current workspace and answer the author's question.",
        diff_content="",
        custom_command=[sys.executable, "-c", script],
    )

    assert metadata.supervisor_status == "COMPLETED"
    assert metadata.diff_attachment_state == "explicit_empty"
    assert metadata.pid is not None
    assert findings is None
    assert len((bundle_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()) == 3
    assert (bundle_dir / "review_report.md").read_text(encoding="utf-8") == (
        "Reviewed the workspace without relying on a diff."
    )
    audit = json.loads((bundle_dir / "preflight_audit_log.json").read_text(encoding="utf-8"))
    assert audit["scanned_files"] == []


def test_terminal_completion_without_non_empty_review_response_fails(tmp_path: Path) -> None:
    events = [
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "   "}},
        {"type": "turn.completed", "status": "completed"},
    ]
    script = "import json\n" + "\n".join(
        f"print(json.dumps({event!r}))" for event in events
    )

    metadata, findings, bundle_dir = CodexSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Return an evidence-backed review.",
        custom_command=[sys.executable, "-c", script],
    )

    assert metadata.supervisor_status == "FAILED"
    assert metadata.diff_attachment_state == "absent"
    assert metadata.supervisor_failure_reason == "CODEX_OUTPUT_INVALID"
    assert findings is None
    assert not (bundle_dir / "review_report.md").exists()


def test_stdin_unicode_multiline_agenda_is_preserved_exactly() -> None:
    agenda = "첫 번째 질문\nSecond question: 범위 축소인가?\n"

    resolved = resolve_review_request(None, stdin=io.StringIO(agenda))

    assert resolved == agenda


def test_missing_positional_and_stdin_agenda_is_an_explicit_error() -> None:
    try:
        resolve_review_request(None, stdin=io.StringIO("  \n"))
    except ValueError as exc:
        assert "review agenda is required" in str(exc).lower()
    else:
        raise AssertionError("missing Review Agenda must fail")


def test_main_propagates_author_agenda_to_supervisor(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    agenda = "검토 질문 1\nReview question 2"
    captured: dict[str, object] = {}

    class FakeSupervisor:
        def __init__(self, **kwargs) -> None:
            captured["init"] = kwargs

        def run_review(self, **kwargs):
            captured["run"] = kwargs
            metadata = SimpleNamespace(
                supervisor_status="COMPLETED",
                run_id="run-test",
                exit_code=0,
                to_dict=lambda: {"supervisor_status": "COMPLETED"},
            )
            return metadata, None, tmp_path

    monkeypatch.setattr(runner, "CodexSupervisor", FakeSupervisor)
    monkeypatch.setattr(runner.sys, "argv", ["runner.py", agenda, "--json"])
    monkeypatch.setattr(runner.sys, "stdin", io.StringIO(""))

    assert runner.main() == 0
    assert captured["run"]["review_request"] == agenda
    assert captured["init"]["timer_config"].startup_timeout == 180.0
    assert json.loads(capsys.readouterr().out)["status"] == "COMPLETED"

    for medium_timeout in (60.0, 90.0):
        monkeypatch.setattr(
            runner.sys,
            "argv",
            ["runner.py", agenda, "--json", "--timeout", str(medium_timeout)],
        )
        assert runner.main() == 0
        cfg = captured["init"]["timer_config"]
        assert 30.0 <= cfg.startup_timeout < cfg.absolute_timeout
        capsys.readouterr()


def test_main_returns_cli_error_when_agenda_sources_are_empty(monkeypatch, capsys) -> None:
    monkeypatch.setattr(runner.sys, "argv", ["runner.py"])
    monkeypatch.setattr(runner.sys, "stdin", io.StringIO("\n  "))

    assert runner.main() == 2
    assert "Review Agenda is required" in capsys.readouterr().err


def test_main_rejects_non_bundled_schema_before_starting_supervisor(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    unrelated = tmp_path / "other-schema.json"
    unrelated.write_text("{}", encoding="utf-8")

    class MustNotStart:
        def __init__(self, **kwargs) -> None:
            raise AssertionError("supervisor must not start for an unsupported schema")

    monkeypatch.setattr(runner, "CodexSupervisor", MustNotStart)
    monkeypatch.setattr(
        runner.sys,
        "argv",
        ["runner.py", "Review this.", "--schema", str(unrelated)],
    )

    assert runner.main() == 2
    assert "bundled findings compatibility schema" in capsys.readouterr().err


def test_human_failure_output_exposes_status_and_reason(tmp_path: Path, monkeypatch, capsys) -> None:
    class FailedSupervisor:
        def __init__(self, **kwargs) -> None:
            pass

        def run_review(self, **kwargs):
            metadata = SimpleNamespace(
                supervisor_status="FAILED",
                supervisor_failure_reason="CODEX_TURN_FAILED",
                run_id="run-failed",
                exit_code=1,
                to_dict=lambda: {
                    "supervisor_status": "FAILED",
                    "supervisor_failure_reason": "CODEX_TURN_FAILED",
                },
            )
            return metadata, None, tmp_path

    monkeypatch.setattr(runner, "CodexSupervisor", FailedSupervisor)
    monkeypatch.setattr(runner.sys, "argv", ["runner.py", "Review this."])

    assert runner.main() == 1
    captured = capsys.readouterr()
    assert "FAILED" in captured.err
    assert "CODEX_TURN_FAILED" in captured.err


def test_unstructured_review_does_not_validate_json_like_prose_as_finding_schema(
    tmp_path: Path,
) -> None:
    response = json.dumps(
        {"summary": "Free-form answer", "findings": [{"note": "Not a schema finding"}]}
    )
    events = [
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": response}},
        {"type": "turn.completed", "status": "completed"},
    ]
    script = "import json\n" + "\n".join(
        f"print(json.dumps({event!r}))" for event in events
    )

    metadata, findings, bundle_dir = CodexSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Answer freely.",
        custom_command=[sys.executable, "-c", script],
    )

    assert metadata.supervisor_status == "COMPLETED"
    assert findings is None
    assert (bundle_dir / "review_report.md").read_text(encoding="utf-8") == response


def test_structured_opt_in_rejects_invalid_finding_payload(tmp_path: Path) -> None:
    response = json.dumps(
        {"summary": "Structured answer", "findings": [{"note": "Missing required fields"}]}
    )
    events = [
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"type": "agent_message", "text": response}},
        {"type": "turn.completed", "status": "completed"},
    ]
    script = "import json\n" + "\n".join(
        f"print(json.dumps({event!r}))" for event in events
    )

    metadata, findings, _ = CodexSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Return structured findings.",
        schema_path=Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json",
        custom_command=[sys.executable, "-c", script],
    )

    assert metadata.supervisor_status == "FAILED"
    assert metadata.supervisor_failure_reason == "CODEX_OUTPUT_INVALID"
    assert findings is None
