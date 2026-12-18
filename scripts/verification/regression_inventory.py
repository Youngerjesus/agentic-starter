"""Discover regression candidates from disk without importing test modules."""

import ast
from collections import defaultdict
from pathlib import Path, PurePosixPath
import re
import stat

import yaml

from scripts.verification.regression_approvals import apply_approvals

SEPARATE_DIRS = {
    "tests/codex": ("codex-tooling", "scripts/verify --codex-tooling"),
    "tests/claude": ("claude-tooling", "scripts/verify --claude-tooling"),
    "tests/verification": ("shared-tooling", "scripts/verify --codex-tooling or scripts/verify --claude-tooling"),
    "tests/dev": ("dev", "scripts/verify (default checks)"),
}
SCRIPT_SUFFIXES = {".sh", ".bash", ".zsh", ".js", ".ts", ".mjs", ".rb", ".pl", ".ps1"}
EXTERNAL_CATEGORIES = {"external", "operational", "paid"}
EXTERNAL_MARKS = {"external", "live", "network", "operational", "paid", "production"}
EXTERNAL_MARK_NAME = re.compile(rb"\b(?:" + b"|".join(mark.encode() for mark in sorted(EXTERNAL_MARKS)) + rb")\b")
SCOPE_KEY = re.compile(r"(?:module|requirement):[^/:\s]+\Z")


def _beneath(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory + "/")


def _mapping(value, label):
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{label}: expected a mapping with string keys")
    return value


def _relative(value):
    if not isinstance(value, str):
        raise ValueError(f"expected a repository-relative path, got {value!r}")
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or ".." in path.parts or path.as_posix() != value:
        raise ValueError(f"expected a repository-relative path, got {value!r}")
    return value


def _separate(path, category, reason, command=None):
    return {"path": path, "category": category, "reason": reason, "command": command}


def _roots(root):
    candidates = [root / "tests"]
    requirements = root / "requirements"
    if requirements.is_symlink():
        raise ValueError("requirements: symbolic link cannot be inventoried")
    if requirements.is_dir():
        for directory in sorted(requirements.iterdir()):
            if directory.is_symlink():
                raise ValueError(f"requirements/{directory.name}: symbolic link cannot be inventoried")
            if directory.is_dir():
                candidates.append(directory / "tests")
    return candidates


def _paths(root, errors):
    def on_error(exc):
        where = Path(exc.filename).relative_to(root)
        errors.append(f"{where}: cannot enumerate filesystem ({exc.strerror})")

    for candidate in _roots(root):
        if candidate.is_symlink() or candidate.is_file():
            yield candidate
        elif candidate.is_dir():
            for directory, dirs, files in candidate.walk(on_error=on_error):
                dirs[:] = sorted(name for name in dirs if name not in {"__pycache__", ".pytest_cache"})
                for name in sorted(files):
                    if name not in {".DS_Store", ".gitkeep"} and not name.endswith((".pyc", ".pyo")):
                        yield directory / name


def _test_name(path):
    return path.suffix == ".py" and (path.name.startswith("test_") or path.name.endswith("_test.py"))


def _inspect_python(path, conventional):
    raw = path.read_bytes()
    # Leave normal pytest parsing to the collector. Inspect explicit external marks
    # and the structure of potential nonstandard tests or standalone scripts.
    possible_mark = b"mark" in raw and EXTERNAL_MARK_NAME.search(raw)
    if conventional and not possible_mark:
        return None
    tree = ast.parse(raw, filename=path.name)
    if possible_mark:
        pytest_names = set()
        mark_names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                pytest_names.update(alias.asname or alias.name for alias in node.names if alias.name == "pytest")
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "pytest":
                mark_names.update(alias.asname or alias.name for alias in node.names if alias.name == "mark")
                if any(alias.name == "*" for alias in node.names):
                    mark_names.add("mark")

        def is_mark(expr):
            if isinstance(expr, ast.Name):
                return expr.id in mark_names
            return (
                isinstance(expr, ast.Attribute) and expr.attr == "mark"
                and isinstance(expr.value, ast.Name) and expr.value.id in pytest_names
            )

        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [target.id for target in targets if isinstance(target, ast.Name)]
            if isinstance(node.value, ast.Name) and node.value.id in pytest_names:
                pytest_names.update(names)
            if is_mark(node.value):
                mark_names.update(names)
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in EXTERNAL_MARKS and is_mark(node.value):
                return f"declares a pytest {node.attr} mark; confirm the separate execution method"
    if conventional or path.name in {"conftest.py", "__init__.py"}:
        return None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            return "defines a test outside pytest's filename convention"
        if isinstance(node, ast.ClassDef) and (
            node.name.startswith("Test")
            or any(ast.unparse(base).endswith("TestCase") for base in node.bases)
        ):
            return "defines a test class outside pytest's filename convention"
        if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test):
            return "has a standalone Python entry point"
    if raw.startswith(b"#!") or path.stat().st_mode & stat.S_IXUSR:
        return "has an executable Python entry point"
    return None


class _ConfigLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        keys = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ValueError(f"config/regression.yaml:{key_node.start_mark.line + 1}: use string keys")
            if key in keys:
                raise ValueError(f"config/regression.yaml:{key_node.start_mark.line + 1}: duplicate key {key!r}")
            keys.add(key)
        return super().construct_mapping(node, deep=deep)


def _read_config(root):
    path = root / "config/regression.yaml"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("config/regression.yaml: symbolic link cannot be used")
    if not path.exists():
        return {}
    try:
        config = _mapping(yaml.load(path.read_text(), Loader=_ConfigLoader), str(path.relative_to(root)))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"config/regression.yaml: {exc}") from exc
    unknown = set(config) - {"classifications", "scopes", "approvals", "required_roots"}
    if unknown:
        raise ValueError(f"config/regression.yaml: unknown keys {sorted(unknown)}")
    if "required_roots" in config and config["required_roots"] != []:
        raise ValueError("config/regression.yaml: required_roots only accepts [] for miniature fixtures")
    return config


def _check_required_roots(root, config, apps, errors):
    # Standalone inventory inputs and explicit miniature fixtures may have partial trees.
    if not (root / "scripts/verify").is_file() or "required_roots" in config:
        return
    if not any(path.startswith("tests/") for path in apps):
        errors.append("tests: required directory is missing or contains no app test files")


def _classifications(config):
    for target, rule in _mapping(config.get("classifications", {}), "classifications").items():
        rule = _mapping(rule, target)
        category = rule.get("category")
        if not isinstance(category, str) or category not in {
            "manual", "external", "paid", "operational", "helper", "data", "app-opt-in",
        }:
            raise ValueError(f"{target}: unknown classification {category!r}")
        if set(rule) - {"category", "reason", "command"}:
            raise ValueError(f"{target}: unknown classification fields")
        reason, command = rule.get("reason"), rule.get("command")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"{target}: give the classification reason")
        if category in {"manual", "external", "paid", "operational", "app-opt-in"} and not (
            isinstance(command, str) and command.strip()
        ):
            raise ValueError(f"{target}: give an execution command or describe how to confirm it")
        yield _relative(target), _separate(target, category, reason, command)


def _inventory_paths(root, exact_rules, errors, targets=()):
    rules = sorted(exact_rules.items(), key=lambda item: -len(item[0]))
    apps, separate, group_inputs = set(), [], defaultdict(set)
    for local in _paths(root, errors):
        path = local.relative_to(root).as_posix()
        info = local.lstat()
        if not stat.S_ISREG(info.st_mode):
            errors.append(f"{path}: non-regular test-tree entry cannot be classified")
            separate.append(_separate(path, "unknown", errors[-1]))
            continue
        if targets and not any(_beneath(path, target) for target in targets):
            continue
        parts = local.relative_to(root).parts
        if parts[0] == "requirements":
            group_inputs[parts[1]].add(path)

        tool = next((details for prefix, details in SEPARATE_DIRS.items() if _beneath(path, prefix)), None)
        conventional = _test_name(local)
        rule = exact_rules.get(path)
        if rule is None and not conventional:
            rule = next((rule for prefix, rule in rules if _beneath(path, prefix)), None)
        entry = None
        if tool:
            entry = _separate(path, tool[0], f"Existing {tool[0]} verification scope", tool[1])
        elif rule and rule["category"] != "app-opt-in":
            entry = dict(rule, path=path)
        elif rule and not conventional:
            raise ValueError(f"{path}: app-opt-in requires an exact pytest filename")
        elif local.name in {"conftest.py", "__init__.py"}:
            entry = _separate(path, "helper", "Python package or pytest setup")
        elif local.suffix == ".py":
            diagnostic = None
            try:
                diagnostic = _inspect_python(local, conventional)
            except (OSError, SyntaxError, ValueError) as exc:
                diagnostic = f"cannot inspect Python source: {exc}"
            if diagnostic:
                errors.append(f"{path}: {diagnostic}; classify in config/regression.yaml")
                entry = _separate(path, "unknown", diagnostic)
            elif conventional:
                apps.add(path)
                if rule:
                    entry = dict(rule, path=path)
            else:
                entry = _separate(path, "helper", "Python support module or pytest setup")
        elif local.suffix in SCRIPT_SUFFIXES or info.st_mode & stat.S_IXUSR:
            reason = "unclassified executable; identify its owner and execution command"
            errors.append(f"{path}: {reason} in config/regression.yaml")
            entry = _separate(path, "unknown", reason)
        else:
            entry = _separate(path, "data", "Non-executable test fixture or documentation")
        if entry:
            separate.append(entry)
    return apps, separate, group_inputs


def _automatic_setup(root, files):
    tests = {root / path for path in files}
    # The mandatory plugin can resolve to a package before the .py module.
    # tests/conftest.py also loads the write guard directly by file path.
    for name in ("fast_test_io.py", "fast_test_io/__init__.py"):
        setup = root / "tests" / name
        if setup.exists() or setup.is_symlink():
            yield setup
            tests.add(setup)
    parents = {parent for path in tests for parent in path.parents if parent.is_relative_to(root)}
    # Before pytest_configure sets the file list, pytest loads root/test*/conftest.py.
    initial = {path for path in root.glob("test*") if path.is_dir()}
    for parent in parents | initial | {root}:
        conftest = parent / "conftest.py"
        if conftest.exists() or conftest.is_symlink():
            yield conftest
            if parent.name.isidentifier():
                parents.add(parent)

    # Package.setup can import any collected ancestor, even across namespace
    # directories or when the package directory is not a Python identifier.
    for parent in parents:
        initializer = parent / "__init__.py"
        if initializer.is_file() or initializer.is_symlink():
            yield initializer


def _check_automatic_setup(root, files, exact_rules, errors):
    for local in sorted(set(_automatic_setup(root, files))):
        path = local.relative_to(root).as_posix()
        rule = exact_rules.get(path)
        # Initial test*/conftest.py discovery also reaches outside the inventory roots.
        if any(parent.is_symlink() for parent in local.parents if parent != root and parent.is_relative_to(root)):
            diagnostic = "has a symbolic link in its parent path"
        elif not stat.S_ISREG(local.lstat().st_mode):
            diagnostic = "is not a regular file"
        elif rule and rule["category"] in EXTERNAL_CATEGORIES:
            diagnostic = f"is classified {rule['category']} in config/regression.yaml"
        else:
            try:
                diagnostic = _inspect_python(local, conventional=False)
            except (OSError, SyntaxError, ValueError) as exc:
                diagnostic = f"cannot inspect Python source: {exc}"
        if diagnostic:
            errors.append(f"{path}: automatically imported pytest setup {diagnostic}")


def _default_scopes(path):
    parts = PurePosixPath(path).parts
    if parts[0] == "requirements":
        return [(f"requirement:{parts[1]}", f"requirements/{parts[1]}/tests/")]
    if parts[:2] == ("tests", "regression") and len(parts) >= 4:
        return [(f"module:{parts[2]}", f"tests/regression/{parts[2]}/")]
    if parts[0] == "tests" and len(parts) >= 3:
        return [(f"module:{parts[1]}", f"tests/{parts[1]}/")]
    return []


def _scopes(apps, config, files, recovery, fully_migrated, *, targets=()):
    reasons = defaultdict(lambda: defaultdict(list))
    scope_errors = defaultdict(list)

    def add(scope, target, reason):
        path, separator, nodeid = target.partition("::")
        if targets and not any(_beneath(path, root) for root in targets):
            return
        replacements = recovery.get(path, [])
        if separator:
            replacements = [(old, new) for old, new in replacements if old == target]
        retain_target = path in files and (
            (separator and not replacements) or (not separator and path not in fully_migrated)
        )
        if retain_target:
            reasons[scope][target].append(reason)
        for _, replacement in replacements:
            reasons[scope][replacement].append(f"{reason} (migration from {target})")
        if not (retain_target or replacements):
            scope_errors[scope].append(f"{scope}: {target} matches no active app test; correct config/regression.yaml")

    for path in sorted(apps):
        for scope, reason in _default_scopes(path):
            if path in files or path in recovery:
                add(scope, path, reason)

    for scope, entries in _mapping(config.get("scopes", {}), "scopes").items():
        if not SCOPE_KEY.fullmatch(scope):
            raise ValueError(f"{scope!r}: use module:NAME or requirement:FULL-DIRECTORY")
        if not isinstance(entries, list) or not entries:
            raise ValueError(f"{scope}: expected a nonempty list of target/reason mappings")
        for entry in entries:
            entry = _mapping(entry, scope)
            if set(entry) != {"target", "reason"}:
                raise ValueError(f"{scope}: each scope entry requires target and reason")
            target, reason = entry["target"], entry["reason"]
            if not isinstance(target, str) or not isinstance(reason, str) or not reason.strip():
                raise ValueError(f"{scope}: expected an exact path or nodeid and a reason")
            _relative(target.partition("::")[0])
            if target.endswith("::"):
                raise ValueError(f"{scope}: missing nodeid in {target}")
            add(scope, target, reason)
    return dict(reasons), dict(scope_errors)


def discover(root: Path, *, targets: tuple[str, ...] = ()) -> dict:
    """Return the independent filesystem inventory and exact scope mappings."""
    root = root.resolve()
    config = _read_config(root)
    errors = []
    exact_rules = dict(_classifications(config))
    # Approved migrations can cross target boundaries. Resolve those against
    # the complete inventory before narrowing the execution list.
    if config.get("approvals"):
        targets = ()
    apps, separate, group_inputs = _inventory_paths(root, exact_rules, errors, targets)
    if not targets:
        _check_required_roots(root, config, apps, errors)
    files = set(apps)
    approval = apply_approvals(root, config.get("approvals", {}), files, separate, group_inputs, errors)
    _check_automatic_setup(root, files, exact_rules, errors)
    reasons, scope_errors = _scopes(
        apps, config, files, approval.pop("scope_recovery"), approval.pop("fully_migrated"), targets=targets,
    )
    return {
        "required_roots_disabled": config.get("required_roots") == [],
        "files": sorted(files),
        "separate": sorted(separate, key=lambda entry: entry["path"]),
        "errors": sorted(errors),
        "scopes": {scope: sorted(targets) for scope, targets in sorted(reasons.items())},
        "scope_reasons": reasons,
        "scope_errors": scope_errors,
        **approval,
    }
