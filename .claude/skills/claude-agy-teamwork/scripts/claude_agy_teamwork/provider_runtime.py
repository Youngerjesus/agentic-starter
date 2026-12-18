"""Provider process orchestration and stable public boundaries."""
from __future__ import annotations

import copy
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Sequence
from urllib.parse import unquote, urlparse
from jsonschema import Draft202012Validator
from claude_agy_teamwork.execution_unit import ExecutionUnitSupervisor
from claude_agy_teamwork.round_state import (
    AuditExecutionResult,
    FinishResult,
    FindingArbiterResult,
    FindingDecision,
)
from claude_agy_teamwork.security import SecurityGuard, capture_candidate_identity

from claude_agy_teamwork.provider_authority import (
    _current_transcript_finish,
)
from claude_agy_teamwork.provider_controls import (
    _quota_failure,
    individual_quota_error,
)
from claude_agy_teamwork.provider_history import (
    combine_interrupted_native_boost_stream,
    combine_native_boost_streams,
)
from claude_agy_teamwork.provider_parser import (
    _parse_agy_stream,
)
from claude_agy_teamwork.provider_audit import (
    run_reviewer_probe,
    to_strict_json_schema,
    validate_review_bundle_structure,
    _arbiter_schema,
    build_execution_leaf_spec,
    build_finding_arbiter_prompt,
    CLAUDE_AUDIT_SCHEMA,
    _AUDIT_VALIDATOR,
    build_claude_audit_prompt,
    run_read_only_audit,
    run_finding_arbiter,
)
from claude_agy_teamwork.provider_authority import (
    _current_transcript_finish,
    _native_parent_evidence,
)
from claude_agy_teamwork.provider_controls import (
    CURRENT_CANDIDATE_DIGEST,
    CURRENT_ROUND_DIR,
    FORBIDDEN_MUTATION_DIR_PARTS,
    ALLOWED_IMPLEMENTATION_CODE_EXTENSIONS,
    PLACEHOLDER_VALUES,
    AGY_DEFAULT_MODEL,
    AGY_SONNET_MODEL,
    AGY_SONNET_MEDIUM_MODEL,
    AGY_SUPPORTED_MODELS,
    RECOVERABLE_AGY_ERROR_CODES,
    RECOVERABLE_AGY_ERROR_MESSAGES,
    RECOVERABLE_AGY_WRAPPED_503_ERROR,
    RECOVERABLE_AGY_WRAPPED_500_ERROR,
    RECOVERABLE_AGY_WRAPPED_QUOTA_429,
    RECOVERABLE_AGY_UNWRAPPED_QUOTA,
    RECOVERABLE_AGY_BROKEN_PIPE_PREFIX,
    RECOVERABLE_AGY_POST_FINISH_RESET,
    _strings,
    AGY_FINISH_SCHEMA,
    _FINISH_VALIDATOR,
    RISK_ASSESSMENT_SCHEMA,
    VERIFIER_ASSESSMENT_SCHEMA,
    EXTERNAL_SMOKE_SCHEMA,
    REPRODUCTION_CASE_SCHEMA,
    CLAUDE_FINDING_SCHEMA,
    BOUND_LEAF_REVIEW_SCHEMA,
    CLAUDE_REVIEW_BUNDLE_SCHEMA,
    CLAUDE_REVIEW_SCHEMA,
    _CLAUDE_VALIDATOR,
    STOP_HOOK_REASON,
    evaluate_stop_payload,
    _STOP_HOOK_SCRIPT_CONTENT,
    ensure_controls_directory,
    build_agy_argv,
    individual_quota_error,
    _quota_failure,
    _recoverable_agy_error,
)
from claude_agy_teamwork.provider_history import (
    combine_native_boost_streams,
    RESTART_STOP_NOTICE,
    _interrupted_native_records,
    _restart_stop_marker,
    require_interrupted_native_boost_stop,
    require_completed_interrupted_native_boost,
    combine_interrupted_native_boost_stream,
    require_native_boost_messages_safe,
    require_native_boost_settled,
)
from claude_agy_teamwork.provider_parser import (
    _parse_agy_stream,
    parse_agy_stream,
    extract_root_native_finish,
)
from claude_agy_teamwork.provider_settlement import (
    _native_tail_safe,
    _native_message_fields,
    _native_background_notice,
    _native_command_finished,
    _require_native_background_settled,
    _require_native_system_message_safe,
    _require_parent_messages_safe,
)
from claude_agy_teamwork.provider_transcript import (
    _stream_records,
    _provider_timestamp,
    _transcript_record,
    _provider_json_arg,
    _transcript_arg,
    _model_tool_ordinal,
    _exact_model_tool,
    _child_receipt_index,
    _acknowledged_child_tool,
    _native_parent_records,
    _native_call_ack,
    _native_ack_call,
    _native_tool_receipts,
    _NativeCallEvidence,
    _NativeEvidence,
    _native_projected_equal,
    _native_structured_failure,
    _native_receipt_body,
    _native_receipt_evidence,
    _native_management_or_display,
    _native_failed_tool_event,
)


@dataclass(frozen=True)
class AgyProcessResult:
    conversation_id: str
    finish: Optional[FinishResult]
    finish_error: Optional[str]
    quota_error: Optional[str] = None
    retry_safe: bool = False
    warnings: tuple[str, ...] = ()
    invocation_started_at: Optional[str] = None
    finish_observation_source: Optional[str] = None
    finish_ack_time: Optional[str] = None
    returncode: Optional[int] = None
    termination_reason: Optional[str] = None



class ProviderCompletionError(RuntimeError):
    """Acquired completion and diagnostics remain available across closure faults."""
    def __init__(self, message: str, *, result: Optional[AgyProcessResult] = None,
                 collection_errors: tuple[str, ...] = (), closure: Any = None,
                 callback_error: Optional[BaseException] = None, secured_stdout: Optional[str] = None,
                 termination_error: Optional[BaseException] = None,
                 invocation_started_at: Optional[str] = None, returncode: Optional[int] = None,
                 termination_reason: Optional[str] = None, acquisition_valid: Optional[bool] = None):
        super().__init__(message)
        self.result = result
        self.collection_errors = collection_errors
        self.closure = closure
        self.callback_error = callback_error
        self.secured_stdout = secured_stdout
        self.termination_error = termination_error
        self.invocation_started_at = invocation_started_at
        self.returncode = returncode
        self.termination_reason = termination_reason
        self.acquisition_valid = acquisition_valid


def project_agy_stream(text: str, guard: SecurityGuard) -> str:
    """Redact decoded string values without corrupting NDJSON structure.

    Malformed physical records remain malformed redacted diagnostics. This
    serializer does not repair or validate the provider's protocol or lifecycle.
    """
    def redact(value):
        if isinstance(value, str): return guard.redact_secrets(value)
        if isinstance(value, list): return [redact(item) for item in value]
        if isinstance(value, dict): return {key: redact(item) for key, item in value.items()}
        return value
    output = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip('\r\n')
        ending = line[len(body):]
        if not body.strip():
            output.append(line)
            continue
        try:
            record = json.loads(body)
        except json.JSONDecodeError:
            # The prefix is intentionally invalid JSON: redaction must never
            # accidentally turn malformed input into an accepted record.
            output.append('! malformed Agy record: ' + guard.redact_secrets(body) + ending)
        else:
            output.append(json.dumps(redact(record), ensure_ascii=True) + ending)
    return ''.join(output)



PARTIAL_STREAM_FILENAME = "agy.stdout.partial.ndjson"


def redact_agy_stream(text: str, guard: SecurityGuard) -> str:
    return project_agy_stream(text,guard)


def _cleanup_delivered_signal(closure: Any) -> bool:
    return any(
        bool(stage.get(target_kind))
        for stage in closure.signal_stages
        for target_kind in ("targets", "pids", "groups")
    )



def _attach_provider_process(supervisor: ExecutionUnitSupervisor, process: subprocess.Popen[Any]) -> None:
    """Close a launched session even when its first observer inspection fails."""
    try:
        supervisor.attach_direct_parent(process)
    except Exception as exc:
        supervisor.observer_errors.append(f"provider attachment failed: {type(exc).__name__}: {exc}")
        # Popen owns this unreaped child. Do not poll/wait before signaling: the
        # child PID cannot be reused while we retain it, including after exit.
        try:
            if os.getpgid(process.pid) != process.pid:
                raise RuntimeError("spawned provider session group is not attributable")
            os.killpg(process.pid, signal.SIGTERM)
            time.sleep(0.25)
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        except ProcessLookupError:
            pass
        except Exception as cleanup_error:
            supervisor.observer_errors.append(f"provider attachment cleanup failed: {cleanup_error}")
        try:
            process.wait(timeout=5)
        except Exception as cleanup_error:
            supervisor.observer_errors.append(f"provider attachment reap failed: {cleanup_error}")
        finally:
            for pipe in (process.stdout, process.stderr):
                if pipe is not None:
                    pipe.close()
        supervisor.close(process, forced=True, primary_error=str(exc))
        raise RuntimeError("provider attachment failed; explicit operational recovery is required") from exc



def _acquired_conversation(stdout: str, *, native_mode: bool, prior: bool):
    """Genuine acquired prefix identity, distinct from finish or settlement."""
    try:
        events = _stream_records(stdout)
        if not events or events[0].get('event') != 'init': return None
        conversation = events[0].get('conversation_id')
        if not isinstance(conversation, str) or not conversation: return None
        if native_mode and not prior:
            from claude_agy_teamwork.provider_transcript import _native_boost_activated
            if not _native_boost_activated(events[0].get('init')): return None
        for event in events[1:]:
            kind = event.get('event')
            nested = event.get(kind) if isinstance(kind, str) else None
            if native_mode:
                current_finish = (kind == 'step_update' and isinstance(nested, dict)
                    and nested.get('step_type') == 'finish' and nested.get('state') == 'DONE')
                if kind not in {'init', 'result'} and not current_finish:
                    continue  # Unrelated lifecycle/display events do not bind acquisition.
            if (kind not in {'step_update', 'step_summary', 'result'} or not isinstance(nested, dict)
                or event.get('conversation_id', conversation) != conversation
                or nested.get('conversation_id', conversation) != conversation): return None
        return conversation
    except (ValueError, TypeError):
        return None


def run_agy_process(
    argv: tuple[str, ...],
    *,
    cwd: Path,
    evidence_root: Path,
    hard_timeout_seconds: int,
    on_conversation: Optional[Callable[[str], None]] = None,
    on_finish: Optional[Callable[[int], None]] = None,
    on_validated_conversation: Optional[Callable[[str], None]] = None,
    repository_git_dir: Optional[Path] = None,
    local_db_configured: bool = False,
    sandbox_profile: Optional[str] = None,

    path_prepend: Optional[Path] = None,
    pub_cache_dir: Optional[Path] = None,
    flutter_sdk_configured: bool = False,
    native_prior_streams: Sequence[str] = (),
    interrupted_prior_stream: Optional[str] = None,
    interrupted_stop_time: Optional[datetime] = None,
    withdrawn_finish_steps: Optional[dict[int, int]] = None,
    production_epoch_started_at: Optional[str] = None,
) -> AgyProcessResult:
    """Run one process group and persist only redacted output."""
    evidence_root.mkdir(parents=True, exist_ok=True)
    supervisor = ExecutionUnitSupervisor(
        unit_id=f"agy-{os.getpid()}-{id(argv)}",
        quarantine_path=cwd,
        evidence_root=evidence_root / "execution-unit",
    )
    supervisor.establish_baseline()
    from claude_agy_teamwork.local_db import scrub_db_environment
    if flutter_sdk_configured:
        from claude_agy_teamwork.flutter_sdk import scrub_flutter_environment
        provider_environment = scrub_flutter_environment(dict(os.environ))
    else:
        provider_environment = scrub_db_environment(dict(os.environ)) if local_db_configured else dict(os.environ)
    if path_prepend is not None:
        provider_environment['PATH'] = str(path_prepend) + os.pathsep + provider_environment.get('PATH', '')
    if pub_cache_dir is not None:
        provider_environment['PUB_CACHE'] = str(pub_cache_dir)
        provider_environment['FLUTTER_SUPPRESS_ANALYTICS'] = 'true'
        provider_environment['DART_SUPPRESS_ANALYTICS'] = 'true'
    provider_environment["CLAUDE_AGY_PROVIDER_CONTEXT"] = "1"
    if repository_git_dir is not None:
        try:
            bound_git_dir = repository_git_dir.resolve(strict=True)
            bound_workspace = cwd.resolve(strict=True)
        except OSError as exc:
            raise RuntimeError("Agy repository boundary is missing") from exc
        if repository_git_dir.is_symlink() or not bound_git_dir.is_dir():
            raise RuntimeError("Agy repository boundary is invalid")
        for key in tuple(provider_environment):
            if key.startswith("GIT_"):
                provider_environment.pop(key)
        provider_environment.update({
            "GIT_DIR": str(bound_git_dir),
            "GIT_WORK_TREE": str(bound_workspace),
            "GIT_CEILING_DIRECTORIES": str(bound_workspace),
        })
    process_argv = argv
    if sandbox_profile is not None:
        from claude_agy_teamwork.input_isolation import require_darwin_sandbox
        process_argv = (require_darwin_sandbox(), "-p", sandbox_profile, *argv)
    if on_conversation is not None or on_finish is not None or on_validated_conversation is not None:
        from claude_agy_teamwork.provider_collection import validate_callback_boundary
        validate_callback_boundary()
    invocation_started_at = datetime.now(timezone.utc).isoformat()
    # stdin is a pipe whose write end is already closed, never /dev/null: agy takes a character device for a
    # terminal and answers a lost login with an interactive browser login (scripts/agy_login, 2026-12-02).
    stdin_read, stdin_write = os.pipe()
    os.close(stdin_write)
    try:
        process = subprocess.Popen(
            process_argv,
            cwd=cwd,
            stdin=stdin_read,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
            env=provider_environment,
        )
    finally:
        os.close(stdin_read)
    _attach_provider_process(supervisor, process)
    from claude_agy_teamwork.provider_collection import collect_process
    observed_finish_steps: list[int] = []
    native_mode = bool(native_prior_streams) or any(arg.startswith("--print=/boost ") for arg in argv)
    acquired_prefix: list[str] = []
    validated_observed = False
    # Redacted records are appended as they arrive so a killed harness parent
    # still leaves recoverable evidence. The final stream file is unchanged.
    partial_path = evidence_root / PARTIAL_STREAM_FILENAME
    partial_guard = SecurityGuard(str(cwd))
    partial_enabled = True

    def persist_partial(line: str) -> None:
        nonlocal partial_enabled
        if not partial_enabled:
            return
        try:
            with open(partial_path, "a", encoding="utf-8") as handle:
                handle.write(project_agy_stream(line if line.endswith("\n") else line + "\n", partial_guard))
                handle.flush()
        except Exception:
            # Incremental evidence is best effort; the final stream remains authoritative.
            partial_enabled = False

    def observe_line(line: str) -> None:
        nonlocal validated_observed
        persist_partial(line)
        if on_validated_conversation is not None and not validated_observed:
            acquired_prefix.append(line)
            genuine = _acquired_conversation(''.join(acquired_prefix), native_mode=native_mode, prior=bool(native_prior_streams))
            if genuine is not None:
                validated_observed = True
                on_validated_conversation(genuine)
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(item, dict):
            return
        if item.get("event") == "init" and on_conversation is not None:
            conversation = item.get("conversation_id")
            if isinstance(conversation, str) and conversation:
                on_conversation(conversation)
        update = item.get("step_update")
        if (on_finish is not None and isinstance(update, dict)
                and update.get("step_type") == "finish" and update.get("state") == "DONE"):
            if type(update.get("step_index")) is not int:
                raise ValueError("observed finish has invalid step identity")
            on_finish(update["step_index"])
            observed_finish_steps.append(update["step_index"])

    collected = collect_process(process, timeout_seconds=hard_timeout_seconds,
        on_stdout_line=observe_line if on_conversation is not None or on_finish is not None or on_validated_conversation is not None else None,
        close_process=lambda forced: supervisor.close(process, forced=forced))
    stdout, stderr, closure = collected.stdout, collected.stderr, collected.closure
    callback_error = collected.callback_error
    acquisition_errors = list(collected.errors)
    if collected.timed_out:
        acquisition_errors.append("Agy process did not complete successfully before deadline")
    if closure is None:
        acquisition_errors.append("Agy execution-unit closure receipt is unavailable")
    elif closure.observer_errors:
        acquisition_errors.append("Agy execution-unit closure observation failed")
    if closure is not None and not closure.quiescent:
        acquisition_errors.append("Agy execution unit did not become quiescent")
    guard = SecurityGuard(str(cwd))
    termination_error: Optional[BaseException] = collected.first_termination_error
    def retain_termination(error: BaseException) -> None:
        nonlocal termination_error
        if not isinstance(error,Exception) and termination_error is None:
            termination_error=error
    try:
        acquisition_errors = [guard.redact_secrets(message) for message in acquisition_errors]
    except BaseException as exc:
        retain_termination(exc)
        acquisition_errors = ["provider acquisition diagnostic redaction unavailable"]
    secured_stdout = None
    for filename, text, redact in (("agy.stdout.ndjson", stdout, lambda value: redact_agy_stream(value, guard)),
                                  ("agy.stderr.txt", stderr, guard.redact_secrets)):
        try:
            secured = redact(text)
            if filename == "agy.stdout.ndjson":
                secured_stdout = secured
            (evidence_root / filename).write_text(secured, encoding="utf-8")
        except BaseException as exc:
            retain_termination(exc)
            acquisition_errors.append(f"{filename} secure persistence failed: {type(exc).__name__}")
            if filename == "agy.stdout.ndjson" and secured_stdout is None:
                try:
                    secured_stdout = project_agy_stream(stdout,guard)
                except BaseException as projection_error:
                    retain_termination(projection_error)
                    acquisition_errors.append("acquired stdout secure projection unavailable")
                else:
                    try:
                        (evidence_root / filename).write_text(secured_stdout,encoding="utf-8")
                    except BaseException as storage_error:
                        retain_termination(storage_error)
                        acquisition_errors.append("acquired stdout secure projection storage failed: " + type(storage_error).__name__)

    if (evidence_root / "agy.stdout.ndjson").is_file():
        try:
            partial_path.unlink(missing_ok=True)
        except OSError:
            pass
    termination_reason = ('deadline' if collected.timed_out else
                          'unknown' if process.returncode is None else
                          'signal' if process.returncode < 0 else
                          'nonzero-exit' if process.returncode else 'exit-zero')
    def completion_error(message: str, result=None):
        return ProviderCompletionError(message, result=result,
            collection_errors=tuple(acquisition_errors), closure=closure,
            callback_error=callback_error, secured_stdout=secured_stdout,
            termination_error=termination_error, invocation_started_at=invocation_started_at,
            returncode=process.returncode, termination_reason=termination_reason,
            acquisition_valid=acquired_binding() is not None)

    def acquired_binding():
        return _acquired_conversation(stdout, native_mode=native_mode, prior=bool(native_prior_streams))

    def completed_result(result: AgyProcessResult) -> AgyProcessResult:
        result = replace(result, returncode=process.returncode, termination_reason=termination_reason)
        if acquisition_errors:
            if result.finish is not None:
                try:
                    def secure(value):
                        if isinstance(value,str): return guard.redact_secrets(value)
                        if isinstance(value,dict): return {key:secure(item) for key,item in value.items()}
                        if isinstance(value,(list,tuple)): return tuple(secure(item) for item in value)
                        return value
                    result = replace(result,finish=FinishResult(**secure(asdict(result.finish))))
                except BaseException as projection_error:
                    retain_termination(projection_error)
                    result = replace(result,finish=None,finish_error="acquired finish secure projection unavailable")
            raise completion_error("Agy provider acquisition requires recovery: " + "; ".join(acquisition_errors), result)
        return result

    native_mode = bool(native_prior_streams) or any(arg.startswith("--print=/boost ") for arg in argv)
    cleanup_signaled = closure is not None and _cleanup_delivered_signal(closure)
    # Reject invalid current acquisition before terminal/history parsers can
    # dereference it. Keep the actual collection facts for exact owner repair.
    if acquired_binding() is None:
        if collected.timed_out:
            raise completion_error("Agy process did not complete successfully")
        if cleanup_signaled:
            raise completion_error("Agy execution-unit cleanup signaled an owned process")
        if process.returncode != 0:
            raise completion_error("Agy process did not complete successfully")
        if acquisition_errors:
            raise completion_error("Agy provider acquisition requires recovery: " + "; ".join(acquisition_errors))
        raise completion_error("Agy invocation has no valid acquisition binding")
    warnings: list[str] = []
    parsed_stdout = stdout
    try:
        parsed_stdout = (
            combine_interrupted_native_boost_stream(interrupted_prior_stream, stdout,
                                                    stopped_at=interrupted_stop_time)
            if interrupted_prior_stream is not None else
            combine_native_boost_streams(native_prior_streams, stdout, withdrawn_finish_steps=withdrawn_finish_steps, production_epoch_started_at=production_epoch_started_at) if native_mode else stdout
        )
        finish, conversation, finish_error = _parse_agy_stream(
            parsed_stdout,
            native_boost=native_mode,
            require_teamwork=("--mode=accept-edits" in argv and not native_mode),
            local_db_configured=local_db_configured,
            production_epoch_started_at=production_epoch_started_at, invocation_started_at=invocation_started_at, warnings=warnings,
        )
        # A validated native finish settles parent original receipts/tasks;
        # a local idle helper may still need cleanup. Preserve actual signals
        # in the closure receipt and keep source currentness checks in engine.
        if cleanup_signaled and not native_mode:
            raise RuntimeError("Agy execution-unit cleanup signaled an owned process")
        if cleanup_signaled:
            warnings.append('local helper cleanup after validated native finish; closure signals retained')
        ack_time = None
        try:
            events = _stream_records(parsed_stdout)
            # Match native parser selection: trailing diagnostic results with
            # no report cannot replace the current finish-bearing result.
            payload = next(event['result']['structured_output'] for event in reversed(events)
                if event.get('event') == 'result'
                and isinstance(event.get('result', {}).get('structured_output'), dict))
            if on_finish is not None and not observed_finish_steps and collected.callback_error is None:
                step = _current_transcript_finish(parsed_stdout, payload, invocation_started_at)
                try:
                    from claude_agy_teamwork.provider_collection import invoke_observation, CallbackDeadline
                    invoke_observation(on_finish, step, collected.deadline_monotonic)
                except BaseException as exc:
                    retain_termination(exc)
                    callback_error = exc
                    acquisition_errors.append('Agy original finish observation could not be captured: ' + type(exc).__name__)
            raw = _native_parent_records([], conversation)
            metadata_stream = parsed_stdout
            if not any(isinstance(event.get('step_update'), dict)
                    and event['step_update'].get('step_type') == 'finish'
                    and event['step_update'].get('state') == 'DONE' for event in events):
                step = _current_transcript_finish(parsed_stdout, payload, invocation_started_at)
                events.append(dict(event='step_update', step_update=dict(conversation_id=conversation,
                    step_index=step, step_type='finish', state='DONE')))
                metadata_stream = '\n'.join(map(json.dumps, events))
            evidence = _native_parent_evidence(metadata_stream, payload) if native_mode or raw else None
            ack_time = evidence.finish_at.isoformat() if evidence is not None and evidence.finish_at is not None else None
        except BaseException as metadata_error:
            if finish is None:
                raise
            # The parser has already verified this finish's own ACK. Failure
            # capturing secondary timestamp metadata must retain that report,
            # while missing currentness evidence still holds candidate freeze.
            retain_termination(metadata_error)
            acquisition_errors.append('validated finish ACK metadata unavailable: ' + type(metadata_error).__name__)
        return completed_result(AgyProcessResult(conversation, finish, finish_error, individual_quota_error(finish_error),
            warnings=tuple(warnings), invocation_started_at=invocation_started_at,
            finish_observation_source="stream" if observed_finish_steps else "original",
            finish_ack_time=ack_time))
    except ValueError as exc:
        conversation = acquired_binding()
        acquired = (AgyProcessResult(conversation, None, str(exc),
                    invocation_started_at=invocation_started_at,
                    returncode=process.returncode, termination_reason=termination_reason)
                    if conversation else None)
        if collected.timed_out:
            raise completion_error("Agy process did not complete successfully", acquired) from exc
        if cleanup_signaled:
            raise completion_error("Agy execution-unit cleanup signaled an owned process", acquired) from exc
        quota = _quota_failure(parsed_stdout, native_boost=native_mode)
        if quota is not None:
            conversation, quota_error, retry_safe = quota
            return completed_result(AgyProcessResult(conversation, None, str(exc), quota_error, retry_safe,invocation_started_at=invocation_started_at))
        if process.returncode != 0:
            raise completion_error("Agy process did not complete successfully", acquired) from exc
        if acquisition_errors:
            raise completion_error("Agy provider acquisition requires recovery: " + "; ".join(acquisition_errors), acquired) from exc
        if conversation is None:
            raise completion_error("Agy invocation has no valid acquisition binding") from exc
        if not any(event.get('event') == 'result' for event in _stream_records(stdout)):
            raise completion_error("Agy invocation stopped without a terminal result", acquired) from exc
        return completed_result(acquired)
