"""Check the model actually used and recognize provider quota failures."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any


QUOTA_MARKS = ("RESOURCE_EXHAUSTED", "quota reached", "code 429", '"error_code":429')

RATE_LIMIT = re.compile(r"""(?ix)
    (?<![a-z0-9]) (?: http (?: /[0-9.]+ )? (?: [ _-]? (?: error | status | code ) ){0,2}
                    | (?: error [ _-]? )? (?: status (?: [ _-]? code )? | code ) )
        ["']? \s* [:=(]? \s* 429 (?![0-9])
  | (?<![a-z0-9]) resource [ _] exhausted (?![a-z])
  | (?<![a-z]) rate [ _-]? limit
  | (?<![a-z]) too [ ] many [ ] requests (?![a-z])
  | (?<![a-z]) quota (?![a-z]) [ _-]* (?: has [ ] been [ ] | was [ ] | is [ ] )?
        (?: exceeded | exhausted | limit | reached ) (?![a-z])
  | (?<![a-z]) (?: exceed (?: s | ed | ing )? | exhausted | insufficient | out [ ] of ) (?![a-z])
        [^.\n]{0,40}? (?<![a-z]) quota (?![a-z])
""")


RATE_LIMIT_TEXT_CHARS = 300


def _error_texts(stdout: str) -> list[str]:
    """What agy says about a failure in a failed call's output: the value of the "error" field of an event, of its
    result and of its step, and a whole line that is no JSON. Nothing else of an event is taken (an answer, a search
    result or a step number next to the error is not agy's error), nor a JSON line that is no event, nor a last line
    that is no JSON and has no line end: a time limit cut it, so it is a piece of an event, the model's text
    included."""
    out = []
    lines = stdout.split("\n")
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            if number < len(lines):
                out.append(line)
            continue
        if not isinstance(event, dict):
            continue
        for holder in (event, event.get("result"), event.get("step_update")):
            said = holder.get("error") if isinstance(holder, dict) else None
            if said:
                out.append(said if isinstance(said, str) else json.dumps(said, ensure_ascii=False))
    return out


def rate_limit_text(stderr: str, stdout: str = "") -> str:
    """The first piece of a failed call's error output that looks like a rate limit (`RATE_LIMIT`), cut to
    RATE_LIMIT_TEXT_CHARS; "" when none. The error output is the lines of `stderr` and `_error_texts(stdout)`."""
    for text in [*stderr.split("\n"), *_error_texts(stdout)]:
        found = RATE_LIMIT.search(text)
        if found:
            start = max(0, found.start() - RATE_LIMIT_TEXT_CHARS // 2)
            return text[start:start + RATE_LIMIT_TEXT_CHARS].strip()
    return ""


CONFIRMED, DIFFERENT, UNKNOWN = "확인됨", "다름", "확인 못 함"


@dataclass(frozen=True)
class ModelCheck:
    state: str                  # CONFIRMED, DIFFERENT or UNKNOWN
    model_seen: str | None
    effort_seen: str | None
    source: str                 # where the values were read
    detail: str = ""


def quota_failure(stdout: str, stderr: str) -> bool:
    """A failed call's output carries a usage-limit mark (the watcher's QUOTA_MARKS or 004's rate-limit words). Read
    only for a call that failed, so a model's own words cannot make an answer a quota failure."""
    if rate_limit_text(stderr, stdout):
        return True
    text = stdout + "\n" + stderr
    return any(mark in text for mark in QUOTA_MARKS) or RATE_LIMIT.search(text) is not None


def _json_lines(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def check_agy_model(stdout: str, record: str | None, model: str, effort: str) -> ModelCheck:
    """agy names the model in the first output line (``init.model``) and on each answer line of its full record
    (``source: MODEL``, ``model``); the effort is the end of the model name. Both places must name a model: a value
    that differs from the request is DIFFERENT, a place without a value is UNKNOWN."""
    init = next((row for row in _json_lines(stdout) if row.get("event") == "init"), None)
    init_model = (init.get("init") or {}).get("model") if isinstance(init, dict) and isinstance(init.get("init"), dict) \
        else None
    answers = [row.get("model") for row in _json_lines(record or "")
               if row.get("source") == "MODEL" and "model" in row]
    seen = [value for value in [init_model, *answers] if isinstance(value, str) and value]
    wrong = sorted({value for value in seen if value != model})
    if wrong:
        effort_seen = wrong[0].rsplit("-", 1)[-1] if "-" in wrong[0] else None
        return ModelCheck(DIFFERENT, wrong[0], effort_seen, "agy init.model / 대화 기록 답 줄 model",
                          f"요청 {model}, 기록 {', '.join(wrong)}")
    if not isinstance(init_model, str) or not init_model:
        return ModelCheck(UNKNOWN, None, None, "agy init.model", "출력 첫 줄에 init.model이 없습니다")
    if not any(isinstance(value, str) and value for value in answers):
        why = "대화 기록이 없습니다" if record is None else "대화 기록에 model이 실린 답 줄이 없습니다"
        return ModelCheck(UNKNOWN, init_model, None, "agy 대화 기록 답 줄 model", why)
    effort_seen = init_model.rsplit("-", 1)[-1]
    if effort_seen != effort:
        return ModelCheck(DIFFERENT, init_model, effort_seen, "agy 모델 이름 끝", f"요청 강도 {effort}")
    return ModelCheck(CONFIRMED, init_model, effort_seen, "agy init.model + 대화 기록 답 줄 model")
