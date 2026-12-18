#!/usr/bin/env python3
"""Read-only static diagnostics adapter; completion never approves a candidate."""
from __future__ import annotations

import argparse
import json
import os
import runpy
from pathlib import Path
import subprocess
import sys
import tempfile

HELPER_TIMEOUT_SECONDS = 50
HELPER = Path(__file__).resolve().parents[2] / 'code-gardening' / 'scripts' / 'analyze.py'


def run_quality_report(
    project_root,
    scopes,
    *,
    output_path=None,
    detail_output_path=None,
    helper_path=None,
    format='compact',
    file=None,
    function=None,
    rule=None,
    limit=None,
    offset=None,
):
    root = Path(project_root).resolve()
    scopes = tuple(scopes)
    helper = Path(helper_path) if helper_path is not None else HELPER
    report = {
        'execution_status': 'incomplete',
        'project_root': str(root),
        'requested_scopes': list(scopes),
        'diagnostics': [],
        'limitations': [],
    }
    command = [sys.executable, str(helper), '--project-root', str(root)]
    for scope in scopes:
        command.extend(['--scope', str(scope)])
    command.extend(['--timeout', '45'])
    if format != 'compact':
        command.extend(['--format', str(format)])
    if detail_output_path is not None:
        detail_path = Path(detail_output_path)
        if detail_path.resolve().is_relative_to(root):
            raise ValueError('static analysis detail report must be outside reviewed project root')
        command.extend(['--detail-output', str(detail_path)])
    if file:
        command.extend(['--file', str(file)])
    if function:
        command.extend(['--function', str(function)])
    if rule:
        command.extend(['--rule', str(rule)])
    if limit is not None:
        command.extend(['--limit', str(limit)])
    if offset is not None:
        command.extend(['--offset', str(offset)])

    stdout = stderr = ''
    returncode = None
    parsed_ok = False
    with tempfile.TemporaryDirectory(prefix='claude-static-analysis-') as cache:
        env = os.environ.copy()
        env.update(PYTHONDONTWRITEBYTECODE='1', XDG_CACHE_HOME=cache, RUFF_CACHE_DIR=cache, PYTHONPYCACHEPREFIX=cache)
        try:
            if not helper.is_file():
                raise FileNotFoundError(f'analysis helper unavailable: {helper}')
            process = subprocess.Popen(command, cwd=root, env=env, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True)
            try:
                stdout, stderr = process.communicate(timeout=HELPER_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired as timeout_error:
                # The owning helper supplies portable bounded tree cleanup; keep
                # all processes in the inherited guardian group throughout.
                try:
                    cleanup = runpy.run_path(str(HELPER.with_name('runtime.py')))['terminate_tree']
                    stdout, stderr, cleanup_errors = cleanup(process)
                except Exception as cleanup_error:
                    cleanup_errors = [f'Owned descendant cleanup unverified: {type(cleanup_error).__name__}: {cleanup_error}']
                    process.kill()
                    try:
                        stdout, stderr = process.communicate(timeout=0.2)
                    except subprocess.TimeoutExpired:
                        process.stdout.close()
                        process.stderr.close()
                        process.wait(timeout=0.2)
                        stdout, stderr = '', ''
                returncode = process.returncode
                timeout_error.stdout, timeout_error.stderr = stdout, stderr
                report['limitations'].extend(cleanup_errors)
                raise timeout_error
            returncode = process.returncode
            parsed = json.loads(stdout)
            is_query = bool(file or function or rule)
            if is_query or (isinstance(parsed, dict) and 'query_status' in parsed):
                valid_query = isinstance(parsed, dict) and parsed.get('query_status') in {'complete', 'not_found', 'error', 'malformed', 'unavailable'}
                valid_exec = isinstance(parsed, dict) and parsed.get('execution_status') in {'complete', 'incomplete'}
                if not (valid_query or valid_exec):
                    raise ValueError('analysis helper returned no valid query or execution status')
                report = parsed
                parsed_ok = True
                if returncode not in {0, 2} or (valid_query and parsed.get('query_status') in {'error', 'malformed', 'unavailable'}):
                    report.setdefault('limitations', []).append(f'analysis helper query failed with exit {returncode}')
            else:
                if not isinstance(parsed, dict) or parsed.get('execution_status') not in {'complete', 'incomplete'}:
                    raise ValueError('analysis helper returned no valid execution status')
                for field in ('diagnostics', 'limitations', 'limits'):
                    if field in parsed and not isinstance(parsed[field], list):
                        raise ValueError(f'analysis helper returned invalid {field}')
                report = parsed
                parsed_ok = True
                if returncode not in {0, 2} or (returncode == 2 and report['execution_status'] == 'complete'):
                    report['execution_status'] = 'incomplete'
                    report.setdefault('limitations', []).append(f'analysis helper failed with exit {returncode}')
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            report['limitations'].append(f'{type(exc).__name__}: {exc}')
            if isinstance(exc, subprocess.TimeoutExpired):
                stdout = exc.stdout or ''
                stderr = exc.stderr or ''
                if isinstance(stdout, bytes):
                    stdout = stdout.decode(errors='replace')
                if isinstance(stderr, bytes):
                    stderr = stderr.decode(errors='replace')
    report['review_disposition'] = 'not_assessed'
    report.setdefault('source_modified', False)
    report['adapter_execution'] = {'command': command, 'returncode': returncode, 'stdout': stdout if not parsed_ok or returncode not in {0, 2} else '', 'stderr': stderr}
    if output_path is not None:
        output = Path(output_path)
        # Evidence belongs outside a reviewed source tree, even for explicit callers.
        if output.resolve().is_relative_to(root):
            raise ValueError('static analysis report must be outside reviewed project root')
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open('x', encoding='utf-8') as destination:
                destination.write(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        except OSError as exc:
            report['execution_status'] = 'incomplete'
            report.setdefault('limitations', []).append(f'Static analysis report persistence failed for {output}: {type(exc).__name__}: {exc}')
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', default='.')
    parser.add_argument('--scope', action='append')
    parser.add_argument('--output')
    parser.add_argument('--detail-output')
    parser.add_argument('--format', choices=('compact', 'detail'), default='compact')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--file')
    parser.add_argument('--function')
    parser.add_argument('--rule')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--offset', type=int)
    args = parser.parse_args()
    if args.report:
        cmd = [sys.executable, str(HELPER), '--report', str(args.report)]
        if args.format != 'compact':
            cmd.extend(['--format', args.format])
        if args.file:
            cmd.extend(['--file', args.file])
        if args.function:
            cmd.extend(['--function', args.function])
        if args.rule:
            cmd.extend(['--rule', args.rule])
        if args.limit is not None:
            cmd.extend(['--limit', str(args.limit)])
        if args.offset is not None:
            cmd.extend(['--offset', str(args.offset)])
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.stdout:
            print(res.stdout, end='')
        if res.stderr:
            print(res.stderr, end='', file=sys.stderr)
        return res.returncode
    report = run_quality_report(
        args.project_root,
        args.scope or ['.claude'],
        output_path=args.output,
        detail_output_path=args.detail_output,
        format=args.format,
        file=args.file,
        function=args.function,
        rule=args.rule,
        limit=args.limit,
        offset=args.offset,
    )
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    # Static diagnostics are advisory; existing verification gates keep their exit semantics.
    return 0



if __name__ == '__main__':
    raise SystemExit(main())
