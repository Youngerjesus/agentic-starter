"""Independent capability teardown and observation of task-owned active grants."""
from __future__ import annotations

import contextlib
import json
from pathlib import Path


class CapabilitySession:
    """Keep the provider's primary failure while independently revoking each grant."""
    def __init__(self, on_cleanup=None):
        self.on_cleanup = on_cleanup
        self.stack = contextlib.ExitStack()
        self.errors = []

    def __enter__(self):
        return self

    def enter_context(self, context):
        value = context.__enter__()
        def revoke(kind, error, traceback):
            try:
                return context.__exit__(kind, error, traceback)
            except BaseException as exc:
                errors = getattr(exc, 'capability_cleanup_errors', (exc,))
                self.errors.extend(errors)
                return False
        self.stack.push(revoke)
        return value

    def __exit__(self, kind, error, traceback):
        try:
            return self.stack.__exit__(kind, error, traceback)
        finally:
            if error is not None and self.errors:
                error.capability_cleanup_errors = tuple(self.errors)
            if self.on_cleanup is not None:
                try:
                    self.on_cleanup(error, self.errors)
                except BaseException as exc:
                    self.errors.append(exc)


def active_capabilities(config: dict, task_dir: Path) -> tuple[str, ...]:
    """Residual caches are harmless; reachable launchers, DB servers and grants are not."""
    active = []
    options = config.get('local_db')
    sdk = config.get('flutter_sdk')
    if options:
        plugin = task_dir / 'controls/.agents/plugins/mpdb/mcp_config.json'
        if plugin.exists():
            try:
                binding = json.loads(plugin.read_text()).get('mcpServers', {}).get('db')
                private = task_dir / 'local-db-private'
                expected = {'command': options['interpreter'], 'args': ['-I', str(private / 'server.py'), str(private / 'connection.json')], 'env': {}}
                if binding == expected and (private / 'server.py').is_file() and (private / 'connection.json').is_file():
                    active.append('local DB plugin connection remains')
            except Exception:
                active.append('local DB plugin connection observation unavailable')
        from claude_agy_teamwork.execution_unit import PosixProcessObserver, ProcessIdentity
        observer = PosixProcessObserver()
        for path in (task_dir / 'local-db-private').glob('server-*.json'):
            try:
                identity = ProcessIdentity.from_dict(json.loads(path.read_text()))
                if observer.identity_for_pid(identity.pid) == identity:
                    active.append('local DB server remains')
            except Exception:
                active.append('local DB server stop observation unavailable')
    if sdk:
        import os
        for name in ('flutter', 'dart'):
            launcher = task_dir / 'controls/flutter-sdk-bin' / name
            if launcher.is_file() and os.access(launcher, os.X_OK):
                active.append('Flutter SDK launcher connection remains')
                break
    project_id = options.get('project_id') if options else None
    # SDK's task project id is deterministically derived by its provisioner.
    if sdk and project_id is None:
        import uuid
        project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"claude-agy-flutter:{config['task_id']}:{task_dir / 'workspace'}"))
    if project_id:
        project = Path.home() / '.gemini/config/projects' / (project_id + '.json')
        if project.exists():
            try:
                grants = json.loads(project.read_text()).get('permissionGrants', {}).get('permissionGrants', {})
                if sdk:
                    runtime = task_dir / 'flutter-sdk-runtime'
                    expanded = {f'read_file({runtime})', f'write_file({runtime / "bin/cache"})'}
                    if expanded.intersection(grants.get('allow', [])):
                        active.append('task project expanded SDK permission connection remains')
            except Exception:
                active.append('task project permission observation unavailable')
    return tuple(active)


def independent_cleanup(actions, primary=None):
    """Attempt every owned revocation and keep an existing body error first."""
    failures = []
    for action in actions:
        try:
            action()
        except BaseException as exc:
            failures.append(exc)
    if failures:
        retained = primary if primary is not None else failures[0]
        retained.capability_cleanup_errors = tuple(failures)
        if primary is None:
            raise retained
