"""Secure independent result persistence without replacing a primary failure."""
from __future__ import annotations

import json
from pathlib import Path
from claude_agy_teamwork.security import SecurityGuard


def secure_payload(value, workspace: Path):
    guard = SecurityGuard(str(workspace))
    def project(item):
        if isinstance(item, str):
            return guard.redact_secrets(item)
        if isinstance(item, dict):
            return {key: project(child) for key, child in item.items()}
        if isinstance(item, (list, tuple)):
            return [project(child) for child in item]
        return item
    return project(value)


class CompletionRecorder:
    """The existing outcome and diagnostics are independently attempted destinations."""
    def __init__(self, engine, evidence_root: Path, workspace: Path):
        self.engine = engine
        self.path = evidence_root / 'outcome.json'
        self.workspace = workspace
        self.errors = []

    def save(self, outcome):
        try:
            payload = secure_payload(outcome, self.workspace)
        except BaseException as exc:
            self.errors.append(exc)
            # Do not copy raw finish/output/error text into any fallback destination.
            payload = {key: value for key, value in outcome.items()
                       if key in ('task_id', 'round_number', 'conversation_id', 'execution_mode',
                                  'settled', 'candidate_digest', 'source_scope_digest', 'finish_observation')}
            payload['capability_cleanup_errors'] = ['cleanup diagnostic redaction unavailable'] * len(outcome.get('capability_cleanup_errors', ()))
            payload.update(finish=None, secure_persistence_error=type(exc).__name__,
                           missing_evidence=['finish projection and diagnostic text redaction unavailable'])
        try:
            self.engine._atomic_json(self.path, payload)
        except BaseException as exc:
            self.errors.append(exc)
            try:
                self.engine._append_diagnostic(outcome['task_id'],
                    'provider outcome persistence unavailable: ' + type(exc).__name__
                    + ('; preserved completion: ' + json.dumps(payload, ensure_ascii=False)
                       if payload.get('finish') is not None else ''))
            except BaseException:
                pass
        return payload
