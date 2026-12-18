"""Keep legacy bare test imports working with pytest's path-qualified collection."""

from __future__ import annotations

import builtins
from collections import defaultdict
from contextvars import ContextVar
import importlib
from importlib.machinery import BuiltinImporter, FrozenImporter, PathFinder
import json
import os
from pathlib import Path, PurePosixPath
import sys

import pytest
from _pytest.pathlib import _import_module_using_spec, module_name_from_path, resolve_package_path


def _inventory_paths(root: Path, request: Path) -> set[Path]:
    try:
        files = json.loads(request.read_text(encoding="utf-8"))["inventory"]["files"]
        if not isinstance(files, list):
            raise ValueError("inventory.files must be a list")
        paths = set()
        for filename in files:
            relative = PurePosixPath(filename)
            if relative.is_absolute() or ".." in relative.parts or relative.suffix != ".py":
                raise ValueError(f"invalid test path: {filename!r}")
            path = root / relative
            if path.resolve() != path:
                raise ValueError(f"test path must be inside the candidate without aliases: {filename!r}")
            paths.add(path)
        return paths
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise pytest.UsageError(f"Invalid regression request {request}: {exc}") from exc


def _spec_location(spec):
    if spec is None:
        return None
    if spec.origin is None:
        return tuple(Path(path).resolve() for path in (spec.submodule_search_locations or ()))
    if spec.origin in {"built-in", "frozen"}:
        return spec.origin
    return Path(spec.origin).resolve()


class _DuplicateImports:
    def __init__(self, config: pytest.Config, files: set[Path], groups: list[list[Path]]):
        self.root = config.rootpath.resolve()
        # Both pytest and _load_path prepend directories during collection.
        # Their order must never disambiguate imports from a third directory.
        # Match the resolved inventory root even when PYTHONPATH uses an alias.
        self.initial_search_path = tuple(os.path.realpath(entry) for entry in sys.path)
        self.explicit_dirs = set(self.initial_search_path)
        self.dependency_spec = ContextVar("regression_dependency_spec", default=None)
        self.aliases = {}
        self.original_import = builtins.__import__
        self.original_import_module = importlib.import_module
        self.by_name = {paths[0].stem: {path.parent: path for path in paths} for paths in groups}
        self.paths = {path for paths in groups for path in paths}
        directories = {path.parent for path in files}
        directories.update(
            parent
            for path in files for parent in path.parents
            if parent.is_relative_to(self.root) and (parent / "conftest.py").is_file()
        )
        self.test_dirs = {str(directory) for directory in directories}
        self.helpers = _sibling_collisions(directories, files)

    @pytest.hookimpl(tryfirst=True)
    def pytest_pycollect_makemodule(self, module_path, parent):
        if module_path in self.paths:
            return _DuplicateModule.from_parent(parent, path=module_path)

    def __call__(self, name, globals=None, locals=None, fromlist=(), level=0):
        if not level and self._collides(name):
            namespace = globals if globals is not None else sys._getframe(1).f_globals
            target, spec = self._resolve(name, namespace, ordinary=globals is not None)
            if target is not None:
                return self._load_target(name, target, publish=self._caller(namespace) is None)
            # Pin the verified base spec while Python performs the ordinary
            # import, including its package/fromlist semantics and locks.
            token = self.dependency_spec.set(spec)
            try:
                return self.original_import(name, globals, locals, fromlist, level)
            finally:
                self.dependency_spec.reset(token)
        return self.original_import(name, globals, locals, fromlist, level)

    def import_module(self, name, package=None):
        # importlib.import_module bypasses builtins.__import__ entirely.
        if self._collides(name):
            namespace = sys._getframe(1).f_globals
            target, _ = self._resolve(name, namespace, ordinary=False)
            return self._load_target(name, target, publish=self._caller(namespace) is None)
        return self.original_import_module(name, package)

    def _collides(self, name: str) -> bool:
        base = name.partition(".")[0]
        return base in self.by_name or base in self.helpers

    def _caller(self, namespace):
        source = namespace.get("__file__")
        return Path(source).parent if source and os.path.dirname(source) in self.test_dirs else None

    def _resolve(self, name: str, namespace, *, ordinary: bool):
        base = name.partition(".")[0]
        caller = self._caller(namespace)
        candidates = self.by_name.get(base, {}) | self.helpers.get(base, {})
        target = candidates.get(caller) if name == base else None
        explicit = [
            path for directory, path in candidates.items() if str(directory) in self.explicit_dirs
        ]
        if caller is not None and target is None and name == base and len(explicit) == 1:
            return explicit[0], None
        # A path-qualified test module can have a synthetic __package__.
        # Match the on-disk package boundary used by _load_path.
        if ordinary and (target is None or resolve_package_path(Path(namespace["__file__"])) is not None):
            # A real package's relative helpers are not implicitly on sys.path.
            # Discover dependencies independently of collection prepends.
            candidate_dirs = {str(directory) for directory in candidates}
            dependency_path = tuple(entry for entry in self.initial_search_path if entry not in candidate_dirs)
            spec = (BuiltinImporter.find_spec(base) or FrozenImporter.find_spec(base)
                    or PathFinder.find_spec(base, dependency_path))
            location = _spec_location(spec)
            if location is not None and location not in candidates.values():
                if base in sys.modules:
                    cached = getattr(sys.modules[base], "__spec__", None)
                    if _spec_location(cached) != location:
                        raise RuntimeError(f"Regression dependency {base!r} resolved to an unexpected cached module")
                return None, spec
        if name == base:
            if target is not None:
                return target, None
            if len(explicit) == 1:
                return explicit[0], None
        choices = ", ".join(str(path.relative_to(self.root)) for path in sorted(candidates.values()))
        # Even a direct import may run inside an optional dependency's
        # initialization. importorskip must never suppress a name collision.
        kind = " helper" if base in self.helpers else ""
        raise RuntimeError(f"Ambiguous bare regression{kind} import {name!r}: {choices}")

    def find_spec(self, fullname, path=None, target=None):
        spec = self.dependency_spec.get()
        if spec is not None and fullname == spec.name:
            return spec

    def _load_target(self, name, target, *, publish):
        if target.resolve() != target:
            raise ImportError(f"Regression import must be inside the candidate without aliases: {target}")
        module = _load_path(target, self.root, prepend=target in self.paths)
        if publish:
            # importorskip reads sys.modules again after the import. A unique
            # initial path can use the same object as path-qualified collection.
            previous = sys.modules.setdefault(name, module)
            if previous is not module:
                raise RuntimeError(f"Regression import {target} conflicts with the existing module {name!r}")
            self.aliases[name] = module
        return module

    def restore(self) -> None:
        builtins.__import__ = self.original_import
        importlib.import_module = self.original_import_module
        sys.meta_path.remove(self)
        for name, module in self.aliases.items():
            if sys.modules.get(name) is module:
                del sys.modules[name]


def _sibling_collisions(directories: set[Path], files: set[Path]) -> dict[str, dict[Path, Path]]:
    by_name: dict[str, dict[Path, Path]] = defaultdict(dict)
    # Inspect filenames only. Helpers are executed on demand by a bare import.
    for directory in sorted(directories):
        if not directory.is_dir():
            continue
        for path in sorted(directory.iterdir()):
            if path.name in {"conftest.py", "__init__.py"} or path in files:
                continue
            if path.suffix == ".py" and path.is_file():
                by_name[path.stem].setdefault(directory, path)
            elif path.is_dir() and (path / "__init__.py").is_file():
                by_name[path.name][directory] = path / "__init__.py"
    return {name: candidates for name, candidates in by_name.items() if len(candidates) > 1}


def _load_path(path: Path, root: Path, *, prepend: bool = True):
    if prepend:
        # Keep the normal prepend visibility for helpers of a test module,
        # including imports inside test functions after collection.
        package = resolve_package_path(path)
        directory = str(package.parent if package else path.parent)
        if not sys.path or directory != sys.path[0]:
            sys.path.insert(0, directory)
    key = module_name_from_path(path, root)
    previous = sys.modules.get(key)
    module = previous
    if module is None:
        try:
            # Use pytest's assertion-rewriting loader with the full relative
            # path as its key, including when two packages share a name.
            module = _import_module_using_spec(key, path, path.parent, insert_modules=True)
        except BaseException:
            # The path loader can leave a partial module in its cache. Let
            # subsequent imports also see the original failure.
            sys.modules.pop(key, None)
            raise
    if module is None:
        raise ImportError(f"Could not import regression test {path}")
    source = getattr(module, "__file__", None)
    if source != str(path):
        raise ImportError(f"Regression import {path} resolved to {source}")
    return module


class _DuplicateModule(pytest.Module):
    def _getobj(self):
        try:
            module = _load_path(self.path, self.config.rootpath)
        except pytest.skip.Exception as exc:
            if exc.allow_module_level:
                raise
            raise self.CollectError(
                "Use pytest.skip(..., allow_module_level=True) to skip a module"
            ) from exc
        self.config.pluginmanager.consider_module(module)
        return module


@pytest.hookimpl(tryfirst=True)
def pytest_load_initial_conftests(early_config: pytest.Config) -> None:
    request = os.environ.get("VERIFY_REGRESSION_REQUEST")
    if not request:
        raise pytest.UsageError("VERIFY_REGRESSION_REQUEST is required for regression imports")
    files = _inventory_paths(early_config.rootpath.resolve(), Path(request))
    by_name = defaultdict(list)
    for path in sorted(files):
        by_name[path.stem].append(path)
    groups = [paths for paths in by_name.values() if len(paths) > 1]
    duplicates = _DuplicateImports(early_config, files, groups)
    if groups or duplicates.helpers:
        early_config.pluginmanager.register(duplicates)
        early_config.add_cleanup(duplicates.restore)
        sys.meta_path.insert(0, duplicates)
        builtins.__import__ = duplicates
        importlib.import_module = duplicates.import_module
