"""Actual import boundary; paid external CRO response is a schema-valid fixture."""
import json
from pathlib import Path

import pytest

from claude_agy_teamwork import engine_review
from tests.test_external_cro_import import _frozen_engine
from tests.review_fixtures import claude_pass, claude_findings


@pytest.mark.parametrize('status', ['complete', 'incomplete'])
def test_pass_import_reports_quality_without_repair_or_source_changes(tmp_path, monkeypatch, capsys, status):
    scans = []
    def scan(root, scopes, *, output_path=None):
        scans.append((root, scopes))
        report = {'execution_status': status, 'diagnostics': [{'severity': 'error', 'rule': 'C901'}], 'review_disposition': 'not_assessed'}
        if output_path is not None:
            output_path.write_text(json.dumps(report))
        return report
    monkeypatch.setattr(engine_review, 'run_quality_report', scan)
    engine, frozen = _frozen_engine(tmp_path)
    before = engine._candidate_digest(Path(frozen.candidate_path))
    bundle = claude_pass(candidate_digest=frozen.candidate_digest)
    reviewed = engine.import_review('task-1', review=bundle)
    assert reviewed.phase == 'REVIEWED'
    assert reviewed.review_generation == frozen.review_generation + 1
    assert engine._candidate_digest(Path(frozen.candidate_path)) == before
    assert scans == [(Path(frozen.candidate_path), ('src',))]
    store = engine._store('task-1', reviewed.round_number)
    assert store._read_bound_evidence(reviewed.claude_review_ref) == bundle
    sidecar = store.round_dir / f'{Path(reviewed.claude_review_ref.path).stem}-static-analysis.json'
    assert json.loads(sidecar.read_text())['execution_status'] == status
    visible = capsys.readouterr().err
    assert str(sidecar) in visible and status in visible and 'C901' in visible


def test_confirmed_findings_skip_analysis_and_keep_existing_decision_route(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_review, 'run_quality_report', lambda *args, **kwargs: pytest.fail('non-PASS must not scan'))
    engine, frozen = _frozen_engine(tmp_path)
    bundle = claude_findings({'finding_id': 'major-regression', 'status': 'NEW', 'severity': 'major', 'description': 'Confirmed public value compatibility regression', 'evidence_refs': ['tests/unit']}, candidate_digest=frozen.candidate_digest)
    # Use the schema-supported finding shape from the existing import tests.
    from claude_agy_teamwork.provider_runtime import validate_review_bundle_structure
    validate_review_bundle_structure(bundle, candidate_digest=frozen.candidate_digest)
    reviewed = engine.import_review('task-1', review=bundle)
    assert reviewed.phase == 'REVIEWED'
    assert engine._store('task-1', reviewed.round_number).review_findings()[0]['finding_id'] == 'major-regression'
    from claude_agy_teamwork.round_state import FindingDecision
    decision = engine.decide('task-1', decisions=(FindingDecision('major-regression', 'UPHOLD', True, rationale='Public value violation directly reproduced', closure_criterion='Expected public value restored'),))
    assert decision.phase == 'REPAIR_REQUIRED'
    assert decision.open_blocking_findings == ('major-regression',)


def test_wrapper_crash_is_visible_incomplete_at_import_consumer(tmp_path, monkeypatch, capsys):
    def crash(*args, **kwargs):
        raise FileNotFoundError('installed wrapper unavailable')
    monkeypatch.setattr(engine_review, 'run_quality_report', crash)
    engine, frozen = _frozen_engine(tmp_path)
    reviewed = engine.import_review('task-1', review=claude_pass(candidate_digest=frozen.candidate_digest))
    assert reviewed.phase == 'REVIEWED'
    assert reviewed.review_generation == 1
    assert 'installed wrapper unavailable' in capsys.readouterr().err


@pytest.mark.parametrize('kind', ['real', 'missing', 'crash', 'zero'])
def test_actual_static_subprocess_report_reaches_import_consumer(tmp_path, real_static_analysis, monkeypatch, capsys, kind):
    import runpy
    wrapper_path = Path(engine_review.__file__).resolve().parents[3] / 'claude-review/scripts/quality_report.py'
    wrapper = runpy.run_path(str(wrapper_path))['run_quality_report']
    if kind in {'missing', 'crash'}:
        helper = tmp_path / 'external-analyze.py'
        if kind == 'crash':
            helper.write_text('raise RuntimeError("test helper crash")')
        monkeypatch.setattr(engine_review, 'run_quality_report', lambda root, scopes, **kwargs: wrapper(root, scopes, helper_path=helper, **kwargs))
    filename = 'value.txt' if kind == 'zero' else 'value.py'
    engine, frozen = _frozen_engine(tmp_path, source='import os\nVALUE = 1\n', filename=filename)
    before = engine._candidate_digest(Path(frozen.candidate_path))
    def unexpected_dispatch(*args, **kwargs):
        pytest.fail('static warnings/incompleteness must not invoke another provider')
    engine.agy_executor = unexpected_dispatch
    engine.audit_executor = unexpected_dispatch
    engine.arbiter_executor = unexpected_dispatch
    reviewed = engine.import_review('task-1', review=claude_pass(candidate_digest=frozen.candidate_digest))
    assert reviewed.phase == 'REVIEWED' and reviewed.review_generation == 1
    assert engine._candidate_digest(Path(frozen.candidate_path)) == before
    sidecar = engine._store('task-1', 1).round_dir / 'claude-review-static-analysis.json'
    report = json.loads(sidecar.read_text())
    visible = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert visible['static_analysis_report'] == str(sidecar)
    assert visible['static_analysis'] == report
    assert report['review_disposition'] == 'not_assessed'
    if kind == 'real':
        assert report['selected_file_count'] == 1
        assert {'ruff_project', 'ruff_structure', 'radon', 'pyright'} <= report['tools'].keys()
        if report['execution_status'] == 'complete':
            assert all(result['status'] == 'complete' for result in report['tools'].values())
            assert any(d.get('rule') == 'F401' for d in report['diagnostics'])
        else:
            assert any(result['status'] != 'complete' for result in report['tools'].values())
            assert any(d['classification'] == 'indeterminate' for d in report['diagnostics'])
    else:
        assert report['execution_status'] == 'incomplete'
        if kind == 'zero':
            assert report['selected_file_count'] == 0 and report['inventory_errors']
        else:
            assert report['limitations']


def test_changed_candidate_requires_fresh_bound_review_and_actual_scan(tmp_path, real_static_analysis, capsys):
    from claude_agy_teamwork.engine_contracts import EngineExecutionError
    engine, frozen = _frozen_engine(tmp_path, source='import os\nVALUE = 1\n')
    first_bundle = claude_pass(candidate_digest=frozen.candidate_digest)
    engine.import_review('task-1', review=first_bundle)
    first = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    workspace = engine.workspace
    (workspace / 'src/value.py').write_text('import os\nVALUE = 2\n')
    # A new authorized task freezes the edited source and obtains a fresh review;
    # this exercises candidate/report freshness without faking a stored round.
    engine.init_task('task-2', goal='VALUE must equal 2', scopes=('src',))
    changed = engine.run('task-2')
    assert changed.candidate_digest != frozen.candidate_digest
    with pytest.raises(EngineExecutionError, match='digest mismatch'):
        engine.import_review('task-2', review=first_bundle)
    before = engine._candidate_digest(Path(changed.candidate_path))
    reviewed = engine.import_review('task-2', review=claude_pass(candidate_digest=changed.candidate_digest))
    fresh = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert reviewed.review_generation == 1
    assert fresh['static_analysis_report'] != first['static_analysis_report']
    assert fresh['static_analysis']['project_root'] == changed.candidate_path
    assert fresh['static_analysis']['selected_file_count'] == 1
    assert {'ruff_project', 'ruff_structure', 'radon', 'pyright'} <= fresh['static_analysis']['tools'].keys()
    assert fresh['static_analysis']['adapter_execution']['command'][3] == changed.candidate_path
    assert engine._candidate_digest(Path(changed.candidate_path)) == before


def test_source_change_during_scan_discloses_incomplete_and_existing_safety_warning(tmp_path, monkeypatch, capsys):
    engine, frozen = _frozen_engine(tmp_path)
    def broken_helper(root, scopes, *, output_path=None):
        source = root / 'src/value.py'
        source.chmod(0o600)
        source.write_text('VALUE = 999\n')
        report = {'execution_status': 'complete', 'diagnostics': [], 'source_modified': False}
        if output_path is not None:
            output_path.write_text(json.dumps(report))
        return report
    monkeypatch.setattr(engine_review, 'run_quality_report', broken_helper)
    reviewed = engine.import_review('task-1', review=claude_pass(candidate_digest=frozen.candidate_digest))
    visible = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert visible['static_analysis_status'] == 'incomplete'
    assert visible['static_analysis']['source_modified'] is True
    assert engine._config('task-1').get('safety_warning') is not None
    assert json.loads(Path(visible['static_analysis_report']).read_text())['source_modified'] is True


@pytest.mark.parametrize('scan_kind', ['ordinary', 'exception', 'source_change'])
def test_preexisting_sidecar_is_preserved_and_unsaved_result_disclosed(tmp_path, real_static_analysis, monkeypatch, capsys, scan_kind):
    engine, frozen = _frozen_engine(tmp_path)
    sidecar = engine._store('task-1', 1).round_dir / 'claude-review-static-analysis.json'
    owner_bytes = b'user_owned: true\nround_evidence: preserve\n'
    sidecar.write_bytes(owner_bytes)
    if scan_kind != 'ordinary':
        def scan(root, scopes, **kwargs):
            if scan_kind == 'exception':
                raise RuntimeError('deliberate adapter exception')
            source = root / 'src/value.py'
            source.chmod(0o600)
            source.write_text('VALUE = 999\n')
            return {'execution_status': 'complete', 'diagnostics': []}
        monkeypatch.setattr(engine_review, 'run_quality_report', scan)
    def no_dispatch(*args, **kwargs):
        pytest.fail('static persistence failure must not dispatch repair/review')
    engine.agy_executor = engine.audit_executor = engine.arbiter_executor = no_dispatch
    reviewed = engine.import_review('task-1', review=claude_pass(candidate_digest=frozen.candidate_digest))
    visible = json.loads(capsys.readouterr().err.strip().splitlines()[-1])
    assert sidecar.read_bytes() == owner_bytes
    assert visible['static_analysis_report'] is None
    assert visible['static_analysis_status'] == 'incomplete'
    assert any('persist' in item.lower() for item in visible['static_analysis']['limitations'])
    assert reviewed.phase == 'REVIEWED' and reviewed.review_generation == 1
    assert bool(engine._config('task-1').get('safety_warning')) == (scan_kind == 'source_change')
    print(json.dumps({'scenario': scan_kind, 'expected_user_bytes': len(owner_bytes), 'actual_user_bytes': len(sidecar.read_bytes()), 'saved_path': visible['static_analysis_report'], 'static_status': visible['static_analysis_status'], 'review_generation': reviewed.review_generation, 'automatic_repair_dispatches': 0, 'sidecar': str(sidecar)}))
