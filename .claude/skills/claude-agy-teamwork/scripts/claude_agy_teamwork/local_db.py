"""Opt-in, named PostgreSQL capability. The stdio server runs only this host copy.

Optional DB dependencies are imported only by the configured host interpreter.
No candidate code, subprocess, interpreter command or arbitrary connection is a tool.
"""
from __future__ import annotations
import contextlib
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path


class LocalDBError(ValueError):
    pass


MAX_SQL_BYTES = 65536
MAX_RESULT_BYTES = 65536
MAX_ROWS = 200
MAX_STATEMENTS = 8
SAFE_FUNCTIONS = frozenset('count sum avg min max coalesce nullif greatest least lower upper length char_length substring trim btrim ltrim rtrim concat concat_ws replace round abs ceil ceiling floor trunc now current_timestamp date_trunc extract to_char to_date to_timestamp json_agg jsonb_agg json_build_object jsonb_build_object json_array_length jsonb_array_length jsonb_extract_path jsonb_extract_path_text array_agg array_length unnest generate_series row_number rank dense_rank lag lead first_value last_value current_database current_user version gen_random_uuid string_agg bool_or bool_and jsonb_typeof json_typeof jsonb_array_elements jsonb_array_elements_text jsonb_each jsonb_each_text jsonb_object_agg array_remove array_append cardinality to_regclass pg_get_constraintdef pg_get_expr encode decode md5'.split())
WRITE_STATEMENTS = frozenset(('InsertStmt', 'UpdateStmt', 'DeleteStmt', 'CreateStmt', 'AlterTableStmt', 'IndexStmt', 'CreateSchemaStmt', 'DropStmt', 'TruncateStmt'))
BUILTIN_TYPES = frozenset('bool boolean int2 int4 int8 smallint integer bigint real float4 float8 double precision numeric decimal money char bpchar varchar text bytea bit varbit date time timetz timestamp timestamptz interval json jsonb jsonpath uuid xml inet cidr macaddr macaddr8 point line lseg box path polygon circle tsvector tsquery oid regclass regcollation regconfig regdictionary regnamespace regoper regoperator regproc regprocedure regrole regtype name record int2vector oidvector pg_lsn xid xid8 cid tid int4range int8range numrange tsrange tstzrange daterange int4multirange int8multirange nummultirange tsmultirange tstzmultirange datemultirange serial smallserial bigserial serial2 serial4 serial8'.split())
SERIAL_TYPES = frozenset(('serial', 'smallserial', 'bigserial', 'serial2', 'serial4', 'serial8'))


def _catalog_name(parts):
    names = [part.get('String', {}).get('sval', '') for part in parts]
    if not names or len(names) > 2 or (len(names) == 2 and names[0] != 'pg_catalog'):
        raise LocalDBError('Explicit callback must use a PostgreSQL builtin')
    return names[-1]


def validate_sql(sql: str, *, write: bool) -> tuple[list[str], bool]:
    if not isinstance(sql, str) or not sql.strip() or len(sql.encode()) > MAX_SQL_BYTES:
        raise LocalDBError('SQL is empty or exceeds the query cap')
    try:
        from pglast.parser import parse_sql_json
        parsed = json.loads(parse_sql_json(sql))
    except ImportError as exc:
        raise LocalDBError('Configured DB interpreter requires pglast') from exc
    except Exception as exc:
        raise LocalDBError('Invalid PostgreSQL SQL') from exc
    statements = parsed.get('stmts', [])
    if not statements or len(statements) > MAX_STATEMENTS:
        raise LocalDBError('SQL statement cap exceeded')

    def inspect(node):
        if isinstance(node, list):
            for child in node: inspect(child)
        elif isinstance(node, dict):
            for name, value in node.items():
                if name[:1].isupper() and name.endswith('Stmt'):
                    if name == 'SelectStmt':
                        if value.get('intoClause'):
                            raise LocalDBError('SELECT INTO is not supported')
                    elif name == 'TransactionStmt':
                        if value.get('kind') not in ('TRANS_STMT_BEGIN', 'TRANS_STMT_COMMIT', 'TRANS_STMT_ROLLBACK') or value.get('options'):
                            raise LocalDBError('Only ordinary BEGIN/COMMIT/ROLLBACK are supported')
                    elif not write or name not in WRITE_STATEMENTS:
                        raise LocalDBError('Statement is outside the named DB capability')
                    if name == 'DropStmt' and value.get('removeType') not in ('OBJECT_TABLE', 'OBJECT_INDEX', 'OBJECT_SCHEMA'):
                        raise LocalDBError('Only table/index/schema drops are supported')
                if name == 'FuncCall':
                    parts = [part.get('String', {}).get('sval', '') for part in value.get('funcname', [])]
                    if not parts or len(parts) > 2 or (len(parts) == 2 and parts[0] != 'pg_catalog') or parts[-1].lower() not in SAFE_FUNCTIONS:
                        raise LocalDBError('Function is outside the DB-only capability')
                if name == 'A_Expr' and value.get('name'):
                    _catalog_name(value['name'])
                if name == 'SortBy' and value.get('useOp'):
                    _catalog_name(value['useOp'])
                if name == 'IndexElem' and value.get('opclass'):
                    _catalog_name(value['opclass'])
                # parse_sql_json represents TypeName as an unwrapped field.
                if name == 'typeName' and _catalog_name(value.get('names', [])) not in BUILTIN_TYPES:
                    raise LocalDBError('Explicit custom types are outside the DB-only capability')
                inspect(value)
    inspect(parsed)
    transaction_nodes = [(i, entry['stmt']['TransactionStmt']['kind']) for i, entry in enumerate(statements) if 'TransactionStmt' in entry['stmt']]
    rollback = False
    selected = statements
    if transaction_nodes:
        if len(statements) < 3 or transaction_nodes not in (
            [(0, 'TRANS_STMT_BEGIN'), (len(statements)-1, 'TRANS_STMT_COMMIT')],
            [(0, 'TRANS_STMT_BEGIN'), (len(statements)-1, 'TRANS_STMT_ROLLBACK')],
        ):
            raise LocalDBError('Explicit transactions require one BEGIN and final COMMIT or ROLLBACK')
        rollback = transaction_nodes[-1][1] == 'TRANS_STMT_ROLLBACK'
        selected = statements[1:-1]
    encoded = sql.encode()
    queries = []
    for entry in selected:
        start = entry.get('stmt_location', 0)
        size = entry.get('stmt_len', 0)
        queries.append(encoded[start:start+size if size else None].decode())
    return queries, rollback


def _catalog_sql(query):
    """Pin functions, builtin types and selected opclasses to pg_catalog.

    Operators retain their ordinary AST semantics after custom schemas are
    rejected; implicit dispatch follows the trusted database/role boundary.
    """
    from pglast import ast, parse_sql
    from pglast.visitors import Visitor
    from pglast.stream import RawStream
    def qualified(parts):
        return (ast.String(sval='pg_catalog'), parts[-1])
    class CatalogCallbacks(Visitor):
        def visit_FuncCall(self, ancestors, node):
            node.funcname = qualified(node.funcname)
        def visit_IndexElem(self, ancestors, node):
            if node.opclass: node.opclass = qualified(node.opclass)
        def visit_TypeName(self, ancestors, node):
            # PostgreSQL's serial column shorthand is expanded by CREATE TABLE,
            # and is deliberately not schema-qualified like an actual type.
            if node.names and node.names[-1].sval not in SERIAL_TYPES:
                node.names = qualified(node.names)
    return RawStream()(CatalogCallbacks()(parse_sql(query)))


def scrub_db_environment(environment: dict[str, str]) -> dict[str, str]:
    # No DB/service credentials are inherited by Agy or its children. Host MCP
    # receives connection parameters exclusively through its private config.
    return {key: value for key, value in environment.items()
            if not (key.upper().startswith(('PG', 'SUPABASE_', 'POSTGRES_'))
                    or 'DATABASE' in key.upper() or '_DB_' in key.upper() or key.upper() in ('DB_PASSWORD', 'DB_USER', 'DB_HOST', 'DB_PORT', 'DB_NAME', 'DB_URL'))}


def execute_query(config: dict, sql: str, params=None) -> dict:
    import psycopg
    if not isinstance(sql, str) or len(sql.encode()) > MAX_SQL_BYTES:
        raise LocalDBError('Query exceeds the byte cap')
    if params is not None and not isinstance(params, (list, dict)):
        raise LocalDBError('Parameters must be an array or named object')
    try:
        encoded_params = json.dumps(params, allow_nan=False).encode()
    except (TypeError, ValueError) as exc:
        raise LocalDBError('Parameters must contain finite JSON values') from exc
    if len(encoded_params) > MAX_SQL_BYTES:
        raise LocalDBError('Parameters exceed the byte cap')
    connection = dict(config['connection'])
    if connection.get('host') not in ('127.0.0.1', 'localhost', '::1') or connection.get('dbname') != config['database']:
        raise LocalDBError('Only the configured named local DB is permitted')
    with psycopg.connect(**connection, connect_timeout=3, options='-c statement_timeout=5000 -c lock_timeout=1000 -c idle_in_transaction_session_timeout=5000') as conn:
        conn.read_only = not config['write']
        try:
            bound_sql = psycopg.ClientCursor(conn).mogrify(sql, params) if params is not None else sql
        except psycopg.Error as exc:
            raise LocalDBError('Parameters do not match SQL placeholders') from exc
        queries, rollback = validate_sql(bound_sql, write=config['write'])
        queries = [_catalog_sql(query) for query in queries]
        with conn.cursor() as cursor:
            cursor.execute('SET search_path TO pg_catalog,public')
            cursor.execute("SELECT pg_catalog.current_database(), r.rolsuper, r.rolcreatedb, r.rolcreaterole, r.rolreplication, r.rolbypassrls FROM pg_catalog.pg_roles r WHERE r.rolname=current_user")
            row = cursor.fetchone()
            if not row or row[0] != config['database'] or any(row[1:]):
                raise LocalDBError('DB capability requires a non-administrative role')
            cursor.execute("SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname NOT IN (current_user,'pg_database_owner') AND pg_catalog.pg_has_role(current_user,r.oid,'MEMBER'))")
            if cursor.fetchone()[0]:
                raise LocalDBError('DB capability role must not inherit other roles')
            cursor.execute("SET statement_timeout='5000ms'")
            cursor.execute("SET lock_timeout='1000ms'")
            cursor.execute("SET idle_in_transaction_session_timeout='5000ms'")
            # Every tool call is atomic. SQL BEGIN/COMMIT wrappers are validated
            # then executed through this driver-owned transaction; an incomplete
            # wrapper is rejected before writes, and errors/size caps roll back.
            results = []
            for query in queries:
                cursor.execute(query, prepare=False)
                result = {'row_count': cursor.rowcount}
                if cursor.description:
                    rows = cursor.fetchmany(MAX_ROWS + 1)
                    result.update(columns=[item.name for item in cursor.description], rows=rows[:MAX_ROWS], truncated=len(rows) > MAX_ROWS)
                results.append(result)
            output = {'database': config['database'], 'read_only': not config['write'], 'rolled_back': rollback, 'results': results}
            encoded = json.dumps(output, default=str)
            if len(encoded.encode()) > MAX_RESULT_BYTES:
                raise LocalDBError('Result exceeds the byte cap; narrow your query')
            if rollback: conn.rollback()
            return json.loads(encoded)


def serve(config_path: Path) -> None:
    # Register exact OS start identity; host cleanup never signals reused PIDs.
    started = subprocess.check_output(['/bin/ps', '-p', str(os.getpid()), '-o', 'lstart='], text=True).strip()
    _private_json(config_path.parent / ('server-' + str(os.getpid()) + '.json'), {'pid': os.getpid(), 'os_start_identity': started})
    config = json.loads(config_path.read_text())
    config.pop('connection')  # Do not retain credentials across requests.
    def send(identifier, result):
        print(json.dumps({'jsonrpc': '2.0', 'id': identifier, 'result': result}), flush=True)
    for line in sys.stdin:
        if len(line.encode()) > MAX_SQL_BYTES * 2:
            continue
        try:
            request = json.loads(line)
            identifier = request.get('id')
            if identifier is None: continue
            method = request.get('method')
            if method == 'initialize':
                send(identifier, {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'mpdb', 'version': '1'}})
            elif method == 'ping': send(identifier, {})
            elif method == 'tools/list':
                send(identifier, {'tools': [{'name': 'query', 'description': 'Execute bounded SQL against the one authorized local database ' + config['database'] + (' (writes explicitly enabled).' if config['write'] else ' (read only).'), 'inputSchema': {'type': 'object', 'properties': {'sql': {'type': 'string', 'maxLength': MAX_SQL_BYTES}, 'params': {'oneOf': [{'type': 'array'}, {'type': 'object'}]}}, 'required': ['sql'], 'additionalProperties': False}}]})
            elif method == 'tools/call':
                params = request.get('params', {}); args = params.get('arguments', {})
                if params.get('name') != 'query' or not isinstance(args, dict) or 'sql' not in args or not set(args) <= {'sql', 'params'}:
                    raise LocalDBError('Only query(sql, optional params) is supported')
                output = execute_query(json.loads(config_path.read_text()), args['sql'], args.get('params'))
                send(identifier, {'content': [{'type': 'text', 'text': json.dumps(output)}]})
            else:
                print(json.dumps({'jsonrpc': '2.0', 'id': identifier, 'error': {'code': -32601, 'message': 'Unsupported method'}}), flush=True)
        except Exception as exc:
            # PostgreSQL errors can include credentials, SQL literals or paths.
            if 'identifier' in locals() and identifier is not None:
                send(identifier, {'isError': True, 'content': [{'type': 'text', 'text': str(exc) if isinstance(exc, LocalDBError) else 'DB query failed: ' + type(exc).__name__}]})




def validate_options(database, write=False, interpreter=None):
    if type(write) is not bool:
        raise LocalDBError('DB access mode must be an explicit boolean')
    if database is None:
        if write or interpreter is not None:
            raise LocalDBError('DB write/interpreter options require --local-db')
        return None
    if not isinstance(database, str) or not database.strip() or '\x00' in database or type(write) is not bool:
        raise LocalDBError('Named DB and explicit boolean access mode required')
    if not interpreter or not Path(interpreter).is_absolute() or not Path(interpreter).is_file():
        raise LocalDBError('An existing absolute --local-db-python is required')
    return {'database': database, 'write': write, 'interpreter': str(Path(interpreter)), 'project_id': str(uuid.uuid4())}


def _private_json(path, value):
    if path.is_symlink(): raise LocalDBError('Private DB path may not be a symlink')
    path.write_text(json.dumps(value))
    path.chmod(0o600)


def _native_compatibility(project_id, controls, workspace):
    from claude_agy_teamwork.flutter_sdk import _trusted_host_path, trusted_host_executable, FlutterSDKError
    host_path = _trusted_host_path(Path(workspace).resolve())
    try:
        executable = trusted_host_executable('agy', workspace)
    except FlutterSDKError as exc:
        raise LocalDBError('Agy is unavailable for local DB capability') from exc
    # Exercise native flag parsing without opening a model turn. Unsupported
    # flags fail before --help. This is a structural guard, not a safety verdict
    # for future native releases; direct isolation must be rechecked on upgrades.
    # stdin a closed pipe in a session of its own, never the caller's stdin (/dev/null under an agent shell): agy takes a
    # character device for a terminal and answers a lost login with a browser login (scripts/agy_login, 2026-12-02).
    stdin_read, stdin_write = os.pipe()
    os.close(stdin_write)
    try:
        result = subprocess.run([executable, '--project=' + project_id, '--add-dir=' + str(controls), '--sandbox', '--mode=plan', '--output-format=stream-json', '--disable-slash-commands', '--print-timeout=1s', '--help'], stdin=stdin_read, capture_output=True, timeout=20, start_new_session=True, env={**os.environ, 'PATH': host_path})
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise LocalDBError('Agy capability format unavailable; verify native plugin/project-policy support') from exc
    finally:
        os.close(stdin_read)
    if result.returncode != 0:
        raise LocalDBError('Unsupported Agy flags; verify native plugin/project-policy support before local DB use')


def _runtime_roots(interpreter):
    probe = 'import json,sys,psycopg,pglast; from pathlib import Path; print(json.dumps([sys.base_prefix,sys.prefix,str(Path(psycopg.__file__).parent.parent),str(Path(pglast.__file__).parent.parent)]))'
    try:
        output = subprocess.run([interpreter, '-I', '-c', probe], check=True, capture_output=True, text=True, timeout=10)
        roots = json.loads(output.stdout)
    except Exception as exc:
        raise LocalDBError('DB interpreter/dependencies unavailable') from exc
    if not isinstance(roots, list) or not roots or any(not isinstance(p, str) or not Path(p).is_absolute() for p in roots):
        raise LocalDBError('DB runtime paths are invalid')
    return set(roots) | {str(Path(p).resolve()) for p in roots} | {str(Path(interpreter)), str(Path(interpreter).resolve())}


def _stop_servers(private):
    import signal
    import time
    from claude_agy_teamwork.execution_unit import PosixProcessObserver, ProcessIdentity
    for path in private.glob('server-*.json'):
        identity = ProcessIdentity.from_dict(json.loads(path.read_text()))
        observer = PosixProcessObserver()
        if observer.identity_for_pid(identity.pid) == identity:
            try:
                os.kill(identity.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and observer.identity_for_pid(identity.pid) == identity:
                time.sleep(0.05)
            if observer.identity_for_pid(identity.pid) == identity:
                try:
                    os.kill(identity.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline and observer.identity_for_pid(identity.pid) == identity:
                    time.sleep(0.05)
            if observer.identity_for_pid(identity.pid) == identity:
                raise LocalDBError('DB server cleanup could not prove process exit')
        path.unlink()


@contextlib.contextmanager
def provision(options, *, task_dir, workspace, controls, extra_allow=()):
    """Only task-local plugin/project state is installed and restored.

    Tested native policy support is Darwin's sandbox and exact file deny rules.
    Unknown platforms fail closed; configured runtime roots never overlap work.
    """
    if sys.platform != 'darwin':
        raise LocalDBError('Local DB isolation is supported only on verified Darwin Agy installations')
    if not isinstance(options, dict) or set(options) != {'database', 'write', 'interpreter', 'project_id'}:
        raise LocalDBError('Local DB configuration is malformed')
    validated = validate_options(options['database'], options['write'], options['interpreter'])
    if validated is None:
        raise LocalDBError('Missing local database configuration')
    try: uuid.UUID(options['project_id'])
    except (ValueError, TypeError, AttributeError) as exc: raise LocalDBError('Invalid task-owned project identity') from exc
    task_dir, workspace, controls = map(lambda p: Path(p).resolve(), (task_dir, workspace, controls))
    private = task_dir / 'local-db-private'
    plugin = controls / '.agents' / 'plugins' / 'mpdb'
    project = Path.home() / '.gemini' / 'config' / 'projects' / (options['project_id'] + '.json')
    for path, base in ((private, task_dir), (plugin, controls), (project, Path.home())):
        for component in (path, *path.parents):
            if component.is_symlink(): raise LocalDBError('DB capability boundary may not be a symlink')
            if component == base: break
    _native_compatibility(options['project_id'], controls, workspace)
    roots = _runtime_roots(options['interpreter'])
    for root in roots:
        resolved = Path(root).resolve()
        if resolved == workspace or resolved in workspace.parents or workspace in resolved.parents:
            raise LocalDBError('Host DB runtime must be outside the candidate workspace')
    executor = private / 'server.py'
    config_path = private / 'connection.json'
    plugin_config = plugin / 'mcp_config.json'
    expected_plugin = {'mcpServers': {'db': {'command': options['interpreter'], 'args': ['-I', str(executor), str(config_path)], 'env': {}}}}
    if plugin.exists():
        if not plugin.is_dir() or any(p.is_symlink() for p in plugin.iterdir()) or {p.name for p in plugin.iterdir()} != {'plugin.json', 'mcp_config.json'}:
            raise LocalDBError('Existing plugin is not this task DB capability')
        if json.loads((plugin / 'plugin.json').read_text()) != {'name': 'mpdb'} or json.loads(plugin_config.read_text()) != expected_plugin:
            raise LocalDBError('Existing plugin is user owned or changed')
    original_project = project.read_bytes() if project.exists() else None
    if original_project is not None:
        existing = json.loads(original_project)
        if existing.get('id') != options['project_id'] or existing.get('projectResources') != {'resources': [{'folderUri': workspace.as_uri()}]}:
            raise LocalDBError('Task native project conflicts with existing user project')
    denied = []
    for p in (private, config_path, executor, plugin, plugin_config, plugin / 'plugin.json', project, task_dir / 'task.json'):
        for alias in {str(p), str(p.resolve())}:
            denied.extend([f'read_file({alias})', f'write_file({alias})'])
    for root in roots:
        denied.append(f'write_file({root})')
    created_private = created_plugin = changed_project = False
    try:
        if private.exists():
            _stop_servers(private)
            shutil.rmtree(private)
        private.mkdir(mode=0o700); created_private = True
        executor.write_bytes(Path(__file__).read_bytes()); executor.chmod(0o400)
        plugin.mkdir(parents=True, exist_ok=True); created_plugin = True
        project.parent.mkdir(parents=True, exist_ok=True)
        changed_project = True
        _private_json(project, {'id': options['project_id'], 'name': 'Claude task local DB', 'projectResources': {'resources': [{'folderUri': workspace.as_uri()}]}, 'permissionGrants': {'permissionGrants': {'allow': list(extra_allow), 'deny': sorted(set(denied)), 'ask': []}, 'v2Migrated': True}})
        connection = {'host': os.environ.get('PGHOST', '127.0.0.1'), 'port': os.environ.get('PGPORT', '5432'), 'dbname': options['database']}
        for key, env in (('user', 'PGUSER'), ('password', 'PGPASSWORD')):
            if env in os.environ: connection[key] = os.environ[env]
        config = {'database': options['database'], 'write': options['write'], 'connection': connection}
        # Reject privileged roles or a mismatched DB before the provider starts.
        checked = subprocess.run([options['interpreter'], '-I', '-c', 'import runpy,sys,json; m=runpy.run_path(sys.argv[1]); m["execute_query"](json.loads(sys.stdin.read()),"SELECT 1")', str(executor)], input=json.dumps(config), capture_output=True, text=True, timeout=15)
        if checked.returncode != 0:
            raise LocalDBError('Named local DB is unavailable or its role is not least privilege')
        _private_json(config_path, config)
        _private_json(plugin / 'plugin.json', {'name': 'mpdb'})
        _private_json(plugin_config, expected_plugin)
        yield options['project_id']
    finally:
        # Revoke tools/config even when process cleanup fails; never touch an
        # unrelated plugin or project detected by the pre-mutation checks.
        from claude_agy_teamwork.capability_session import independent_cleanup
        primary = sys.exc_info()[1]
        def remove_private():
            try:
                _stop_servers(private)
            except BaseException as stop_error:
                # Retain process identity records for stop proof, while independently
                # removing credentials and the executable capability connection.
                independent_cleanup((lambda: config_path.unlink(missing_ok=True),
                                     lambda: executor.unlink(missing_ok=True)), stop_error)
                raise
            shutil.rmtree(private)
        def restore_project():
            if original_project is None:
                project.unlink(missing_ok=True)
            else:
                project.write_bytes(original_project)
        actions = []
        if created_plugin:
            actions.append(lambda: shutil.rmtree(plugin))
        if created_private:
            actions.append(remove_private)
        if changed_project:
            actions.append(restore_project)
        independent_cleanup(actions, primary)


if __name__ == '__main__':
    if len(sys.argv) != 2: raise SystemExit('Private configuration path required')
    serve(Path(sys.argv[1]))
