"""
.claude/skills/claude-review/scripts/supervisor.py
Subprocess execution supervisor, multi-clock timers, and PGID containment for Claude review (AC-002, AC-003).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import contextlib
import ctypes
import datetime
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Literal, Optional, Tuple, Union

import yaml

try:
    from .diagnostic_report import build_diagnostic_report
    from .sanitizer import PreflightResult, PreflightSanitizer
    from .schema import FindingSchemaValidator, ReviewFindings, SchemaValidationError
except ImportError:
    from diagnostic_report import build_diagnostic_report
    from sanitizer import PreflightResult, PreflightSanitizer
    from schema import FindingSchemaValidator, ReviewFindings, SchemaValidationError

# Failure codes reported by the review supervisor.
FAIL_STARTUP = "CLAUDE_STARTUP_FAILED"
FAIL_AUTH = "CLAUDE_AUTH_FAILED"
FAIL_CONFIG = "CLAUDE_CONFIGURATION_FAILED"
FAIL_PROCESS_EXITED_NO_TERMINAL = "CLAUDE_PROCESS_EXITED_NO_TERMINAL"
FAIL_TRANSPORT_CLOSED = "CLAUDE_TRANSPORT_CLOSED"
FAIL_INTERRUPT_TIMEOUT = "CLAUDE_INTERRUPT_TIMEOUT"
FAIL_ABSOLUTE_TIMEOUT = "CLAUDE_ABSOLUTE_TIMEOUT"
FAIL_APPROVAL_TIMEOUT = "CLAUDE_APPROVAL_TIMEOUT"
FAIL_TOOL_TIMEOUT = "CLAUDE_TOOL_TIMEOUT"
FAIL_STALL_CONFIRMED = "CLAUDE_STALL_CONFIRMED"
FAIL_TURN_FAILED = "CLAUDE_TURN_FAILED"
FAIL_OUTPUT_INVALID = "CLAUDE_OUTPUT_INVALID"
FAIL_BUNDLE_WRITE = "CLAUDE_BUNDLE_WRITE_FAILED"

BUNDLED_FINDING_SCHEMA = Path(__file__).resolve().parent.parent / "schemas" / "finding_schema.json"
QUALITY_REPORT_SCRIPT = Path(__file__).resolve().parent / "quality_report.py"
CANONICAL_CLAUDE_DIR = Path(__file__).resolve().parents[3]
CANONICAL_REPO_ROOT = CANONICAL_CLAUDE_DIR.parent
CRO_ROLE_PATH = CANONICAL_CLAUDE_DIR / "agents" / "claude-review-orchestrator.md"
CANONICAL_REVIEW_LEAVES = (
    "testing-reviewer", "reviewer", "review-scope-arbiter", "oac-verifier",
    "security-reviewer", "performance-reviewer", "visual-qa-reviewer",
    "reference-fidelity-reviewer",
    "requirement-outcome-reviewer",
)
TEST_REVIEW_GUIDELINE = CANONICAL_CLAUDE_DIR / "skills" / "review-guidelines" / "references" / "effective-test-review.md"
REVIEW_PERSPECTIVES_GUIDELINE = TEST_REVIEW_GUIDELINE.with_name("review-perspectives.md")
MUTATING_TOOLS = ("Edit", "Write", "NotebookEdit")
VALID_EFFORTS = {"low", "medium", "high", "xhigh", "max"}
# Claude Code tool names that dispatch a subagent (stream-json tool_use blocks).
SUBAGENT_TOOL_NAMES = {"Agent", "Task"}
DiffAttachmentState = Literal["absent", "explicit_empty", "fully_filtered", "attached"]


class ReviewConfigurationError(ValueError):
    """The canonical external-review root cannot be loaded safely."""


def _tool_list(value: Any) -> Optional[List[str]]:
    if value is None:
        return None
    if isinstance(value, str):
        return [item.strip() for item in value.replace(",", " ").split() if item.strip()]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return [item.strip() for item in value if item.strip()]
    raise TypeError("tool list must be a string or list of strings")


def load_read_only_role(role_path: Path) -> Dict[str, Any]:
    """Load an adapter-owned canonical Claude Code agent (.md frontmatter) without broadening its permissions.

    Returns the frontmatter mapping plus ``prompt`` (the agent body / subagent system prompt).
    """
    try:
        text = role_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReviewConfigurationError(f"Cannot load canonical review role {role_path}: {exc}") from exc
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ReviewConfigurationError(f"Canonical review role {role_path} requires YAML frontmatter")
    try:
        closing = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ReviewConfigurationError(f"Canonical review role {role_path} has unterminated frontmatter") from None
    try:
        role = yaml.safe_load("\n".join(lines[1:closing]))
    except yaml.YAMLError as exc:
        raise ReviewConfigurationError(f"Cannot load canonical review role {role_path}: {exc}") from exc
    if not isinstance(role, dict):
        raise ReviewConfigurationError(f"Canonical review role {role_path} frontmatter must be a mapping")
    role = dict(role)
    role["prompt"] = "\n".join(lines[closing + 1:]).strip()

    for key in ("prompt", "model", "effort"):
        if not isinstance(role.get(key), str) or not role[key].strip():
            raise ReviewConfigurationError(f"Canonical review role {role_path} requires non-empty {key}")
    if role["effort"] not in VALID_EFFORTS:
        raise ReviewConfigurationError(f"Canonical review role {role_path} has invalid effort")
    try:
        disallowed = _tool_list(role.get("disallowedTools")) or []
        allowed = _tool_list(role.get("tools"))
    except TypeError as exc:
        raise ReviewConfigurationError(f"Canonical review role {role_path} has invalid tool list: {exc}") from exc
    if allowed is not None:
        read_only = not ({"Edit", "Write"} & set(allowed))
    else:
        read_only = {"Edit", "Write"} <= set(disallowed)
    if not read_only:
        raise ReviewConfigurationError(
            f"Canonical review role {role_path} must be read-only (disallowedTools must include Edit and Write)"
        )
    role["disallowedTools"] = disallowed
    if allowed is not None:
        role["tools"] = allowed
    return role


EXTERNAL_REVIEW_BOUNDARY = """
External adapter execution boundary:
You are the single Claude Review Orchestrator root of this contained review. Apply the canonical role above directly; never spawn another CRO or transfer your review ownership to one.
The Claude Code `Agent` tool is available for subagent delegation (`subagent_type` = a canonical review role). Use it only for the fixed stage-based reviewer set in your canonical role.
Per-change review: apply implementation-brake solo for simple low-risk changes, or call exactly one independent generic reviewer applying implementation-brake for a non-trivial change.
Requirement completion review: call one requirement-outcome-reviewer with original intent and accepted requirements; require separate conformance and goal-outcome judgments and both must pass. Retain oac-verifier when an accepted OAC applies.
Call any other role only when the agenda asks for it or the accepted contract requires it; the scope arbiter keeps its own trigger. Concrete uncertainty or dispute at completion may justify one bounded independent generic goal-lens review, never a mandatory extra reviewer or duplicate covered review.
Every child, including an independently triggered scope arbiter, must remain read-only, inherit the read-only execution boundary, provide evidence and feedback only, and never delegate further. State these boundaries explicitly in each child assignment.
The external caller retains product scope, findings disposition, repair, acceptance, completion, and commit authority. Scope-arbiter feedback informs your review; it cannot authorize changing the caller's scope.
Never edit the reviewed workspace, apply findings, or convert this review into implementation or completion authority.
If a required independent perspective cannot run because delegation is unavailable or fails, explicitly report the review as incomplete for that question and describe the unmet evidence. Do not silently substitute a solo opinion or claim a perspective ran without an actual child result.
A valid returned review response is adapter execution completion, never approval of the reviewed candidate.
"""


def resolve_bundled_schema_path(schema_path: Optional[Path | str]) -> Optional[Path]:
    """Resolve the sole supported structured-output compatibility schema."""
    if schema_path is None:
        return None
    try:
        candidate = Path(schema_path).expanduser().resolve(strict=True)
        bundled = BUNDLED_FINDING_SCHEMA.resolve(strict=True)
    except (FileNotFoundError, OSError) as exc:
        raise ValueError(
            "--schema supports only the bundled findings compatibility schema: "
            f"{BUNDLED_FINDING_SCHEMA}"
        ) from exc
    if candidate != bundled:
        raise ValueError(
            "--schema supports only the bundled findings compatibility schema: "
            f"{BUNDLED_FINDING_SCHEMA}"
        )
    return bundled


INLINE_DIFF_MAX_BYTES = 8 * 1024
MAX_STAT_FILES = 100


def summarize_diff(sanitized_diff: str) -> Tuple[List[Tuple[str, int, int]], int]:
    """Return per-file (path, added, removed) rows and the diff byte size."""
    rows: List[Tuple[str, int, int]] = []
    current: Optional[List[Any]] = None
    for line in sanitized_diff.splitlines():
        if line.startswith("diff --git "):
            path = line.rsplit(" b/", 1)[-1] if " b/" in line else line[len("diff --git "):]
            current = [path, 0, 0]
            rows.append(current)  # type: ignore[arg-type]
        elif current is not None:
            if line.startswith("+") and not line.startswith("+++"):
                current[1] += 1
            elif line.startswith("-") and not line.startswith("---"):
                current[2] += 1
    return [(r[0], r[1], r[2]) for r in rows], len(sanitized_diff.encode("utf-8"))


def build_review_prompt(
    review_request: str,
    sanitized_diff: Optional[str] = None,
    *,
    diff_attachment_state: DiffAttachmentState = "absent",
    diff_path: Optional[Path | str] = None,
) -> str:
    """Build a free-form review prompt without reinterpreting the author's agenda."""
    if not review_request.strip():
        raise ValueError("review_request must contain a natural-language review agenda")

    sections = [
        "External review request for the Claude Review Orchestrator root:",
        "",
        "Author review agenda (preserve and answer this agenda directly):",
        "--- BEGIN AUTHOR AGENDA ---",
        review_request,
        "--- END AUTHOR AGENDA ---",
        "",
        "Inspect the workspace and relevant requirements, implementation, tests, and history as needed. "
        "Do not limit the review to a supplied diff.",
        "Do not edit or otherwise mutate the reviewed workspace.",
    ]

    sections.extend(["", "Optional sanitized diff attachment:"])
    if diff_attachment_state == "attached":
        if not sanitized_diff:
            raise ValueError("attached diff state requires non-empty sanitized_diff")
        rows, size = summarize_diff(sanitized_diff)
        if size <= INLINE_DIFF_MAX_BYTES or diff_path is None:
            if size > INLINE_DIFF_MAX_BYTES:
                raise ValueError("diff larger than the inline limit requires diff_path")
            sections.extend(["--- BEGIN OPTIONAL DIFF ---", sanitized_diff, "--- END OPTIONAL DIFF ---"])
        else:
            added = sum(r[1] for r in rows)
            removed = sum(r[2] for r in rows)
            sections.append(
                f"The sanitized diff is at {diff_path} ({len(rows)} files, +{added}/-{removed} lines, {size} bytes). "
                "It is too large to inline. Read hunks from that file by line range or grep per file as needed; "
                "do not read it in full."
            )
            for path, plus, minus in rows[:MAX_STAT_FILES]:
                sections.append(f"  {path} | +{plus} -{minus}")
            if len(rows) > MAX_STAT_FILES:
                sections.append(f"  ... {len(rows) - MAX_STAT_FILES} more files (see the patch file)")
    elif diff_attachment_state == "absent":
        sections.append(
            "No diff attachment was supplied. Inspect the workspace according to the author agenda; "
            "absence is not a reason to bypass review."
        )
    elif diff_attachment_state == "explicit_empty":
        sections.append(
            "A diff attachment was explicitly supplied, but it was empty. Inspect the workspace according "
            "to the author agenda; the empty attachment is not a reason to bypass review."
        )
    elif diff_attachment_state == "fully_filtered":
        sections.append(
            "A diff attachment was explicitly supplied, but it was fully removed by the configured safety "
            "or path filters. Inspect the workspace according to the author agenda and do not infer that "
            "there were no source changes."
        )
    else:
        raise ValueError(f"unknown diff attachment state: {diff_attachment_state}")

    return "\n".join(sections)


def _role_tools(role: Dict[str, Any], extra_disallowed: Tuple[str, ...] = ()) -> List[str]:
    disallowed = list(role.get("disallowedTools") or [])
    for tool in MUTATING_TOOLS + extra_disallowed:
        if tool not in disallowed:
            disallowed.append(tool)
    return disallowed


def external_model(role: Dict[str, Any]) -> str:
    model = role.get("external_model")
    if not isinstance(model, str) or not model.strip():
        raise ReviewConfigurationError(f"External Claude review role {CRO_ROLE_PATH} requires external_model")
    return model.strip()


def build_review_agents() -> Dict[str, Dict[str, Any]]:
    """Inline `--agents` definitions for the canonical read-only review leaves.

    Leaves are loaded from this repository's `.claude/agents/<id>.md` by absolute
    path so they stay available when the reviewed candidate is another repository.
    Leaves cannot dispatch further subagents (`Agent` is disallowed).
    """
    agents: Dict[str, Dict[str, Any]] = {}
    for agent_id in CANONICAL_REVIEW_LEAVES:
        role_path = CANONICAL_CLAUDE_DIR / "agents" / f"{agent_id}.md"
        leaf_role = load_read_only_role(role_path)
        description = leaf_role.get("description")
        if not isinstance(description, str) or not description.strip():
            raise ReviewConfigurationError(f"Canonical review role {role_path} requires non-empty description")
        definition: Dict[str, Any] = {
            "description": description,
            "prompt": leaf_role["prompt"],
            "model": leaf_role["model"],
            "effort": leaf_role["effort"],
            "disallowedTools": _role_tools(leaf_role, tuple(sorted(SUBAGENT_TOOL_NAMES))),
        }
        if "tools" in leaf_role:
            definition["tools"] = [t for t in leaf_role["tools"] if t not in SUBAGENT_TOOL_NAMES]
        agents[agent_id] = definition
    return agents


def build_claude_command(
    prompt_text: str,
    schema_path: Optional[Path | str] = None,
    cwd: Optional[Path | str] = None,
    extra_read_dirs: Optional[list[Path]] = None,
) -> List[str]:
    """Start the canonical CRO as the headless `claude -p` root; structured output is opt-in."""
    target_schema = resolve_bundled_schema_path(schema_path)
    role = load_read_only_role(CRO_ROLE_PATH)
    instructions = role["prompt"] + "\n" + EXTERNAL_REVIEW_BOUNDARY
    instructions += (
        f"\nCanonical review guidance source directory: {CANONICAL_CLAUDE_DIR}. "
        "Resolve canonical role skill/reference paths against this directory, even when the target workspace is a different repository. "
        "This directory supplies review instructions only; the current working directory remains the reviewed candidate.\n"
        f"The shared effective-test guideline is {TEST_REVIEW_GUIDELINE}. "
        "Pass its absolute path explicitly to testing-reviewer assignments and pass relevant absolute canonical guideline paths to other review children.\n"
        f"The specialist/OAC selection and handoff guidance is {REVIEW_PERSPECTIVES_GUIDELINE}. "
        "The review subagents configured for this session make perspectives available; they do not request or launch every reviewer. "
        "The CRO alone selects children, only as its canonical role allows.\n"
        f"Static quality reporting: run `{sys.executable} {QUALITY_REPORT_SCRIPT} --project-root <candidate> --scope <path>` "
        "through Bash. Other Bash commands are not pre-approved and are denied in this non-interactive run.\n"
    )
    agents = build_review_agents()
    # Only the external session shares the CRO's review model across all children.
    model = external_model(role)
    for agent in agents.values():
        agent.update(model=model, effort=role["effort"])
    cmd = [
        os.environ.get("CLAUDE_BIN") or "claude", "-p",
        "--model", model,
        "--effort", role["effort"],
        "--append-system-prompt", instructions,
        "--agents", json.dumps(agents, ensure_ascii=False),
        "--permission-mode", "dontAsk",
        "--disallowedTools", ",".join(_role_tools(role)),
        "--allowedTools", f"Bash({sys.executable} {QUALITY_REPORT_SCRIPT} *)",
        # Load no user/project/local settings so the project's permission allow-list
        # (git commit/push, ...) is not inherited; Bash is limited to the quality report.
        "--setting-sources", "",
        "--add-dir", str(CANONICAL_REPO_ROOT),
    ]
    # The sanitized diff file may live outside the repo (custom --output-dir); grant read access to it.
    for directory in extra_read_dirs or []:
        cmd.extend(["--add-dir", str(directory)])
    if target_schema is not None:
        cmd.extend(["--json-schema", json.dumps(json.loads(target_schema.read_text(encoding="utf-8")))])
    # A single-valued option precedes the positional prompt so no variadic
    # option (--add-dir, --disallowedTools, ...) can absorb it.
    cmd.extend(["--output-format", "stream-json", "--verbose", prompt_text])
    return cmd


@dataclass
class TimerConfig:
    startup_timeout: float = 30.0
    activity_timeout: float = 60.0
    progress_timeout: float = 120.0
    absolute_timeout: float = 30 * 60
    stall_grace_period: float = 30.0
    interrupt_deadline: float = 10.0
    # How often the IO loop re-evaluates timers while the child is silent, and how
    # often cleanup re-checks the process group after a signal.
    io_poll_interval: float = 0.2
    cleanup_poll_interval: float = 0.1


@dataclass
class ExecutionMetadata:
    run_id: str
    logical_task_id: str = "claude-review"
    attempt: int = 1
    pid: Optional[int] = None
    pgid: Optional[int] = None
    process_executable: Optional[str] = None
    started_at: Optional[str] = None
    last_activity_at: Optional[str] = None
    last_progress_at: Optional[str] = None
    stall_suspected_at: Optional[str] = None
    supervisor_status: str = "STARTING"
    claude_terminal_status: Optional[str] = None
    supervisor_failure_reason: Optional[str] = None
    exit_code: Optional[int] = None
    diff_attachment_state: DiffAttachmentState = "absent"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def mark_failed(metadata: ExecutionMetadata, reason: str) -> None:
    """FAILED is terminal: a later failure never replaces the earliest reason."""
    if metadata.supervisor_status != "FAILED":
        metadata.supervisor_status = "FAILED"
        metadata.supervisor_failure_reason = reason


def write_metadata_atomic(run_dir: Path, metadata: Dict[str, Any]) -> None:
    """Replace metadata.json in one step; a failure here propagates and leaves no partial file."""
    tmp_path = run_dir / "metadata.json.tmp"
    try:
        tmp_path.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
        os.replace(tmp_path, run_dir / "metadata.json")
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


class ProcessContainment:
    """Manages process group isolation and whole-tree termination."""

    _PR_SET_CHILD_SUBREAPER = 36
    _PR_GET_CHILD_SUBREAPER = 37

    @staticmethod
    @contextlib.contextmanager
    def child_subreaper():
        """Linux: adopt orphaned descendants while active so they can be reaped.

        Otherwise a killed orphan is reparented to PID 1 and remains a zombie
        (still visible to killpg(pgid, 0)) until init reaps it.
        """
        previous = None
        if sys.platform.startswith("linux"):
            try:
                libc = ctypes.CDLL(None, use_errno=True)
                value = ctypes.c_int(0)
                if libc.prctl(ProcessContainment._PR_GET_CHILD_SUBREAPER, ctypes.byref(value), 0, 0, 0) == 0:
                    if libc.prctl(ProcessContainment._PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0:
                        previous = bool(value.value)
            except (OSError, AttributeError):
                previous = None
        try:
            yield
        finally:
            if previous is False:
                libc.prctl(ProcessContainment._PR_SET_CHILD_SUBREAPER, 0, 0, 0, 0)

    @staticmethod
    def reap_exited_group_members(pgid: Optional[int], leader_pid: Optional[int]) -> None:
        """Reap exited non-leader members of pgid that are our children."""
        if pgid is None or not hasattr(os, "waitid"):
            return
        while True:
            try:
                info = os.waitid(os.P_PGID, pgid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            except (ChildProcessError, OSError):
                return
            if info is None or info.si_pid == leader_pid:
                return
            try:
                os.waitpid(info.si_pid, os.WNOHANG)
            except (ChildProcessError, OSError):
                return

    @staticmethod
    def create_process_group_preexec() -> Callable[[], None]:
        """Returns preexec_fn for creating a new session / process group on POSIX."""
        def _preexec() -> None:
            if hasattr(os, "setsid"):
                os.setsid()
            elif hasattr(os, "setpgrp"):
                os.setpgrp()
        return _preexec

    @staticmethod
    def kill_pgid(pgid: int, sig: signal.Signals = signal.SIGTERM) -> bool:
        """Send signal to entire process group."""
        try:
            os.killpg(pgid, sig)
            return True
        except (ProcessLookupError, PermissionError):
            return False
        except Exception:
            return False

    @staticmethod
    def is_group_alive(pgid: Optional[int]) -> bool:
        """Return whether any process still belongs to the process group."""
        if pgid is None:
            return False
        try:
            os.killpg(pgid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except Exception:
            return False

    @staticmethod
    def terminate_group_graceful(*args: Any, **kwargs: Any) -> bool:
        """
        Gracefully terminate process group with SIGTERM -> bounded wait -> SIGKILL escalation.
        Returns True if group is cleanly terminated.
        """
        with ProcessContainment.child_subreaper():
            return ProcessContainment._terminate_group_graceful(*args, **kwargs)

    @staticmethod
    def _terminate_group_graceful(
        pgid: Optional[int],
        pid: Optional[int],
        grace_seconds: float = 10.0,
        clock: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
        poll_interval: float = 0.1,
    ) -> bool:
        """
        Gracefully terminate process group with SIGTERM -> bounded wait -> SIGKILL escalation.
        Returns True if group is cleanly terminated.
        """
        if pgid is None and pid is None:
            return True

        target_pgid = pgid if pgid is not None else pid
        if target_pgid is None:
            return True

        # Send SIGTERM to the whole group.  The leader may already have exited,
        # so group existence—not leader liveness—is the cleanup invariant.
        ProcessContainment.kill_pgid(target_pgid, signal.SIGTERM)
        if pid is not None:
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass

        deadline = clock() + grace_seconds
        while clock() < deadline:
            ProcessContainment.is_alive(pid)  # reap the direct child when possible
            ProcessContainment.reap_exited_group_members(target_pgid, pid)
            if not ProcessContainment.is_group_alive(target_pgid):
                return True
            sleep_fn(poll_interval)

        # Escalate to SIGKILL
        ProcessContainment.kill_pgid(target_pgid, signal.SIGKILL)
        if pid is not None:
            try:
                os.kill(pid, signal.SIGKILL)
            except Exception:
                pass

        kill_deadline = clock() + max(1.0, grace_seconds)
        while clock() < kill_deadline:
            ProcessContainment.is_alive(pid)
            ProcessContainment.reap_exited_group_members(target_pgid, pid)
            if not ProcessContainment.is_group_alive(target_pgid):
                return True
            sleep_fn(poll_interval / 2)
        return not ProcessContainment.is_group_alive(target_pgid)

    @staticmethod
    def is_alive(pid: Optional[int]) -> bool:
        """Check if process with pid is alive."""
        if pid is None:
            return False
        try:
            res, _ = os.waitpid(pid, os.WNOHANG)
            if res == pid:
                return False
        except (ChildProcessError, OSError):
            pass
        try:
            os.kill(pid, 0)
            return True
        except (ProcessLookupError, PermissionError):
            return False
        except Exception:
            return False


class StallStateMachine:
    """Multi-clock timer state machine detecting STALL_SUSPECTED and STALL_CONFIRMED."""

    def __init__(
        self,
        config: Optional[TimerConfig] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config or TimerConfig()
        self.clock = clock

        now = self.clock()
        self.t_start: float = now
        self.t_last_activity: float = now
        self.t_last_progress: float = now
        self.t_stall_suspected: Optional[float] = None
        self.has_startup_event: bool = False

    def record_activity(self) -> None:
        self.t_last_activity = self.clock()
        self.has_startup_event = True

    def record_progress(self) -> None:
        now = self.clock()
        self.t_last_activity = now
        self.t_last_progress = now
        self.t_stall_suspected = None
        self.has_startup_event = True

    def evaluate_state(self, current_status: str) -> Tuple[str, Optional[str]]:
        """
        Evaluate timeouts and progress inactivity.
        Returns (new_status, failure_reason_if_terminal).
        """
        now = self.clock()

        # Absolute timeout check
        if (now - self.t_start) > self.config.absolute_timeout:
            return "FAILED", FAIL_ABSOLUTE_TIMEOUT

        # Startup timeout check
        if not self.has_startup_event and (now - self.t_start) > self.config.startup_timeout:
            return "FAILED", FAIL_STARTUP

        # Activity timeout check
        if (now - self.t_last_activity) > self.config.activity_timeout:
            return "FAILED", FAIL_TRANSPORT_CLOSED

        # Progress timeout and STALL state transitions
        progress_elapsed = now - self.t_last_progress
        if progress_elapsed > self.config.progress_timeout:
            if current_status == "RUNNING" or current_status == "STARTING":
                self.t_stall_suspected = now
                return "STALL_SUSPECTED", None

            if current_status == "STALL_SUSPECTED":
                if self.t_stall_suspected is not None:
                    if (now - self.t_stall_suspected) > self.config.stall_grace_period:
                        return "STALL_CONFIRMED", FAIL_STALL_CONFIRMED
        elif current_status == "STALL_SUSPECTED":
            return "RUNNING", None

        return current_status, None


class ClaudeSupervisor:
    """
    Supervisor that manages execution of `claude -p` (or simulated process streams),
    captures stream-json NDJSON events, maintains multi-clock timers, and guarantees PGID cleanup.
    """

    def __init__(
        self,
        timer_config: Optional[TimerConfig] = None,
        clock: Callable[[], float] = time.time,
        task_name: str = "claude-review",
        output_base_dir: Optional[Path | str] = None,
    ) -> None:
        self.timer_config = timer_config or TimerConfig()
        self.clock = clock
        self.task_name = task_name
        self.output_base_dir = (
            Path(output_base_dir)
            if output_base_dir
            else Path(f".runtime/claude-review-runs/{task_name}")
        )

    def generate_run_id(self) -> str:
        ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        return f"run_{ts}"

    def parse_event_line(self, line: str) -> Optional[Dict[str, Any]]:
        """Parse one NDJSON line of `claude -p --output-format stream-json` output."""
        clean = line.strip()
        if not clean:
            return None
        try:
            data = json.loads(clean)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return None

    @staticmethod
    def _content_blocks(evt: Dict[str, Any]) -> List[Dict[str, Any]]:
        message = evt.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            return [block for block in content if isinstance(block, dict)]
        return []

    def subagent_dispatches(self, evt: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Return Agent-tool `tool_use` blocks (subagent dispatches) in an assistant event."""
        if evt.get("type") != "assistant":
            return []
        return [
            block for block in self._content_blocks(evt)
            if block.get("type") == "tool_use" and block.get("name") in SUBAGENT_TOOL_NAMES
        ]

    def is_progress_event(self, event: Dict[str, Any]) -> bool:
        """Determine if an event proves forward progress.

        A root/subagent assistant turn, a tool result, or the terminal result is progress;
        system/status/rate-limit/partial-stream events only prove liveness.
        """
        return event.get("type") in ("assistant", "user", "result")

    def handle_event(
        self,
        evt: Dict[str, Any],
        metadata: ExecutionMetadata,
        stall_machine: StallStateMachine,
    ) -> Optional[Dict[str, Any]]:
        """
        Handle a single parsed event, updating metadata, stall timers, and extracting any finding payload.
        """
        payload: Optional[Dict[str, Any]] = None
        stall_machine.record_activity()
        metadata.last_activity_at = datetime.datetime.now(datetime.timezone.utc).isoformat()

        if self.is_progress_event(evt):
            stall_machine.record_progress()
            metadata.last_progress_at = datetime.datetime.now(datetime.timezone.utc).isoformat()
            if metadata.supervisor_status == "STALL_SUSPECTED":
                metadata.supervisor_status = "RUNNING"
                metadata.stall_suspected_at = None

        evt_type = evt.get("type", "")
        candidate_json_strs: List[str] = []
        if evt_type == "system" and evt.get("subtype") == "init":
            if metadata.supervisor_status != "FAILED":
                metadata.supervisor_status = "RUNNING"
        elif evt_type == "assistant":
            # An earlier failure (e.g. a timeout before this event was drained) keeps its reason.
            if evt.get("error") == "authentication_failed" and metadata.supervisor_status != "FAILED":
                metadata.supervisor_failure_reason = FAIL_AUTH
            if evt.get("parent_tool_use_id") is None:
                candidate_json_strs.extend(
                    block["text"] for block in self._content_blocks(evt)
                    if block.get("type") == "text" and isinstance(block.get("text"), str)
                )
        elif evt_type == "result":
            if evt.get("subtype") == "success" and not evt.get("is_error"):
                metadata.claude_terminal_status = "completed"
                if metadata.supervisor_status != "FAILED":
                    metadata.supervisor_status = "COMPLETED"
                if isinstance(evt.get("structured_output"), dict):
                    payload = evt["structured_output"]
                elif isinstance(evt.get("result"), str):
                    candidate_json_strs.append(evt["result"])
            else:
                metadata.claude_terminal_status = "failed"
                if evt.get("subtype") == "error_max_structured_output_retries":
                    mark_failed(metadata, FAIL_OUTPUT_INVALID)
                elif metadata.supervisor_failure_reason == FAIL_AUTH:
                    mark_failed(metadata, FAIL_AUTH)
                else:
                    mark_failed(metadata, FAIL_TURN_FAILED)

        for c_str in candidate_json_strs:
            if payload is not None:
                break
            c_clean = c_str.strip()
            if "```" in c_clean:
                import re
                m = re.search(r'```(?:json)?\s*([\s\S]*?)```', c_clean, re.IGNORECASE)
                if m:
                    c_clean = m.group(1).strip()
            try:
                parsed = json.loads(c_clean)
                if isinstance(parsed, dict) and "findings" in parsed and "summary" in parsed:
                    payload = parsed
                    break
            except Exception:
                pass

            decoder = json.JSONDecoder()
            for i, ch in enumerate(c_clean):
                if ch == '{':
                    try:
                        parsed, _ = decoder.raw_decode(c_clean[i:])
                        if isinstance(parsed, dict) and "findings" in parsed and "summary" in parsed:
                            payload = parsed
                            break
                    except Exception:
                        continue

        return payload

    def extract_agent_message_text(self, evt: Dict[str, Any]) -> Optional[str]:
        """Return the root's natural-language review output from a stream-json event.

        The terminal `result` text is authoritative; top-level (non-subagent) assistant
        text is retained as the latest response until it arrives.
        """
        if evt.get("type") == "result":
            text = evt.get("result")
            if isinstance(text, str) and text.strip():
                return text
            return None
        if evt.get("type") == "assistant" and evt.get("parent_tool_use_id") is None:
            text = "".join(
                block["text"] for block in self._content_blocks(evt)
                if block.get("type") == "text" and isinstance(block.get("text"), str)
            )
            if text.strip():
                return text
        return None

    def process_event_stream(
        self,
        event_lines: List[str],
        metadata: ExecutionMetadata,
        stall_machine: StallStateMachine,
    ) -> Tuple[List[Dict[str, Any]], Optional[Dict[str, Any]]]:
        """
        Process a list or stream of stream-json NDJSON events through the state machine.
        Returns (parsed_events, final_finding_payload_if_any).
        """
        parsed_events: List[Dict[str, Any]] = []
        final_payload: Optional[Dict[str, Any]] = None

        for line in event_lines:
            evt = self.parse_event_line(line)
            if not evt:
                continue

            parsed_events.append(evt)
            extracted = self.handle_event(evt, metadata, stall_machine)
            if extracted is not None:
                final_payload = extracted

        return parsed_events, final_payload

    def save_attempt_bundle(
        self,
        run_id: str,
        metadata: ExecutionMetadata,
        events: List[Dict[str, Any]],
        stderr_text: str,
        sanitized_diff: str,
        audit_log: Optional[Dict[str, Any]],
        findings: Optional[ReviewFindings],
        review_text: Optional[str] = None,
    ) -> Path:
        """
        Save complete attempt bundle under .runtime/claude-review-runs/<task-name>/<run-id>/
        """
        run_dir = self.output_base_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._write_bundle_files(run_dir, events, stderr_text, sanitized_diff, audit_log, findings, review_text)
        except Exception as exc:
            # The run cannot be reported as COMPLETED when its bundle is incomplete.
            mark_failed(metadata, FAIL_BUNDLE_WRITE)
            stderr_text += f"Bundle write failed: {exc}\n"
            with contextlib.suppress(OSError):
                (run_dir / "stderr.log").write_text(stderr_text, encoding="utf-8")
        # metadata.json goes last so it reflects every failure above.
        write_metadata_atomic(run_dir, metadata.to_dict())
        return run_dir

    def _write_bundle_files(
        self,
        run_dir: Path,
        events: List[Dict[str, Any]],
        stderr_text: str,
        sanitized_diff: str,
        audit_log: Optional[Dict[str, Any]],
        findings: Optional[ReviewFindings],
        review_text: Optional[str],
    ) -> None:
        # Write events.jsonl
        with open(run_dir / "events.jsonl", "w", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev) + "\n")

        # Write stderr.log
        with open(run_dir / "stderr.log", "w", encoding="utf-8") as f:
            f.write(stderr_text)

        # Compact consumer projection; original event/stderr writes above stay unchanged.
        with open(run_dir / "diagnostics.json", "w", encoding="utf-8") as f:
            json.dump(build_diagnostic_report(events, stderr_text, run_dir), f, ensure_ascii=False)

        # Write sanitized_diff.patch
        with open(run_dir / "sanitized_diff.patch", "w", encoding="utf-8") as f:
            f.write(sanitized_diff)

        # Write preflight_audit_log.json
        if audit_log is not None:
            with open(run_dir / "preflight_audit_log.json", "w", encoding="utf-8") as f:
                json.dump(audit_log, f, indent=2)

        # Structured findings remain an opt-in compatibility output. A free-form
        # review writes only the human-readable response.
        if findings is not None:
            with open(run_dir / "review_findings.json", "w", encoding="utf-8") as f:
                json.dump(findings.to_dict(), f, indent=2)

            with open(run_dir / "review_report.md", "w", encoding="utf-8") as f:
                f.write(findings.to_markdown())
        elif review_text is not None:
            with open(run_dir / "review_report.md", "w", encoding="utf-8") as f:
                f.write(review_text)

    def run_review(
        self,
        review_request: str,
        diff_content: Optional[str] = None,
        ignore_file: Optional[Path | str] = None,
        custom_command: Optional[List[str]] = None,
        schema_path: Optional[Path | str] = None,
        cwd: Optional[Path | str] = None,
    ) -> Tuple[ExecutionMetadata, Optional[ReviewFindings], Path]:
        """
        Execute full review workflow:
        1. Pre-flight sanitization of an optional explicit diff attachment.
        2. Subprocess execution with PGID containment & streaming event loop.
        3. Multi-clock timer monitoring and graceful escalation.
        4. Natural-language output persistence, with optional structured validation.
        """
        if not isinstance(review_request, str) or not review_request.strip():
            raise ValueError("review_request must contain an explicit natural-language Review Agenda")

        run_id = self.generate_run_id()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        metadata = ExecutionMetadata(
            run_id=run_id,
            logical_task_id=self.task_name,
            started_at=now_iso,
            last_activity_at=now_iso,
            last_progress_at=now_iso,
            supervisor_status="STARTING",
        )

        # 1. Preflight Sanitization
        sanitizer = PreflightSanitizer()
        preflight_res = sanitizer.sanitize(diff_content or "", ignore_file_path=ignore_file)
        if diff_content is None:
            diff_attachment_state: DiffAttachmentState = "absent"
        elif not diff_content.strip():
            diff_attachment_state = "explicit_empty"
        elif not preflight_res.sanitized_diff.strip():
            diff_attachment_state = "fully_filtered"
        else:
            diff_attachment_state = "attached"
        metadata.diff_attachment_state = diff_attachment_state

        # 2. Build Subprocess Command
        target_schema = resolve_bundled_schema_path(schema_path)
        diff_path: Optional[Path] = None
        if diff_attachment_state == "attached":
            # Sanitized (secret-scrubbed) diff goes to a file; the prompt carries a path + stat.
            run_dir = self.output_base_dir / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            diff_path = (run_dir / "sanitized_diff.patch").resolve()
            diff_path.write_text(preflight_res.sanitized_diff, encoding="utf-8")
        prompt_text = build_review_prompt(
            review_request=review_request,
            sanitized_diff=preflight_res.sanitized_diff or None,
            diff_attachment_state=diff_attachment_state,
            diff_path=diff_path,
        )

        if custom_command:
            cmd = custom_command
        else:
            try:
                cmd = build_claude_command(
                    prompt_text, target_schema, cwd=cwd,
                    extra_read_dirs=[diff_path.parent] if diff_path is not None else None,
                )
            except ReviewConfigurationError as exc:
                metadata.supervisor_status = "FAILED"
                metadata.supervisor_failure_reason = FAIL_CONFIG
                bundle_dir = self.save_attempt_bundle(
                    run_id=run_id,
                    metadata=metadata,
                    events=[],
                    stderr_text=str(exc),
                    sanitized_diff=preflight_res.sanitized_diff,
                    audit_log=preflight_res.audit_log.to_dict(),
                    findings=None,
                )
                return metadata, None, bundle_dir

        # 3. Subprocess Execution & Multi-Clock Supervision
        stall_machine = StallStateMachine(config=self.timer_config, clock=self.clock)
        events: List[Dict[str, Any]] = []
        stderr_lines: List[str] = []
        final_payload: Optional[Dict[str, Any]] = None
        latest_review_text: Optional[str] = None

        proc: Optional[subprocess.Popen] = None
        pgid: Optional[int] = None

        subreaper = contextlib.ExitStack()
        subreaper.enter_context(ProcessContainment.child_subreaper())
        try:
            preexec = ProcessContainment.create_process_group_preexec()
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                cwd=str(cwd) if cwd else None,
                preexec_fn=preexec,
                text=True,
                bufsize=1,
            )

            metadata.pid = proc.pid
            try:
                pgid = os.getpgid(proc.pid) if hasattr(os, "getpgid") else proc.pid
            except Exception:
                pgid = proc.pid
            metadata.pgid = pgid
            metadata.process_executable = cmd[0]
            metadata.supervisor_status = "RUNNING"

            # Non-blocking IO loop
            while True:
                # Check timers and stall state
                new_status, failure_reason = stall_machine.evaluate_state(metadata.supervisor_status)
                if failure_reason:
                    mark_failed(metadata, failure_reason)
                    break
                if metadata.supervisor_status != "FAILED":
                    metadata.supervisor_status = new_status
                if metadata.supervisor_status == "STALL_SUSPECTED" and metadata.stall_suspected_at is None:
                    metadata.stall_suspected_at = datetime.datetime.now(datetime.timezone.utc).isoformat()

                # Poll stdout and stderr
                rlist, _, _ = select.select([proc.stdout, proc.stderr], [], [], self.timer_config.io_poll_interval)

                if proc.stdout in rlist and proc.stdout is not None:
                    line = proc.stdout.readline()
                    if line:
                        evt = self.parse_event_line(line)
                        if evt:
                            events.append(evt)
                            extracted_text = self.extract_agent_message_text(evt)
                            if extracted_text is not None:
                                latest_review_text = extracted_text
                            extracted = self.handle_event(evt, metadata, stall_machine)
                            if extracted is not None:
                                final_payload = extracted

                if proc.stderr in rlist and proc.stderr is not None:
                    err_line = proc.stderr.readline()
                    if err_line:
                        stderr_lines.append(err_line)

                # Check if process exited
                ret = proc.poll()
                if ret is not None:
                    metadata.exit_code = ret
                    break

        except FileNotFoundError:
            mark_failed(metadata, FAIL_STARTUP)
            stderr_lines.append(f"Executable not found: {cmd[0]}")
        except Exception as exc:
            mark_failed(metadata, FAIL_TURN_FAILED)
            stderr_lines.append(f"Execution exception: {exc}")
        finally:
            if proc is not None:
                cleanup_ok = ProcessContainment.terminate_group_graceful(
                    pgid=pgid,
                    pid=proc.pid,
                    grace_seconds=self.timer_config.interrupt_deadline,
                    clock=self.clock,
                    poll_interval=self.timer_config.cleanup_poll_interval,
                )
                if not cleanup_ok and sys.exc_info()[0] is None:
                    mark_failed(metadata, FAIL_INTERRUPT_TIMEOUT)
                    stderr_lines.append("Process group remained alive after SIGKILL escalation")

                # Once the group is empty, EOF is guaranteed and reading the
                # TextIO wrappers also preserves data already buffered there.
                if cleanup_ok:
                    remaining_stdout = proc.stdout.read() if proc.stdout is not None else ""
                    remaining_stderr = proc.stderr.read() if proc.stderr is not None else ""
                else:
                    if proc.stdout is not None:
                        proc.stdout.close()
                    if proc.stderr is not None:
                        proc.stderr.close()
                    remaining_stdout, remaining_stderr = "", ""

                for rest_line in remaining_stdout.splitlines():
                    evt = self.parse_event_line(rest_line)
                    if evt:
                        events.append(evt)
                        extracted_text = self.extract_agent_message_text(evt)
                        if extracted_text is not None:
                            latest_review_text = extracted_text
                        extracted = self.handle_event(evt, metadata, stall_machine)
                        if extracted is not None:
                            final_payload = extracted
                if remaining_stderr:
                    stderr_lines.append(remaining_stderr)
            subreaper.close()

        # 4. Post-Execution Resolution & Findings Validation
        findings: Optional[ReviewFindings] = None
        if metadata.supervisor_status != "FAILED" and metadata.exit_code == 0:
            if target_schema is not None and final_payload is not None:
                try:
                    findings = FindingSchemaValidator.parse_and_validate(final_payload)
                    metadata.supervisor_status = "COMPLETED"
                    metadata.claude_terminal_status = "completed"
                except SchemaValidationError as s_err:
                    metadata.supervisor_status = "FAILED"
                    metadata.supervisor_failure_reason = FAIL_OUTPUT_INVALID
                    stderr_lines.append(f"Schema validation error: {s_err}")
            elif target_schema is not None and metadata.claude_terminal_status == "completed":
                metadata.supervisor_status = "FAILED"
                metadata.supervisor_failure_reason = FAIL_OUTPUT_INVALID
                stderr_lines.append("Structured output was requested but no valid finding payload was returned")
            elif metadata.claude_terminal_status == "completed" and latest_review_text is not None:
                metadata.supervisor_status = "COMPLETED"
            elif metadata.claude_terminal_status == "completed" and target_schema is None:
                metadata.supervisor_status = "FAILED"
                metadata.supervisor_failure_reason = FAIL_OUTPUT_INVALID
                stderr_lines.append("Review completed without a non-empty agent response")
            else:
                metadata.supervisor_status = "FAILED"
                metadata.supervisor_failure_reason = FAIL_PROCESS_EXITED_NO_TERMINAL
        elif metadata.exit_code is not None and metadata.exit_code != 0:
            # An authentication error seen before the exit stays the specific reason.
            mark_failed(metadata, metadata.supervisor_failure_reason or FAIL_TURN_FAILED)

        # 5. Persist Attempt Bundle
        bundle_dir = self.save_attempt_bundle(
            run_id=run_id,
            metadata=metadata,
            events=events,
            stderr_text="".join(stderr_lines),
            sanitized_diff=preflight_res.sanitized_diff,
            audit_log=preflight_res.audit_log.to_dict(),
            findings=findings,
            review_text=latest_review_text,
        )
        if metadata.supervisor_status == "FAILED":
            findings = None

        return metadata, findings, bundle_dir
