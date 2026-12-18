"""Fixed worktree inputs for one offline regression run.

The runner must guard against accidental child writes to the snapshot and access
to the checkout. The slot lock covers both collection and execution.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

Files = dict[str, tuple[str, str]]
_DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_OBJECT_FILE = re.compile(
    r"(?:[0-9a-f]{2}/[0-9a-f]{38,62}|pack/pack-[0-9a-f]+\.(?:pack|idx))"
)


def _git(root: Path, *args: str) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0")
    result = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True)
    if result.returncode:
        raise ValueError(f"후보 Git 조회 실패 ({args[0]}): {os.fsdecode(result.stderr).strip()}")
    return result.stdout


def _tracked(root: Path) -> bytes:
    return _git(root, "ls-files", "--stage", "-z")


def _commit(root: Path) -> str:
    return _git(root, "rev-parse", "--verify", "HEAD").decode().strip()


def _excluded(relative: Path) -> bool:
    if relative.parts[0] in {"data", "logs", "temp"}:
        return True
    if any(part in {".git", ".runtime", "__pycache__", ".pytest_cache"} for part in relative.parts):
        return True
    return any(
        (part == ".env" or part.startswith(".env.")) and part != ".env.example"
        for part in relative.parts
    ) or relative.suffix in {".pyc", ".pyo"}


def _test_inputs(root: Path) -> Iterator[str]:
    test_roots = [root / "tests", root / "benchmarks"]
    requirements = root / "requirements"
    if requirements.is_symlink():
        yield "requirements"
    elif requirements.is_dir():
        for requirement in requirements.iterdir():
            if requirement.is_symlink():
                yield requirement.relative_to(root).as_posix()
            elif requirement.is_dir():
                test_roots.append(requirement / "tests")
    for test_root in test_roots:
        if test_root.is_symlink() or test_root.is_file():
            yield test_root.relative_to(root).as_posix()
        elif test_root.is_dir():
            for folder, dirs, files in test_root.walk(on_error=_raise_walk_error):
                relative = folder.relative_to(root)
                dirs[:] = [name for name in dirs if not _excluded(relative / name)]
                for name in files:
                    path = relative / name
                    if not _excluded(path) and name != ".DS_Store":
                        yield path.as_posix()


def _source_paths(root: Path) -> set[str]:
    raw = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    paths = (os.fsdecode(item) for item in raw.split(b"\0") if item)
    # Git's ignore rules keep local artifacts out of everyday source scans,
    # but a new offline test or fixture in a directory like tests/coverage/
    # still belongs to the regression candidate.
    return {path for path in paths if not _excluded(Path(path))} | set(_test_inputs(root))


def _raise_walk_error(error: OSError) -> None:
    raise error


def _snapshot_paths(root: Path) -> set[str]:
    paths = set()
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=_raise_walk_error):
        folder = Path(directory)
        if folder == root:
            dirs[:] = [name for name in dirs if name not in {".git", ".runtime"}]
        for name in dirs + files:
            path = folder / name
            if name in files or path.is_symlink():
                paths.add(path.relative_to(root).as_posix())
    return paths


@contextmanager
def _parent_fd(root_fd: int, relative: Path) -> Iterator[int]:
    fd = os.dup(root_fd)
    try:
        for part in relative.parts[:-1]:
            child = os.open(part, _DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _version(info: os.stat_result) -> tuple[int, int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_ctime_ns


def _file_entry(fd: int, name: str, info: os.stat_result, dest: Path | None, path: str) -> tuple[str, str]:
    if stat.S_ISLNK(info.st_mode):
        link = os.readlink(name, dir_fd=fd)
        return "link", link
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"후보의 일반 파일 또는 링크가 아닌 경로: {path}")

    digest = hashlib.sha256()
    with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as source:
        if _version(os.fstat(source.fileno())) != _version(info):
            raise ValueError(f"후보를 읽는 동안 파일 변경: {path}")
        if dest is None:
            digest = hashlib.file_digest(source, "sha256")
        else:
            with dest.open("xb") as target:
                while chunk := source.read(1024 * 1024):
                    digest.update(chunk)
                    target.write(chunk)
            dest.chmod(0o700 if info.st_mode & stat.S_IXUSR else 0o600)
        if _version(os.fstat(source.fileno())) != _version(info):
            raise ValueError(f"후보를 읽는 동안 파일 변경: {path}")
    return ("exec" if info.st_mode & stat.S_IXUSR else "file"), digest.hexdigest()


def _scan(root: Path, paths: set[str], target: Path | None = None) -> Files:
    entries = {}
    root_fd = os.open(root, _DIRECTORY)
    try:
        for path in sorted(paths):
            relative = Path(path)
            try:
                with _parent_fd(root_fd, relative) as fd:
                    info = os.stat(relative.name, dir_fd=fd, follow_symlinks=False)
                    dest = target / relative if target is not None else None
                    if dest is not None:
                        dest.parent.mkdir(parents=True, exist_ok=True)
                    entries[path] = _file_entry(fd, relative.name, info, dest, path)
            except FileNotFoundError:
                # A tracked deletion is represented by the absence of the file.
                continue
            except OSError as error:
                raise ValueError(f"후보 파일을 읽을 수 없음: {path}: {error}") from error
    finally:
        os.close(root_fd)
    return entries


def _link_target(root: Path, path: Path, links: dict[Path, str]) -> Path:
    pending = deque(path.parts)
    resolved = Path()
    seen = set()
    while pending:
        part = pending.popleft()
        if part == "..":
            if resolved == Path():
                raise ValueError("저장소 밖으로 이동")
            resolved = resolved.parent
            continue
        step = resolved / part
        if step not in links:
            resolved = step
            continue
        if step in seen or os.path.isabs(links[step]):
            raise ValueError("순환 또는 절대 경로")
        seen.add(step)
        pending.extendleft(reversed(Path(links[step]).parts))
    if resolved == Path() or _excluded(resolved) or not (root / resolved).exists():
        raise ValueError("후보 파일 또는 폴더가 없는 경로")
    return resolved


def _create_links(root: Path, files: Files) -> None:
    # Copy regular files first. Even if a source link changes during copying,
    # no destination write can traverse a link already placed in the stage.
    links = {Path(path): value for path, (kind, value) in files.items() if kind == "link"}
    for path, value in links.items():
        try:
            _link_target(root, path, links)
        except ValueError as error:
            raise ValueError(f"후보 내부 파일로 연결되지 않는 링크: {path} -> {value}: {error}") from error
    for path, value in links.items():
        (root / path).symlink_to(value)


def _git_path(root: Path, *args: str) -> Path:
    return root / os.fsdecode(_git(root, *args)).rstrip("\n")


def _copy_git(root: Path, stage: Path, commit: str) -> None:
    # These paths describe one checkout. Keep HEAD/index content probes separate
    # so changes during staging or execution remain observable.
    fields = _git(root, "rev-parse", "--show-object-format", "--is-shallow-repository",
                  "--path-format=absolute", "--git-path", "index", "--git-path", "objects",
                  "--git-path", "shallow").removesuffix(b"\n").split(b"\n")
    fmt, is_shallow = fields[0].decode(), fields[1]
    if len(fields) == 5:
        index, objects, shallow = (Path(os.fsdecode(field)) for field in fields[2:])
    else:
        # Git does not offer NUL delimiters for paths containing newlines.
        index, objects, shallow = (
            _git_path(root, "rev-parse", "--path-format=absolute", "--git-path", name)
            for name in ("index", "objects", "shallow")
        )
    _git(stage, "init", "-q", "--template=", f"--object-format={fmt}")
    metadata = stage / ".git"
    (metadata / "HEAD").write_text(f"{commit}\n", encoding="ascii")
    if index.exists():
        shutil.copyfile(index, metadata / "index")
    shared_index = _git_path(root, "rev-parse", "--shared-index-path")
    if shared_index != root:
        shutil.copyfile(shared_index, metadata / shared_index.name)
    if is_shallow == b"true":
        shutil.copyfile(shallow, metadata / "shallow")
    if (objects / "info/alternates").exists():
        raise ValueError("외부 Git 객체 저장소를 쓰는 체크아웃은 고정 후보로 복사할 수 없음")
    for folder in objects.iterdir():
        if folder.is_symlink():
            raise ValueError(f"Git 객체 폴더가 링크임: {folder.name}")
        if not folder.is_dir() or not (folder.name == "pack" or re.fullmatch("[0-9a-f]{2}", folder.name)):
            continue
        destination = metadata / "objects" / folder.name
        destination.mkdir(exist_ok=True)
        for original in folder.iterdir():
            if not _OBJECT_FILE.fullmatch(f"{folder.name}/{original.name}"):
                continue
            if not stat.S_ISREG(original.lstat().st_mode):
                raise ValueError(f"Git 객체가 일반 파일이 아님: {original.name}")
            # Content-addressed Git objects are written once. A local link
            # pins the object through source GC without linking Git metadata.
            try:
                os.link(original, destination / original.name, follow_symlinks=False)
            except OSError as error:
                if error.errno != errno.EXDEV:
                    raise
                shutil.copyfile(original, destination / original.name)


@contextmanager
def _locked_slot(root: Path) -> Iterator[Path]:
    default = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    default = default / "codex-template" / "pycache"
    cache_base = Path(os.environ.get("VERIFY_PYCACHE_DIR") or default).resolve()
    if cache_base.is_relative_to(root):
        raise ValueError("회귀 바이트코드 캐시는 체크아웃 밖에 두어야 함")
    slots = cache_base / "regression-candidates-v1" / hashlib.sha256(os.fsencode(root)).hexdigest()
    # Validate each component before creating anything below it. A stale
    # symlink in either shared parent must not create directories in the checkout.
    cache_base.mkdir(parents=True, exist_ok=True)
    for parent in (slots.parent, slots):
        parent.mkdir(exist_ok=True, mode=0o700)
        if parent.resolve() != parent:
            raise ValueError("회귀 후보 슬롯 경로에 링크가 있음")
    for number in range(1, 1_000_000):
        slot = slots / str(number)
        slot.mkdir(exist_ok=True, mode=0o700)
        if slot.resolve() != slot:
            raise ValueError("회귀 후보 슬롯 경로에 링크가 있음")
        with (slot / "lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            yield slot
            return
    raise ValueError("회귀 후보 슬롯을 배정할 수 없음")


def _prepare_cache(slot: Path, stage: Path, cache: Path, files: Files) -> None:
    state_path = slot / "bytecode-inputs.json"
    # A missing state can result from an interrupted first setup. Clear any
    # cache that has lost its timestamp map before recycling timestamps.
    if state_path.exists():
        previous = json.loads(state_path.read_text())
    else:
        if cache.exists():
            shutil.rmtree(cache)
        previous = {}
    cache.mkdir(exist_ok=True, mode=0o700)
    serial = max((record[-1] for record in previous.values()), default=0)
    # Reserve one distinct timestamp for each version, including two targets
    # of a Python symlink with equal lengths. CPython stores 32 bits.
    if serial + len(files) >= 2**32:
        shutil.rmtree(cache)
        cache.mkdir(mode=0o700)
        previous, serial = {}, 0
    state = {}
    for name, (kind, digest) in files.items():
        if kind == "link":
            continue
        prior = previous.get(name)
        if prior and prior[:2] == [kind, digest]:
            stamp = prior[-1]
        else:
            serial += 1
            stamp = serial
        state[name] = [kind, digest, stamp]
        os.utime(stage / name, (stamp, stamp))
    # Keep the high-water mark when newer files have been deleted.
    state[""] = [None, None, serial]
    pending = slot / "bytecode-inputs.pending"
    pending.write_text(json.dumps(state))
    pending.replace(state_path)


def _difference(expected: Files, actual: Files) -> str | None:
    paths = sorted(path for path in expected.keys() | actual.keys() if expected.get(path) != actual.get(path))
    return ", ".join(paths[:8]) if paths else None


@dataclass(frozen=True)
class Candidate:
    root: Path
    cache: Path
    commit: str
    candidate: str
    _checkout: Path = field(repr=False)
    _index: bytes = field(repr=False)
    _files: Files = field(repr=False)
    local_only: bool = False

    def _verify_tree(self, root: Path, files: Files, label: str) -> None:
        if _commit(root) != self.commit:
            raise ValueError(f"{label} HEAD 변경")
        if _tracked(root) != self._index:
            raise ValueError(f"{label} Git 인덱스 변경")
        if difference := _difference(self._files, files):
            raise ValueError(f"{label} 후보 파일 변경: {difference}")

    def _verify_source(self) -> None:
        root = self._checkout
        self._verify_tree(root, _scan(root, _source_paths(root)), "작업 트리")

    def verify(self) -> None:
        """Check the private tree and, for regression, the current checkout."""
        try:
            self._verify_tree(self.root, _scan(self.root, _snapshot_paths(self.root)), "회귀 사본")
            if not self.local_only:
                self._verify_source()
        except OSError as error:
            raise ValueError(f"회귀 후보 대조 실패: {error}") from error


def _protect_local_bytecode(stage: Path, files: Files) -> None:
    # Python -I ignores PYTHONPYCACHEPREFIX. Protect only its local write
    # destination, since copytree propagates source modes to mutable fixtures.
    # Privileged writers can bypass modes, so verify() still checks every file.
    parents = {Path(name).parent for name in files if name.endswith(".py")}
    root_fd = os.open(stage, _DIRECTORY)
    try:
        for parent in sorted(parents):
            with _parent_fd(root_fd, parent / "__pycache__") as fd:
                # Exclusive creation also rejects links and existing directories.
                os.mkdir("__pycache__", 0o500, dir_fd=fd)
                cache_fd = os.open("__pycache__", _DIRECTORY, dir_fd=fd)
                try:
                    os.fchmod(cache_fd, 0o500)
                finally:
                    os.close(cache_fd)
    finally:
        os.close(root_fd)


def _restore_stage_directories(parent_fd: int, name: str) -> None:
    # A previous run can leave even the stage root unreadable. Only change
    # directories, never a symlink or a regular file shared with Git.
    info = os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    if not stat.S_ISDIR(info.st_mode):
        return
    if info.st_mode & 0o500 != 0o500:
        if os.chmod in os.supports_follow_symlinks:
            os.chmod(name, 0o700, dir_fd=parent_fd, follow_symlinks=False)
        else:
            # Linux O_PATH pins the directory even without read permission.
            handle = os.open(name, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
            try:
                os.chmod(f"/proc/self/fd/{handle}", 0o700)
            finally:
                os.close(handle)
    fd = os.open(name, _DIRECTORY, dir_fd=parent_fd)
    try:
        if os.fstat(fd).st_mode & 0o700 != 0o700:
            os.fchmod(fd, 0o700)
        with os.scandir(fd) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    _restore_stage_directories(fd, entry.name)
    finally:
        os.close(fd)


def _remove_stage(stage: Path) -> None:
    if stage.is_symlink():
        stage.unlink()
    elif stage.exists():
        fd = os.open(stage.parent, _DIRECTORY)
        try:
            _restore_stage_directories(fd, stage.name)
            shutil.rmtree(stage.name, dir_fd=fd)
        finally:
            os.close(fd)


@contextmanager
def snapshot(root: Path, *, local_only: bool = False) -> Iterator[Candidate]:
    """Keep a fixed candidate and exclusive bytecode cache slot until exit."""
    root = root.resolve()
    with _locked_slot(root) as slot:
        stage, cache = slot / "source", slot / "pycache"
        try:
            try:
                _remove_stage(stage)
                stage.mkdir(mode=0o700)
                commit = _commit(root)
                index = _tracked(root)
                files = _scan(root, _source_paths(root), stage)
                _create_links(stage, files)
                _copy_git(root, stage, commit)
                encoded = json.dumps([commit, hashlib.sha256(index).hexdigest(), files], sort_keys=True)
                identity = "sha256:" + hashlib.sha256(encoded.encode()).hexdigest()
                # A local probe checks the bytes copied and verifies the private tree
                # after execution. It cannot certify a moving checkout.
                candidate = Candidate(stage, cache, commit, identity, root, index, files, local_only)
                candidate._verify_tree(stage, files, "회귀 사본")
                if not local_only:
                    candidate._verify_source()
                _prepare_cache(slot, stage, cache, files)
                # Existing offline fixtures create throwaway settings under
                # this path. Keep it writable along with private Git metadata.
                (stage / ".runtime/test-rig").mkdir(parents=True)
                _protect_local_bytecode(stage, files)
            except OSError as error:
                raise ValueError(f"회귀 후보 준비 실패: {error}") from error
            yield candidate
        finally:
            _remove_stage(stage)
