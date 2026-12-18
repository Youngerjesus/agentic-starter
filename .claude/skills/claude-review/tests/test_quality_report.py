"""Wrapper contract against a controlled helper subprocess.

The actual analyzer, its static tools and process-tree reaping are exercised in
test_quality_report_processes.py.
"""
import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'quality_report.py'


def load_wrapper():
    spec = importlib.util.spec_from_file_location('quality_report', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_shell_wrapper():
    """Wrapper whose helper interpreter is /bin/sh instead of the current Python.

    The wrapper starts its helper without a bytecode cache, so a Python helper costs about
    80 ms; a shell helper costs about 5 ms. Interpreter selection itself is pinned by
    test_wrapper_uses_current_python_explicit_scopes_and_whole_run_deadline.
    """
    module = load_wrapper()
    module.sys = SimpleNamespace(executable='/bin/sh')
    return module


# Prints {"execution_status": "complete", "argv": [<arguments>]} plus any extra fields given
# as JSON members in $EXTRA (test paths contain no quotes or backslashes).
ARGV_ECHO = """printf '{"execution_status": "complete"%s, "argv": [' "$EXTRA"
sep=
for arg do printf '%s"%s"' "$sep" "$arg"; sep=', '; done
printf ']}\\n'
"""


@pytest.mark.parametrize('kind', ['warning', 'missing', 'crash', 'malformed'])
def test_quality_report_keeps_diagnostics_separate_from_approval(tmp_path, kind):
    module = load_shell_wrapper()
    source = tmp_path / 'project'
    source.mkdir()
    code = source / 'sample.py'
    code.write_text('VALUE = 1\n')
    helper = tmp_path / 'analyze.sh'
    if kind == 'warning':
        helper.write_text("""echo '{"execution_status":"complete", "diagnostics":[{"severity":"error", "rule":"C901"}]}'""")
    elif kind == 'crash':
        helper.write_text('echo "RuntimeError: broken tool" >&2; exit 1')
    elif kind == 'malformed':
        helper.write_text('echo "not JSON"')
    output = tmp_path / 'evidence' / 'analysis.json'
    report = module.run_quality_report(source, ['.'], output_path=output, helper_path=helper)
    assert report['execution_status'] == ('complete' if kind == 'warning' else 'incomplete')
    assert report['review_disposition'] == 'not_assessed'
    assert report['source_modified'] is False
    assert json.loads(output.read_text()) == report
    assert code.read_text() == 'VALUE = 1\n'
    assert sorted(p.name for p in source.iterdir()) == ['sample.py']
    if kind == 'warning':
        assert report['diagnostics'][0]['severity'] == 'error'
    else:
        assert report['limitations']


def test_wrapper_uses_current_python_explicit_scopes_and_whole_run_deadline(tmp_path):
    module = load_wrapper()
    helper = tmp_path / 'analyze.py'
    helper.write_text('import sys,json,os; print(json.dumps({"execution_status":"complete", "argv":sys.argv[1:], "python":sys.executable, "cache_disabled":os.environ["PYTHONDONTWRITEBYTECODE"]}))')
    report = module.run_quality_report(tmp_path, ['src', '.claude'], helper_path=helper)
    assert report['python'] == sys.executable
    assert report['argv'] == ['--project-root', str(tmp_path), '--scope', 'src', '--scope', '.claude', '--timeout', '45']
    assert report['cache_disabled'] == '1'


def test_malformed_limits_with_unexpected_exit_remains_incomplete(tmp_path):
    helper = tmp_path / 'analyze.sh'
    helper.write_text("""echo '{"execution_status":"complete","limitations":"bad"}'; exit 9""")
    report = load_shell_wrapper().run_quality_report(tmp_path, ['.'], helper_path=helper)
    assert report['execution_status'] == 'incomplete'
    assert report['adapter_execution']['returncode'] == 9
    assert 'invalid limitations' in report['limitations'][0]


@pytest.mark.parametrize('destination_kind', ['regular', 'symlink', 'fresh'])
def test_wrapper_preserves_existing_outputs_and_creates_only_fresh_files(tmp_path, destination_kind):
    source = tmp_path / 'project'
    source.mkdir()
    code = source / 'value.py'
    code.write_bytes(b'VALUE = 1\n')
    owner_bytes = b'user_owned: true\nexisting_configuration: preserve\n'
    target = tmp_path / 'user-config.yaml'
    target.write_bytes(owner_bytes)
    output = tmp_path / ('report.yaml' if destination_kind == 'regular' else 'report.any-extension')
    if destination_kind == 'regular':
        output.write_bytes(owner_bytes)
    elif destination_kind == 'symlink':
        output.symlink_to(target)
    # Persistence belongs to the wrapper alone (the analyzer never receives the output path),
    # so a controlled helper stands in; the actual analyzer runs in test_quality_report_processes.py.
    helper = tmp_path / 'analyze.sh'
    helper.write_text("""echo '{"execution_status":"complete","diagnostics":[],"selected_file_count":1}'""")
    report = load_shell_wrapper().run_quality_report(source, ['.'], output_path=output, helper_path=helper)
    assert code.read_bytes() == b'VALUE = 1\n'
    assert target.read_bytes() == owner_bytes
    assert report['selected_file_count'] == 1
    print(json.dumps({'scenario': destination_kind, 'expected_user_bytes': len(owner_bytes), 'actual_target_bytes': len(target.read_bytes()), 'actual_output_bytes': len(output.read_bytes()), 'preserved_existing_output': None if destination_kind == 'fresh' else output.read_bytes() == owner_bytes, 'symlink_retained': output.is_symlink(), 'execution_status': report['execution_status'], 'output': str(output)}))
    if destination_kind == 'fresh':
        assert json.loads(output.read_text()) == report
        assert not output.is_symlink()
    else:
        assert output.read_bytes() == owner_bytes
        assert output.is_symlink() == (destination_kind == 'symlink')
        if destination_kind == 'symlink':
            assert output.readlink() == target
        assert report['execution_status'] == 'incomplete'
        assert any('persist' in limitation.lower() and str(output) in limitation for limitation in report['limitations'])


def test_output_parent_failure_returns_explicit_incomplete_report(tmp_path):
    source = tmp_path / 'project'
    source.mkdir()
    (source / 'value.py').write_text('VALUE = 1\n')
    helper = tmp_path / 'analyze.sh'
    helper.write_text("""echo '{"execution_status":"complete","diagnostics":[]}'""")
    parent = tmp_path / 'owned-file'
    parent.write_bytes(b'owned parent bytes\n')
    output = parent / 'report.json'
    report = load_shell_wrapper().run_quality_report(source, ['.'], output_path=output, helper_path=helper)
    assert report['execution_status'] == 'incomplete'
    assert parent.read_bytes() == b'owned parent bytes\n'
    print(json.dumps({'scenario': 'blocked-parent', 'expected_user_bytes': len(b'owned parent bytes\n'), 'actual_user_bytes': len(parent.read_bytes()), 'execution_status': report['execution_status'], 'output': str(output)}))
    assert any('persist' in limitation.lower() and str(output) in limitation for limitation in report['limitations'])


def test_quality_report_detail_output_validation_and_forwarding(tmp_path):
    module = load_shell_wrapper()
    source = tmp_path / 'project'
    source.mkdir()
    (source / 'value.py').write_text('VALUE = 1\n')
    inside_detail = source / 'detail.json'
    with pytest.raises(ValueError, match='outside reviewed project root'):
        module.run_quality_report(source, ['.'], detail_output_path=inside_detail)

    helper = tmp_path / 'analyze.sh'
    helper.write_text("EXTRA=', \"format\": \"compact\"'\n" + ARGV_ECHO)
    outside_detail = tmp_path / 'evidence' / 'detail.json'
    report = module.run_quality_report(source, ['.'], detail_output_path=outside_detail, helper_path=helper)
    assert report['execution_status'] == 'complete'
    assert report['format'] == 'compact'
    assert '--detail-output' in report['argv']
    assert str(outside_detail) in report['argv']


def test_quality_report_query_flags_forwarded_to_helper(tmp_path):
    module = load_shell_wrapper()
    source = tmp_path / 'project'
    source.mkdir()
    (source / 'value.py').write_text('VALUE = 1\n')
    helper = tmp_path / 'analyze.sh'
    helper.write_text(ARGV_ECHO)
    report = module.run_quality_report(source, ['.'], helper_path=helper, rule='F401', function='test_fn', file='val.py', limit=10, offset=5)
    assert report['execution_status'] == 'complete'
    assert report['argv'] == [
        '--project-root', str(source.resolve()),
        '--scope', '.',
        '--timeout', '45',
        '--file', 'val.py',
        '--function', 'test_fn',
        '--rule', 'F401',
        '--limit', '10',
        '--offset', '5',
    ]


def test_quality_report_handles_query_status_response(tmp_path):
    module = load_shell_wrapper()
    source = tmp_path / 'project'
    source.mkdir()
    (source / 'value.py').write_text('VALUE = 1\n')
    helper = tmp_path / 'analyze.sh'
    helper.write_text("""echo '{"query_status": "complete", "total_matching": 2, "matches": [{"rule": "F401"}]}'""")
    report = module.run_quality_report(source, ['.'], helper_path=helper, rule='F401')
    assert report['query_status'] == 'complete'
    assert report['total_matching'] == 2
    assert len(report['matches']) == 1
