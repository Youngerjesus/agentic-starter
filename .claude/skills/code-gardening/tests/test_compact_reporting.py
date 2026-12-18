"""Comprehensive tests for compact reporting and selective detail access."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
ANALYZE_SCRIPT = SKILL_DIR / 'scripts' / 'analyze.py'
sys.path.insert(0, str(SKILL_DIR / 'scripts'))

from analyze import build_compact_report, query_detail, arguments, analyze, default_detail_path

# Optional offline evidence bundle for the full historical-size scenario.
FIXTURE_DIR = Path(os.environ.get('CODE_GARDENING_COMPACT_INPUTS', SKILL_DIR / 'tests' / 'fixtures'))
INPUTS_DIR = FIXTURE_DIR if (FIXTURE_DIR / 'current-expanded-analysis-repair.json').is_file() else None


class CompactReportingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if INPUTS_DIR is None:
            raise unittest.SkipTest('Historical 192-file fixture inputs not found')
        cls.raw_fixture_path = INPUTS_DIR / 'current-expanded-analysis-repair.json'
        cls.summary_fixture_path = INPUTS_DIR / 'current-expanded-analysis-repair-summary.json'
        with open(cls.raw_fixture_path, encoding='utf-8') as f:
            cls.raw_report = json.load(f)
        with open(cls.summary_fixture_path, encoding='utf-8') as f:
            cls.target_summary = json.load(f)

    def test_fixture_compact_report_size_and_reconciliation(self):
        """Verify compact payload is <= 20,000 UTF-8 bytes and reconciles with summary."""
        raw_bytes = len(self.raw_fixture_path.read_bytes())
        compact = build_compact_report(self.raw_report)
        compact_json = json.dumps(compact, indent=2) + '\n'
        compact_bytes = len(compact_json.encode('utf-8'))

        # Hard Gate: <= 20,000 UTF-8 bytes
        self.assertLessEqual(compact_bytes, 20000,
                             f'Compact report size {compact_bytes} exceeds 20,000 byte threshold')
        # Measure reduction percentage (> 99.8% reduction)
        reduction = (1 - (compact_bytes / raw_bytes)) * 100
        self.assertGreater(reduction, 99.5)

        # Reconcile exact values with current-expanded-analysis-repair-summary.json
        self.assertEqual(compact['execution_status'], self.target_summary['execution_status'])
        self.assertEqual(compact['selected_file_count'], self.target_summary['selected_file_count'])
        self.assertEqual(compact['tools_status'], self.target_summary['tools'])
        self.assertEqual(compact['diagnostic_count'], self.target_summary['diagnostic_count'])
        self.assertEqual(compact['ruff_project_diagnostic_count'], self.target_summary['ruff_project_diagnostic_count'])
        self.assertEqual(compact['ruff_structure_diagnostic_count'], self.target_summary['ruff_structure_diagnostic_count'])
        self.assertEqual(compact['output_policy'], self.target_summary['output_policy'])
        self.assertEqual(compact['limitations'], self.target_summary['limitations'])

        # Radon reconciliation
        radon = compact['radon']
        self.assertEqual(radon['function_count'], self.target_summary['radon']['function_count'])
        self.assertEqual(radon['denominator'], self.target_summary['radon']['denominator'])
        self.assertEqual(radon['bands'], self.target_summary['radon']['bands'])
        self.assertEqual(radon['max'], self.target_summary['radon']['max'])
        self.assertEqual(radon['by_role'], self.target_summary['radon']['by_role'])

        # Pyright reconciliation
        pyright = compact['pyright']
        self.assertEqual(pyright['filesAnalyzed'], self.target_summary['pyright']['filesAnalyzed'])
        self.assertEqual(pyright['errorCount'], self.target_summary['pyright']['errorCount'])
        self.assertEqual(pyright['warningCount'], self.target_summary['pyright']['warningCount'])
        self.assertEqual(pyright['informationCount'], self.target_summary['pyright']['informationCount'])

        # Verify disclosure of capped lists and omitted counts
        self.assertEqual(compact['selected_files_meta']['total_count'], 192)
        self.assertEqual(compact['selected_files_meta']['sample_count'], 15)
        self.assertEqual(compact['selected_files_meta']['omitted_count'], 177)

        self.assertEqual(radon['high_complexity_count'], 501)
        self.assertEqual(len(radon['top_complex_functions']), 15)
        self.assertEqual(radon['omitted_complex_function_count'], 486)

        self.assertEqual(compact['diagnostics_meta']['total_diagnostics'], 4067)
        self.assertEqual(compact['diagnostics_meta']['sample_count'], 10)
        self.assertEqual(compact['diagnostics_meta']['omitted_count'], 4057)

    def test_selective_query_function_omitted_from_top_list(self):
        """Querying an omitted function with CC <= 10 succeeds with exact source details."""
        res = query_detail(self.raw_report, function='make_agent_assignment')
        self.assertEqual(res['query_status'], 'complete')
        self.assertEqual(res['total_matching'], 1)
        self.assertEqual(res['returned'], 1)
        self.assertEqual(res['remaining'], 0)
        match = res['matches'][0]
        self.assertEqual(match['name'], 'make_agent_assignment')
        self.assertEqual(match['complexity'], 5)
        self.assertEqual(match['lineno'], 75)
        self.assertEqual(match['rank'], 'A')

    def test_selective_query_rule_with_pagination(self):
        """Querying a rule returns exact total and respects limit and offset."""
        page1 = query_detail(self.raw_report, rule='F401', limit=10, offset=0)
        self.assertEqual(page1['query_status'], 'complete')
        self.assertEqual(page1['total_matching'], 410)
        self.assertEqual(page1['returned'], 10)
        self.assertEqual(page1['remaining'], 400)
        self.assertTrue(all(item['rule'] == 'F401' for item in page1['matches']))

        page2 = query_detail(self.raw_report, rule='F401', limit=10, offset=10)
        self.assertEqual(page2['returned'], 10)
        self.assertEqual(page2['remaining'], 390)
        self.assertNotEqual(page1['matches'][0]['location'], page2['matches'][0]['location'])

    def test_selective_query_file_and_not_found(self):
        """Querying by file filters correctly; querying nonexistent rule returns explicit not_found."""
        res_file = query_detail(self.raw_report, file='test_topology.py', limit=5)
        self.assertEqual(res_file['query_status'], 'complete')
        self.assertGreater(res_file['total_matching'], 0)
        self.assertTrue(all('test_topology.py' in item['location'] for item in res_file['matches']))

        res_nf = query_detail(self.raw_report, rule='NONEXISTENT_RULE_XYZ')
        self.assertEqual(res_nf['query_status'], 'not_found')
        self.assertEqual(res_nf['total_matching'], 0)
        self.assertEqual(res_nf['returned'], 0)
        self.assertEqual(res_nf['remaining'], 0)
        self.assertEqual(res_nf['matches'], [])

    def test_selective_query_error_handling(self):
        """Querying with no criteria or malformed report yields explicit error."""
        res_empty = query_detail(self.raw_report)
        self.assertEqual(res_empty['query_status'], 'error')
        self.assertIn('At least one filter criterion', res_empty['error'])

        res_malformed = query_detail("not a dict", rule='F401')
        self.assertEqual(res_malformed['query_status'], 'malformed')

    def test_cli_report_mode_compact_and_query(self):
        """CLI --report flag produces compact output and answers queries."""
        # 1. Compact output via CLI
        proc = subprocess.run(
            [sys.executable, str(ANALYZE_SCRIPT), '--report', str(self.raw_fixture_path)],
            capture_output=True, text=True, check=False
        )
        self.assertEqual(proc.returncode, 0)
        compact = json.loads(proc.stdout)
        self.assertEqual(compact['format'], 'compact')
        self.assertLessEqual(len(proc.stdout.encode('utf-8')), 20000)

        # 2. Function query via CLI
        proc_fn = subprocess.run(
            [sys.executable, str(ANALYZE_SCRIPT), '--report', str(self.raw_fixture_path),
             '--function', 'make_agent_assignment'],
            capture_output=True, text=True, check=False
        )
        self.assertEqual(proc_fn.returncode, 0)
        res_fn = json.loads(proc_fn.stdout)
        self.assertEqual(res_fn['total_matching'], 1)
        self.assertEqual(res_fn['matches'][0]['name'], 'make_agent_assignment')

    def test_fresh_analysis_with_detail_output_and_indirect_query(self):
        """Fresh analysis writes compact output and detail output; querying compact resolves detail."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            shim = (
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "name = Path(sys.argv[0]).name\n"
                "if '--version' in sys.argv:\n"
                "    print(name + ' 1.0')\n"
                "elif name == 'ruff' and '--show-files' in sys.argv:\n"
                "    print('\\n'.join(arg for arg in sys.argv[1:] if arg.endswith('.py')))\n"
                "elif name == 'ruff' and '--show-settings' in sys.argv:\n"
                "    print('fixture settings')\n"
                "elif name == 'ruff':\n"
                "    print('[]')\n"
                "elif name == 'radon':\n"
                "    target = sys.argv[-1]\n"
                "    print(json.dumps({target: [{'type': 'function', 'name': 'helper', 'complexity': 1, 'rank': 'A', 'lineno': 3, 'col_offset': 0}]}))\n"
                "else:\n"
                "    print(json.dumps({'summary': {'filesAnalyzed': 1}, 'generalDiagnostics': []}))\n"
            )
            for tool_name in ('ruff', 'radon', 'pyright'):
                tool_path = bin_dir / tool_name
                tool_path.write_text(shim)
                tool_path.chmod(0o755)

            src = root / 'sample.py'
            src.write_text('def helper():\n    return 42\n')

            compact_out = root / 'compact.json'
            detail_out = root / 'detail.json'

            old_path = os.environ.get('PATH', '')
            try:
                os.environ['PATH'] = f"{bin_dir}:{old_path}"
                args = arguments([
                    '--project-root', str(root),
                    '--scope', 'sample.py',
                    '--output', str(compact_out),
                    '--detail-output', str(detail_out),
                    '--timeout', '45',
                ])
                report = analyze(args)
                self.assertEqual(report['format'], 'compact')
                self.assertEqual(report['detail_location'], str(detail_out.resolve()))
                compact_out.write_text(json.dumps(report, indent=2))

                # Detail file exists and has full data
                self.assertTrue(detail_out.is_file())
                detail_data = json.loads(detail_out.read_text())
                self.assertEqual(detail_data['mode'], 'diagnose')
                self.assertEqual(detail_data['execution_status'], 'complete')

                # Querying compact report loads detail_location to find helper function
                query_args = arguments([
                    '--report', str(compact_out),
                    '--function', 'helper',
                ])
                q_res = analyze(query_args)
                self.assertEqual(q_res['query_status'], 'complete')
                self.assertEqual(q_res['total_matching'], 1)
                self.assertEqual(q_res['matches'][0]['name'], 'helper')
            finally:
                os.environ['PATH'] = old_path

    def test_already_compact_report_preserves_radon_complexity_and_summary(self):
        """Passing an already compact report to build_compact_report preserves radon high complexity metrics."""
        compact = build_compact_report(self.raw_report)
        re_compact = build_compact_report(compact)
        self.assertEqual(re_compact['format'], 'compact')
        self.assertEqual(re_compact['radon']['high_complexity_count'], 501)
        self.assertEqual(len(re_compact['radon']['top_complex_functions']), 15)
        self.assertEqual(re_compact['radon']['omitted_complex_function_count'], 486)

    def test_indeterminate_items_not_duplicated_and_meta_reconciled(self):
        """Indeterminate items are not duplicated in compact diagnostics and sample_count matches actual items."""
        mock_report = {
            'schema_version': 1,
            'execution_status': 'incomplete',
            'tools': {'ruff_project': {'status': 'incomplete', 'error': 'Ruff failed'}},
            'diagnostics': [
                {'tool': 'ruff_project', 'classification': 'indeterminate', 'observation': 'Ruff failed', 'rule': None, 'location': None},
                {'tool': 'pyright', 'classification': 'complexity_structure_warning', 'observation': 'error 1', 'rule': 'reportMissingImports', 'location': 'a.py'},
            ],
            'metrics': {'radon_cc': {'function_count': 0, 'bands': {}, 'max': None, 'by_role': {}}}
        }
        compact = build_compact_report(mock_report)
        self.assertEqual(len(compact['diagnostics']), 2)
        self.assertEqual(compact['diagnostics_meta']['sample_count'], 2)
        self.assertEqual(compact['diagnostics_meta']['total_diagnostics'], 2)
        self.assertEqual(compact['diagnostics_meta']['omitted_count'], 0)
        # Ensure no duplication
        tool_counts = [d['tool'] for d in compact['diagnostics']]
        self.assertEqual(tool_counts, ['ruff_project', 'pyright'])

    def test_query_compact_without_detail_location_returns_explicit_unavailable(self):
        """Querying a compact report without detail_location returns explicit unavailable status without fallback."""
        compact = {
            'format': 'compact',
            'detail_location': None,
            'diagnostics': [{'rule': 'F401', 'location': 'a.py'}]
        }
        res = query_detail(compact, rule='F401')
        self.assertEqual(res['query_status'], 'unavailable')
        self.assertIn('Cannot query detail', res['error'])
        self.assertEqual(res['total_matching'], 0)
        self.assertEqual(res['matches'], [])

    def test_query_compact_with_missing_detail_file_returns_explicit_unavailable(self):
        """Querying a compact report pointing to missing detail file returns explicit unavailable status."""
        compact = {
            'format': 'compact',
            'detail_location': '/nonexistent/detail/file.json',
            'diagnostics': [{'rule': 'F401', 'location': 'a.py'}]
        }
        res = query_detail(compact, function='helper')
        self.assertEqual(res['query_status'], 'unavailable')
        self.assertIn('detail report is unavailable', res['error'])

    def test_query_function_with_rule_filter(self):
        """Querying a function respects both function name and rule filter."""
        res_fn = query_detail(self.raw_report, function='make_agent_assignment', rule='function_cc')
        self.assertEqual(res_fn['query_status'], 'complete')
        self.assertEqual(res_fn['total_matching'], 1)

        res_mismatch = query_detail(self.raw_report, function='make_agent_assignment', rule='F401')
        self.assertEqual(res_mismatch['query_status'], 'not_found')
        self.assertEqual(res_mismatch['total_matching'], 0)

    def test_tool_coverage_summary_in_compact_report(self):
        """Compact report tools entry includes actual coverage summary without full raw file lists."""
        compact = build_compact_report(self.raw_report)
        ruff_cov = compact['tools']['ruff_project'].get('coverage')
        self.assertIsNotNone(ruff_cov)
        self.assertEqual(ruff_cov['requested_files'], 192)
        self.assertEqual(ruff_cov['observed_file_count'], 192)
        self.assertEqual(ruff_cov['excluded_files'], [])

        pyright_cov = compact['tools']['pyright'].get('coverage')
        self.assertIsNotNone(pyright_cov)
        self.assertEqual(pyright_cov['observed_files_analyzed'], 192)
        self.assertEqual(pyright_cov['count_difference'], 0)

    def test_output_and_detail_output_path_collision(self):
        """Specifying identical paths for --output and --detail-output is rejected."""
        with tempfile.TemporaryDirectory() as td:
            same_path = Path(td) / 'report.json'
            args = arguments([
                '--project-root', td,
                '--scope', '.',
                '--output', str(same_path),
                '--detail-output', str(same_path)
            ])
            res = analyze(args)
            self.assertEqual(res['execution_status'], 'incomplete')
            self.assertIn('cannot be identical', res['output_error'])

    def test_cro_compact_01_core_config_and_threshold_retention(self):
        """CRO-COMPACT-01: Retain structural rules/thresholds, radon assertions/closures, and pyright config."""
        compact = build_compact_report(self.raw_report)

        # 1. Radon settings
        radon_settings = compact['tools']['radon'].get('settings')
        self.assertIsNotNone(radon_settings)
        self.assertTrue(radon_settings.get('asserts_counted'))
        self.assertTrue(radon_settings.get('closures_included'))
        self.assertIn('Test asserts increase CC', radon_settings.get('caveat', ''))

        # 2. Pyright settings
        pyr_settings = compact['tools']['pyright'].get('settings')
        self.assertIsNotNone(pyr_settings)
        self.assertIn('pyproject.toml', pyr_settings.get('source', ''))
        self.assertTrue(pyr_settings.get('root') or pyr_settings.get('configuration_root'))
        self.assertIn('Explicit include inventory', pyr_settings.get('adaptation', ''))

        # 3. Ruff structure settings
        ruff_st = compact['tools']['ruff_structure'].get('settings')
        self.assertIsNotNone(ruff_st)
        self.assertEqual(ruff_st.get('rules'), ['PLR0912', 'PLR0915', 'PLR0913'])
        self.assertEqual(ruff_st.get('thresholds'), {'max_branches': 12, 'max_statements': 50, 'max_args': 5})

        # 4. Size limit: <= 20,000 bytes
        compact_bytes = len(json.dumps(compact, indent=2).encode('utf-8'))
        self.assertLessEqual(compact_bytes, 20000)

    def test_cro_compact_01_cleanup_loss_and_grimp_deep_coverage_counts(self):
        """CRO-COMPACT-01: Retain process cleanup errors and grimp coverage counts without full inventories."""
        probe_path = INPUTS_DIR / 'round1-repair-observations' / 'cro-round1-preservation-probes.json'
        if not probe_path.is_file():
            probe_path = Path(__file__).resolve().parents[5] / 'requirements' / '085-code-gardening' / 'cro-compact-20261012' / 'inputs' / 'round1-repair-observations' / 'cro-round1-preservation-probes.json'
        if not probe_path.is_file():
            raise unittest.SkipTest('Preservation probes fixture not found')

        probe_data = json.loads(probe_path.read_text(encoding='utf-8'))
        compact = build_compact_report(probe_data['input_cleanup_coverage'])

        # Radon cleanup errors retained
        radon_entry = compact['tools']['radon']
        self.assertEqual(radon_entry.get('status'), 'timeout')
        self.assertEqual(radon_entry.get('cleanup_errors'), [
            'Tool output pipes did not close after cleanup; descendant coverage unverified'
        ])
        self.assertEqual(radon_entry.get('settings'), {'asserts_counted': True})

        # Grimp deep coverage counts retained without full inventory
        grimp_cov = compact['tools']['grimp'].get('coverage')
        self.assertIsNotNone(grimp_cov)
        self.assertEqual(grimp_cov.get('requested_packages'), ['p'])
        self.assertEqual(grimp_cov.get('requested_scope_files'), 2)
        self.assertEqual(grimp_cov.get('requested_package_files_count'), 1)
        self.assertEqual(grimp_cov.get('observed_module_count'), 1)
        self.assertEqual(grimp_cov.get('unsupported_scope_files_count'), 1)
        self.assertEqual(grimp_cov.get('unsupported_scope_files'), ['standalone.py'])
        self.assertEqual(grimp_cov.get('limitation'), 'standalone scripts unsupported')
        # Full mapping inventory should not be in compact payload
        self.assertNotIn('requested_package_files', grimp_cov)

    def test_cro_compact_02_query_invalid_root(self):
        """CRO-COMPACT-02: Malformed root like [] returns explicit malformed status instead of crashing."""
        # Querying a list root directly
        res_list = query_detail([], rule='F401')
        self.assertEqual(res_list['query_status'], 'malformed')
        self.assertIn('Report root is list', res_list['error'])
        self.assertEqual(res_list['error'], res_list['reason'])
        self.assertEqual(res_list['total_matching'], 0)
        self.assertEqual(res_list['returned'], 0)
        self.assertEqual(res_list['remaining'], 0)
        self.assertEqual(res_list['matches'], [])

        # Querying via CLI --report with a JSON list file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
            f.write('[]')
            f_path = f.name
        try:
            # Query CLI
            proc_q = subprocess.run(
                [sys.executable, str(ANALYZE_SCRIPT), '--report', f_path, '--rule', 'F401'],
                capture_output=True, text=True, check=False
            )
            self.assertEqual(proc_q.returncode, 2)
            self.assertEqual(proc_q.stderr, '')
            q_out = json.loads(proc_q.stdout)
            self.assertEqual(q_out['query_status'], 'malformed')
            self.assertIn('Report root is list', q_out['error'])

            # Summarize CLI
            proc_s = subprocess.run(
                [sys.executable, str(ANALYZE_SCRIPT), '--report', f_path],
                capture_output=True, text=True, check=False
            )
            self.assertEqual(proc_s.returncode, 2)
            self.assertEqual(proc_s.stderr, '')
            s_out = json.loads(proc_s.stdout)
            self.assertEqual(s_out['execution_status'], 'incomplete')
            self.assertTrue(any('Report root is list' in err for err in s_out['inventory_errors']))
        finally:
            os.unlink(f_path)

    def test_cro_compact_02_query_invalid_record_and_empty_object(self):
        """CRO-COMPACT-02: {} returns explicit unavailable; malformed diagnostics return malformed."""
        # Empty object {} -> unavailable (not misleading 'not_found')
        res_empty = query_detail({}, rule='F401')
        self.assertEqual(res_empty['query_status'], 'unavailable')
        self.assertIn('Report contains no diagnostic data', res_empty['error'])
        self.assertEqual(res_empty['total_matching'], 0)

        # Malformed non-dict diagnostic in diagnostics list
        res_bad_diag = query_detail({'diagnostics': [1, 2, 3]}, rule='F401')
        self.assertEqual(res_bad_diag['query_status'], 'malformed')
        self.assertIn('Malformed diagnostic record', res_bad_diag['error'])
        self.assertEqual(res_bad_diag['total_matching'], 0)

        # Malformed non-list diagnostics
        res_nonlist_diags = query_detail({'diagnostics': 'not-a-list'}, rule='F401')
        self.assertEqual(res_nonlist_diags['query_status'], 'malformed')

        # Malformed function record in radon_cc
        res_bad_fn = query_detail({'metrics': {'radon_cc': {'functions': [42]}}}, function='helper')
        self.assertEqual(res_bad_fn['query_status'], 'malformed')
        self.assertIn('Malformed function record', res_bad_fn['error'])

    def test_cro_compact_03_detail_triple_raw_copy_elimination(self):
        """CRO-COMPACT-03: Eliminate 3x duplication of diagnostics in newly persisted detail."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            diag_obj = {
                'cell': None, 'code': 'PLR0912', 'end_location': {'column': 25, 'row': 10},
                'filename': str(root / 'sample.py'), 'fix': None, 'location': {'column': 5, 'row': 10},
                'message': 'Too many branches (20 > 12)', 'name': 'too-many-branches',
                'noqa_row': 10, 'severity': 'error', 'url': 'https://docs.astral.sh/ruff/rules/too-many-branches'
            }
            shim = (
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "name = Path(sys.argv[0]).name\n"
                "if '--version' in sys.argv:\n"
                "    print(name + ' 1.0')\n"
                "elif name == 'ruff' and '--show-files' in sys.argv:\n"
                "    print('\\n'.join(arg for arg in sys.argv[1:] if arg.endswith('.py')))\n"
                "elif name == 'ruff' and '--show-settings' in sys.argv:\n"
                "    print('fixture settings')\n"
                "elif name == 'ruff':\n"
                f"    print({json.dumps(json.dumps([diag_obj]))})\n"
                "elif name == 'radon':\n"
                "    target = sys.argv[-1]\n"
                "    print(json.dumps({target: []}))\n"
                "else:\n"
                "    print(json.dumps({'summary': {'filesAnalyzed': 1}, 'generalDiagnostics': []}))\n"
            )
            for tool_name in ('ruff', 'radon', 'pyright'):
                tool_path = bin_dir / tool_name
                tool_path.write_text(shim)
                tool_path.chmod(0o755)

            src = root / 'sample.py'
            src.write_text('def foo(): pass\n')
            detail_out = root / 'detail.json'

            old_path = os.environ.get('PATH', '')
            try:
                os.environ['PATH'] = f"{bin_dir}:{old_path}"
                args = arguments([
                    '--project-root', str(root),
                    '--scope', 'sample.py',
                    '--detail-output', str(detail_out),
                    '--timeout', '45',
                ])
                report = analyze(args)
                self.assertTrue(detail_out.is_file())
                detail = json.loads(detail_out.read_text())

                # Check 3x duplication is eliminated in newly persisted detail:
                # 1. tool.raw_stdout is empty
                self.assertEqual(detail['tools']['ruff_structure']['raw_stdout'], '')
                # 2. tool.results is empty list
                self.assertEqual(detail['tools']['ruff_structure']['results'], [])
                # 3. Exactly 1 copy stored in diagnostics[].raw
                raw_copies = [d for d in detail['diagnostics'] if d.get('tool') == 'ruff_structure' and 'raw' in d]
                self.assertEqual(len(raw_copies), 1)
                self.assertEqual(raw_copies[0]['raw']['code'], 'PLR0912')
            finally:
                os.environ['PATH'] = old_path

    def test_cro_compact_03_compact_repeated_rationale_deduplication(self):
        """CRO-COMPACT-03: Common unconfirmed warning impact omitted per item; confirmed impact preserved."""
        GENERIC = 'Behavioral impact and existing mandatory contract violation not established'
        mock_report = {
            'schema_version': 1,
            'execution_status': 'complete',
            'tools': {},
            'diagnostics': [
                {
                    'tool': 'ruff_project',
                    'classification': 'complexity_structure_warning',
                    'location': 'a.py',
                    'rule': 'SIM102',
                    'observation': 'Use single if',
                    'confidence': 'tool_observation_only',
                    'impact': GENERIC,
                },
                {
                    'tool': 'reviewer',
                    'classification': 'confirmed_defect',
                    'location': 'f0.py',
                    'rule': 'contract_violation',
                    'observation': 'confirmed defect 0',
                    'confidence': 'confirmed',
                    'impact': 'public behavior regression',
                }
            ],
            'metrics': {'radon_cc': {'function_count': 0, 'bands': {}, 'max': None, 'by_role': {}}}
        }
        compact = build_compact_report(mock_report)

        # Common explanation retained at top-level and diagnostics_meta
        self.assertEqual(compact['unconfirmed_warning_semantics'], GENERIC)
        self.assertEqual(compact['diagnostics_meta']['unconfirmed_warning_semantics'], GENERIC)

        # Generic impact omitted from individual unconfirmed item
        self.assertNotIn('impact', compact['diagnostics'][0])

        # Confirmed individual impact preserved
        self.assertEqual(compact['diagnostics'][1]['impact'], 'public behavior regression')

    def test_cro_compact_04_default_analysis_persists_external_detail_and_allows_query(self):
        """CRO-COMPACT-04: Default analysis persists detail outside project root and query resolves it."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            diag_obj = {
                'code': 'E402', 'filename': str(root / 'sample.py'),
                'message': 'Module level import not at top of file'
            }
            shim = (
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "from pathlib import Path\n"
                "name = Path(sys.argv[0]).name\n"
                "if '--version' in sys.argv:\n"
                "    print(name + ' 1.0')\n"
                "elif name == 'ruff' and '--show-files' in sys.argv:\n"
                "    print('\\n'.join(arg for arg in sys.argv[1:] if arg.endswith('.py')))\n"
                "elif name == 'ruff' and '--show-settings' in sys.argv:\n"
                "    print('fixture settings')\n"
                "elif name == 'ruff':\n"
                f"    print({json.dumps(json.dumps([diag_obj]))})\n"
                "elif name == 'radon':\n"
                "    target = sys.argv[-1]\n"
                "    print(json.dumps({target: []}))\n"
                "else:\n"
                "    print(json.dumps({'summary': {'filesAnalyzed': 1}, 'generalDiagnostics': []}))\n"
            )
            for tool_name in ('ruff', 'radon', 'pyright'):
                tool_path = bin_dir / tool_name
                tool_path.write_text(shim)
                tool_path.chmod(0o755)

            src = root / 'sample.py'
            src.write_text('import sys\nx = 1\n')

            old_path = os.environ.get('PATH', '')
            try:
                os.environ['PATH'] = f"{bin_dir}:{old_path}"
                # Run default analysis without --detail-output
                args = arguments([
                    '--project-root', str(root),
                    '--scope', 'sample.py',
                ])
                report = analyze(args)
                self.assertEqual(report['format'], 'compact')

                # detail_location is populated and points to external file
                detail_loc = report.get('detail_location')
                self.assertIsNotNone(detail_loc)
                detail_path = Path(detail_loc)
                self.assertTrue(detail_path.is_file())
                self.assertFalse(detail_path.resolve().is_relative_to(root.resolve()))

                # Save compact report to disk
                compact_path = root / 'compact.json'
                compact_path.write_text(json.dumps(report, indent=2))

                # Query compact report for E402 rule: should resolve via detail_location
                q_args = arguments([
                    '--report', str(compact_path),
                    '--rule', 'E402',
                ])
                q_res = analyze(q_args)
                self.assertEqual(q_res['query_status'], 'complete')
                self.assertEqual(q_res['total_matching'], 2)  # ruff_project and ruff_structure
                self.assertEqual(q_res['returned'], 2)
                self.assertEqual(q_res['matches'][0]['rule'], 'E402')
            finally:
                os.environ['PATH'] = old_path

    def test_coverage_precomputed_counts_preservation(self):
        """Pre-computed coverage count fields are preserved in compact output."""
        full_report = {
            'schema_version': 1,
            'tools': {
                'grimp': {
                    'status': 'complete',
                    'coverage': {
                        'requested_packages': ['pkg'],
                        'requested_scope_files': 5,
                        'requested_package_files_count': 3,
                        'observed_module_count': 3,
                        'unsupported_scope_files_count': 2,
                        'empty_block_files_count': 1,
                        'limitation': 'standalone scripts unsupported',
                    }
                }
            }
        }
        compact = build_compact_report(full_report)
        cov = compact['tools']['grimp']['coverage']
        self.assertEqual(cov['requested_package_files_count'], 3)
        self.assertEqual(cov['observed_module_count'], 3)
        self.assertEqual(cov['unsupported_scope_files_count'], 2)
        self.assertEqual(cov['empty_block_files_count'], 1)

    def test_query_detail_none_field_immunity(self):
        """Diagnostics with location=None or rule=None do not falsely match substrings of 'none'."""
        report = {
            'diagnostics': [
                {'tool': 'test_tool', 'location': None, 'rule': None, 'observation': 'unlocated issue'},
                {'tool': 'test_tool', 'location': 'sample.py', 'rule': 'E501', 'observation': 'line too long'}
            ],
            'metrics': {
                'radon_cc': {
                    'functions': [
                        {'file': None, 'name': 'orphan_fn', 'complexity': 12, 'rank': 'C', 'lineno': 1}
                    ]
                }
            }
        }
        # Querying by file 'on' should not match location=None or file=None
        res_file = query_detail(report, file='on')
        self.assertEqual(res_file['query_status'], 'not_found')
        self.assertEqual(res_file['total_matching'], 0)

        # Querying by rule 'none' should not match rule=None
        res_rule = query_detail(report, rule='none')
        self.assertEqual(res_rule['query_status'], 'not_found')
        self.assertEqual(res_rule['total_matching'], 0)

        # Querying function with file 'on' should not match file=None
        res_fn = query_detail(report, function='orphan', file='on')
        self.assertEqual(res_fn['query_status'], 'not_found')
        self.assertEqual(res_fn['total_matching'], 0)

    def test_default_detail_path_ignores_caller_temp_and_cache(self):
        """Automatic detail stays outside caller cleanup and reviewed source."""
        with tempfile.TemporaryDirectory() as td:
            caller = Path(td)
            root = caller / 'project'
            root.mkdir()
            with mock.patch.dict(os.environ, {'TMPDIR': str(caller), 'XDG_CACHE_HOME': str(caller)}):
                detail_p = default_detail_path(root, caller / 'compact.json')
            self.assertTrue(detail_p.resolve().is_relative_to(Path('/tmp').resolve()))
            self.assertFalse(detail_p.resolve().is_relative_to(caller.resolve()))
            self.assertFalse(detail_p.resolve().is_relative_to(root.resolve()))
            self.assertEqual(detail_p.suffix, '.json')
            self.assertNotEqual(detail_p, default_detail_path(root))
            with self.assertRaises(OSError):
                default_detail_path(Path('/tmp'))

    def test_cli_query_not_found_exits_zero(self):
        """CLI query for nonexistent rule exits 0 with query_status not_found."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
            json.dump({'diagnostics': [{'rule': 'F401', 'location': 'a.py'}]}, f)
            f_path = f.name
        try:
            proc = subprocess.run(
                [sys.executable, str(ANALYZE_SCRIPT), '--report', f_path, '--rule', 'NONEXISTENT_RULE_XYZ'],
                capture_output=True, text=True, check=False
            )
            self.assertEqual(proc.returncode, 0)
            data = json.loads(proc.stdout)
            self.assertEqual(data['query_status'], 'not_found')
            self.assertEqual(data['total_matching'], 0)
        finally:
            os.unlink(f_path)


if __name__ == '__main__':
    unittest.main()
