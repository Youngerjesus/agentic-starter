#!/usr/bin/env python3
"""Portable, read-only Python code diagnosis. Warnings exit 0; incomplete runs exit 2."""
import argparse
import json
import os
import sys
import time
import uuid
from collections import Counter
from pathlib import Path

from python_tools import cc_metrics, pyright, radon, ruff
from runtime import Runner, inventory, parse_json, relative, role


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path)
    parser.add_argument('--scope', action='append', default=[])
    parser.add_argument('--output', type=Path)
    parser.add_argument('--timeout', type=float, default=45)
    parser.add_argument('--deep', action='append', choices=('pyan3', 'grimp'), default=[])
    parser.add_argument('--package', action='append', default=[])
    parser.add_argument('--import-root', type=Path)
    parser.add_argument('--format', choices=('compact', 'detail'), default='compact')
    parser.add_argument('--detail', action='store_true', help='Alias for --format detail')
    parser.add_argument('--detail-output', type=Path, help='Exclusive path to write full detail report')
    parser.add_argument('--report', type=Path, help='Path to an existing analysis report to summarize or query')
    parser.add_argument('--file', type=str, help='Selective detail filter by file')
    parser.add_argument('--function', type=str, help='Selective detail filter by function name')
    parser.add_argument('--rule', type=str, help='Selective detail filter by rule name')
    parser.add_argument('--limit', type=int, default=20, help='Maximum matching items to return')
    parser.add_argument('--offset', type=int, default=0, help='Offset for paginated matching items')
    args = parser.parse_args(argv)
    if args.detail:
        args.format = 'detail'
    if args.report is None:
        if args.project_root is None or not args.scope:
            parser.error('--project-root and --scope are required when --report is not specified')
    return args



def deep_tools(args, runner, files):
    results = {}
    if 'pyan3' in args.deep:
        result = runner.run(['pyan3', *map(str, files), '--root',
                             str(args.import_root or runner.root), '--dot'])
        result['coverage'] = {'requested_files': len(files), 'explicit_paths': list(map(str, files)),
                              'limitation': 'Static approximate uses/defines graph; dynamic runtime calls unproven.'}
        if result['status'] == 'complete' and not result['raw_stdout'].lstrip().startswith('digraph'):
            result.update(status='malformed', error='No DOT graph returned')
        results['pyan3'] = result
    if 'grimp' in args.deep:
        if not args.package:
            results['grimp'] = {'status': 'incomplete', 'error': '--package required; standalone scripts unsupported',
                                'raw_stdout': '', 'raw_stderr': ''}
        else:
            result = runner.run([sys.executable, str(Path(__file__).with_name('deep.py')),
                                 str(args.import_root or runner.root), *args.package])
            data = parse_json(result, dict)
            requested_modules = {}
            import_root = args.import_root or runner.root
            for file in files:
                try:
                    parts = file.relative_to(import_root).with_suffix('').parts
                    name = '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)
                    if any(name == package or name.startswith(package + '.') for package in args.package):
                        requested_modules[str(file)] = name
                except ValueError:
                    pass
            observed = data.get('modules', []) if data else []
            result['coverage'] = {'requested_packages': args.package, 'requested_scope_files': len(files),
                                  'requested_package_files': requested_modules, 'observed_modules': observed,
                                  'unsupported_scope_files': [str(file) for file in files if str(file) not in requested_modules],
                                  'cache_enabled': False,
                                  'limitation': 'Package graph may extend beyond selected files; standalone scripts unsupported.'}
            if data is not None and (not observed or set(requested_modules.values()) - set(observed)):
                result.update(status='incomplete', error='Grimp package modules missing from graph')
            results['grimp'] = result
    return results


def diagnostics(tools):
    items = []
    for name, result in tools.items():
        if result['status'] != 'complete':
            items.append({'tool': name, 'classification': 'indeterminate', 'observation': result.get('error', result['status']),
                          'location': None, 'confidence': 'insufficient', 'impact': 'Analysis coverage unverified',
                          'proposed_action': 'Resolve tool/configuration/coverage failure and rerun'})
        data = result.get('results')
        raw_items = data if name.startswith('ruff') and isinstance(data, list) else (
            data.get('generalDiagnostics', []) if name == 'pyright' and isinstance(data, dict) else [])
        for diagnostic in raw_items:
            items.append({'tool': name, 'classification': 'complexity_structure_warning',
                          'location': diagnostic.get('filename', diagnostic.get('file')),
                          'rule': diagnostic.get('code', diagnostic.get('rule')),
                          'observation': diagnostic.get('message'), 'raw': diagnostic,
                          'confidence': 'tool_observation_only',
                          'impact': 'Behavioral impact and existing mandatory contract violation not established',
                          'proposed_action': 'Inspect source and consumer path before deciding whether action is warranted'})
    return items


def validate_output_path(path, files=None):
    target = path.resolve()
    if path.exists() or path.is_symlink():
        return 'Output path would overwrite an existing file/symlink or use a protected source/configuration path'
    if files and target in {file.resolve() for file in files}:
        return 'Output path would overwrite an existing file/symlink or use a protected source/configuration path'
    if (target.suffix.lower() in ('.py', '.pyi', '.toml', '.ini', '.cfg', '.sh', '.yaml', '.yml')
            or target.name in ('pyrightconfig.json', 'package.json', 'package-lock.json')):
        return 'Output path would overwrite an existing file/symlink or use a protected source/configuration path'
    return None


def default_detail_path(project_root, output_path=None):
    root_resolved = Path(project_root).resolve()
    # TMPDIR and XDG_CACHE_HOME can belong to a caller's teardown tree.
    # The stable OS temporary root is writable by ordinary read-only CRO runs
    # and remains outside the caller's owned cleanup directory.
    candidate_dir = Path('/tmp').resolve() / 'claude-analysis-detail'
    if candidate_dir.resolve().is_relative_to(root_resolved):
        raise OSError('No retained detail location outside reviewed project root')
    candidate = candidate_dir / f"analysis-detail-{uuid.uuid4().hex[:12]}.json"
    while candidate.exists():
        candidate = candidate_dir / f"analysis-detail-{uuid.uuid4().hex[:12]}.json"
    return candidate


def build_compact_report(full_report, detail_location=None):
    if full_report.get('format') == 'compact':
        result = dict(full_report)
        if detail_location and not result.get('detail_location'):
            result['detail_location'] = detail_location
        return result

    tools = full_report.get('tools', {})
    functions = []
    if 'functions' in full_report.get('metrics', {}).get('radon_cc', {}):
        functions = full_report['metrics']['radon_cc']['functions']
    elif 'tools' in full_report and 'radon' in full_report['tools']:
        radon_res = full_report['tools']['radon'].get('results', {})
        if isinstance(radon_res, dict):
            for f_path, blocks in radon_res.items():
                def walk(blist):
                    for b in blist:
                        if isinstance(b, dict):
                            if b.get('type') in ('function', 'method'):
                                functions.append({'file': f_path, **b})
                            walk(b.get('methods', []))
                            walk(b.get('closures', []))
                if isinstance(blocks, list):
                    walk(blocks)

    compact_tools = {}
    for name, tool in tools.items():
        entry = {'status': tool.get('status', 'unknown')}
        if 'error' in tool:
            entry['error'] = tool['error']
        if 'version_execution' in tool:
            entry['version_execution'] = tool['version_execution']
        if tool.get('raw_stderr'):
            entry['raw_stderr'] = tool['raw_stderr']
        if 'settings_kind' in tool:
            entry['settings_kind'] = tool['settings_kind']
        if 'cleanup_errors' in tool:
            entry['cleanup_errors'] = tool['cleanup_errors']

        # Core config/settings preservation (CRO-COMPACT-01)
        if name == 'ruff_structure':
            if 'settings' in tool and isinstance(tool['settings'], dict):
                entry['settings'] = tool['settings']
            elif 'arguments' in tool:
                args_list = tool.get('arguments', [])
                rules = []
                thresholds = {}
                for idx, arg in enumerate(args_list):
                    if arg == '--select' and idx + 1 < len(args_list):
                        rules = [r.strip() for r in args_list[idx + 1].split(',') if r.strip()]
                    elif arg == '--config' and idx + 1 < len(args_list):
                        cfg = args_list[idx + 1]
                        if 'max-branches=' in cfg:
                            try:
                                thresholds['max_branches'] = int(cfg.split('=')[1])
                            except ValueError:
                                pass
                        elif 'max-statements=' in cfg:
                            try:
                                thresholds['max_statements'] = int(cfg.split('=')[1])
                            except ValueError:
                                pass
                        elif 'max-args=' in cfg:
                            try:
                                thresholds['max_args'] = int(cfg.split('=')[1])
                            except ValueError:
                                pass
                if rules or thresholds:
                    entry['settings'] = {'rules': rules, 'thresholds': thresholds}
            else:
                entry['settings'] = {
                    'rules': ['PLR0912', 'PLR0915', 'PLR0913'],
                    'thresholds': {'max_branches': 12, 'max_statements': 50, 'max_args': 5}
                }
        elif name == 'radon':
            if 'settings' in tool and isinstance(tool['settings'], dict):
                st = tool['settings']
                radon_st = {}
                for k in ('asserts_counted', 'closures_included', 'caveat'):
                    if k in st:
                        radon_st[k] = st[k]
                if radon_st:
                    entry['settings'] = radon_st
        elif name == 'pyright':
            if 'settings' in tool and isinstance(tool['settings'], dict):
                st = tool['settings']
                pyr_st = {}
                if 'source' in st:
                    pyr_st['source'] = st['source']
                root_val = st.get('root') or st.get('configuration_root')
                if not root_val and 'effective_overlay' in st and isinstance(st['effective_overlay'], dict):
                    envs = st['effective_overlay'].get('executionEnvironments')
                    if envs and isinstance(envs, list) and isinstance(envs[0], dict) and 'root' in envs[0]:
                        root_val = envs[0]['root']
                if root_val:
                    pyr_st['root'] = root_val
                    pyr_st['configuration_root'] = root_val
                if 'configuration_root_uncertainty' in st:
                    pyr_st['configuration_root_uncertainty'] = st['configuration_root_uncertainty']
                if 'adaptation' in st:
                    pyr_st['adaptation'] = st['adaptation']
                if pyr_st:
                    entry['settings'] = pyr_st

        if 'coverage' in tool:
            cov = tool['coverage']
            cov_summary = {}
            for k in ('requested_files', 'observed_file_count', 'observed_files_analyzed',
                      'count_difference', 'limitation', 'observation',
                      'requested_packages', 'requested_scope_files', 'cache_enabled',
                      'requested_package_files_count', 'observed_module_count',
                      'unsupported_scope_files_count', 'empty_block_files_count'):
                if k in cov:
                    cov_summary[k] = cov[k]
            if 'excluded_files' in cov:
                cov_summary['excluded_files'] = cov['excluded_files']
            if 'unverified_files' in cov:
                cov_summary['unverified_files'] = cov['unverified_files']
            if 'empty_block_files' in cov:
                cov_summary['empty_block_files_count'] = len(cov['empty_block_files'])
            if 'requested_package_files' in cov:
                rpf = cov['requested_package_files']
                cov_summary['requested_package_files_count'] = len(rpf) if isinstance(rpf, (dict, list)) else rpf
            if 'observed_modules' in cov:
                om = cov['observed_modules']
                cov_summary['observed_module_count'] = len(om) if isinstance(om, list) else om
            if 'unsupported_scope_files' in cov:
                usf = cov['unsupported_scope_files']
                cov_summary['unsupported_scope_files_count'] = len(usf) if isinstance(usf, list) else 0
                if isinstance(usf, list):
                    cov_summary['unsupported_scope_files'] = usf[:10]
            entry['coverage'] = cov_summary
        compact_tools[name] = entry

    radon_cc = full_report.get('metrics', {}).get('radon_cc', {})
    radon_summary = {
        'function_count': radon_cc.get('function_count', len(functions)),
        'denominator': radon_cc.get('denominator', 'functions and methods, including closures'),
        'bands': radon_cc.get('bands', {}),
        'max': radon_cc.get('max'),
        'by_role': radon_cc.get('by_role', {})
    }

    complex_funcs = [f for f in functions if isinstance(f, dict) and f.get('complexity', 0) > 10]
    complex_funcs.sort(key=lambda x: x.get('complexity', 0), reverse=True)
    top_complex = [
        {
            'file': f.get('file'),
            'name': f.get('name'),
            'complexity': f.get('complexity'),
            'rank': f.get('rank'),
            'lineno': f.get('lineno')
        }
        for f in complex_funcs[:15]
    ]
    radon_summary['high_complexity_count'] = len(complex_funcs)
    radon_summary['top_complex_functions'] = top_complex
    radon_summary['omitted_complex_function_count'] = max(0, len(complex_funcs) - len(top_complex))

    pyright_res = tools.get('pyright', {}).get('results', {})
    pyright_sum = pyright_res.get('summary', {}) if isinstance(pyright_res, dict) else {}

    all_diagnostics = [d for d in full_report.get('diagnostics', []) if isinstance(d, dict)]
    rule_counts = full_report.get('metrics', {}).get('diagnostics_by_rule', {})
    if not rule_counts:
        rule_counts = dict(Counter(str(d.get('rule')) for d in all_diagnostics))

    tool_diag_counts = Counter(d.get('tool') for d in all_diagnostics)
    indeterminate_items = [d for d in all_diagnostics if d.get('classification') == 'indeterminate']
    other_items = [d for d in all_diagnostics if d.get('classification') != 'indeterminate']

    sample_diags = indeterminate_items + other_items[:max(0, 10 - len(indeterminate_items))]
    GENERIC_WARNING_IMPACT = 'Behavioral impact and existing mandatory contract violation not established'
    compact_diagnostics = []
    for d in sample_diags:
        obs = d.get('observation')
        if not isinstance(obs, (str, int, float, bool)) and obs is not None:
            obs = str(obs)[:120]
        diag_item = {
            'tool': d.get('tool'),
            'classification': d.get('classification'),
            'location': d.get('location'),
            'rule': d.get('rule'),
            'observation': obs,
            'confidence': d.get('confidence'),
        }
        impact = d.get('impact')
        if impact and impact != GENERIC_WARNING_IMPACT:
            diag_item['impact'] = impact
        compact_diagnostics.append(diag_item)

    files = full_report.get('selected_files', [])
    capped_files = files if len(files) <= 15 else files[:15]

    res = {
        'schema_version': full_report.get('schema_version', 1),
        'mode': full_report.get('mode', 'diagnose'),
        'format': 'compact',
        'execution_status': full_report.get('execution_status', 'incomplete'),
        'project_root': full_report.get('project_root'),
        'scopes': full_report.get('scopes', []),
        'selected_file_count': full_report.get('selected_file_count', len(files)),
        'selected_files': capped_files,
        'selected_files_meta': {
            'total_count': len(files),
            'sample_count': len(capped_files),
            'omitted_count': max(0, len(files) - len(capped_files))
        },
        'roles_summary': dict(Counter(full_report.get('roles', {}).values())) if full_report.get('roles') else {},
        'exclusions': full_report.get('exclusions', []),
        'inventory_errors': full_report.get('inventory_errors', []),
        'tools': compact_tools,
        'tools_status': {name: t['status'] for name, t in compact_tools.items()},
        'radon': radon_summary,
        'pyright': pyright_sum,
        'elapsed_seconds': full_report.get('metrics', {}).get('elapsed_seconds'),
        'diagnostic_count': len(all_diagnostics),
        'ruff_project_diagnostic_count': tool_diag_counts.get('ruff_project', 0),
        'ruff_structure_diagnostic_count': tool_diag_counts.get('ruff_structure', 0),
        'radon_diagnostic_count': tool_diag_counts.get('radon', 0),
        'pyright_diagnostic_count': tool_diag_counts.get('pyright', 0),
        'output_policy': 'fresh exclusive destination; previous report unchanged',
        'limitations': full_report.get('limits', full_report.get('limitations', [])),
        'unconfirmed_warning_semantics': GENERIC_WARNING_IMPACT,
        'diagnostics': compact_diagnostics,
        'diagnostics_meta': {
            'sample_count': len(compact_diagnostics),
            'total_diagnostics': len(all_diagnostics),
            'omitted_count': max(0, len(all_diagnostics) - len(compact_diagnostics)),
            'unconfirmed_warning_semantics': GENERIC_WARNING_IMPACT,
        },
        'metrics': {
            'radon_cc': {
                'function_count': radon_summary['function_count'],
                'denominator': radon_summary['denominator'],
                'bands': radon_summary['bands'],
                'max': radon_summary['max'],
                'by_role': radon_summary['by_role'],
                'high_complexity_count': radon_summary['high_complexity_count']
            },
            'diagnostics_by_rule': rule_counts,
            'elapsed_seconds': full_report.get('metrics', {}).get('elapsed_seconds'),
            'timeout_seconds': full_report.get('metrics', {}).get('timeout_seconds', 45)
        },
        'source_modified': full_report.get('source_modified', False),
        'output_error': full_report.get('output_error'),
        'deep_analysis_omissions': full_report.get('deep_analysis_omissions', {}),
        'detail_location': detail_location
    }
    if 'cleanup_errors' in full_report:
        res['cleanup_errors'] = full_report['cleanup_errors']
    return res


def query_detail(report, *, file=None, function=None, rule=None, limit=20, offset=0):
    query_spec = {'file': file, 'function': function, 'rule': rule, 'limit': limit, 'offset': offset}
    if not isinstance(report, dict):
        type_name = type(report).__name__
        err = f'Report root is {type_name}, expected a JSON object (dict)'
        return {
            'query_status': 'malformed',
            'error': err,
            'reason': err,
            'query': query_spec,
            'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
        }
    if report.get('format') == 'compact':
        detail_loc = report.get('detail_location')
        if detail_loc and Path(detail_loc).is_file():
            try:
                with open(detail_loc, encoding='utf-8') as df:
                    full = json.load(df)
                return query_detail(full, file=file, function=function, rule=rule, limit=limit, offset=offset)
            except Exception as exc:
                err = f'Failed to parse detail report from {detail_loc}: {exc}'
                return {
                    'query_status': 'malformed',
                    'error': err,
                    'reason': err,
                    'query': query_spec,
                    'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                }
        err = 'Cannot query detail from a compact report without source detail; detail report is unavailable'
        return {
            'query_status': 'unavailable',
            'error': err,
            'reason': err,
            'query': query_spec,
            'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
        }

    # Empty report handling: {} or report missing all diagnostic data
    if not report or ('diagnostics' not in report and 'tools' not in report and 'metrics' not in report):
        err = 'Report contains no diagnostic data, tools, or metrics to query'
        return {
            'query_status': 'unavailable',
            'error': err,
            'reason': err,
            'query': query_spec,
            'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
        }

    if file is None and function is None and rule is None:
        err = 'At least one filter criterion (file, function, or rule) must be specified'
        return {
            'query_status': 'error',
            'error': err,
            'reason': err,
            'query': query_spec,
            'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
        }

    limit = max(1, limit) if limit is not None else 20
    offset = max(0, offset) if offset is not None else 0

    def malformed_container(label, value, expected):
        err = f'{label} is {type(value).__name__}, expected {expected.__name__}'
        return {'query_status': 'malformed', 'error': err, 'reason': err,
                'query': query_spec, 'total_matching': 0, 'returned': 0,
                'remaining': 0, 'matches': []}

    tools = report.get('tools', {})
    if not isinstance(tools, dict):
        return malformed_container('Report tools', tools, dict)
    if function is not None:
        metrics = report.get('metrics', {})
        if not isinstance(metrics, dict):
            return malformed_container('Report metrics', metrics, dict)
        radon_cc = metrics.get('radon_cc', {})
        if not isinstance(radon_cc, dict):
            return malformed_container('Radon metrics', radon_cc, dict)
        if 'functions' not in radon_cc and 'radon' in tools:
            radon_tool = tools['radon']
            if not isinstance(radon_tool, dict):
                return malformed_container('Radon tool', radon_tool, dict)
            radon_results = radon_tool.get('results', {})
            if not isinstance(radon_results, dict):
                return malformed_container('Radon results', radon_results, dict)
    elif not report.get('diagnostics'):
        for name, result_type in (('ruff_project', list), ('ruff_structure', list), ('pyright', dict)):
            if name not in tools:
                continue
            tool = tools[name]
            if not isinstance(tool, dict):
                return malformed_container(f'{name} tool', tool, dict)
            results = tool.get('results', result_type())
            if not isinstance(results, result_type):
                return malformed_container(f'{name} results', results, result_type)
            if name == 'pyright' and not isinstance(results.get('generalDiagnostics', []), list):
                return malformed_container('Pyright diagnostics', results['generalDiagnostics'], list)

    matches = []

    if function is not None:
        funcs = []
        if 'functions' in report.get('metrics', {}).get('radon_cc', {}):
            raw_funcs = report['metrics']['radon_cc']['functions']
            if not isinstance(raw_funcs, list):
                err = f'Radon functions is {type(raw_funcs).__name__}, expected list'
                return {
                    'query_status': 'malformed',
                    'error': err, 'reason': err,
                    'query': query_spec,
                    'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                }
            for fn in raw_funcs:
                if not isinstance(fn, dict):
                    err = f'Malformed function record of type {type(fn).__name__}, expected dict'
                    return {
                        'query_status': 'malformed',
                        'error': err, 'reason': err,
                        'query': query_spec,
                        'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                    }
                funcs.append(fn)
        elif 'tools' in report and 'radon' in report['tools']:
            radon_res = report['tools']['radon'].get('results', {})
            if isinstance(radon_res, dict):
                malformed = False
                for f_path, blocks in radon_res.items():
                    def walk(blist):
                        nonlocal malformed
                        if not isinstance(blist, list):
                            malformed = True
                            return
                        for b in blist:
                            if not isinstance(b, dict):
                                malformed = True
                                return
                            if b.get('type') in ('function', 'method'):
                                funcs.append({'file': f_path, **b})
                            walk(b.get('methods', []))
                            walk(b.get('closures', []))
                    if isinstance(blocks, list):
                        walk(blocks)
                    else:
                        malformed = True
                if malformed:
                    err = 'Malformed radon block structure'
                    return {
                        'query_status': 'malformed',
                        'error': err, 'reason': err,
                        'query': query_spec,
                        'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                    }

        target_fn = str(function).lower()
        seen = set()
        for fn in funcs:
            fn_name = str(fn.get('name') or '').lower()
            if target_fn in fn_name:
                fn_file = str(fn.get('file') or '')
                if file is not None and str(file).lower() not in fn_file.lower():
                    continue
                if rule is not None and str(rule).lower() not in ('function_cc', 'radon', 'cc'):
                    continue
                key = (str(fn.get('file')), fn.get('lineno'), fn.get('name'))
                if key not in seen:
                    seen.add(key)
                    matches.append({
                        'kind': 'function',
                        'file': fn.get('file'),
                        'name': fn.get('name'),
                        'complexity': fn.get('complexity'),
                        'rank': fn.get('rank'),
                        'lineno': fn.get('lineno'),
                        'endline': fn.get('endline'),
                        'col_offset': fn.get('col_offset'),
                        'closures_count': len(fn.get('closures', [])) if isinstance(fn.get('closures'), list) else 0
                    })
    else:
        raw_diags = report.get('diagnostics', [])
        if not isinstance(raw_diags, list):
            err = f'Report diagnostics is {type(raw_diags).__name__}, expected list'
            return {
                'query_status': 'malformed',
                'error': err, 'reason': err,
                'query': query_spec,
                'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
            }
        diags = []
        for d in raw_diags:
            if not isinstance(d, dict):
                err = f'Malformed diagnostic record of type {type(d).__name__}, expected dict'
                return {
                    'query_status': 'malformed',
                    'error': err, 'reason': err,
                    'query': query_spec,
                    'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                }
            diags.append(d)

        if not diags and 'tools' in report:
            for tname in ('ruff_project', 'ruff_structure'):
                res = report['tools'].get(tname, {}).get('results', [])
                if isinstance(res, list):
                    for d in res:
                        if not isinstance(d, dict):
                            err = f'Malformed diagnostic record in {tname}'
                            return {
                                'query_status': 'malformed',
                                'error': err, 'reason': err,
                                'query': query_spec,
                                'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                            }
                        diags.append({
                            'tool': tname,
                            'location': d.get('filename'),
                            'rule': d.get('code'),
                            'observation': d.get('message'),
                            'raw': d
                        })
            pyr = report['tools'].get('pyright', {}).get('results', {}).get('generalDiagnostics', [])
            if isinstance(pyr, list):
                for d in pyr:
                    if not isinstance(d, dict):
                        err = 'Malformed diagnostic record in pyright'
                        return {
                            'query_status': 'malformed',
                            'error': err, 'reason': err,
                            'query': query_spec,
                            'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                        }
                    diags.append({
                        'tool': 'pyright',
                        'location': d.get('file'),
                        'rule': d.get('rule'),
                        'observation': d.get('message'),
                        'raw': d
                    })

        for d in diags:
            loc = d.get('location')
            loc_str = str(loc) if loc is not None else ''
            if file is not None and str(file).lower() not in loc_str.lower():
                continue
            rule_val = d.get('rule')
            if rule is not None:
                if rule_val is None:
                    continue
                if str(rule).lower() != str(rule_val).lower():
                    continue
            matches.append(d)

    total_matching = len(matches)
    selected = matches[offset : offset + limit]
    remaining = max(0, total_matching - (offset + len(selected)))

    return {
        'query_status': 'complete' if total_matching > 0 else 'not_found',
        'query': query_spec,
        'total_matching': total_matching,
        'returned': len(selected),
        'remaining': remaining,
        'matches': selected
    }


def analyze(args):
    if getattr(args, 'report', None) is not None:
        report_path = Path(args.report).resolve()
        if not report_path.is_file():
            return {
                'execution_status': 'incomplete',
                'inventory_errors': [f'Report file not found: {report_path}'],
                'limitations': [f'Report file not found: {report_path}']
            }
        try:
            with open(report_path, encoding='utf-8') as f:
                data = json.load(f)
        except Exception as exc:
            return {
                'execution_status': 'incomplete',
                'inventory_errors': [f'Failed to parse report JSON: {exc}'],
                'limitations': [f'Failed to parse report JSON: {exc}']
            }

        if not isinstance(data, dict):
            type_name = type(data).__name__
            msg = f'Report root is {type_name}, expected a JSON object (dict)'
            if any(getattr(args, k, None) is not None for k in ('file', 'function', 'rule')):
                return {
                    'query_status': 'malformed',
                    'error': msg,
                    'reason': msg,
                    'query': {'file': args.file, 'function': args.function, 'rule': args.rule,
                              'limit': args.limit, 'offset': args.offset},
                    'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                }
            return {
                'execution_status': 'incomplete',
                'inventory_errors': [msg],
                'limitations': [msg]
            }

        if any(getattr(args, k, None) is not None for k in ('file', 'function', 'rule')):
            if data.get('format') == 'compact':
                detail_loc = data.get('detail_location')
                if not detail_loc:
                    err = 'Detail report unavailable: compact report does not contain source detail and detail_location is missing'
                    return {
                        'query_status': 'unavailable',
                        'error': err,
                        'reason': err,
                        'query': {'file': args.file, 'function': args.function, 'rule': args.rule,
                                  'limit': args.limit, 'offset': args.offset},
                        'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                    }
                detail_file = Path(detail_loc)
                if not detail_file.is_file():
                    err = f'Detail report file not found: {detail_file}'
                    return {
                        'query_status': 'unavailable',
                        'error': err,
                        'reason': err,
                        'query': {'file': args.file, 'function': args.function, 'rule': args.rule,
                                  'limit': args.limit, 'offset': args.offset},
                        'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                    }
                try:
                    with open(detail_file, encoding='utf-8') as df:
                        data = json.load(df)
                except Exception as exc:
                    err = f'Failed to parse detail report JSON from {detail_file}: {exc}'
                    return {
                        'query_status': 'malformed',
                        'error': err,
                        'reason': err,
                        'query': {'file': args.file, 'function': args.function, 'rule': args.rule,
                                  'limit': args.limit, 'offset': args.offset},
                        'total_matching': 0, 'returned': 0, 'remaining': 0, 'matches': []
                    }
            return query_detail(data, file=args.file, function=args.function, rule=args.rule,
                                limit=args.limit, offset=args.offset)

        if getattr(args, 'format', 'compact') == 'compact':
            return build_compact_report(data, detail_location=str(report_path))
        return data

    root = args.project_root.resolve()
    runner = Runner(root, args.timeout)
    if args.import_root is not None:
        args.import_root = (root / args.import_root).resolve()
    files, errors, exclusions = inventory(root, args.scope, runner.deadline)
    if not root.is_dir() or args.timeout <= 0:
        errors.append('Project root must exist and timeout must be positive')
    tools, functions = {}, []
    output_error = None
    if args.output:
        output_error = validate_output_path(args.output, files)
        if output_error:
            errors.append(output_error)
            args.output = None

    is_query = any(getattr(args, k, None) is not None for k in ('file', 'function', 'rule'))
    if getattr(args, 'detail_output', None) is None and getattr(args, 'format', 'compact') == 'compact' and not is_query:
        try:
            args.detail_output = default_detail_path(root, args.output)
        except OSError as error:
            output_error = f'Detail report location unavailable: {error}'
            errors.append(output_error)

    if getattr(args, 'detail_output', None):
        detail_error = validate_output_path(args.detail_output, files)
        if not detail_error and args.output and args.output.resolve() == args.detail_output.resolve():
            detail_error = 'Output and detail output paths cannot be identical'
        if detail_error:
            output_error = detail_error
            errors.append(detail_error)
            args.detail_output = None
    if files and not errors:
        versions = {}
        for name in ['ruff', 'radon', 'pyright', *dict.fromkeys(args.deep)]:
            command = ([sys.executable, '-c', 'import importlib.metadata; print(importlib.metadata.version("grimp"))']
                       if name == 'grimp' else [name, '--version'])
            versions[name] = runner.run(command)
        tools['ruff_project'] = ruff(runner, files)
        tools['ruff_structure'] = ruff(runner, files, diagnostic=True)
        tools['radon'], functions = radon(runner, files)
        tools['pyright'] = pyright(runner, files)
        tools.update(deep_tools(args, runner, files))
        for name, result in tools.items():
            executable = 'ruff' if name.startswith('ruff') else name
            result['version_execution'] = versions[executable]
            if result['version_execution']['status'] != 'complete' and result['status'] == 'complete':
                result.update(status='incomplete', error='Tool version unavailable within whole-run deadline')
    elapsed = time.monotonic() - runner.started
    if elapsed > args.timeout:
        errors.append('Whole-run deadline exceeded')
    items = diagnostics(tools)
    for function in functions:
        if function['complexity'] > 10:
            items.append({'tool': 'radon', 'classification': 'complexity_structure_warning',
                          'location': function['file'], 'rule': 'function_cc', 'observation': function,
                          'confidence': 'tool_observation_only', 'impact': 'Branch tracking burden candidate',
                          'proposed_action': 'Inspect responsibility and test/assert characteristics before refactoring'})
    complete = bool(files) and not errors and all(result['status'] == 'complete' for result in tools.values())

    # Canonical parsed diagnostics live in diagnostics[].raw. Keep failed or
    # malformed stdout: it has no trustworthy parsed replacement.
    for name in ('ruff_project', 'ruff_structure', 'pyright'):
        result = tools.get(name, {})
        if result.get('status') in ('complete', 'incomplete') and 'results' in result:
            data = result['results']
            if name.startswith('ruff') and isinstance(data, list):
                result['raw_stdout'] = ''
                result['results'] = []
            elif name == 'pyright' and isinstance(data, dict) and isinstance(data.get('generalDiagnostics'), list):
                result['raw_stdout'] = ''
                result['results'] = {key: value for key, value in data.items() if key != 'generalDiagnostics'}

    full_report = {
        'schema_version': 1, 'mode': 'diagnose', 'execution_status': 'complete' if complete else 'incomplete',
        'project_root': str(root), 'scopes': args.scope, 'selected_files': [relative(file, root) for file in files],
        'selected_file_count': len(files), 'roles': {relative(file, root): role(file) for file in files},
        'role_heuristic': 'tests directory or test_ prefix/_test suffix; other files production_or_tooling',
        'exclusions': exclusions, 'inventory_errors': errors, 'tools': tools, 'diagnostics': items,
        'metrics': {'radon_cc': cc_metrics(functions),
                    'diagnostics_by_rule': dict(Counter(str(item.get('rule')) for item in items)),
                    'elapsed_seconds': elapsed, 'timeout_seconds': args.timeout},
        'source_modified': False,
        'output_error': output_error,
        'deep_analysis_omissions': {name: 'Not requested; optional cost/need decision belongs to caller'
                                    for name in ('pyan3', 'grimp') if name not in args.deep},
        'limits': ['Static tool diagnostics are unconfirmed warnings, not demonstrated defects.',
                   'No runtime behavior, garden outcome, or token/cost savings is proven.',
                   'Non-.py embedded Python is outside tool inventory; caller direct inspection is required.',
                   ('Process-tree cleanup requires POSIX ps/signals. Abrupt SIGKILL or already orphaned '
                    'descendants cannot be contained by this standalone observer; inherited guardian group adds containment.')]
    }

    detail_location = None
    if getattr(args, 'detail_output', None):
        try:
            args.detail_output.parent.mkdir(parents=True, exist_ok=True)
            with args.detail_output.open('x', encoding='utf-8') as destination:
                destination.write(json.dumps(full_report, indent=2) + '\n')
            detail_location = str(args.detail_output.resolve())
        except OSError as error:
            full_report['execution_status'] = 'incomplete'
            full_report['output_error'] = f'Detail report output creation failed without replacing existing content: {error}'

    if any(getattr(args, k, None) is not None for k in ('file', 'function', 'rule')):
        return query_detail(full_report, file=args.file, function=args.function, rule=args.rule,
                            limit=args.limit, offset=args.offset)

    if getattr(args, 'format', 'compact') == 'detail':
        return full_report
    return build_compact_report(full_report, detail_location=detail_location)


def main():
    args = arguments()
    report = analyze(args)
    output = json.dumps(report, indent=2) + '\n'
    if args.output:
        try:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open('x', encoding='utf-8') as destination:
                destination.write(output)
        except OSError as error:
            report['execution_status'] = 'incomplete'
            report['output_error'] = f'Report output creation failed without replacing existing content: {error}'
            print(json.dumps(report, indent=2))
    else:
        print(output, end='')
    return 0 if report.get('execution_status') == 'complete' or report.get('query_status') in ('complete', 'not_found') else 2



if __name__ == '__main__':
    sys.exit(main())
