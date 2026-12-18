"""`neon finish`: a final step is called, every other main-author step is called or said not reached, and the final
text keeps Neon's meaning (`--output`, fidelity review)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml

from neon_mode.runs import cost_line, main_author_line
from neon_mode.store import add_block

REPLY = {"do": "ok", "response": "Recommend A, only if the check passes.\n\nOtherwise investigate."}
CHANGED = "We recommend A."


def call(env, run_id, step, *more):
    return env.neon("call", "--run", run_id, "--step", step, *more)[1]


def ready_run(env, steps=("draft", "synthesis"), plan=(REPLY, REPLY)):
    """A run whose steps are called and which has an ordinary review on record."""
    env.plan(list(plan))
    run_id = env.start()["run_id"]
    for step in steps:
        out = call(env, run_id, step)
    env.neon("note", "--run", run_id, "--review", env.file("early-review.md", "no findings"))
    return run_id, out


def finish(env, run_id, conversation, output, lines=""):
    table = env.file("table.md", f"- x | source: Neon({conversation}, 1)\n{lines}")
    extra = ["--output", output] if output else []
    code, result = env.neon("finish", "--run", run_id, "--sources", table, *extra)
    return code, result, "\n".join(result.get("problems", []))


# --- rule 1: a final step --------------------------------------------------------------------------------------------

def test_a_run_without_a_final_step_call_is_refused_until_it_is_called(env):
    run_id, out = ready_run(env, steps=("draft",))
    code, result, problems = finish(env, run_id, out["conversation_id"], out["response_file"],
                                    "- synthesis | not-reached: Claude wrote it\n")
    assert code == 1 and "no final step of demo (synthesis) has a Neon call" in problems
    assert len(result["problems"]) == 1
    last = call(env, run_id, "synthesis")
    code, result, _ = finish(env, run_id, out["conversation_id"], last["response_file"])
    assert code == 0 and result["state"] == "finished", result


def test_a_neon_run_with_no_call_at_all_is_refused(env):
    run_id = env.start()["run_id"]
    code, result = env.neon("finish", "--run", run_id)
    assert code == 1 and "no final step of demo" in "\n".join(result["problems"])


def test_a_failed_call_on_the_final_step_does_not_count(env):
    run_id, out = ready_run(env, steps=("draft",))
    env.save_config(first_message_max_bytes=10)
    env.rt = env.runtime()
    assert call(env, run_id, "synthesis")["state"] == "failed"
    code, _, problems = finish(env, run_id, out["conversation_id"], out["response_file"])
    assert code == 1 and "no final step" in problems and "without a Neon call: synthesis" in problems
    _, _, problems = finish(env, run_id, out["conversation_id"], out["response_file"],
                            "- synthesis | not-reached: it failed\n")
    assert "synthesis was called in this run" in problems


@pytest.mark.parametrize("end", ["question", "request"])
def test_a_final_step_whose_latest_call_asked_for_more_does_not_count(env, end):
    asked = {"do": "ok", "response": "Read the current design first.", "end": end}
    run_id, out = ready_run(env, plan=(REPLY, REPLY, asked, REPLY), steps=("draft", "synthesis", "synthesis"))
    code, _, problems = finish(env, run_id, out["conversation_id"], out["response_file"])
    assert code == 1 and "ended `NEON-END: result`" in problems and "not the last Neon reply verbatim" in problems
    last = call(env, run_id, "synthesis")
    assert finish(env, run_id, out["conversation_id"], last["response_file"])[0] == 0


def test_an_early_gate_result_does_not_count_once_a_later_final_step_asked_for_more(env):
    steps_file = env.steps / "demo.yaml"
    data = yaml.safe_load(steps_file.read_text())
    steps_file.write_text(yaml.safe_dump({**data, "final_steps": ["draft", "synthesis"]}))
    asked = {"do": "ok", "response": "Read the current design first.", "end": "request"}
    run_id, out = ready_run(env, plan=(REPLY, asked, REPLY))
    gate_reply = env.file("o.md", REPLY["response"])
    code, _, problems = finish(env, run_id, out["conversation_id"], gate_reply)
    assert code == 1 and "no final step" in problems
    last = call(env, run_id, "synthesis")
    assert finish(env, run_id, out["conversation_id"], last["response_file"])[0] == 0


def test_a_question_on_another_step_after_the_final_one_leaves_the_final_reply_the_one_compared(env):
    asked = {"do": "ok", "response": "Which one?", "end": "question"}
    run_id, out = ready_run(env, plan=(REPLY, asked), steps=("synthesis", "draft"))
    assert finish(env, run_id, out["conversation_id"], out["response_file"])[0] == 1
    assert finish(env, run_id, out["conversation_id"], env.file("o.md", REPLY["response"]))[0] == 0


# --- rule 2: not-reached lines ---------------------------------------------------------------------------------------

def test_an_uncalled_step_needs_a_not_reached_line_which_is_stored_and_printed(env):
    run_id, out = ready_run(env, steps=("synthesis",))
    code, result, problems = finish(env, run_id, out["conversation_id"], out["response_file"])
    assert code == 1 and "main_author steps without a Neon call: draft." in problems and len(result["problems"]) == 1
    code, result, _ = finish(env, run_id, out["conversation_id"], out["response_file"],
                             "- draft | not-reached: the owner gave a draft (source: chat)\n")
    expected = [{"step": "draft", "reason": "the owner gave a draft (source: chat)"}]
    assert code == 0 and result["not_reached"] == expected and env.run(run_id)["not_reached"] == expected


@pytest.mark.parametrize("line, problem", [
    ("- draft | not-reached: skipped", "draft was called in this run"),
    ("- nothing | not-reached: skipped", "'nothing' is not a main_author step of demo"),
    ("- s3 | not-reached: skipped", "'s3' is not a main_author step of demo"),
    ("- draft | not-reached:", "a not-reached line is"),
    ("draft | not-reached: skipped", "a not-reached line is"),
])
def test_a_wrong_not_reached_line_is_refused(env, line, problem):
    run_id, out = ready_run(env)
    code, _, problems = finish(env, run_id, out["conversation_id"], out["response_file"], line + "\n")
    assert code == 1 and problem in problems


def test_steps_from_the_fallback_on_are_exempt_and_earlier_ones_are_not(env):
    env.plan(["ok", "fail", "fail"])
    run_id = env.start()["run_id"]
    assert call(env, run_id, "draft")["state"] == "done"
    assert call(env, run_id, "synthesis")["state"] == "fallback"
    env.neon("note", "--run", run_id, "--review", env.file("r.md", "ok"))
    table = env.file("t.md", "- all | source: Root 추가(claude-only: Neon failed)\n")
    assert env.neon("finish", "--run", run_id, "--sources", table)[0] == 0  # a fallen-back run needs no --output
    env.plan(["fail"] * 9)
    skipped = env.start()["run_id"]
    assert call(env, skipped, "synthesis")["state"] == "fallback"
    env.neon("note", "--run", skipped, "--review", env.file("r.md", "ok"))
    code, result = env.neon("finish", "--run", skipped, "--sources", table)
    assert code == 1 and "without a Neon call: draft." in "\n".join(result["problems"])


def test_an_inner_run_of_the_same_skill_covers_the_outer_runs_steps_and_needs_no_final_step(env):
    outer = env.start()["run_id"]
    inner = env.start("--parent", outer)["run_id"]
    first = call(env, inner, "draft")
    env.neon("note", "--run", inner, "--review", env.file("r.md", "ok"))
    code, _, problems = finish(env, inner, first["conversation_id"], first["response_file"],
                               "- synthesis | not-reached: the outer run writes it\n")
    assert code == 0, problems
    last = call(env, outer, "synthesis")
    env.neon("note", "--run", outer, "--review", env.file("r.md", "ok"))
    code, _, problems = finish(env, outer, last["conversation_id"], last["response_file"],
                               "- draft | not-reached: wrong, the inner run called it\n")
    assert code == 1 and "draft was called in this run" in problems
    assert finish(env, outer, last["conversation_id"], last["response_file"])[0] == 0


def test_an_inner_run_of_another_skill_covers_nothing(env):
    outer = env.start()["run_id"]
    inner = env.start("--parent", outer, skill="inner")["run_id"]
    call(env, inner, "synthesis")
    code, result = env.neon("finish", "--run", outer)
    assert code == 1 and "no final step of demo" in "\n".join(result["problems"])
    code, result = env.neon("finish", "--run", inner)
    assert "without a Neon call: draft." in "\n".join(result["problems"])


def test_claude_mode_runs_need_no_steps_and_no_output(env):
    owner = env.start("--owner", "claude", "--owner-quote", "Claude로")["run_id"]
    assert env.neon("finish", "--run", owner)[0] == 0
    add_block(env.rt, "사용량 한도", {})
    assert env.neon("finish", "--run", env.start()["run_id"])[0] == 0


# --- rule 3: --output ------------------------------------------------------------------------------------------------

def test_the_output_is_required_and_recorded(env):
    run_id, out = ready_run(env)
    code, result, problems = finish(env, run_id, out["conversation_id"], None)
    assert code == 1 and "needs --output FILE" in problems and len(result["problems"]) == 1
    for name, text in (("empty.md", " \n"), ("missing.md", None)):
        path = env.file(name, text) if text else str(env.tmp / name)
        assert finish(env, run_id, out["conversation_id"], path)[0] == 1
    text = f"주 작성자: Neon high(대화 {out['conversation_id']})\n\n{REPLY['response']}\n"
    path = env.file("final.md", text)
    assert finish(env, run_id, out["conversation_id"], path)[0] == 0
    assert env.run(run_id)["output"] == {"file": str(Path(path).resolve()),
                                         "sha256": hashlib.sha256(text.encode()).hexdigest()}


def test_the_last_reply_counts_not_an_earlier_one(env):
    run_id, out = ready_run(env, plan=({"do": "ok", "response": "first thoughts"}, REPLY))
    code, _, problems = finish(env, run_id, out["conversation_id"], env.file("o.md", "first thoughts"))
    assert code == 1 and "is not the last Neon reply verbatim" in problems


def quoted_run(env, response=REPLY["response"]):
    """(run id, conversation, its report lines): a run that called only the final step."""
    run_id, out = ready_run(env, steps=("synthesis",), plan=({"do": "ok", "response": response},))
    run = env.run(run_id)
    return run_id, out["conversation_id"], [main_author_line(run), cost_line(run)]


SKIPPED = "- draft | not-reached: skipped\n"


def finish_text(env, run_id, conversation, text, rows=""):
    return finish(env, run_id, conversation, env.file("o.md", text), SKIPPED + rows)


def test_report_lines_around_the_reply_need_no_fidelity_review(env):
    run_id, conversation, (author, cost) = quoted_run(env)
    first, second = REPLY["response"].split("\n\n")
    row = f"- {first} | source: Neon({conversation}, 1)\n"
    text = f"{author}\n\n{first}\n{row}\n\n{second}  \nNEON-END: result\n\n{SKIPPED}{cost}\n"
    code, _, problems = finish_text(env, run_id, conversation, text, row)
    assert code == 0, problems


@pytest.mark.parametrize("extra", [
    "Switch today.", "주 작성자: Neon high. Switch today.", "주 작성자: Neon high(대화 switch-today)",
    "Neon 호출 1회, switch today", "NEON-END: switch", "NEON-END: result switch today", "{author} Switch today.",
    "- Switch today | source: Neon({conversation}, 1)", "Switch today | source: Neon({conversation}, 1)",
    "- only if the check passes. | source: Neon({conversation}, 1)", "- w | source: Root 추가(format: switch today)",
    "- draft | not-reached: switch today", "- synthesis | not-reached: switch today", "Otherwise investigate.",
])
def test_any_other_added_text_needs_a_fidelity_review(env, extra):
    run_id, conversation, (author, _) = quoted_run(env)
    extra = extra.format(conversation=conversation, author=author)
    rows = f"{extra}\n" if "| source:" in extra else ""  # a row being in the source table is not enough
    text = f"{extra}\n\n{REPLY['response']}\n"
    code, result, problems = finish_text(env, run_id, conversation, text, rows)
    assert code == 1 and "not the last Neon reply verbatim" in problems and len(result["problems"]) == 1
    env.neon("note", "--run", run_id, "--review", env.file("f.md", "FIDELITY: pass\n"))
    assert finish_text(env, run_id, conversation, text, rows)[0] == 0


@pytest.mark.parametrize("text", [
    "Recommend A, only if the check passes.\n", "Otherwise investigate.\n\nRecommend A, only if the check passes.\n",
    "> Recommend A, only if the check passes.\n\nOtherwise investigate.\n",
])
def test_a_shortened_reordered_or_quoted_reply_needs_a_fidelity_review(env, text):
    run_id, conversation, _ = quoted_run(env)
    assert finish_text(env, run_id, conversation, text)[0] == 1
    assert finish_text(env, run_id, conversation, REPLY["response"])[0] == 0


def test_a_reply_that_holds_lines_like_report_lines_is_compared_whole(env):
    response = ("  # A\n\n\n- A wins | source: Neon(c, 1)\n- draft | not-reached: skipped\nNEON-END: request\n"
                "주 작성자: Neon\n\n    indented\nlast")
    run_id, conversation, (author, _) = quoted_run(env, response)
    for lost in ("- A wins | source: Neon(c, 1)\n", "- draft | not-reached: skipped\n", "NEON-END: request\n",
                 "주 작성자: Neon\n"):
        assert finish_text(env, run_id, conversation, response.replace(lost, ""))[0] == 1
    text = f"{author}\n{SKIPPED}{response.strip()}\n"
    code, _, problems = finish_text(env, run_id, conversation, text)
    assert code == 0, problems


def test_a_reply_that_is_only_its_end_line_is_not_held_by_every_text(env):
    run_id, out = ready_run(env)
    Path(out["response_file"]).write_text("NEON-END: result\n")
    assert finish(env, run_id, out["conversation_id"], env.file("o.md", CHANGED))[0] == 1


def test_a_changed_output_needs_a_fidelity_review_after_the_last_call(env):
    run_id, out = ready_run(env)
    changed = env.file("o.md", CHANGED)
    code, result, problems = finish(env, run_id, out["conversation_id"], changed)
    assert code == 1 and "has no line `FIDELITY: pass`" in problems and len(result["problems"]) == 1
    env.neon("note", "--run", run_id, "--review", env.file("f1.md", "write FIDELITY: pass or FIDELITY: fail"))
    assert finish(env, run_id, out["conversation_id"], changed)[0] == 1
    env.neon("note", "--run", run_id, "--review", env.file("f2.md", "the condition is lost\nFIDELITY: fail\n"))
    code, _, problems = finish(env, run_id, out["conversation_id"], changed)
    assert code == 1 and "f2.md says `FIDELITY: fail`" in problems
    env.neon("note", "--run", run_id, "--review", env.file("f3.md", "each line compared\nFIDELITY: pass\n"))
    assert finish(env, run_id, out["conversation_id"], changed)[0] == 0


def test_a_fidelity_review_recorded_before_the_last_call_ended_does_not_count(env):
    env.plan([REPLY, REPLY])
    run_id = env.start()["run_id"]
    call(env, run_id, "draft")
    review = env.file("f.md", "FIDELITY: pass\n")
    env.neon("note", "--run", run_id, "--review", review)
    env.clock.advance(minutes=1)
    out = call(env, run_id, "synthesis")
    changed = env.file("o.md", CHANGED)
    code, _, problems = finish(env, run_id, out["conversation_id"], changed)
    assert code == 1 and "f.md was recorded before the last Neon call ended" in problems
    env.clock.advance(minutes=1)
    env.neon("note", "--run", run_id, "--review", env.file("g.md", "FIDELITY: pass\n"))
    assert finish(env, run_id, out["conversation_id"], changed)[0] == 0


def test_a_review_already_sent_to_neon_does_not_count_under_another_name(env):
    env.plan([REPLY, REPLY])
    run_id = env.start()["run_id"]
    call(env, run_id, "draft")
    sent = env.file("finding.md", "the draft is thin\nFIDELITY: pass\n")
    out = call(env, run_id, "synthesis", "--material", f"review-finding:{sent}")
    env.neon("note", "--run", run_id, "--review", env.file("copy.md", "the draft is thin\nFIDELITY: pass\n"))
    code, _, problems = finish(env, run_id, out["conversation_id"], env.file("o.md", CHANGED))
    assert code == 1 and "copy.md is a review-finding already sent to Neon" in problems


def test_a_review_file_changed_after_it_was_recorded_does_not_count(env):
    run_id, out = ready_run(env)
    env.file("early-review.md", "FIDELITY: pass\n")
    code, _, problems = finish(env, run_id, out["conversation_id"], env.file("o.md", CHANGED))
    assert code == 1 and "early-review.md changed after it was recorded" in problems
    (env.tmp / "early-review.md").unlink()
    assert "early-review.md cannot be read" in finish(env, run_id, out["conversation_id"], env.file("o.md", CHANGED))[2]
