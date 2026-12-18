"""gpt-api review backend: tool loop, failures, cost guard, schema mode, dry run and the engine switch.

Every test injects a fake transport; nothing reaches the network.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

import gpt_api_backend  # noqa: E402
from gpt_api_backend import GptApiReviewer, env_files, load_api_key  # noqa: E402
import runner  # noqa: E402
from supervisor import BUNDLED_FINDING_SCHEMA  # noqa: E402

KEY = "sk-test-fake-key-0123456789abcdef"
AGENDA = "Review the handler for correctness."


REASONING = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "gAAAA-encrypted-reasoning"}


def message(text: str) -> dict[str, Any]:
    return {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": text, "annotations": []}]}


def completion(content: Any = None, tool_calls: Any = None, status: str = "completed", usage: Any = None,
               incomplete: Any = None) -> bytes:
    """A Responses API body: a reasoning item, then the message and/or function_call items."""
    output: list[dict[str, Any]] = [REASONING]
    if content is not None:
        output.append(message(content))
    output.extend(tool_calls or [])
    body = {"id": "resp_1", "object": "response", "model": "gpt-6.2-sol", "status": status, "error": None,
            "incomplete_details": incomplete, "output": output,
            "usage": usage or {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 400},
                               "output_tokens": 200, "total_tokens": 1200}}
    return json.dumps(body).encode()


def tool_call(call_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
    return {"type": "function_call", "id": f"fc_{call_id}", "call_id": call_id, "name": name,
            "arguments": json.dumps(args), "status": "completed"}


def outputs(request: dict[str, Any]) -> list[str]:
    return [item["output"] for item in request["input"] if item.get("type") == "function_call_output"]


class FakeTransport:
    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.urls: list[str] = []

    def __call__(self, url: str, body: bytes, headers: dict[str, str], timeout_s: float):
        self.urls.append(url)
        self.requests.append(json.loads(body))
        self.headers.append(headers)
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "app.py").write_text("def handler():\n    return 1\n", encoding="utf-8")
    (root / ".env").write_text(f"OPENAI_API_KEY={KEY}\n", encoding="utf-8")
    return root


def reviewer(tmp_path: Path, transport: Any = None, **kwargs: Any) -> GptApiReviewer:
    kwargs.setdefault("environ", {"OPENAI_API_KEY": KEY})
    return GptApiReviewer(output_base_dir=tmp_path / "out", transport=transport, sleep=lambda s: None, **kwargs)


def bundle_text(bundle: Path) -> str:
    return "".join(p.read_text(encoding="utf-8") for p in sorted(bundle.iterdir()) if p.is_file())


def test_tool_loop_happy_path_records_turns_tools_usage_and_hides_the_key(tmp_path: Path, workspace: Path) -> None:
    first_usage = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 400, "cache_write_tokens": 300},
                   "output_tokens": 200}
    transport = FakeTransport(
        (200, completion(tool_calls=[tool_call("c1", "read_file", {"path": "src/app.py"}),
                                     tool_call("c2", "read_file", {"path": ".env"})], usage=first_usage)),
        (200, completion(f"Review: handler returns 1. Echoed {KEY}.\nPerspectives not run independently: reviewer.")),
    )
    meta, findings, bundle = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)

    assert (meta.supervisor_status, meta.exit_code, findings) == ("COMPLETED", 0, None)
    assert meta.engine == "gpt-api" and meta.turns == 2 and meta.tool_calls == 2
    assert meta.usage_total == {"prompt_tokens": 2000, "cached_tokens": 800, "completion_tokens": 400,
                                "total_tokens": 2400}
    first_cost = (300 * 2.0 + 400 * 0.1 + 300 * 2.5 + 200 * 10.0) / 1e6
    second_cost = (600 * 2.0 + 400 * 0.1 + 200 * 10.0) / 1e6
    assert meta.estimated_cost_usd == pytest.approx(first_cost + second_cost)
    assert meta.usage_per_turn[0]["cache_write_tokens"] == 300
    first, second = transport.requests
    assert transport.urls == ["https://api.openai.com/v1/responses"] * 2
    assert (first["tool_choice"], second["tool_choice"]) == ("required", "auto")
    assert first["reasoning"] == {"effort": "high"}
    assert first["store"] is False and first["include"] == ["reasoning.encrypted_content"]
    assert first["max_output_tokens"] == gpt_api_backend.MAX_TOOL_TURN_OUTPUT_TOKENS and "messages" not in first
    assert second["max_output_tokens"] == gpt_api_backend.MAX_TOOL_TURN_OUTPUT_TOKENS
    assert {tool["name"] for tool in first["tools"]} >= {"read_file", "git_diff"}
    assert all(tool["type"] == "function" and "function" not in tool for tool in first["tools"])
    guidance, user = first["input"]
    assert guidance["role"] == "developer" and "instructions" not in first
    assert "Child agents are NOT available" in guidance["content"]
    assert "In this backend YOU are the reviewer" in guidance["content"]
    assert "must inspect the repository yourself with these tools before reporting" in guidance["content"]
    assert "not a reason to skip inspection" in guidance["content"]
    assert meta.successful_tool_calls == 1 and meta.inspection_warning is None
    assert user["role"] == "user" and AGENDA in user["content"]
    # Turn 2 keeps the prefix, echoes the previous output, then adds one result per call.
    assert second["input"][:2] == first["input"]
    assert second["input"][2] == REASONING and second["input"][3]["call_id"] == "c1"
    assert [item.get("type") for item in second["input"][2:]] == [
        "reasoning", "function_call", "function_call", "function_call_output", "function_call_output"]
    assert [item["call_id"] for item in second["input"][5:]] == ["c1", "c2"]
    results = outputs(second)
    assert "2\t    return 1" in results[0]
    assert results[1].startswith("refused") and KEY not in results[1]
    assert transport.headers[0]["Authorization"] == f"Bearer {KEY}"

    events = [json.loads(line) for line in (bundle / "events.jsonl").read_text().splitlines()]
    assert [e["type"] for e in events] == ["gpt_api.turn", "gpt_api.tool_call", "gpt_api.tool_call",
                                           "gpt_api.turn", "turn.completed"]
    assert [e["result"] for e in events if e["type"] == "gpt_api.tool_call"] == ["ok", "refused"]
    for name in ("metadata.json", "events.jsonl", "stderr.log", "sanitized_diff.patch",
                 "preflight_audit_log.json", "review_report.md"):
        assert (bundle / name).is_file(), name
    assert not (bundle / "review_findings.json").exists()
    assert "handler returns 1" in (bundle / "review_report.md").read_text()
    assert KEY not in bundle_text(bundle)
    saved = json.loads((bundle / "metadata.json").read_text())
    assert saved["usage_per_turn"][0]["cost_usd"] > 0 and saved["pricing_source"].startswith("https://")


def test_attached_diff_is_sanitized_like_the_codex_path(tmp_path: Path, workspace: Path) -> None:
    diff = (Path(__file__).parent / "fixtures" / "sample_secret_diff.patch").read_text(encoding="utf-8")
    transport = FakeTransport((200, completion("ok review")))
    meta, _, bundle = reviewer(tmp_path, transport).run_review(AGENDA, diff_content=diff, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED" and meta.diff_attachment_state == "attached"
    patch = (bundle / "sanitized_diff.patch").read_text()
    user = transport.requests[0]["input"][1]["content"]
    assert patch and patch in user and "AKIA" not in user and "package-lock.json" not in user
    audit = json.loads((bundle / "preflight_audit_log.json").read_text())
    assert audit["redacted_token_count"] == 5
    assert audit["excluded_files"] == ["package-lock.json", "data/candles.parquet"]


def test_a_budget_below_one_tool_turn_plus_a_final_turn_fails_before_any_request(tmp_path: Path,
                                                                                  workspace: Path) -> None:
    probe, _, dry_bundle = reviewer(tmp_path, dry_run=True).run_review(AGENDA, cwd=workspace)
    minimum = probe.minimum_budget_usd
    prompt_tokens = gpt_api_backend.estimate_prompt_tokens(json.loads((dry_bundle / "request_body.json").read_text()))
    tool_cap = gpt_api_backend.MAX_TOOL_TURN_OUTPUT_TOKENS
    final_cap = gpt_api_backend.MAX_FINAL_OUTPUT_TOKENS
    tool_cost = (prompt_tokens * 2.5 + tool_cap * 10) / 1e6
    final_cost = ((prompt_tokens + tool_cap) * 2.5 + final_cap * 10) / 1e6
    assert minimum == round(round(tool_cost, 6) + round(final_cost, 6), 6)
    for max_usd in (0.01, minimum - 0.001):
        transport = FakeTransport()
        meta, _, bundle = reviewer(tmp_path, transport, max_usd=max_usd).run_review(AGENDA, cwd=workspace)
        assert (meta.supervisor_status, meta.supervisor_failure_reason) == ("FAILED", "GPT_API_BUDGET_EXCEEDED")
        assert transport.requests == [] and meta.exit_code == 1
        assert f"the minimum budget is ${minimum:.4f}" in (bundle / "stderr.log").read_text()
    meta, _, _ = reviewer(tmp_path, dry_run=True, max_usd=0.01).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_BUDGET_EXCEEDED"  # a dry run reports it too


def test_a_half_dollar_budget_lets_a_small_prompt_inspect_with_tools(tmp_path: Path, workspace: Path) -> None:
    agenda = AGENDA + " " + "Check every caller and test of the handler. " * 60  # a first prompt of ~2.8K tokens
    small = {"input_tokens": 3000, "output_tokens": 600}
    transport = FakeTransport(
        (200, completion(tool_calls=[tool_call("c1", "read_file", {"path": "src/app.py"})], usage=small)),
        (200, completion(tool_calls=[tool_call("c2", "list_dir", {})], usage=small)),
        (200, completion("final answer", usage=small)),
    )
    meta, _, _ = reviewer(tmp_path, transport, max_usd=0.5).run_review(agenda, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED" and meta.successful_tool_calls == 2
    assert meta.minimum_budget_usd < 0.5 and meta.inspection_warning is None
    assert [r["tool_choice"] for r in transport.requests] == ["required", "auto", "auto"]
    assert gpt_api_backend.FORCE_FINAL_NOTE not in json.dumps(transport.requests)


def test_budget_reserve_forces_an_answer_without_tools(tmp_path: Path, workspace: Path) -> None:
    transport = FakeTransport(
        (200, completion(tool_calls=[tool_call("c1", "list_dir", {})],
                         usage={"input_tokens": 50_000, "output_tokens": 1000})),
        (200, completion("final answer")),
    )
    meta, _, _ = reviewer(tmp_path, transport, max_usd=0.5).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED"
    assert transport.requests[1]["tool_choice"] == "none"
    assert transport.requests[1]["max_output_tokens"] == gpt_api_backend.MAX_FINAL_OUTPUT_TOKENS
    assert transport.requests[1]["input"][-1] == {"role": "user", "content": gpt_api_backend.FORCE_FINAL_NOTE}


def test_a_forced_final_turn_truncates_tool_results_to_fit_the_remaining_budget(tmp_path: Path,
                                                                                 workspace: Path) -> None:
    (workspace / "big.md").write_text("".join(f"line {i:04d} " + "y" * 60 + "\n" for i in range(800)),
                                      encoding="utf-8")
    calls = [tool_call(f"c{i}", "read_file", {"path": "big.md"}) for i in range(6)]
    transport = FakeTransport((200, completion(tool_calls=calls, usage={"input_tokens": 3000, "output_tokens": 600})),
                              (200, completion("final answer")))
    meta, _, bundle = reviewer(tmp_path, transport, max_usd=0.5).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED"
    final = transport.requests[1]
    assert final["tool_choice"] == "none" and gpt_api_backend.TRUNCATED_TOOL_RESULT in outputs(final)
    prompt_tokens = gpt_api_backend.estimate_prompt_tokens(final)
    worst = (prompt_tokens * 2.5 + gpt_api_backend.MAX_FINAL_OUTPUT_TOKENS * 10) / 1e6
    assert meta.usage_per_turn[0]["cost_usd"] + worst <= 0.5
    assert '"gpt_api.context_truncated"' in (bundle / "events.jsonl").read_text()


def test_a_tool_turn_cut_short_by_its_output_cap(tmp_path: Path, workspace: Path) -> None:
    cut = {"reason": "max_output_tokens"}
    transport = FakeTransport(
        (200, completion(tool_calls=[tool_call("c1", "list_dir", {})], status="incomplete", incomplete=cut)),
        (200, completion("partial review", status="incomplete", incomplete=cut)),
        (200, completion("final answer")),
    )
    meta, _, _ = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert (meta.supervisor_status, meta.successful_tool_calls) == ("COMPLETED", 1)  # its calls still ran
    third = transport.requests[2]
    assert third["tool_choice"] == "none" and third["max_output_tokens"] == gpt_api_backend.MAX_FINAL_OUTPUT_TOKENS
    assert "partial review" not in json.dumps(third["input"])  # the cut-short text is not echoed

    forced_cut = FakeTransport((200, completion(tool_calls=[tool_call("c1", "list_dir", {})])),
                               (200, completion("partial", status="incomplete", incomplete=cut)),
                               (200, completion("partial", status="incomplete", incomplete=cut)))
    meta, _, _ = reviewer(tmp_path, forced_cut).run_review(AGENDA, cwd=workspace)
    assert forced_cut.requests[2]["tool_choice"] == "none"
    assert meta.supervisor_failure_reason == "GPT_API_OUTPUT_INVALID"  # the final turn has no larger cap left


def test_last_turn_is_forced_to_answer(tmp_path: Path, workspace: Path, monkeypatch) -> None:
    monkeypatch.setattr(gpt_api_backend, "MAX_TURNS", 2)
    loop = (200, completion(tool_calls=[tool_call("c", "list_dir", {})]))
    transport = FakeTransport(loop, (200, completion("done")))
    meta, _, _ = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED"
    assert [r["tool_choice"] for r in transport.requests] == ["required", "none"]


def test_auth_failure_redacts_an_echoed_key(tmp_path: Path, workspace: Path) -> None:
    error = json.dumps({"error": {"message": f"Incorrect API key provided: {KEY}"}}).encode()
    meta, _, bundle = reviewer(tmp_path, FakeTransport((401, error))).run_review(AGENDA, cwd=workspace)
    assert (meta.supervisor_status, meta.supervisor_failure_reason) == ("FAILED", "GPT_API_AUTH")
    assert KEY not in bundle_text(bundle) and "Incorrect API key" in (bundle / "stderr.log").read_text()


def test_http_errors_retry_transients_then_fail(tmp_path: Path, workspace: Path) -> None:
    transport = FakeTransport((503, b"busy"), (503, b"busy"), (503, b"busy"))
    meta, _, _ = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_HTTP_ERROR" and len(transport.requests) == 3
    quota = FakeTransport((429, b'{"error":{"code":"insufficient_quota"}}'))
    meta, _, _ = reviewer(tmp_path, quota).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_HTTP_ERROR" and len(quota.requests) == 1


@pytest.mark.parametrize("response", [
    (200, b"<html>not json</html>"),
    (200, completion("")),
    (200, completion()),  # reasoning only, no message
    (200, completion("partial", status="incomplete", incomplete={"reason": "content_filter"})),
    (200, completion(status="incomplete", incomplete=None)),
    (200, completion("x", status="in_progress")),
    (200, json.dumps({"status": "completed", "output": []}).encode()),
    (200, completion(None, tool_calls=[{"type": "message", "content": [
        {"type": "refusal", "refusal": "I can't help with that."}]}])),
])
def test_malformed_or_empty_output_is_output_invalid(tmp_path: Path, workspace: Path, response: Any) -> None:
    meta, _, bundle = reviewer(tmp_path, FakeTransport(response)).run_review(AGENDA, cwd=workspace)
    assert (meta.supervisor_status, meta.supervisor_failure_reason) == ("FAILED", "GPT_API_OUTPUT_INVALID")
    assert not (bundle / "review_report.md").exists()


def test_timeouts(tmp_path: Path, workspace: Path) -> None:
    meta, _, _ = reviewer(tmp_path, FakeTransport(TimeoutError("read timed out"))).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_TIMEOUT"
    ticks = iter([0.0, 5000.0])
    late = reviewer(tmp_path, FakeTransport(), timeout=10.0, clock=lambda: next(ticks, 5000.0))
    meta, _, _ = late.run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_TIMEOUT"


def test_schema_mode_writes_validated_findings(tmp_path: Path, workspace: Path) -> None:
    findings = {"summary": "One issue. Perspectives not run independently: reviewer.", "findings": [{
        "finding_id": "FND-001", "file_path": "src/app.py", "line_range": [2], "severity": "LOW",
        "category": "ARCHITECTURE", "description": "Returns a constant.", "suggested_fix": "Compute it."}]}
    transport = FakeTransport((200, completion(json.dumps(findings))))
    meta, parsed, bundle = reviewer(tmp_path, transport).run_review(
        AGENDA, schema_path=BUNDLED_FINDING_SCHEMA, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED" and parsed is not None and len(parsed.findings) == 1
    assert json.loads((bundle / "review_findings.json").read_text())["findings"][0]["finding_id"] == "FND-001"
    assert transport.requests[0]["text"] == {"format": {"type": "json_object"}}
    assert gpt_api_backend.SCHEMA_INPUT_NOTE in transport.requests[0]["input"][1]["content"]

    tools = FakeTransport((200, completion(tool_calls=[tool_call("c1", "list_dir", {})])),
                          (200, completion(json.dumps(findings))))
    meta, _, _ = reviewer(tmp_path, tools).run_review(AGENDA, schema_path=BUNDLED_FINDING_SCHEMA, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED"
    assert all("JSON" in request["input"][1]["content"] for request in tools.requests)

    bad = FakeTransport((200, completion(json.dumps({"summary": "x"}))))
    meta, parsed, bundle = reviewer(tmp_path, bad).run_review(AGENDA, schema_path=BUNDLED_FINDING_SCHEMA, cwd=workspace)
    assert (meta.supervisor_failure_reason, parsed) == ("GPT_API_OUTPUT_INVALID", None)
    assert not (bundle / "review_findings.json").exists()


def test_a_schema_failure_after_the_final_response_reports_failed_everywhere(tmp_path: Path, workspace: Path,
                                                                             capsys) -> None:
    transport = FakeTransport((200, completion(json.dumps({"summary": "x"}))))
    meta, parsed, bundle = reviewer(tmp_path, transport).run_review(
        AGENDA, schema_path=BUNDLED_FINDING_SCHEMA, cwd=workspace)
    assert json.loads((bundle / "events.jsonl").read_text().splitlines()[-1])["type"] == "turn.completed"
    assert (meta.supervisor_status, meta.supervisor_failure_reason, meta.exit_code, parsed) == (
        "FAILED", "GPT_API_OUTPUT_INVALID", 1, None)
    assert runner.emit_result(SimpleNamespace(json=True, engine="gpt-api"), meta, parsed, bundle) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "FAILED"
    assert json.loads((bundle / "metadata.json").read_text()) == payload["metadata"] == meta.to_dict()


@pytest.mark.parametrize("blocked", ["review_report.md", "request_body.json"], ids=["in-bundle", "after-bundle"])
def test_a_bundle_write_failure_after_the_final_response_reports_failed_everywhere(
        tmp_path: Path, workspace: Path, monkeypatch, capsys, blocked: str) -> None:
    monkeypatch.setattr(gpt_api_backend.CodexSupervisor, "generate_run_id", lambda self: "run_fixed")
    (tmp_path / "out" / "run_fixed" / blocked).mkdir(parents=True)  # writing this file fails with an OSError
    transport = FakeTransport(
        (200, completion(tool_calls=[tool_call("c1", "read_file", {"path": "src/app.py"})])),
        (200, completion(f"Review: handler returns 1. Echoed {KEY}.")),
    )
    dry_run = blocked == "request_body.json"
    meta, parsed, bundle = reviewer(tmp_path, transport, dry_run=dry_run).run_review(AGENDA, cwd=workspace)
    assert (meta.supervisor_status, meta.supervisor_failure_reason, meta.exit_code, parsed) == (
        "FAILED", "GPT_API_BUNDLE_WRITE", 1, None)
    assert runner.emit_result(SimpleNamespace(json=True, engine="gpt-api"), meta, parsed, bundle) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "FAILED"
    assert json.loads((bundle / "metadata.json").read_text()) == payload["metadata"] == meta.to_dict()
    assert blocked in (bundle / "stderr.log").read_text() and KEY not in bundle_text(bundle)


def test_a_failed_metadata_rewrite_removes_the_stale_success_metadata(
        tmp_path: Path, workspace: Path, monkeypatch) -> None:
    monkeypatch.setattr(gpt_api_backend.CodexSupervisor, "generate_run_id", lambda self: "run_fixed")
    (tmp_path / "out" / "run_fixed" / "request_body.json").mkdir(parents=True)  # the post-bundle step fails

    def full_disk(*args: Any, **kwargs: Any) -> None:
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(gpt_api_backend, "write_metadata_atomic", full_disk)  # only the FAILED rewrite

    with pytest.raises(OSError):
        reviewer(tmp_path, FakeTransport(), dry_run=True).run_review(AGENDA, cwd=workspace)
    assert not (tmp_path / "out" / "run_fixed" / "metadata.json").exists()


def test_the_key_scrub_runs_when_the_first_metadata_write_fails(
        tmp_path: Path, workspace: Path, monkeypatch) -> None:
    monkeypatch.setattr(gpt_api_backend.CodexSupervisor, "generate_run_id", lambda self: "run_fixed")

    def full_disk(*args: Any, **kwargs: Any) -> None:
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(sys.modules[gpt_api_backend.CodexSupervisor.__module__], "write_metadata_atomic", full_disk)
    monkeypatch.setattr(GptApiReviewer, "scrub", lambda self, text: text)  # only the bundle scrub can catch the key
    transport = FakeTransport((200, completion(tool_calls=[tool_call("c1", "read_file", {"path": "src/app.py"})])),
                              (200, completion(f"Review: handler returns 1. Echoed {KEY}.")))

    with pytest.raises(OSError):
        reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    bundle = tmp_path / "out" / "run_fixed"
    assert not (bundle / "metadata.json").exists() and KEY not in bundle_text(bundle)


def test_missing_key_and_unpriced_model_are_config_failures(tmp_path: Path, workspace: Path) -> None:
    no_key = reviewer(tmp_path, FakeTransport(), environ={}, key_repo_root=tmp_path / "nowhere")
    meta, _, _ = no_key.run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_CONFIG"
    meta, _, _ = reviewer(tmp_path, FakeTransport(), model="gpt-unpriced").run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_CONFIG"


def test_key_resolves_from_the_main_checkout_env_of_a_worktree(tmp_path: Path) -> None:
    main = tmp_path / "main"
    gitdir = main / ".git" / "worktrees" / "wt"
    gitdir.mkdir(parents=True)
    (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    (main / ".env").write_text(f'export OPENAI_API_KEY="{KEY}"\n', encoding="utf-8")
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    assert env_files(worktree) == [worktree / ".env", (main / ".env").resolve()]
    assert load_api_key({}, worktree) == KEY
    assert load_api_key({"OPENAI_API_KEY": "sk-from-env-0123456789abcdef"}, worktree).startswith("sk-from-env")


def test_a_run_without_one_successful_tool_call_completes_with_an_inspection_warning(tmp_path: Path,
                                                                                    workspace: Path) -> None:
    transport = FakeTransport(
        (200, completion(tool_calls=[tool_call("c1", "read_file", {"path": ".env"}),
                                     tool_call("c2", "read_file", {"path": "../outside.txt"})])),
        (200, completion("Review without evidence.")),
    )
    meta, _, bundle = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert (meta.supervisor_status, meta.exit_code) == ("COMPLETED", 0)
    assert (meta.tool_calls, meta.successful_tool_calls) == (2, 0)
    assert meta.inspection_warning == gpt_api_backend.NO_INSPECTION_WARNING
    saved = json.loads((bundle / "metadata.json").read_text())
    assert saved["inspection_warning"] == gpt_api_backend.NO_INSPECTION_WARNING
    report = (bundle / "review_report.md").read_text()
    assert report.startswith(f"> **WARNING (gpt-api): {gpt_api_backend.NO_INSPECTION_WARNING}.**")
    assert report.endswith("Review without evidence.")


def test_dry_run_saves_the_first_request_without_network_or_key(tmp_path: Path, workspace: Path) -> None:
    transport = FakeTransport()
    meta, _, bundle = reviewer(tmp_path, transport, dry_run=True, environ={},
                               key_repo_root=tmp_path / "nowhere").run_review(AGENDA, cwd=workspace)
    assert (meta.supervisor_status, meta.exit_code) == ("DRY_RUN", 0)
    assert transport.requests == []
    body = json.loads((bundle / "request_body.json").read_text())
    assert body["model"] == "gpt-6.2-sol" and body["input"][1]["content"].count(AGENDA) == 1
    assert body["store"] is False and body["reasoning"] == {"effort": "high"} and "messages" not in body
    assert body["tool_choice"] == "required"
    assert 0 < meta.first_request_worst_case_usd < meta.minimum_budget_usd < 2.0
    assert body["max_output_tokens"] == gpt_api_backend.MAX_TOOL_TURN_OUTPUT_TOKENS
    assert meta.limits["max_tool_turn_output_tokens"] == gpt_api_backend.MAX_TOOL_TURN_OUTPUT_TOKENS
    assert meta.limits["max_final_output_tokens"] == gpt_api_backend.MAX_FINAL_OUTPUT_TOKENS


@pytest.mark.parametrize("effort", ["none", "minimal"])
def test_6_2_uses_low_effort_for_legacy_lowest_role_settings(tmp_path: Path, workspace: Path, effort: str) -> None:
    role = tmp_path / "reviewer.toml"
    role.write_text(f'sandbox_mode = "read-only"\nmodel = "gpt-6.2-sol"\n'
                    f'model_reasoning_effort = "{effort}"\ndeveloper_instructions = "Review the handler."\n')
    _, _, bundle = reviewer(tmp_path, dry_run=True, role_path=role).run_review(AGENDA, cwd=workspace)
    body = json.loads((bundle / "request_body.json").read_text())
    assert body["reasoning"] == {"effort": "low"}


def test_a_prompt_over_the_priced_limit_is_never_sent(tmp_path: Path, workspace: Path) -> None:
    agenda = AGENDA + " Context: " + "x" * 600_000  # 300K estimated tokens before any tool result
    transport = FakeTransport()
    meta, _, bundle = reviewer(tmp_path, transport).run_review(agenda, cwd=workspace)
    assert (meta.supervisor_failure_reason, meta.exit_code) == ("GPT_API_BUDGET_EXCEEDED", 1)
    assert transport.requests == [] and "exceeds the priced limit" in (bundle / "stderr.log").read_text()


def test_oldest_tool_results_are_truncated_to_fit_the_prompt_limit(tmp_path: Path, workspace: Path,
                                                                    monkeypatch) -> None:
    (workspace / "big.md").write_text("".join(f"line {i:04d} " + "y" * 40 + "\n" for i in range(400)),
                                      encoding="utf-8")
    calls = [tool_call(f"c{i}", "read_file", {"path": "big.md"}) for i in range(3)]
    transport = FakeTransport((200, completion(tool_calls=calls)), (200, completion("done")))
    real_call = transport.__call__
    estimates: list[int] = []

    def sending(url: str, body: bytes, headers: dict[str, str], timeout_s: float):
        estimates.append(gpt_api_backend.estimate_prompt_tokens(json.loads(body)))
        if len(estimates) == 1:  # room for the first prompt plus about one tool result
            monkeypatch.setattr(gpt_api_backend, "MAX_PROMPT_TOKENS", estimates[0] + 15_000)
        return real_call(url, body, headers, timeout_s)

    meta, _, bundle = reviewer(tmp_path, sending).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED"
    results = outputs(transport.requests[1])
    assert results[:2] == [gpt_api_backend.TRUNCATED_TOOL_RESULT] * 2 and "line 0399" in results[2]
    assert estimates[1] <= gpt_api_backend.MAX_PROMPT_TOKENS
    events = (bundle / "events.jsonl").read_text()
    assert '"gpt_api.context_truncated"' in events and '"tool_results_truncated": 2' in events


def test_tool_calls_beyond_the_per_turn_cap_are_refused(tmp_path: Path, workspace: Path) -> None:
    cap = gpt_api_backend.MAX_TOOL_CALLS_PER_TURN
    calls = [tool_call(f"c{i}", "list_dir", {}) for i in range(cap + 2)]
    transport = FakeTransport((200, completion(tool_calls=calls)), (200, completion("done")))
    meta, _, _ = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED" and meta.tool_calls == cap
    results = outputs(transport.requests[1])
    assert len(results) == cap + 2 and results[-2:] == [gpt_api_backend.TOOL_CALL_CAP_REFUSAL] * 2


def test_the_overall_timeout_stops_the_run_during_tools(tmp_path: Path, workspace: Path) -> None:
    now = [0.0]

    def transport(url: str, body: bytes, headers: dict[str, str], timeout_s: float):
        now[0] = 50.0  # the request itself used up the deadline
        return 200, completion(tool_calls=[tool_call("c1", "list_dir", {})])

    meta, _, bundle = reviewer(tmp_path, transport, timeout=10.0, clock=lambda: now[0]).run_review(
        AGENDA, cwd=workspace)
    assert (meta.supervisor_failure_reason, meta.exit_code, meta.tool_calls) == ("GPT_API_TIMEOUT", 1, 0)
    assert "during tools" in (bundle / "stderr.log").read_text()


@pytest.mark.parametrize("payload", [
    {"status": "completed", "output": {"x": 1}, "usage": {"input_tokens": "n/a"}},
    {"status": "completed", "output": ["junk"], "usage": {"input_tokens": 10, "output_tokens": 5}},
    {"status": "completed", "output": [{"call_id": "c", "name": "list_dir"}]},
    {"status": "completed", "output": [{"type": "function_call", "call_id": "c"}]},
    {"status": "completed", "output": [{"type": "function_call", "name": "list_dir", "arguments": "{}"}]},
    {"status": "completed", "output": [{"type": "function_call", "call_id": "c", "name": "list_dir",
                                        "arguments": 3}]},
    {"status": "completed", "output": [{"type": "message", "content": "ok"}]},
    {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text"}]}]},
    {"status": "completed", "output": [message("ok")], "usage": {"input_tokens": -1}},
    {"status": "completed", "output": [message("ok")],
     "usage": {"input_tokens": 1, "input_tokens_details": "bad"}},
])
def test_malformed_api_responses_fail_closed_with_a_bundle(tmp_path: Path, workspace: Path, payload: Any) -> None:
    meta, _, bundle = reviewer(tmp_path, FakeTransport((200, json.dumps(payload).encode()))).run_review(
        AGENDA, cwd=workspace)
    assert (meta.supervisor_status, meta.supervisor_failure_reason, meta.exit_code) == (
        "FAILED", "GPT_API_OUTPUT_INVALID", 1)
    assert (bundle / "metadata.json").is_file() and "GPT_API_OUTPUT_INVALID" in (bundle / "stderr.log").read_text()
    assert meta.estimated_cost_usd > 0  # an unreadable meter is charged the pre-call worst case


def test_a_failed_response_with_an_error_object_is_an_http_error(tmp_path: Path, workspace: Path) -> None:
    payload = {"status": "failed", "output": [], "error": {"code": "server_error", "message": f"boom {KEY}"},
               "usage": {"input_tokens": 10, "output_tokens": 0}}
    meta, _, bundle = reviewer(tmp_path, FakeTransport((200, json.dumps(payload).encode()))).run_review(
        AGENDA, cwd=workspace)
    assert (meta.supervisor_failure_reason, meta.exit_code) == ("GPT_API_HTTP_ERROR", 1)
    assert "boom" in (bundle / "stderr.log").read_text() and KEY not in bundle_text(bundle)


def test_the_live_tools_with_reasoning_rejection_is_an_http_error_without_retry(tmp_path: Path,
                                                                                 workspace: Path) -> None:
    error = json.dumps({"error": {"message": "Function tools with reasoning_effort are not supported",
                                  "type": "invalid_request_error", "param": "reasoning_effort"}}).encode()
    transport = FakeTransport((400, error))
    meta, _, _ = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_HTTP_ERROR" and len(transport.requests) == 1


ENCRYPTED_400 = json.dumps({"error": {"message": "The encrypted content for item rs_1 could not be verified.",
                                      "type": "invalid_request_error", "param": None,
                                      "code": "invalid_encrypted_content"}}).encode()


def encrypted_reasoning_count(request: dict[str, Any]) -> int:
    return sum(1 for i in request["input"] if i.get("type") == "reasoning" and i.get("encrypted_content"))


def test_invalid_encrypted_content_retries_the_turn_once_without_encrypted_reasoning(tmp_path: Path,
                                                                                       workspace: Path) -> None:
    transport = FakeTransport((200, completion(tool_calls=[tool_call("c1", "list_dir", {})])),
                              (400, ENCRYPTED_400),
                              (200, completion("final answer")))
    meta, _, bundle = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_status == "COMPLETED" and len(transport.requests) == 3
    assert encrypted_reasoning_count(transport.requests[1]) == 1
    assert encrypted_reasoning_count(transport.requests[2]) == 0
    assert transport.requests[2]["tool_choice"] == transport.requests[1]["tool_choice"]
    events = [json.loads(line) for line in (bundle / "events.jsonl").read_text(encoding="utf-8").splitlines()]
    dropped = [e for e in events if e["type"] == "gpt_api.encrypted_reasoning_dropped_retry"]
    assert len(dropped) == 1 and dropped[0]["turn"] == 2 and dropped[0]["dropped_items"] == 1
    assert meta.turns == 2 and len(meta.usage_per_turn) == 2  # the retry's turn is accounted


def test_a_second_invalid_encrypted_content_failure_propagates_without_a_loop(tmp_path: Path,
                                                                               workspace: Path) -> None:
    transport = FakeTransport((200, completion(tool_calls=[tool_call("c1", "list_dir", {})])),
                              (400, ENCRYPTED_400), (400, ENCRYPTED_400))
    meta, _, _ = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_HTTP_ERROR" and len(transport.requests) == 3


def test_invalid_encrypted_content_with_no_encrypted_reasoning_to_drop_fails_without_a_retry(
        tmp_path: Path, workspace: Path) -> None:
    """Nothing echoed to drop (the first turn): a retry would resend the same request, so the turn fails as before."""
    transport = FakeTransport((400, ENCRYPTED_400))
    meta, _, _ = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert encrypted_reasoning_count(transport.requests[0]) == 0
    assert meta.supervisor_failure_reason == "GPT_API_HTTP_ERROR" and len(transport.requests) == 1


def test_a_different_400_error_is_not_retried_with_dropped_reasoning(tmp_path: Path, workspace: Path) -> None:
    other = json.dumps({"error": {"message": "bad param", "type": "invalid_request_error", "code": "x"}}).encode()
    transport = FakeTransport((200, completion(tool_calls=[tool_call("c1", "list_dir", {})])), (400, other))
    meta, _, _ = reviewer(tmp_path, transport).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_HTTP_ERROR" and len(transport.requests) == 2


def test_the_prompt_estimate_counts_echoed_encrypted_reasoning() -> None:
    def estimate(items: list[dict[str, Any]]) -> int:
        return gpt_api_backend.estimate_prompt_tokens(
            gpt_api_backend.build_request_body("m", "high", "sys", items, schema=False, tool_choice="auto"))

    user = {"role": "user", "content": "hi"}
    bulky = dict(REASONING, encrypted_content="e" * 10_000)
    assert estimate([user, bulky]) - estimate([user]) >= 5_000


@pytest.mark.parametrize("value", [float("nan"), float("inf"), 0.0, -1.0])
def test_non_finite_or_non_positive_max_usd_is_a_config_failure(tmp_path: Path, workspace: Path,
                                                                  value: float) -> None:
    transport = FakeTransport()
    meta, _, _ = reviewer(tmp_path, transport, max_usd=value).run_review(AGENDA, cwd=workspace)
    assert meta.supervisor_failure_reason == "GPT_API_CONFIG" and transport.requests == []


# ---- the engine switch in runner.py ----

def run_main(monkeypatch, capsys, argv: list[str]) -> tuple[int, str, str]:
    monkeypatch.setattr(runner.sys, "argv", ["runner.py", *argv])
    monkeypatch.setattr(runner.sys, "stdin", io.StringIO(""))
    code = runner.main()
    out, err = capsys.readouterr()
    return code, out, err


def test_codex_stays_the_default_engine_and_rejects_api_only_flags(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.delenv(runner.ENGINE_ENV, raising=False)
    assert runner.build_parser().parse_args(["x"]).engine == "codex"
    monkeypatch.setenv(runner.ENGINE_ENV, "gpt-api")
    assert runner.build_parser().parse_args(["x"]).engine == "gpt-api"
    monkeypatch.setenv(runner.ENGINE_ENV, "bogus")
    assert runner.build_parser().parse_args(["x"]).engine == "codex"
    monkeypatch.delenv(runner.ENGINE_ENV)

    started: list[Any] = []

    class FakeSupervisor:
        def __init__(self, **kwargs: Any) -> None:
            started.append(kwargs)

        def run_review(self, **kwargs: Any):
            meta = SimpleNamespace(supervisor_status="COMPLETED", run_id="r", exit_code=0,
                                   to_dict=lambda: {"supervisor_status": "COMPLETED"})
            return meta, None, tmp_path

    monkeypatch.setattr(runner, "CodexSupervisor", FakeSupervisor)
    code, out, _ = run_main(monkeypatch, capsys, [AGENDA, "--json"])
    assert code == 0 and json.loads(out)["engine"] == "codex" and len(started) == 1
    for flags in (["--max-usd", "1"], ["--model", "m"], ["--dry-run"]):
        code, _, err = run_main(monkeypatch, capsys, [AGENDA, *flags])
        assert code == 2 and "require --engine gpt-api" in err
    assert len(started) == 1


def test_runner_gpt_api_dry_run_exits_zero(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    code, out, _ = run_main(monkeypatch, capsys, [AGENDA, "--engine", "gpt-api", "--dry-run", "--json",
                                                 "--output-dir", str(tmp_path / "out")])
    payload = json.loads(out)
    assert code == 0 and payload["engine"] == "gpt-api" and payload["status"] == "DRY_RUN"
    assert (Path(payload["bundle_dir"]) / "request_body.json").is_file()


def test_runner_prints_the_inspection_warning_to_stderr(monkeypatch, capsys, tmp_path: Path) -> None:
    meta = SimpleNamespace(supervisor_status="COMPLETED", run_id="r", exit_code=0, supervisor_failure_reason=None,
                           inspection_warning=gpt_api_backend.NO_INSPECTION_WARNING, to_dict=lambda: {})
    for as_json in (False, True):
        args = SimpleNamespace(json=as_json, engine="gpt-api")
        assert runner.emit_result(args, meta, None, tmp_path) == 0
        err = capsys.readouterr().err
        assert err.splitlines() == [f"WARNING: {gpt_api_backend.NO_INSPECTION_WARNING}"]
    meta.inspection_warning = None
    runner.emit_result(SimpleNamespace(json=False, engine="gpt-api"), meta, None, tmp_path)
    assert "WARNING" not in capsys.readouterr().err


@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "0", "-2"])
def test_runner_rejects_bad_max_usd_with_exit_two(monkeypatch, capsys, tmp_path: Path, value: str) -> None:
    code, _, err = run_main(monkeypatch, capsys, [AGENDA, "--engine", "gpt-api", "--dry-run", f"--max-usd={value}",
                                                 "--output-dir", str(tmp_path / "out")])
    assert code == 2 and "finite number greater than 0" in err
    assert not (tmp_path / "out").exists()
