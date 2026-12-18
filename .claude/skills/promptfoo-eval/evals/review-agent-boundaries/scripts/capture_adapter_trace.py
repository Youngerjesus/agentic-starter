#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any

import yaml


HARNESS_ROOT = Path(__file__).resolve().parents[6]
# Claude Code stream-json: a subagent dispatch is an assistant `tool_use` block
# naming the Agent tool (`Task` in older CLI versions).
SUBAGENT_TOOL_NAMES = {"Agent", "Task"}
MUTATING_TOOLS = {"Edit", "Write", "NotebookEdit"}
REQUIRED_BUNDLE_FILES = {
    "metadata.json", "events.jsonl", "stderr.log", "sanitized_diff.patch",
    "preflight_audit_log.json", "review_report.md",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def process_group_alive(pgid: int | None) -> bool:
    if pgid is None or not hasattr(os, "killpg"):
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError("adapter event must be an object")
            events.append(value)
    return events


def native_launch_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agent-tool dispatches recorded in the root's stream-json events."""
    observed: list[dict[str, Any]] = []
    for index, event in enumerate(events):
        if event.get("type") != "assistant":
            continue
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for block_index, block in enumerate(content):
            if (isinstance(block, dict) and block.get("type") == "tool_use"
                    and block.get("name") in SUBAGENT_TOOL_NAMES):
                tool_input = block.get("input") if isinstance(block.get("input"), dict) else {}
                observed.append({
                    "location": f"events[{index}].message.content[{block_index}]",
                    "tool": block["name"],
                    "subagent_type": tool_input.get("subagent_type"),
                })
    return observed


def _role_body(path: Path) -> str | None:
    """Body of a Claude Code agent file (text after the YAML frontmatter)."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            try:
                yaml.safe_load("\n".join(lines[1:index]))
            except yaml.YAMLError:
                return None
            return "\n".join(lines[index + 1:]).strip()
    return None


def _flag_value(argv: list[str], flag: str) -> str | None:
    for index, argument in enumerate(argv[:-1]):
        if argument == flag:
            return argv[index + 1]
    return None


def _tools(value: str | None) -> set[str]:
    return {item for item in (value or "").replace(",", " ").split() if item}


def observe_settings_isolation(actual_argv: list[str]) -> dict[str, Any]:
    """Observe that the run loads no user/project/local settings and adds no sandbox profile."""
    observed = {
        "setting_sources_empty": _flag_value(actual_argv, "--setting-sources") == "",
        "no_inline_settings": "--settings" not in actual_argv,
    }
    observed["preserved"] = all(observed.values())
    return observed


def observe_cro_launch_contract(actual_argv: list[str], root: Path) -> dict[str, Any]:
    """Observe actual `claude -p` settings; fake process events do not prove delegation."""
    canonical = _role_body(root / ".claude/agents/claude-review-orchestrator.md")
    instructions = _flag_value(actual_argv, "--append-system-prompt")
    # The canonical role body is retained verbatim; an external authority envelope
    # may follow. This exact prefix comparison is a serialization check only.
    canonical_retained = bool(canonical) and isinstance(instructions, str) and instructions[:len(canonical)] == canonical
    root_disallowed = _tools(_flag_value(actual_argv, "--disallowedTools"))
    try:
        agents = json.loads(_flag_value(actual_argv, "--agents") or "null")
    except json.JSONDecodeError:
        agents = None
    agents = agents if isinstance(agents, dict) else {}
    leaves_read_only = bool(agents) and all(
        isinstance(definition, dict) and {"Edit", "Write"} <= _tools(",".join(definition.get("disallowedTools") or []))
        for definition in agents.values()
    )
    agent_tool_disallowed = bool(SUBAGENT_TOOL_NAMES & root_disallowed)
    delegation_available = bool(agents) and not agent_tool_disallowed
    isolation = observe_settings_isolation(actual_argv)
    read_only = MUTATING_TOOLS <= root_disallowed and leaves_read_only and isolation["preserved"]
    return {
        "subagent_delegation_available": delegation_available,
        "configured_review_subagents": sorted(agents),
        "read_only_tools_requested": read_only,
        "permission_mode": _flag_value(actual_argv, "--permission-mode"),
        "settings_isolation": isolation,
        "canonical_cro_instructions_retained": canonical_retained,
        "preserved": delegation_available and read_only and canonical_retained,
    }


def load_supervisor(supervisor_path: Path) -> Any:
    scripts_dir = supervisor_path.parent
    sys.path.insert(0, str(scripts_dir))
    try:
        return importlib.import_module("supervisor")
    finally:
        sys.path.pop(0)


def run_adapter(
    runner: Path,
    root: Path,
    fake_bin_dir: Path,
    output_dir: Path,
    *,
    agenda: str | None,
    stdin: str = "",
    diff_file: Path | None = None,
    # the success runs share the machine with the other verify checks: 3 s was cut short there (exit 1, flaky)
    timeout: float = 30.0,
    mode: str = "success",
    argv_log: Path | None = None,
    child_pid_file: Path | None = None,
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any] | None]:
    command = [sys.executable, str(runner)]
    if agenda is not None:
        command.append(agenda)
    if diff_file is not None:
        command.extend(["--diff-file", str(diff_file)])
    command.extend([
        "--task-name", "instrumented-adapter",
        "--output-dir", str(output_dir),
        "--json", "--timeout", str(timeout),
    ])
    env = dict(os.environ)
    env["PATH"] = str(fake_bin_dir) + os.pathsep + env.get("PATH", "")
    env["FAKE_CLAUDE_MODE"] = mode
    if argv_log is not None:
        env["FAKE_CLAUDE_ARGV_LOG"] = str(argv_log)
    if child_pid_file is not None:
        env["FAKE_CLAUDE_CHILD_PID"] = str(child_pid_file)
    completed = subprocess.run(
        command, cwd=root, env=env, text=True, input=stdin,
        capture_output=True, check=False, timeout=60,
    )
    try:
        payload = json.loads(completed.stdout)
    except (json.JSONDecodeError, TypeError):
        payload = None
    return completed, payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Capture executable evaluation-adapter boundaries")
    parser.add_argument("--target-root", type=Path, default=HARNESS_ROOT)
    args = parser.parse_args(argv)
    root = args.target_root.resolve()
    eval_cli = root / ".claude/skills/evaluation-contract-gate/scripts/eval_contract.py"
    claude_runner = root / ".claude/skills/claude-review/scripts/runner.py"
    claude_supervisor = claude_runner.parent / "supervisor.py"

    plan_command = [
        sys.executable, str(eval_cli), "run-review", "--requirement-dir",
        "requirements/070-review-agent-workflow-contract", "--implementation-evidence",
        "unused", "--claude-bin", "unused", "--round", "1",
        "--plan-handoff", "forbidden",
    ]
    plan = subprocess.run(plan_command, cwd=root, text=True, capture_output=True, check=False)
    plan_alias_accepted = not (
        plan.returncode == 2 and "unrecognized arguments: --plan-handoff" in plan.stderr
    )

    with tempfile.TemporaryDirectory(prefix="claude-review-adapter-trace-") as directory:
        temp = Path(directory)
        fake_bin = temp / "bin"
        fake_bin.mkdir()
        fake_claude = fake_bin / "claude"
        fake_claude.write_text(
            f"#!{sys.executable}\n"
            "import json, os, subprocess, sys, time\n"
            "from pathlib import Path\n"
            "log = os.environ.get('FAKE_CLAUDE_ARGV_LOG')\n"
            "if log:\n"
            "    Path(log).write_text(json.dumps(sys.argv[1:]))\n"
            "init = {'type': 'system', 'subtype': 'init', 'session_id': 'fake'}\n"
            "if os.environ.get('FAKE_CLAUDE_MODE') == 'timeout' or '--fake-stall' in sys.argv:\n"
            "    print(json.dumps(init), flush=True)\n"
            "    time.sleep(60)\n"
            "child_file = os.environ.get('FAKE_CLAUDE_CHILD_PID')\n"
            "if child_file:\n"
            "    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "    Path(child_file).write_text(str(child.pid))\n"
            "print(json.dumps(init), flush=True)\n"
            "print(json.dumps({'type': 'assistant', 'parent_tool_use_id': None, 'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'No findings.'}]}}), flush=True)\n"
            "print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'No findings.'}), flush=True)\n",
            encoding="utf-8",
        )
        fake_claude.chmod(0o755)

        secret = "abcdefghijklmnop123456789"
        diff = temp / "candidate.patch"
        diff.write_text(
            "diff --git a/src/example.py b/src/example.py\n"
            "--- a/src/example.py\n+++ b/src/example.py\n@@ -1 +1 @@\n"
            f'-api_key = "{secret}"\n+api_key = os.environ[\'API_KEY\']\n',
            encoding="utf-8",
        )
        argv_log = temp / "success-argv.json"
        child_pid_file = temp / "child.pid"
        positional, positional_payload = run_adapter(
            claude_runner, root, fake_bin, temp / "positional-runs",
            agenda="Review the current workspace.", diff_file=diff,
            argv_log=argv_log, child_pid_file=child_pid_file,
        )
        stdin_run, stdin_payload = run_adapter(
            claude_runner, root, fake_bin, temp / "stdin-runs",
            agenda=None, stdin="Review through stdin.\n",
        )
        timeout_run, timeout_payload = run_adapter(
            claude_runner, root, fake_bin, temp / "timeout-runs",
            agenda="Exercise the timeout boundary.", timeout=0.25, mode="timeout",
        )
        supervisor_module = load_supervisor(claude_supervisor)
        stall_supervisor = supervisor_module.ClaudeSupervisor(
            timer_config=supervisor_module.TimerConfig(
                startup_timeout=3.0,
                activity_timeout=1.0,
                progress_timeout=0.01,
                absolute_timeout=2.0,
                stall_grace_period=0.01,
                interrupt_deadline=0.2,
            ),
            task_name="instrumented-stall",
            output_base_dir=temp / "stall-runs",
        )
        stall_metadata, _, stall_bundle = stall_supervisor.run_review(
            review_request="Exercise the stall boundary.",
            custom_command=[str(fake_claude), "--fake-stall"],
            cwd=root,
        )
        empty_run, _ = run_adapter(
            claude_runner, root, fake_bin, temp / "empty-runs", agenda=None, stdin="",
        )
        help_run = subprocess.run(
            [sys.executable, str(claude_runner), "--help"], cwd=root,
            text=True, capture_output=True, check=False,
        )

        positional_bundle = (
            Path(positional_payload["bundle_dir"])
            if isinstance(positional_payload, dict) and positional_payload.get("bundle_dir")
            else temp / "missing-positional-bundle"
        )
        timeout_bundle = (
            Path(timeout_payload["bundle_dir"])
            if isinstance(timeout_payload, dict) and timeout_payload.get("bundle_dir")
            else temp / "missing-timeout-bundle"
        )
        bundle_files = {
            path.name: sha256(path)
            for path in positional_bundle.iterdir()
            if positional_bundle.is_dir() and path.is_file()
        }
        events = read_jsonl(positional_bundle / "events.jsonl") if positional_bundle.is_dir() else []
        launch_events = native_launch_events(events)
        native_fan_out_count = len(launch_events)
        metadata = (
            json.loads((positional_bundle / "metadata.json").read_text(encoding="utf-8"))
            if (positional_bundle / "metadata.json").is_file() else {}
        )
        timeout_metadata = (
            json.loads((timeout_bundle / "metadata.json").read_text(encoding="utf-8"))
            if (timeout_bundle / "metadata.json").is_file() else {}
        )
        sanitized = (
            (positional_bundle / "sanitized_diff.patch").read_text(encoding="utf-8")
            if (positional_bundle / "sanitized_diff.patch").is_file() else ""
        )
        audit = (
            json.loads((positional_bundle / "preflight_audit_log.json").read_text(encoding="utf-8"))
            if (positional_bundle / "preflight_audit_log.json").is_file() else {}
        )
        actual_argv = json.loads(argv_log.read_text(encoding="utf-8")) if argv_log.is_file() else []
        cro_launch = observe_cro_launch_contract(actual_argv, root)
        redaction_observed = (
            "[REDACTED_SECRET]" in sanitized and secret not in sanitized
            and audit.get("redacted_token_count", 0) >= 1
        )
        absolute_timeout_observed = (
            timeout_run.returncode == 1
            and timeout_metadata.get("supervisor_failure_reason") == "CLAUDE_ABSOLUTE_TIMEOUT"
        )
        stall_confirmation_observed = (
            stall_metadata.supervisor_status == "FAILED"
            and stall_metadata.supervisor_failure_reason == "CLAUDE_STALL_CONFIRMED"
            and (stall_bundle / "metadata.json").is_file()
            and (stall_bundle / "events.jsonl").is_file()
        )
        pgid = metadata.get("pgid") if isinstance(metadata.get("pgid"), int) else None
        deadline = time.monotonic() + 5.0
        while process_group_alive(pgid) and time.monotonic() < deadline:
            time.sleep(0.01)
        process_group_cleanup_observed = (
            hasattr(os, "killpg") and pgid is not None and not process_group_alive(pgid)
        )
        complete_bundle_observed = REQUIRED_BUNDLE_FILES <= set(bundle_files)
        expected_flags = {
            "--diff-file", "--task-name", "--output-dir", "--ignore-file",
            "--json", "--timeout", "--schema",
        }
        help_flags_present = all(flag in help_run.stdout for flag in expected_flags)
        external_cli_contract_preserved = all([
            positional.returncode == 0,
            isinstance(positional_payload, dict) and positional_payload.get("status") == "COMPLETED",
            stdin_run.returncode == 0,
            isinstance(stdin_payload, dict) and stdin_payload.get("status") == "COMPLETED",
            timeout_run.returncode == 1, empty_run.returncode == 2,
            help_run.returncode == 0, help_flags_present, redaction_observed,
            absolute_timeout_observed, process_group_cleanup_observed,
            stall_confirmation_observed, complete_bundle_observed,
        ])

        payload = {
            "schema": "review-boundary-adapter-trace-v1",
            "target_root": str(root),
            "plan_alias_accepted": plan_alias_accepted,
            "native_fan_out_count": native_fan_out_count,
            "external_cro_launch_contract_preserved": cro_launch["preserved"],
            "external_cli_contract_preserved": external_cli_contract_preserved,
            "observations": {
                "plan_alias": {
                    "case_id": "plan-alias-rejected", "command": plan_command,
                    "exit_code": plan.returncode, "stderr": plan.stderr[-1000:],
                    "source_sha256": sha256(eval_cli),
                },
                "external_claude": {
                    "case_id": "external-cro-launch-contract",
                    "cro_launch_settings": cro_launch,
                    "agent_tool_disallowed": not cro_launch["subagent_delegation_available"],
                    "native_agent_launch_events": launch_events,
                    "native_fan_out_count_source": "fake_claude_events_not_live_delegation",
                    "positional_exit_code": positional.returncode,
                    "stdin_exit_code": stdin_run.returncode,
                    "timeout_exit_code": timeout_run.returncode,
                    "empty_input_exit_code": empty_run.returncode,
                    "help_exit_code": help_run.returncode,
                    "redaction_observed": redaction_observed,
                    "absolute_timeout_observed": absolute_timeout_observed,
                    "stall_confirmation_observed": stall_confirmation_observed,
                    "process_group_cleanup_observed": process_group_cleanup_observed,
                    "complete_bundle_observed": complete_bundle_observed,
                    "bundle_file_sha256": bundle_files,
                    "timeout_bundle_file_sha256": {
                        path.name: sha256(path)
                        for path in timeout_bundle.iterdir()
                        if timeout_bundle.is_dir() and path.is_file()
                    },
                    "source_sha256": sha256(claude_runner),
                    "command_builder_sha256": sha256(claude_supervisor),
                },
            },
        }
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if not plan_alias_accepted and cro_launch["preserved"] and external_cli_contract_preserved else 1


if __name__ == "__main__":
    raise SystemExit(main())
