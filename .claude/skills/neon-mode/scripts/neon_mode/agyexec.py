"""One agy attempt: the argument list and its check (AC-004), the process in its own group, and what its output
means (AC-006: ok, transient, lasting; AC-004: violation)."""
from __future__ import annotations

import json
import re
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import agy_login
from .agy_home import scrubbed_env
from .agy_output import read_agy_stream
from .agy_model import quota_failure

from .runtime import Runtime
from .store import kill_group

OK, TRANSIENT, LASTING, VIOLATION = "ok", "transient", "lasting", "violation"
REQUIRED = ("--model", "--mode", "--sandbox", "--output-format", "--disable-slash-commands", "-p")
VALUE_FLAGS = ("--model", "--mode", "--output-format", "-r", "-p")
BARE_FLAGS = ("--sandbox", "--disable-slash-commands")
END_LINE = re.compile(r"^NEON-END:\s*([a-z-]+)\s*$")


def build_argv(config: dict[str, Any], prompt: str, conversation: str | None) -> list[str]:
    """Measured on agy 1.5.17 (tests/fixtures/m7-*, 2026-11-25): with `--disable-slash-commands` agy warns that
    `--mode plan` has no effect, and plan mode's planning step is indeed not applied, yet the work folder stayed
    empty: the first write or command of each probe was denied (headless request-review); one command after a denied
    write was reported DONE without leaving its file (m7-argv-current). The same argv without `--mode plan` wrote the
    file and ran the command. Without `--disable-slash-commands` plan mode applies, but agy
    then writes its plan file into HOME on every call and expands slash commands found inside the prompt (a `/plan`
    in the text was expanded). So both flags stay; `classify` checks the effective mode each attempt shows."""
    argv = [str(config["agy_executable"]), "--model", str(config["model"]), "--mode", "plan", "--sandbox",
            "--output-format", "stream-json", "--disable-slash-commands"]
    if conversation:
        argv += ["-r", conversation]
    return argv + ["-p", prompt]


def check_argv(argv: list[str], config: dict[str, Any], own_conversations: set[str]) -> list[str]:
    """Problems of an assembled agy argument list; [] when it is exactly the allowed form: the configured model,
    plan mode, sandbox, stream-json output, slash commands off, `-r` only with a conversation of this run, the
    prompt last. Any other flag (permission skipping, another mode, --settings, --add-dir, ...) is a problem."""
    problems = []
    if not argv or argv[0] != str(config["agy_executable"]):
        problems.append(f"the program is not the configured agy ({argv[:1]})")
    seen: dict[str, str | None] = {}
    rest = argv[1:]
    index = 0
    while index < len(rest):
        token = rest[index]
        if token in seen:
            problems.append(f"{token} given twice")
        if token in BARE_FLAGS:
            seen[token] = None
            index += 1
        elif token in VALUE_FLAGS and index + 1 < len(rest):
            seen[token] = rest[index + 1]
            if token == "-p" and index + 2 != len(rest):
                problems.append("the prompt (-p) is not the last argument")
            index += 2
        else:
            problems.append(f"forbidden argument {token!r}")
            index += 1
    problems += [f"{flag} is missing" for flag in REQUIRED if flag not in seen]
    if seen.get("--model", config["model"]) != config["model"]:
        problems.append(f"--model {seen['--model']} is not the configured {config['model']}")
    if seen.get("--mode", "plan") != "plan":
        problems.append(f"--mode {seen['--mode']} (only plan is allowed)")
    if seen.get("--output-format", "stream-json") != "stream-json":
        problems.append(f"--output-format {seen['--output-format']} (only stream-json)")
    if "-r" in seen and seen["-r"] not in own_conversations:
        problems.append(f"-r {seen['-r']} is not a conversation of this run")
    return problems


@dataclass
class Attempt:
    returncode: int | None
    timed_out: bool
    stdout: str
    stderr: str
    pid: int


def run_agy(rt: Runtime, argv: list[str], home: Path, workdir: Path, out: Path,
            on_start: Callable[[subprocess.Popen], None]) -> Attempt:
    """Run agy in its own process group with HOME = the run's HOME (`runs.py`: `agy_home.make_plain_home`, the token
    paths blocked), in an empty working folder; its output goes to `out`.stdout / .stderr. stdin is a closed pipe
    (`agy_login.closed_stdin`: never /dev/null, so a lost login ends the call instead of opening a browser). On the
    time limit the whole group is killed and reaped."""
    stdout_path, stderr_path = out.with_suffix(".stdout"), out.with_suffix(".stderr")
    with open(stdout_path, "wb") as so, open(stderr_path, "wb") as se:
        # SIGTERM waits until the process is known to the handler (on_start), so it can never leave agy running.
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
        try:
            with agy_login.closed_stdin() as stdin:
                proc = subprocess.Popen(argv, cwd=workdir, env=scrubbed_env({"HOME": str(home)}),
                                        stdin=stdin, stdout=so, stderr=se, preexec_fn=_unblock_sigterm,
                                        **agy_login.SESSION)
            on_start(proc)
        finally:
            signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
        code = rt.wait_agy(proc, float(rt.config["timeout_seconds"]))
        if code is None:
            kill_group(proc.pid)
            proc.wait()
    return Attempt(code, code is None, stdout_path.read_text(encoding="utf-8", errors="replace"),
                   stderr_path.read_text(encoding="utf-8", errors="replace"), proc.pid)


def _unblock_sigterm() -> None:
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})


def reply_end(text: str) -> str | None:
    lines = [line for line in text.strip().splitlines() if line.strip()]
    found = END_LINE.match(lines[-1].strip()) if lines else None
    return found.group(1) if found else None


def classify(config: dict[str, Any], attempt: Attempt) -> dict[str, Any]:
    """{"kind": ok|transient|lasting|violation, "reason", "stream" facts}. Tool use is read first and fails closed
    (any step that is not clean and not an allowed read, or any denied action, is a violation; the steps agy reports
    DONE are named as successful writes or runs); then the effective mode the init event shows (a permission mode
    other than `expected_permission_mode`, or any expanded slash command, is a violation; a reply whose stream shows
    no permission mode is one too); then the lasting marks on a failed call; then the transient failures (time
    limit, exit or status failure, empty reply, a reply without its NEON-END line)."""
    stream = read_agy_stream(attempt.stdout, tuple(config["clean_step_types"]), tuple(config["error_step_types"]),
                             tuple(config["allowed_read_tools"]))
    init = _init(attempt.stdout)
    done = _done_tools(attempt.stdout, tuple(config["allowed_read_tools"]))
    facts = {"conversation_id": stream.conversation_id, "tool_names": stream.tool_names,
             "denied_actions": stream.denied_actions, "allowed_reads": stream.allowed_calls, "usage": stream.usage,
             "stream_problem": stream.problem, "done_tools": done,
             "permission_mode": init.get("permission_mode") if init else None}

    def out(kind: str, reason: str, **more: Any) -> dict[str, Any]:
        return {"kind": kind, "reason": reason, **facts, **more}
    expected = config["expected_permission_mode"]
    found = []
    if stream.used_tools:
        found.append(f"허용 밖 도구({', '.join(map(str, stream.tool_names)) or 'denied actions'})")
    if done:
        found.append(f"성공한 쓰기·실행({', '.join(done)})")
    mode, expanded = (init.get("permission_mode"), init.get("expanded_commands")) if init else (None, None)
    if mode is not None and mode != expected:
        found.append(f"실제 권한 모드 {mode}(기대 {expected})")
    if expanded:
        found.append(f"슬래시 명령 펼침({', '.join(str(c.get('name') if isinstance(c, dict) else c) for c in expanded)})")
    if found:
        return out(VIOLATION, "AC-004 위반: " + "; ".join(found))
    if attempt.timed_out:
        return out(TRANSIENT, "시간 초과")
    status = _result_status(attempt.stdout)
    if attempt.returncode != 0 or not stream.complete or status != "SUCCESS":
        text = attempt.stdout + "\n" + attempt.stderr
        if quota_failure(attempt.stdout, attempt.stderr):
            return out(LASTING, "사용량 한도")
        if any(mark in text for mark in config["model_missing_marks"]):
            return out(LASTING, "모델 없음")
        if any(mark.lower() in text.lower() for mark in config["auth_marks"]):
            return out(LASTING, "인증 실패")
        return out(TRANSIENT, f"호출 실패(종료 {attempt.returncode}, status {status}, {stream.problem or 'stream 온전'})")
    response = _response(attempt.stdout)
    if not response.strip():
        return out(TRANSIENT, "빈 응답")
    end = reply_end(response)
    if end not in config["reply_end_kinds"]:
        return out(TRANSIENT, "꼴 오류(NEON-END 줄 없음)")
    if facts["permission_mode"] is None:
        return out(VIOLATION, f"AC-004 위반: 실제 권한 모드를 확인할 수 없음(init에 permission_mode 없음, 기대 {expected})")
    return out(OK, "", response=response, end=end)


def _events(stdout: str) -> list[dict[str, Any]]:
    events = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _init(stdout: str) -> dict[str, Any] | None:
    """The first init event's fields (agy's effective model, permission mode and expanded commands), None without
    one."""
    for event in _events(stdout):
        if event.get("event") == "init":
            return event["init"] if isinstance(event.get("init"), dict) else {}
    return None


def _done_tools(stdout: str, allowed: tuple[str, ...]) -> list[str]:
    """Tool steps other than the allowed reads that agy reports DONE, in order, each step once."""
    names, seen = [], set()
    for event in _events(stdout):
        step = event.get("step_update")
        if (isinstance(step, dict) and step.get("step_type") == "tool" and step.get("state") == "DONE"
                and step.get("tool_name") not in allowed and step.get("step_index") not in seen):
            seen.add(step.get("step_index"))
            names.append(str(step.get("tool_name")))
    return names


def _result(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("event") == "result" and isinstance(event.get("result"), dict):
            return event["result"]
    return {}


def _result_status(stdout: str) -> str | None:
    return _result(stdout).get("status")


def _response(stdout: str) -> str:
    value = _result(stdout).get("response")
    return value if isinstance(value, str) else ""
