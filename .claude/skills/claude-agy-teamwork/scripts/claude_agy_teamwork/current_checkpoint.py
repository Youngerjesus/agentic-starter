"""Latest-basis transitions. Old rounds are audit history, never a resume input."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import signal
import subprocess
import tempfile
import uuid
from dataclasses import asdict
from pathlib import Path

from claude_agy_teamwork.round_state import RoundState, RoundStateError, RoundStateStore

CHECK_TIMEOUT_SECONDS = 300
SCRATCH_CHANGE_LIMIT = 256
ORIGINAL_SMOKE_REPORT = Path('.runtime/smoke_live_test/smoke_report.json')


def _scratch_change_diagnostics(before, after):
    previous = {entry.path: entry for entry in before.entries}
    current = {entry.path: entry for entry in after.entries}
    paths = [path for path in previous.keys() | current.keys()
        if previous.get(path) != current.get(path)]
    priority = ORIGINAL_SMOKE_REPORT.as_posix()
    paths.sort(key=lambda path: (path != priority, path))
    changes = []
    for path in paths[:SCRATCH_CHANGE_LIMIT]:
        old, new = previous.get(path), current.get(path)
        changes.append({'path': path,
            'before_kind': old.kind if old else None,
            'after_kind': new.kind if new else None,
            'before_sha256': old.content_sha256 if old else None,
            'after_sha256': new.content_sha256 if new else None})
    return changes, len(paths), len(paths) > SCRATCH_CHANGE_LIMIT


def _sandbox_profile(*protected: Path) -> str:
    # Seatbelt applies to descendants too. Resolve the canonical vnode path first.
    return '(version 1) (allow default) ' + ' '.join(
        '(deny file-write* (subpath ' + json.dumps(str(path.resolve())) + '))'
        for path in protected)


def _require_write_boundary(canonical: Path, task_dir: Path) -> str:
    sandbox = shutil.which('sandbox-exec') if platform.system() == 'Darwin' else None
    if not sandbox:
        raise RoundStateError('canonical write-denial boundary is unavailable')
    # Prove the policy on a writable, disposable file before reserving the attempt.
    with tempfile.TemporaryDirectory(prefix='agy-check-boundary-') as directory:
        roots = (Path(directory) / 'canonical', Path(directory) / 'task')
        for root in roots:
            root.mkdir()
            (root / 'canary').write_text('unchanged')
        profile = _sandbox_profile(*roots)
        allowed = subprocess.run([sandbox, '-p', profile,
            '/usr/bin/python3', '-c', 'import pathlib,sys; pathlib.Path(sys.argv[1]).read_text()', str(roots[0] / 'canary')],
            capture_output=True, timeout=10, check=False)
        if allowed.returncode != 0:
            raise RoundStateError('canonical write-denial boundary did not hold')
        for root in roots:
            canary = root / 'canary'
            probe = subprocess.run([sandbox, '-p', profile,
                '/usr/bin/python3', '-c',
                'import os,sys; os.open(sys.argv[1], os.O_WRONLY)', str(canary)],
                capture_output=True, timeout=10, check=False)
            if probe.returncode == 0 or canary.read_text() != 'unchanged':
                raise RoundStateError('canonical write-denial boundary did not hold')
    return sandbox


def _run_isolated_check(argv, *, canonical: Path, task_dir: Path, candidate_digest: str,
                        sandbox: str, external_read_only_dirs: tuple[Path, ...] = ()):
    from claude_agy_teamwork.engine import _copy_snapshot_file
    from claude_agy_teamwork.input_isolation import read_only_root_rules, validate_read_only_root
    for root in external_read_only_dirs:
        validate_read_only_root(root)
    with tempfile.TemporaryDirectory(prefix='agy-current-check-') as directory:
        candidate = Path(directory) / 'candidate'
        # Out-of-scope generated entries are never candidate content; the
        # disposable copy matches the frozen candidate that excluded them.
        from claude_agy_teamwork.engine_candidate import CandidateWorkspace
        from claude_agy_teamwork.engine_contracts import EngineExecutionError
        scopes = json.loads((task_dir / 'task.json').read_text(encoding='utf-8')).get('scopes')
        try:
            excluded = (frozenset(CandidateWorkspace._out_of_scope_entries(canonical, tuple(scopes)))
                        if scopes else frozenset())
        except EngineExecutionError:
            # Non-excludable entries are copied; the digest check below fails closed.
            excluded = frozenset()
        root = canonical.resolve()

        def ignore_excluded(current: str, names: list[str]) -> set[str]:
            parent = Path(current).resolve().relative_to(root)
            return {name for name in names if (parent / name).as_posix() in excluded}
        shutil.copytree(canonical, candidate, symlinks=True, copy_function=_copy_snapshot_file,
                        ignore=ignore_excluded if excluded else None)
        from claude_agy_teamwork.security import CandidateIdentityError, capture_candidate_identity
        algorithm = _candidate_algorithm_for_copy(task_dir)
        before = capture_candidate_identity(candidate, root_binding='candidate', algorithm=algorithm)
        if before.digest != candidate_digest:
            raise RoundStateError('disposable check candidate differs from frozen candidate')
        environment = dict(os.environ)
        environment['PYTHONDONTWRITEBYTECODE'] = '1'
        profile = _sandbox_profile(canonical, task_dir)
        if external_read_only_dirs:
            profile += '\n' + read_only_root_rules(external_read_only_dirs)
        process = subprocess.Popen([sandbox, '-p', profile, *argv],
            cwd=candidate, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True, env=environment)
        try:
            stdout, stderr = process.communicate(timeout=CHECK_TIMEOUT_SECONDS)
            timed_out = False
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = process.communicate()
            timed_out = True
        try:
            after = capture_candidate_identity(candidate, root_binding='candidate', algorithm=algorithm)
            changes, change_count, truncated = _scratch_change_diagnostics(before, after)
            scratch_identity_error = None
        except CandidateIdentityError as exc:
            changes, change_count, truncated = [], None, False
            scratch_identity_error = str(exc)
        actual_returncode = process.returncode
        returncode = 124 if timed_out else actual_returncode
        if scratch_identity_error is not None:
            returncode = 125
        return (returncode, stdout, stderr, timed_out, actual_returncode,
            changes, change_count, truncated, scratch_identity_error)


def _candidate_algorithm_for_copy(task_dir: Path) -> str:
    from claude_agy_teamwork.security import CANDIDATE_V1, CANDIDATE_V2_PYC
    try:
        value = json.loads((task_dir / 'task.json').read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RoundStateError('check candidate identity policy is unavailable') from exc
    algorithm = value.get('candidate_identity_algorithm', CANDIDATE_V1)
    if algorithm not in {CANDIDATE_V1, CANDIDATE_V2_PYC}:
        raise RoundStateError('check candidate identity policy is invalid')
    return algorithm


def _assert_check_processes_quiescent(canonical: Path, task_dir: Path) -> None:
    """Fail closed if a process still references either protected tree."""
    lsof = shutil.which('lsof')
    if not lsof:
        raise RoundStateError('current check process quiescence cannot be inspected')
    roots = (canonical.resolve(), task_dir.resolve())
    for path in roots:
        try:
            scan = subprocess.run([lsof, '-Fn', '+D', str(path)],
                capture_output=True, text=True, timeout=30, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RoundStateError('current check process quiescence scan timed out') from exc
        if scan.returncode not in (0, 1) or scan.stderr:
            raise RoundStateError('current check process quiescence scan failed')
        pid = None
        for line in scan.stdout.splitlines():
            if line.startswith('p') and line[1:].isdigit():
                pid = int(line[1:])
            elif line.startswith('n') and pid is not None and pid != os.getpid():
                raise RoundStateError('current check process quiescence is unproven')


def requirements_digest(config, workspace):
    content = config['goal'].encode()
    from claude_agy_teamwork.task_sources import source_paths
    for selected in source_paths(config):
        path = workspace / selected
        if path.is_symlink() or not path.is_file():
            raise RoundStateError('accepted requirements are unavailable')
        content += b'\0' + path.read_bytes()
    return hashlib.sha256(content).hexdigest()


def config_basis(config, workspace):
    basis = {key: config.get(key) for key in (
        'task_id', 'goal', 'scopes', 'requirements_path',
        'canonical_workspace_path', 'workspace_identity')} | {
        'requirements_digest': requirements_digest(config, workspace)}
    if config.get('task_source_paths'):
        basis['task_source_paths'] = config['task_source_paths']
    if 'candidate_identity_algorithm' in config:
        basis['candidate_identity_algorithm'] = config['candidate_identity_algorithm']
    return basis


def predecessor_state(state):
    basis = state.latest_basis
    value = basis['confirmed_candidate']
    return RoundState(
        round_number=value['round_number'], conversation_id=value['conversation_id'],
        scope_digest=state.scope_digest, predecessor_digest=None,
        phase='REPAIR_REQUIRED', candidate_digest=value['digest'], candidate_path=value['path'],
        completed_review_digests=tuple(basis['reviewed_digests']),
        open_blocking_findings=tuple(x['finding_id'] for x in basis['repair_input']),
        repair_obligations=RoundStateStore._obligations_from(basis['repair_input']),
    )


class CurrentCheckpointMixin:
    def _make_latest_basis(self, config, state, *, round_number):
        workspace = self._require_canonical_workspace(config)
        basis = config_basis(config, workspace)
        confirmed = None
        obligations = ()
        reviewed = ()
        if state is not None and not (state.phase == 'PRODUCING' and state.round_number == 1):
            if state.phase == 'PRODUCING':
                prior = predecessor_state(state) if state.latest_basis else self._store(config['task_id'], state.round_number - 1).load()
            else:
                prior = state
            if prior.candidate_path is None or prior.candidate_digest is None:
                raise RoundStateError('latest confirmed candidate is missing')
            source = Path(prior.candidate_path)
            if self._candidate_digest(source) != prior.candidate_digest:
                self._observe_snapshot_warning(config['task_id'], state, source)
                from claude_agy_teamwork.workflow import SafetyDecisionPending
                raise SafetyDecisionPending()
            destination = self._store(config['task_id'], round_number).round_dir / 'basis'
            if destination.is_symlink():
                raise RoundStateError('basis must be a plain directory')
            if destination.exists() and any(destination.iterdir()):
                # An unpublished interrupted copy is not a new authority. Reuse only
                # a complete, identical sealed snapshot; never pick arbitrary files.
                snapshots = list(destination.iterdir())
                matches = [path for path in snapshots if path.name.startswith('snapshot-')
                    and self._candidate_digest(path) == prior.candidate_digest]
                if len(matches) != 1:
                    if not self._selected_candidate_approved(self._config(config['task_id']), state):
                        self._record_warning(config['task_id'], ['unpublished basis snapshot differs from confirmed source'], state,
                            candidate_path=source, candidate_digest=prior.candidate_digest, finish=prior.finish)
                        from claude_agy_teamwork.workflow import SafetyDecisionPending
                        raise SafetyDecisionPending()
                    warnings = []
                    target, copied_digest = self._publish_snapshot(source, destination, tuple(config['scopes']),
                        identity_root='candidate', warnings=warnings)
                    if copied_digest != prior.candidate_digest:
                        raise RoundStateError('selected basis cannot be bound to confirmed predecessor')
                else:
                    target = matches[0]
            else:
                warnings = []
                target, copied_digest = self._publish_snapshot(source, destination, tuple(config['scopes']),
                    identity_root='candidate', warnings=warnings)
                if warnings:
                    self._record_warning(config['task_id'], warnings, state, candidate_path=source,
                        candidate_digest=prior.candidate_digest, finish=prior.finish)
                    from claude_agy_teamwork.workflow import SafetyDecisionPending
                    raise SafetyDecisionPending()
            confirmed = {'digest': prior.candidate_digest, 'path': str(target),
                         'round_number': prior.round_number, 'conversation_id': prior.conversation_id}
            obligations = state.repair_obligations
            reviewed = state.completed_review_digests
        basis.update(confirmed_candidate=confirmed,
                     repair_input=[asdict(x) for x in obligations],
                     reviewed_digests=list(reviewed))
        return json.loads(json.dumps(basis))

    def _validate_latest_basis(self, config, state):
        basis = state.latest_basis
        if not isinstance(basis, dict):
            raise RoundStateError('current checkpoint basis is missing')
        expected = config_basis(config, self._require_canonical_workspace(config))
        if any(basis.get(key) != value for key, value in expected.items()):
            raise RoundStateError('current checkpoint requirements or workspace basis drifted')
        scope_digest = hashlib.sha256(json.dumps(config['scopes'], separators=(',', ':')).encode()).hexdigest()
        if state.scope_digest != scope_digest:
            raise RoundStateError('current checkpoint scope drifted')
        try:
            confirmed = basis['confirmed_candidate']
            if confirmed is not None:
                path = self._require_round_snapshot(config['task_id'], state.round_number,
                    Path(confirmed['path']), area='basis')
                if self._candidate_digest(path) != confirmed['digest']:
                    raise RoundStateError('current basis candidate drifted')
                if state.phase == 'PRODUCING':
                    if state.predecessor_digest != confirmed['digest']:
                        raise RoundStateError('current predecessor basis drifted')
                    if (json.loads(json.dumps([asdict(x) for x in state.repair_obligations])) != basis['repair_input']
                        or list(state.completed_review_digests) != basis['reviewed_digests']):
                        raise RoundStateError('current repair input basis drifted')
                    origin = state.handoff_from_conversation_id or state.conversation_id
                    if origin != confirmed['conversation_id']:
                        raise RoundStateError('current handoff basis drifted')
            elif state.predecessor_digest is not None or (state.phase == 'PRODUCING' and state.repair_obligations):
                raise RoundStateError('current confirmed candidate is missing')
            if state.candidate_digest is not None:
                snapshot = self._require_round_snapshot(config['task_id'], state.round_number, Path(state.candidate_path))
                if self._candidate_digest(snapshot) != state.candidate_digest:
                    self._observe_snapshot_warning(config['task_id'], state, snapshot)
                if (self._candidate_digest(self._require_canonical_workspace(config)) != state.candidate_digest
                    and not self._selected_candidate_approved(config, state)):
                    raise RoundStateError('current candidate drifted')
            known = {state.conversation_id, state.handoff_from_conversation_id}
            if config.get('conversation_id') not in known:
                raise RoundStateError('current task conversation basis drifted')
            if state.finding_decision_ref is not None and not state.audit_decision_ref:
                decision = self._store(config['task_id'], state.round_number)._read_bound_evidence(state.finding_decision_ref)
                if 'repair_obligations' in decision and decision['repair_obligations'] != json.loads(json.dumps([asdict(x) for x in state.repair_obligations])):
                    raise RoundStateError('current decision obligation basis drifted')
        except (KeyError, TypeError, ValueError) as exc:
            raise RoundStateError('current checkpoint basis has invalid shape') from exc

    def _activate_current_round(self, task_id, state):
        config = self._config(task_id)
        self._validate_latest_basis(config, state)
        self._atomic_json(self._task_dir(task_id) / 'task.json', config | {'current_round': state.round_number})

    def migrate_checkpoint(self, task_id, *, expected_round, expected_revision, live_workspace_digest):
        if os.environ.get('CLAUDE_AGY_PROVIDER_CONTEXT') == '1':
            raise RoundStateError('migration is forbidden from an Agy provider')
        with self._task_operation(task_id):
            config = self._config(task_id)
            if config.get('safety_warning') is not None:
                return self._status_unchecked(task_id)
            workspace = self._require_canonical_workspace(config)
            if Path.cwd().resolve().is_relative_to(workspace):
                raise RoundStateError('migration is forbidden from the canonical workspace')
            if 'current_round' in config:
                state = self._status_unchecked(task_id)
                if (state is None or state.round_number != expected_round
                    or state.latest_basis.get('migration_revision') != expected_revision
                    or self._candidate_digest(workspace) != live_workspace_digest):
                    raise RoundStateError('migration replay binding is stale')
                self._assert_handoff_quiescent(task_id, workspace)
                return state
            numbers = self._round_numbers(task_id)
            if not numbers or numbers[-1] != expected_round:
                raise RoundStateError('migration current round is stale')
            store = self._store(task_id, expected_round)
            state = store.load()
            if state.revision != expected_revision or state.active_operation is not None:
                raise RoundStateError('migration requires exact idle current state')
            if state.phase not in {'PRODUCING', 'REPAIR_REQUIRED', 'FROZEN'}:
                raise RoundStateError('migration requires producing, frozen, or repair boundary')
            self._assert_handoff_quiescent(task_id, workspace)
            if self._candidate_digest(workspace) != live_workspace_digest:
                raise RoundStateError('migration live workspace digest is stale')
            # This is the only historical validation path after activation.
            if state.latest_basis is None:
                if state.phase == 'PRODUCING':
                    if state.round_number == 1:
                        self._validate_handoff_unpublished(task_id, state)
                        expected_scope = hashlib.sha256(json.dumps(config['scopes'], separators=(',', ':')).encode()).hexdigest()
                        if (state.scope_digest != expected_scope or state.predecessor_digest is not None
                            or state.open_blocking_findings or state.repair_obligations
                            or state.completed_review_digests or state.handoff_from_conversation_id is not None
                            or state.production_handoff is not None or state.production_reframe_ref is not None
                            or state.conversation_id != config.get('conversation_id')):
                            raise RoundStateError('first-round producing migration basis is invalid')
                    else:
                        self._validate_production_handoff_lineage(task_id, config, state)
                        store.read_production_reframe_for_producer(task_id=task_id,
                            goal_digest=hashlib.sha256(config['goal'].encode()).hexdigest(),
                            canonical_workspace_path=config['canonical_workspace_path'],
                            workspace_identity=config['workspace_identity'])
                elif state.phase == 'REPAIR_REQUIRED':
                    self._validate_repair_history_lineage(task_id, state)
                    self._validate_repair_obligation_binding(task_id, state)
                    if live_workspace_digest != state.candidate_digest:
                        raise RoundStateError('migration settled workspace drifted')
                elif live_workspace_digest != state.candidate_digest:
                    raise RoundStateError('migration frozen workspace drifted')
                from claude_agy_teamwork.workflow import SafetyDecisionPending
                try:
                    basis = self._make_latest_basis(config, state, round_number=state.round_number)
                except SafetyDecisionPending:
                    return state
                basis['migration_revision'] = expected_revision
                # Do not increment revision: legacy reframe/handoff revision bindings
                # remain intact. No previous execution/review/check evidence is invented.
                state = store.install_latest_basis(state, basis)
            elif state.latest_basis.get('migration_revision') != expected_revision:
                raise RoundStateError('interrupted migration binding is stale')
            self._activate_current_round(task_id, state)
            return state

    def check(self, task_id, *, argv, case_ids=()):
        """Execute a current-candidate check; caller cannot import a passing result."""
        if os.environ.get('CLAUDE_AGY_PROVIDER_CONTEXT') == '1':
            raise RoundStateError('current checks require outer orchestration')
        if not isinstance(argv, (list, tuple)) or not argv or any(not isinstance(x, str) or not x for x in argv):
            raise RoundStateError('check argv must be nonempty strings')
        if not isinstance(case_ids, (list, tuple)) or any(not isinstance(x, str) or not x for x in case_ids):
            raise RoundStateError('check case_ids must be strings')
        with self._task_operation(task_id):
            config = self._config(task_id)
            state = self._status_unchecked(task_id)
            if state is None or state.latest_basis is None or state.phase not in {'FROZEN', 'REVIEWED'} or state.finish is None:
                raise RoundStateError('current checks require a finalized frozen checkpoint')
            workspace = self._require_canonical_workspace(config)
            self._assert_handoff_quiescent(task_id, workspace)
            if self._candidate_digest(workspace) != state.candidate_digest:
                raise RoundStateError('check workspace candidate is stale')
            from claude_agy_teamwork.input_isolation import InputIsolationError, validate_read_only_root
            external_roots = tuple(Path(raw) for raw in config.get('external_read_only_dirs', []))
            try:
                for root in external_roots:
                    validate_read_only_root(root)
            except (OSError, InputIsolationError) as exc:
                raise RoundStateError(str(exc)) from exc
            store = self._store(task_id, state.round_number)
            check_id = uuid.uuid4().hex
            sandbox = _require_write_boundary(workspace, self._task_dir(task_id))
            # Reserve before launch. A crash/launch failure remains UNKNOWN.
            store.reserve_check(check_id)
            if os.path.isabs(argv[0]) and not Path(argv[0]).exists():
                store.mark_check_launch_failed(check_id)
                raise FileNotFoundError(argv[0])
            (returncode, stdout, stderr, timed_out, process_returncode,
             scratch_changes, scratch_change_count, scratch_changes_truncated,
             scratch_identity_error) = _run_isolated_check(
                argv, canonical=workspace, task_dir=self._task_dir(task_id),
                candidate_digest=state.candidate_digest, sandbox=sandbox,
                external_read_only_dirs=external_roots)
            self._assert_handoff_quiescent(task_id, workspace)
            from claude_agy_teamwork.security import CandidateIdentityError
            try:
                candidate_preserved = self._candidate_digest(workspace) == state.candidate_digest
            except CandidateIdentityError:
                candidate_preserved = False
            if not candidate_preserved:
                returncode = 125
            from claude_agy_teamwork.security import SecurityGuard
            redact_text = SecurityGuard(str(workspace)).redact_secrets
            record = {'check_id': check_id, 'round_number': state.round_number,
                'candidate_digest': state.candidate_digest,
                'requirements_digest': state.latest_basis['requirements_digest'],
                'argv': list(argv), 'case_ids': list(dict.fromkeys(case_ids)),
                'returncode': returncode, 'stdout': redact_text(stdout),
                'stderr': redact_text(stderr), 'timed_out': timed_out,
                'process_returncode': process_returncode,
                'candidate_preserved': candidate_preserved,
                'scratch_changes': scratch_changes,
                'scratch_change_count': scratch_change_count,
                'scratch_changes_truncated': scratch_changes_truncated,
                'scratch_identity_error': scratch_identity_error}
            return store.complete_check(check_id, record)

    def abandon_check(self, task_id, *, expected_round, expected_revision,
                      expected_attempt, expected_candidate_digest,
                      external_quiescence_confirmed=False):
        if os.environ.get('CLAUDE_AGY_PROVIDER_CONTEXT') == '1':
            raise RoundStateError('current check abandonment requires outer orchestration')
        with self._task_operation(task_id):
            config = self._config(task_id)
            state = self._status_unchecked(task_id)
            if state is None or state.round_number != expected_round or state.latest_basis is None:
                raise RoundStateError('current check abandonment round is stale')
            workspace = self._require_canonical_workspace(config)
            self._assert_handoff_quiescent(task_id, workspace)
            if external_quiescence_confirmed:
                _assert_check_processes_quiescent(workspace, self._task_dir(task_id))
            if state.candidate_digest != expected_candidate_digest or self._candidate_digest(workspace) != expected_candidate_digest:
                raise RoundStateError('current check abandonment requires restored canonical digest')
            return self._store(task_id, expected_round).abandon_check(
                expected_revision=expected_revision, expected_attempt=expected_attempt,
                expected_candidate_digest=expected_candidate_digest,
                external_quiescence_confirmed=external_quiescence_confirmed)

    def project_check(self, task_id, record, *, full_output=False):
        """Project one executed check without changing stored state or closure inputs."""
        from claude_agy_teamwork.check_reporting import project_check
        evidence = self._store(task_id, record['round_number']).round_dir / f"check-{record['check_id']}.json"
        return project_check(record, evidence, full_output=full_output)

    def check_detail(self, task_id, *, check_id, stream):
        """Select current compact stream evidence, retaining identity/outcome/case metadata."""
        if stream not in {'stdout', 'stderr'}:
            raise RoundStateError('check detail stream must be stdout or stderr')
        packet = self.review_context(task_id, full_output=True)
        for check in packet['current_checks']:
            if check['check_id'] == check_id:
                return {key: value for key, value in check.items()
                    if key not in {'stdout', 'stderr'} or key == stream}
        raise RoundStateError('check detail requires a current check ID')

    def review_context(self, task_id, *, full_output=False):
        """Blind CRO packet: contract, candidate, open cause cases, current direct checks."""
        from claude_agy_teamwork.task_sources import source_paths, source_instructions
        config = self._config(task_id)
        if config.get('task_sources_refreshed'):
            with self._task_operation(task_id):
                config = self._config(task_id)
                state = self._pending_source_refresh_state(config)
                workspace = self._require_canonical_workspace(config)
                self._assert_handoff_quiescent(task_id, workspace)
                from claude_agy_teamwork.round_state import obligation_packet
                return {'task_id': task_id, 'round_number': state.round_number,
                    'candidate_digest': self._candidate_digest(workspace), 'candidate_path': str(workspace),
                    'goal': config['goal'], 'requirements_path': config.get('requirements_path'),
                    'task_source_paths': list(source_paths(config)),
                    'requirements_digest': requirements_digest(config, workspace),
                    'open_issues': [obligation_packet(x) for x in state.repair_obligations],
                    'current_checks': [], 'source_refresh_review': True,
                    'instructions': source_instructions(source_paths(config)) +
                        ' Independently inspect current full source and relevant checks. Historical finish and '
                        'reviews prove no conformity to refreshed inputs. Return the existing review bundle '
                        'with current_confirmation round_number, requirements_digest, check_ids, '
                        'confirmed_case_ids and full_requirements_review for current-candidate recovery.'}
        state = self.status(task_id)
        if (state is None or state.latest_basis is None
            or state.phase not in {'FROZEN', 'REVIEWED'}
            or (state.phase == 'REVIEWED' and state.finding_decision_ref is not None)
            or state.finish is None or state.active_operation is not None):
            raise RoundStateError('review context requires a frozen current checkpoint')
        from claude_agy_teamwork.round_state import obligation_packet
        original_report = Path(state.candidate_path) / ORIGINAL_SMOKE_REPORT
        return {'task_id': task_id, 'round_number': state.round_number,
            'candidate_digest': state.candidate_digest, 'candidate_path': state.candidate_path,
            'original_candidate_report_path': str(original_report) if original_report.is_file() else None,
            'goal': config['goal'], 'requirements_path': config.get('requirements_path'),
            'task_source_paths': list(source_paths(config)),
            'task_source_instructions': source_instructions(source_paths(config)),
            'requirements_digest': state.latest_basis['requirements_digest'],
            'open_issues': [obligation_packet(x) for x in state.repair_obligations],
            'current_checks': [self.project_check(task_id, check, full_output=full_output) for check in state.current_checks],
            'instructions': 'Independently inspect the candidate and complete accepted requirements. '
                'Treat scratch changes, stdout, and regenerated PASS reports as test diagnostics only. '
                'Inspect the sealed original candidate report and executed source evidence for actual-source cases. '
                'Confirm every resolved case against its fixed closure criterion and current checks. '
                'Return current_confirmation with round_number, requirements_digest, check_ids, '
                'confirmed_case_ids, full_requirements_review. Agy claims and historical rounds '
                'are not review inputs. Zero open issues does not replace full requirements review.'}
