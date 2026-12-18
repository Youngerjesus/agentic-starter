"""A usage-limit block is rechecked against the quota agy reports (owner 2026-12-04: a new sign-in stayed refused
for the rest of the 4-hour block). The quota answer is a seam (`Runtime.quota_left`): no agy is started here."""
from __future__ import annotations

import pytest

from neon_mode import quota
from neon_mode.store import add_block, block_records, block_state


def _rt(env, left, **settings):
    env.save_config(block_recheck={"enabled": True, "reasons": ["사용량 한도"], "group_prefix": "Gemini",
                                   "min_remaining_fraction": 0.05, "timeout_seconds": 20, **settings})
    asked = []

    def probe():
        asked.append(1)
        return left

    return env.runtime(quota_left=probe), asked


def test_quota_left_makes_a_usage_block_stale_and_keeps_the_record(env):
    rt, asked = _rt(env, 0.78)
    add_block(rt, "사용량 한도", {})
    state = block_state(rt)
    assert not state["blocked"] and "78%" in state["reason"] and state["rechecked"]["reason"] == "사용량 한도"
    assert len(block_records(rt)) == 1 and asked == [1]  # the record stays for the audit; one question per look


@pytest.mark.parametrize("left", [None, 0.0, 0.049])
def test_unknown_or_too_little_quota_keeps_the_block(env, left):
    rt, _ = _rt(env, left)
    add_block(rt, "사용량 한도", {})
    assert block_state(rt)["blocked"]


def test_the_threshold_itself_counts_as_left(env):
    rt, _ = _rt(env, 0.05)
    add_block(rt, "사용량 한도", {})
    assert not block_state(rt)["blocked"]


@pytest.mark.parametrize("reason", ["인증 실패", "모델 없음"])
def test_other_reasons_are_never_rechecked(env, reason):
    rt, asked = _rt(env, 1.0)
    add_block(rt, "사용량 한도", {})
    add_block(rt, reason, {})
    assert block_state(rt)["blocked"] and asked == []


def test_switched_off_or_no_block_asks_nothing(env):
    rt, asked = _rt(env, 1.0, enabled=False)
    assert not block_state(rt)["blocked"] and asked == []  # no block: no question
    add_block(rt, "사용량 한도", {})
    assert block_state(rt)["blocked"] and asked == []


def test_runtime_without_the_seam_keeps_the_block(env):
    _rt(env, 1.0)
    rt = env.runtime()
    add_block(rt, "사용량 한도", {})
    assert block_state(rt)["blocked"]


def _answer(*groups):
    return {"command": {"data": {"groups": [{"name": name, "buckets": [{"remaining_fraction": f} for f in left]}
                                            for name, left in groups]}}}


def test_remaining_fraction_is_the_smallest_bucket_of_the_model_group():
    answer = _answer(("Gemini Models", [0.94, 0.78]), ("Claude and GPT models", [0.0, 0.0]))
    assert quota.remaining_fraction(answer, "Gemini") == 0.78
    assert quota.remaining_fraction(_answer(("Gemini Models", [0.94, 0.0])), "Gemini") == 0.0


@pytest.mark.parametrize("answer", [{}, {"command": {"data": {"groups": []}}}, _answer(("Other", [1.0])),
                                    {"command": {"data": {"groups": [{"name": "Gemini", "buckets": [{}]}]}}}, None])
def test_an_answer_in_another_shape_is_unknown(answer):
    assert quota.remaining_fraction(answer, "Gemini") is None
