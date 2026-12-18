"""Opt-in capability boundaries, independent of an installed DB service."""
import importlib.util
import pytest
from claude_agy_teamwork.cli import build_parser
from claude_agy_teamwork.local_db import LocalDBError, validate_sql, scrub_db_environment


def test_local_database_requires_explicit_write_and_interpreter():
    args = build_parser().parse_args(['init', '--task-id', 'fixture', '--local-db', 'fixture_db', '--local-db-python', '/opt/db/python'])
    assert args.local_db == 'fixture_db'
    assert args.local_db_write is False
    assert args.local_db_python == '/opt/db/python'


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
@pytest.mark.parametrize('sql', ['SELECT 1', 'WITH t AS (SELECT 2) SELECT * FROM t', 'SELECT \'update role x\''])
def test_readonly_allows_real_select_ast(sql):
    validate_sql(sql, write=False)


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
@pytest.mark.parametrize('sql', [
    'INSERT INTO t VALUES (1)', 'WITH t AS (DELETE FROM t RETURNING *) SELECT * FROM t',
    'SELECT 1; DROP TABLE t', 'COPY t TO PROGRAM \'echo x\'',
    'SELECT pg_read_file(\'/etc/passwd\')', 'SELECT set_config(\'role\', \'admin\', false)',
    'SELECT dblink_connect(\'host=elsewhere\')',
])
def test_readonly_denies_nested_mutation_and_host_admin_operations(sql):
    with pytest.raises(LocalDBError): validate_sql(sql, write=False)


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
@pytest.mark.parametrize('sql', ['CREATE ROLE admin SUPERUSER', 'SET ROLE admin', 'ALTER SYSTEM SET work_mem = \'8MB\'', 'CREATE EXTENSION dblink', 'COPY t FROM \'/tmp/x\'', 'CREATE FUNCTION x() RETURNS int LANGUAGE plpythonu AS \'return 1\''])
def test_write_capability_never_grants_administration(sql):
    with pytest.raises(LocalDBError): validate_sql(sql, write=True)


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
@pytest.mark.parametrize('sql', ['CREATE TABLE t (id int)', 'INSERT INTO t VALUES (1)', 'UPDATE t SET id=2', 'DELETE FROM t', 'ALTER TABLE t ADD COLUMN name text'])
def test_explicit_write_allows_ordinary_schema_and_data(sql):
    validate_sql(sql, write=True)


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
@pytest.mark.parametrize('sql', [
    'SELECT 1 OPERATOR(shadow.+) 2 AS result',
    'SELECT 1 ORDER BY 1 USING OPERATOR(shadow.<)',
    'SELECT 1::shadow.custom_type', 'SELECT 1::custom_type',
    'CREATE INDEX i ON t (value shadow.custom_ops)',
])
def test_explicit_custom_callback_syntax_is_rejected(sql):
    with pytest.raises(LocalDBError):
        validate_sql(sql, write=True)


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
@pytest.mark.parametrize('sql', [
    'SELECT 1 + 2, 1 OPERATOR(pg_catalog.+) 2',
    'SELECT 1 ORDER BY 1 USING <',
    'SELECT 1::integer, 1::text COLLATE "C", 1::numeric(10,2)',
    'CREATE TABLE t (id serial, created timestamp with time zone, value varchar(12), tags text[])',
    'CREATE INDEX i ON t (value pg_catalog.text_ops)',
])
def test_ordinary_builtin_callback_syntax_remains_supported(sql):
    validate_sql(sql, write=True)


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
def test_executed_ast_pins_types_and_opclasses_preserving_implicit_operators():
    from claude_agy_teamwork.local_db import _catalog_sql
    from pglast import parse_sql
    from pglast.visitors import Visitor
    seen = []
    class Names(Visitor):
        def visit_A_Expr(self, ancestors, node):
            if node.name: seen.append(tuple(part.sval for part in node.name))
        def visit_SortBy(self, ancestors, node):
            if node.useOp: seen.append(tuple(part.sval for part in node.useOp))
        def visit_TypeName(self, ancestors, node):
            seen.append(tuple(part.sval for part in node.names))
        def visit_IndexElem(self, ancestors, node):
            if node.opclass: seen.append(tuple(part.sval for part in node.opclass))
    for query in ['SELECT 1 + 2, 1::text ORDER BY 1 USING <', 'CREATE INDEX i ON t (value text_ops)']:
        validate_sql(query, write=True)
        Names()(parse_sql(_catalog_sql(query)))
    assert len(seen) == 4
    assert set(seen) == {('+',), ('pg_catalog', 'text'), ('<',), ('pg_catalog', 'text_ops')}


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
@pytest.mark.parametrize('sql', [
    "SELECT 'ordinary keyword OPERATOR(shadow.+)'::text",
    "SELECT 1 IN (1,2), 2 BETWEEN 1 AND 3, 'a' LIKE 'a', 1 = ANY(ARRAY[1,2])",
    "SELECT '{\"a\":1}'::jsonb ->> 'a', ARRAY[1,2]::integer[]",
    'CREATE TABLE t (id serial, value numeric(10,2), names text[])',
])
def test_catalog_rendering_preserves_parseable_ordinary_sql(sql):
    from claude_agy_teamwork.local_db import _catalog_sql
    rendered = _catalog_sql(sql)
    validate_sql(rendered, write=True)


def test_environment_scrub_preserves_unrelated_settings():
    env = {'PGPASSWORD': 'secret', 'DATABASE_URL': 'secret', 'SUPABASE_SERVICE_ROLE_KEY': 'secret', 'OTHER_DATABASE_URL': 'secret', 'PATH': '/bin', 'LANG': 'en_US.UTF-8'}
    assert scrub_db_environment(env) == {'PATH': '/bin', 'LANG': 'en_US.UTF-8'}


def test_application_catalog_connection_credentials_are_scrubbed():
    assert scrub_db_environment({'CATALOG_DB_HOST': 'localhost', 'CATALOG_DB_PORT': '5432', 'CATALOG_DB_NAME': 'catalog', 'CATALOG_DB_USER': 'user', 'CATALOG_DB_PASSWORD': 'synthetic', 'PATH': '/bin'}) == {'PATH': '/bin'}


@pytest.mark.skipif(importlib.util.find_spec('pglast') is None, reason='Optional local DB interpreter dependency')
def test_transaction_wrappers_preserve_driver_atomicity_and_unicode_boundaries():
    queries, rollback = validate_sql("BEGIN; INSERT INTO t VALUES ('한국'); SELECT 2; ROLLBACK", write=True)
    assert rollback is True
    assert queries == [" INSERT INTO t VALUES ('한국')", ' SELECT 2']
    with pytest.raises(LocalDBError): validate_sql('BEGIN; INSERT INTO t VALUES (1)', write=True)


def test_preexisting_user_plugin_is_preserved_without_partial_setup(tmp_path, monkeypatch):
    import sys
    from claude_agy_teamwork import local_db
    from pathlib import Path
    options = local_db.validate_options('fixture', False, sys.executable)
    monkeypatch.setattr(local_db, '_native_compatibility', lambda *args: None)
    monkeypatch.setattr(local_db, '_runtime_roots', lambda _: {str(tmp_path / 'runtime')})
    monkeypatch.setattr(local_db.sys, 'platform', 'darwin')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    workspace = tmp_path / 'task' / 'workspace'; workspace.mkdir(parents=True)
    controls = workspace.parent / 'controls'
    plugin = controls / '.agents' / 'plugins' / 'mpdb'; plugin.mkdir(parents=True)
    marker = plugin / 'user.json'; marker.write_text('user data')
    with pytest.raises(LocalDBError, match='Existing plugin'):
        with local_db.provision(options, task_dir=workspace.parent, workspace=workspace, controls=controls): pass
    assert marker.read_text() == 'user data'
    assert not (workspace.parent / 'local-db-private').exists()


def test_failed_db_setup_cleans_private_state_and_restores_owned_project(tmp_path, monkeypatch):
    import sys, json
    from types import SimpleNamespace
    from pathlib import Path
    from claude_agy_teamwork import local_db
    options = local_db.validate_options('fixture', False, sys.executable)
    monkeypatch.setattr(local_db, '_native_compatibility', lambda *args: None)
    monkeypatch.setattr(local_db, '_runtime_roots', lambda _: {str(tmp_path / 'runtime')})
    monkeypatch.setattr(local_db.sys, 'platform', 'darwin')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    monkeypatch.setattr(local_db.subprocess, 'run', lambda *args, **kwargs: SimpleNamespace(returncode=1))
    workspace = tmp_path / 'task' / 'workspace'; workspace.mkdir(parents=True)
    controls = workspace.parent / 'controls'
    project = Path.home() / '.gemini/config/projects' / (options['project_id'] + '.json'); project.parent.mkdir(parents=True)
    original = json.dumps({'id': options['project_id'], 'projectResources': {'resources': [{'folderUri': workspace.resolve().as_uri()}]}, 'user_field': 1}).encode(); project.write_bytes(original)
    with pytest.raises(LocalDBError, match='least privilege'):
        with local_db.provision(options, task_dir=workspace.parent, workspace=workspace, controls=controls): pass
    assert project.read_bytes() == original
    assert not (workspace.parent / 'local-db-private').exists()
    assert not (controls / '.agents/plugins/mpdb').exists()


def test_db_policy_preserves_private_denials_with_sdk_grants(tmp_path, monkeypatch):
    import json, sys
    from pathlib import Path
    from types import SimpleNamespace
    from claude_agy_teamwork import local_db
    options = local_db.validate_options('fixture', False, sys.executable)
    monkeypatch.setattr(local_db, '_native_compatibility', lambda *args: None)
    monkeypatch.setattr(local_db, '_runtime_roots', lambda _: {str(tmp_path / 'runtime')})
    monkeypatch.setattr(local_db.sys, 'platform', 'darwin')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    monkeypatch.setattr(local_db.subprocess, 'run', lambda *args, **kwargs: SimpleNamespace(returncode=0))
    workspace = tmp_path / 'task/workspace'
    workspace.mkdir(parents=True)
    controls = workspace.parent / 'controls'
    with local_db.provision(options, task_dir=workspace.parent, workspace=workspace,
                            controls=controls, extra_allow=('read_file(/trusted/sdk)', 'write_file(/trusted/sdk/bin/cache)')):
        project = Path.home() / '.gemini/config/projects' / (options['project_id'] + '.json')
        policy = json.loads(project.read_text())['permissionGrants']['permissionGrants']
        assert policy['allow'] == ['read_file(/trusted/sdk)', 'write_file(/trusted/sdk/bin/cache)']
        assert f'read_file({workspace.parent / "local-db-private"})' in policy['deny']
        assert f'write_file({workspace.parent / "local-db-private"})' in policy['deny']


def test_db_native_parser_check_ignores_candidate_agy_on_path(tmp_path, monkeypatch):
    import os, shutil
    from pathlib import Path
    from claude_agy_teamwork.local_db import _native_compatibility
    workspace = tmp_path / 'task/workspace'
    candidate_bin = workspace / 'bin'
    candidate_bin.mkdir(parents=True)
    marker = tmp_path / 'candidate-agy-ran'
    fake = candidate_bin / 'agy'
    fake.write_text('#!/bin/sh\ntouch ' + str(marker) + '\nexit 0\n')
    fake.chmod(0o755)
    host_agy = shutil.which('agy')
    if host_agy is None:
        pytest.skip('Agy executable unavailable')
    monkeypatch.setenv('PATH', os.pathsep.join((str(candidate_bin), str(Path(host_agy).parent))))
    _native_compatibility('00000000-0000-4000-8000-000000000001', tmp_path / 'controls', workspace)
    assert not marker.exists()


@pytest.mark.skipif(importlib.util.find_spec('psycopg') is None, reason='Optional local DB interpreter dependency')
def test_parameter_caps_reject_before_opening_any_connection():
    from claude_agy_teamwork.local_db import execute_query
    with pytest.raises(LocalDBError, match='byte cap'):
        execute_query({}, 'SELECT %s', ['x' * 65536])
    with pytest.raises(LocalDBError, match='finite JSON'):
        execute_query({}, 'SELECT %s', [float('nan')])


def test_db_cleanup_waits_for_postkill_stop_observation(tmp_path, monkeypatch):
    import json
    import os
    import signal
    import subprocess
    import sys
    from claude_agy_teamwork import local_db, execution_unit
    original_observer = execution_unit.PosixProcessObserver
    process = subprocess.Popen([sys.executable, '-c',
        'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); print("ready",flush=True); time.sleep(60)'],
        stdout=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == 'ready'
        identity = original_observer().identity_for_pid(process.pid)
        assert identity is not None
        private = tmp_path / 'local-db-private'; private.mkdir()
        record = private / 'server-fixture.json'; record.write_text(json.dumps(identity.to_dict()))
        killed = []
        original_kill = os.kill
        def kill(pid, number):
            original_kill(pid, number)
            if pid == process.pid and number == signal.SIGKILL:
                process.wait(timeout=60)
                killed.append(pid)
        class DelayedStop:
            stale_reads = 0
            def identity_for_pid(self, pid):
                if killed and pid == process.pid and self.stale_reads < 2:
                    self.stale_reads += 1
                    return identity
                return original_observer().identity_for_pid(pid)
        monkeypatch.setattr(local_db.os, 'kill', kill)
        monkeypatch.setattr(execution_unit, 'PosixProcessObserver', DelayedStop)
        local_db._stop_servers(private)
        assert process.poll() is not None and not record.exists()
        assert killed == [process.pid]
    finally:
        if process.poll() is None: process.kill(); process.wait()
        process.stdout.close()


def test_db_cleanup_preserves_body_error_and_attempts_project_restore_after_stop_fault(tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    from types import SimpleNamespace
    from claude_agy_teamwork import local_db
    options = local_db.validate_options('fixture', False, sys.executable)
    monkeypatch.setattr(local_db, '_native_compatibility', lambda *args: None)
    monkeypatch.setattr(local_db, '_runtime_roots', lambda _: {str(tmp_path / 'runtime')})
    monkeypatch.setattr(local_db.sys, 'platform', 'darwin')
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    monkeypatch.setattr(local_db.subprocess, 'run', lambda *args, **kwargs: SimpleNamespace(returncode=0))
    workspace = tmp_path / 'task/workspace'; workspace.mkdir(parents=True)
    controls = workspace.parent / 'controls'
    attempts = []
    def failed_stop(private):
        attempts.append('stop'); raise local_db.LocalDBError('stop observation failed')
    monkeypatch.setattr(local_db, '_stop_servers', failed_stop)
    original_unlink = Path.unlink
    def failed_restore(path, *args, **kwargs):
        if path.parent == Path.home() / '.gemini/config/projects':
            attempts.append('project'); raise OSError('project restore failed')
        return original_unlink(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', failed_restore)
    primary = RuntimeError('original provider body failure')
    with pytest.raises(RuntimeError, match='original provider body failure') as error:
        with local_db.provision(options, task_dir=workspace.parent, workspace=workspace, controls=controls):
            raise primary
    assert error.value is primary and attempts == ['stop', 'project']
    assert len(primary.capability_cleanup_errors) == 2
    assert not (workspace.parent / 'local-db-private/connection.json').exists()
    assert not (controls / '.agents/plugins/mpdb').exists()


def test_db_cleanup_exit_before_term_signal_is_resolved_stop(tmp_path, monkeypatch):
    import json, os, signal, subprocess, sys
    from claude_agy_teamwork import local_db
    from claude_agy_teamwork.execution_unit import PosixProcessObserver
    process = subprocess.Popen([sys.executable, '-c', 'import time; print("ready",flush=True); time.sleep(60)'], stdout=subprocess.PIPE, text=True)
    original_kill = os.kill
    try:
        assert process.stdout.readline().strip() == 'ready'
        identity = PosixProcessObserver().identity_for_pid(process.pid)
        private = tmp_path / 'private'; private.mkdir()
        record = private / 'server-own.json'; record.write_text(json.dumps(identity.to_dict()))
        def exited(pid, number):
            if pid == process.pid and number == signal.SIGTERM:
                original_kill(pid, signal.SIGKILL); process.wait()
                raise ProcessLookupError('own server exited before signal')
            original_kill(pid, number)
        monkeypatch.setattr(local_db.os, 'kill', exited)
        local_db._stop_servers(private)
        assert not record.exists() and process.poll() is not None
    finally:
        if process.poll() is None: process.kill(); process.wait()
        process.stdout.close()
