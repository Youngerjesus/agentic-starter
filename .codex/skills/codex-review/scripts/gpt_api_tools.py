"""
.codex/skills/codex-review/scripts/gpt_api_tools.py
Read-only workspace tools for the gpt-api review backend.

Every tool is scoped to an explicit set of read roots (the reviewed working directory and the canonical review
guidance directory) plus individually allowed files (the sanitized diff attachment). Paths are resolved with realpath,
so `..` and symlink escapes are refused. Secret files are refused by name. Git runs only through a fixed argument
whitelist with external diff, textconv, hooks, fsmonitor and pagers disabled. Every output passes through the
preflight sanitizer's secret redaction and a size cap. Git-quoted names in diff, stat and status output are
decoded before the secret and .git checks; an undecodable name is dropped. `.git` and secret-name checks ignore case
(case-insensitive file systems). Tools honour an overall deadline: it is checked per call and per file in walks,
and a regex grep runs in a child process that is killed when its time is up, so a catastrophic pattern cannot hang
the review. Each git process gets at most min(20 s, time left to the deadline), never below 1 s. A git_diff revision
is resolved endpoint by endpoint to an object id that `git cat-file -t` confirms is a commit, and only those ids reach
`git diff`.
"""

from __future__ import annotations

import fnmatch
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:
    from .sanitizer import PreflightSanitizer, decode_quoted_segments, split_lines_keepends
except ImportError:
    from sanitizer import PreflightSanitizer, decode_quoted_segments, split_lines_keepends

SECRET_FILE_PATTERNS = (
    ".env*", "*.pem", "*.key", "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "*credentials*", "*secret*",
    "auth.json", "*.p12", "*.pfx", "*.keystore", "*.jks", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
)
SKIPPED_WALK_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache"}

TOOL_OUTPUT_MAX_CHARS = 40_000
READ_FILE_MAX_BYTES = 2 * 1024 * 1024
READ_FILE_DEFAULT_LINES = 400
READ_FILE_MAX_LINES = 800
READ_LINE_MAX_CHARS = 2_000
LIST_DIR_MAX_ENTRIES = 500
GREP_DEFAULT_RESULTS = 100
GREP_MAX_RESULTS = 300
GREP_MAX_FILES = 20_000
GREP_MAX_FILE_BYTES = 1024 * 1024
GREP_MAX_PATTERN_CHARS = 500
GREP_REGEX_MAX_S = 15.0  # wall-time cap of one regex grep child process
GREP_CHILD_GRACE_S = 1.0  # extra time before a regex grep child that ignored its own deadline is killed
GIT_TIMEOUT_S = 20.0  # per git process, further capped by the time left to the overall deadline
GIT_MIN_TIMEOUT_S = 1.0
GIT_LOG_MAX = 50
# Commit-ish refs and ranges only: no ':' (blob/tree paths such as HEAD:server.pem), no options, no pathspecs.
_REVISION = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./~^@{}-]{0,199}$")
_OBJECT_ID = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_DIFF_PATH_LINE = re.compile(
    r"^(diff --git |diff --cc |diff --combined |--- |\+\+\+ |rename from |rename to |copy from |copy to )")
_UNMERGED_PATH = "* Unmerged path "

# OpenAI Responses API function tools (flat: name, description and parameters beside "type").
TOOL_SPECS: List[Dict[str, Any]] = [
    {"type": "function", "name": "read_file",
        "description": "Read a text file by line range (1-based, inclusive). Paths are relative to the reviewed "
                       f"workspace or absolute inside an allowed root. At most {READ_FILE_MAX_LINES} lines per call.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "start_line": {"type": "integer", "minimum": 1},
            "end_line": {"type": "integer", "minimum": 1},
        }, "required": ["path"], "additionalProperties": False}},
    {"type": "function", "name": "list_dir",
        "description": "List one directory (non-recursive). Directories end with '/'. Secret files are hidden.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                       "additionalProperties": False}},
    {"type": "function", "name": "grep",
        "description": "Search text files under a path for a fixed string (default) or a Python regular expression. "
                       f"Returns path:line:text, at most {GREP_MAX_RESULTS} matches.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string"},
            "regex": {"type": "boolean"},
            "ignore_case": {"type": "boolean"},
            "max_results": {"type": "integer", "minimum": 1},
        }, "required": ["pattern"], "additionalProperties": False}},
    {"type": "function", "name": "git_status",
        "description": "Read-only `git status --porcelain` of the reviewed workspace.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"type": "function", "name": "git_diff",
        "description": "Read-only git diff of the reviewed workspace: working tree (default), staged, or against one "
                       "revision or range (e.g. 'main', 'HEAD~3', 'main...HEAD'); optionally limited to paths. "
                       "Secret files and ignored paths are filtered out.",
        "parameters": {"type": "object", "properties": {
            "staged": {"type": "boolean"},
            "revision": {"type": "string"},
            "paths": {"type": "array", "items": {"type": "string"}},
            "stat_only": {"type": "boolean"},
        }, "additionalProperties": False}},
    {"type": "function", "name": "git_log",
        "description": f"Read-only one-line git log (at most {GIT_LOG_MAX} commits), optionally for one path.",
        "parameters": {"type": "object", "properties": {
            "max_count": {"type": "integer", "minimum": 1},
            "path": {"type": "string"},
        }, "additionalProperties": False}},
]


class ToolRefused(Exception):
    """A tool call outside the read-only boundary; the message is safe to return to the model."""


def is_secret_name(name: str) -> bool:
    lowered = name.casefold()
    return any(fnmatch.fnmatch(lowered, pattern) for pattern in SECRET_FILE_PATTERNS)


def is_git_dir_name(name: str) -> bool:
    return name.casefold() == ".git"


def is_skipped_dir(name: str) -> bool:
    return name.casefold() in SKIPPED_WALK_DIRS


def _names_protected_path(text: str) -> bool:
    """True when any path-like token of a diff header, stat or status line names a secret file or a .git path part.

    Git C-quotes names with control characters, quotes or backslashes (and non-ASCII bytes unless core.quotePath is
    off), so quoted names are decoded first; a name that cannot be decoded counts as protected (fail closed). Every
    whitespace- and '/'-separated piece is checked, so a name containing ' b/' or ' -> ' cannot hide a part."""
    try:
        text = decode_quoted_segments(text)
    except ValueError:
        return True
    for token in text.replace('"', " ").split():
        for part in token.split("/"):
            if part and (is_git_dir_name(part) or is_secret_name(part)):
                return True
    return False


def _lines(text: str) -> List[str]:
    """Lines of git output without their '\n', split on '\n' only (see split_lines_keepends)."""
    return [line[:-1] if line.endswith("\n") else line for line in split_lines_keepends(text)]


def _unquoted_name_protected(name: str) -> bool:
    """A name git printed unquoted: protected when its raw or its quote-decoded reading is (or it cannot decode)."""
    return _names_protected_path(name) or any(
        part and (is_git_dir_name(part) or is_secret_name(part)) for token in name.split() for part in token.split("/"))


def filter_protected_diff(diff: str) -> Tuple[str, int]:
    """Drop every file section whose header names a secret or .git path on either side, and every
    `* Unmerged path` line naming one. Returns (diff, dropped)."""
    kept: List[str] = []
    section: List[str] = []
    dropped = 0

    def flush() -> None:
        nonlocal dropped
        header = []
        for line in section:
            if line.startswith("@@"):
                break  # hunk content follows; a removed "-- x" line must not read as a header
            if _DIFF_PATH_LINE.match(line):
                header.append(line)
        if any(_names_protected_path(_DIFF_PATH_LINE.sub("", line, count=1)) for line in header):
            dropped += 1
        else:
            kept.extend(section)

    for line in split_lines_keepends(diff):
        if line.startswith(_UNMERGED_PATH) and _unquoted_name_protected(line[len(_UNMERGED_PATH):].rstrip("\n")):
            dropped += 1
        elif line.startswith("diff --git ") or line.startswith("diff --cc ") or line.startswith("diff --combined "):
            flush()
            section = [line]
        elif section:
            section.append(line)
        else:
            kept.append(line)
    flush()
    return "".join(kept), dropped


def filter_protected_stat(stat: str) -> Tuple[str, int]:
    kept, dropped = [], 0
    for line in _lines(stat):
        name = line.rsplit("|", 1)[0] if "|" in line else ""  # a name may itself contain '|'
        if name and _names_protected_path(name.replace("=>", " ").replace("{", " ").replace("}", " ")):
            dropped += 1
        else:
            kept.append(line)
    return "\n".join(kept), dropped


class ReadOnlyWorkspace:
    def __init__(
        self,
        workspace_root: Path | str,
        extra_roots: Sequence[Path | str] = (),
        extra_files: Sequence[Path | str] = (),
        ignore_file: Optional[Path | str] = None,
        scrub: Optional[Callable[[str], str]] = None,
        git_runner: Optional[Callable[[List[str], str, float], Tuple[int, str, str]]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.root = Path(os.path.realpath(workspace_root))
        roots = [self.root]
        for extra in extra_roots:
            real = Path(os.path.realpath(extra))
            if real not in roots:
                roots.append(real)
        self.roots = roots
        self.extra_files = {Path(os.path.realpath(p)) for p in extra_files}
        self.ignore_file = ignore_file
        self._scrub = scrub or (lambda text: text)
        self._git_runner = git_runner or _run_git
        self._redactor = PreflightSanitizer()
        self._clock = clock
        self._deadline: Optional[float] = None

    # ---- path policy ----
    def resolve(self, raw: Optional[str], *, default_root: bool = True) -> Path:
        if raw is None or not str(raw).strip():
            if default_root:
                return self.root
            raise ToolRefused("path is required")
        text = str(raw).strip()
        if "\x00" in text:
            raise ToolRefused("path contains a NUL byte")
        candidate = Path(text)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        real = Path(os.path.realpath(candidate))
        if real in self.extra_files:
            return real
        for root in self.roots:
            if real == root or root in real.parents:
                relative = real.relative_to(root).parts
                if any(is_git_dir_name(part) for part in relative):
                    raise ToolRefused(f"refused: {text} is inside a .git directory")
                if any(is_secret_name(part) for part in relative):
                    raise ToolRefused(f"refused: {text} is a secret file")
                return real
        raise ToolRefused(f"refused: {text} resolves outside the reviewed workspace")

    def display(self, path: Path) -> str:
        if path == self.root or self.root in path.parents:
            return path.relative_to(self.root).as_posix() or "."
        return str(path)

    def _finish(self, text: str) -> str:
        redacted, _, _ = self._redactor.redact_secrets(text)
        redacted = self._scrub(redacted)
        if len(redacted) > TOOL_OUTPUT_MAX_CHARS:
            redacted = redacted[:TOOL_OUTPUT_MAX_CHARS] + (
                f"\n[truncated at {TOOL_OUTPUT_MAX_CHARS} characters; narrow the request]")
        return redacted

    def _remaining(self) -> Optional[float]:
        return None if self._deadline is None else self._deadline - self._clock()

    def _check_deadline(self) -> None:
        remaining = self._remaining()
        if remaining is not None and remaining <= 0:
            raise ToolRefused("refused: the review's overall --timeout was reached during this tool call")

    # ---- dispatch ----
    def call(self, name: str, arguments: Any, deadline: Optional[float] = None) -> Tuple[str, str]:
        """Run one tool call. Returns (status, output) with status ok | refused | error.

        `deadline` is an absolute time on this workspace's clock; past it the call is refused and walks stop."""
        handlers = {
            "read_file": self.read_file, "list_dir": self.list_dir, "grep": self.grep,
            "git_status": self.git_status, "git_diff": self.git_diff, "git_log": self.git_log,
        }
        handler = handlers.get(name)
        if handler is None:
            return "refused", f"refused: unknown tool {name!r}"
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments) if arguments.strip() else {}
            except json.JSONDecodeError as exc:
                return "error", f"error: arguments are not valid JSON ({exc})"
        if not isinstance(arguments, dict):
            return "error", "error: arguments must be a JSON object"
        self._deadline = deadline
        try:
            self._check_deadline()
            return "ok", self._finish(handler(**arguments))
        except ToolRefused as exc:
            return "refused", self._finish(str(exc))
        except TypeError as exc:
            return "error", self._finish(f"error: bad arguments for {name}: {exc}")
        except (OSError, ValueError, re.error) as exc:
            return "error", self._finish(f"error: {type(exc).__name__}: {exc}")
        finally:
            self._deadline = None

    # ---- tools ----
    def read_file(self, path: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> str:
        target = self.resolve(path, default_root=False)
        if not target.is_file():
            raise ToolRefused(f"not a regular file: {path}")
        size = target.stat().st_size
        if size > READ_FILE_MAX_BYTES:
            raise ToolRefused(f"refused: {path} is {size} bytes (limit {READ_FILE_MAX_BYTES}); use grep")
        data = target.read_bytes()
        if b"\x00" in data[:8192]:
            raise ToolRefused(f"refused: {path} looks binary")
        lines = data.decode("utf-8", "replace").splitlines()
        start = max(1, int(start_line or 1))
        end = int(end_line) if end_line else start + READ_FILE_DEFAULT_LINES - 1
        end = min(end, start + READ_FILE_MAX_LINES - 1, len(lines))
        out = [f"{self.display(target)} (lines {start}-{end} of {len(lines)})"]
        for number in range(start, end + 1):
            line = lines[number - 1]
            if len(line) > READ_LINE_MAX_CHARS:
                line = line[:READ_LINE_MAX_CHARS] + " [line truncated]"
            out.append(f"{number}\t{line}")
        return "\n".join(out)

    def list_dir(self, path: Optional[str] = None) -> str:
        target = self.resolve(path)
        if not target.is_dir():
            raise ToolRefused(f"not a directory: {path}")
        entries = []
        for entry in sorted(os.scandir(target), key=lambda e: e.name):
            if is_git_dir_name(entry.name) or is_secret_name(entry.name):
                continue
            entries.append(entry.name + ("/" if entry.is_dir(follow_symlinks=False) else ""))
        shown = entries[:LIST_DIR_MAX_ENTRIES]
        suffix = [f"... {len(entries) - len(shown)} more entries"] if len(entries) > len(shown) else []
        return "\n".join([f"{self.display(target)}/"] + shown + suffix)

    def grep(self, pattern: str, path: Optional[str] = None, regex: bool = False, ignore_case: bool = False,
             max_results: Optional[int] = None) -> str:
        if not isinstance(pattern, str) or not pattern:
            raise ToolRefused("pattern is required")
        if len(pattern) > GREP_MAX_PATTERN_CHARS:
            raise ToolRefused(f"refused: pattern longer than {GREP_MAX_PATTERN_CHARS} characters")
        flags = re.IGNORECASE if ignore_case else 0
        re.compile(pattern if regex else re.escape(pattern), flags)  # report a bad regex before walking
        limit = max(1, min(int(max_results or GREP_DEFAULT_RESULTS), GREP_MAX_RESULTS))
        target = self.resolve(path)
        files = [target] if target.is_file() else self._walk(target)
        notes: List[str] = []
        if len(files) > GREP_MAX_FILES:
            files = files[:GREP_MAX_FILES]
            notes.append(f"[stopped after {GREP_MAX_FILES} files; narrow the path]")
        pairs = [(self.display(f), str(f)) for f in files]
        if regex:
            matches, stopped = self._grep_in_child(pattern, flags, pairs, limit)
        else:
            remaining = self._remaining()
            wall = None if remaining is None else time.monotonic() + remaining
            matches, stopped = scan_files(pattern, flags, False, pairs, limit, wall)
        if stopped == "deadline":
            notes.append("[stopped: the review's overall --timeout was reached; results are partial]")
        elif stopped == "limit":
            notes.append(f"[result cap {limit} reached]")
        lines = matches + notes
        return "\n".join(lines) if lines else "no matches"

    def _grep_in_child(self, pattern: str, flags: int, pairs: List[Tuple[str, str]],
                       limit: int) -> Tuple[List[str], str]:
        remaining = self._remaining()
        budget = GREP_REGEX_MAX_S if remaining is None else max(0.0, min(GREP_REGEX_MAX_S, remaining))
        if budget <= 0:
            raise ToolRefused("refused: the review's overall --timeout was reached during this tool call")
        request = json.dumps({"pattern": pattern, "flags": flags, "files": pairs, "limit": limit,
                              "budget_s": budget})
        command = [sys.executable, "-I", "-c",
                   "import sys; sys.path.insert(0, sys.argv[1]); import gpt_api_tools; gpt_api_tools._scan_main()",
                   str(Path(__file__).resolve().parent)]
        try:
            proc = subprocess.run(command, input=request, capture_output=True, text=True, errors="replace",
                                  timeout=budget + GREP_CHILD_GRACE_S)
        except subprocess.TimeoutExpired:
            raise ToolRefused(f"refused: regex grep exceeded {budget:.1f}s and was stopped; use a simpler pattern "
                              "or a fixed string") from None
        if proc.returncode != 0:
            raise ToolRefused(f"refused: regex grep failed: {proc.stderr.strip()[-300:]}")
        result = json.loads(proc.stdout)
        if result["stopped"] == "deadline" and (remaining is None or budget < remaining):
            raise ToolRefused(f"refused: regex grep exceeded {budget:.1f}s and was stopped; use a simpler pattern "
                              "or a fixed string")
        return list(result["matches"]), str(result["stopped"])

    def _walk(self, top: Path) -> List[Path]:
        found: List[Path] = []
        for dirpath, dirnames, filenames in os.walk(top, followlinks=False):
            self._check_deadline()
            dirnames[:] = sorted(d for d in dirnames if not is_skipped_dir(d) and not is_secret_name(d))
            for name in sorted(filenames):
                if is_secret_name(name):
                    continue
                candidate = Path(dirpath) / name
                try:
                    found.append(self.resolve(str(candidate)))
                except ToolRefused:
                    continue
                if len(found) > GREP_MAX_FILES:
                    return found
        return found

    # ---- git (fixed whitelist) ----
    def _git_timeout(self) -> float:
        """GIT_TIMEOUT_S, or the time left to the overall deadline when that is shorter (never below 1 s)."""
        remaining = self._remaining()
        return GIT_TIMEOUT_S if remaining is None else max(GIT_MIN_TIMEOUT_S, min(GIT_TIMEOUT_S, remaining))

    def _run(self, args: List[str]) -> Tuple[int, str, str]:
        self._check_deadline()
        return self._git_runner(args, str(self.root), self._git_timeout())

    def _git(self, args: List[str]) -> str:
        code, out, err = self._run(args)
        if code != 0:
            raise ToolRefused(f"git exited {code}: {err.strip()[:500]}")
        return out

    def _git_paths(self, paths: Optional[Sequence[str]]) -> List[str]:
        if paths is None:
            return []
        if isinstance(paths, str) or not isinstance(paths, (list, tuple)):
            raise ToolRefused("paths must be an array of strings")
        resolved = []
        for raw in paths[:50]:
            real = self.resolve(str(raw), default_root=False)
            if real != self.root and self.root not in real.parents:
                raise ToolRefused(f"refused: {raw} is outside the git workspace")
            resolved.append(real.relative_to(self.root).as_posix() or ".")
        return resolved

    def git_status(self) -> str:
        out = self._git(["status", "--porcelain=v1", "--untracked-files=normal"])
        kept = [line for line in _lines(out) if not _names_protected_path(line[3:].replace(" -> ", " "))]
        return "\n".join(kept) if kept else "clean"

    def git_diff(self, staged: bool = False, revision: Optional[str] = None, paths: Optional[Sequence[str]] = None,
                 stat_only: bool = False) -> str:
        # Fixed prefixes so diff.noprefix / diff.mnemonicPrefix cannot change the headers the filters parse.
        args = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--src-prefix=a/", "--dst-prefix=b/"]
        if stat_only:
            args.append("--stat")
        if staged:
            args.append("--cached")
        if revision:
            args.append(self._resolve_revision(revision))
        args.append("--")
        args.extend(self._git_paths(paths))
        out = self._git(args)
        if stat_only:
            stat, dropped = filter_protected_stat(out)
            note = f"\n[filtered out {dropped} secret/.git line(s)]" if dropped else ""
            return (stat or "no changes") + note
        out, dropped = filter_protected_diff(out)
        sanitized = PreflightSanitizer().sanitize(out, ignore_file_path=self.ignore_file)
        filtered = dropped + len(sanitized.audit_log.excluded_files)
        note = f"\n[filtered out {filtered} secret/ignored file(s)]" if filtered else ""
        return (sanitized.sanitized_diff or "no changes") + note

    def _resolve_revision(self, revision: Any) -> str:
        """The revision or range with every endpoint replaced by its verified commit object id."""
        if not isinstance(revision, str) or not _REVISION.match(revision):
            raise ToolRefused("refused: revision must be a commit ref or range (no options, no ':' paths)")
        separator = "..." if "..." in revision else ".."
        endpoints = revision.split(separator, 1) if separator in revision else [revision]
        if any(endpoint and (not _REVISION.match(endpoint) or ".." in endpoint) for endpoint in endpoints):
            raise ToolRefused("refused: revision must be a commit ref or range (no options, no ':' paths)")
        # git diff gets the verified object ids, never the model's text (an empty range side stays HEAD).
        return separator.join(self._commit_id(endpoint) if endpoint else "" for endpoint in endpoints)

    def _commit_id(self, endpoint: str) -> str:
        """Resolve one endpoint to an object id and require that object to be a commit."""
        code, out, _ = self._run(["rev-parse", "--verify", "--quiet", "--end-of-options", endpoint + "^{commit}"])
        oid = out.strip()
        if code != 0 or not _OBJECT_ID.match(oid):
            raise ToolRefused(f"refused: {endpoint!r} is not a commit")
        code, out, _ = self._run(["cat-file", "-t", oid])
        if code != 0 or out.strip() != "commit":
            raise ToolRefused(f"refused: {endpoint!r} is not a commit")
        return oid

    def git_log(self, max_count: Optional[int] = None, path: Optional[str] = None) -> str:
        count = max(1, min(int(max_count or 20), GIT_LOG_MAX))
        args = ["log", "--oneline", "--no-decorate", "--no-color", f"--max-count={count}", "--"]
        args.extend(self._git_paths([path]) if path else [])
        return self._git(args) or "no commits"


def _run_git(args: List[str], cwd: str, timeout_s: float = GIT_TIMEOUT_S) -> Tuple[int, str, str]:
    command = [
        "git", "--no-pager",
        "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.quotePath=false",
        *args,
    ]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_PAGER="cat", GIT_CONFIG_NOSYSTEM="1",
               GIT_LITERAL_PATHSPECS="1")
    try:
        proc = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors="replace", timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return 124, "", f"git timed out after {timeout_s:.1f}s"
    except OSError as exc:
        return 127, "", f"git could not start: {exc}"
    return proc.returncode, proc.stdout, proc.stderr


def scan_files(pattern: str, flags: int, regex: bool, files: Sequence[Tuple[str, str]], limit: int,
               wall_deadline: Optional[float]) -> Tuple[List[str], str]:
    """Match lines of the given (display, path) files. Returns (matches, stopped) with stopped '' | limit | deadline.

    Only the first READ_LINE_MAX_CHARS characters of a line are matched; the wall-time deadline is checked per file
    and every 1,000 lines."""
    compiled = re.compile(pattern if regex else re.escape(pattern), flags)
    matches: List[str] = []
    for display, path in files:
        if wall_deadline is not None and time.monotonic() >= wall_deadline:
            return matches, "deadline"
        try:
            if os.stat(path).st_size > GREP_MAX_FILE_BYTES:
                continue
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError:
            continue
        if b"\x00" in data[:8192]:
            continue
        for number, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            if number % 1000 == 0 and wall_deadline is not None and time.monotonic() >= wall_deadline:
                return matches, "deadline"
            if compiled.search(line[:READ_LINE_MAX_CHARS]):
                matches.append(f"{display}:{number}:{line[:300]}")
                if len(matches) >= limit:
                    return matches, "limit"
    return matches, ""


def _scan_main() -> None:
    """Entry point of the regex grep child process: request JSON on stdin, result JSON on stdout."""
    request = json.loads(sys.stdin.read())
    matches, stopped = scan_files(request["pattern"], int(request["flags"]), True,
                                  [tuple(pair) for pair in request["files"]], int(request["limit"]),
                                  time.monotonic() + float(request["budget_s"]))
    sys.stdout.write(json.dumps({"matches": matches, "stopped": stopped}))
