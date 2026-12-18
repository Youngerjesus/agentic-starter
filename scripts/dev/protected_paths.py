"""Claude Code PreToolUse hook for owner-configured protected paths."""

from __future__ import annotations

import glob as globbing
import json
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_VARIABLE = "CLAUDE_PROTECTED_PATHS_FILE"
PATH_GROUPS = ("files", "directories", "sqlite_databases")
SQLITE_SUFFIXES = ("-wal", "-shm", "-journal")
WRITE_TOOLS = {"Write": "file_path", "Edit": "file_path", "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
READERS = {"cat", "less", "more", "head", "tail", "wc", "ls", "stat", "file", "grep", "egrep", "fgrep", "rg", "ag",
           "diff", "cmp", "du", "df", "tree", "realpath", "readlink", "basename", "dirname", "pwd", "echo", "printf",
           "true", "false", "test", "[", "which", "type", "md5", "md5sum", "shasum", "sha1sum", "sha256sum", "jq",
           "sort", "cut", "tr", "nl", "od", "hexdump", "strings", "column", "comm", "paste", "fold", "date",
           "find", "lsof", "ps", "pgrep", "whoami", "id", "uname", "sleep", "wait", "exit", "fd", "bat", "yq",
           "plutil", "otool", "sw_vers", "launchctl"}
# Reader options that write a file or run another program: the command is then read like any other.
READER_WRITES = {"find": ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"),
                 "launchctl": ("load", "unload", "bootstrap", "bootout", "kickstart",
                                                           "kill", "start", "stop", "enable", "disable", "submit")}
TARGET_LAST = {"cp", "ln", "install", "rsync", "scp", "ditto", "mv"}   # the last operand (or -t) is written, the rest read
HOLDER_REFUSED = {"rm", "rmdir", "find"}   # may delete or move a directory holding a protected path
INTERPRETERS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "perl", "ruby", "node", "deno", "bun", "osascript", "awk",
                "gawk", "nawk", "sqlite3", "duckdb", "php", "lua", "rscript", "swift", "tclsh", "expect", "xargs",
                "parallel", "eval", "source", "."}
PYTHON = re.compile(r"python(\d+(\.\d+)?)?w?")
KEYWORDS = {"if", "then", "else", "elif", "fi", "do", "done", "while", "until", "!", "{", "}", "esac"}
LOOP_HEADS = {"for", "case", "select", "function"}   # their words are values, not a command
WRAPPERS = {"env": {"-u", "-C", "-P"}, "nohup": set(), "time": set(), "command": set(), "exec": set(),
            "builtin": set(), "nice": {"-n"}, "sudo": {"-u", "-g", "-C", "-h", "-p"}, "timeout": {"-s", "-k"},
            "gtimeout": {"-s", "-k"}, "stdbuf": {"-i", "-o", "-e"}, "caffeinate": {"-t", "-w"}, "noglob": set()}
TIMEOUTS = {"timeout", "gtimeout"}   # their first operand is a duration
RUNNERS = {"uv": "run", "poetry": "run", "pipenv": "run", "pdm": "run"}
CHANGE_DIR = {"cd", "pushd", "popd"}
GIT_READ = {"status", "log", "show", "diff", "rev-parse", "ls-files", "ls-tree", "cat-file", "describe", "blame",
            "shortlog", "grep", "merge-base", "rev-list", "for-each-ref", "name-rev", "show-ref", "count-objects",
            "whatchanged", "version", "help", "check-ignore", "var", "cherry", "range-diff"}
GIT_LISTING = {"-l", "--list", "-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "--show-current",
               "--contains", "--merged", "--no-merged", "--sort", "--format", "--points-at", "--column", "--no-column"}
GIT_VALUE_GLOBALS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--exec-path",
                     "--super-prefix"}
GIT_LOOSE_GLOBALS = {"-c", "--config-env", "--exec-path", "-p", "--paginate"}   # run programs or set hooks
GIT_OUTPUTS = {"--output", "--output-directory"}
FEEDERS = {"echo", "printf", "cat"}
GIT_MESSAGES = {"-m", "--message", "-F", "--file", "-C", "-c", "--reuse-message", "--reedit-message", "--template",
                "--author", "--date", "--trailer", "--cleanup"}
SEPARATORS = {";", "&&", "||", "|", "|&", "&", ";;", "(", ")"}
WRITE_REDIRECTS = {">", ">>", ">|", "&>", "&>>", "<>"}
OPERATORS = sorted({"&&", "||", ";;", "|&", "&>>", "&>", ">>", ">|", ">&", "<<<", "<<", "<>", "<&", ">", "<", "|",
                    "&", ";", "(", ")"}, key=len, reverse=True)
OPERATOR_START = set("&|;<>()")
UNKNOWN = "$__guard_unknown__"   # stands for a substitution's output
GLOB_CHARS = set("*?[")
class Refused(Exception):
    pass


def fold(text: str) -> str:
    """macOS folders ignore case and Unicode normalization: compare what the disk would open as the same."""
    return unicodedata.normalize("NFC", text).casefold()


def inside(path: str, folder: str) -> bool:
    folder = folder.rstrip("/") or "/"
    return path == folder or path.startswith(folder if folder == "/" else folder + "/")


def forms(path: str) -> tuple[str, ...]:
    """The written form (``..`` folded away) and the physical form (links followed), folded."""
    normal = os.path.normpath(path)
    return tuple(dict.fromkeys((fold(normal), fold(os.path.realpath(path)))))


def git_absolute_path(folder: str, stores: dict[str, str | None], *query: str) -> str | None:
    args = ["git", "-C", folder]
    for name, path in stores.items():
        if path is not None:
            args.extend([name, path])
    try:
        out = subprocess.run([*args, "rev-parse", "--path-format=absolute", *query],
                             capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    text = out.stdout.strip()
    return text if out.returncode == 0 and text.startswith("/") else None


@dataclass(frozen=True)
class ProtectedPaths:
    files: frozenset[str] = frozenset()
    directories: frozenset[str] = frozenset()

    def contains(self, path: str) -> bool:
        return any(inside(form, folder) for form in forms(path) for folder in self.directories)

    @property
    def active(self) -> bool:
        return bool(self.files or self.directories)


def absolute(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{label}에 절대 경로 문자열이 필요합니다")
    path = os.path.expanduser(value)
    if not os.path.isabs(path):
        raise ValueError(f"{label}에 절대 경로가 필요합니다: {value}")
    return path


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"중복 키: {key}")
        result[key] = value
    return result


def load_paths() -> ProtectedPaths:
    if CONFIG_VARIABLE not in os.environ:
        return ProtectedPaths()
    name = os.environ[CONFIG_VARIABLE]
    try:
        config = absolute(name, CONFIG_VARIABLE)
        if not Path(config).is_file():
            raise ValueError("설정 경로에 읽을 수 있는 일반 파일이 필요합니다")
        raw = json.loads(Path(config).read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
        if not isinstance(raw, dict) or raw.keys() - set(PATH_GROUPS):
            raise ValueError(f"{', '.join(PATH_GROUPS)} 키만 허용하는 JSON 객체가 필요합니다")
        paths = {}
        for group in PATH_GROUPS:
            values = raw.get(group, [])
            if not isinstance(values, list):
                raise ValueError(f"{group}에 경로 목록이 필요합니다")
            paths[group] = [absolute(value, group) for value in values]
            for path in paths[group]:
                if os.path.exists(path):
                    expected = os.path.isdir if group == "directories" else os.path.isfile
                    if not expected(path):
                        raise ValueError(f"{group}에 맞는 경로 종류가 아닙니다: {path}")
    except (OSError, ValueError) as error:
        raise Refused(f"보호 경로 설정을 읽을 수 없습니다 ({name!r}): {error}") from error
    side_files = [
        spelling.rstrip("/") + suffix
        for db in paths["sqlite_databases"]
        for spelling in {db, os.path.realpath(db)}
        for suffix in SQLITE_SUFFIXES
    ]
    files = paths["files"] + paths["sqlite_databases"] + side_files
    directories = frozenset(form for path in paths["directories"] for form in forms(path))
    if files or directories:
        files.append(config)
    return ProtectedPaths(frozenset(form for path in files for form in forms(path)), directories)


def resolve(text: str, cwd: str | None) -> str | None:
    """Absolute, ``~`` expanded; None when the folder a relative path is read from is unknown."""
    if text.startswith("~"):
        text = os.path.expanduser(text)
    if text.startswith("/"):
        return text
    return None if cwd is None else os.path.join(cwd, text)


def path_refusal(path: str, protected: ProtectedPaths, holder: bool = False) -> str | None:
    targets = forms(path)
    if any(target in protected.files for target in targets):
        return f"보호 파일에 쓸 수 없습니다: {path}"
    if any(inside(t, d) for t in targets for d in protected.directories):
        return f"보호 폴더에 쓸 수 없습니다: {path}"
    if holder and any(inside(p, t) for t in targets for p in protected.files | protected.directories):
        return f"보호 경로가 든 폴더 전체에 쓸 수 없습니다: {path}"
    return None


def text_refusal(text: str, protected: ProtectedPaths) -> str | None:
    """Find explicit protected path spellings in shell assignments and opaque code."""
    home = fold(os.path.expanduser("~"))
    folded = fold(text)
    for path in sorted(protected.files | protected.directories):
        spellings = [path]
        if path.startswith(home + "/"):
            spellings.append("~" + path[len(home):])
        end = r"(?=$|[\s'\";,()<>|&])"
        if path in protected.directories:
            end = r"(?=$|[/\s'\";,()<>|&])"
        for spelling in spellings:
            if re.search(r"(?<![\w/~.\-])" + re.escape(spelling) + end, folded):
                return f"실행할 코드·입력에 보호 경로가 들어 있습니다(쓰기일 수 있어 막습니다): {spelling}"
    return None


# --- shell: tokens --------------------------------------------------------------------------------------------------

@dataclass
class Tokens:
    items: list[tuple[str, str, int]] = field(default_factory=list)   # (kind, text, here-document index or -1)
    substitutions: dict[int, list[str]] = field(default_factory=dict)
    bodies: list[str] = field(default_factory=list)


def _closing(command: str, start: int) -> int:
    """The index of the ``)`` closing the ``(`` just before ``start``."""
    depth, index = 1, start
    while index < len(command):
        ch = command[index]
        if ch == "\\":
            index += 2
            continue
        if ch in "'\"`":
            end = command.find(ch, index + 1)
            if end < 0:
                raise Refused("따옴표가 닫히지 않은 명령입니다")
            index = end + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return index
        index += 1
    raise Refused("괄호가 닫히지 않은 명령입니다")


def tokenize(command: str) -> Tokens:
    out = Tokens()
    word, started, plain_digits, index = "", False, True, 0
    pending: list[tuple[str, bool]] = []   # here-document delimiters waiting for the next line break
    substitutions: list[str] = []

    def end() -> None:
        nonlocal word, started, plain_digits
        if started:
            if substitutions:
                out.substitutions[len(out.items)] = substitutions.copy()
                substitutions.clear()
            out.items.append(("word", word, -1))
        word, started, plain_digits = "", False, True

    def add(text: str, digits: bool = False) -> None:
        nonlocal word, started, plain_digits
        word, started = word + text, True
        plain_digits = plain_digits and digits

    def substitution(start: int, stop: int) -> None:
        substitutions.append(command[start:stop])
        add(UNKNOWN)

    while index < len(command):
        ch = command[index]
        if ch in " \t":
            end()
            index += 1
        elif ch == "\n":
            end()
            out.items.append(("op", ";", -1))
            index += 1
            for delimiter, strip in pending:
                lines = []
                while index < len(command):
                    stop = command.find("\n", index)
                    stop = len(command) if stop < 0 else stop
                    line = command[index:stop]
                    index = stop + 1
                    if (line.lstrip("\t") if strip else line) == delimiter:
                        break
                    lines.append(line)
                out.bodies.append("\n".join(lines))
            pending = []
        elif ch == "#" and not started:
            stop = command.find("\n", index)
            index = len(command) if stop < 0 else stop
        elif ch == "\\":
            if command[index + 1:index + 2] == "\n":
                index += 2
            else:
                add(command[index + 1:index + 2])
                index += 2
        elif ch == "'":
            stop = command.find("'", index + 1)
            if stop < 0:
                raise Refused("따옴표가 닫히지 않은 명령입니다")
            add(command[index + 1:stop])
            index = stop + 1
        elif ch == '"':
            index += 1
            started = True
            plain_digits = False
            while True:
                if index >= len(command):
                    raise Refused("따옴표가 닫히지 않은 명령입니다")
                c = command[index]
                if c == '"':
                    index += 1
                    break
                if c == "\\" and command[index + 1:index + 2] in ('"', "\\", "$", "`", "\n"):
                    add(command[index + 1] if command[index + 1] != "\n" else "")
                    index += 2
                elif command.startswith("$(", index):
                    stop = _closing(command, index + 2)
                    substitution(index + 2, stop)
                    index = stop + 1
                elif c == "`":
                    stop = command.find("`", index + 1)
                    if stop < 0:
                        raise Refused("역따옴표가 닫히지 않은 명령입니다")
                    substitution(index + 1, stop)
                    index = stop + 1
                else:
                    add(c)
                    index += 1
        elif command.startswith("$(", index):
            stop = _closing(command, index + 2)
            substitution(index + 2, stop)
            index = stop + 1
        elif ch == "`":
            stop = command.find("`", index + 1)
            if stop < 0:
                raise Refused("역따옴표가 닫히지 않은 명령입니다")
            substitution(index + 1, stop)
            index = stop + 1
        elif command.startswith(("<(", ">("), index) and not started:
            stop = _closing(command, index + 2)
            substitution(index + 2, stop)
            index = stop + 1
        elif ch in OPERATOR_START:
            if ch in "<>" and started and plain_digits:   # "2>": the file number, not a word
                word, started, plain_digits = "", False, True
            end()
            operator = next(op for op in OPERATORS if command.startswith(op, index))
            index += len(operator)
            if operator == "<<":
                strip = command.startswith("-", index)
                index += 1 if strip else 0
                while command[index:index + 1] in (" ", "\t"):
                    index += 1
                match = re.match(r"""'([^']*)'|"([^"]*)"|([^\s;&|<>()]+)""", command[index:])
                if match is None:
                    raise Refused("here-document 구분자를 읽지 못했습니다")
                delimiter = next(g for g in match.groups() if g is not None).replace("\\", "")
                index += match.end()
                out.items.append(("op", "<<", len(out.bodies) + len(pending)))
                pending.append((delimiter, strip))
            else:
                out.items.append(("op", operator, -1))
        else:
            add(ch, ch.isdigit())
            index += 1
    end()
    if pending:   # a here-document without a line break before it ends: its body is empty
        out.bodies.extend("" for _ in pending)
    return out


# --- shell: commands ------------------------------------------------------------------------------------------------

@dataclass
class Simple:
    words: list[str] = field(default_factory=list)
    writes: list[str] = field(default_factory=list)   # redirection targets
    texts: list[str] = field(default_factory=list)    # here-document bodies and here-strings
    substitutions: list[str] = field(default_factory=list)
    pipe_before: bool = False
    pipe_after: bool = False


def split(tokens: Tokens) -> list[Simple | str]:
    """Simple commands in order, with the separators between them (``;``, ``&``, ``(``, ``)``...) kept as text."""
    events: list[Simple | str] = []
    current = Simple()
    items = tokens.items
    index = 0
    while index < len(items):
        kind, text, here = items[index]
        index += 1
        if kind == "word":
            current.words.append(text)
            current.substitutions.extend(tokens.substitutions.get(index - 1, ()))
            continue
        if text in SEPARATORS:
            if current.words or current.writes or current.texts:
                events.append(current)
            events.append(text)
            current = Simple()
            continue
        target = items[index][1] if index < len(items) and items[index][0] == "word" else None
        if text == "<<":   # the delimiter was taken by the tokenizer
            current.texts.append(tokens.bodies[here] if 0 <= here < len(tokens.bodies) else "")
            continue
        if target is None:
            raise Refused(f"{text} 뒤에 대상이 없습니다")
        current.substitutions.extend(tokens.substitutions.get(index, ()))
        index += 1
        if text in WRITE_REDIRECTS or (text == ">&" and not re.fullmatch(r"\d+-?|-", target)):
            current.writes.append(target)
        elif text == "<<<":
            current.texts.append(target)
        # "<" and "<&" only read
    if current.words or current.writes or current.texts:
        events.append(current)
    for position, event in enumerate(events):
        if isinstance(event, Simple):
            event.pipe_before = position > 0 and events[position - 1] in ("|", "|&")
            event.pipe_after = position + 1 < len(events) and events[position + 1] in ("|", "|&")
    return events


def strip_wrappers(words: list[str]) -> list[str]:
    """``FOO=1 env -u X nice -n 5 cmd ...`` -> ``cmd ...``."""
    while words:
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", words[0], re.DOTALL) or words[0] in KEYWORDS:
            words = words[1:]
            continue
        head = os.path.basename(words[0])
        if head in RUNNERS and len(words) > 1 and words[1] == RUNNERS[head]:
            words = words[2:]
            while words and words[0].startswith("-"):
                words = words[1:]
            continue
        if head not in WRAPPERS:
            return words
        words = words[1:]
        while words and words[0].startswith("-") and words[0] != "-":
            if head == "env" and words[0] in ("-S", "--split-string") and len(words) > 1:
                words = words[1].split() + words[2:]   # the string is the command line
                break
            takes = words[0] in WRAPPERS[head]
            words = words[2:] if takes else words[1:]
        while head == "env" and words and "=" in words[0] and not words[0].startswith("="):
            words = words[1:]
        if head in TIMEOUTS and words:
            words = words[1:]
    return words


def expand(word: str) -> str | None:
    """``$HOME``-like variables the hook knows; None when something unknown is left."""
    text = os.path.expandvars(word) if "$" in word else word
    return None if "$" in text else text


def path_like(word: str) -> bool:
    return bool(word) and word not in ("-", "--")


UNKNOWN_WHY = "명령에 보호 경로가 있거나 보호 폴더를 거쳐 왔습니다"


class Shell:
    def __init__(self, protected: ProtectedPaths, cwd: str | None,
                 names_protected: bool | None = None, been_protected: bool = False) -> None:
        self.protected, self.cwd = protected, cwd
        self.names_protected = names_protected   # the command text names a protected path (worked out by ``run``)
        self.been_protected = been_protected or (cwd is not None and self.protected.contains(cwd))

    def unknown_is_protected(self) -> bool:
        """An unknown folder or write target counts as protected only when the command names a protected path or was in a protected
        folder; otherwise it is ordinary development."""
        return bool(self.names_protected) or self.been_protected

    def write(self, word: str, holder: bool = False) -> None:
        """A word in a write position."""
        text = expand(word)
        if text is None:
            if self.unknown_is_protected():
                raise Refused(f"쓰기 대상을 미리 알 수 없습니다(변수·명령 출력, {UNKNOWN_WHY}): {word}")
            return
        full = resolve(text, self.cwd)
        if full is None:
            if self.unknown_is_protected():
                raise Refused(f"상대 경로를 읽을 폴더를 모릅니다(cd - 등, {UNKNOWN_WHY}): {word}")
            return
        candidates = [full]
        if GLOB_CHARS & set(text):
            candidates += globbing.glob(full)[:1000]
        for path in candidates:
            reason = path_refusal(path, self.protected, holder)
            if reason:
                raise Refused(reason)

    def maybe(self, word: str, holder: bool = False) -> None:
        """A word that may be a path the command writes: checked when it looks like a path (the word itself unless it
        is an option, and the value after its first ``=``: ``--out=x``, ``of=x``)."""
        values = [] if word.startswith("-") else [word]
        if "=" in word:
            values.append(word.split("=", 1)[1])
        for value in values:
            if value.startswith("-") or not path_like(value):
                continue
            text = expand(value)
            if text is not None:
                self.write(text, holder)

    def change_dir(self, args: list[str]) -> None:
        operands = [a for a in args if not a.startswith("-") or a == "-"]
        if not operands:
            self.cwd = None if args else os.path.expanduser("~")
            return
        text = expand(operands[0])
        self.cwd = None if text is None or text == "-" else resolve(text, self.cwd)
        if self.cwd is not None:
            self.cwd = os.path.realpath(self.cwd) if "-P" in args else os.path.normpath(self.cwd)

    def check(self, events: list[Simple | str]) -> None:
        pipeline: list[Simple] = []
        for event in events:
            if isinstance(event, Simple):
                pipeline.append(event)
                if not event.pipe_after:
                    self.pipeline(pipeline)
                    pipeline = []
        if pipeline:
            self.pipeline(pipeline)
        # The folder a cd moves to: a subshell "( )" gets its own, an and-or list sent to the background with "&"
        # runs in a subshell (the folder after it is left unknown when it moved), "{ ...; }" shares the shell's
        # unless the group is a pipeline stage: before the last stage the folder is restored at "}", in the last
        # stage a moved folder is left unknown.
        saved: list[tuple[str | None, str | None]] = []
        groups: list[tuple[str | None, bool]] = []
        list_start = self.cwd
        for event in events:
            if isinstance(event, Simple):
                if event.words[:1] == ["{"]:
                    groups.append((self.cwd, event.pipe_before))
                self.simple(event)
                if event.words[:1] == ["}"] and groups:
                    opened, in_last_stage = groups.pop()
                    if event.pipe_after:
                        self.cwd = opened
                    elif in_last_stage and self.cwd != opened:
                        self.cwd = None
            elif event == "(":
                saved.append((self.cwd, list_start))
                list_start = self.cwd
            elif event == ")":
                if saved:
                    self.cwd, list_start = saved.pop()
            elif event == "&":
                if self.cwd != list_start:
                    self.cwd = None
                list_start = self.cwd
            elif event in (";", ";;"):
                list_start = self.cwd

    def pipeline(self, pipeline: list[Simple]) -> None:
        """An interpreter's code and input may not name a protected path: its own words, here-documents and here-strings,
        and what ``echo``/``printf``/``cat`` hand it earlier in the same pipeline."""
        for index, simple in enumerate(pipeline):
            if not self.opaque(simple.words):
                continue
            feeders = [s for s in pipeline[:index] if (strip_wrappers(list(s.words)) or [""])[0] in FEEDERS]
            for part in [simple, *feeders]:
                reason = text_refusal(" ".join(part.words + part.texts + part.writes), self.protected)
                if reason:
                    raise Refused(reason)

    def opaque(self, words: list[str]) -> bool:
        words = strip_wrappers(list(words))
        if not words:
            return False
        head = fold(os.path.basename(words[0]))
        if head in ("xargs", "parallel"):
            inner = strip_wrappers([w for w in words[1:] if not w.startswith("-")])
            return bool(inner) and os.path.basename(inner[0]) not in READERS
        return head in INTERPRETERS or bool(PYTHON.fullmatch(head)) or UNKNOWN in words[0]

    def simple(self, simple: Simple) -> None:
        for inner in simple.substitutions:
            nested = Shell(self.protected, self.cwd, self.names_protected, self.been_protected)
            nested.run(inner)
        for target in simple.writes:
            self.write(target)
        words = strip_wrappers(list(simple.words))
        if not words or words[0] in LOOP_HEADS:
            return
        head, args = os.path.basename(words[0]), words[1:]
        if head in CHANGE_DIR:
            if simple.pipe_after:   # a pipeline stage before the last runs in a subshell
                return
            before = self.cwd
            if head == "popd":
                self.cwd = None
            else:
                self.change_dir(args)
            if simple.pipe_before and self.cwd != before:   # the last stage: bash keeps the folder, zsh moves
                self.cwd = None
            if self.cwd is not None and self.protected.contains(self.cwd):
                self.been_protected = True
            return
        if head == "git":
            self.git(args)
            return
        if head == "sed" and not any(a.startswith(("-i", "--in-place")) for a in args):
            self.sed_scripts(args)
            return
        if head == "sort":
            self.sort_output(args)
            return
        if head == "plutil":
            self.plutil_outputs(args)
            return
        writes_too = any(a == opt or a.startswith(opt + "=") for opt in READER_WRITES.get(head, ()) for a in args)
        if head in READERS and not writes_too:
            return
        if self.cwd is None and self.unknown_is_protected():
            raise Refused(f"쓰기 명령의 작업 폴더를 알 수 없습니다: {head}")
        if self.cwd is not None and self.protected.contains(self.cwd) and (
            self.opaque(words) or (head not in TARGET_LAST and head not in WRITERS_OF_ALL and head != "sed")
        ):
            raise Refused(f"보호 폴더에서 동작을 알 수 없는 명령을 실행할 수 없습니다: {head}")
        if head in TARGET_LAST:
            self.target_last(head, args)
            return
        holder = head in HOLDER_REFUSED
        for word in ([words[0]] if "/" in words[0] else []) + args:
            if head in WRITERS_OF_ALL and expand(word) is None and not word.startswith("-") and self.unknown_is_protected():
                raise Refused(f"쓰기 대상을 미리 알 수 없습니다(변수·명령 출력, {UNKNOWN_WHY}): {word}")
            self.maybe(word, holder)

    def sed_scripts(self, args: list[str]) -> None:
        scripts = []
        inline = False
        operands = []
        words = iter(args)
        for word in words:
            if word == "--":
                operands.extend(words)
                break
            option = re.match(r"^-(?:[nEru]*)([ef])(.*)$", word)
            if option:
                inline = True
                program = option[2] or next(words, "")
                if option[1] == "e":
                    scripts.append(program)
            elif not word.startswith("-"):
                operands.append(word)
        if not inline:
            scripts = operands[:1]
        reason = text_refusal(" ".join(scripts), self.protected)
        if reason:
            raise Refused(reason)
        for script in scripts:
            for line in script.splitlines():
                write = re.fullmatch(r"[ \t]*(?:(?:[0-9$]+|/(?:\\.|[^/\\])*/)[ \t]*)?w[ \t]+(.+)", line)
                if write:
                    self.write(write[1])

    def sort_output(self, args: list[str]) -> None:
        words = iter(args)
        for word in words:
            if word == "--":
                break
            name, equals, value = word.partition("=")
            if name == "--output":
                output = value if equals else next(words, "")
            elif match := re.fullmatch(r"-r?o(.*)", word, re.DOTALL):
                output = match[1] or next(words, "")
            else:
                continue
            if path_like(output):
                self.write(output)

    def plutil_outputs(self, args: list[str]) -> None:
        inplace_verbs = {"-convert", "-create", "-insert", "-remove", "-replace"}
        value_options = inplace_verbs | {"-type", "-expect",
                                         "-bool", "-integer", "-float", "-date", "-string", "-data", "-xml", "-json"}
        writes_in_place = False
        output = extension = None
        inputs = []
        words = iter(args)
        for word in words:
            if word == "--":
                inputs.extend(words)
                break
            if word in value_options:
                writes_in_place |= word in inplace_verbs
                next(words, None)
            elif word == "-extract":
                next(words, None)  # key path
                writes_in_place |= next(words, None) in {"xml1", "binary1", "json"}
            elif word == "-o":
                output = next(words, None)
            elif word == "-e":
                extension = next(words, None)
            elif not word.startswith("-"):
                inputs.append(word)
        if output is not None:
            if path_like(output):
                self.write(output)
        elif writes_in_place:
            for target in inputs:
                if extension is not None:
                    target = os.path.splitext(target)[0] + "." + extension
                self.write(target)

    def target_last(self, head: str, args: list[str]) -> None:
        operands, index, target = [], 0, None
        options = True
        target_is_directory = recursive = False
        while index < len(args):
            word = args[index]
            index += 1
            if options and word == "--":
                options = False
            elif options and word in ("-t", "--target-directory") and index < len(args):
                target = args[index]
                target_is_directory = True
                index += 1
            elif options and word.startswith("--target-directory="):
                target = word.split("=", 1)[1]
                target_is_directory = True
            elif options and word.startswith("-t") and len(word) > 2:
                target = word[2:]
                target_is_directory = True
            elif options and word.startswith("-") and word != "-":
                if head == "cp":
                    recursive |= word == "--recursive" or (
                        not word.startswith("--") and bool({"r", "R", "a"}.intersection(word[1:]))
                    )
                self.maybe(word)
            else:
                operands.append(word)
        if target is None and operands:
            target = operands.pop()
        if target is None:
            return
        if head == "mv":
            for source in operands:
                self.write(source, holder=True)
        self.write(target, holder=head == "mv")
        expanded = expand(target)
        directory = resolve(expanded, self.cwd) if expanded is not None else None
        if directory is None:
            return
        into_directory = target_is_directory or (
            not {"-T", "--no-target-directory"}.intersection(args) and os.path.isdir(directory)
        )
        if not into_directory and not recursive:
            return
        for source in operands:
            expanded_source = expand(source)
            origin = resolve(expanded_source, self.cwd) if expanded_source is not None else None
            if origin is None:
                continue
            sources = globbing.glob(origin) if GLOB_CHARS.intersection(origin) else [origin]
            for source_path in sources:
                destination = directory
                if into_directory and not (recursive and sys.platform == "darwin" and source_path.endswith("/")):
                    destination = os.path.join(directory, os.path.basename(source_path.rstrip("/")))
                self.write(destination, holder=head == "mv")
                if recursive:
                    for folder, subdirs, files in os.walk(source_path):
                        relative = os.path.relpath(folder, source_path)
                        for entry in subdirs + files:
                            self.write(os.path.join(destination, relative, entry))

    def git(self, args: list[str]) -> None:
        repo: str | None = self.cwd
        path_options: dict[str, str] = {}
        loose = False
        index = 0
        while index < len(args) and args[index].startswith("-"):
            word = args[index]
            name, equals, value = word.partition("=")
            index += 1
            if name in GIT_LOOSE_GLOBALS:
                loose = True
            if name in GIT_VALUE_GLOBALS and not equals:
                value = args[index] if index < len(args) else ""
                index += 1
            text = expand(value) if value else None
            if name == "-C":
                repo = None if text is None else resolve(text, repo)
            elif name in ("--git-dir", "--work-tree"):
                if text:
                    path_options[name] = text
                elif self.unknown_is_protected():
                    raise Refused(f"git {name} 값을 읽지 못했습니다({UNKNOWN_WHY}): {word}")
        stores = {key: resolve(value, repo) for key, value in path_options.items()}
        sub = args[index] if index < len(args) else ""
        rest = args[index + 1:]
        self.git_outputs(sub, rest, repo)
        read = git_is_read(sub, rest)
        places = [repo, *stores.values()]
        protected_repo = (repo is None and self.unknown_is_protected()) or any(
            path is not None and path_refusal(path, self.protected) for path in places
        )
        if protected_repo:
            if not read or loose:
                raise Refused(f"보호 폴더의 저장소(또는 알 수 없는 폴더)에서는 git 읽기만 됩니다: git {sub}")
            return
        if read:
            return
        common = (git_absolute_path(repo, stores, "--git-common-dir")
                  if repo is not None and self.protected.directories else None)
        if common is not None and path_refusal(common, self.protected):
            raise Refused(f"보호 저장소의 worktree에서는 git 읽기만 됩니다: git {sub}")
        git_options = rest[:rest.index("--")] if "--" in rest else rest
        if sub == "restore" and repo is not None:
            short_flags = set("".join(option[1:] for option in git_options if re.fullmatch(r"-[SWpqm]+", option)))
            if "--staged" in git_options or "S" in short_flags:
                index_path = git_absolute_path(repo, stores, "--git-path", "index")
                if index_path is not None:
                    reason = path_refusal(index_path, self.protected)
                    if reason:
                        raise Refused(reason)
                    # Leave the working-tree checks in place for options whose effects we do not classify.
                    if all(not option.startswith("-") or option in ("--staged", "--quiet", "--patch")
                           or re.fullmatch(r"-[Spq]+", option) for option in git_options):
                        return
        if sub == "reset" and "--hard" in git_options and repo is not None:
            root = git_absolute_path(repo, stores, "--show-toplevel")
            if root is not None and path_refusal(root, self.protected, holder=True):
                raise Refused(f"보호 경로가 든 작업 트리를 초기화할 수 없습니다: {root}")
        holder = sub in ("rm", "mv", "clean", "restore") or (sub == "worktree" and rest[:1] in (["remove"], ["move"]))
        if sub == "worktree" and rest[:1] == ["add"]:
            # In this subcommand -b and -B consume a branch name, whereas -f is a flag.
            rest = [word for i, word in enumerate(rest) if i == 0 or rest[i - 1] not in ("-b", "-B")]
        skip = False
        options = True
        for word in rest:
            if skip:
                skip = False
                continue
            name = word.split("=", 1)[0]
            if word == "--":
                options = False
                continue
            if options and (name in GIT_MESSAGES or (sub == "restore" and name in ("-s", "--source"))):
                skip = "=" not in word
                continue
            if options and word.startswith("-") and "=" not in word:
                continue
            saved, self.cwd = self.cwd, repo
            try:
                self.maybe(word, holder=holder)
            finally:
                self.cwd = saved

    def git_outputs(self, sub: str, rest: list[str], repo: str | None) -> None:
        """``--output``/``--output-directory`` of any sub-command, ``-o`` of ``archive``/``format-patch``: a write."""
        for index, word in enumerate(rest):
            name, equals, value = word.partition("=")
            if name in GIT_OUTPUTS or (name == "-o" and sub in ("archive", "format-patch")):
                value = value if equals else (rest[index + 1] if index + 1 < len(rest) else "")
                if value:
                    saved, self.cwd = self.cwd, repo
                    try:
                        self.write(value)
                    finally:
                        self.cwd = saved

    def run(self, command: str) -> None:
        tokens = tokenize(command)
        if not self.names_protected:   # the whole command as written and with its quotes taken off
            unquoted = " ".join(text for kind, text, _ in tokens.items if kind == "word")
            self.names_protected = any(text_refusal(t, self.protected) is not None for t in (command, unquoted))
        self.check(split(tokens))


WRITERS_OF_ALL = {"rm", "rmdir", "touch", "mkdir", "tee", "truncate", "chmod", "chown", "chgrp", "chflags", "unlink",
                  "shred", "mv", "dd", "xattr", "mkfifo"}


def git_is_read(sub: str, rest: list[str]) -> bool:
    if sub in GIT_READ:
        return True
    options = [w.split("=", 1)[0] for w in rest if w.startswith("-")]
    operands = [w for w in rest if not w.startswith("-")]
    if sub in ("branch", "tag"):
        return not operands and all(o in GIT_LISTING for o in options)
    if sub == "worktree":
        return rest[:1] == ["list"]
    if sub == "remote":
        return not operands or operands[0] in ("show", "get-url")
    if sub == "config":
        return any(o in ("--get", "--get-all", "--get-regexp", "--list", "-l") for o in options) and not any(
            o in ("--add", "--unset", "--unset-all", "--replace-all", "--rename-section", "--remove-section", "-e",
                  "--edit") for o in options)
    if sub in ("stash", "reflog", "notes"):
        return rest[:1] in (["list"], ["show"]) or (sub == "reflog" and not rest)
    return False


def decide(call: object, protected: ProtectedPaths | None = None) -> str | None:
    """Why the call is refused, or None."""
    if not isinstance(call, dict):
        return "도구 호출을 읽지 못했습니다"
    tool, tool_input = call.get("tool_name"), call.get("tool_input")
    if not isinstance(tool, str):
        return "도구 이름을 읽지 못했습니다"
    if tool not in WRITE_TOOLS and tool != "Bash":
        return None
    if not isinstance(tool_input, dict):
        return "도구 입력을 읽지 못했습니다"
    cwd = call.get("cwd")
    cwd = cwd if isinstance(cwd, str) and cwd.startswith("/") else os.getcwd()
    try:
        protected = protected if protected is not None else load_paths()
        if not protected.active:
            return None
        if tool == "Bash":
            command = tool_input.get("command")
            if not isinstance(command, str):
                return "명령을 읽지 못했습니다"
            Shell(protected, cwd).run(command)
            return None
        target = tool_input.get(WRITE_TOOLS[tool])
        if not isinstance(target, str) or not target:
            return "쓸 파일 경로가 없습니다"
        return path_refusal(resolve(target, cwd), protected)
    except Refused as refused:
        return str(refused)


def main() -> int:
    """Exit 2 refuses; any failure of this script also exits 2, never 1.  ``SystemExit`` passes as it is."""
    try:
        try:
            call = json.loads(sys.stdin.read())
        except ValueError:
            call = None
        reason = decide(call)
    except SystemExit:
        raise
    except BaseException as error:  # noqa: BLE001 - anything the hook cannot check is refused
        reason = f"훅이 호출을 끝까지 보지 못해 막습니다({type(error).__name__}: {error})"
    if reason is None:
        return 0
    try:
        print(f"protected-paths: {reason}", file=sys.stderr)
    except Exception:  # noqa: BLE001 - the refusal stands without its reason
        pass
    return 2   # a PreToolUse hook that exits 2 blocks the call and shows stderr to the agent


def leave(code: int) -> None:
    """Flush, then end without the interpreter's own flush at exit (a failing flush would turn 2 into 120)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except BaseException:  # noqa: BLE001
            pass
    os._exit(code)


if __name__ == "__main__":
    leave(main())
