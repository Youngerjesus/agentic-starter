"""Behavior tests for the free-form Claude review adapter."""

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
from supervisor import ClaudeSupervisor, build_claude_command, build_review_prompt


def stream_events(text: str) -> list[dict]:
    """Minimal `claude -p --output-format stream-json --verbose` transcript."""
    return [
        {"type": "system", "subtype": "init", "session_id": "s1"},
        {
            "type": "assistant",
            "parent_tool_use_id": None,
            "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
        },
        {"type": "result", "subtype": "success", "is_error": False, "result": text, "session_id": "s1"},
    ]


def test_direct_supervisor_call_requires_an_explicit_agenda(tmp_path: Path) -> None:
    script = "import json; print(json.dumps({'type': 'result', 'subtype': 'success'}))"

    with pytest.raises(TypeError):
        ClaudeSupervisor(output_base_dir=tmp_path).run_review(
            diff_content="",
            custom_command=[sys.executable, "-c", script],
        )


def test_direct_supervisor_call_rejects_an_empty_agenda(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="review_request"):
        ClaudeSupervisor(output_base_dir=tmp_path).run_review(
            review_request="  \n",
            custom_command=[sys.executable, "-c", "raise SystemExit('must not run')"],
        )


def test_cli_accepts_natural_language_as_primary_input_without_diff() -> None:
    agenda = "Review the design and answer my concurrency question before suggesting changes."

    args = build_parser().parse_args([agenda])

    assert args.review_request == agenda
    assert args.diff_file is None
    assert args.schema is None
    assert args.task_name == "claude-review"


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


def test_headless_command_uses_canonical_cro_as_root_and_schema_stays_opt_in(monkeypatch) -> None:
    monkeypatch.delenv("CLAUDE_BIN", raising=False)
    prompt = "Review this workspace."
    bundled_schema = Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json"
    role_path = Path(__file__).resolve().parents[4] / ".claude" / "agents" / "claude-review-orchestrator.md"
    role = supervisor.load_read_only_role(role_path)

    unstructured = build_claude_command(prompt, schema_path=None)
    structured = build_claude_command(prompt, schema_path=bundled_schema)

    def value(command: list[str], flag: str) -> str:
        return command[command.index(flag) + 1]

    assert unstructured[:2] == ["claude", "-p"]
    assert value(unstructured, "--model") == role["external_model"]
    assert value(unstructured, "--effort") == role["effort"]
    assert value(unstructured, "--append-system-prompt").startswith(role["prompt"])
    assert set(value(unstructured, "--disallowedTools").split(",")) >= {"Edit", "Write", "NotebookEdit"}
    assert value(unstructured, "--permission-mode") == "dontAsk"
    assert value(unstructured, "--setting-sources") == ""
    assert "--settings" not in unstructured, "claude-review runs without an OS sandbox profile"
    assert value(unstructured, "--allowedTools").startswith("Bash(")
    assert value(unstructured, "--output-format") == "stream-json"
    assert "--verbose" in unstructured
    # The prompt is the final positional argument after a single-valued option.
    assert unstructured[-4:] == ["--output-format", "stream-json", "--verbose", prompt]
    assert "--json-schema" not in unstructured
    assert "--agent" not in unstructured
    schema_index = structured.index("--json-schema")
    assert json.loads(structured[schema_index + 1]) == json.loads(bundled_schema.read_text(encoding="utf-8"))
    assert structured[:schema_index] + structured[schema_index + 2:] == unstructured


def test_claude_bin_environment_overrides_executable(monkeypatch) -> None:
    monkeypatch.setenv("CLAUDE_BIN", "/opt/claude/bin/claude")
    assert build_claude_command("Review.")[0] == "/opt/claude/bin/claude"


def test_schema_accepts_only_bundled_findings_compatibility_and_resolved_alias(
    tmp_path: Path,
) -> None:
    bundled = Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json"
    alias_dir = tmp_path / "alias-skill"
    alias_dir.symlink_to(bundled.parent.parent, target_is_directory=True)
    agents_alias = alias_dir / "schemas" / "finding_schema.json"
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


def test_large_attached_diff_is_passed_by_path_and_stat_not_body(tmp_path: Path) -> None:
    body = "".join(f"+line {i}\n" for i in range(2000))
    diff = f"diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n@@ -0,0 +1,2000 @@\n{body}"
    patch = tmp_path / "sanitized_diff.patch"

    prompt = build_review_prompt(
        "Review the workspace.",
        sanitized_diff=diff,
        diff_attachment_state="attached",
        diff_path=patch,
    )

    assert str(patch) in prompt
    assert "src/a.py | +2000 -0" in prompt
    assert "line 1999" not in prompt
    assert "BEGIN OPTIONAL DIFF" not in prompt
    assert len(prompt) < 2000


def test_small_attached_diff_is_inlined(tmp_path: Path) -> None:
    diff = "diff --git a/a.py b/a.py\n+++ b/a.py\n+x = 1\n"

    prompt = build_review_prompt(
        "Review the workspace.",
        sanitized_diff=diff,
        diff_attachment_state="attached",
        diff_path=tmp_path / "sanitized_diff.patch",
    )

    assert "BEGIN OPTIONAL DIFF" in prompt and "+x = 1" in prompt


def test_supervisor_writes_large_diff_to_run_dir_and_keeps_argv_small(tmp_path: Path) -> None:
    body = "".join(f"+value_{i} = {i}\n" for i in range(20000))
    diff = f"diff --git a/src/big.py b/src/big.py\n--- a/src/big.py\n+++ b/src/big.py\n@@ -0,0 +1,20000 @@\n{body}"
    captured = tmp_path / "argv.txt"
    script = "import sys,json\nopen(%r,'w').write(sys.argv[-1])\n" % str(captured)
    script += "\n".join(f"print(json.dumps({e!r}))" for e in stream_events("Reviewed."))
    sup = ClaudeSupervisor(output_base_dir=tmp_path / "runs")
    prompt_holder = {}

    original = supervisor.build_claude_command
    def fake(prompt_text, schema, cwd=None, extra_read_dirs=None):
        prompt_holder["p"] = prompt_text
        prompt_holder["dirs"] = extra_read_dirs
        return [sys.executable, "-c", script, prompt_text]
    supervisor.build_claude_command = fake
    try:
        metadata, _, bundle = sup.run_review(review_request="Review.", diff_content=diff)
    finally:
        supervisor.build_claude_command = original

    assert metadata.diff_attachment_state == "attached"
    assert len(prompt_holder["p"]) < 5000
    assert "value_19999" not in prompt_holder["p"]
    assert "value_19999" in (bundle / "sanitized_diff.patch").read_text()
    assert str(bundle / "sanitized_diff.patch") in prompt_holder["p"]
    assert prompt_holder["dirs"] == [(bundle / "sanitized_diff.patch").resolve().parent]


def test_supervisor_persists_fully_filtered_attachment_state(tmp_path: Path) -> None:
    diff = "diff --git a/package-lock.json b/package-lock.json\n+generated\n"
    events = stream_events("Reviewed.")
    script = "import json\n" + "\n".join(f"print(json.dumps({event!r}))" for event in events)

    metadata, _, _ = ClaudeSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Review the workspace.",
        diff_content=diff,
        custom_command=[sys.executable, "-c", script],
    )

    assert metadata.diff_attachment_state == "fully_filtered"


def test_empty_diff_does_not_bypass_a_free_form_review(tmp_path: Path) -> None:
    events = stream_events("Reviewed the workspace without relying on a diff.")
    script = "import json\n" + "\n".join(
        f"print(json.dumps({event!r}))" for event in events
    )
    supervisor = ClaudeSupervisor(output_base_dir=tmp_path)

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
    events = stream_events("   ")
    script = "import json\n" + "\n".join(
        f"print(json.dumps({event!r}))" for event in events
    )

    metadata, findings, bundle_dir = ClaudeSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Return an evidence-backed review.",
        custom_command=[sys.executable, "-c", script],
    )

    assert metadata.supervisor_status == "FAILED"
    assert metadata.diff_attachment_state == "absent"
    assert metadata.supervisor_failure_reason == "CLAUDE_OUTPUT_INVALID"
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


@pytest.mark.parametrize(("options", "absolute", "activity", "progress"), [
    ([], supervisor.TimerConfig.absolute_timeout, 150.0, 180.0),
    (["--timeout", "90"], 90.0, 60.0, 120.0),
    (["--timeout", "900"], 900.0, 450.0, 540.0),
])
def test_main_propagates_author_agenda_and_timeouts_to_supervisor(
    tmp_path: Path, monkeypatch, capsys, options, absolute, activity, progress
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

    monkeypatch.setattr(runner, "ClaudeSupervisor", FakeSupervisor)
    monkeypatch.setattr(runner.sys, "argv", ["runner.py", agenda, "--json", *options])
    monkeypatch.setattr(runner.sys, "stdin", io.StringIO(""))

    assert runner.main() == 0
    assert captured["run"]["review_request"] == agenda
    timers = captured["init"]["timer_config"]
    assert (timers.absolute_timeout, timers.activity_timeout, timers.progress_timeout) == (
        absolute, activity, progress,
    )
    assert json.loads(capsys.readouterr().out)["status"] == "COMPLETED"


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

    monkeypatch.setattr(runner, "ClaudeSupervisor", MustNotStart)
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
                supervisor_failure_reason="CLAUDE_TURN_FAILED",
                run_id="run-failed",
                exit_code=1,
                to_dict=lambda: {
                    "supervisor_status": "FAILED",
                    "supervisor_failure_reason": "CLAUDE_TURN_FAILED",
                },
            )
            return metadata, None, tmp_path

    monkeypatch.setattr(runner, "ClaudeSupervisor", FailedSupervisor)
    monkeypatch.setattr(runner.sys, "argv", ["runner.py", "Review this."])

    assert runner.main() == 1
    captured = capsys.readouterr()
    assert "FAILED" in captured.err
    assert "CLAUDE_TURN_FAILED" in captured.err


def test_unstructured_review_does_not_validate_json_like_prose_as_finding_schema(
    tmp_path: Path,
) -> None:
    response = json.dumps(
        {"summary": "Free-form answer", "findings": [{"note": "Not a schema finding"}]}
    )
    events = stream_events(response)
    script = "import json\n" + "\n".join(
        f"print(json.dumps({event!r}))" for event in events
    )

    metadata, findings, bundle_dir = ClaudeSupervisor(output_base_dir=tmp_path).run_review(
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
    events = stream_events(response)
    script = "import json\n" + "\n".join(
        f"print(json.dumps({event!r}))" for event in events
    )

    metadata, findings, _ = ClaudeSupervisor(output_base_dir=tmp_path).run_review(
        review_request="Return structured findings.",
        schema_path=Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json",
        custom_command=[sys.executable, "-c", script],
    )

    assert metadata.supervisor_status == "FAILED"
    assert metadata.supervisor_failure_reason == "CLAUDE_OUTPUT_INVALID"
    assert findings is None
