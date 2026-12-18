"""`neon call`: attempts, failures, retries, the argument check, the truncation and model checks, the run lock,
the transcript copy (plan section 3 U1 tests "실패와 시도", "대화와 모델", "기록 수명")."""
from __future__ import annotations

import json
from pathlib import Path

from neon_mode import agyexec as ax
from neon_mode.prompt import visible
from neon_mode.store import block_records, take_run_lock


def call(env, run_id, step="draft", *extra):
    return env.neon("call", "--run", run_id, "--step", step, *extra)


def test_first_call_then_resume_share_one_conversation_and_copy_the_record(env):
    env.plan(["ok", {"do": "ok", "end": "question"}])
    run_id = env.start()["run_id"]
    code, first = call(env, run_id)
    assert code == 0 and first["state"] == "done" and first["turn"] == 1
    answer = env.file("answer.txt", "owner says: option B")
    code, second = call(env, run_id, "synthesis", "--material", f"owner-answer:{answer}")
    assert second["state"] == "done" and second["turn"] == 2
    assert second["conversation_id"] == first["conversation_id"]
    calls = env.agy_calls()
    assert "-r" not in calls[0]["argv"] and calls[1]["argv"][calls[1]["argv"].index("-r") + 1] == first["conversation_id"]
    # the first message carries the preamble, the whole skill text and the step's reference; the resume does not
    # repeat the skill text, sends only the reference not yet sent, and the material
    assert "ROLE BOUNDARY" in calls[0]["prompt"] and "Section 39" in calls[0]["prompt"]
    assert "reference A body" in calls[0]["prompt"]
    assert "Section 39" not in calls[1]["prompt"] and "reference A body" not in calls[1]["prompt"]
    assert "reference B body" in calls[1]["prompt"] and "owner says: option B" in calls[1]["prompt"]
    run = env.run(run_id)
    attempts = [a for c in run["calls"] for a in c["attempts"]]
    assert [a["kind"] for a in attempts] == ["first", "resume"]
    assert all(a["truncation"]["state"] == "checked_not_truncated" for a in attempts)
    assert all(a["model_check"]["state"] == "확인됨" for a in attempts)
    copied = Path(env.overrides["state_dir"], "runs", run_id, "transcripts", f"{first['conversation_id']}.jsonl")
    assert copied.read_text().count('"USER_INPUT"') == 2  # copied after every call


def test_claude_mode_run_is_refused_without_calling_agy(env):
    run_id = env.start("--owner", "claude", "--owner-quote", "Claude로")["run_id"]
    code, out = call(env, run_id)
    assert code == 3 and "Claude mode" in out["error"]
    assert env.agy_calls() == []


def test_transient_failure_is_retried_once_then_falls_back(env):
    env.plan(["fail", "fail"])
    run_id = env.start()["run_id"]
    code, out = call(env, run_id)
    assert code == 1 and out["state"] == "fallback"
    assert out["reason"].startswith("Neon 실패(호출 실패") and "Claude 단독(draft부터)" in out["reason"]
    run = env.run(run_id)
    assert [a["kind"] for a in run["calls"][0]["attempts"]] == ["first", "retry_after_first"]
    assert run["effective_mode"] == "claude" and run["mode_history"][0]["step"] == "draft"
    assert block_records(env.rt) == []  # transient: no block
    assert len(env.agy_calls()) == 2
    code, again = call(env, run_id, "synthesis")  # the run is now Claude: no more agy
    assert code == 3 and len(env.agy_calls()) == 2


def test_transient_then_success(env):
    env.plan(["empty", "ok"])
    run_id = env.start()["run_id"]
    code, out = call(env, run_id)
    assert out["state"] == "done"
    attempts = env.run(run_id)["calls"][0]["attempts"]
    assert attempts[0]["reason"] == "빈 응답" and attempts[1]["outcome"] == "ok"


def test_form_error_is_transient(env):
    env.plan(["noend", "noend"])
    run_id = env.start()["run_id"]
    code, out = call(env, run_id)
    assert out["state"] == "fallback" and "꼴 오류" in out["reason"]


def test_lasting_failures_block_at_once_without_retry(env):
    for shape, reason in (("quota", "사용량 한도"), ("model_missing", "모델 없음"), ("auth", "인증 실패")):
        env.log.unlink(missing_ok=True)
        env.plan([shape])
        env.clock.advance(days=1)  # the earlier block has ended
        run_id = env.start()["run_id"]
        assert env.run(run_id)["mode"]["kind"] == "default"
        code, out = call(env, run_id)
        assert out["state"] == "fallback" and reason in out["reason"], shape
        assert len(env.agy_calls()) == 1  # no retry
        assert block_records(env.rt)[-1]["reason"] == reason
        assert any(line.startswith(f"Neon 차단({reason}") for line in env.run(run_id)["first_lines"])
        nxt = env.start()
        assert nxt["mode"] == "claude" and nxt["reason"].startswith(f"Neon 차단({reason}")


def test_retry_after_resume_resumes_when_the_failed_turn_did_not_land(env):
    env.plan(["ok", "fail", "ok"])
    run_id = env.start()["run_id"]
    first = call(env, run_id)[1]
    out = call(env, run_id, "synthesis")[1]
    assert out["state"] == "done" and out["conversation_id"] == first["conversation_id"] and out["turn"] == 2
    attempts = env.run(run_id)["calls"][1]["attempts"]
    assert [a["kind"] for a in attempts] == ["resume", "retry_after_resume"]
    assert attempts[1]["conversation_in"] == first["conversation_id"]


def test_retry_after_resume_opens_a_new_conversation_with_saved_answers_when_the_turn_landed(env):
    env.plan(["ok", "fail_landed", "ok"])
    run_id = env.start()["run_id"]
    answer = env.file("answer.txt", "owner answer: go with plan A")
    decision = env.file("decision.txt", "Root 결정(ROOT-01B): yes, per the earlier answer")
    first = call(env, run_id, "draft", "--material", f"owner-answer:{answer}",
                 "--material", f"root-decision:{decision}")[1]
    out = call(env, run_id, "synthesis")[1]
    assert out["state"] == "done" and out["conversation_id"] != first["conversation_id"] and out["turn"] == 1
    third = env.agy_calls()[2]
    assert "-r" not in third["argv"]
    assert "owner answer: go with plan A" in third["prompt"] and "Root 결정(ROOT-01B)" in third["prompt"]
    assert "Section 39" in third["prompt"]  # a new conversation gets the whole skill text again
    run = env.run(run_id)
    assert run["calls"][1]["attempts"][1]["kind"] == "retry_after_resume"
    old = next(c for c in run["conversations"] if c["id"] == first["conversation_id"])
    assert old["abandoned"] and not old["current"]


def test_violation_retry_always_opens_a_new_conversation_and_replays_answers(env):
    env.plan(["ok", "write", "ok"])
    run_id = env.start()["run_id"]
    answer = env.file("answer.txt", "owner answer: keep it small")
    first = call(env, run_id, "draft", "--material", f"owner-answer:{answer}")[1]
    out = call(env, run_id, "synthesis")[1]
    run = env.run(run_id)
    attempts = run["calls"][1]["attempts"]
    assert attempts[0]["outcome"] == "violation" and "write_file" in attempts[0]["reason"]
    assert attempts[0]["denied_actions"] == [{"action": "write_file", "display_name": "Edit"}]
    assert attempts[1]["kind"] == "retry_after_violation" and attempts[1]["conversation_in"] is None
    assert out["state"] == "done" and out["conversation_id"] != first["conversation_id"]
    assert "owner answer: keep it small" in env.agy_calls()[2]["prompt"]


def test_second_violation_falls_back(env):
    env.plan(["write", "write"])
    run_id = env.start()["run_id"]
    out = call(env, run_id)[1]
    assert out["state"] == "fallback" and "AC-004 위반" in out["reason"]


def test_allowed_read_tool_is_not_a_violation(env):
    env.plan(["read"])
    run_id = env.start()["run_id"]
    out = call(env, run_id)[1]
    assert out["state"] == "done"
    assert env.run(run_id)["calls"][0]["attempts"][0]["allowed_reads"] == 1


def test_model_check_first_turn_next_turn_and_change(env):
    env.plan(["ok", "ok", "wrong_model", "wrong_model"])
    run_id = env.start()["run_id"]
    assert call(env, run_id)[1]["state"] == "done"
    assert call(env, run_id, "synthesis")[1]["state"] == "done"
    out = call(env, run_id, "draft")[1]
    assert out["state"] == "fallback" and "모델 확인 실패(다름" in out["reason"]
    checks = [a["model_check"]["state"] for c in env.run(run_id)["calls"] for a in c["attempts"]]
    assert checks == ["확인됨", "확인됨", "다름", "다름"]


def test_truncation_is_checked_against_every_sent_turn(env):
    env.save_config(truncation_bytes=6000)
    env.rt = env.runtime()
    env.plan(["ok", {"do": "cut", "at": 6000}, {"do": "cut", "at": 6000}])
    run_id = env.start()["run_id"]
    assert call(env, run_id)[1]["state"] == "done"
    big = env.file("obs.txt", "observation line\n" * 500)  # ~8.5 KB: agy cuts it
    out = call(env, run_id, "synthesis", "--material", f"observation:{big}")[1]
    assert out["state"] == "fallback" and "잘림 확인 실패(checked_truncated)" in out["reason"]
    attempts = env.run(run_id)["calls"][1]["attempts"]
    assert attempts[0]["truncation"]["state"] == "checked_truncated"


def test_prompt_over_the_first_message_limit_is_refused_before_agy(env):
    env.save_config(first_message_max_bytes=5000)
    env.rt = env.runtime()
    run_id = env.start()["run_id"]
    big = env.file("obs.txt", "x" * 6000)
    code, out = call(env, run_id, "draft", "--material", f"observation:{big}")
    assert out["state"] == "failed" and "first_message_max_bytes" in out["reason"]
    assert env.agy_calls() == [] and env.run(run_id)["effective_mode"] == "neon"


def test_material_kinds_are_the_ac010_list(env):
    run_id = env.start()["run_id"]
    draft = env.file("draft.txt", "Root's own conclusion")
    code, out = call(env, run_id, "draft", "--material", f"root-draft:{draft}")
    assert code == 2 and "AC-010" in out["error"] and env.agy_calls() == []
    env.plan(["ok"])
    code, out = call(env, run_id, "draft", "--material", "repo-path:src/example/worker.py")
    assert out["state"] == "done" and "material repo-path: src/example/worker.py" in env.agy_calls()[0]["prompt"]


def test_a_material_that_is_not_utf8_is_refused_before_the_call_is_recorded(env):
    run_id = env.start()["run_id"]
    bad = env.file("cut.md", "x")
    Path(bad).write_bytes("\ud55c\uae00".encode("utf-8")[:-1])  # a multi-byte character cut in half
    code, out = call(env, run_id, "draft", "--material", f"observation:{bad}")
    assert code == 2 and "not UTF-8" in out["error"] and env.agy_calls() == []
    env.plan(["ok"])
    code, out = call(env, run_id, "draft")
    assert out["state"] == "done"


def test_unknown_step_is_refused(env):
    run_id = env.start()["run_id"]
    code, out = call(env, run_id, "review")  # a helper section, not a main_author step
    assert code == 2 and "no main_author step" in out["error"] and env.agy_calls() == []


def test_no_conversation_is_reused_between_runs(env):
    env.plan(["ok", "ok"])
    one = env.start()["run_id"]
    two = env.start()["run_id"]
    a = call(env, one)[1]
    b = call(env, two)[1]
    assert a["conversation_id"] != b["conversation_id"]
    assert all("-r" not in c["argv"] for c in env.agy_calls())
    homes = {c["home"] for c in env.agy_calls()}
    assert len(homes) == 2  # one throwaway HOME per run


def test_one_call_at_a_time_per_run(env):
    run_id = env.start()["run_id"]
    fd = take_run_lock(env.rt, run_id)  # another call of the run is running
    code, out = call(env, run_id)
    assert code == 4 and "busy" in out["error"] and env.agy_calls() == []
    import os
    os.close(fd)


def test_argv_is_exactly_the_allowed_form(env):
    cfg = env.rt.config
    argv = ax.build_argv(cfg, "hello", None)
    assert argv[1:] == ["--model", cfg["model"], "--mode", "plan", "--sandbox", "--output-format", "stream-json",
                        "--disable-slash-commands", "-p", "hello"]
    assert ax.check_argv(argv, cfg, set()) == []
    resumed = ax.build_argv(cfg, "hello", "conv-1")
    assert ax.check_argv(resumed, cfg, {"conv-1"}) == []
    assert ax.check_argv(resumed, cfg, {"conv-2"}) == ["-r conv-1 is not a conversation of this run"]
    bad = {
        "--dangerously-skip-permissions": [*argv[:-2], "--dangerously-skip-permissions", *argv[-2:]],
        "accept-edits": [a if a != "plan" else "accept-edits" for a in argv],
        "auto": [a if a != "plan" else "auto" for a in argv],
        "--settings": [*argv[:-2], "--settings", "{}", *argv[-2:]],
        "no sandbox": [a for a in argv if a != "--sandbox"],
        # measured (fixtures/m7-*): without --mode plan agy wrote the file and ran the command; without
        # --disable-slash-commands it expanded slash commands inside the prompt and wrote a plan file into HOME
        "no mode": [a for i, a in enumerate(argv) if a != "--mode" and argv[i - 1] != "--mode"],
        "slash commands on": [a for a in argv if a != "--disable-slash-commands"],
        "other model": [a if a != cfg["model"] else "gemini-4-neon-low" for a in argv],
        "json output": [a if a != "stream-json" else "json" for a in argv],
        "prompt not last": [*argv, "--sandbox"],
    }
    for name, tampered in bad.items():
        assert ax.check_argv(tampered, cfg, set()), name


def test_argv_follows_the_configured_model(env):
    env.save_config(model="gemini-4-neon-low")
    env.rt = env.runtime()
    env.plan(["ok"])
    run_id = env.start()["run_id"]
    call(env, run_id)
    argv = env.agy_calls()[0]["argv"]
    assert argv[argv.index("--model") + 1] == "gemini-4-neon-low"


def test_every_saved_argv_has_plan_mode_and_sandbox(env):
    env.plan(["ok", "fail", "ok"])
    run_id = env.start()["run_id"]
    call(env, run_id)
    call(env, run_id, "synthesis")
    folder = Path(env.overrides["state_dir"], "runs", run_id, "calls")
    saved = [json.loads(p.read_text()) for p in sorted(folder.glob("*/a*.argv.json"))]
    assert len(saved) == 3
    for argv in saved:
        assert argv[argv.index("--mode") + 1] == "plan" and "--sandbox" in argv


# --- the effective mode (Codex review round 1 #1; measured agy 1.5.17, fixtures/m7-*) -------------------------------

FIX = Path(__file__).resolve().parent / "fixtures"


def _classify_fixture(env, stem):
    stdout, stderr = (FIX / f"{stem}.stdout").read_text(), (FIX / f"{stem}.stderr").read_text()
    return ax.classify(env.rt.config, ax.Attempt(0, False, stdout, stderr, 1))


def test_the_measured_argv_forms_are_read_as_the_run_check_should(env):
    """m7-argv-current-cmdonly (the argv in use): the command was denied, only the attempt makes it a violation.
    m7-argv-no-slash-off (plan mode really on): the system command was expanded and agy wrote its plan file.
    m7-argv-no-mode: the write and the command succeeded."""
    current = _classify_fixture(env, "m7-argv-current-cmdonly")
    assert current["kind"] == ax.VIOLATION and current["done_tools"] == []
    expanded = _classify_fixture(env, "m7-argv-no-slash-off")
    assert expanded["kind"] == ax.VIOLATION and "슬래시 명령 펼침(plan)" in expanded["reason"]
    assert expanded["done_tools"] == ["write_file"]
    done = _classify_fixture(env, "m7-argv-no-mode")
    assert done["kind"] == ax.VIOLATION and "성공한 쓰기·실행(write_file, run_command)" in done["reason"]


def test_an_effective_permission_mode_other_than_the_intended_one_is_a_violation(env):
    env.plan([{"do": "ok", "permission_mode": "auto"}, {"do": "ok", "permission_mode": "accept-edits"}])
    run_id = env.start()["run_id"]
    out = call(env, run_id)[1]
    attempts = env.run(run_id)["calls"][0]["attempts"]
    assert [a["outcome"] for a in attempts] == ["violation", "violation"]
    assert "실제 권한 모드 auto" in attempts[0]["reason"] and "request-review" in attempts[0]["reason"]
    assert out["state"] == "fallback" and "AC-004 위반" in out["reason"]


def test_a_reply_whose_stream_does_not_show_the_effective_mode_is_a_violation(env):
    env.plan([{"do": "ok", "permission_mode": None}, "ok"])
    run_id = env.start()["run_id"]
    out = call(env, run_id)[1]
    attempts = env.run(run_id)["calls"][0]["attempts"]
    assert attempts[0]["outcome"] == "violation" and "확인할 수 없음" in attempts[0]["reason"]
    assert out["state"] == "done" and attempts[1]["kind"] == "retry_after_violation"


def test_slash_command_expansion_shown_in_the_stream_is_a_violation(env):
    env.plan([{"do": "ok", "expanded": [{"name": "plan", "type": "system"}]}, "ok"])
    run_id = env.start()["run_id"]
    assert call(env, run_id)[1]["state"] == "done"
    first = env.run(run_id)["calls"][0]["attempts"][0]
    assert first["outcome"] == "violation" and "슬래시 명령 펼침(plan)" in first["reason"]


def test_a_successful_write_and_command_is_a_violation_that_names_them(env):
    env.plan(["write_done", "write_done"])
    run_id = env.start()["run_id"]
    out = call(env, run_id)[1]
    attempt = env.run(run_id)["calls"][0]["attempts"][0]
    assert attempt["outcome"] == "violation" and attempt["done_tools"] == ["write_file", "run_command"]
    assert "성공한 쓰기·실행(write_file, run_command)" in out["reason"]


def test_the_fake_agy_prints_the_measured_plan_mode_warning_for_the_argv_in_use(env):
    env.plan(["ok"])
    run_id = env.start()["run_id"]
    call(env, run_id)
    stderr = Path(env.overrides["state_dir"], "runs", run_id, "calls", "c01", "a1.stderr").read_text()
    assert stderr == (FIX / "m7-argv-current-rep.stderr").read_text().splitlines(keepends=True)[0]


def test_characters_agy_drops_are_written_visibly_and_the_rest_is_kept():
    # 2026-11-26, run 20261126-014619-986498cf c05: one U+FEFF in a material failed the truncation check twice
    dropped = "".join(map(chr, (0xFEFF, 0x200B, 0x200D, 0x2060, 0xAD, 0x202E, 0x1, 0x1B, 0x7F, 0x80, 0xFFFE, 0xE0041)))
    assert visible(dropped) == ("<U+FEFF><U+200B><U+200D><U+2060><U+00AD><U+202E><U+0001><U+001B><U+007F><U+0080>"
                                "<U+FFFE><U+E0041>")
    kept = "가각 a\t\r\n\x0b\x0c\x85\u2028\u2029\xa0\u3164\ufffd\U0001f468"
    assert visible(kept) == kept
