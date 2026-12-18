"""Narrow host Flutter SDK access for opted-in native Agy WORK rounds."""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path


class FlutterSDKError(ValueError):
    pass


def scrub_flutter_environment(environment: dict[str, str]) -> dict[str, str]:
    from claude_agy_teamwork.local_db import scrub_db_environment
    clean = scrub_db_environment(environment)
    clean = {key: value for key, value in clean.items()
             if not (key.upper().endswith(('_TOKEN', '_SECRET', '_PASSWORD', '_API_KEY', '_CREDENTIALS'))
                     or key.upper() in {'GH_TOKEN', 'GITHUB_TOKEN', 'AWS_ACCESS_KEY_ID',
                                        'AWS_SECRET_ACCESS_KEY', 'GOOGLE_APPLICATION_CREDENTIALS'})}
    # Web/iOS Flutter startup still probes Android when these host paths are
    # inherited. Empty values suppress that unrelated private SDK discovery.
    clean['ANDROID_HOME'] = ''
    clean['ANDROID_SDK_ROOT'] = ''
    return clean


@dataclass(frozen=True)
class FlutterAccess:
    project_id: str
    wrapper_dir: Path
    runtime_root: Path
    cache_dir: Path
    pub_cache_dir: Path


def _contained(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def _trusted_host_path(workspace: Path) -> str:
    return os.pathsep.join(p for p in os.environ.get('PATH', '').split(os.pathsep)
                           if p and Path(p).is_absolute() and not _contained(Path(p).resolve(), workspace))


def trusted_host_executable(name: str, workspace: Path) -> str:
    workspace = Path(workspace).resolve()
    found = shutil.which(name, path=_trusted_host_path(workspace))
    if found is None:
        raise FlutterSDKError(f'Trusted host {name} executable is unavailable')
    resolved = Path(found).resolve(strict=True)
    if _contained(resolved, workspace):
        raise FlutterSDKError(f'Trusted host {name} executable is candidate controlled')
    return str(resolved)


def _verify_sdk_links(root: Path) -> None:
    for directory, names, files in os.walk(root, followlinks=False):
        for name in (*names, *files):
            entry = Path(directory) / name
            if entry.is_symlink():
                try:
                    target = entry.resolve(strict=True)
                except OSError as exc:
                    raise FlutterSDKError('Flutter SDK contains a broken link') from exc
                if not _contained(target, root):
                    raise FlutterSDKError('Flutter SDK link escapes the verified SDK tree')


def discover(workspace: Path, *, executable: Path | None = None) -> dict[str, str]:
    """Bind a host PATH executable to its real, Git-backed SDK installation."""
    try:
        workspace = Path(workspace).resolve(strict=True)
    except OSError as exc:
        raise FlutterSDKError('Canonical workspace is unavailable') from exc
    # Only absolute host PATH entries participate; cwd and relative entries
    # cannot redirect either executable discovery or Git into the candidate.
    host_path = _trusted_host_path(workspace)
    git_executable = trusted_host_executable('git', workspace)
    if executable is None:
        found = shutil.which('flutter', path=host_path)
        if found is None:
            raise FlutterSDKError('Flutter SDK is unavailable on the trusted host PATH')
        executable = Path(found)
    executable = Path(executable)
    if not executable.is_absolute():
        raise FlutterSDKError('Flutter executable must have an absolute host path')
    try:
        flutter = executable.resolve(strict=True)
    except OSError as exc:
        raise FlutterSDKError('Flutter executable is unavailable') from exc
    root = flutter.parent.parent
    if _contained(root, workspace) or _contained(workspace, root):
        raise FlutterSDKError('Flutter SDK must be separate from the candidate workspace')
    if flutter != root / 'bin/flutter' or not flutter.is_file() or not os.access(flutter, os.X_OK):
        raise FlutterSDKError('Flutter executable is not a real SDK bin/flutter')
    dart = root / 'bin/dart'
    if not dart.is_file() or not os.access(dart, os.X_OK) or dart.resolve() != dart:
        raise FlutterSDKError('Flutter SDK Dart executable is unavailable or redirected')
    git_dir = root / '.git'
    if git_dir.is_symlink() or not git_dir.is_dir():
        raise FlutterSDKError('Flutter SDK Git metadata is unavailable')
    cache = root / 'bin/cache'
    if cache.is_symlink() or not cache.is_dir():
        raise FlutterSDKError('Flutter SDK cache is unavailable')
    _verify_sdk_links(root)
    try:
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        clean_env['PATH'] = host_path
        git = git_executable
        top = subprocess.check_output([git, '-C', str(root), 'rev-parse', '--show-toplevel'],
                                      text=True, stderr=subprocess.DEVNULL, env=clean_env, timeout=5).strip()
        head = subprocess.check_output([git, '-C', str(root), 'rev-parse', '--verify', 'HEAD'],
                                       text=True, stderr=subprocess.DEVNULL, env=clean_env, timeout=5).strip()
        version = subprocess.check_output([git, '-C', str(root), 'describe', '--tags', '--always', 'HEAD'],
                                          text=True, stderr=subprocess.DEVNULL, env=clean_env, timeout=5).strip()
        status = subprocess.check_output([git, '-C', str(root), 'status', '--porcelain', '--untracked-files=no'],
                                         text=True, stderr=subprocess.DEVNULL, env=clean_env, timeout=30).strip()
        subprocess.check_output([git, '-C', str(root), 'ls-files', '--error-unmatch', '--', 'bin/flutter', 'bin/dart'],
                                text=True, stderr=subprocess.DEVNULL, env=clean_env, timeout=5)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise FlutterSDKError('Flutter SDK Git revision is unavailable') from exc
    if (Path(top).resolve() != root or len(head) != 40
            or any(c not in '0123456789abcdef' for c in head) or not version or status):
        raise FlutterSDKError('Flutter SDK Git identity is invalid')
    return {'root': str(root), 'head': head, 'version': version}


def grants(root: Path, workspace: Path, pub_cache: Path) -> tuple[str, str, str, str]:
    root = Path(root)
    return (f'read_file({root})', f'write_file({root / "bin/cache"})',
            f'write_file({workspace})', f'write_file({pub_cache})')


def _task_runtime(binding: dict[str, str], workspace: Path) -> Path:
    if sys.platform != 'darwin':
        raise FlutterSDKError('Task-owned Flutter runtime requires verified Darwin clone support')
    root = workspace.parent / 'flutter-sdk-runtime'
    stage = workspace.parent / '.flutter-sdk-runtime.tmp'
    if root.is_symlink() or (root.exists() and not root.is_dir()) or stage.exists() or stage.is_symlink():
        raise FlutterSDKError('Task Flutter runtime boundary is invalid or staging is incomplete')
    if not root.exists():
        try:
            copier = Path('/bin/cp')
            if not copier.is_file() or not os.access(copier, os.X_OK):
                raise FlutterSDKError('Trusted Darwin clone utility is unavailable')
            result = subprocess.run([str(copier), '-cR', binding['root'], str(stage)],
                                    capture_output=True, text=True, timeout=120)
            if result.returncode:
                raise FlutterSDKError('Task Flutter runtime clone failed')
            observed = discover(workspace, executable=stage / 'bin/flutter')
            if (observed['head'], observed['version']) != (binding['head'], binding['version']):
                raise FlutterSDKError('Task Flutter runtime clone differs from trusted SDK')
            os.replace(stage, root)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FlutterSDKError('Task Flutter runtime clone failed') from exc
        finally:
            if stage.exists() and not stage.is_symlink():
                shutil.rmtree(stage)
    observed = discover(workspace, executable=root / 'bin/flutter')
    if (observed['root'] != str(root) or observed['head'] != binding['head']
            or observed['version'] != binding['version']):
        raise FlutterSDKError('Task Flutter runtime changed from trusted SDK')
    return root


def seed_pub_cache(workspace: Path, destination: Path) -> int:
    """Copy only lockfile-pinned public packages into the task-owned cache."""
    try:
        import yaml
    except ImportError as exc:
        raise FlutterSDKError('PyYAML is required to read Flutter lockfiles') from exc
    source = Path.home() / '.pub-cache'
    hosted = source / 'hosted/pub.dev'
    hashes = source / 'hosted-hashes/pub.dev'
    for boundary in (source, source / 'hosted', hosted, source / 'hosted-hashes', hashes):
        if boundary.is_symlink():
            raise FlutterSDKError('Host public pub cache boundary is redirected')
    if destination.is_symlink() or not destination.is_dir():
        raise FlutterSDKError('Task pub cache boundary is invalid')
    packages: dict[str, str] = {}
    for lock in workspace.rglob('pubspec.lock'):
        if lock.is_symlink() or not lock.is_file():
            raise FlutterSDKError('Flutter lockfile boundary is invalid')
        try:
            parsed = yaml.safe_load(lock.read_text())
        except (OSError, yaml.YAMLError) as exc:
            raise FlutterSDKError('Flutter lockfile is unreadable') from exc
        if not isinstance(parsed, dict) or not isinstance(parsed.get('packages'), dict):
            raise FlutterSDKError('Flutter lockfile packages are invalid')
        for key, value in parsed['packages'].items():
            if not isinstance(value, dict) or value.get('source') != 'hosted':
                continue
            description = value.get('description')
            version = value.get('version')
            if (not isinstance(description, dict) or description.get('url') != 'https://pub.dev'
                    or description.get('name') != key or not isinstance(key, str)
                    or not re.fullmatch(r'[a-z][a-z0-9_]*', key)
                    or not isinstance(version, str)
                    or not re.fullmatch(r'[0-9A-Za-z.+-]+', version)
                    or not isinstance(description.get('sha256'), str)
                    or not re.fullmatch(r'[0-9a-f]{64}', description['sha256'])):
                raise FlutterSDKError('Flutter lockfile hosted package is invalid')
            package = f'{key}-{version}'
            prior = packages.setdefault(package, description['sha256'])
            if prior != description['sha256']:
                raise FlutterSDKError('Flutter lockfiles disagree on package digest')
    if not packages:
        return 0
    copier = Path('/bin/cp')
    if not copier.is_file() or not os.access(copier, os.X_OK):
        raise FlutterSDKError('Trusted Darwin clone utility is unavailable')
    target_hosted = destination / 'hosted/pub.dev'
    target_hashes = destination / 'hosted-hashes/pub.dev'
    _verify_sdk_links(destination)
    target_hosted.mkdir(parents=True, exist_ok=True)
    target_hashes.mkdir(parents=True, exist_ok=True)
    for package, digest in packages.items():
        package_source = hosted / package
        hash_source = hashes / f'{package}.sha256'
        if (package_source.is_symlink() or not package_source.is_dir()
                or hash_source.is_symlink() or not hash_source.is_file()
                or hash_source.read_text().strip() != digest):
            raise FlutterSDKError(f'Locked public package {package} is absent or differs from host cache')
        _verify_sdk_links(package_source)
        target = target_hosted / package
        target_hash = target_hashes / f'{package}.sha256'
        if target.is_symlink() or target_hash.is_symlink():
            raise FlutterSDKError('Task public pub cache entry is redirected')
        if target.exists() or target_hash.exists():
            if (not target.is_dir() or not target_hash.is_file()
                    or target_hash.read_text().strip() != digest):
                raise FlutterSDKError('Task public pub cache entry is incomplete or differs from lockfile')
            continue
        stage = target_hosted / f'.{package}.{uuid.uuid4().hex}.tmp'
        stage_hash = target_hashes / f'.{package}.{uuid.uuid4().hex}.tmp'
        published = False
        try:
            stage_hash.write_text(digest)
            result = subprocess.run([str(copier), '-cR', str(package_source), str(stage)],
                                    capture_output=True, timeout=30)
            if result.returncode:
                raise FlutterSDKError(f'Locked public package {package} clone failed')
            _verify_sdk_links(stage)
            os.replace(stage, target)
            os.replace(stage_hash, target_hash)
            published = True
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FlutterSDKError(f'Locked public package {package} clone failed') from exc
        finally:
            if stage.exists() and not stage.is_symlink():
                shutil.rmtree(stage)
            if stage_hash.exists() and not stage_hash.is_symlink():
                stage_hash.unlink()
            if not published and target.exists() and not target_hash.exists():
                shutil.rmtree(target)
    return len(packages)


def _native_compatibility(project_id: str, controls: Path, workspace: Path) -> None:
    host_path = _trusted_host_path(workspace)
    executable = trusted_host_executable('agy', workspace)
    args = [executable, f'--project={project_id}', f'--add-dir={controls}', '--sandbox',
            '--mode=plan', '--output-format=stream-json', '--disable-slash-commands',
            '--print-timeout=1s', '--help']
    try:
        result = subprocess.run(args, capture_output=True, timeout=20,
                                env={**os.environ, 'PATH': host_path})
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FlutterSDKError('Agy project policy support is unavailable') from exc
    if result.returncode:
        raise FlutterSDKError('Agy project policy flags are unsupported')


@contextlib.contextmanager
def provision(binding: dict[str, str], *, task_id: str, workspace: Path,
              controls: Path, project_id: str | None = None, manage_project: bool = True):
    workspace, controls = Path(workspace).resolve(), Path(controls).resolve()
    if not isinstance(binding, dict) or set(binding) != {'root', 'head', 'version'} or not all(isinstance(v, str) for v in binding.values()):
        raise FlutterSDKError('Flutter SDK binding is malformed')
    current = discover(workspace, executable=Path(binding['root']) / 'bin/flutter')
    if current != binding:
        raise FlutterSDKError('Bound Flutter SDK root or Git revision changed')
    runtime_root = _task_runtime(binding, workspace)
    if project_id is None:
        project_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f'claude-agy-flutter:{task_id}:{workspace}'))
    _native_compatibility(project_id, controls, workspace)
    wrapper_dir = controls / 'flutter-sdk-bin'
    root = runtime_root
    launchers = {name: ('#!/bin/sh\nunset GIT_DIR GIT_WORK_TREE GIT_CEILING_DIRECTORIES\nexec '
                        + shlex.quote(str(root / 'bin' / name)) + ' "$@"\n')
                 for name in ('flutter', 'dart')}
    if wrapper_dir.is_symlink() or (wrapper_dir.exists() and not wrapper_dir.is_dir()):
        raise FlutterSDKError('Flutter SDK launcher path is already occupied')
    if wrapper_dir.exists():
        # Dispatch reaches here only after the engine has proved task/process
        # quiescence. Exact task-owned launchers may survive an interrupted run.
        if {p.name for p in wrapper_dir.iterdir()} != set(launchers):
            raise FlutterSDKError('Existing Flutter launchers are not task owned')
        for name, content in launchers.items():
            path = wrapper_dir / name
            if (path.is_symlink() or not path.is_file() or path.read_text() != content
                    or path.stat().st_mode & 0o777 != 0o500):
                raise FlutterSDKError('Existing Flutter launchers are not task owned')
    project = Path.home() / '.gemini/config/projects' / (project_id + '.json')
    for component in (project, *project.parents):
        if component.is_symlink():
            raise FlutterSDKError('Task native project boundary may not be a symlink')
        if component == Path.home():
            break
    resources = {'resources': [{'folderUri': workspace.as_uri()}]}
    policy = {'id': project_id, 'name': 'Claude task Flutter SDK',
              'projectResources': resources,
              'permissionGrants': {'permissionGrants': {
                  'allow': list(grants(root, workspace, controls / 'flutter-pub-cache')),
                  'deny': [], 'ask': []}, 'v2Migrated': True}}
    if manage_project and project.exists():
        try:
            if json.loads(project.read_text()) != policy:
                raise FlutterSDKError('Task native project conflicts with existing user project')
        except (OSError, ValueError, TypeError) as exc:
            raise FlutterSDKError('Task native project conflicts with existing user project') from exc
    if wrapper_dir.exists() or (manage_project and project.exists()):
        from claude_agy_teamwork.execution_unit import assert_provider_handoff_quiescent, ExecutionUnitError
        try:
            assert_provider_handoff_quiescent(workspace.parent / 'provider-evidence', expected_quarantine=workspace)
        except ExecutionUnitError as exc:
            raise FlutterSDKError('Stale Flutter capability requires provider quiescence') from exc
    pub_cache_dir = controls / 'flutter-pub-cache'
    if pub_cache_dir.is_symlink() or (pub_cache_dir.exists() and not pub_cache_dir.is_dir()):
        raise FlutterSDKError('Task pub cache boundary is invalid')
    try:
        wrapper_dir.mkdir(parents=True, exist_ok=True)
        pub_cache_dir.mkdir(exist_ok=True)
        _verify_sdk_links(pub_cache_dir)
        seed_pub_cache(workspace, pub_cache_dir)
        for name, content in launchers.items():
            launcher = wrapper_dir / name
            if not launcher.exists():
                launcher.write_text(content)
                launcher.chmod(0o500)
        if manage_project:
            project.parent.mkdir(parents=True, exist_ok=True)
            project.write_text(json.dumps(policy, sort_keys=True))
            project.chmod(0o600)
        yield FlutterAccess(project_id, wrapper_dir, root, root / 'bin/cache', pub_cache_dir)
    finally:
        from claude_agy_teamwork.capability_session import independent_cleanup
        actions = [lambda: shutil.rmtree(wrapper_dir)]
        if manage_project:
            actions.append(lambda: project.unlink(missing_ok=True))
        independent_cleanup(actions, sys.exc_info()[1])
