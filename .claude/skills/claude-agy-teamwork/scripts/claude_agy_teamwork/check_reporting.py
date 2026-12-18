"""Review-facing check output: bounded inline excerpt; full output stays in persisted evidence."""
from __future__ import annotations

import json

EXCERPT_MAX_LINES = 200
EXCERPT_MAX_BYTES = 16 * 1024


def compact_output(text: str):
    """Aggregate adjacent exact lines only, retaining their original endings/order."""
    runs = []
    for line in text.splitlines(keepends=True):
        if runs and runs[-1]['text'] == line:
            runs[-1]['count'] += 1
        else:
            runs.append({'text': line, 'count': 1})
    if not any(run['count'] > 1 for run in runs):
        return text
    compact = {'format': 'exact-line-runs', 'runs': runs}
    # Match the actual CLI serialization, including escaping and indentation.
    size = lambda value: len(json.dumps(value, sort_keys=True, indent=2).encode('utf-8'))
    return compact if size(compact) < size(text) else text


def bounded_output(text: str):
    """Inline text when small; otherwise a labelled tail excerpt (<=200 lines and <=16 KB)."""
    lines = text.splitlines(keepends=True)
    raw = text.encode('utf-8')
    if len(lines) <= EXCERPT_MAX_LINES and len(raw) <= EXCERPT_MAX_BYTES:
        return compact_output(text)
    tail = ''.join(lines[-EXCERPT_MAX_LINES:]).encode('utf-8')[-EXCERPT_MAX_BYTES:]
    return {'format': 'tail-excerpt', 'excerpt': tail.decode('utf-8', errors='ignore'),
        'total_bytes': len(raw), 'total_lines': len(lines), 'truncated': True,
        'note': 'tail only; full output is in evidence_path or via the check-detail command'}


def project_check(record, evidence_path, *, full_output=False):
    """full_output=True is the lossless check-detail projection; default is bounded for model prompts."""
    render = compact_output if full_output else bounded_output
    return {**record, 'stdout': render(record['stdout']),
        'stderr': render(record['stderr']), 'evidence_path': str(evidence_path)}
