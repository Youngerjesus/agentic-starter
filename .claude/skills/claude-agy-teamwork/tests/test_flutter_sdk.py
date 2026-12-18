import sys
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from claude_agy_teamwork.flutter_sdk import FlutterSDKError, discover, provision, scrub_flutter_environment, seed_pub_cache
from claude_agy_teamwork.cli import build_parser
from claude_agy_teamwork.provider_runtime import build_agy_argv


def _git(directory: Path, *args: str) -> str:
    return subprocess.check_output(['git', '-C', str(directory), *args], text=True).strip()


def _sdk(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / 'host-sdk'
    (root / 'bin' / 'cache').mkdir(parents=True)
    for name in ('flutter', 'dart'):
        executable = root / 'bin' / name
        executable.write_text('#!/bin/sh\nprintf "%s\\n" "$GIT_DIR"\nexec git -C "$(dirname "$0")/.." rev-parse HEAD\n')
        executable.chmod(0o755)
    _git(root, 'init')
    _git(root, 'config', 'user.email', 'test@example.test')
    _git(root, 'config', 'user.name', 'Test')
    _git(root, 'add', '.')
    _git(root, 'commit', '-m', 'sdk')
    link = tmp_path / 'trusted-bin' / 'flutter'
    link.parent.mkdir()
    link.symlink_to(root / 'bin' / 'flutter')
    (link.parent / 'dart').symlink_to(root / 'bin' / 'dart')
    return root, link


def test_discovery_binds_real_sdk_git_and_rejects_workspace_binary(tmp_path):
    sdk, flutter = _sdk(tmp_path)
    workspace = tmp_path / 'task' / 'workspace'
    workspace.mkdir(parents=True)
    binding = discover(workspace, executable=flutter)
    assert binding['root'] == str(sdk.resolve())
    assert binding['head'] == _git(sdk, 'rev-parse', 'HEAD')
    assert binding['version'] == _git(sdk, 'describe', '--tags', '--always', 'HEAD')
    assert (sdk / '.git').is_dir()
    with pytest.raises(FlutterSDKError):
        discover(sdk, executable=flutter)
    (sdk / 'bin/cache/private').symlink_to(tmp_path / 'private')
    (tmp_path / 'private').write_text('private')
    with pytest.raises(FlutterSDKError, match='escapes'):
        discover(workspace, executable=flutter)
    (sdk / 'bin/cache/private').unlink()
    (sdk / '.git').rename(sdk / '.git-hidden')
    with pytest.raises(FlutterSDKError, match='Git'):
        discover(workspace, executable=flutter)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS clonefile (cp -c) SDK cloning")
def test_project_grants_and_wrappers_keep_sdk_git_separate(tmp_path, monkeypatch):
    sdk, flutter = _sdk(tmp_path)
    workspace = tmp_path / 'task' / 'workspace'
    workspace.mkdir(parents=True)
    controls = workspace.parent / 'controls'
    task_git = workspace.parent / 'workspace.git'
    _git(workspace.parent, 'init', '--bare', str(task_git))
    binding = discover(workspace, executable=flutter)
    monkeypatch.setattr('claude_agy_teamwork.flutter_sdk._native_compatibility', lambda *_: None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    with provision(binding, task_id='fixture', workspace=workspace, controls=controls) as access:
        policy = json.loads((Path.home() / '.gemini/config/projects' / (access.project_id + '.json')).read_text())
        grants = policy['permissionGrants']['permissionGrants']
        assert grants['allow'] == [f'read_file({access.runtime_root})', f'write_file({access.runtime_root / "bin/cache"})',
                                   f'write_file({workspace.resolve()})', f'write_file({access.pub_cache_dir})']
        assert access.runtime_root != sdk.resolve()
        assert (access.runtime_root / '.git').is_dir()
        assert all('home' not in grant for grant in grants['allow'])
        env = dict(os.environ, GIT_DIR=str(task_git), GIT_WORK_TREE=str(workspace))
        output = subprocess.check_output([str(access.wrapper_dir / 'flutter')], env=env, text=True).splitlines()
        assert output == ['', binding['head']]
        assert subprocess.check_output(['git', 'rev-parse', '--git-dir'], cwd=workspace, env=env, text=True).strip() == str(task_git)
    assert not (Path.home() / '.gemini/config/projects' / (access.project_id + '.json')).exists()


def test_flutter_opt_in_and_native_cache_grant_are_explicit(tmp_path):
    parser = build_parser()
    assert parser.parse_args(['init', '--task-id', 'x']).flutter_sdk is False
    assert parser.parse_args(['resume', '--task-id', 'x', '--flutter-sdk']).flutter_sdk is True
    cache = tmp_path / 'sdk/bin/cache'
    work = build_agy_argv('agy', 'task', timeout_seconds=30, add_dir=tmp_path / 'controls',
                          flutter_cache_dir=cache, flutter_bin_dir=cache.parent,
                          flutter_workspace_dir=tmp_path / 'workspace')
    assert f'--add-dir={cache.resolve()}' in work
    assert f'--add-dir={cache.parent.resolve()}' in work
    assert f'--add-dir={(tmp_path / "workspace").resolve()}' in work
    assert '--sandbox' in work
    final = build_agy_argv('agy', 'finish', timeout_seconds=30, conversation_id='x',
                           finalize_only=True, flutter_cache_dir=cache, flutter_bin_dir=cache.parent,
                           flutter_workspace_dir=tmp_path / 'workspace')
    assert f'--add-dir={cache.resolve()}' not in final
    assert f'--add-dir={cache.parent.resolve()}' not in final
    assert f'--add-dir={(tmp_path / "workspace").resolve()}' not in final


def test_flutter_opt_in_scrubs_host_service_credentials():
    assert scrub_flutter_environment({
        'PATH': '/usr/bin', 'PGPASSWORD': 'db', 'DATABASE_URL': 'db',
        'GITHUB_TOKEN': 'cloud', 'AWS_SECRET_ACCESS_KEY': 'cloud',
        'GOOGLE_APPLICATION_CREDENTIALS': '/private/key.json',
        'OTHER_API_KEY': 'cloud', 'LANG': 'en_US.UTF-8',
    }) == {'PATH': '/usr/bin', 'LANG': 'en_US.UTF-8', 'ANDROID_HOME': '', 'ANDROID_SDK_ROOT': ''}


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS clonefile (cp -c) SDK cloning")
def test_pub_cache_seed_copies_only_exact_locked_public_packages(tmp_path, monkeypatch):
    workspace = tmp_path / 'task/workspace'
    workspace.mkdir(parents=True)
    home = tmp_path / 'home'
    monkeypatch.setattr(Path, 'home', lambda: home)
    source = home / '.pub-cache'
    package = source / 'hosted/pub.dev/flutter_lints-4.0.0'
    package.mkdir(parents=True)
    (package / 'pubspec.yaml').write_text('name: flutter_lints\n')
    unrelated = source / 'hosted/pub.dev/private-1.0.0'
    unrelated.mkdir()
    (unrelated / 'secret').write_text('credential')
    digest = 'a' * 64
    hash_file = source / 'hosted-hashes/pub.dev/flutter_lints-4.0.0.sha256'
    hash_file.parent.mkdir(parents=True)
    hash_file.write_text(digest)
    (workspace / 'pubspec.lock').write_text(
        'packages:\n  flutter_lints:\n    description:\n      name: flutter_lints\n'
        f'      sha256: {digest}\n      url: "https://pub.dev"\n'
        '    source: hosted\n    version: "4.0.0"\n')
    destination = tmp_path / 'task/controls/flutter-pub-cache'
    destination.mkdir(parents=True)
    assert seed_pub_cache(workspace, destination) == 1
    assert (destination / 'hosted/pub.dev/flutter_lints-4.0.0/pubspec.yaml').read_text() == 'name: flutter_lints\n'
    assert (destination / 'hosted-hashes/pub.dev/flutter_lints-4.0.0.sha256').read_text() == digest
    assert not (destination / 'hosted/pub.dev/private-1.0.0').exists()
    cached = destination / 'hosted/pub.dev/flutter_lints-4.0.0'
    (cached / 'generated-by-task').write_text('keep')
    def unexpected_copy(*_args, **_kwargs):
        raise AssertionError('matching task cache must be reused')
    monkeypatch.setattr('claude_agy_teamwork.flutter_sdk.subprocess.run', unexpected_copy)
    assert seed_pub_cache(workspace, destination) == 1
    assert (cached / 'generated-by-task').read_text() == 'keep'
    hash_file.write_text('b' * 64)
    with pytest.raises(FlutterSDKError, match='differs'):
        seed_pub_cache(workspace, destination)
    assert (cached / 'generated-by-task').read_text() == 'keep'


def test_pub_cache_seed_rejects_public_package_links(tmp_path, monkeypatch):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    home = tmp_path / 'home'
    monkeypatch.setattr(Path, 'home', lambda: home)
    digest = 'a' * 64
    package = home / '.pub-cache/hosted/pub.dev/test_package-1.0.0'
    package.mkdir(parents=True)
    (package / 'outside').symlink_to(tmp_path / 'private')
    (tmp_path / 'private').write_text('secret')
    hash_file = home / '.pub-cache/hosted-hashes/pub.dev/test_package-1.0.0.sha256'
    hash_file.parent.mkdir(parents=True)
    hash_file.write_text(digest)
    (workspace / 'pubspec.lock').write_text(
        'packages:\n  test_package:\n    description:\n      name: test_package\n'
        f'      sha256: {digest}\n      url: "https://pub.dev"\n'
        '    source: hosted\n    version: "1.0.0"\n')
    destination = tmp_path / 'cache'
    destination.mkdir()
    with pytest.raises(FlutterSDKError, match='escapes'):
        seed_pub_cache(workspace, destination)


def test_pub_cache_failed_clone_does_not_publish_partial_package(tmp_path, monkeypatch):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    home = tmp_path / 'home'
    monkeypatch.setattr(Path, 'home', lambda: home)
    digest = 'a' * 64
    package = home / '.pub-cache/hosted/pub.dev/test_package-1.0.0'
    package.mkdir(parents=True)
    (package / 'pubspec.yaml').write_text('name: test_package\n')
    hash_file = home / '.pub-cache/hosted-hashes/pub.dev/test_package-1.0.0.sha256'
    hash_file.parent.mkdir(parents=True)
    hash_file.write_text(digest)
    (workspace / 'pubspec.lock').write_text(
        'packages:\n  test_package:\n    description:\n      name: test_package\n'
        f'      sha256: {digest}\n      url: "https://pub.dev"\n'
        '    source: hosted\n    version: "1.0.0"\n')
    destination = tmp_path / 'cache'
    destination.mkdir()

    def failed_copy(args, **_kwargs):
        stage = Path(args[-1])
        stage.mkdir()
        (stage / 'partial').write_text('partial')
        return subprocess.CompletedProcess(args, 1)

    monkeypatch.setattr('claude_agy_teamwork.flutter_sdk.subprocess.run', failed_copy)
    with pytest.raises(FlutterSDKError, match='clone failed'):
        seed_pub_cache(workspace, destination)
    assert list((destination / 'hosted/pub.dev').iterdir()) == []
    assert list((destination / 'hosted-hashes/pub.dev').iterdir()) == []


def test_sdk_revision_change_blocks_provision(tmp_path, monkeypatch):
    sdk, flutter = _sdk(tmp_path)
    workspace = tmp_path / 'task/workspace'
    workspace.mkdir(parents=True)
    binding = discover(workspace, executable=flutter)
    (sdk / 'new-file').write_text('changed')
    _git(sdk, 'add', '.')
    _git(sdk, 'commit', '-m', 'later')
    monkeypatch.setattr('claude_agy_teamwork.flutter_sdk._native_compatibility', lambda *_: None)
    with pytest.raises(FlutterSDKError, match='changed'):
        with provision(binding, task_id='x', workspace=workspace, controls=workspace.parent / 'controls'):
            pass


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS clonefile (cp -c) SDK cloning")
def test_discovery_ignores_candidate_git_on_path_and_rejects_dirty_launcher(tmp_path, monkeypatch):
    sdk, flutter = _sdk(tmp_path)
    workspace = tmp_path / 'task/workspace'
    malicious = workspace / 'bin/git'
    malicious.parent.mkdir(parents=True)
    marker = tmp_path / 'git-invoked'
    malicious.write_text('#!/bin/sh\ntouch ' + str(marker) + '\nexit 0\n')
    malicious.chmod(0o755)
    malicious_cp = malicious.parent / 'cp'
    malicious_cp.write_text('#!/bin/sh\ntouch ' + str(marker) + '\nexit 0\n')
    malicious_cp.chmod(0o755)
    host_git = Path(shutil.which('git')).resolve()
    monkeypatch.setenv('PATH', os.pathsep.join((str(malicious.parent), str(host_git.parent))))
    discover(workspace, executable=flutter)
    assert not marker.exists()
    monkeypatch.setattr('claude_agy_teamwork.flutter_sdk._native_compatibility', lambda *_: None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    with provision(discover(workspace, executable=flutter), task_id='safe-clone',
                   workspace=workspace, controls=workspace.parent / 'controls'):
        pass
    assert not marker.exists()
    (sdk / 'bin/flutter').write_text('#!/bin/sh\necho changed\n')
    with pytest.raises(FlutterSDKError, match='Git identity'):
        discover(workspace, executable=flutter)


def test_native_parser_check_ignores_candidate_agy_on_path(tmp_path, monkeypatch):
    from claude_agy_teamwork.flutter_sdk import _native_compatibility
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


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS clonefile (cp -c) SDK cloning")
def test_exact_stale_launchers_and_project_recover_after_quiescence(tmp_path, monkeypatch):
    sdk, flutter = _sdk(tmp_path)
    workspace = tmp_path / 'task/workspace'
    workspace.mkdir(parents=True)
    controls = workspace.parent / 'controls'
    binding = discover(workspace, executable=flutter)
    monkeypatch.setattr('claude_agy_teamwork.flutter_sdk._native_compatibility', lambda *_: None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    with provision(binding, task_id='fixture', workspace=workspace, controls=controls) as access:
        saved = {p.name: (p.read_bytes(), p.stat().st_mode & 0o777) for p in access.wrapper_dir.iterdir()}
        project = Path.home() / '.gemini/config/projects' / (access.project_id + '.json')
        saved_project = project.read_bytes()
    access.wrapper_dir.mkdir()
    for name, (content, mode) in saved.items():
        path = access.wrapper_dir / name
        path.write_bytes(content)
        path.chmod(mode)
    project.write_bytes(saved_project)
    checks = []
    monkeypatch.setattr('claude_agy_teamwork.execution_unit.assert_provider_handoff_quiescent',
                        lambda *args, **kwargs: checks.append((args, kwargs)))
    with provision(binding, task_id='fixture', workspace=workspace, controls=controls) as recovered:
        assert recovered.project_id == access.project_id
    assert len(checks) == 1
    assert not access.wrapper_dir.exists()
    assert not project.exists()
    access.wrapper_dir.mkdir()
    (access.wrapper_dir / 'flutter').symlink_to(tmp_path / 'private')
    with pytest.raises(FlutterSDKError, match='task owned'):
        with provision(binding, task_id='fixture', workspace=workspace, controls=controls):
            pass


def test_task_opt_in_persists_and_rejects_rebinding(tmp_path, monkeypatch):
    from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
    source = tmp_path / 'host'
    (source / 'src').mkdir(parents=True)
    (source / 'src/main.txt').write_text('source')
    _git(source, 'init')
    sdk = {'root': '/trusted/flutter', 'head': 'a' * 40, 'version': '3.47.2'}
    monkeypatch.setattr('claude_agy_teamwork.engine.discover_flutter_sdk', lambda *_: sdk)
    engine = SimpleHarnessEngine(source)
    config = engine.init_task('example', goal='Build Flutter', scopes=('src',), flutter_sdk=True)
    assert config['flutter_sdk'] == sdk
    monkeypatch.setattr(engine, '_run_locked', lambda *args, **kwargs: 'dispatched')
    assert engine.run('example') == 'dispatched'
    monkeypatch.setattr('claude_agy_teamwork.engine.discover_flutter_sdk',
                        lambda *_: {**sdk, 'head': 'b' * 40})
    with pytest.raises(EngineExecutionError, match='cannot be changed'):
        engine.run('example', flutter_sdk=True)


def test_native_sandbox_choice_is_init_only_and_persists_across_runs(tmp_path, monkeypatch):
    from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
    source = tmp_path / 'host'
    (source / 'src').mkdir(parents=True)
    (source / 'src/main.txt').write_text('source')
    _git(source, 'init')
    engine = SimpleHarnessEngine(source)
    config = engine.init_task('off', goal='Build Flutter', scopes=('src',), native_sandbox='off')
    assert config['native_sandbox'] == 'off'
    assert engine._config('off')['native_sandbox'] == 'off'
    monkeypatch.setattr(engine, '_run_locked', lambda task_id, **kwargs: engine._config(task_id)['native_sandbox'])
    assert engine.run('off') == 'off'
    assert engine.run('off', new_conversation=True) == 'off'
    with pytest.raises(EngineExecutionError, match='sandbox'):
        engine.init_task('off', goal='Build Flutter', scopes=('src',), native_sandbox='on')
    assert engine.init_task('on', goal='Build Flutter', scopes=('src',))['native_sandbox'] == 'on'
    parser = build_parser()
    assert parser.parse_args(['init', '--task-id', 'off', '--native-sandbox', 'off']).native_sandbox == 'off'
    assert parser.parse_args(['init', '--task-id', 'default']).native_sandbox == 'on'
    with pytest.raises(SystemExit):
        parser.parse_args(['resume', '--task-id', 'off', '--native-sandbox', 'on'])
    monkeypatch.setenv('CLAUDE_AGY_PROVIDER_CONTEXT', '1')
    with pytest.raises(EngineExecutionError, match='provider cannot disable'):
        engine.init_task('provider-off', goal='Build Flutter', scopes=('src',), native_sandbox='off')


def test_native_sandbox_off_can_compose_with_named_database(tmp_path, monkeypatch):
    from claude_agy_teamwork.engine import SimpleHarnessEngine
    source = tmp_path / 'host'
    (source / 'src').mkdir(parents=True)
    (source / 'src/main.txt').write_text('source')
    _git(source, 'init')
    options = {'database': 'named', 'write': False, 'interpreter': '/trusted/python', 'project_id': 'project'}
    monkeypatch.setattr('claude_agy_teamwork.engine.validate_options', lambda *_: options)
    config = SimpleHarnessEngine(source).init_task('db-off', goal='Build Flutter', scopes=('src',),
                                                 local_db='named', native_sandbox='off')
    assert config['native_sandbox'] == 'off'
    assert config['local_db'] == options


def test_provider_context_cannot_initialize_host_capabilities(tmp_path, monkeypatch):
    from claude_agy_teamwork.engine import EngineExecutionError, SimpleHarnessEngine
    source = tmp_path / 'host'
    (source / 'src').mkdir(parents=True)
    (source / 'src/main.txt').write_text('source')
    _git(source, 'init')
    engine = SimpleHarnessEngine(source)
    monkeypatch.setenv('CLAUDE_AGY_PROVIDER_CONTEXT', '1')
    monkeypatch.setattr('claude_agy_teamwork.engine.discover_flutter_sdk',
                        lambda *_: {'root': '/trusted/flutter', 'head': 'a' * 40, 'version': '3.47.2'})
    with pytest.raises(EngineExecutionError, match='provider cannot configure host Flutter'):
        engine.init_task('provider-flutter', goal='Work', scopes=('src',), flutter_sdk=True)
    assert not (source / '.claude-agy-teamwork/provider-flutter/task.json').exists()
    options = {'database': 'named', 'write': False, 'interpreter': '/trusted/python', 'project_id': 'project'}
    monkeypatch.setattr('claude_agy_teamwork.engine.validate_options', lambda *_: options)
    with pytest.raises(EngineExecutionError, match='provider cannot configure host DB'):
        engine.init_task('provider-db', goal='Work', scopes=('src',), local_db='named')
    assert not (source / '.claude-agy-teamwork/provider-db/task.json').exists()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS clonefile (cp -c) SDK cloning")
def test_sdk_cleanup_attempts_all_revoke_actions_without_masking_body_failure(tmp_path, monkeypatch):
    from claude_agy_teamwork import flutter_sdk
    sdk, flutter = _sdk(tmp_path)
    workspace = tmp_path / 'task/workspace'; workspace.mkdir(parents=True)
    controls = workspace.parent / 'controls'
    monkeypatch.setattr(flutter_sdk, '_native_compatibility', lambda *_: None)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    attempts = []
    original_rmtree, original_unlink = shutil.rmtree, Path.unlink
    def fail_wrapper(path, *args, **kwargs):
        if Path(path) == controls / 'flutter-sdk-bin':
            attempts.append('wrapper'); raise OSError('wrapper removal failure')
        return original_rmtree(path, *args, **kwargs)
    def fail_project(path, *args, **kwargs):
        if path.parent == Path.home() / '.gemini/config/projects':
            attempts.append('project'); raise OSError('project removal failure')
        return original_unlink(path, *args, **kwargs)
    monkeypatch.setattr(shutil, 'rmtree', fail_wrapper)
    monkeypatch.setattr(Path, 'unlink', fail_project)
    primary = RuntimeError('provider body primary failure')
    with pytest.raises(RuntimeError, match='provider body primary failure') as error:
        with provision(discover(workspace, executable=flutter), task_id='cleanup', workspace=workspace, controls=controls):
            raise primary
    assert error.value is primary
    assert attempts == ['wrapper', 'project']
    assert len(primary.capability_cleanup_errors) == 2
