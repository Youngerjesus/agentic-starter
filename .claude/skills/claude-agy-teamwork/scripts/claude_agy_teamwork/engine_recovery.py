"""Existing completion recovery and explicit finish withdrawal."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


from claude_agy_teamwork.provider_runtime import parse_agy_stream
from claude_agy_teamwork.round_state import RoundState
from claude_agy_teamwork.security import SecurityError


from claude_agy_teamwork.capability_session import active_capabilities
from claude_agy_teamwork.engine_contracts import EngineExecutionError

class CompletionRecovery:
    def __init__(self, engine):
        self.engine = engine

    def withdraw_finish(self, task_id: str, *, provider_evidence: Path,
                        expected_round: int, expected_revision: int, conversation_id: str,
                        expected_finish_step: int, candidate_digest: str) -> dict:
        """Explicit TO withdrawal of an unpublished report, never provider history."""
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("finish withdrawal is forbidden from a provider invocation")
        if any(type(value) is not int for value in (expected_round, expected_revision, expected_finish_step)) or any(not isinstance(value, str) or not value.strip() for value in (conversation_id, candidate_digest)):
            raise EngineExecutionError("finish withdrawal requires typed exact current bindings")
        with self.engine._task_operation(task_id):
            config = self.engine._require_agy_owner(task_id)
            live = self.engine._require_canonical_workspace(config)
            state = self.engine._status_unchecked(task_id)
            if (state is None or state.phase != "PRODUCING" or state.active_operation is not None
                    or state.round_number != expected_round or state.revision != expected_revision
                    or state.conversation_id != conversation_id or self.engine._candidate_digest(live) != candidate_digest):
                raise EngineExecutionError("finish withdrawal requires exact idle unpublished current candidate")
            self.engine._assert_handoff_quiescent(task_id, live)
            self.engine._note_out_of_scope(task_id, live, tuple(config["scopes"]))
            evidence = Path(provider_evidence).resolve(strict=True)
            root = (self.engine._task_dir(task_id) / "provider-evidence").resolve(strict=True)
            if evidence.parent != root or not evidence.name.startswith("work-"):
                raise EngineExecutionError("finish withdrawal evidence escapes this task")
            outcome_path = evidence / "outcome.json"
            outcome = json.loads(outcome_path.read_text())
            if (not isinstance(outcome, dict) or outcome.get("execution_mode") != "native-boost"
                    or outcome.get("settled") is not True or outcome.get("task_id") != task_id
                    or outcome.get("round_number") != expected_round or outcome.get("conversation_id") != conversation_id):
                raise EngineExecutionError("finish withdrawal requires settled exact native attempt")
            for other in root.glob("work-*/outcome.json"):
                record = json.loads(other.read_text())
                if record.get("round_number") == expected_round and str(evidence) in record.get("native_prior_refs", []):
                    raise EngineExecutionError("finish withdrawal attempt has already been continued")
            from claude_agy_teamwork.provider_runtime import require_native_boost_settled, combine_native_boost_streams, _provider_timestamp
            stream = (evidence / "agy.stdout.ndjson").read_text()
            prior = []
            for reference in outcome.get("native_prior_refs", []):
                path = Path(reference)
                if path.parent != root or not path.name.startswith("work-"):
                    raise EngineExecutionError("finish withdrawal prior evidence escapes task")
                prior.append((path / "agy.stdout.ndjson").read_text())
            stream = combine_native_boost_streams(prior, stream, withdrawn_finish_steps={int(k):v for k,v in outcome.get("withdrawn_finish_steps", {}).items()}, production_epoch_started_at=outcome.get("production_epoch_started_at"))
            records = [json.loads(line) for line in stream.splitlines()]
            finishes = [record["step_update"]["step_index"] for record in records if record.get("step_update", {}).get("step_type") == "finish" and record["step_update"].get("state") == "DONE"]
            if finishes != [expected_finish_step] or records[0].get("conversation_id") != conversation_id:
                raise EngineExecutionError("finish withdrawal does not bind authoritative finish")
            require_native_boost_settled(stream, production_epoch_started_at=_provider_timestamp(outcome["production_epoch_started_at"]) if outcome.get("production_epoch_started_at") else None)
            disposition = dict(state="withdrawn", task_id=task_id, round_number=expected_round,
                revision=expected_revision, conversation_id=conversation_id, finish_step=expected_finish_step,
                candidate_digest=candidate_digest,
                source_scope_digest=self.engine._source_scope_digest(live, tuple(config["scopes"])),
                provider_evidence=str(evidence))
            previous = outcome.get("finish_disposition")
            if previous is not None:
                if {key:previous.get(key) for key in disposition} != disposition:
                    raise EngineExecutionError("finish withdrawal conflicts with prior disposition")
                return previous
            disposition["withdrawn_at"] = datetime.now(timezone.utc).isoformat()
            outcome["finish_disposition"] = disposition
            self.engine._atomic_json(outcome_path, outcome)
            return disposition


    def require_warning_finish_current(self, task_id, state, pending, live, config):
        """Bind recapture to original production, independently of copied snapshot drift."""
        root = self.engine._task_dir(task_id) / 'provider-evidence'
        matches = []
        for path in root.glob('work-*/outcome.json'):
            outcome = json.loads(path.read_text(encoding='utf-8'))
            if (isinstance(outcome, dict) and outcome.get('task_id') == task_id
                    and outcome.get('round_number') == state.round_number
                    and outcome.get('conversation_id') == state.conversation_id
                    and outcome.get('finish') == pending['finish']):
                matches.append((path.parent, outcome))
        if len(matches) != 1:
            raise EngineExecutionError('warning recapture requires unambiguous original finish binding')
        evidence, outcome = matches[0]
        if (outcome.get('settled') is not True
                or outcome.get('finish_disposition', {}).get('state') == 'withdrawn'
                or outcome.get('finish_currentness_error')):
            raise EngineExecutionError('warning recapture original finish is not current and settled')
        observed = outcome.get('finish_observation')
        if (not isinstance(observed, dict)
                or observed.get('candidate_digest') != self.engine._candidate_digest(live)
                or observed.get('source_scope_digest') != self.engine._source_scope_digest(live, tuple(config['scopes']))):
            raise EngineExecutionError('candidate/source changed after original finish; explicit withdrawal required')
        from claude_agy_teamwork.finish_currentness import require_finish_candidate_current
        currentness_error = require_finish_candidate_current(live, outcome.get('finish_ack_time'))
        if currentness_error:
            raise EngineExecutionError(currentness_error)
        stream_path = evidence / 'agy.stdout.ndjson'
        stream = stream_path.read_text(encoding='utf-8') if stream_path.is_file() else outcome.get('provider_stream_projection')
        if not isinstance(stream, str):
            raise EngineExecutionError('warning recapture secured original stream unavailable')
        native = outcome.get('execution_mode') == 'native-boost'
        if native:
            from claude_agy_teamwork.provider_runtime import combine_native_boost_streams
            prior = []
            for reference in outcome.get('native_prior_refs', []):
                previous = Path(reference)
                if previous.parent != root or not previous.name.startswith('work-'):
                    raise EngineExecutionError('warning recapture prior evidence escapes task')
                prior.append((previous / 'agy.stdout.ndjson').read_text(encoding='utf-8'))
            stream = combine_native_boost_streams(prior, stream,
                withdrawn_finish_steps={int(k):v for k,v in outcome.get('withdrawn_finish_steps', {}).items()},
                production_epoch_started_at=outcome.get('production_epoch_started_at'))
        finish, conversation = parse_agy_stream(stream, require_teamwork=not native,
            native_boost=native, local_db_configured=config.get('local_db') is not None,
            candidate_digest=outcome.get('candidate_digest'),
            production_epoch_started_at=outcome.get('production_epoch_started_at'))
        if finish != self.engine.safety._restore_finish(pending['finish']) or conversation != state.conversation_id:
            raise EngineExecutionError('warning recapture conflicts with actual original finish')


    def recover_finish(self, task_id: str, *, provider_evidence: Path,
                       root_recovery_exception: bool = False,
                       current_candidate_review: Optional[dict] = None,
                       provider_stream: Optional[Path] = None,
                       parent_notice_dispositions: Optional[dict] = None) -> RoundState:
        """TO format recovery from a settled attempt without rerunning WORK."""
        if os.environ.get("CLAUDE_AGY_PROVIDER_CONTEXT") == "1":
            raise EngineExecutionError("finish recovery is forbidden from a provider invocation")
        if type(root_recovery_exception) is not bool or root_recovery_exception != (current_candidate_review is not None):
            raise EngineExecutionError('Root recovery exception requires an explicit current-candidate review')
        if provider_stream is not None and not root_recovery_exception:
            raise EngineExecutionError('provider stream override requires Root current-review recovery exception')
        with self.engine._task_operation(task_id):
            return self._recover_finish_locked(task_id, provider_evidence=provider_evidence,
                root_recovery_exception=root_recovery_exception,
                current_candidate_review=current_candidate_review, provider_stream=provider_stream,
                parent_notice_dispositions=parent_notice_dispositions)

    def _recover_finish_locked(self, task_id: str, *, provider_evidence: Path,
                       root_recovery_exception=False,
                       current_candidate_review=None, provider_stream=None,
                       parent_notice_dispositions=None):
        config = self.engine._require_agy_owner(task_id)
        previous_warning = config.get("safety_warning")
        if previous_warning is not None and previous_warning.get("decision") != "recover":
            self.engine._require_no_warning_hold(task_id)
        live = self.engine._require_canonical_workspace(config)
        # Selected input refresh deliberately leaves the original checkpoint
        # basis unchanged until a fresh full-source review is accepted here.
        if config.get('task_sources_refreshed') and 'current_round' in config:
            number = config['current_round']
            if type(number) is not int or number < 1:
                raise EngineExecutionError('source refresh requires an existing current round')
            state = self.engine._store(task_id, number).load()
        else:
            state = self.engine._status_unchecked(task_id)
        allowed_phases = ('PRODUCING', 'FROZEN', 'REVIEWED', 'CLEAN', 'REPAIR_REQUIRED')
        acknowledged_legacy_finalizer = (state is not None and state.phase == 'FROZEN'
            and state.finish is None and state.active_operation is not None
            and state.active_operation.kind == 'FINALIZE_ONLY'
            and state.active_operation.status == 'ACKED')
        if (state is None or state.phase not in allowed_phases
            or (state.active_operation is not None and not acknowledged_legacy_finalizer)):
            raise EngineExecutionError("finish recovery requires an idle current candidate or acknowledged legacy finalizer")
        scope_digest = hashlib.sha256(json.dumps(config['scopes'], separators=(',', ':')).encode()).hexdigest()
        if state.scope_digest != scope_digest:
            raise EngineExecutionError('provider recovery task scope binding changed')
        residual = active_capabilities(config, live.parent)
        if residual:
            raise EngineExecutionError('capability cleanup is unresolved: ' + '; '.join(residual))
        from claude_agy_teamwork.execution_unit import reconcile_provider_closure_storage
        reconcile_provider_closure_storage(self.engine._task_dir(task_id) / 'provider-evidence', expected_quarantine=live)
        self.engine._assert_handoff_quiescent(task_id, live)
        self.engine._note_out_of_scope(task_id, live, tuple(config["scopes"]))
        evidence = Path(provider_evidence).resolve(strict=True)
        evidence_root = (self.engine._task_dir(task_id) / "provider-evidence").resolve(strict=True)
        if evidence.parent != evidence_root or not evidence.name.startswith("work-"):
            raise EngineExecutionError("finish recovery requires this task's WORK provider evidence")
        stream_path = evidence / 'agy.stdout.ndjson'
        if provider_stream is not None:
            selected = Path(provider_stream).absolute()
            if (selected.parent != evidence or selected.is_symlink()
                or not stat.S_ISREG(selected.lstat().st_mode)):
                raise EngineExecutionError('provider stream must be a plain direct file in the exact provider evidence directory')
            stream_path = selected
        outcome_path = evidence / "outcome.json"
        outcome = json.loads(outcome_path.read_text(encoding="utf-8")) if outcome_path.is_file() else None
        if outcome is None and not root_recovery_exception:
            raise EngineExecutionError("reviewed candidate binding unavailable; obtain independent reviewer confirmation of current candidate")
        source_refresh = bool(config.get('task_sources_refreshed'))
        if source_refresh and not root_recovery_exception:
            raise EngineExecutionError('refreshed task sources require fresh independent full-source review')
        digest = self.engine._candidate_digest(live)
        if not root_recovery_exception and isinstance(outcome, dict) and outcome.get('finish_currentness_error'):
            raise EngineExecutionError(outcome['finish_currentness_error'])
        if not root_recovery_exception and isinstance(outcome, dict) and outcome.get("finish_observation"):
            observed = outcome["finish_observation"]
            if observed.get("candidate_digest") != digest or observed.get("source_scope_digest") != self.engine._source_scope_digest(live, tuple(config["scopes"])):
                raise EngineExecutionError("candidate/source changed after observed finish; explicit withdrawal required")
        if isinstance(outcome, dict) and outcome.get("finish_disposition", {}).get("state") == "withdrawn":
            raise EngineExecutionError("withdrawn finish cannot be recovered or published; resume production")
        if outcome is not None and not isinstance(outcome, dict):
            raise EngineExecutionError('provider outcome is invalid')
        if outcome is not None and (outcome.get('task_id', task_id) != task_id or outcome.get('round_number', state.round_number) != state.round_number):
            raise EngineExecutionError('provider recovery task/round binding changed')
        if outcome is not None and outcome.get('settled', True) is not True:
            observed = outcome.get('finish_observation')
            if not isinstance(observed, dict) or not observed.get('candidate_digest') or not observed.get('source_scope_digest'):
                raise EngineExecutionError('provider outcome is not settled and has no stable finish candidate observation')
        if root_recovery_exception:
            from claude_agy_teamwork.provider_runtime import validate_review_bundle_structure
            from claude_agy_teamwork.current_checkpoint import requirements_digest
            try:
                validate_review_bundle_structure(current_candidate_review, candidate_digest=digest)
            except ValueError as exc:
                raise EngineExecutionError(str(exc)) from exc
            confirmation = current_candidate_review.get('current_confirmation')
            if (current_candidate_review['disposition'] not in ('PASS', 'FINDINGS')
                or not isinstance(confirmation, dict)
                or confirmation['round_number'] != state.round_number
                or confirmation['requirements_digest'] != requirements_digest(config, live)
                or confirmation['full_requirements_review'] is not True):
                raise EngineExecutionError('current accepted-requirements review confirmation is required')
        elif outcome.get("candidate_digest", outcome.get('finish_observation', {}).get('candidate_digest')) != digest and (
            not outcome.get("source_scope_digest", outcome.get('finish_observation', {}).get('source_scope_digest')) or outcome.get("source_scope_digest", outcome.get('finish_observation', {}).get('source_scope_digest')) !=
            self.engine._source_scope_digest(live, tuple(config["scopes"]))
        ):
            raise EngineExecutionError("candidate changed since provider review; obtain independent reviewer confirmation")
        if outcome is not None and state.conversation_id != outcome.get("conversation_id"):
            raise EngineExecutionError("provider recovery conversation binding changed")
        from claude_agy_teamwork.provider_runtime import PARTIAL_STREAM_FILENAME
        partial_path = evidence / PARTIAL_STREAM_FILENAME
        if stream_path.is_file():
            recovery_stream = stream_path.read_text(encoding='utf-8')
        elif outcome and isinstance(outcome.get('provider_stream_projection'), str):
            recovery_stream = outcome['provider_stream_projection']
        elif (provider_stream is None and outcome is not None and outcome.get('settled') is not True
              and not outcome.get('secure_persistence_error')
              and not partial_path.is_symlink() and partial_path.is_file()):
            # The same redacted records, persisted incrementally before a
            # harness parent died without settling. A settled attempt, or one
            # whose harness recorded a secure-persistence failure, keeps
            # failing closed because its partial stream is known incomplete.
            recovery_stream = partial_path.read_text(encoding='utf-8')
        else:
            raise EngineExecutionError('secured provider stream is unavailable')
        if outcome and outcome.get("execution_mode") == "native-boost":
            from claude_agy_teamwork.provider_runtime import combine_native_boost_streams
            prior_streams = []
            for reference in outcome.get("native_prior_refs", []):
                prior_path = Path(reference)
                if prior_path.parent != evidence_root or not prior_path.name.startswith("work-"):
                    raise EngineExecutionError("native Boost recovery evidence escapes this task")
                prior_streams.append((prior_path / "agy.stdout.ndjson").read_text(encoding="utf-8"))
            recovery_stream = combine_native_boost_streams(prior_streams, recovery_stream, withdrawn_finish_steps={int(k):v for k,v in outcome.get("withdrawn_finish_steps", {}).items()}, production_epoch_started_at=outcome.get("production_epoch_started_at"))
        root_native_fallback = False
        try:
            finish, conversation = parse_agy_stream(
                recovery_stream,
                require_teamwork=not (outcome and outcome.get("execution_mode") == "native-boost"),
                native_boost=bool(outcome and outcome.get("execution_mode") == "native-boost"),
                local_db_configured=config.get("local_db") is not None,
                candidate_digest=digest if root_recovery_exception else (outcome.get("candidate_digest", outcome.get("finish_observation", {}).get("candidate_digest")) if outcome else None),
                production_epoch_started_at=outcome.get("production_epoch_started_at") if outcome else None,
                invocation_started_at=outcome.get("invocation_started_at") if outcome else None,
                parent_notice_dispositions=parent_notice_dispositions,
            )
        except ValueError:
            if (not root_recovery_exception or provider_stream is not None or outcome is None
                or outcome.get('execution_mode') != 'native-boost' or outcome.get('settled') is not True
                or outcome.get('native_prior_refs') or outcome.get('finish') is not None):
                raise
            from claude_agy_teamwork.provider_runtime import extract_root_native_finish
            finish, conversation = extract_root_native_finish(recovery_stream,
                invocation_started_at=outcome.get("invocation_started_at"),
                parent_notice_dispositions=parent_notice_dispositions)
            root_native_fallback = True
        if conversation != state.conversation_id:
            raise EngineExecutionError("provider recovery conversation binding changed")
        if outcome and outcome.get('finish') is not None and self.engine._restore_finish(outcome['finish']) != finish:
            raise EngineExecutionError("provider finish conflicts with preserved outcome")
        warnings = []
        if source_refresh:
            snapshot_root = self.engine._store(task_id, state.round_number).round_dir / 'snapshots'
            retained = [path for path in snapshot_root.glob('snapshot-*')
                if self.engine._candidate_digest(path) == digest]
            if len(retained) == 1:
                snapshot = self.engine._require_round_snapshot(task_id, state.round_number, retained[0])
                self.engine._require_tree_read_only(snapshot)
                snapshot_digest = digest
            else:
                snapshot, snapshot_digest = self.engine._publish_snapshot(
                    live, snapshot_root, tuple(config['scopes']), identity_root='candidate', warnings=warnings)
        elif state.phase == 'PRODUCING':
            snapshot_root = self.engine._store(task_id, state.round_number).round_dir / 'snapshots'
            retained = list(snapshot_root.glob('snapshot-*'))
            if retained:
                if len(retained) != 1:
                    raise EngineExecutionError('recovery has ambiguous retained snapshots')
                snapshot = self.engine._require_round_snapshot(task_id, state.round_number, retained[0])
                try:
                    self.engine._require_tree_read_only(snapshot)
                except (SecurityError, OSError) as exc:
                    warnings.append("snapshot read-only guarantee unavailable: " + str(exc))
                snapshot_digest = self.engine._candidate_digest(snapshot)
            else:
                snapshot, snapshot_digest = self.engine._publish_snapshot(
                    live, snapshot_root, tuple(config["scopes"]), identity_root="candidate", warnings=warnings,
                )
        else:
            snapshot = self.engine._require_round_snapshot(task_id, state.round_number, Path(state.candidate_path))
            try:
                self.engine._require_tree_read_only(snapshot)
            except (SecurityError, OSError) as exc:
                warnings.append("snapshot read-only guarantee unavailable: " + str(exc))
            snapshot_digest = self.engine._candidate_digest(snapshot)
            if snapshot_digest != state.candidate_digest:
                warnings.append("recovered published snapshot changed: current=" + snapshot_digest)
        if snapshot_digest != digest:
            warnings.append("recovered snapshot differs from live candidate: snapshot=" + snapshot_digest + "; live=" + digest)
        if state.predecessor_digest == snapshot_digest:
            self.engine._append_diagnostic(task_id, "candidate unchanged from predecessor; fresh CRO review required")
        if self.engine._candidate_digest(live) != digest:
            raise EngineExecutionError('candidate changed during finish recovery')
        if root_native_fallback:
            self.engine._assert_handoff_quiescent(task_id, live)
        store = self.engine._store(task_id, state.round_number)
        if warnings:
            self.engine._record_warning(task_id, warnings, state, candidate_path=snapshot,
                candidate_digest=snapshot_digest, finish=finish)
            return state
        from claude_agy_teamwork.state_submission import recover_submission
        from claude_agy_teamwork.current_checkpoint import config_basis
        recovered = recover_submission(store, candidate_digest=snapshot_digest,
            candidate_path=str(snapshot), conversation_id=conversation, finish=finish,
            review=current_candidate_review, source_refresh=source_refresh,
            refreshed_basis=(state.latest_basis | config_basis(config, live))
                if source_refresh and state.latest_basis else None)
        tail_warnings = []
        try:
            self.engine._require_tree_read_only(snapshot)
        except (SecurityError, OSError) as exc:
            tail_warnings.append("snapshot read-only guarantee unavailable after recovery: " + str(exc))
        actual_snapshot_digest = self.engine._candidate_digest(snapshot)
        if self.engine._candidate_digest(live) != digest:
            raise EngineExecutionError('candidate changed during recovered review import')
        if actual_snapshot_digest != snapshot_digest:
            tail_warnings.append("published snapshot changed during recovered review import: recorded="
                + snapshot_digest + "; current=" + actual_snapshot_digest)
        if tail_warnings:
            self.engine._record_warning(task_id, tail_warnings, recovered, candidate_path=snapshot,
                candidate_digest=actual_snapshot_digest, finish=finish)
        if source_refresh and not tail_warnings:
            config = self.engine._config(task_id)
            config.pop('task_sources_refreshed', None)
            self.engine._atomic_json(self.engine._task_dir(task_id) / 'task.json', config)
        if previous_warning is not None:
            config = self.engine._config(task_id)
            config.setdefault("safety_decisions", []).append(previous_warning)
            if not tail_warnings:
                config.pop("safety_warning", None)
            self.engine._atomic_json(self.engine._task_dir(task_id) / "task.json", config)
        return recovered
