"""Actual wrapper, analyzer and process-tree boundaries of the static diagnostics adapter.

The wrapper contract with a controlled helper lives in test_quality_report.py.
"""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'quality_report.py'
FAKE_TOOL = Path(__file__).resolve().parent / 'fixtures' / 'fake_static_tool.sh'


def load_wrapper():
    spec = importlib.util.spec_from_file_location('quality_report', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_wrapper_deadline_reaps_actual_nested_helper_process(tmp_path):
    module = load_wrapper()
    # The deadline only starts once the nested child has published its pid (see ReadyProcess).
    module.HELPER_TIMEOUT_SECONDS = 0.05
    source = tmp_path / 'project'
    source.mkdir()
    (source / 'value.py').write_text('VALUE = 1\n')
    ready = tmp_path / 'child.pid'
    # The helper and its nested child are shells: the wrapper's deadline and the owning runtime's
    # tree cleanup are under test, and a shell starts far faster than an uncached Python.
    module.sys = SimpleNamespace(executable='/bin/sh')
    helper = tmp_path / 'analyze.sh'
    # Publish the pid atomically: a plain write_text exposes an empty file that a poller can read.
    staging = tmp_path / 'child.pid.tmp'
    # The nested child becomes `sleep`, keeping its published pid.
    child = f'echo $$ > {shlex.quote(str(staging))}; mv {shlex.quote(str(staging))} {shlex.quote(str(ready))}; exec sleep 300'
    # The child outlives the 30 s observation window below, so only the wrapper's cleanup can end it.
    helper.write_text(f'/bin/sh -c {shlex.quote(child)} &\nwait\n')

    class ReadyProcess(subprocess.Popen):
        waited_for_ready = False

        def communicate(self, *args, **kwargs):
            if not self.waited_for_ready:
                self.waited_for_ready = True
                # Generous bound for loaded hosts; the loop ends as soon as the child publishes its pid.
                deadline = time.monotonic() + 60
                while not ready.exists() and self.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.005)
            # The real communicate deadline begins after separately bounded startup.
            return super().communicate(*args, **kwargs)

    # Patch only this loaded wrapper; runtime ps subprocesses stay real and unchanged.
    module.subprocess = SimpleNamespace(Popen=ReadyProcess, PIPE=subprocess.PIPE,
                                        TimeoutExpired=subprocess.TimeoutExpired,
                                        SubprocessError=subprocess.SubprocessError)
    pid = None
    try:
        report = module.run_quality_report(source, ['.'], helper_path=helper)
        assert ready.exists(), ('nested helper startup failed', report)
        pid = int(ready.read_text())
        assert report['execution_status'] == 'incomplete'
        assert 'TimeoutExpired' in report['limitations'][-1]
        deadline = time.monotonic() + 30
        while True:
            observation = subprocess.run(['/bin/ps', '-p', str(pid), '-o', 'stat='],
                                         text=True, capture_output=True, timeout=30)
            assert observation.returncode in {0, 1}, observation.stderr
            status = observation.stdout.strip()
            if observation.returncode == 1:
                assert not status, observation
                assert not observation.stderr.strip(), observation.stderr
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
            else:
                assert status, 'PID observation returned no process status'
            if not status or status.startswith('Z') or time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        assert not status or status.startswith('Z')
        assert report['adapter_execution']['returncode'] == -signal.SIGKILL
        assert report['source_modified'] is False
        assert (source / 'value.py').read_text() == 'VALUE = 1\n'
        assert list(source.iterdir()) == [source / 'value.py']
    finally:
        if ready.exists():
            pid = int(ready.read_text())
        if pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_default_detail_survives_actual_wrapper_caller_tmpdir_teardown(tmp_path):
    source = tmp_path / 'project'
    source.mkdir()
    original = 'def retained_function():\n    return 1\n'
    code = source / 'value.py'
    code.write_text(original)
    # Exercise the actual wrapper/analyzer and caller teardown independently
    # of optional installed static tools; their records are controlled inputs.
    tools = tmp_path / 'tools'
    tools.mkdir()
    for name in ('ruff', 'radon', 'pyright'):
        (tools / name).symlink_to(FAKE_TOOL)
    with tempfile.TemporaryDirectory(dir=tmp_path, prefix='caller-owned-') as caller_tmp:
        env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ.get('PATH', ''),
                   TMPDIR=caller_tmp, XDG_CACHE_HOME=caller_tmp,
                   PYTHONDONTWRITEBYTECODE='1')
        result = subprocess.run([sys.executable, str(SCRIPT), '--project-root', str(source), '--scope', '.'],
                                env=env, capture_output=True, text=True, check=True)
        report = json.loads(result.stdout)
        assert report['execution_status'] == 'complete'
        assert report['format'] == 'compact'
        assert report['selected_file_count'] == 1
        detail_path = Path(report['detail_location'])
        assert detail_path.is_file()
        assert not detail_path.resolve().is_relative_to(Path(caller_tmp).resolve())
        assert not detail_path.resolve().is_relative_to(source.resolve())
        retained = json.loads(detail_path.read_text())
        expected = next(item for item in retained['metrics']['radon_cc']['functions']
                        if item['name'] == 'retained_function')
    assert not Path(caller_tmp).exists()
    assert detail_path.is_file()
    compact_path = tmp_path / 'compact.json'
    compact_path.write_text(json.dumps(report))
    queried = subprocess.run([sys.executable, str(load_wrapper().HELPER), '--report', str(compact_path),
                              '--function', 'retained_function', '--limit', '1'],
                             capture_output=True, text=True, check=True)
    query = json.loads(queried.stdout)
    assert (query['total_matching'], query['returned'], query['remaining']) == (1, 1, 0)
    assert query['matches'][0]['complexity'] == expected['complexity']
    assert query['matches'][0]['lineno'] == expected['lineno']
    assert code.read_text() == original
    assert list(source.iterdir()) == [code]
