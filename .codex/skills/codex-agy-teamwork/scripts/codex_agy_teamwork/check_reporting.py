"""Lossless review-facing check output; persisted evidence is never changed."""
from __future__ import annotations

import json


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


def project_check(record, evidence_path):
    return {**record, 'stdout': compact_output(record['stdout']),
        'stderr': compact_output(record['stderr']), 'evidence_path': str(evidence_path)}
