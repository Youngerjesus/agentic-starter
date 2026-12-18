"""
.codex/skills/codex-review/scripts/gpt_api_backend.py
OpenAI API review backend for the codex-review adapter (`runner.py --engine gpt-api`).

One model (OpenAI Responses API, POST /v1/responses, with function tools) plays the canonical Codex Review
Orchestrator role with read-only workspace tools (gpt_api_tools.py). The Responses API is required because Chat
Completions rejects function tools together with reasoning effort for this model. Requests are stateless
(`store: false`): every turn re-sends the whole conversation, echoing the previous output items as-is (reasoning items
with their encrypted content, messages, function calls) followed by one function_call_output item per call. The model
cannot spawn child agents, so the system prompt makes it the reviewer itself: it must inspect the workspace with the
tools (the first turn requires a tool call) and apply the required perspectives itself, disclosing which of them did
not run as independent agents. The result contract matches the Codex path: the same attempt bundle files, exit status
semantics and optional bundled-schema findings.

Key: OPENAI_API_KEY from the environment, else from the repository .env (this checkout first, then the main checkout
when this is a git worktree). The key is never logged. Every bundle file, nested ones included, is scrubbed of it at
the byte level, each file on its own; a file that cannot be scrubbed is deleted (else truncated, else the whole bundle
is removed) and the run fails with GPT_API_SCRUB_FAILED (an earlier failure reason is kept).

Cost guard: tool turns may write at most MAX_TOOL_TURN_OUTPUT_TOKENS, the final answer turn MAX_FINAL_OUTPUT_TOKENS
(reasoning included). A tool turn is sent only while the spend so far plus its worst case plus the worst case of a
final turn (at the prompt grown by the tool turn's output) fits --max-usd and the token cap; otherwise that turn is
forced to answer without tools. A run whose first prompt cannot afford one tool turn plus one final turn fails with
GPT_API_BUDGET_EXCEEDED before any request, so no review is ever sent that the budget forces to skip inspection. A
forced final turn truncates the oldest tool results to fit the remaining budget; if it still cannot fit, the run stops
with GPT_API_BUDGET_EXCEEDED before the request. No request whose estimated prompt exceeds MAX_PROMPT_TOKENS (inside
the priced short-context tier) is ever sent: the oldest tool results are truncated first, and when the prompt still
cannot fit the run stops with GPT_API_BUDGET_EXCEEDED.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import contextlib
import datetime
import http.client
import json
import math
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import sys
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple
import urllib.error
import urllib.request

try:
    from .gpt_api_tools import TOOL_SPECS, ReadOnlyWorkspace
    from .sanitizer import PreflightSanitizer
    from .schema import FindingSchemaValidator, ReviewFindings, SchemaValidationError
    from .supervisor import (
        CANONICAL_CODEX_DIR, CRO_ROLE_PATH, CodexSupervisor, DiffAttachmentState,
        ExecutionMetadata, ReviewConfigurationError, build_review_prompt, load_read_only_role,
        mark_failed, resolve_bundled_schema_path, write_metadata_atomic,
    )
except ImportError:
    from gpt_api_tools import TOOL_SPECS, ReadOnlyWorkspace
    from sanitizer import PreflightSanitizer
    from schema import FindingSchemaValidator, ReviewFindings, SchemaValidationError
    from supervisor import (
        CANONICAL_CODEX_DIR, CRO_ROLE_PATH, CodexSupervisor, DiffAttachmentState,
        ExecutionMetadata, ReviewConfigurationError, build_review_prompt, load_read_only_role,
        mark_failed, resolve_bundled_schema_path, write_metadata_atomic,
    )

ENGINE = "gpt-api"
FAIL_GPT_CONFIG = "GPT_API_CONFIG"
FAIL_GPT_AUTH = "GPT_API_AUTH"
FAIL_GPT_TIMEOUT = "GPT_API_TIMEOUT"
FAIL_GPT_OUTPUT_INVALID = "GPT_API_OUTPUT_INVALID"
FAIL_GPT_BUDGET_EXCEEDED = "GPT_API_BUDGET_EXCEEDED"
FAIL_GPT_HTTP_ERROR = "GPT_API_HTTP_ERROR"
FAIL_GPT_BUNDLE_WRITE = "GPT_API_BUNDLE_WRITE"
FAIL_GPT_SCRUB = "GPT_API_SCRUB_FAILED"
STATUS_DRY_RUN = "DRY_RUN"

KEY_NAME = "OPENAI_API_KEY"
OPENAI_URL = "https://api.openai.com/v1/responses"
DEFAULT_MODEL = "gpt-6.2-sol"
DEFAULT_MAX_USD = 2.0
MAX_TURNS = 20
MAX_TOOL_TURN_OUTPUT_TOKENS = 8_000  # output cap of a turn that may call tools, reasoning included
MAX_FINAL_OUTPUT_TOKENS = 32_000  # output cap of the forced final answer turn, reasoning included
MAX_TOTAL_TOKENS = 1_500_000  # input + output over the whole run; past it the next turn must answer
MAX_PROMPT_TOKENS = 260_000  # never send a larger estimated prompt: it would leave the short-context price tier
MAX_TOOL_CALLS_PER_TURN = 16  # further calls in one turn get a refusal result instead of running
REQUEST_TIMEOUT_S = 600.0
MAX_TRANSIENT_RETRIES = 2
TRANSIENT_STATUSES = {408, 429, 500, 502, 503, 504}

# USD per million tokens; each entry applies from its UTC date until the next one.
PRICING: Dict[str, List[Dict[str, Any]]] = {
    "gpt-6.2-sol": [{"from": "2026-11-17", "input": 2.00, "cache": 0.10, "cache_write": 2.50, "output": 10.00}],
    "gpt-6.1-sol": [{"from": "2026-01-01", "input": 2.00, "cache": 0.10, "cache_write": 2.50, "output": 10.00}],
}
PRICING_SOURCE = "https://developers.openai.com/api/docs/pricing (read 2026-11-18; Standard, <=272K context, 30m cache writes)"

# The canonical role's effort names that the API does not accept map to its highest effort.
EFFORT_MAP = {"none": "none", "minimal": "minimal", "low": "low", "medium": "medium", "high": "high",
              "xhigh": "xhigh", "max": "xhigh", "ultra": "xhigh"}

SKILL_REPO_ROOT = CANONICAL_CODEX_DIR.parent
_KEY_SHAPE = re.compile(r"sk-[A-Za-z0-9_\-]{16,}")
REDACTED = "[REDACTED_SECRET]"
REDACTED_BYTES = REDACTED.encode("ascii")

GPT_API_REVIEW_BOUNDARY = """
External adapter execution boundary (gpt-api backend). This boundary overrides any delegation step of the canonical
role above.
In this backend YOU are the reviewer. You are the single Codex Review Orchestrator of this contained review, running
as one OpenAI API model with read-only workspace tools: read_file, list_dir, grep, git_status, git_diff, git_log. You
must inspect the repository yourself with these tools before reporting: read the files, diffs and history the agenda
names, plus the callers and tests needed to judge them, and base every finding on what you read. Paths are relative
to the reviewed working directory; absolute paths inside the canonical review guidance directory are also readable.
Secret files, .git internals and paths outside these roots are refused.
Child agents are NOT available in this backend: there is no collaboration.spawn_agent, and no command execution, so
scripts such as quality_report.py and tests cannot run. This is not a reason to skip inspection or to report the
review as incomplete. Wherever the canonical role above says to delegate to reviewer, requirement-outcome-reviewer,
oac-verifier, review-scope-arbiter or any other child, apply that perspective's procedure yourself, inspecting the
code with the tools, and never present it as an independent child result. End the response with a section
"Perspectives not run independently" that lists every required perspective (for example reviewer,
requirement-outcome-reviewer, oac-verifier) that you applied yourself instead of an independent agent, and every
required execution or static-analysis step that could not run, with the evidence that therefore remains unverified.
Write "none" there only when the stage required no child and no execution.
The external caller retains product scope, findings disposition, repair, acceptance, completion, and commit authority.
Never claim to edit the reviewed workspace. A valid returned review response is adapter execution completion, never
approval of the reviewed candidate.
Tool use is limited to about {max_turns} turns; read by line range or grep rather than whole large files, and answer
as soon as the agenda is covered.
"""

TRUNCATED_TOOL_RESULT = "[truncated to fit context]"
TOOL_CALL_CAP_REFUSAL = (f"refused: at most {MAX_TOOL_CALLS_PER_TURN} tool calls run per turn; "
                         "repeat the most important remaining calls in the next turn")

NO_INSPECTION_WARNING = ("the review completed without one successful workspace tool call: the model inspected "
                         "nothing, so its findings are not grounded in the repository")

SCHEMA_INPUT_NOTE = "Return the final answer as a JSON object matching the schema in the instructions."

FORCE_FINAL_NOTE = (
    "The tool budget of this review is exhausted. Do not call tools. Write the final review now from the evidence "
    "gathered, and disclose what remained uninspected."
)

# transport(url, body, headers, timeout_s) -> (HTTP status, response bytes). Raises TimeoutError on a timeout and
# OSError on any other network failure.
Transport = Callable[[str, bytes, Dict[str, str], float], Tuple[int, bytes]]


class GptApiFailure(Exception):
    def __init__(self, reason: str, message: str, encrypted_content_rejected: bool = False) -> None:
        super().__init__(message)
        self.reason = reason
        self.encrypted_content_rejected = encrypted_content_rejected  # HTTP 400 invalid_encrypted_content


def urllib_transport(url: str, body: bytes, headers: Dict[str, str], timeout_s: float) -> Tuple[int, bytes]:
    request = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()
    except urllib.error.URLError as error:
        if isinstance(error.reason, (socket.timeout, TimeoutError)):
            raise TimeoutError(str(error.reason)) from None
        raise OSError(f"network error: {error.reason}") from None
    except (socket.timeout, TimeoutError) as error:
        raise TimeoutError(str(error)) from None
    except http.client.HTTPException as error:
        raise OSError(f"HTTP protocol error: {type(error).__name__}") from None


# ---------------------------------------------------------------- key resolution

def env_files(repo_root: Path) -> List[Path]:
    """This checkout's .env, then the main checkout's .env when repo_root is a git worktree."""
    files = [repo_root / ".env"]
    git_marker = repo_root / ".git"
    if git_marker.is_file():
        match = re.match(r"gitdir:\s*(.+)", git_marker.read_text(encoding="utf-8").strip())
        if match:
            gitdir = Path(match.group(1).strip())
            if not gitdir.is_absolute():
                gitdir = (repo_root / gitdir).resolve()
            common = gitdir / "commondir"
            common_dir = (gitdir / common.read_text(encoding="utf-8").strip()).resolve() if common.is_file() else None
            if common_dir is None and gitdir.parent.name == "worktrees":
                common_dir = gitdir.parents[1]
            if common_dir is not None and (common_dir.parent / ".env") not in files:
                files.append(common_dir.parent / ".env")
    return files


def dotenv_value(text: str, name: str) -> Optional[str]:
    found: Optional[str] = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if not line.startswith(name + "="):
            continue
        value = line.split("=", 1)[1].strip()
        if value[:1] in ("'", '"') and value.endswith(value[0]) and len(value) >= 2:
            value = value[1:-1]
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        found = value
    return found


def load_api_key(environ: Optional[Mapping[str, str]] = None, repo_root: Optional[Path] = None) -> str:
    environ = os.environ if environ is None else environ
    value = (environ.get(KEY_NAME) or "").strip()
    source = "environment"
    if not value:
        for path in env_files(SKILL_REPO_ROOT if repo_root is None else repo_root):
            if path.is_file():
                value = (dotenv_value(path.read_text(encoding="utf-8"), KEY_NAME) or "").strip()
                if value:
                    source = ".env"
                    break
    if not value:
        raise GptApiFailure(FAIL_GPT_CONFIG, f"{KEY_NAME} is not configured (environment or repository .env)")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise GptApiFailure(FAIL_GPT_CONFIG, f"{KEY_NAME} from the {source} contains whitespace or a control character")
    return value


# ---------------------------------------------------------------- cost

def rate(model: str, day: Optional[str] = None) -> Dict[str, Any]:
    day = day or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    entries = [e for e in PRICING.get(model, []) if e["from"] <= day]
    if not entries:
        raise GptApiFailure(FAIL_GPT_CONFIG, f"no pricing for model {model!r} on {day}; add it to PRICING first")
    return entries[-1]


def cost_usd(model: str, prompt_tokens: int, cached_tokens: int, completion_tokens: int, *,
             cache_write_tokens: int = 0) -> float:
    price = rate(model)
    uncached = prompt_tokens - cached_tokens - cache_write_tokens
    if uncached < 0:
        raise ValueError("cache reads and writes exceed input tokens")
    cost = (uncached * price["input"] + cached_tokens * price["cache"]
            + cache_write_tokens * price["cache_write"] + completion_tokens * price["output"])
    return round(cost / 1e6, 6)


def worst_case_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    # Implicit caching may write the entire eligible prompt at the default 30-minute rate.
    return cost_usd(model, prompt_tokens, 0, completion_tokens, cache_write_tokens=prompt_tokens)


def valid_max_usd(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0


def _token_count(value: Any) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0 \
            or value != int(value):
        raise ValueError(f"token count {value!r} is not a non-negative integer")
    return int(value)


def _output_problem(output: Any) -> Optional[str]:
    """None when `output` is a list of well-formed Responses output items, else what is wrong."""
    if not isinstance(output, list):
        return "output is not a list"
    for item in output:
        if not isinstance(item, dict) or not isinstance(item.get("type"), str):
            return "output has a malformed item"
        if item["type"] == "function_call":
            if not isinstance(item.get("name"), str) or not item["name"] or not isinstance(item.get("call_id"), str) \
                    or not item["call_id"]:
                return "output has a malformed function_call"
            if not isinstance(item.get("arguments"), (str, dict, type(None))):
                return "output has function_call arguments that are not a JSON string"
        elif item["type"] == "message":
            parts = item.get("content")
            if not isinstance(parts, list) or any(not isinstance(p, dict) for p in parts):
                return "output has a message whose content is not a list of parts"
            if any(p.get("type") == "output_text" and not isinstance(p.get("text"), str) for p in parts):
                return "output has an output_text part without text"
    return None


def _output_text(output: List[Dict[str, Any]]) -> str:
    return "".join(part["text"] for item in output if item["type"] == "message"
                   for part in item["content"] if part.get("type") == "output_text")


def _refusal(output: List[Dict[str, Any]]) -> Optional[str]:
    for item in output:
        if item["type"] == "message":
            for part in item["content"]:
                if part.get("type") == "refusal":
                    return str(part.get("refusal") or "")
    return None


def _text_tokens(text: str) -> float:
    """The estimate_prompt_tokens cost of one JSON-encoded string."""
    encoded = json.dumps(text, ensure_ascii=False)
    ascii_chars = sum(1 for ch in encoded if ord(ch) < 128)
    return ascii_chars / 2 + (len(encoded) - ascii_chars)


def estimate_prompt_tokens(body: Dict[str, Any]) -> int:
    """A deliberately high estimate: half a token per ASCII character, one per other character.

    Every echoed input item counts, including the encrypted content of reasoning items."""
    text = json.dumps({k: body[k] for k in ("instructions", "input", "tools", "text") if k in body},
                      ensure_ascii=False)
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    return (ascii_chars + 1) // 2 + (len(text) - ascii_chars)


# ---------------------------------------------------------------- prompt

def tool_turn_plan(model: str, estimate: int) -> Tuple[float, float, int]:
    """(worst cost of a tool turn at this prompt, worst cost of the final turn after it, worst tokens of both).

    The final turn is priced at the prompt grown by the tool turn's whole output cap (echoed back as input)."""
    grown = estimate + MAX_TOOL_TURN_OUTPUT_TOKENS
    return (worst_case_cost_usd(model, estimate, MAX_TOOL_TURN_OUTPUT_TOKENS),
            worst_case_cost_usd(model, grown, MAX_FINAL_OUTPUT_TOKENS),
            estimate + MAX_TOOL_TURN_OUTPUT_TOKENS + grown + MAX_FINAL_OUTPUT_TOKENS)


def build_system_prompt(role: Dict[str, Any], schema_path: Optional[Path]) -> str:
    text = role["developer_instructions"] + "\n" + GPT_API_REVIEW_BOUNDARY.replace("{max_turns}", str(MAX_TURNS))
    text += f"\nCanonical review guidance source directory: {CANONICAL_CODEX_DIR}. Resolve canonical skill/reference " \
            "paths against it with read_file; the working directory remains the reviewed candidate.\n"
    if schema_path is not None:
        schema_text = Path(schema_path).read_text(encoding="utf-8")
        text += ("\nStructured output was requested: your final answer must be a single JSON object (no prose, no "
                 "code fence) that validates against this JSON schema. Put the disclosure of perspectives not run "
                 "independently in `summary`.\n" + schema_text + "\n")
    return text


def tool_choice_for(turn: int, force_final: bool) -> str:
    """Responses API tool_choice: the first turn must inspect, later turns may answer, a forced turn must answer."""
    if force_final:
        return "none"
    return "required" if turn == 1 else "auto"


def output_cap(tool_choice: str) -> int:
    return MAX_FINAL_OUTPUT_TOKENS if tool_choice == "none" else MAX_TOOL_TURN_OUTPUT_TOKENS


def drop_encrypted_reasoning(items: List[Dict[str, Any]]) -> int:
    """Remove, in place, every reasoning item that carries encrypted_content; return how many were removed."""
    kept = [i for i in items if not (i.get("type") == "reasoning" and i.get("encrypted_content"))]
    dropped = len(items) - len(kept)
    items[:] = kept
    return dropped


def build_request_body(model: str, effort: Optional[str], instructions: str, items: List[Dict[str, Any]], *,
                       schema: bool, tool_choice: str) -> Dict[str, Any]:
    """One stateless Responses API request; `items` is the whole conversation so far."""
    guidance = {"role": "developer", "content": instructions}
    body: Dict[str, Any] = {"model": model, "input": [guidance, *items], "tools": TOOL_SPECS,
                            "tool_choice": tool_choice,
                            "max_output_tokens": output_cap(tool_choice), "store": False,
                            "include": ["reasoning.encrypted_content"]}
    if effort:
        body["reasoning"] = {"effort": effort}
    if schema:
        body["text"] = {"format": {"type": "json_object"}}
    return body


# ---------------------------------------------------------------- metadata

@dataclass
class GptApiExecutionMetadata(ExecutionMetadata):
    engine: str = ENGINE
    model: Optional[str] = None
    reasoning_effort: Optional[str] = None
    max_usd: float = DEFAULT_MAX_USD
    dry_run: bool = False
    turns: int = 0
    tool_calls: int = 0
    successful_tool_calls: int = 0
    inspection_warning: Optional[str] = None
    scrub_removed_files: List[str] = field(default_factory=list)  # bundle files deleted/truncated: not scrubbable
    scrub_unremovable_files: List[str] = field(default_factory=list)  # neither scrubbable nor removable
    usage_per_turn: List[Dict[str, Any]] = field(default_factory=list)
    usage_total: Dict[str, int] = field(default_factory=lambda: {
        "prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0, "total_tokens": 0})
    estimated_cost_usd: float = 0.0
    first_request_worst_case_usd: Optional[float] = None
    minimum_budget_usd: Optional[float] = None
    pricing: Optional[Dict[str, Any]] = None
    pricing_source: str = PRICING_SOURCE
    limits: Dict[str, Any] = field(default_factory=lambda: {
        "max_turns": MAX_TURNS, "max_tool_turn_output_tokens": MAX_TOOL_TURN_OUTPUT_TOKENS,
        "max_final_output_tokens": MAX_FINAL_OUTPUT_TOKENS,
        "max_total_tokens": MAX_TOTAL_TOKENS, "max_prompt_tokens": MAX_PROMPT_TOKENS})


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _dispose(path: Path) -> Optional[str]:
    """Delete a bundle entry that could not be scrubbed, else truncate it.

    Returns "" when deleted, " (truncated)" when emptied, None when its content is still there."""
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
        return ""
    except OSError:
        pass
    try:
        if stat.S_ISREG(path.lstat().st_mode):  # never truncate the target of a link
            os.truncate(path, 0)
            return " (truncated)"
    except OSError:
        pass
    return None


# ---------------------------------------------------------------- run

class GptApiReviewer:
    def __init__(
        self,
        *,
        task_name: str = "codex-review",
        output_base_dir: Optional[Path | str] = None,
        timeout: float = 1200.0,
        model: Optional[str] = None,
        max_usd: Optional[float] = None,
        dry_run: bool = False,
        transport: Optional[Transport] = None,
        environ: Optional[Mapping[str, str]] = None,
        key_repo_root: Optional[Path] = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        role_path: Path = CRO_ROLE_PATH,
    ) -> None:
        self.bundle_writer = CodexSupervisor(task_name=task_name, output_base_dir=output_base_dir)
        self.task_name = task_name
        self.timeout = timeout
        self.model = model or DEFAULT_MODEL
        self.max_usd = DEFAULT_MAX_USD if max_usd is None else max_usd
        self.dry_run = dry_run
        self.transport = transport or urllib_transport
        self.environ = environ
        self.key_repo_root = key_repo_root
        self.clock = clock
        self.sleep = sleep
        self.role_path = role_path
        self._key: Optional[str] = None

    def scrub(self, text: str) -> str:
        if self._key:
            text = text.replace(self._key, REDACTED)
        return _KEY_SHAPE.sub(REDACTED, text)

    def run_review(
        self,
        review_request: str,
        diff_content: Optional[str] = None,
        ignore_file: Optional[Path | str] = None,
        schema_path: Optional[Path | str] = None,
        cwd: Optional[Path | str] = None,
    ) -> Tuple[GptApiExecutionMetadata, Optional[ReviewFindings], Path]:
        if not isinstance(review_request, str) or not review_request.strip():
            raise ValueError("review_request must contain an explicit natural-language Review Agenda")
        started = self.clock()
        run_id = self.bundle_writer.generate_run_id()
        now_iso = _now()
        meta = GptApiExecutionMetadata(
            run_id=run_id, logical_task_id=self.task_name, started_at=now_iso, last_activity_at=now_iso,
            last_progress_at=now_iso, supervisor_status="STARTING", model=self.model, max_usd=self.max_usd,
            dry_run=self.dry_run,
        )
        events: List[Dict[str, Any]] = []
        stderr: List[str] = []

        preflight = PreflightSanitizer().sanitize(diff_content or "", ignore_file_path=ignore_file)
        if diff_content is None:
            state: DiffAttachmentState = "absent"
        elif not diff_content.strip():
            state = "explicit_empty"
        elif not preflight.sanitized_diff.strip():
            state = "fully_filtered"
        else:
            state = "attached"
        meta.diff_attachment_state = state
        run_dir = self.bundle_writer.output_base_dir / run_id
        diff_path: Optional[Path] = None
        if state == "attached":
            run_dir.mkdir(parents=True, exist_ok=True)
            diff_path = (run_dir / "sanitized_diff.patch").resolve()
            diff_path.write_text(preflight.sanitized_diff, encoding="utf-8")

        target_schema = resolve_bundled_schema_path(schema_path)
        findings: Optional[ReviewFindings] = None
        review_text: Optional[str] = None
        request_body: Optional[Dict[str, Any]] = None
        try:
            try:
                role = load_read_only_role(self.role_path)
            except ReviewConfigurationError as exc:
                raise GptApiFailure(FAIL_GPT_CONFIG, str(exc)) from exc
            effort = EFFORT_MAP.get(role["model_reasoning_effort"])
            if self.model == "gpt-6.2-sol" and effort in {"none", "minimal"}:
                effort = "low"
            meta.reasoning_effort = effort
            meta.pricing = rate(self.model)
            if not valid_max_usd(self.max_usd):
                raise GptApiFailure(FAIL_GPT_CONFIG, "--max-usd must be a finite number greater than 0")
            user_text = build_review_prompt(
                review_request=review_request, sanitized_diff=preflight.sanitized_diff or None,
                diff_attachment_state=state, diff_path=diff_path,
            )
            if target_schema is not None:  # json_object output needs the word JSON in the input, not only instructions
                user_text += "\n\n" + SCHEMA_INPUT_NOTE
            instructions = build_system_prompt(role, target_schema)
            items: List[Dict[str, Any]] = [{"role": "user", "content": user_text}]
            request_body = build_request_body(self.model, effort, instructions, items,
                                              schema=target_schema is not None,
                                              tool_choice=tool_choice_for(1, False))
            first_estimate = estimate_prompt_tokens(request_body)
            tool_worst, final_worst, _ = tool_turn_plan(self.model, first_estimate)
            meta.first_request_worst_case_usd = tool_worst
            meta.minimum_budget_usd = round(tool_worst + final_worst, 6)
            if first_estimate <= MAX_PROMPT_TOKENS and meta.minimum_budget_usd > self.max_usd:
                raise GptApiFailure(
                    FAIL_GPT_BUDGET_EXCEEDED,
                    f"--max-usd ${self.max_usd:.2f} cannot afford one tool turn (${tool_worst:.4f}) plus the final "
                    f"answer turn (${final_worst:.4f}) for this prompt; the minimum budget is "
                    f"${meta.minimum_budget_usd:.4f}")
            if self.dry_run:
                meta.supervisor_status = STATUS_DRY_RUN
                meta.exit_code = 0
            else:
                self._key = load_api_key(self.environ, self.key_repo_root)
                workspace = ReadOnlyWorkspace(
                    Path(cwd) if cwd else Path.cwd(), extra_roots=[CANONICAL_CODEX_DIR],
                    extra_files=[diff_path] if diff_path else [], ignore_file=ignore_file, scrub=self.scrub,
                    clock=self.clock,
                )
                review_text = self._loop(meta, instructions, items, effort, target_schema is not None, workspace,
                                         events, deadline=started + self.timeout)
                if target_schema is not None:
                    try:
                        findings = FindingSchemaValidator.parse_and_validate(review_text)
                    except SchemaValidationError as exc:
                        raise GptApiFailure(FAIL_GPT_OUTPUT_INVALID, f"Schema validation error: {exc}") from exc
                if meta.successful_tool_calls == 0:
                    meta.inspection_warning = NO_INSPECTION_WARNING
                meta.supervisor_status = "COMPLETED"
                meta.codex_terminal_status = "completed"
                meta.exit_code = 0
        except GptApiFailure as failure:
            meta.supervisor_status = "FAILED"
            meta.supervisor_failure_reason = failure.reason
            meta.exit_code = 1
            stderr.append(f"{failure.reason}: {self.scrub(str(failure))}\n")

        meta.last_activity_at = _now()
        bundle_dir = self.bundle_writer.output_base_dir / run_id
        metadata_error: Optional[BaseException] = None
        try:
            self.bundle_writer.save_attempt_bundle(
                run_id=run_id, metadata=meta, events=events, stderr_text="".join(stderr),
                sanitized_diff=preflight.sanitized_diff, audit_log=preflight.audit_log.to_dict(), findings=findings,
                review_text=self.scrub(review_text) if review_text is not None and findings is None else None,
                failure_reason=FAIL_GPT_BUNDLE_WRITE,
            )
        except Exception as exc:  # metadata.json was not written; scrub the key below, then propagate
            metadata_error = exc
        saved = meta.to_dict()
        # The scrub runs even when an earlier write failed, so the key never stays in the bundle.
        steps = (lambda: self._finish_bundle(bundle_dir, meta, request_body), lambda: self._scrub_bundle(bundle_dir, meta))
        for step in steps:
            try:
                step()
            except Exception as exc:
                mark_failed(meta, FAIL_GPT_BUNDLE_WRITE)
                with contextlib.suppress(OSError), open(bundle_dir / "stderr.log", "a", encoding="utf-8") as log:
                    log.write(f"Bundle write failed: {self.scrub(str(exc))}\n")
        if metadata_error is not None:
            raise metadata_error
        if meta.supervisor_status == "FAILED":
            meta.exit_code = 1
            findings = None
        # A failure in or after the bundle write: metadata.json must say FAILED (unless the bundle was removed).
        if meta.to_dict() != saved and bundle_dir.is_dir():
            text = json.dumps(meta.to_dict())
            try:
                write_metadata_atomic(bundle_dir, json.loads(text.replace(self._key, REDACTED) if self._key else text))
            except BaseException:  # never leave the stale success metadata.json behind
                with contextlib.suppress(OSError):
                    (bundle_dir / "metadata.json").unlink(missing_ok=True)
                raise
        return meta, findings, bundle_dir

    def _finish_bundle(self, bundle_dir: Path, meta: GptApiExecutionMetadata,
                       request_body: Optional[Dict[str, Any]]) -> None:
        if self.dry_run and request_body is not None:
            (bundle_dir / "request_body.json").write_text(
                json.dumps(request_body, ensure_ascii=False, indent=2), encoding="utf-8")
        report = bundle_dir / "review_report.md"
        if meta.inspection_warning and report.is_file():
            report.write_text(f"> **WARNING (gpt-api): {meta.inspection_warning}.**\n\n"
                              + report.read_text(encoding="utf-8"), encoding="utf-8")

    def _scrub_bundle(self, bundle_dir: Path, meta: GptApiExecutionMetadata) -> None:
        """Replace the key in every bundle file, nested ones included, each on its own and at the byte level.

        Fails closed: a file (or directory) that cannot be read, checked or rewritten is deleted, else truncated;
        when even that fails the whole bundle is removed as far as possible. Any such file fails the run with
        FAIL_GPT_SCRUB (an earlier failure reason is kept) and is listed in the metadata and on stderr."""
        if not self._key or not bundle_dir.is_dir():
            return
        secrets = {self._key.encode("utf-8"), json.dumps(self._key)[1:-1].encode("utf-8"),
                   json.dumps(self._key, ensure_ascii=False)[1:-1].encode("utf-8")}
        unscrubbable: List[Path] = []
        for root, dirnames, names in os.walk(bundle_dir, onerror=lambda exc: unscrubbable.append(Path(exc.filename))):
            # os.walk lists a symlinked directory but never enters it: unlink the link, never follow it.
            unscrubbable.extend(Path(root) / name for name in dirnames if (Path(root) / name).is_symlink())
            for name in names:
                path = Path(root) / name
                try:
                    if not stat.S_ISREG(path.lstat().st_mode):  # never read or write through a link or a pipe
                        raise OSError(f"not a regular file: {path.name}")
                    data = path.read_bytes()
                    scrubbed = data
                    for secret in secrets:
                        scrubbed = scrubbed.replace(secret, REDACTED_BYTES)
                    if scrubbed != data:
                        path.write_bytes(scrubbed)
                except Exception:
                    unscrubbable.append(path)
        if not unscrubbable:
            return
        for path in sorted(unscrubbable):
            name = path.relative_to(bundle_dir).as_posix().replace(self._key, REDACTED)
            outcome = _dispose(path)
            if outcome is None:
                meta.scrub_unremovable_files.append(name)
            else:
                meta.scrub_removed_files.append(name + outcome)
        mark_failed(meta, FAIL_GPT_SCRUB)
        message = f"{FAIL_GPT_SCRUB}: removed bundle files that could not be scrubbed: {meta.scrub_removed_files}"
        if meta.scrub_unremovable_files:
            shutil.rmtree(bundle_dir, ignore_errors=True)
            message += (f"; could not remove {meta.scrub_unremovable_files}, so the bundle was removed as far as "
                        f"possible: {bundle_dir}")
        else:
            with contextlib.suppress(OSError), open(bundle_dir / "stderr.log", "a", encoding="utf-8") as log:
                log.write(message + "\n")
        print(message, file=sys.stderr)

    # ---- the tool loop ----
    def _loop(self, meta: GptApiExecutionMetadata, instructions: str, items: List[Dict[str, Any]],
              effort: Optional[str], schema: bool, workspace: ReadOnlyWorkspace, events: List[Dict[str, Any]],
              deadline: float) -> str:
        meta.supervisor_status = "RUNNING"
        forced = force_next = False
        for turn in range(1, MAX_TURNS + 1):
            body, estimate = self._fit(instructions, items, effort, schema, forced, turn, events)
            if not forced:
                tool_worst, final_worst, plan_tokens = tool_turn_plan(self.model, estimate)
                # A tool turn must leave room for one final answer turn after it; otherwise this turn must answer.
                if (force_next or turn == MAX_TURNS
                        or meta.usage_total["total_tokens"] + plan_tokens > MAX_TOTAL_TOKENS
                        or meta.estimated_cost_usd + tool_worst + final_worst > self.max_usd):
                    forced = True
                    items.append({"role": "user", "content": FORCE_FINAL_NOTE})
            if forced:
                body, estimate = self._fit(instructions, items, effort, schema, forced, turn, events,
                                           limit=self._affordable_prompt(meta))
            worst = worst_case_cost_usd(self.model, estimate, body["max_output_tokens"])
            if meta.estimated_cost_usd + worst > self.max_usd:
                events.append({"type": "gpt_api.budget_stop", "turn": turn, "spent_usd": meta.estimated_cost_usd,
                               "next_worst_case_usd": worst, "max_usd": self.max_usd, "status": "failed"})
                raise GptApiFailure(
                    FAIL_GPT_BUDGET_EXCEEDED,
                    f"turn {turn}: spent ${meta.estimated_cost_usd:.4f} + worst case ${worst:.4f} "
                    f"> --max-usd ${self.max_usd:.2f}")
            try:
                response = self._post(body, deadline, turn, events)
            except GptApiFailure as failure:
                if not failure.encrypted_content_rejected:
                    raise
                # Bounded recovery: the echoed encrypted reasoning could not be verified; retry this turn once
                # without it. A second failure propagates (no loop); with nothing to drop the retry would resend
                # the same request, so the failure propagates at once.
                dropped = drop_encrypted_reasoning(items)
                if not dropped:
                    raise
                events.append({"type": "gpt_api.encrypted_reasoning_dropped_retry", "turn": turn,
                               "dropped_items": dropped})
                body, estimate = self._fit(instructions, items, effort, schema, forced, turn, events,
                                           limit=self._affordable_prompt(meta) if forced else None)
                worst = worst_case_cost_usd(self.model, estimate, body["max_output_tokens"])
                response = self._post(body, deadline, turn, events)
            meta.turns = turn
            output, cut_short = self._account(meta, response, turn, worst, events, allow_cut_short=not forced)
            calls = [item for item in output if item["type"] == "function_call"]
            if calls and not forced:
                items.extend(output)  # echoed as-is: reasoning (encrypted), messages and the calls themselves
                for index, call in enumerate(calls):
                    if self.clock() >= deadline:
                        events.append({"type": "gpt_api.tool_call", "turn": turn, "status": "failed",
                                       "error": "overall --timeout reached"})
                        raise GptApiFailure(FAIL_GPT_TIMEOUT, f"turn {turn}: overall --timeout reached during tools")
                    if index >= MAX_TOOL_CALLS_PER_TURN:
                        items.append(self._refuse_tool(call, turn, events))
                    else:
                        items.append(self._run_tool(call, turn, workspace, meta, events, deadline))
                continue
            if cut_short:  # a tool turn ran out of output without a call: the next turn answers with the final cap
                force_next = True
                continue
            content = _output_text(output)
            if not content.strip():
                raise GptApiFailure(FAIL_GPT_OUTPUT_INVALID, f"turn {turn}: no non-empty review response")
            events.append({"type": "turn.completed", "engine": ENGINE, "turn": turn})
            return content
        raise GptApiFailure(FAIL_GPT_OUTPUT_INVALID, f"no final review after {MAX_TURNS} turns")

    def _affordable_prompt(self, meta: GptApiExecutionMetadata) -> int:
        """The largest estimated prompt whose final turn still fits the remaining budget (at most MAX_PROMPT_TOKENS)."""
        price = rate(self.model)
        left = self.max_usd - meta.estimated_cost_usd - MAX_FINAL_OUTPUT_TOKENS * price["output"] / 1e6
        return max(0, min(MAX_PROMPT_TOKENS, int(left * 1e6 / price["cache_write"])))

    def _fit(self, instructions: str, items: List[Dict[str, Any]], effort: Optional[str], schema: bool,
             forced: bool, turn: int, events: List[Dict[str, Any]],
             limit: Optional[int] = None) -> Tuple[Dict[str, Any], int]:
        """Build the request body; truncate the oldest tool results until the estimate fits `limit`.

        `limit` defaults to MAX_PROMPT_TOKENS; a forced final turn passes the prompt its remaining budget affords."""
        limit = MAX_PROMPT_TOKENS if limit is None else limit
        body = build_request_body(self.model, effort, instructions, items, schema=schema,
                                  tool_choice=tool_choice_for(turn, forced))
        estimate = estimate_prompt_tokens(body)
        if estimate <= limit:
            return body, estimate
        note_cost = _text_tokens(TRUNCATED_TOOL_RESULT)
        truncated = 0
        for item in items:
            if estimate <= limit:
                break
            if item.get("type") != "function_call_output" or item.get("output") == TRUNCATED_TOOL_RESULT:
                continue
            estimate -= _text_tokens(str(item.get("output") or "")) - note_cost
            item["output"] = TRUNCATED_TOOL_RESULT
            truncated += 1
        body = build_request_body(self.model, effort, instructions, items, schema=schema,
                                  tool_choice=tool_choice_for(turn, forced))
        estimate = estimate_prompt_tokens(body)
        if truncated:
            events.append({"type": "gpt_api.context_truncated", "turn": turn, "tool_results_truncated": truncated,
                           "prompt_estimate": estimate, "prompt_limit": limit})
        if estimate > limit:
            events.append({"type": "gpt_api.budget_stop", "turn": turn, "prompt_estimate": estimate,
                           "prompt_limit": limit, "status": "failed"})
            what = "the priced limit" if limit == MAX_PROMPT_TOKENS else "what the remaining --max-usd affords"
            raise GptApiFailure(
                FAIL_GPT_BUDGET_EXCEEDED,
                f"turn {turn}: estimated prompt {estimate} tokens exceeds {what} ({limit}) even "
                "after truncating every tool result; attach a smaller diff or narrow the agenda")
        return body, estimate

    def _post(self, body: Dict[str, Any], deadline: float, turn: int, events: List[Dict[str, Any]]) -> Dict[str, Any]:
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"}
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        for attempt in range(MAX_TRANSIENT_RETRIES + 1):
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise GptApiFailure(FAIL_GPT_TIMEOUT, f"turn {turn}: overall --timeout reached before the request")
            try:
                status, data = self.transport(OPENAI_URL, payload, headers, min(REQUEST_TIMEOUT_S, remaining))
            except TimeoutError as exc:
                events.append({"type": "gpt_api.turn", "turn": turn, "status": "failed", "error": "timeout"})
                raise GptApiFailure(FAIL_GPT_TIMEOUT, f"turn {turn}: request timed out: {self.scrub(str(exc))}") from None
            except OSError as exc:
                events.append({"type": "gpt_api.turn", "turn": turn, "status": "failed", "error": "network"})
                raise GptApiFailure(FAIL_GPT_HTTP_ERROR, f"turn {turn}: {self.scrub(str(exc))}") from None
            text = self.scrub(data.decode("utf-8", "replace"))
            if status == 200:
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError:
                    parsed = None
                if not isinstance(parsed, dict):
                    events.append({"type": "gpt_api.turn", "turn": turn, "status": "failed", "http_status": 200,
                                   "error": "response is not a JSON object"})
                    raise GptApiFailure(FAIL_GPT_OUTPUT_INVALID, f"turn {turn}: response body is not a JSON object")
                return parsed
            events.append({"type": "gpt_api.turn", "turn": turn, "status": "failed", "http_status": status,
                           "attempt": attempt + 1, "error": text[:1000]})
            if status == 400 and "invalid_encrypted_content" in text:
                raise GptApiFailure(FAIL_GPT_HTTP_ERROR, f"turn {turn}: HTTP {status}: {text[:500]}",
                                    encrypted_content_rejected=True)
            if status in (401, 403):
                raise GptApiFailure(FAIL_GPT_AUTH, f"turn {turn}: HTTP {status}: {text[:500]}")
            transient = status in TRANSIENT_STATUSES and "insufficient_quota" not in text
            if not transient or attempt == MAX_TRANSIENT_RETRIES:
                raise GptApiFailure(FAIL_GPT_HTTP_ERROR, f"turn {turn}: HTTP {status}: {text[:500]}")
            self.sleep(min(2.0 ** (attempt + 1), max(0.0, deadline - self.clock())))
        raise AssertionError("unreachable")

    def _account(self, meta: GptApiExecutionMetadata, response: Dict[str, Any], turn: int, worst: float,
                 events: List[Dict[str, Any]], allow_cut_short: bool) -> Tuple[List[Dict[str, Any]], bool]:
        """Charge the turn, record it, and return (output items, cut short); fail closed on any unusable response.

        With `allow_cut_short` (a tool turn) a response left incomplete by max_output_tokens is returned with
        cut short = True instead of failing; any other incomplete response fails."""
        usage = response.get("usage") if isinstance(response.get("usage"), dict) else None
        malformed: Optional[str] = None
        try:
            if usage:
                details = usage.get("input_tokens_details") or {}
                prompt = _token_count(usage.get("input_tokens"))
                if not isinstance(details, dict):
                    raise ValueError("input_tokens_details is not an object")
                cached = _token_count(details.get("cached_tokens"))
                cache_write = _token_count(details.get("cache_write_tokens"))
                completion = _token_count(usage.get("output_tokens"))
                cost = cost_usd(self.model, prompt, cached, completion, cache_write_tokens=cache_write)
        except ValueError as exc:
            malformed = f"usage is malformed ({exc})"
            usage = None
        if not usage:  # billed but unmetered (or unreadable): charge the pre-call worst case
            prompt = cached = cache_write = completion = 0
            cost = worst
        totals = meta.usage_total
        totals["prompt_tokens"] += prompt
        totals["cached_tokens"] += cached
        totals["completion_tokens"] += completion
        totals["total_tokens"] += prompt + completion
        meta.estimated_cost_usd = round(meta.estimated_cost_usd + cost, 6)
        output = response.get("output")
        status = response.get("status")
        details = response.get("incomplete_details")
        incomplete_reason = details.get("reason") if isinstance(details, dict) else None
        if malformed is None:
            malformed = _output_problem(output)
        tool_names = [i["name"] for i in output if i["type"] == "function_call"] if malformed is None else []
        turn_usage = {"turn": turn, "prompt_tokens": prompt, "cached_tokens": cached, "completion_tokens": completion,
                      "cache_write_tokens": cache_write, "cost_usd": cost, "metered": bool(usage)}
        meta.usage_per_turn.append(turn_usage)
        meta.last_progress_at = _now()
        events.append({"type": "gpt_api.turn", "turn": turn, "http_status": 200, "model": response.get("model"),
                       "response_status": status, "incomplete_reason": incomplete_reason, "tool_calls": tool_names,
                       "usage": turn_usage, "running_cost_usd": meta.estimated_cost_usd})
        error = response.get("error")
        if error:
            message = error.get("message") if isinstance(error, dict) else error
            raise GptApiFailure(FAIL_GPT_HTTP_ERROR, f"turn {turn}: response error: {self.scrub(str(message))[:500]}")
        if malformed is not None:
            raise GptApiFailure(FAIL_GPT_OUTPUT_INVALID, f"turn {turn}: {malformed}")
        cut_short = status == "incomplete" and allow_cut_short and incomplete_reason == "max_output_tokens"
        if status == "incomplete" and not cut_short:
            raise GptApiFailure(FAIL_GPT_OUTPUT_INVALID,
                                f"turn {turn}: response incomplete ({incomplete_reason or 'no reason given'})")
        if status not in ("completed", "incomplete"):
            raise GptApiFailure(FAIL_GPT_OUTPUT_INVALID, f"turn {turn}: response status is {status!r}, not completed")
        refusal = _refusal(output)
        if refusal is not None:
            raise GptApiFailure(FAIL_GPT_OUTPUT_INVALID, f"turn {turn}: model refused: {refusal[:300]}")
        return output, cut_short

    def _refuse_tool(self, call: Dict[str, Any], turn: int, events: List[Dict[str, Any]]) -> Dict[str, Any]:
        events.append({"type": "gpt_api.tool_call", "turn": turn, "call_id": call["call_id"], "name": call["name"],
                       "result": "refused", "detail": "per-turn tool call cap"})
        return {"type": "function_call_output", "call_id": call["call_id"], "output": TOOL_CALL_CAP_REFUSAL}

    def _run_tool(self, call: Dict[str, Any], turn: int, workspace: ReadOnlyWorkspace,
                  meta: GptApiExecutionMetadata, events: List[Dict[str, Any]], deadline: float) -> Dict[str, Any]:
        name = call["name"]
        arguments = call.get("arguments")
        status, output = workspace.call(name, arguments if arguments is not None else {}, deadline=deadline)
        meta.tool_calls += 1
        if status == "ok":
            meta.successful_tool_calls += 1
        redacted_args, _, _ = PreflightSanitizer().redact_secrets(
            arguments if isinstance(arguments, str) else json.dumps(arguments))
        events.append({"type": "gpt_api.tool_call", "turn": turn, "call_id": call["call_id"], "name": name,
                       "arguments": self.scrub(redacted_args)[:2000], "result": status,
                       "output_chars": len(output), **({"detail": output[:300]} if status != "ok" else {})})
        return {"type": "function_call_output", "call_id": call["call_id"], "output": output}
