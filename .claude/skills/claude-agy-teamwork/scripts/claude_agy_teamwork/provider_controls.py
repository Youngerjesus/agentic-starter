"""Provider controls, schemas and invocation policy."""
from __future__ import annotations

import json
import re
from contextvars import ContextVar
from pathlib import Path
from typing import (Any, Optional)
from jsonschema import Draft202012Validator


CURRENT_CANDIDATE_DIGEST: ContextVar[Optional[str]] = ContextVar("CURRENT_CANDIDATE_DIGEST", default=None)


CURRENT_ROUND_DIR: ContextVar[Optional[Path]] = ContextVar("CURRENT_ROUND_DIR", default=None)


FORBIDDEN_MUTATION_DIR_PARTS: frozenset[str] = frozenset({
    "tests",
    "test",
    "__tests__",
    ".verifier_probes",
    ".verifier",
    "evidence",
    ".evidence",
    ".claude",
    ".claude-agy-teamwork",
    ".git",
    ".pytest_cache",
    "__pycache__",
    ".teamwork",
    ".agents",
    "requirements",
    "docs",
    ".idea",
    ".vscode",
})


ALLOWED_IMPLEMENTATION_CODE_EXTENSIONS: frozenset[str] = frozenset({
    ".py",
    ".rs",
    ".go",
    ".ts",
    ".js",
    ".c",
    ".cpp",
    ".cc",
    ".h",
    ".hpp",
})


PLACEHOLDER_VALUES: frozenset[str] = frozenset({
    "placeholder",
    "none",
    "n/a",
    "null",
    "tbd",
    "todo",
    "undefined",
    "unknown",
})


AGY_DEFAULT_MODEL = "gemini-4-argon-high"
# Previous defaults; still accepted so tasks created with them can resume.
AGY_PREVIOUS_GEMINI_MEDIUM_MODEL = "gemini-4-argon-medium"
AGY_LEGACY_GEMINI_MODEL = "gemini-3.8-flash-high"


AGY_SONNET_MODEL = "claude-sonnet-5-5-high"
AGY_SONNET_MEDIUM_MODEL = "claude-sonnet-5-5-medium"
AGY_SUPPORTED_MODELS = frozenset({AGY_DEFAULT_MODEL, AGY_PREVIOUS_GEMINI_MEDIUM_MODEL, AGY_LEGACY_GEMINI_MODEL, AGY_SONNET_MODEL, AGY_SONNET_MEDIUM_MODEL})


RECOVERABLE_AGY_ERROR_CODES = frozenset({
    "UNAVAILABLE",
    "RESOURCE_EXHAUSTED",
    "DEADLINE_EXCEEDED",
})


RECOVERABLE_AGY_ERROR_MESSAGES = frozenset({
    "There was a network issue connecting to the server, please try again.",
})


RECOVERABLE_AGY_WRAPPED_503_ERROR = (
    "API error (attempt 1): UNAVAILABLE (code 503): "
    "The service is currently unavailable."
)


RECOVERABLE_AGY_WRAPPED_500_ERROR = (
    "API error (attempt 1): INTERNAL (code 500): Internal error encountered."
)


RECOVERABLE_AGY_WRAPPED_QUOTA_429 = re.compile(
    r"API error \(attempt [1-9][0-9]*\): RESOURCE_EXHAUSTED \(code 429\): "
    r"Individual quota reached\.(?: [^\r\n]*\S)?"
)


RECOVERABLE_AGY_UNWRAPPED_QUOTA = re.compile(
    r"Individual quota reached\. Please upgrade your subscription to increase "
    r"your limits\. Resets in "
    r"(?:[1-9][0-9]{0,2}h(?:(?:[0-9]|[1-5][0-9])m)?|[1-9][0-9]{0,2}m)?"
    r"(?:[0-9]|[1-5][0-9])s\."
)


RECOVERABLE_AGY_BROKEN_PIPE_PREFIX = (
    "agent executor error: generating and executing: request failed: Post \""
)


RECOVERABLE_AGY_POST_FINISH_RESET = re.compile(
    r'API error \(attempt 1\): request failed: Post '
    r'"https://daily-cloudcode-pa\.googleapis\.com/v1internal:streamGenerateContent\?alt=sse": '
    r'read tcp (?:[0-9]{1,3}\.){3}[0-9]{1,3}:[0-9]+->'
    r'(?:[0-9]{1,3}\.){3}[0-9]{1,3}:443: read: connection reset by peer'
)


def _strings() -> dict[str, Any]:
    return {
        "type": "array",
        "items": {"type": "string", "minLength": 1, "maxLength": 1024},
    }


AGY_FINISH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": True,
    "properties": {
        "work_summary": {"type": "string"},
        "tests_run": {"type":"array", "items":{"type":"string"}},
        "repair_evidence": {"type":"array", "items":{"type":"string"}},
        "internal_review_completed": {"type": "boolean"},
        "unresolved_blockers": {"type":"array", "items":{"type":"string"}},
    },
    "required": [
        "work_summary", "tests_run", "repair_evidence",
        "internal_review_completed", "unresolved_blockers",
    ],
}


_FINISH_VALIDATOR = Draft202012Validator(AGY_FINISH_SCHEMA)


RISK_ASSESSMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "external_integrations": {"type": "string", "minLength": 1},
        "data_pipelines": {"type": "string", "minLength": 1},
        "concurrency_reconnect": {"type": "string", "minLength": 1},
        "real_artifacts_central": {"type": "boolean"},
        "evidence_needed": _strings(),
    },
    "required": [
        "external_integrations",
        "data_pipelines",
        "concurrency_reconnect",
        "real_artifacts_central",
        "evidence_needed",
    ],
}


VERIFIER_ASSESSMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "has_failure_catching_evidence": {"type": "boolean"},
        "details": {"type": "string", "minLength": 1},
        "evidence_refs": _strings(),
        "command": {"type": ["string", "null"]},
        "failure_case": {"type": ["string", "null"]},
        "expected_diagnostic": {"type": ["string", "null"]},
        "injected_defect": {"type": ["string", "object", "null"]},
    },
    "required": [
        "has_failure_catching_evidence",
        "details",
        "evidence_refs",
    ],
}


EXTERNAL_SMOKE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "applicable": {"type": "boolean"},
        "executed": {"type": "boolean"},
        "status": {"enum": ["EXECUTED", "UNAVAILABLE", "NOT_APPLICABLE"]},
        "blocking_gap": {"type": "boolean"},
        "details": {"type": "string", "minLength": 1},
        "evidence_refs": _strings(),
    },
    "required": [
        "applicable",
        "executed",
        "status",
        "blocking_gap",
        "details",
        "evidence_refs",
    ],
}


REPRODUCTION_CASE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {key: {"type": "string", "minLength": 1} for key in
                   ("case_id", "cause", "setup_input", "expected_result", "closure_criterion")},
    "required": ["case_id", "cause", "setup_input", "expected_result", "closure_criterion"],
}


CLAUDE_FINDING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "finding_id": {"type": "string", "minLength": 1},
        "status": {"enum": ["NEW", "REOPENED"]},
        "severity": {"enum": ["minor", "major", "blocker", "critical"]},
        "description": {"type": "string", "minLength": 1},
        "evidence_refs": _strings(),
        "leaf_reviewer": {"type": ["string", "null"]},
        "cases": {"type": "array", "minItems": 1, "items": REPRODUCTION_CASE_SCHEMA},
    },
    "required": [
        "finding_id", "status", "severity", "description", "evidence_refs"
    ],
}


BOUND_LEAF_REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "role": {"type": "string"},
        "request_id": {"type": "string", "minLength": 1},
        "execution_id": {"type": "string", "minLength": 1},
        "candidate_digest": {"type": "string", "minLength": 64, "maxLength": 64},
        "parent_thread_id": {"type": "string"},
        "started": {"type": "boolean"},
        "completed": {"type": "boolean"},
        "task_complete": {"type": "boolean"},
        "disposition": {"enum": ["PASS", "FINDINGS", "NON_SUCCESS"]},
        "findings": {
            "type": "array",
            "items": CLAUDE_FINDING_SCHEMA,
        },
        "notes": {"type": "string"},
        "evidence_refs": _strings(),
        "failed": {"type": "boolean"},
        "status": {"type": "string"},
        "error": {"type": "string"},
        "risk_assessment": RISK_ASSESSMENT_SCHEMA,
        "verifier_assessment": VERIFIER_ASSESSMENT_SCHEMA,
        "external_smoke": EXTERNAL_SMOKE_SCHEMA,
    },
    "required": [
        "role",
        "request_id",
        "execution_id",
        "candidate_digest",
        "disposition",
        "findings",
    ],
}


CLAUDE_REVIEW_BUNDLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "current_confirmation": {
            "type": "object", "additionalProperties": False,
            "properties": {
                "round_number": {"type": "integer", "minimum": 1},
                "requirements_digest": {"type": "string", "minLength": 64, "maxLength": 64},
                "check_ids": _strings(), "confirmed_case_ids": _strings(),
                "full_requirements_review": {"type": "boolean"},
            },
            "required": ["round_number", "requirements_digest", "check_ids",
                         "confirmed_case_ids", "full_requirements_review"],
        },
        "candidate_digest": {"type": "string", "minLength": 64, "maxLength": 64},
        "disposition": {"enum": ["PASS", "FINDINGS", "NON_SUCCESS"]},
        "findings": {
            "type": "array",
            "items": CLAUDE_FINDING_SCHEMA,
        },
        "risk_assessment": RISK_ASSESSMENT_SCHEMA,
        "verifier_assessment": VERIFIER_ASSESSMENT_SCHEMA,
        "external_smoke": EXTERNAL_SMOKE_SCHEMA,
        "selected_leaf_reviews": {
            "type": "array",
            "items": {"type": "string"},
        },
        "leaf_reviews": {
            "type": "array",
            "items": BOUND_LEAF_REVIEW_SCHEMA,
        },
        "reason": {"type": ["string", "null"]},
        "details": {"type": ["string", "null"]},
        "notes": {"type": ["string", "null"]},
    },
    "required": [
        "candidate_digest",
        "disposition",
        "findings",
        "risk_assessment",
        "verifier_assessment",
        "external_smoke",
    ],
}


CLAUDE_REVIEW_SCHEMA = CLAUDE_REVIEW_BUNDLE_SCHEMA


_CLAUDE_VALIDATOR = Draft202012Validator(CLAUDE_REVIEW_BUNDLE_SCHEMA)


STOP_HOOK_REASON: str = (
    "A background task is still active. Poll the existing background task to terminal completion and inspect its output, and only then finish."
)


def evaluate_stop_payload(payload: dict[str, Any]) -> dict[str, Any]:
    if isinstance(payload, dict) and payload.get("fullyIdle") is True:
        return {"decision": "stop"}
    return {
        "decision": "continue",
        "reason": STOP_HOOK_REASON,
    }


_STOP_HOOK_SCRIPT_CONTENT = f"""#!/usr/bin/env python3
import json
from pathlib import Path
import sys

def main():
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {{}}
    except Exception:
        payload = {{}}

    try:
        log_file = Path(__file__).resolve().parent / "stop-events.ndjson"
        with log_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, sort_keys=True) + "\\n")
    except Exception:
        pass

    if isinstance(payload, dict) and payload.get("fullyIdle") is True:
        res = {{"decision": "stop"}}
    else:
        res = {{
            "decision": "continue",
            "reason": {STOP_HOOK_REASON!r},
        }}
    sys.stdout.write(json.dumps(res) + "\\n")

if __name__ == "__main__":
    main()
"""


def ensure_controls_directory(directory: Path | str) -> Path:
    controls_dir = Path(directory).resolve()
    agents_dir = controls_dir / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)

    hook_script = agents_dir / "stop_hook.py"
    hook_script.write_text(_STOP_HOOK_SCRIPT_CONTENT, encoding="utf-8")
    hook_script.chmod(0o755)

    hooks_config = {
        "harness-stop-guard": {
            "Stop": [
                {
                    "type": "command",
                    "command": "python3 ./stop_hook.py",
                    "timeout": 10,
                }
            ]
        }
    }
    hooks_file = agents_dir / "hooks.json"
    hooks_file.write_text(
        json.dumps(hooks_config, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return controls_dir


def build_agy_argv(
    executable: str,
    prompt: str,
    *,
    timeout_seconds: int,
    conversation_id: Optional[str] = None,
    finalize_only: bool = False,
    add_dir: Optional[str | Path] = None,
    additional_dirs: tuple[Path, ...] = (),

    flutter_cache_dir: Optional[str | Path] = None,
    flutter_bin_dir: Optional[str | Path] = None,
    flutter_workspace_dir: Optional[str | Path] = None,
    native_sandbox: bool = True,
    project_id: Optional[str] = None,
    model: str = AGY_DEFAULT_MODEL,
    boost_continuation: bool = False,
) -> tuple[str, ...]:
    if not executable or not prompt.strip() or timeout_seconds < 1:
        raise ValueError("Agy executable, prompt, and timeout are required")
    if boost_continuation and (finalize_only or not conversation_id):
        raise ValueError("native Boost continuation requires a WORK conversation")
    if finalize_only and conversation_id is None:
        raise ValueError("finalize-only requires a conversation id")
    if model not in AGY_SUPPORTED_MODELS:
        raise ValueError("unsupported Agy model")
    finish_schema = AGY_FINISH_SCHEMA
    schema = json.dumps(finish_schema, sort_keys=True, separators=(",", ":"))
    argv = [
        executable,
        *((f"--conversation={conversation_id}",) if conversation_id else ()),
        *((f"--project={project_id}",) if project_id else (("--new-project",) if conversation_id is None else ())),
        f"--print={prompt if finalize_only or boost_continuation else '/boost ' + prompt}",
        "--output-format=stream-json",
        f"--json-schema={schema}",
        f"--model={model}",
        "--effort=medium" if model.endswith("-medium") else "--effort=high",
        f"--print-timeout={timeout_seconds}s",
        "--mode=plan" if finalize_only else "--mode=accept-edits",
        *(("--sandbox",) if native_sandbox else ()),
        *(("--disable-slash-commands",) if finalize_only else ()),
    ]
    if add_dir is not None:
        argv.append(f"--add-dir={Path(add_dir).resolve()}")
    for directory in additional_dirs:
        argv.append(f"--add-dir={directory.resolve()}")

    if flutter_cache_dir is not None and not finalize_only:
        argv.append(f"--add-dir={Path(flutter_cache_dir).resolve()}")
    if flutter_bin_dir is not None and not finalize_only:
        argv.append(f"--add-dir={Path(flutter_bin_dir).resolve()}")
    if flutter_workspace_dir is not None and not finalize_only:
        argv.append(f"--add-dir={Path(flutter_workspace_dir).resolve()}")
    return tuple(argv)


def individual_quota_error(value: Any) -> Optional[str]:
    """Accept the provider's explicit individual quota diagnostic, never capacity."""
    if isinstance(value, str) and (
        RECOVERABLE_AGY_WRAPPED_QUOTA_429.fullmatch(value)
        or RECOVERABLE_AGY_UNWRAPPED_QUOTA.fullmatch(value)
    ):
        return value
    return None


def _quota_failure(text: str, *, native_boost: bool = False) -> Optional[tuple[str, str, bool]]:
    from claude_agy_teamwork.provider_transcript import _stream_records
    from claude_agy_teamwork.provider_history import require_native_boost_settled
    """Bind a terminal quota to this stream and establish a safe continuation.

    Process closure is checked by the caller. Active/ambiguous tools or a parent
    finish cannot be retried. Parent invocations must have terminal receipts.
    """
    try:
        events = _stream_records(text)
        if not events or not all(isinstance(event, dict) for event in events):
            return None
        conversation = events[0].get("conversation_id")
        if events[0].get("event") != "init" or not isinstance(conversation, str) or not conversation:
            return None
        terminal = events[-1]
        result = terminal.get("result")
        if (terminal.get("event") != "result" or terminal.get("conversation_id", conversation) != conversation or not isinstance(result, dict)
                or result.get("conversation_id") != conversation
                or result.get("status") != "ERROR"):
            return None
        error = individual_quota_error(result.get("error"))
        if error is None:
            return None
        active = set()
        invocations = set()
        unsettled_tools = set()
        tool_tasks = {}
        terminal_tool_states = {"DONE", "ERROR", "SUCCESS", "COMPLETED", "FAILED", "CANCELLED"}
        safe = True
        for event in events[1:-1]:
            kind = event.get("event")
            if kind not in {"step_update", "step_summary"}:
                return None
            nested = event.get(kind)
            if (event.get("conversation_id", conversation) != conversation
                    or not isinstance(nested, dict)
                    or nested.get("conversation_id", conversation) != conversation):
                return None
            if kind == "step_summary":
                continue
            index, state = nested.get("step_index"), nested.get("state")
            if not isinstance(index, int) or isinstance(index, bool) or state not in {"ACTIVE", "DONE", "ERROR"}:
                safe = False
                continue
            if state == "ACTIVE":
                active.add(index)
            else:
                active.discard(index)
            tool_info = nested.get("tool_info")
            if isinstance(tool_info, dict):
                task_id = tool_info.get("task_id")
                if task_id is not None:
                    if index in tool_tasks and tool_tasks[index] != task_id:
                        safe = False
                    tool_tasks.setdefault(index, task_id)
                if tool_info.get("status") in terminal_tool_states:
                    unsettled_tools.discard(index)
                elif "status" in tool_info or "task_id" in tool_info:
                    unsettled_tools.add(index)
            if nested.get("step_type") == "finish":
                safe = False  # recover existing finish; never redispatch it
            if nested.get("tool_name") == "invoke_subagent" or nested.get("step_type") == "subagent":
                invocations.add(index)
            if index in invocations or nested.get("step_type") == "subagent":
                if state == "ACTIVE":
                    continue
                info = nested.get("subagent_info")
                children = info.get("subagents") if isinstance(info, dict) else None
                if nested.get("tool_name") != "invoke_subagent" or state != "DONE" or not isinstance(children, list) or not children:
                    safe = False
                    continue
        if native_boost:
            try:
                require_native_boost_settled(text)
            except (ValueError, TypeError, KeyError):
                safe = False
        return conversation, error, safe and not active and not unsettled_tools
    except (ValueError, TypeError):
        return None


def _recoverable_agy_error(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value:
        return None
    if value in {RECOVERABLE_AGY_WRAPPED_503_ERROR, RECOVERABLE_AGY_WRAPPED_500_ERROR}:
        return value
    if RECOVERABLE_AGY_WRAPPED_QUOTA_429.fullmatch(value):
        return value
    if RECOVERABLE_AGY_UNWRAPPED_QUOTA.fullmatch(value):
        return value
    if RECOVERABLE_AGY_POST_FINISH_RESET.fullmatch(value):
        return value
    normalized_message = " ".join(value.split())
    if normalized_message in RECOVERABLE_AGY_ERROR_MESSAGES:
        return value
    if value != value.strip():
        return None
    if (
        value.startswith(RECOVERABLE_AGY_BROKEN_PIPE_PREFIX)
        and '\": write tcp ' in value
        and value.endswith(": write: broken pipe")
    ):
        return value
    if value in RECOVERABLE_AGY_ERROR_CODES:
        return value
    code, separator, diagnostic = value.partition(": ")
    if (
        separator != ": "
        or code not in RECOVERABLE_AGY_ERROR_CODES
        or not diagnostic.strip()
    ):
        return None
    return value


RESTART_STOP_NOTICE = (
    "[Notice] All your subagents and background tasks have been stopped due to server restart. "
    "If you want a subagent to continue working, it needs to be revived by sending it a new message. "
    "If resuming work, please check on status and restart as needed."
)
