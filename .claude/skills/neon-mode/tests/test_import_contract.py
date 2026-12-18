"""Check the Neon CLI's dependencies on transcript parsing and agy login APIs."""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
for path in (REPO / "scripts",):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import agy_login  # noqa: E402
from neon_mode import agy_io, amrows, transcripts  # noqa: E402
from neon_mode import agy_home, agy_model, agy_output  # noqa: E402

CONTRACT = {
    (agy_output, "read_agy_stream"): ["stdout", "clean_step_types", "error_step_types", "allowed_tool_names"],
    (agy_io, "full_record"): ["home", "conversation_id"],
    (agy_output, "check_truncation"): ["home", "conversation_id", "sent", "truncation_bytes"],
    (agy_home, "scrubbed_env"): ["extra"],
    (agy_io, "hooks_text"): ["hook", "script"],
    (agy_home, "make_plain_home"): ["folder", "real_home"],
    (agy_login, "closed_stdin"): [],
    (agy_login, "token_blocked"): ["home"],
    (agy_login, "make_login_home"): ["home", "real_home"],
    (agy_model, "check_agy_model"): ["stdout", "record", "model", "effort"],
    (agy_model, "quota_failure"): ["stdout", "stderr"],
    (amrows, "open_store"): ["read_only"],
    (transcripts, "discover"): ["sources"],
    (transcripts, "parse_claude"): ["data", "base_offset"],
}


def test_imported_function_signatures():
    for (module, name), params in CONTRACT.items():
        assert list(inspect.signature(getattr(module, name)).parameters) == params, f"{module.__name__}.{name}"


def test_imported_values_and_fields():
    assert agy_model.CONFIRMED == "확인됨"
    assert agy_login.SESSION == {"start_new_session": True}
    assert agy_output.TRUNCATION_CHECKED_NONE == "checked_not_truncated"
    assert {"tool_names", "denied_actions", "allowed_calls", "conversation_id", "usage", "problem"} <= set(
        agy_output.StreamRead.__dataclass_fields__)
    assert {"state", "model_seen", "detail"} <= set(agy_model.ModelCheck.__dataclass_fields__)
    assert {"role", "text", "tool_name", "tool_input", "at"} <= set(transcripts.RawEvent.__dataclass_fields__)
    assert list(inspect.signature(transcripts.Sources).parameters) == ["claude_root", "codex_root"]
    assert {"session_id", "path", "parent_session_id", "children", "cli"} <= set(
        transcripts.SourceFile.__dataclass_fields__)
