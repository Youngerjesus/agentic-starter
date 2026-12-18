"""Tool-specific execution, settings, and honest coverage interpretations."""
import ast
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

import tomllib
from runtime import parse_json, relative, role

STRUCTURE_CONFIG = ['--select', 'PLR0912,PLR0915,PLR0913',
                    '--config', 'lint.pylint.max-branches=12',
                    '--config', 'lint.pylint.max-statements=50',
                    '--config', 'lint.pylint.max-args=5']


def ruff(runner, files, diagnostic=False):
    options = STRUCTURE_CONFIG if diagnostic else []
    command = ['ruff', 'check', '--no-cache', '--no-fix', '--no-fix-only',
               '--output-format', 'json', *options, *map(str, files)]
    result = runner.run(command, (0, 1))
    data = parse_json(result, list)
    result['settings_kind'] = 'recommended_diagnostic' if diagnostic else 'project_rules'
    if diagnostic:
        result['settings'] = {
            'rules': ['PLR0912', 'PLR0915', 'PLR0913'],
            'thresholds': {'max_branches': 12, 'max_statements': 50, 'max_args': 5}
        }
    result['coverage'] = {'requested_files': len(files), 'observation': 'Ruff --show-files'}
    if data is None:
        return result
    if not all(isinstance(item, dict) and 'code' in item and 'filename' in item for item in data):
        result.update(status='malformed', error='Invalid Ruff diagnostic shape')
        return result
    coverage = runner.run(['ruff', 'check', '--no-cache', '--no-fix', '--no-fix-only',
                           '--show-files', *options, *map(str, files)])
    result['coverage_execution'] = coverage
    observed = sorted(set(coverage['raw_stdout'].splitlines()))
    requested = {str(file) for file in files}
    result['coverage'].update(observed_files=observed, observed_file_count=len(observed),
                              excluded_files=sorted(requested - set(observed)))
    if coverage['status'] != 'complete' or set(observed) != requested:
        result.update(status='incomplete', error='Ruff coverage differs from explicit inventory')
    # Keep actual effective settings, grouped by nearest Ruff config directory.
    representatives = {}
    for file in files:
        directory = file.parent
        while directory != directory.parent:
            if any((directory / name).is_file() for name in ('ruff.toml', '.ruff.toml', 'pyproject.toml')):
                break
            directory = directory.parent
        representatives.setdefault(str(directory), file)
    result['effective_settings'] = [runner.run(['ruff', 'check', '--no-cache', '--show-settings',
                                               *options, str(file)]) for file in representatives.values()]
    if any(item['status'] != 'complete' for item in result['effective_settings']):
        result.update(status='incomplete', error='Effective settings unavailable')
    return result


def radon(runner, files):
    result = runner.run(['radon', 'cc', '--json', '--show-closures', *map(str, files)])
    data = parse_json(result, dict)
    result['coverage'] = {'requested_files': len(files), 'observed_files': [],
                          'empty_block_files': [], 'unverified_files': []}
    functions = []
    seen_functions = set()
    if data is None:
        return result, functions
    def collect(blocks, file):
        for block in blocks:
            if not isinstance(block, dict) or not isinstance(block.get('complexity'), (int, float)):
                raise TypeError('Invalid Radon complexity block')
            if block.get('type') in ('function', 'method'):
                key = (str(file.resolve()), block.get('lineno'), block.get('col_offset'))
                if key not in seen_functions:
                    seen_functions.add(key)
                    functions.append({'file': relative(file, runner.root), 'role': role(file), **block})
            collect(block.get('methods', []), file)
            collect(block.get('closures', []), file)
    for file in files:
        blocks = data.get(str(file))
        try:
            if blocks is not None:
                if not isinstance(blocks, list):
                    raise ValueError(f'Radon file error: {blocks}')
                collect(blocks, file)
                result['coverage']['observed_files'].append(str(file))
            else:
                tree = ast.parse(file.read_text(encoding='utf-8'))
                if any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                       for node in ast.walk(tree)):
                    raise ValueError('Radon omitted file containing complexity blocks')
                result['coverage']['empty_block_files'].append(str(file))
        except (ValueError, TypeError, SyntaxError, OSError, UnicodeError) as error:
            result['coverage']['unverified_files'].append({'file': str(file), 'error': str(error)})
    if result['coverage']['unverified_files']:
        result.update(status='incomplete', error='Radon file coverage/errors require investigation')
    result['settings'] = {'asserts_counted': True, 'closures_included': True,
                          'caveat': 'Test asserts increase CC; classes are excluded from function denominator. '
                                    'Radon omits files with no complexity blocks; AST checks those omissions.'}
    return result, functions


def pyright_config(root, files):
    """Preserve project settings while making default hidden exclusion explicit."""
    config = root / 'pyrightconfig.json'
    settings = {}
    source = None
    uncertainty = None
    if config.is_file():
        # Pyright accepts JSONC; extends lets Pyright itself parse it accurately.
        settings['extends'] = str(config)
        source = str(config)
        # Determine whether explicit exclusion exists without pretending to parse JSONC.
        # The config loader below uses Pyright's own implementation via extends; retain its
        # exclusion unless strict JSON proves the key absent.
        try:
            inherited = json.loads(config.read_text())
            if 'extends' in inherited:
                uncertainty = 'Inherited execution environment/exclusions cannot be resolved from root config alone'
            if 'executionEnvironments' not in inherited and 'extends' not in inherited:
                settings['executionEnvironments'] = [{'root': str(root)}]
            if 'exclude' not in inherited and 'extends' not in inherited:
                settings['exclude'] = []
        except ValueError:
            uncertainty = 'JSONC environment/exclusions delegated to Pyright; configuration root unresolved'
    else:
        project = root / 'pyproject.toml'
        if project.is_file():
            settings = tomllib.loads(project.read_text()).get('tool', {}).get('pyright', {})
            source = str(project)
            # Relative path options are relative to the original project config.
            for key in ('include', 'exclude', 'ignore', 'extraPaths'):
                if key in settings:
                    settings[key] = [str(root / item) if not Path(item).is_absolute() else item
                                     for item in settings[key]]
            for key in ('venvPath', 'stubPath', 'typeshedPath'):
                if key in settings and not Path(settings[key]).is_absolute():
                    settings[key] = str(root / settings[key])
            for environment in settings.get('executionEnvironments', []):
                if 'root' in environment:
                    environment['root'] = str(root / environment['root'])
                if 'extraPaths' in environment:
                    environment['extraPaths'] = [str(root / item) for item in environment['extraPaths']]
        settings.setdefault('exclude', [])
        settings.setdefault('executionEnvironments', [{'root': str(root)}])
    settings['include'] = list(map(str, files))
    return settings, source, uncertainty


def validate_pyright_overlay(config, directory, files):
    """Prevent rejected include paths from falling back to temporary-root discovery."""
    includes = config.get('include')
    if not isinstance(includes, list) or not includes:
        raise ValueError('Generated Pyright include must be a nonempty explicit inventory')
    if any(not isinstance(item, str) or Path(item).is_absolute() for item in includes):
        raise ValueError('Generated Pyright include paths must be relative to temporary configuration')
    observed = {(Path(directory) / item).resolve() for item in includes}
    requested = {file.resolve() for file in files}
    if observed != requested:
        raise ValueError('Generated Pyright include differs from requested file inventory')


def pyright(runner, files):
    try:
        config, source, uncertainty = pyright_config(runner.root, files)
    except (ValueError, TypeError, OSError) as error:
        return {'status': 'malformed', 'error': str(error), 'raw_stdout': '', 'raw_stderr': ''}
    with tempfile.TemporaryDirectory(prefix='code-gardening-pyright-') as directory:
        # Resolve the temporary root before building parent-relative includes. On macOS
        # /var is a symlink to /private/var; lexical relpath would otherwise resolve
        # to a different file when the OS follows that symlink before '..'.
        directory = Path(directory).resolve()
        path = Path(directory) / 'pyrightconfig.json'
        for key in ('include', 'exclude', 'ignore'):
            if key in config:
                config[key] = [os.path.relpath(item, directory) if Path(item).is_absolute() else item
                               for item in config[key]]
        try:
            validate_pyright_overlay(config, directory, files)
        except ValueError as error:
            return {'status': 'incomplete', 'error': str(error), 'raw_stdout': '', 'raw_stderr': '',
                    'settings': {'source': source, 'effective_overlay': config}}
        path.write_text(json.dumps(config))
        result = runner.run(['pyright', '--outputjson', '--project', str(path)], (0, 1))
    result['settings'] = {'source': source, 'effective_overlay': config,
                          'configuration_root_uncertainty': uncertainty,
                          'adaptation': 'Explicit include inventory; default hidden exclusion disabled only '
                                        'where no configured exclusion is inherited. Temporary config outside source.'}
    data = parse_json(result, dict)
    result['coverage'] = {'requested_files': len(files), 'requested_paths': list(map(str, files)),
                          'limitation': 'Pyright summary counts imported files and exposes no exact analyzed file list. '
                                        'Explicit project exclusions are preserved; count is not proof of per-file coverage.'}
    if data is None:
        return result
    if uncertainty:
        result.update(status='incomplete', error=uncertainty)
    summary = data.get('summary', {})
    count = summary.get('filesAnalyzed')
    diagnostics = data.get('generalDiagnostics')
    if not isinstance(count, int) or not isinstance(diagnostics, list):
        result.update(status='malformed', error='Missing/invalid Pyright summary or diagnostics')
    else:
        result['coverage'].update(observed_files_analyzed=count,
                                  count_difference=count - len(files))
        if count < len(files):
            result.update(status='incomplete', error='Pyright analyzed fewer files than selected; exclusions or coverage gap')
    return result


def cc_metrics(functions):
    counts = Counter('1-10' if item['complexity'] <= 10 else '11-20' if item['complexity'] <= 20
                     else '21+' for item in functions)
    return {'function_count': len(functions), 'denominator': 'functions and methods, including closures',
            'bands': {band: counts[band] for band in ('1-10', '11-20', '21+')},
            'max': max((item['complexity'] for item in functions), default=None),
            'by_role': {label: sum(item['role'] == label for item in functions)
                        for label in ('test', 'production_or_tooling')}, 'functions': functions}
