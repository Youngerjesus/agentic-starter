"""`finish` (main-author line, source table, review, cost line, HOME removal), `note`, `session-summary` and
`audit` (AC-009) (plan section 3 U1 tests "finish와 audit")."""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import PRE_DISPATCH, START

from neon_mode.store import add_block

SESSION = "11111111-2222-3333-4444-555555555555"


def neon_run(env, plan=("ok",)):
    env.plan(list(plan))
    run_id = env.start()["run_id"]
    out = env.neon("call", "--run", run_id, "--step", "draft")[1]
    return run_id, out


def test_finish_checks_the_source_table_and_prints_the_lines(env):
    run_id, out = neon_run(env, [{"do": "ok", "end": "question"}, "ok"])
    env.clock.advance(minutes=6)  # the owner answers six minutes later
    answer = env.file("answer.txt", "B")
    second = env.neon("call", "--run", run_id, "--step", "synthesis", "--material", f"owner-answer:{answer}")[1]
    conv = out["conversation_id"]
    bad = env.file("bad.md", "\n".join([
        "- decision X | source: Neon(other-conversation, 1)",
        f"- decision Y | source: Neon({conv}, 9)",
        "- decision Z | source: Root 추가(own-idea: I liked it)",
        "- decision W | source: Root 추가(claude-only: no fallback happened)",
        "- decision V | source: me",
    ]))
    code, result = env.neon("finish", "--run", run_id, "--sources", bad)
    assert code == 1 and result["state"] == "not_finished"
    problems = "\n".join(result["problems"])
    for part in ("other-conversation is not a conversation of this run", "turn 9 is outside 1..2",
                 "'own-idea' is not allowed", "claude-only but the run has no marked", "neither Neon",
                 "no Claude review result recorded"):
        assert part in problems
    assert Path(env.run(run_id)["home"]).is_dir()  # nothing removed while not finished
    review = env.file("review.md", "reviewer: no findings")
    shown = env.file("shown.txt", "질문 1: B를 고를까요?")
    env.neon("note", "--run", run_id, "--helper", "reviewer", "--review", review, "--sendback", "0",
             "--disagreement", "0", "--shown-question", shown, "--neon-turn", "1")
    good = env.file("good.md", f"- decision X | source: Neon({conv}, 1)\n"
                               f"- decision Y | source: Neon({conv}, {second['turn']})\n"
                               "- wording | source: Root 추가(format: translated to Korean)\n")
    code, result = env.neon("finish", "--run", run_id, "--sources", good, "--output", second["response_file"])
    assert code == 0 and result["state"] == "finished" and result["not_reached"] == []
    assert result["main_author"] == f"주 작성자: Neon high(대화 {conv})"
    assert result["cost"].startswith("Neon 호출 2회") and "소유자 대기 6.0분" in result["cost"]
    run = env.run(run_id)
    assert run["status"] == "finished" and not Path(run["home"]).exists()
    assert run["shown_questions"][0]["neon_turn"] == 1


def test_claude_mode_finish_has_no_cost_line(env):
    run_id = env.start("--owner", "claude", "--owner-quote", "Claude로")["run_id"]
    code, result = env.neon("finish", "--run", run_id)
    assert code == 0 and "cost" not in result
    assert result["main_author"] == "주 작성자: Claude(소유자 지정(claude))"


def test_fallback_and_block_lines(env):
    run_id, out = neon_run(env, ["quota"])
    review = env.file("review.md", "ok")
    env.neon("note", "--run", run_id, "--review", review)
    table = env.file("t.md", "- all | source: Root 추가(claude-only: Neon failed at draft)\n")
    code, result = env.neon("finish", "--run", run_id, "--sources", table)
    assert code == 0
    assert result["main_author"].endswith("Neon 실패(사용량 한도) → Claude 단독(draft부터)")
    assert result["first_lines"][0].startswith("Neon 차단(사용량 한도, 풀리는 때")
    assert "재시도·대체·차단 2" in result["cost"]
    blocked = env.start()["run_id"]
    assert env.neon("finish", "--run", blocked)[1]["main_author"] == "주 작성자: Claude(Neon 차단 중)"


# --- the pre-dispatch row on a hierarchical route (AC-001) -------------------------------------------------------------

ACTORS = {"systematic-debugging": "debug-parent-orchestrator", "performance-engineering": "performance-root"}


def actor_run(env, skill, step, actor, *extra):
    """A Neon-mode run of `skill` whose Root makes no Neon call; `actor` makes one call on `step`."""
    env.plan(["ok"])
    run_id = env.start(*extra, skill=skill)["run_id"]
    env.neon("handoff", "--run", run_id)
    out = env.neon("call", "--run", run_id, "--step", step, "--actor", actor)[1]
    assert out["state"] == "done", out
    return run_id, out["conversation_id"]


def finish_with_review(env, run_id, conversation, elsewhere=()):
    """Finish with everything else in order: the final step called, the other uncalled steps said not reached
    (`elsewhere`: steps an inner run called), the output Neon's last reply."""
    if not any(c["step"] == "synthesis" for c in env.run(run_id)["calls"]):
        assert env.neon("call", "--run", run_id, "--step", "synthesis")[1]["state"] == "done"
    run = env.run(run_id)
    called = {c["step"] for c in run["calls"]} | set(elsewhere)
    row, confirm = PRE_DISPATCH[run["skill"]]
    review = env.file("review.md", "reviewer: no findings")
    env.neon("note", "--run", run_id, "--review", review)
    table = env.file("table.md", f"- tier | source: Neon({conversation}, 1)\n" + "".join(
        f"- {step} | not-reached: the route skips it\n" for step in ("draft", confirm) if step not in called))
    return env.neon("finish", "--run", run_id, "--sources", table, "--output", run["calls"][-1]["result"]["response_file"])


def test_finish_accepts_the_actors_confirm_row_for_the_pre_dispatch_row(env):
    for skill, (_, confirm) in PRE_DISPATCH.items():
        run_id, conversation = actor_run(env, skill, confirm, ACTORS[skill])
        code, result = finish_with_review(env, run_id, conversation)
        assert code == 0 and result["state"] == "finished", result
    # the actor working in an inner run of the same skill (--parent) covers the outer run's row too
    outer = env.start(skill="systematic-debugging")["run_id"]
    actor_run(env, "systematic-debugging", "parent-confirm-route", ACTORS["systematic-debugging"], "--parent", outer)
    own = env.neon("call", "--run", outer, "--step", "synthesis")[1]["conversation_id"]
    code, result = finish_with_review(env, outer, own, elsewhere=["parent-confirm-route"])
    assert code == 0 and result["not_reached"] == [{"step": "draft", "reason": "the route skips it"}], result


def test_finish_flags_a_pre_dispatch_row_without_root_or_confirm_call(env):
    for skill, (row, _) in PRE_DISPATCH.items():
        run_id, conversation = actor_run(env, skill, "draft", ACTORS[skill])  # hierarchical, confirm row missing
        code, result = finish_with_review(env, run_id, conversation)
        assert code == 1 and result["state"] == "not_finished"
        assert [p.split(" and ")[0] for p in result["problems"]] == [f"{row} has no Neon call"]  # its own reason only
    # a local run gets no waiver: Root calling the confirming row is not the actor's confirmation
    local, conversation = actor_run(env, "systematic-debugging", "parent-confirm-route", "root")
    code, result = finish_with_review(env, local, conversation)
    assert code == 1 and "route-tier has no Neon call" in "\n".join(result["problems"])
    # Root's own Neon call on the row (a local route) is enough
    env.plan(["ok"])
    assert env.neon("call", "--run", local, "--step", "route-tier")[1]["state"] == "done"
    assert finish_with_review(env, local, conversation)[0] == 0


def test_an_inner_run_started_in_claude_mode_by_a_block_exempts_the_outer_row(env):
    """AC-006 fallback exemption on the --parent shape: the actor's inner run could make no agy call. The exemption is
    the pre-dispatch row only: the outer run still needs its own final step, which falls back on the same block."""
    skill, actor = "systematic-debugging", ACTORS["systematic-debugging"]
    outer = env.start(skill=skill)["run_id"]
    add_block(env.rt, "사용량 한도", {"run_id": "elsewhere"})
    inner = env.start("--parent", outer, skill=skill)
    assert inner["mode"] == "claude" and env.run(inner["run_id"])["mode"]["kind"] == "block"
    code, out = env.neon("call", "--run", inner["run_id"], "--step", "parent-confirm-route", "--actor", actor)
    assert code == 3 and env.agy_calls() == []
    code, result = env.neon("finish", "--run", outer)
    problems = "\n".join(result["problems"])
    assert code == 1 and "no final step" in problems and "without a Neon call: draft, synthesis, " in problems
    assert "route-tier" not in problems
    assert env.neon("call", "--run", outer, "--step", "synthesis")[1]["state"] == "fallback" and env.agy_calls() == []
    table = env.file("t.md", "- draft | not-reached: the inner run was blocked\n")
    code, result = env.neon("finish", "--run", outer, "--sources", table)
    assert code == 0 and result["main_author"].endswith("Claude 단독(synthesis부터)"), result


def test_an_inner_run_in_claude_mode_by_owner_choice_does_not_exempt_the_outer_row(env):
    skill = "systematic-debugging"
    outer = env.start(skill=skill)["run_id"]
    env.start("--parent", outer, "--owner", "claude", "--owner-quote", "Claude로", skill=skill)
    plain = env.start(skill=skill)["run_id"]
    env.start("--parent", plain, skill=skill)  # inherited neon, no confirm-row call
    for run_id in (outer, plain):
        code, result = env.neon("finish", "--run", run_id)
        assert code == 1 and "route-tier has no Neon call" in "\n".join(result["problems"]), result


def test_session_summary_counts_runs_and_defect_cases(env):
    run_id, _ = neon_run(env, ["fail", "fail"])
    env.neon("note", "--run", run_id, "--defect-case", "am-123")
    env.start()
    code, out = env.neon("session-summary")
    assert out["line"].startswith("세션 실행 2건, 대체·차단 1/2") and out["line"].endswith("사례 1건 쌓임")


# --- audit -----------------------------------------------------------------------------------------------------------

def at(seconds):
    return (START + timedelta(seconds=seconds)).astimezone().isoformat()


def user(text, t):
    return {"type": "user", "timestamp": at(t), "message": {"role": "user", "content": text}}


def tool(name, data, t):
    return {"type": "assistant", "timestamp": at(t), "message": {"role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "tool_use", "id": f"t{t}", "name": name, "input": data}]}}


def read(skill, t):
    return tool("Read", {"file_path": f"/repo/.claude/skills/{skill}/SKILL.md"}, t)


def write_session(env, root_lines, actors=()):
    folder = env.tmp / "projects" / "-repo"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{SESSION}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in root_lines))
    for index, (agent_type, lines) in enumerate(actors):
        sub = folder / SESSION / "subagents"
        sub.mkdir(parents=True, exist_ok=True)
        (sub / f"agent-a{index}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in lines))
        (sub / f"agent-a{index}.meta.json").write_text(json.dumps({"agentType": agent_type}))


def audit_env(env):
    cfg = dict(env.overrides["audit"])
    cfg["target_skills"] = ["demo", "inner", "systematic-debugging"]
    env.save_config(audit=cfg)
    env.rt = env.runtime(session=SESSION)


def start_at(env, seconds, *extra, skill="demo"):
    env.clock.at = START + timedelta(seconds=seconds)
    return env.start(*extra, skill=skill)["run_id"]


def finish_runs(env, seconds_by_run):
    for run_id, seconds in seconds_by_run.items():
        env.clock.at = START + timedelta(seconds=seconds)
        env.neon("finish", "--run", run_id)


def test_audit_counts_skill_calls_slash_commands_and_reads(env):
    audit_env(env)
    outer = start_at(env, 5)  # the demo run started right after its Skill call
    debug = start_at(env, 105, skill="systematic-debugging")
    env.plan(["ok"])  # the hierarchical actor opens the run's conversation on its confirming row (AC-001)
    env.neon("call", "--run", debug, "--step", "parent-confirm-route", "--actor", "debug-parent-orchestrator")
    write_session(env, [
        user("please run demo", 0),
        tool("Skill", {"skill": "demo"}, 1),
        read("demo", 10),                       # excluded: inside the open demo run
        read("inner", 20),                      # counted: an inner skill read with no start line of its own
        user("<command-name>/demo</command-name>\n<command-message>demo</command-message>", 50),  # no run
        tool("Skill", {"skill": "systematic-debugging"}, 100),
        read("demo", 200),                      # excluded (open run of demo)
        tool("Skill", {"skill": "unrelated-skill"}, 210),
    ], actors=[
        ("debug-parent-orchestrator", [read("inner", 150)]),  # excluded: actor read inside its open parent run
        ("reviewer", [read("inner", 160)]),                     # not read at all (not a hierarchical actor)
    ])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and out["verdict"] == "fail"
    assert out["invocations"] == 7 and out["counted"] == 4
    rules = sorted(e["rule"] for e in out["excluded"])
    assert rules == ["같은 스킬의 열린 실행 안의 읽기", "같은 스킬의 열린 실행 안의 읽기", "열린 부모 실행 안의 주체 읽기"]
    failures = "\n".join(out["failures"])
    assert "read inner (root): 실행 기록이 없음" in failures
    assert "slash demo (root): 실행 기록이 없음" in failures
    assert len(out["failures"]) == 2
    assert {m["run_id"] for m in out["matched"]} >= {outer}


def test_audit_exclusions_for_a_later_edit_or_management_skill(env):
    audit_env(env)
    write_session(env, [
        user("fix the demo skill text", 0),
        read("demo", 1),
        tool("Edit", {"file_path": "/repo/.claude/skills/demo/SKILL.md", "old_string": "a", "new_string": "b"}, 2),
        read("inner", 3),
        tool("Skill", {"skill": "reflect"}, 4),
    ])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and out["counted"] == 0 and len(out["excluded"]) == 2
    assert {e["rule"] for e in out["excluded"]} == {"뒤이어 그 SKILL.md를 고치거나 관리 스킬을 돌림"}


def test_audit_catches_a_false_mode_basis(env):
    audit_env(env)
    lying = start_at(env, 5, "--owner", "claude", "--owner-quote", "Claude로만 해")
    honest = start_at(env, 65, "--owner", "claude", "--owner-quote", "Claude로 해줘", "--owner-turn", "2")
    fake_block = start_at(env, 125)
    record = json.loads((Path(env.overrides["state_dir"]) / "runs" / fake_block / "run.json").read_text())
    record["mode"] = {"mode": "claude", "kind": "block", "reason": "Neon 차단(사용량 한도)"}
    (Path(env.overrides["state_dir"]) / "runs" / fake_block / "run.json").write_text(json.dumps(record))
    write_session(env, [
        user("start", 0), tool("Skill", {"skill": "demo"}, 1),
        user("이번엔 Claude로 해줘", 60), tool("Skill", {"skill": "demo"}, 61),
        tool("Skill", {"skill": "demo"}, 121),
    ])
    code, out = env.neon("audit", "--session", SESSION)
    failures = "\n".join(out["failures"])
    assert f"run {lying}" in failures and "소유자 지정 근거" in failures
    assert f"run {honest}" not in failures
    assert f"run {fake_block}" in failures and "차단 근거" in failures
    env.clock.advance(minutes=1)
    add_block(env.rt, "사용량 한도", {})  # a block written later does not make the earlier claim true
    assert f"run {fake_block}" in "\n".join(env.neon("audit", "--session", SESSION)[1]["failures"])


def test_audit_checks_an_unreadable_block_store_basis(env):
    from neon_mode.audit import check_basis
    from neon_mode.store import block_dir
    store = block_dir(env.rt) / "failures.jsonl"
    store.parent.mkdir(parents=True)
    store.write_text("{not json\n")
    run_id = env.start()["run_id"]
    run = env.run(run_id)
    assert run["mode"]["kind"] == "block-unreadable"
    assert check_basis(env.rt, run, [run], []) == ""  # still unreadable
    store.write_text("")  # repaired since: other content, readable now
    assert check_basis(env.rt, run, [run], []) == ""
    store.write_text("{not json\n")
    assert check_basis(env.rt, dict(run, first_lines=[]), [run], []).startswith("차단 기록을 읽지 못함 근거")
    # a claim whose recorded store content reads fine now: it was never unreadable
    store.write_text("")
    forged = dict(run, mode=dict(run["mode"], store_fingerprint=hashlib.sha256(b"").hexdigest()))
    assert "지금은 읽힘" in check_basis(env.rt, forged, [forged], [])


def test_audit_closes_an_unfinished_run_at_the_session_end(env):
    audit_env(env)
    start_at(env, 5)  # never finished
    write_session(env, [tool("Skill", {"skill": "demo"}, 1), read("demo", 3000), user("bye", 3600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and out["excluded"][0]["rule"] == "같은 스킬의 열린 실행 안의 읽기"


def test_audit_counts_a_read_after_a_finished_run(env):
    audit_env(env)
    run_id = start_at(env, 5, "--owner", "claude", "--owner-quote", "go")
    env.clock.at = START + timedelta(seconds=60)
    env.neon("finish", "--run", run_id)
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 1), read("demo", 300)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and "read demo (root): 실행 기록이 없음" in out["failures"][0]


def test_audit_accepts_the_confirm_row_and_flags_its_absence(env):
    audit_env(env)
    env.clock.at = START + timedelta(seconds=5)
    actor_run(env, "systematic-debugging", "parent-confirm-route", "debug-parent-orchestrator")
    write_session(env, [user("debug this", 0), tool("Skill", {"skill": "systematic-debugging"}, 1), user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and out["verdict"] == "pass", out
    env.clock.at = START + timedelta(seconds=65)
    missing, _ = actor_run(env, "systematic-debugging", "draft", "debug-parent-orchestrator")
    write_session(env, [user("debug this", 0), tool("Skill", {"skill": "systematic-debugging"}, 1),
                        tool("Skill", {"skill": "systematic-debugging"}, 61), user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and out["verdict"] == "fail"
    assert out["failures"] == [f"run {missing} (systematic-debugging): route-tier has no Neon call and the "
                               "hierarchical actor debug-parent-orchestrator has none on parent-confirm-route (AC-001)"]


# --- one invocation, one run (Codex review round 1 #4) ---------------------------------------------------------------

def test_a_run_started_in_the_same_second_after_its_skill_call_is_matched(env):
    audit_env(env)
    run_id = start_at(env, 0.9, "--owner", "claude", "--owner-quote", "go")
    assert env.run(run_id)["created"].startswith("2026-11-25T10:00:00.9")
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 0.1), user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and out["verdict"] == "pass", out


def test_one_invocation_with_two_run_starts_fails(env):
    audit_env(env)
    first = start_at(env, 5, "--owner", "claude", "--owner-quote", "go")
    second = start_at(env, 6, "--owner", "claude", "--owner-quote", "go")
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 1), user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and out["verdict"] == "fail"
    assert out["failures"] == [f"run {second} (demo): 이 실행을 연 스킬 호출이 없음"]
    assert [m["run_id"] for m in out["matched"]] == [first]


def test_two_invocations_with_one_run_start_still_fail(env):
    audit_env(env)
    start_at(env, 5, "--owner", "claude", "--owner-quote", "go")
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 1), tool("Skill", {"skill": "demo"}, 7),
                        user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and len(out["failures"]) == 1 and "skill demo (root): 실행 기록이 없음" in out["failures"][0]


def test_an_inner_run_opened_by_the_actors_excluded_read_is_not_an_extra_run(env):
    audit_env(env)
    env.clock.at = START + timedelta(seconds=5)
    outer, _ = actor_run(env, "systematic-debugging", "parent-confirm-route", "debug-parent-orchestrator")
    inner = start_at(env, 160, "--parent", outer, skill="inner")
    write_session(env, [user("debug this", 0), tool("Skill", {"skill": "systematic-debugging"}, 1), user("ok", 600)],
                  actors=[("debug-parent-orchestrator", [read("inner", 150)])])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and out["verdict"] == "pass", out
    assert {m["run_id"] for m in out["matched"]} == {outer, inner}


def test_an_inner_run_started_before_its_skill_was_read_is_matched_and_a_duplicate_start_fails(env):
    audit_env(env)
    outer = start_at(env, 5, "--owner", "claude", "--owner-quote", "go")
    inner = start_at(env, 20, "--parent", outer, skill="inner")
    lines = [user("go", 0), tool("Skill", {"skill": "demo"}, 1), read("inner", 25), read("inner", 30), user("ok", 600)]
    write_session(env, lines)
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and {m["run_id"] for m in out["matched"]} == {outer, inner}, out
    later = start_at(env, 40, "--parent", outer, skill="inner")  # a duplicate after the read
    write_session(env, [x for x in lines if x != read("inner", 30)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and out["failures"] == [f"run {later} (inner): 이 실행을 연 스킬 호출이 없음"], out


def test_a_second_read_does_not_claim_a_duplicate_start_made_before_it(env):
    audit_env(env)
    outer = start_at(env, 5, "--owner", "claude", "--owner-quote", "go")
    inner = start_at(env, 20, "--parent", outer, skill="inner")
    duplicate = start_at(env, 22, "--parent", outer, skill="inner")
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 1), read("inner", 25), read("inner", 30),
                        user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and len(out["failures"]) == 1 and "이 실행을 연 스킬 호출이 없음" in out["failures"][0]
    assert {m["run_id"] for m in out["matched"]} in ({outer, inner}, {outer, duplicate})


def test_a_read_inside_the_open_run_does_not_claim_a_plain_duplicate_start_made_before_it(env):
    audit_env(env)
    start_at(env, 5, "--owner", "claude", "--owner-quote", "go")
    duplicate = start_at(env, 6, "--owner", "claude", "--owner-quote", "go")
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 1), read("demo", 10), user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and out["failures"] == [f"run {duplicate} (demo): 이 실행을 연 스킬 호출이 없음"], out


# starts: (seconds, skill, index of the --parent run); finish: {run index: seconds}; calls: of the last start's skill
@pytest.mark.parametrize("starts, finish, calls, unmatched", [
    # A: a plain duplicate beside an inner run claimed by its Skill call
    ([(5, "demo", None), (20, "inner", 0), (22, "inner", None)], {}, [("skill", 18), ("read", 25)], 2),
    # A2: --parent forgotten, the run left open and started again with --parent
    ([(5, "demo", None), (20, "inner", None), (22, "inner", 0)], {}, [("skill", 18), ("read", 25)], 2),
    # A3: the same, opened by reading SKILL.md
    ([(5, "demo", None), (20, "inner", None), (22, "inner", 0)], {}, [("read", 18), ("read", 25)], 2),
    # B, B2: the claimed run finished before the read
    ([(5, "demo", None), (6, "demo", None)], {0: 20}, [("read", 25)], 1),
    ([(5, "demo", None), (6, "demo", None)], {0: 20}, [("read", 10), ("read", 25)], 1),
    # G: the newest of two inner runs is claimed, then finished
    ([(5, "demo", None), (20, "inner", 0), (22, "inner", 0)], {2: 30}, [("read", 25), ("read", 45)], 1),
    # H: the Skill call's inner run finished before the one read
    ([(5, "demo", None), (20, "inner", 0), (22, "inner", 0)], {1: 30}, [("skill", 18), ("read", 45)], 2),
], ids=["A", "A2", "A3", "B", "B2", "G", "H"])
def test_a_read_does_not_claim_a_start_that_overlaps_a_claimed_run_of_the_skill(env, starts, finish, calls, unmatched):
    audit_env(env)
    ids = []
    for seconds, skill, parent in starts:
        extra = ("--owner", "claude", "--owner-quote", "go") if parent is None else ("--parent", ids[parent])
        ids.append(start_at(env, seconds, *extra, skill=skill))
    finish_runs(env, {ids[index]: seconds for index, seconds in finish.items()})
    skill = starts[-1][1]
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 1)]
                  + [tool("Skill", {"skill": skill}, t) if kind == "skill" else read(skill, t) for kind, t in calls]
                  + [user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1, out
    assert out["failures"] == [f"run {ids[unmatched]} ({skill}): 이 실행을 연 스킬 호출이 없음"], out


def test_sequential_inner_runs_started_before_their_reads_are_matched(env):
    audit_env(env)
    outer = start_at(env, 5, "--owner", "claude", "--owner-quote", "go")
    first = start_at(env, 20, "--parent", outer, skill="inner")
    finish_runs(env, {first: 30})
    second = start_at(env, 30, "--parent", outer, skill="inner")  # in the second the first one finished
    write_session(env, [user("go", 0), tool("Skill", {"skill": "demo"}, 1), read("inner", 25), read("inner", 45),
                        user("ok", 600)])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and {m["run_id"] for m in out["matched"]} == {outer, first, second}, out


def test_a_run_opened_by_a_read_the_session_later_excludes_is_not_an_extra_run(env):
    """The read that opened the run is not counted once the session ends with reflect; the run is still its run."""
    audit_env(env)
    run_id = start_at(env, 5, "--owner", "claude", "--owner-quote", "go")
    lines = [user("go", 0), read("demo", 1), tool("Skill", {"skill": "reflect"}, 600), user("ok", 700)]
    write_session(env, lines)
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and out["counted"] == 0 and [m["run_id"] for m in out["matched"]] == [run_id], out
    extra = start_at(env, 50, "--owner", "claude", "--owner-quote", "go")  # a second start on the same read
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and out["failures"] == [f"run {extra} (demo): 이 실행을 연 스킬 호출이 없음"]


def test_an_actors_inner_run_of_the_same_skill_is_not_an_extra_run_but_a_plain_second_start_is(env):
    audit_env(env)
    outer = start_at(env, 5, skill="systematic-debugging")
    env.clock.at = START + timedelta(seconds=160)
    inner, _ = actor_run(env, "systematic-debugging", "parent-confirm-route", "debug-parent-orchestrator",
                         "--parent", outer)
    write_session(env, [user("debug this", 0), tool("Skill", {"skill": "systematic-debugging"}, 1),
                        user("ok", 600)],
                  actors=[("debug-parent-orchestrator", [read("systematic-debugging", 150)])])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 0 and {m["run_id"] for m in out["matched"]} == {outer, inner}, out
    # a prompt-building read inside the open run does not excuse a second start without --parent
    audit_again = start_at(env, 200, "--owner", "claude", "--owner-quote", "debug this", skill="systematic-debugging")
    write_session(env, [user("debug this", 0), tool("Skill", {"skill": "systematic-debugging"}, 1),
                        read("systematic-debugging", 190), user("ok", 600)],
                  actors=[("debug-parent-orchestrator", [read("systematic-debugging", 150)])])
    code, out = env.neon("audit", "--session", SESSION)
    assert code == 1 and f"run {audit_again} (systematic-debugging): 이 실행을 연 스킬 호출이 없음" in out["failures"]
