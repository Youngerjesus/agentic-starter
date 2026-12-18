"""`neon finish` on inner runs (`--parent`), on where a fallback's exemption starts, and on missing evidence files."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from test_completion import CHANGED, REPLY, call, finish, ready_run

from neon_mode import REPO
from neon_mode.store import add_block

NO_FINAL = "no final step of demo"
OUTER_WRITES = "- synthesis | not-reached: the outer run writes it\n"
MIDDLE = "- draft | not-reached: skipped\n"


def record_path(env, run_id) -> Path:
    return Path(env.overrides["state_dir"]) / "runs" / run_id / "run.json"


def rewrite(env, run_id, **fields):
    record_path(env, run_id).write_text(json.dumps({**env.run(run_id), **fields}))


def review(env, run_id):
    env.neon("note", "--run", run_id, "--review", env.file("r.md", "ok"))


def inner_with_draft(env):
    """(outer, inner, the inner's draft call): everything is in order for the inner run but its final step."""
    outer = env.start()["run_id"]
    inner = env.start("--parent", outer)["run_id"]
    out = call(env, inner, "draft")
    review(env, inner)
    return outer, inner, out


def finish_inner(env, inner, out, lines=OUTER_WRITES):
    return finish(env, inner, out["conversation_id"], out["response_file"], lines)


def finish_after_own_final(env, inner):
    """The refused inner run's way to finish: its own final call."""
    last = call(env, inner, "synthesis")
    assert last["state"] == "done"
    return finish_inner(env, inner, last, "")


# --- which outer run lets an inner run leave the final step ---------------------------------------------------------------

def test_an_open_outer_run_in_neon_mode_lets_the_inner_run_leave_the_final_step(env):
    _, inner, out = inner_with_draft(env)
    assert finish_inner(env, inner, out)[0] == 0


@pytest.mark.parametrize("change", [
    {"status": "finished"}, {"status": "abandoned"}, {"session_id": "S2"}, {"skill": "inner"},
    {"effective_mode": "claude"}, {"mode": {"mode": "claude", "kind": "owner", "reason": "x"}},
    {"mode": None}, {"created": "2026-11-25T10:00:01+09:00"}, {"created": "yesterday"},
])
def test_any_other_outer_run_does_not(env, change):
    outer, inner, out = inner_with_draft(env)
    rewrite(env, outer, **change)
    code, result, problems = finish_inner(env, inner, out)
    assert code == 1 and NO_FINAL in problems and len(result["problems"]) == 1
    code, result, _ = finish_after_own_final(env, inner)
    assert code == 0, result


def test_a_run_under_a_finished_outer_run_with_no_neon_call_is_refused(env):
    outer, out = ready_run(env)
    assert finish(env, outer, out["conversation_id"], out["response_file"])[0] == 0
    inner = env.start("--parent", outer)["run_id"]
    table = env.file("t.md", MIDDLE + OUTER_WRITES)
    code, result = env.neon("finish", "--run", inner, "--sources", table)
    assert code == 1 and NO_FINAL in "\n".join(result["problems"])


def test_an_inner_run_with_no_neon_call_is_refused_under_an_open_outer_run_too(env):
    inner = env.start("--parent", env.start()["run_id"])["run_id"]
    code, result = env.neon("finish", "--run", inner, "--sources", env.file("t.md", MIDDLE + OUTER_WRITES))
    assert code == 1 and NO_FINAL in "\n".join(result["problems"])


@pytest.mark.parametrize("content", [None, "{not json", "[]", "{}"])
def test_a_missing_or_corrupt_outer_record_does_not_count(env, content):
    outer, inner, out = inner_with_draft(env)
    path = record_path(env, outer)
    path.unlink() if content is None else path.write_text(content)
    code, _, problems = finish_inner(env, inner, out)
    assert code == 1 and NO_FINAL in problems
    assert finish_after_own_final(env, inner)[0] == 0


def test_a_run_that_is_its_own_parent_is_refused(env):
    run_id, out = ready_run(env, steps=("draft",))
    rewrite(env, run_id, parent=run_id)
    code, _, problems = finish_inner(env, run_id, out)
    assert code == 1 and NO_FINAL in problems
    assert finish_after_own_final(env, run_id)[0] == 0


def test_runs_that_are_each_others_parents_are_refused(env):
    outer, inner, out = inner_with_draft(env)
    rewrite(env, outer, parent=inner)
    code, _, problems = finish_inner(env, inner, out)
    assert code == 1 and NO_FINAL in problems
    assert finish_after_own_final(env, inner)[0] == 0


def test_an_inner_run_whose_outer_run_fell_back_finishes_with_its_own_final_call_or_fallback(env):
    for plan, state in ((["ok", "fail", "fail", "ok"], "done"), (["ok"] + ["fail"] * 4, "fallback")):
        env.log.unlink(missing_ok=True)  # the fake agy's plan starts over
        env.plan(plan)
        outer, inner, out = inner_with_draft(env)
        assert call(env, outer, "synthesis")["state"] == "fallback"
        assert NO_FINAL in finish_inner(env, inner, out)[2]
        last = call(env, inner, "synthesis")
        assert last["state"] == state
        output = last["response_file"] if state == "done" else None
        assert finish(env, inner, out["conversation_id"], output)[0] == 0


def test_an_inner_run_finishes_when_a_block_made_its_outer_run_fall_back(env):
    outer, inner, out = inner_with_draft(env)
    add_block(env.rt, "사용량 한도", {})
    assert call(env, outer, "synthesis")["state"] == "fallback"
    assert NO_FINAL in finish_inner(env, inner, out)[2]
    assert call(env, inner, "synthesis")["state"] == "fallback"
    assert finish(env, inner, out["conversation_id"], None)[0] == 0


# --- an inner run's fallback or block is not its outer run's -------------------------------------------------------------

def test_an_inner_fallback_does_not_stand_for_the_outer_runs_final_step(env):
    for step in ("draft", "synthesis"):
        env.log.unlink(missing_ok=True)
        env.plan(["fail", "fail", REPLY])
        outer = env.start()["run_id"]
        inner = env.start("--parent", outer)["run_id"]
        assert call(env, inner, step)["state"] == "fallback"
        assert env.run(outer)["effective_mode"] == "neon"
        code, result = env.neon("finish", "--run", outer)
        assert code == 1 and NO_FINAL in "\n".join(result["problems"])
        last = call(env, outer, "synthesis")
        review(env, outer)
        lines = MIDDLE if step == "synthesis" else ""  # the inner run's draft call is a fallback: covered
        code, _, problems = finish(env, outer, last["conversation_id"], last["response_file"], lines)
        assert code == 0, problems


def test_an_inner_runs_done_final_call_is_not_the_outer_runs(env):
    other = {"do": "ok", "response": "the inner run's text"}
    env.plan([REPLY, other, REPLY, other])
    outer = env.start()["run_id"]
    first = call(env, outer, "draft")
    inner = env.start("--parent", outer)["run_id"]
    from_inner = call(env, inner, "synthesis")
    review(env, outer)
    _, _, problems = finish(env, outer, first["conversation_id"], from_inner["response_file"])
    assert NO_FINAL in problems and "is not the last Neon reply verbatim" in problems
    last = call(env, outer, "synthesis")
    call(env, inner, "synthesis")  # a later reply of the inner run is not the one compared either
    code, _, problems = finish(env, outer, first["conversation_id"], last["response_file"])
    assert code == 0, problems


def test_an_outer_run_without_a_call_of_its_own_gets_no_credit_from_a_finished_inner_run(env):
    outer = env.start()["run_id"]
    inner = env.start("--parent", outer)["run_id"]
    out = call(env, inner, "synthesis")
    review(env, inner)
    assert finish(env, inner, out["conversation_id"], out["response_file"], MIDDLE)[0] == 0
    code, _, problems = finish(env, outer, out["conversation_id"], out["response_file"], MIDDLE)
    assert code == 1 and NO_FINAL in problems


def test_an_inner_fallback_or_block_does_not_exempt_other_outer_steps(env):
    more_steps(env)
    env.plan(["fail", "fail", REPLY])
    outer = env.start()["run_id"]
    assert call(env, env.start("--parent", outer)["run_id"], "draft")["state"] == "fallback"
    last = call(env, outer, "synthesis")
    add_block(env.rt, "사용량 한도", {})
    assert env.start("--parent", outer)["mode"] == "claude"
    review(env, outer)
    code, _, problems = finish(env, outer, last["conversation_id"], last["response_file"])
    assert code == 1 and "without a Neon call: m1, m2." in problems
    assert finish(env, outer, last["conversation_id"], last["response_file"],
                  "- m1 | not-reached: the inner run fell back\n- m2 | not-reached: the inner run fell back\n")[0] == 0


# --- where the run's own fallback starts to exempt ---------------------------------------------------------------------

def more_steps(env):
    """demo: draft, m1, m2, synthesis."""
    path = env.steps / "demo.yaml"
    data = yaml.safe_load(path.read_text())
    data["sections"][1:1] = [{"id": s, "class": "main_author", "output": s, "step": s, "references": []}
                             for s in ("m1", "m2")]
    path.write_text(yaml.safe_dump(data))


def test_a_fallback_on_a_step_called_again_does_not_exempt_the_steps_skipped_before_it(env):
    more_steps(env)
    env.plan(["ok", "ok", "fail", "fail"])
    run_id = env.start()["run_id"]
    call(env, run_id, "draft")
    out = call(env, run_id, "m2")
    assert call(env, run_id, "draft")["state"] == "fallback"
    review(env, run_id)
    code, _, problems = finish(env, run_id, out["conversation_id"], None)
    assert code == 1 and "without a Neon call: m1." in problems
    assert finish(env, run_id, out["conversation_id"], None, "- m1 | not-reached: no need\n")[0] == 0


def test_a_fallback_on_an_early_step_exempts_every_later_one(env):
    more_steps(env)
    env.plan(["ok", "fail", "fail"])
    run_id = env.start()["run_id"]
    out = call(env, run_id, "draft")
    assert call(env, run_id, "m1")["state"] == "fallback"
    review(env, run_id)
    assert finish(env, run_id, out["conversation_id"], None)[0] == 0


def test_debugging_lists_its_final_step_last():
    path = REPO / ".claude/skills/neon-mode/steps/systematic-debugging.yaml"
    assert [s["step"] for s in yaml.safe_load(path.read_text())["sections"] if "step" in s][-1] == "final-response"


# --- missing files and repeated lines ------------------------------------------------------------------------------------

def test_a_second_not_reached_line_for_a_step_is_refused(env):
    run_id, out = ready_run(env, steps=("synthesis",))
    code, result, problems = finish(env, run_id, out["conversation_id"], out["response_file"], MIDDLE * 2)
    assert code == 1 and "draft already has a not-reached line" in problems and len(result["problems"]) == 1
    assert finish(env, run_id, out["conversation_id"], out["response_file"], MIDDLE)[0] == 0


def test_a_missing_last_reply_file_is_a_problem_even_with_a_fidelity_review(env):
    run_id, out = ready_run(env)
    env.neon("note", "--run", run_id, "--review", env.file("f.md", "FIDELITY: pass\n"))
    output, reply = env.file("o.md", CHANGED), Path(out["response_file"])
    kept = reply.read_text()
    reply.unlink()
    code, _, problems = finish(env, run_id, out["conversation_id"], output)
    assert code == 1 and "the last Neon reply" in problems and "cannot be read" in problems
    reply.write_text(kept)
    assert finish(env, run_id, out["conversation_id"], output)[0] == 0


def test_a_missing_saved_review_finding_is_a_problem(env):
    env.plan([REPLY, REPLY])
    run_id = env.start()["run_id"]
    call(env, run_id, "draft")
    out = call(env, run_id, "synthesis", "--material", f"review-finding:{env.file('finding.md', 'thin')}")
    env.neon("note", "--run", run_id, "--review", env.file("f.md", "FIDELITY: pass\n"))
    saved = Path(env.run(run_id)["calls"][1]["materials"][0]["saved"])
    kept = saved.read_text()
    saved.unlink()
    output = env.file("o.md", CHANGED)
    code, _, problems = finish(env, run_id, out["conversation_id"], output)
    assert code == 1 and f"{saved}, cannot be read" in problems
    saved.write_text(kept)
    assert finish(env, run_id, out["conversation_id"], output)[0] == 0
