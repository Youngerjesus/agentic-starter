"""Companion admission, evidence, and file boundary without paid calls."""

import json
import os
from pathlib import Path
import subprocess

import pytest

import fake_agy
from neon_mode import companion as runner
from neon_mode.runtime import NeonError
from neon_mode.store import block_dir, block_state

SETTINGS = {"denied_tools": ["write_to_file", "call_mcp_tool", "browser_subagent"], "denied_tool_prefixes": ["mcp_"]}


def test_distinct_stages_can_run_while_first_is_pending_and_resume_does_not_repeat(env, monkeypatch):
    brief = env.tmp / "brief.md"
    brief.write_text("Read the draft and identify material issues.")
    skill = "requirement-clarifier"
    calls = []

    def process(argv, _scratch, home, phase, timeout):
        model = argv[argv.index("--model") + 1]
        conversation = f"conversation-{len(calls)}"
        calls.append((phase.name, model, conversation))
        assert "--new-project" in argv
        assert f"Relative paths are under {Path.cwd()}." in argv[-1]
        assert "-r" not in argv and "--conversation" not in argv
        assert argv[argv.index("--print-timeout") + 1] == f"{env.rt.config['companion']['timeout_seconds']}s"
        assert timeout > env.rt.config["companion"]["timeout_seconds"]
        if phase.name.endswith("review-1"):
            with pytest.raises(NeonError, match="이미 시작"):
                runner.companion(env.rt, skill, "review-1", env.tmp, brief)
            second = runner.companion(env.rt, skill, "questions-2", env.tmp, brief)
            assert second["state"] == "done"
            assert not (phase / "result.json").exists()
        fake_agy.land(home, conversation, argv[-1], True)
        fake_agy.answer(home, conversation, model, "A material review finding.")
        events = fake_agy.stream("m2-resume-turn1.stdout", conversation, model, "A material review finding.")
        command = {"event": "step_update", "step_update": {
            "step_index": 40, "state": "DONE", "step_type": "tool", "tool_name": "run_command",
        }}
        lines = events.splitlines()
        lines.insert(-1, json.dumps(command))
        (phase / "agy.jsonl").write_text("\n".join(lines) + "\n")
        (phase / "agy.stderr").touch()
        return 0, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    result = runner.companion(env.rt, skill, "review-1", env.tmp, brief)

    assert result["state"] == "done"
    assert Path(result["response_file"]).read_text() == "A material review finding."
    assert calls == [
        (f"{skill}--review-1", env.rt.config["companion"]["review_models"][skill], "conversation-0"),
        (f"{skill}--questions-2", env.rt.config["model"], "conversation-1"),
    ]
    with pytest.raises(NeonError, match="이미 시작"):
        runner.companion(env.rt, skill, "review-1", env.tmp, brief)
    assert len(calls) == 2


def test_external_review_stage_uses_xhigh_review_model(env, monkeypatch):
    brief = env.tmp / "brief.md"
    brief.write_text("Find the root cause.")
    models = {}

    def process(argv, _scratch, _home, phase, _timeout):
        models[phase.name] = argv[argv.index("--model") + 1]
        (phase / "agy.jsonl").write_text(fake_agy.error_result("c", fake_agy.QUOTA))
        (phase / "agy.stderr").touch()
        return 1, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    runner.companion(env.rt, "external-review", "review-1", env.tmp, brief)
    settings = env.rt.config["companion"]
    assert models == {"external-review--review-1": settings["review_models"]["external-review"]}


@pytest.mark.parametrize(("skill", "stage"), [
    ("root-cause-solution", "consult-1"),
    ("architecture", "options-and-tradeoffs"),
    ("system-design", "design-challenge"),
    ("ai-agent-system-design", "system-analysis"),
    ("ai-agent-system-design", "system-review"),
])
def test_consult_stage_uses_consult_model(env, monkeypatch, skill, stage):
    brief = env.tmp / "brief.md"
    brief.write_text("Find the root cause.")
    models = []

    def process(argv, _scratch, _home, phase, _timeout):
        models.append(argv[argv.index("--model") + 1])
        (phase / "agy.jsonl").write_text(fake_agy.error_result("c", fake_agy.QUOTA))
        (phase / "agy.stderr").touch()
        return 1, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    runner.companion(env.rt, skill, stage, env.tmp, brief)
    assert models == [env.rt.config["companion"]["consult_model"]]


def test_quota_is_reported_once_and_skips_next_stage(env, monkeypatch):
    brief = env.tmp / "brief.md"
    brief.write_text("Analyze these options.")
    calls = []

    def process(_argv, _scratch, _home, phase, _timeout):
        calls.append(phase.name)
        (phase / "agy.jsonl").write_text(fake_agy.error_result("test-conversation", fake_agy.QUOTA))
        (phase / "agy.stderr").touch()
        return 1, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    first = runner.companion(env.rt, "architecture", "options", env.tmp, brief)
    second = runner.companion(env.rt, "system-design", "review", env.tmp, brief)

    assert first["state"] == second["state"] == "unavailable"
    assert "사용량 한도" in first["reason"] and "사용량 한도" in second["reason"]
    assert calls == ["architecture--options"]
    assert block_state(env.rt)["blocked"]


@pytest.mark.parametrize("stderr", [
    "error: authentication failed or timed out\n",
    "error: no controlling terminal; cannot complete interactive login\n",
    "Error: authentication required. Run 'agy login' to log in, then retry.\n",
])
def test_auth_failure_is_shared_and_skips_the_next_stage(env, monkeypatch, stderr):
    brief = env.tmp / "brief.md"
    brief.write_text("Analyze these options.")
    calls = []

    def process(_argv, _scratch, _home, phase, _timeout):
        calls.append(phase.name)
        (phase / "agy.jsonl").touch()
        (phase / "agy.stderr").write_text(stderr)
        return 1, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    first = runner.companion(env.rt, "architecture", "options", env.tmp, brief)
    second = runner.companion(env.rt, "system-design", "review", env.tmp, brief)

    assert first["state"] == second["state"] == "unavailable"
    assert first["reason"] == "인증 실패"
    assert "인증 실패" in second["reason"]
    assert block_state(env.rt)["record"]["reason"] == "인증 실패"
    assert calls == ["architecture--options"]


def test_quota_result_survives_an_unwritable_block_lock_and_is_reused(env, monkeypatch):
    brief = env.tmp / "brief.md"
    brief.write_text("Analyze these options.")
    block = block_dir(env.rt)
    block.mkdir(parents=True)
    lock = block / "block.lock"
    lock.touch()
    ledger = block / "failures.jsonl"
    ledger.touch()
    real_open = os.open
    write_attempts = []
    calls = []

    def read_only(path, flags, *args, **kwargs):
        if path == lock and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            write_attempts.append(path)
            raise PermissionError("read-only state folder")
        return real_open(path, flags, *args, **kwargs)

    def process(_argv, _scratch, _home, phase, _timeout):
        calls.append(phase.name)
        (phase / "agy.jsonl").write_text(fake_agy.error_result("test-conversation", fake_agy.QUOTA))
        (phase / "agy.stderr").touch()
        return 1, False

    monkeypatch.setattr(os, "open", read_only)
    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    assert not block_state(env.rt)["blocked"]

    first = runner.companion(env.rt, "architecture", "options", env.tmp, brief)
    result_path = env.tmp / "architecture--options" / "result.json"
    assert first == json.loads(result_path.read_text())
    assert first["state"] == "unavailable"
    assert first["reason"] == "사용량 한도"
    assert first["conversation_id"] == "test-conversation"
    assert "read-only state folder" in first["block_record_error"]

    with pytest.raises(NeonError, match="기존 결과") as duplicate:
        runner.companion(env.rt, "architecture", "options", env.tmp, brief)
    assert str(result_path) in str(duplicate.value)
    assert first == json.loads(result_path.read_text())
    assert calls == ["architecture--options"]
    assert write_attempts == [lock]
    assert not ledger.read_text()


def test_sandbox_start_failure_remains_a_local_unavailable_result(env, monkeypatch):
    brief = env.tmp / "brief.md"
    brief.write_text("Review the draft.")

    def process(_argv, _scratch, _home, phase, _timeout):
        (phase / "agy.jsonl").touch()
        (phase / "agy.stderr").write_text("sandbox-exec: sandbox_apply: Operation not permitted\n")
        return 71, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    result = runner.companion(env.rt, "architecture", "review", env.tmp, brief)

    assert result["state"] == "unavailable"
    assert "샌드박스를 시작할 수 없음" in result["reason"]
    assert not block_state(env.rt)["blocked"]


def test_a_missing_run_folder_is_made(env, monkeypatch):
    brief = env.tmp / "brief.md"
    brief.write_text("Find the root cause.")

    def process(_argv, _scratch, _home, phase, _timeout):
        (phase / "agy.jsonl").write_text(fake_agy.error_result("c", fake_agy.QUOTA))
        (phase / "agy.stderr").touch()
        return 1, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    run_dir = env.tmp / "not" / "yet"
    runner.companion(env.rt, "performance-engineering", "consult-1", run_dir, brief)
    assert (run_dir / "performance-engineering--consult-1" / "result.json").is_file()


def test_unwritable_run_location_is_reported_without_starting_agy(env):
    brief = env.tmp / "brief.md"
    brief.write_text("Review the draft.")
    with pytest.raises(NeonError, match="단계 결과 폴더를 만들 수 없음"):
        runner.companion(env.rt, "architecture", "review", brief, brief)


@pytest.mark.skipif(not runner.sandbox.sandbox_available(), reason="requires macOS sandbox-exec")
def test_real_sandbox_and_hook_allow_read_and_block_writes_and_secrets(tmp_path):
    login = tmp_path / "login"
    scratch = tmp_path / "scratch"
    repo = tmp_path / "repo"
    for folder in (login, scratch, repo):
        folder.mkdir()
    config = repo / "config.yaml"
    secret = repo / ".env.local"
    token_cache = login / ".local" / "state" / "token.json"
    token_cache.parent.mkdir(parents=True)
    token_cache.write_text("dummy-token\n")
    private_secrets = [login / name / "data" for name in (".service-a", ".service-b")]
    for path in private_secrets:
        path.parent.mkdir()
        path.write_text("dummy-secret\n")
    config.write_text("policy: fixed\n")
    secret.write_text("dummy-secret\n")
    home = runner.make_plain_home(scratch, str(login))
    gate, hook_config = runner.install_gate(scratch, home, SETTINGS)
    profile = runner.sandbox_profile(scratch, login, (gate, hook_config))
    prefix = [runner.sandbox.SANDBOX_EXEC, "-p", profile]

    def shell(*argv, input=None):
        return subprocess.run([*prefix, *argv], capture_output=True, text=True, input=input, check=False)

    assert shell("/bin/cat", str(config)).stdout == "policy: fixed\n"
    assert shell("/bin/cat", str(secret)).returncode != 0
    assert shell("/bin/cat", str(token_cache)).returncode != 0
    for path in private_secrets:
        assert path.read_text() == "dummy-secret\n"
        outcome = shell("/bin/cat", str(path))
        assert outcome.returncode != 0 and not outcome.stdout
    assert shell("/usr/bin/touch", str(repo / "mutation")).returncode != 0
    assert shell("/bin/sh", "-c", 'echo unsafe >> "$1"', "probe", str(config)).returncode != 0
    assert shell("/bin/sh", "-c", 'echo unsafe >> "$1"', "probe", hook_config).returncode != 0
    assert shell("/usr/bin/touch", str(scratch / "cli-scratch")).returncode == 0
    assert config.read_text() == "policy: fixed\n"

    # agy's own working tools pass (manage_task was refused 2026-12-11 and a finished consult was thrown away)
    for tool, expected in (("run_command", "allow"), ("invoke_subagent", "allow"), ("manage_task", "allow"),
                           ("a_tool_added_by_a_later_agy", "allow"), ("write_to_file", "deny"),
                           ("call_mcp_tool", "deny"), ("mcp_other_news_search_news", "deny"),
                           ("browser_subagent", "deny"), (None, "deny"), (7, "deny")):
        payload = json.dumps({"toolCall": {} if tool is None else {"name": tool}})
        reply = shell("/bin/sh", gate, input=payload)
        assert reply.returncode == 0
        assert json.loads(reply.stdout)["decision"] == expected


def _stream(*steps):
    lines = [{"event": "init", "conversation_id": "c", "init": {"model": "m", "permission_mode": "request-review"}}]
    lines += [{"event": "step_update", "step_update": {"conversation_id": "c", "step_index": index, "state": "DONE",
                                                         **step}} for index, step in enumerate(steps)]
    lines.append({"event": "result", "result": {"conversation_id": "c", "status": "SUCCESS", "response": "answer"}})
    return "\n".join(json.dumps(line) for line in lines)


def test_internal_specialist_and_checkpoint_steps_are_not_tool_use(env):
    # shapes seen 2026-12-11: a finished consult was thrown away for these two steps
    read = runner.read_stream(env.rt.config, _stream(
        {"step_type": "tool", "tool_name": "read_file"},
        {"step_type": "subagent", "tool_name": "invoke_subagent", "subagent_info": {"subagents": []}},
        {"step_type": "tool", "tool_name": "send_message"},
        {"step_type": "checkpoint", "duration_seconds": 71.1},
        {"step_type": "agent_response"},
    ))
    assert not read.used_tools


@pytest.mark.parametrize("step", [
    {"step_type": "subagent", "tool_name": "write_to_file"},
    {"step_type": "subagent"},
    {"step_type": "subagent", "tool_name": "run_command"},
    {"step_type": "subagent", "tool_name": "browser_subagent"},
    {"step_type": "tool", "tool_name": "call_mcp_tool"},
    {"step_type": "checkpoint", "tool_name": "write_to_file"},
    {"step_type": "browser"},
])
def test_other_steps_still_count_as_tool_use(env, step):
    assert runner.read_stream(env.rt.config, _stream({"step_type": "tool", "tool_name": "read_file"}, step)).used_tools


def _finished(env, monkeypatch, skill, steps=(), record_model=None, init=None):
    brief = env.tmp / "brief.md"
    brief.write_text("Give an independent opinion.")

    def process(argv, _scratch, home, phase, _timeout):
        model = argv[argv.index("--model") + 1]
        fake_agy.land(home, "c1", argv[-1], True)
        fake_agy.answer(home, "c1", record_model or model, "The opinion.")
        lines = fake_agy.stream("m2-resume-turn1.stdout", "c1", model, "The opinion.", init).splitlines()
        lines[-1:-1] = [json.dumps({"event": "step_update", "step_update": {"step_index": 40 + i, **step}})
                        for i, step in enumerate(steps)]
        (phase / "agy.jsonl").write_text("\n".join(lines) + "\n")
        (phase / "agy.stderr").touch()
        return 0, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    return runner.companion(env.rt, skill, "consult-x", env.tmp, brief)


def test_any_skill_name_is_accepted_and_a_clean_answer_has_no_warning(env, monkeypatch):
    # the first consult of 2026-12-11 was refused because its skill was not in the audit's list
    # agy's own working tools are no warning (manage_task and update_steps were seen 2026-12-11 and 12-12)
    result = _finished(env, monkeypatch, "multi-model-consultation", (
        {"state": "ERROR", "step_type": "tool", "tool_name": "manage_task"},
        {"state": "DONE", "step_type": "tool", "tool_name": "update_steps"},
    ))
    assert result["state"] == "done" and result["warnings"] == []
    brief = env.tmp / "brief.md"
    for skill in ("../escape", "Has Space", ""):
        with pytest.raises(NeonError, match="스킬과 단계 이름"):
            runner.companion(env.rt, skill, "consult-y", env.tmp, brief)


@pytest.mark.parametrize("steps,record_model,init,warning", [
    (({"state": "ERROR", "step_type": "tool", "tool_name": "write_to_file"},), None, None, "금지 도구 시도"),
    (({"state": "ERROR", "step_type": "tool", "tool_name": "mcp_some_connector"},), None, None, "mcp_some_connector"),
    ((), "another-model-high", None, "모델을 확인하지 못함"),
    ((), None, {"permission_mode": "accept-all"}, "권한 기록"),
])
def test_a_finished_answer_is_kept_and_what_the_record_shows_becomes_a_warning(
        env, monkeypatch, steps, record_model, init, warning):
    result = _finished(env, monkeypatch, "architecture", steps, record_model, init)
    assert result["state"] == "done"
    assert Path(result["response_file"]).read_text() == "The opinion."
    assert any(warning in line for line in result["warnings"])
    assert json.loads((env.tmp / "architecture--consult-x" / "result.json").read_text())["warnings"] == result["warnings"]


def test_external_review_never_uses_general_model(env):
    brief = env.tmp / "brief.md"
    brief.write_text("Review this change.")
    with pytest.raises(NeonError, match="review-"):
        runner.companion(env.rt, "external-review", "work", env.tmp, brief)
    env.rt.config["companion"]["review_models"].pop("external-review")
    with pytest.raises(NeonError, match="전용 모델"):
        runner.companion(env.rt, "external-review", "review-1", env.tmp, brief)


@pytest.mark.parametrize("linked", [False, True])
def test_external_review_stages_hidden_executable_outside_writable_scratch(env, monkeypatch, linked):
    brief = env.tmp / "brief.md"
    brief.write_text("Review the candidate.")
    binary = env.login / ".local/bin/agy"
    binary.parent.mkdir(parents=True, exist_ok=True)
    if linked:
        binary.symlink_to(env.tmp / "visible-agy")
    binary.write_text("test executable")
    binary.chmod(0o700)
    env.rt.config["agy_executable"] = str(binary)
    copies = []

    def process(argv, scratch, _home, phase, _timeout):
        copy = Path(argv[3])
        assert not copy.is_relative_to(scratch) and not copy.is_relative_to(env.login)
        assert copy.read_bytes() == binary.read_bytes() and os.access(copy, os.X_OK)
        assert str(binary.parent.parent) in argv[2]
        copies.append(copy)
        (phase / "agy.jsonl").touch()
        (phase / "agy.stderr").touch()
        return 1, False

    monkeypatch.setattr(runner.sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(runner, "run_process", process)
    runner.companion(env.rt, "external-review", "review-1", env.tmp, brief)
    assert len(copies) == 1
    assert copies[0].exists() == linked
