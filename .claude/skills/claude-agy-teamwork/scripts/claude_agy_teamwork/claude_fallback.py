"""Task-owned semantic CRO convergence and one-way execution ownership."""
from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path


class ClaudeFallbackMixin:
    def _fallback_error(self, message):
        from claude_agy_teamwork.engine import EngineExecutionError
        raise EngineExecutionError(message)

    def _require_agy_owner(self, task_id):
        config = self._config(task_id)
        if config.get('orchestration_owner', 'AGY') != 'AGY':
            self._fallback_error('Claude owns this task; Agy redispatch is forbidden')
        return config

    def _loop_binding(self, task_id, expected_round, expected_revision, candidate_digest):
        state = self._status_unchecked(task_id)
        if state is None or (state.round_number, state.revision, state.candidate_digest) != (
                expected_round, expected_revision, candidate_digest):
            self._fallback_error('CRO loop binding is stale')
        if state.phase not in {'REPAIR_REQUIRED', 'CLEAN'} or state.active_operation is not None:
            self._fallback_error('CRO loop requires a classified settled review')
        if state.claude_review_ref is None or state.finding_decision_ref is None:
            self._fallback_error('CRO loop requires completed independent review and decision')
        store = self._store(task_id, state.round_number)
        store._read_bound_evidence(state.finding_decision_ref)
        candidate = self._require_round_snapshot(task_id, state.round_number, Path(state.candidate_path))
        if self._candidate_digest(candidate) != state.candidate_digest:
            self._fallback_error('CRO loop candidate drifted')
        return state, store

    def _validate_loop_comparison(self, task_id, state, store, review, prior, progress):
        """Bind citations; their execution meaning remains independent TO/CRO work."""
        comparison = progress['comparison']
        if comparison is None:
            if progress['judgment'] != 'UNKNOWN' and not progress['critical_regression']:
                self._fallback_error('unavailable comparison requires UNKNOWN')
            return
        fields = {'before_round', 'before_candidate_digest', 'after_candidate_digest',
            'before_evidence_refs', 'after_evidence_refs'}
        if not isinstance(comparison, dict) or set(comparison) != fields:
            self._fallback_error('comparison requires before/after candidate bindings and existing evidence refs')
        same_round = prior and prior['round_number'] == state.round_number
        previous_comparison = prior.get('progress', {}).get('comparison') if prior else None
        expected_before = (previous_comparison['before_round'] if same_round and previous_comparison
            else state.round_number - 1 if same_round and state.predecessor_digest
            else prior['round_number'] if prior and not same_round else None)
        if (type(comparison['before_round']) is not int
            or comparison['before_round'] != expected_before
            or comparison['before_round'] >= state.round_number
            or comparison['after_candidate_digest'] != state.candidate_digest):
            self._fallback_error('comparison candidate/round binding is stale')
        before_store = self._store(task_id, comparison['before_round'])
        try:
            before = before_store.load()
            before_review = before_store._read_bound_evidence(before.claude_review_ref)
        except Exception as exc:
            self._fallback_error(f'comparison evidence unavailable; use UNKNOWN: {exc}')
        if (before.candidate_digest != comparison['before_candidate_digest']
            or (same_round and not previous_comparison and before.candidate_digest != state.predecessor_digest)):
            self._fallback_error('comparison before candidate binding is stale')
        before_snapshot = self._require_round_snapshot(task_id, before.round_number, Path(before.candidate_path))
        if self._candidate_digest(before_snapshot) != before.candidate_digest:
            self._fallback_error('comparison before candidate drifted; use UNKNOWN')
        if not same_round and prior['candidate_digest'] != before.candidate_digest:
            self._fallback_error('comparison does not bind the preceding classified candidate')
        for side, bound, bound_store, bound_review in (
                ('before', before, before_store, before_review), ('after', state, store, review)):
            refs = comparison[f'{side}_evidence_refs']
            if (not isinstance(refs, list) or not refs or
                any(not isinstance(ref, str) or not ref.strip() for ref in refs)
                or len(set(refs)) != len(refs)):
                self._fallback_error('comparison requires nonempty distinct existing evidence refs')
            owned = {bound.claude_review_ref.path, *(x['check_id'] for x in bound.current_checks)}
            owned.update(ref for finding in bound_review['findings'] for ref in finding['evidence_refs'])
            if bound.audit_decision_ref:
                audit = bound_store._read_bound_evidence(bound.audit_ref)
                owned.add(bound.audit_ref.path)
                owned.update(ref for finding in audit['findings'] for ref in finding['evidence_refs'])
            if not set(refs) <= owned:
                self._fallback_error('comparison references are not owned by the bound CRO/check evidence')

    def record_loop(self, task_id, *, expected_round, expected_revision, candidate_digest, failures, progress):
        """TO associates fresh failed observations with agreed semantic conditions.

        TO judges net outcome from comparable independently executed cases,
        severity, impact and cause resolution; counts and Agy claims are not inputs
        to that judgment. The Harness validates bindings and applies the policy.
        """
        with self._task_operation(task_id):
            if os.environ.get('CLAUDE_AGY_PROVIDER_CONTEXT') == '1':
                self._fallback_error('provider cannot classify its own CRO loop')
            config = self._require_agy_owner(task_id)
            state, store = self._loop_binding(task_id, expected_round, expected_revision, candidate_digest)
            if not isinstance(failures, list):
                self._fallback_error('failed condition associations must be a list')
            if not isinstance(progress, dict) or set(progress) != {
                'judgment', 'rationale', 'critical_regression', 'comparison'}:
                self._fallback_error('progress requires judgment, rationale, critical_regression and comparison')
            judgment = progress['judgment']
            if not isinstance(judgment, str) or judgment not in {
                'NET_PROGRESS', 'STAGNATION', 'REGRESSION', 'UNKNOWN'}:
                self._fallback_error('invalid TO progress judgment')
            if not isinstance(progress['rationale'], str) or not progress['rationale'].strip():
                self._fallback_error('TO comparative progress rationale is required')
            critical = progress['critical_regression']
            if type(critical) is not bool:
                self._fallback_error('critical_regression must be a boolean')
            if critical and judgment != 'REGRESSION':
                self._fallback_error('critical regression cannot be offset as net progress or stagnation')
            review = store._read_bound_evidence(state.claude_review_ref)
            observed = {row['finding_id'] for row in review['findings'] if row.get('status') != 'RESOLVED'}
            admitted = set(state.open_blocking_findings)
            decision = store._read_bound_evidence(state.finding_decision_ref)
            observation_basis = [state.claude_review_ref.digest]
            if state.audit_decision_ref is not None:
                audit = store.audit_findings(task_id=task_id,
                    canonical_workspace_path=config['canonical_workspace_path'],
                    workspace_identity=config['workspace_identity'], scope_digest=state.scope_digest)
                observed.update(row['finding_id'] for row in audit)
                audit_decision = store._read_bound_evidence(state.audit_decision_ref)
                decision = {'decisions': [*decision['decisions'], *audit_decision['decisions']]}
                observation_basis.append(state.audit_decision_ref.digest)
            duplicate_targets = {row['finding_id']: row['duplicate_of'] for row in decision['decisions']
                if row['disposition'] == 'DUPLICATE'}
            fresh_failed = observed & (admitted | {key for key,target in duplicate_targets.items() if target in admitted})
            covered, conditions = set(), set()
            for row in failures:
                if not isinstance(row, dict) or set(row) != {'condition_id', 'finding_ids', 'rationale'}:
                    self._fallback_error('condition association requires condition_id, finding_ids and rationale')
                key, ids, rationale = row['condition_id'], row['finding_ids'], row['rationale']
                if not isinstance(key, str) or not key.strip() or not isinstance(rationale, str) or not rationale.strip():
                    self._fallback_error('TO semantic condition identity and rationale are required')
                if key in conditions or not isinstance(ids, list) or not ids or any(not isinstance(x,str) for x in ids) or len(set(ids)) != len(ids):
                    self._fallback_error('duplicate condition or invalid finding association')
                if not set(ids) <= fresh_failed or covered & set(ids):
                    self._fallback_error('association requires fresh admitted CRO failures, once each')
                conditions.add(key)
                covered.update(ids)
            if covered != fresh_failed:
                self._fallback_error('TO must associate every fresh admitted failed condition')
            if state.phase == 'CLEAN' and failures:
                self._fallback_error('clean completion cannot contain failed conditions')
            if critical and (state.phase != 'REPAIR_REQUIRED' or not fresh_failed):
                self._fallback_error('critical regression requires a fresh admitted blocking failure; CLEAN is forbidden')
            prior = config.get('cro_loop')
            self._validate_loop_comparison(task_id, state, store, review, prior, progress)
            if prior and prior['round_number'] == state.round_number:
                if prior.get('observation_basis') == observation_basis and 'progress' in prior:
                    if prior['revision'] != state.revision or prior['candidate_digest'] != state.candidate_digest or prior['failures'] != failures or prior.get('progress') != progress:
                        self._fallback_error('completed CRO loop cannot be reclassified')
                    return prior
                if prior['candidate_digest'] != state.candidate_digest:
                    self._fallback_error('same WORK loop candidate changed')
            if prior and prior['round_number'] > state.round_number:
                self._fallback_error('CRO loop history moved backwards')
            # Baseline is excluded. Re-review/audit of one WORK round replaces
            # its judgment against the same incoming streak, never counts twice.
            policy_baseline = not prior or 'progress' not in prior
            same_round = prior is not None and prior['round_number'] == state.round_number
            before = (prior.get('stagnant_repair_streak_before', 0) if same_round
                else prior.get('stagnant_repair_streak', 0) if prior else 0)
            streak = before
            if state.phase == 'CLEAN' or judgment == 'NET_PROGRESS':
                streak = 0
            elif not policy_baseline and state.round_number > 1 and judgment == 'STAGNATION':
                streak += 1
            # UNKNOWN and REGRESSION preserve the confirmed stagnant streak.
            # Critical regressions escalate to Root, independently of takeover.
            reason = None if state.phase == 'CLEAN' else (
                'stagnation' if streak >= 2 else 'round-limit' if state.round_number >= 10 else None)
            loop = dict(round_number=state.round_number, revision=state.revision,
                candidate_digest=state.candidate_digest, observation_basis=observation_basis,
                failures=failures, progress=progress, stagnant_repair_streak_before=before,
                stagnant_repair_streak=streak, root_escalation_required=critical,
                fallback_reason=reason)
            self._atomic_json(self._task_dir(task_id) / 'task.json', config | {'cro_loop':loop})
            return loop

    def handoff_claude(self, task_id, *, expected_round, expected_revision, candidate_digest):
        with self._task_operation(task_id):
            if os.environ.get('CLAUDE_AGY_PROVIDER_CONTEXT') == '1':
                self._fallback_error('provider cannot transfer execution ownership')
            config = self._config(task_id)
            if config.get('orchestration_owner','AGY') not in {'AGY','CLAUDE'}:
                self._fallback_error('execution ownership is unknown; Root recovery required')
            state, _ = self._loop_binding(task_id, expected_round, expected_revision, candidate_digest)
            loop = config.get('cro_loop')
            if not loop or (loop['round_number'], loop['revision'], loop['candidate_digest']) != (
                    expected_round, expected_revision, candidate_digest) or not loop['fallback_reason']:
                self._fallback_error('task is not eligible for Claude takeover')
            reason = loop['fallback_reason']
            if state.phase != 'REPAIR_REQUIRED' or not (
                (reason == 'round-limit' and state.round_number >= 10) or
                (reason == 'stagnation' and loop.get('stagnant_repair_streak', 0) >= 2)):
                self._fallback_error('task is not eligible for Claude takeover')
            workspace = self._require_canonical_workspace(config)
            self._assert_handoff_quiescent(task_id, workspace)
            if self._candidate_digest(workspace) != state.candidate_digest:
                self._fallback_error('live workspace drifted before Claude handoff')
            if config.get('orchestration_owner','AGY') == 'AGY':
                config = config | {'orchestration_owner':'CLAUDE'}
                self._atomic_json(self._task_dir(task_id) / 'task.json', config)
            from claude_agy_teamwork.task_sources import source_paths, source_instructions
            return dict(task_source_paths=list(source_paths(config)),
                task_source_instructions=source_instructions(source_paths(config)), orchestration_owner='CLAUDE', fallback_reason=loop['fallback_reason'],
                canonical_workspace_path=str(workspace), requirements_path=config.get('requirements_path'),
                remaining_obligations=[asdict(row) for row in state.repair_obligations],
                round_number=state.round_number, candidate_digest=state.candidate_digest)

    def _guard_agy_work(self, task_id):
        config = self._require_agy_owner(task_id)
        state = self._status_unchecked(task_id)
        if state and state.phase == 'PRODUCING' and state.round_number > 10:
            self._fallback_error('Claude takeover required; eleventh Agy WORK is forbidden')
        if state and state.phase == 'REPAIR_REQUIRED':
            loop = config.get('cro_loop')
            if loop and 'progress' not in loop:
                self._fallback_error('classify current CRO loop under the convergence policy before another Agy WORK')
            if state.round_number >= 10 or (loop and loop.get('fallback_reason')):
                self._fallback_error('Claude takeover required; another Agy WORK is forbidden')
            if ('current_round' in config or loop) and (not loop or
                (loop['round_number'],loop['revision'],loop['candidate_digest']) !=
                (state.round_number,state.revision,state.candidate_digest)):
                self._fallback_error('classify current CRO loop before another Agy WORK')
        return config
