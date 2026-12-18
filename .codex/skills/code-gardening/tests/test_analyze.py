"""Focused execution tests; real-tool tests require the optional tool environment."""
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / 'scripts' / 'analyze.py'
FIXTURE = SKILL / 'fixtures' / 'portable'
sys.path.insert(0, str(SKILL / 'scripts'))

from python_tools import validate_pyright_overlay


TERMINATION_PROBE = '''
import os
import runpy
import signal
import subprocess
import sys

script, event_fd, phase = sys.argv[1:4]
sys.argv = [script, *sys.argv[4:]]
sys.path.insert(0, os.path.dirname(script))
spawn, run = subprocess.Popen, subprocess.run
observation_interrupted = False

def terminate_when_released():
    if sys.stdin.buffer.read(1) == b'!':
        os.kill(os.getpid(), signal.SIGTERM)

def spawn_tool(command, *args, **kwargs):
    if command[0] != 'ruff' or '--version' in command:
        return spawn(command, *args, **kwargs)
    process = spawn(command, *args, pass_fds=(int(event_fd),), **kwargs)
    os.close(int(event_fd))
    if phase == 'spawn':
        terminate_when_released()
    else:
        communicate = process.communicate
        def terminate_during_run(*args, **kwargs):
            process.communicate = communicate
            terminate_when_released()
            return communicate(*args, **kwargs)
        process.communicate = terminate_during_run
    return process

def observe_processes(command, **kwargs):
    global observation_interrupted
    if phase == 'observe' and command[0].endswith('/ps') and not observation_interrupted:
        observation_interrupted = True
        raise subprocess.TimeoutExpired(command, timeout=None)
    return run(command, **kwargs)

subprocess.Popen = spawn_tool
subprocess.run = observe_processes
runpy.run_path(script, run_name='__main__')
'''


class AnalyzerTests(unittest.TestCase):
    def test_generated_pyright_overlay_requires_exact_relative_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file = root / 'input.py'
            validate_pyright_overlay({'include': ['input.py']}, root, [file])
            for config in ({'include': []}, {'include': [str(file)]}, {'include': ['different.py']}):
                with self.assertRaises(ValueError):
                    validate_pyright_overlay(config, root, [file])

    def run_report(self, root, *args, env=None):
        result = subprocess.run([sys.executable, str(SCRIPT), '--project-root', str(root),
                                 '--scope', '.', *args], capture_output=True, text=True, env=env, check=False)
        return result, json.loads(result.stdout)

    def test_nested_invalid_detail_containers_are_explicit(self):
        from analyze import query_detail
        cases = [({'metrics': None}, {'function': 'f'}),
                 ({'metrics': {'radon_cc': []}}, {'function': 'f'}),
                 ({'tools': []}, {'rule': 'F401'}),
                 ({'tools': {'radon': []}}, {'function': 'f'}),
                 ({'tools': {'radon': {'results': []}}}, {'function': 'f'}),
                 ({'tools': {'ruff_project': []}}, {'rule': 'F401'}),
                 ({'tools': {'pyright': {'results': []}}}, {'rule': 'F401'})]
        for report, filters in cases:
            with self.subTest(report=report):
                result = query_detail(report, **filters)
                self.assertEqual(result['query_status'], 'malformed')
                self.assertEqual((result['total_matching'], result['returned'], result['remaining']), (0, 0, 0))
                self.assertEqual(result['matches'], [])
                self.assertTrue(result['reason'])

    def test_parsed_pyright_records_once_preserve_metadata_and_exact_query(self):
        from analyze import query_detail
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'input.py').write_text('x = 1\n')
            env = self.complete_fake_environment(root)
            pyright = root / 'bin' / 'pyright'
            body = pyright.read_text().replace('"generalDiagnostics": []', '"version": "actual-version", "time": "actual-time", "generalDiagnostics": [{"file": "input.py", "rule": "reportExample", "severity": "error", "message": "real metadata", "range": {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 1}}}]')
            pyright.write_text(body)
            result, compact = self.run_report(root, env=env)
            self.assertEqual(result.returncode, 0)
            detail = json.loads(Path(compact['detail_location']).read_text())
            tool = detail['tools']['pyright']
            self.assertEqual(tool['raw_stdout'], '')
            self.assertNotIn('generalDiagnostics', tool['results'])
            self.assertEqual(tool['results']['version'], 'actual-version')
            self.assertEqual(tool['results']['time'], 'actual-time')
            self.assertEqual(tool['results']['summary']['filesAnalyzed'], 1)
            raw = [d['raw'] for d in detail['diagnostics'] if d['tool'] == 'pyright']
            self.assertEqual(len(raw), 1)
            queried = query_detail(detail, rule='reportExample', limit=1)
            self.assertEqual((queried['total_matching'], queried['returned'], queried['remaining']), (1, 1, 0))
            self.assertEqual(queried['matches'][0]['raw'], raw[0])

    def test_malformed_ruff_stdout_retained_once_per_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'input.py').write_text('x = 1\n')
            env = self.fake_environment(root, 'import sys; print("fake version" if "--version" in sys.argv else "MALFORMED_RUFF_PAYLOAD")\n')
            result, compact = self.run_report(root, env=env)
            self.assertEqual(result.returncode, 2)
            detail = json.loads(Path(compact['detail_location']).read_text())
            for name in ('ruff_project', 'ruff_structure'):
                tool = detail['tools'][name]
                self.assertEqual(tool['status'], 'malformed')
                self.assertEqual(tool['raw_stdout'], 'MALFORMED_RUFF_PAYLOAD\n')
                self.assertNotIn('results', tool)

    def test_default_detail_survives_owned_temporary_directory_teardown(self):
        from unittest.mock import patch
        from analyze import default_detail_path
        with tempfile.TemporaryDirectory() as directory:
            owned = Path(directory)
            root = owned / 'project'
            root.mkdir()
            with patch('tempfile.gettempdir', return_value=str(owned)):
                detail = default_detail_path(root, owned / 'compact.json')
            self.assertFalse(detail.resolve().is_relative_to(owned.resolve()))
            self.assertFalse(detail.resolve().is_relative_to(root.resolve()))

    def test_default_detail_uses_writable_os_temp_outside_caller_cleanup(self):
        from analyze import default_detail_path
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory)
            source = caller / 'project'
            source.mkdir()
            detail = default_detail_path(source, caller / 'compact.json')
            self.assertTrue(detail.resolve().is_relative_to(Path('/tmp').resolve()))
            self.assertFalse(detail.resolve().is_relative_to(caller.resolve()))
            detail.parent.mkdir(parents=True, exist_ok=True)
            with detail.open('x') as destination:
                destination.write('retained details')
        self.assertFalse(caller.exists())
        self.assertEqual(detail.read_text(), 'retained details')

    def test_hidden_inventory_and_missing_tools_are_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.codex').mkdir()
            (root / '.codex' / 'hidden.py').write_text('x = 1\n')
            env = dict(os.environ, PATH=directory)
            result, report = self.run_report(root, env=env)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(report['selected_files'], ['.codex/hidden.py'])
            self.assertEqual(report['execution_status'], 'incomplete')
            self.assertTrue(all(t['status'] == 'missing' for t in report['tools'].values()))

    def test_zero_input_is_not_clean(self):
        with tempfile.TemporaryDirectory() as directory:
            result, report = self.run_report(directory)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(report['execution_status'], 'incomplete')
            self.assertTrue(report['inventory_errors'])

    def fake_environment(self, root, body):
        bin_path = root / 'bin'
        bin_path.mkdir()
        tool = bin_path / 'ruff'
        tool.write_text('#!' + sys.executable + '\n' + body)
        tool.chmod(0o755)
        return dict(os.environ, PATH=str(bin_path))

    def complete_fake_environment(self, root):
        body = '''import json, os, sys
from pathlib import Path
name = Path(sys.argv[0]).name
if "--version" in sys.argv:
    collision = os.environ.get("GARDEN_TEST_OUTPUT_COLLISION")
    if collision and not Path(collision).exists():
        Path(collision).write_bytes(b"concurrent user bytes")
    print(name + " 1.0")
elif name == "ruff" and "--show-files" in sys.argv:
    print("\\n".join(arg for arg in sys.argv[1:] if arg.endswith(".py")))
elif name == "ruff" and "--show-settings" in sys.argv:
    print("fixture project settings")
elif name == "ruff":
    print("[]")
elif name == "radon":
    print("{}")
else:
    config = json.loads(Path(sys.argv[sys.argv.index("--project") + 1]).read_text())
    print(json.dumps({"summary": {"filesAnalyzed": len(config["include"])}, "generalDiagnostics": []}))
'''
        env = self.fake_environment(root, body)
        for name in ('radon', 'pyright'):
            tool = root / 'bin' / name
            tool.write_text('#!' + sys.executable + '\n' + body)
            tool.chmod(0o755)
        return env

    def test_existing_output_preserved_on_complete_and_incomplete_routes(self):
        for route in ('complete', 'incomplete'):
            for kind in ('yaml', 'json', 'symlink'):
                with self.subTest(route=route, kind=kind), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    source = root / 'input.py'
                    source.write_bytes(b'x = 1\n')
                    target = root / ('review-state.yml' if kind == 'yaml' else 'settings.json')
                    original = b'configuration: preserved\n' if kind == 'yaml' else b'{"owned": "user"}\n'
                    target.write_bytes(original)
                    output = root / 'report-link.json' if kind == 'symlink' else target
                    if kind == 'symlink':
                        output.symlink_to(target.name)
                        link_before = os.readlink(output)
                    env = self.complete_fake_environment(root)
                    if route == 'complete':
                        completed, completed_report = self.run_report(root, env=env)
                        self.assertEqual(completed.returncode, 0)
                        self.assertEqual(completed_report['execution_status'], 'complete')
                    extra = ['--scope', 'missing'] if route == 'incomplete' else []
                    result = subprocess.run([sys.executable, str(SCRIPT), '--project-root', str(root),
                                             '--scope', '.', '--output', str(output), *extra],
                                            capture_output=True, text=True, env=env, check=False)
                    self.assertEqual(target.read_bytes(), original)
                    self.assertEqual(source.read_bytes(), b'x = 1\n')
                    if kind == 'symlink':
                        self.assertTrue(output.is_symlink())
                        self.assertEqual(os.readlink(output), link_before)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(json.loads(result.stdout)['execution_status'], 'incomplete')
                    self.assertTrue(json.loads(result.stdout)['output_error'])
                    self.assertNotIn('Traceback', result.stderr)

    def test_exclusive_output_creation_preserves_concurrent_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'input.py').write_text('x = 1\n')
            output = root / 'report.json'
            env = self.complete_fake_environment(root)
            env['GARDEN_TEST_OUTPUT_COLLISION'] = str(output)
            result = subprocess.run([sys.executable, str(SCRIPT), '--project-root', str(root), '--scope', '.',
                                     '--output', str(output)], capture_output=True, text=True, env=env, check=False)
            self.assertEqual(output.read_bytes(), b'concurrent user bytes')
            self.assertEqual(result.returncode, 2)
            report = json.loads(result.stdout)
            self.assertEqual(report['execution_status'], 'incomplete')
            self.assertTrue(report['output_error'])
            self.assertTrue(all(tool['status'] == 'complete' for tool in report['tools'].values()))
            self.assertNotIn('Traceback', result.stderr)

    def test_fresh_report_output_created_without_changing_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'input.py'
            source.write_bytes(b'x = 1\n')
            output = root / 'reports' / 'fresh.json'
            env = self.complete_fake_environment(root)
            result = subprocess.run([sys.executable, str(SCRIPT), '--project-root', str(root), '--scope', '.',
                                     '--output', str(output)], capture_output=True, text=True, env=env, check=False)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, '')
            self.assertEqual(json.loads(output.read_text())['execution_status'], 'complete')
            self.assertEqual(source.read_bytes(), b'x = 1\n')

    def test_malformed_tool_output_is_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'input.py').write_text('x = 1\n')
            env = self.fake_environment(root, 'print("not json")\n')
            result, report = self.run_report(root, env=env)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(report['tools']['ruff_project']['status'], 'malformed')
            self.assertTrue(any(item['classification'] == 'indeterminate'
                                for item in report['diagnostics']))

    def test_tool_execution_failure_is_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'input.py').write_text('x = 1\n')
            env = self.fake_environment(root, 'import sys; print("failure", file=sys.stderr); sys.exit(3)\n')
            result, report = self.run_report(root, env=env)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(report['tools']['ruff_project']['status'], 'failed')
            self.assertIn('failure', report['tools']['ruff_project']['raw_stderr'])

    def test_output_cannot_overwrite_source_or_config(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'input.py'
            source.write_text('x = 1\n')
            for protected in (source, root / 'pyrightconfig.json', root / 'pyproject.toml',
                              root / 'configuration.yaml', root / 'configuration.yml'):
                result, report = self.run_report(root, '--output', str(protected))
                self.assertEqual(result.returncode, 2)
                self.assertIn('overwrite', report['inventory_errors'][0])
            self.assertEqual(source.read_text(), 'x = 1\n')

    def test_parent_termination_cleans_active_tool_descendant(self):
        self.assert_tool_descendant_cleaned('observe')

    def test_parent_termination_during_tool_spawn_cleans_active_descendant(self):
        self.assert_tool_descendant_cleaned('spawn')

    def test_ps_observation_budget_is_shared_across_retries_and_rounds(self):
        from unittest.mock import Mock, patch

        import runtime

        process = SimpleNamespace(pid=1, communicate=Mock(return_value=('', '')))
        snapshot = SimpleNamespace(stdout=f'2 {process.pid}\n')
        kill = Mock()
        budget_exhausted = False

        def observe(command, **kwargs):
            nonlocal budget_exhausted
            if run.call_count == 1:
                raise subprocess.TimeoutExpired(command, timeout=None)
            # Discovering a descendant requires another round, with the budget already exhausted.
            budget_exhausted = True
            return snapshot

        run = Mock(side_effect=observe)
        clock = SimpleNamespace(monotonic=lambda: runtime.PS_OBSERVATION_BUDGET_SECONDS if budget_exhausted else 0)
        observer = SimpleNamespace(run=run, TimeoutExpired=subprocess.TimeoutExpired,
                                   SubprocessError=subprocess.SubprocessError)
        with (patch.object(runtime, 'time', clock),
              patch.object(runtime, 'subprocess', observer),
              patch.object(runtime, 'os', SimpleNamespace(kill=kill))):
            _, _, errors = runtime.terminate_tree(process)

        self.assertEqual(run.call_count, 2, 'Observation continued after budget exhaustion')
        self.assertTrue(any('cleanup observation failed' in error for error in errors), errors)
        kill.assert_any_call(2, signal.SIGKILL)

    def assert_tool_descendant_cleaned(self, phase):
        with tempfile.TemporaryDirectory() as directory:
            control, events = socket.socketpair()
            with control, events:
                self.run_termination_probe(Path(directory), control, events, phase)

    def run_termination_probe(self, root, control, events, phase):
        from analyze import arguments

        (root / 'input.py').write_text('x = 1\n')
        event_fd = events.fileno()
        child = ('import socket\n'
                 f'with socket.socket(fileno={event_fd}) as connection:\n'
                 '    connection.sendall(b"R")\n'
                 '    if connection.recv(1) == b"?":\n'
                 '        connection.sendall(b"E")\n')
        body = ('import os, subprocess, sys\n'
                'if "--version" in sys.argv: print("fake 1"); sys.exit(0)\n'
                f'child = subprocess.Popen([sys.executable, "-c", {child!r}], pass_fds=({event_fd},))\n'
                f'os.close({event_fd})\n'
                'sys.exit(child.wait())\n')
        env = self.fake_environment(root, body)
        analyzer_args = ['--project-root', str(root), '--scope', '.']
        command = [sys.executable, '-c', TERMINATION_PROBE, str(SCRIPT), str(event_fd), phase, *analyzer_args]
        # The backstop only releases a broken probe. Readiness and EOF are the test events.
        emergency_timeout = arguments(analyzer_args).timeout
        control.settimeout(emergency_timeout)
        with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, pass_fds=(event_fd,), start_new_session=True) as process:
            events.close()
            try:
                self.assertEqual(control.recv(1), b'R', 'Tool descendant never reported readiness')
                _, stderr = process.communicate(b'!', timeout=emergency_timeout)
                with suppress(BrokenPipeError):
                    control.sendall(b'?')
                self.assertEqual(control.recv(1), b'', f'Tool descendant survived: {stderr!r}')
                self.assertEqual(process.returncode, 128 + signal.SIGTERM, stderr)
                self.assertEqual(stderr, b'')
            except BaseException:
                # Descendants may still own pipes or sockets after the analyzer has exited.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                raise

    @unittest.skipUnless(os.environ.get('GARDEN_REAL_TOOLS'), 'opt-in actual tool execution')
    def test_explicit_pyright_exclusion_preserved_and_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'keep.py').write_text('x: int = 1\n')
            (root / 'skip.py').write_text('x: int = "bad"\n')
            (root / 'pyrightconfig.json').write_text('{"exclude": ["skip.py"]}')
            result, report = self.run_report(root)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(report['tools']['pyright']['coverage']['observed_files_analyzed'], 1)
            self.assertNotIn('exclude', report['tools']['pyright']['settings']['effective_overlay'])
            self.assertEqual(report['tools']['pyright']['status'], 'incomplete')
            (root / 'pyrightconfig.json').write_text('{// accepted JSONC\n"typeCheckingMode": "strict"}')
            result, report = self.run_report(root)
            self.assertEqual(result.returncode, 2)
            self.assertTrue(report['tools']['pyright']['settings']['configuration_root_uncertainty'])

    @unittest.skipUnless(os.environ.get('GARDEN_REAL_TOOLS'), 'opt-in actual tool execution')
    def test_actual_class_denominator_and_project_import_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'prices.py').write_text('def price() -> int:\n    return 2\n')
            (root / 'consumer.py').write_text('from prices import price\nclass Shop:\n'
                                             '    def buy(self) -> int:\n'
                                             '        def get_price() -> int:\n            return price()\n'
                                             '        return get_price()\n')
            result, report = self.run_report(root)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(report['metrics']['radon_cc']['function_count'], 3)
            self.assertFalse(any(item.get('rule') == 'reportMissingImports'
                                 for item in report['diagnostics']))
            nested = root / 'other'
            nested.mkdir()
            (nested / 'more.py').write_text('def more() -> int:\n    return 3\n')
            result, report = self.run_report(root, '--scope', str(nested), '--scope', str(root / 'prices.py'))
            self.assertEqual(result.returncode, 0)
            self.assertEqual(report['selected_file_count'], 3)
            overlay = report['tools']['pyright']['settings']['effective_overlay']
            self.assertTrue(all(not Path(item).is_absolute() for item in overlay['include']))
            self.assertGreaterEqual(report['tools']['pyright']['coverage']['observed_files_analyzed'], 3)

    @unittest.skipUnless(os.environ.get('GARDEN_REAL_TOOLS'), 'opt-in actual tool execution')
    def test_actual_portable_tools_and_project_config(self):
        result, report = self.run_report(FIXTURE, '--deep', 'pyan3', '--deep', 'grimp',
                                         '--package', 'samplepkg', '--timeout', '45')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn('.codex/hidden.py', report['selected_files'])
        self.assertEqual(report['execution_status'], 'complete')
        self.assertEqual(report['tools']['ruff_project']['results'], [])
        detail = json.loads(Path(report['detail_location']).read_text())
        self.assertTrue(any(item.get('tool') == 'pyright' and 'raw' in item for item in detail['diagnostics']))
        self.assertGreaterEqual(report['tools']['pyright']['coverage']['observed_files_analyzed'], 3)
        self.assertEqual(report['tools']['grimp']['results']['dependency_paths'][0]['shortest_chain'],
                         ['samplepkg', 'samplepkg.worker'])
        self.assertTrue(report['tools']['pyan3']['raw_stdout'])
        self.assertIn('samplepkg.worker', report['tools']['grimp']['results']['modules'])
        self.assertEqual(report['metrics']['radon_cc']['function_count'], 3)
        self.assertEqual(sum(report['metrics']['radon_cc']['bands'].values()), 3)
        self.assertTrue(all(d['classification'] == 'complexity_structure_warning'
                            for d in report['diagnostics']))


if __name__ == '__main__':
    unittest.main()
