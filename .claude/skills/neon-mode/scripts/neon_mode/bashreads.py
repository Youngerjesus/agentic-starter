"""Which skill texts one Bash command reads or edits (AC-009 audit).

A small reader of shell text, not a shell: it splits a command into simple commands (`;`, `&&`, `||`, `|`, `&`,
newline, parentheses, `$(...)`, backticks), keeps quoted text whole, and drops comments and heredoc bodies. A read is
cat, sed (not in place), head, tail, awk, nl, less, more or bat with an operand `.claude|.codex|.agents/skills/
<name>/SKILL.md`, relative or absolute (a bare relative path is joined with the command's `cd` or its recorded working
folder). An edit is `sed -i`, `tee` or an output redirection whose target is such a path. A quoted mention, a sed or
awk program, git, ls, wc, grep or pytest is neither. A command it cannot make sense of is read as far as it goes.
Not seen: a path built from a variable, a glob or a brace list, and a read made by another program (python, bash -c).
"""
from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

SKILL_FILE = re.compile(r"(?:^|/)\.(?:claude|codex|agents)/skills/([A-Za-z0-9_.-]+)/SKILL\.md$")
READERS = ("cat", "sed", "head", "tail", "awk", "nl", "less", "more", "bat")
PREFIXES = ("env", "command", "exec", "time", "do", "then", "else", "elif", "if", "while", "until", "!", "{")
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*\+?=")
HEREDOC = re.compile(r"<<(-?)[ \t]*(?:'([^'\n]*)'|\"([^\"\n]*)\"|\\?([^\s;&|<>()'\"]+))")
SUBSTITUTION = re.compile(r"(?<!\\)\$\(")
SED_IN_PLACE =re.compile(r"^(?:-[nErsuzl]*i|--in-place)")
# an option that carries the sed / awk program (so no operand is the program); group 1 is a value glued to it
SED_PROGRAM = re.compile(r"^(?:-[nErsuzl]*[ef](.*)|--(?:expression|file)(=.*)?)$", re.DOTALL)
AWK_PROGRAM = re.compile(r"^-f(.*)$")
AWK_VALUE = re.compile(r"^-[Fvi]$")


@dataclass
class Simple:
    words: list[str] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)  # < targets
    outputs: list[str] = field(default_factory=list)  # > and >> targets
    depth: int = 0  # how many subshells (parentheses, substitutions) hold it: a `cd` there ends with them


def skill_of_path(value: object) -> str | None:
    found = SKILL_FILE.search(value) if isinstance(value, str) else None
    return found.group(1) if found else None


def _closing_paren(text: str, start: int) -> int:
    """Index of the `)` that closes the `(` before `start` (the text's end when none does)."""
    depth, i = 1, start
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 1
        elif char in "'\"":
            i = _closing_quote(text, i)
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def _closing_quote(text: str, start: int) -> int:
    """Index of the quote that closes the one at `start` (the text's end when none does)."""
    quote, i = text[start], start + 1
    while i < len(text) and text[i] != quote:
        if quote == '"' and text[i] == "\\":
            i += 1
        elif quote == '"' and text.startswith("$(", i):
            i = _closing_paren(text, i + 2)
        i += 1
    return min(i, len(text))


def _skip_heredocs(text: str, start: int, pending: list[tuple[bool, str]]) -> int:
    """The index after the bodies of the heredocs opened on the line that ended just before `start`."""
    i = start
    for tabs, delimiter in pending:
        while i < len(text):
            end = text.find("\n", i)
            end = len(text) if end < 0 else end
            line, i = text[i:end], end + 1
            if (line.lstrip("\t") if tabs else line) == delimiter:
                break
    return min(i, len(text))


def simple_commands(text: str, depth: int = 0) -> list[Simple]:
    out, current = [], Simple()
    nested: list[str] = []  # command substitutions, read after the command that holds them
    word: str | None = None
    target: list[str] | None = None  # where the next word goes when it follows a redirection
    heredocs: list[tuple[bool, str]] = []
    i = 0

    def end_word() -> None:
        nonlocal word, target
        if word is not None:
            (current.words if target is None else target).append(word)
            word, target = None, None

    def end_command() -> None:
        nonlocal current, target
        end_word()
        target = None
        current.depth = depth
        out.append(current)
        current = Simple()
        for inner in nested:
            out.extend([*simple_commands(inner, depth + 1), Simple(depth=depth)])
        nested.clear()

    while i < len(text):
        char = text[i]
        if char == "\\":
            if text[i + 1:i + 2] != "\n":
                word = (word or "") + text[i + 1:i + 2]
            i += 2
        elif char in "'\"":
            close = _closing_quote(text, i)
            body = text[i + 1:close]
            word = (word or "") + body
            if char == '"':
                at = 0
                while found := SUBSTITUTION.search(body, at):
                    at = _closing_paren(body, found.end())
                    nested.append(body[found.end():at])
            i = close + 1
        elif text.startswith(("$(", "<(", ">("), i):
            close = _closing_paren(text, i + 2)
            nested.append(text[i + 2:close])
            word = (word or "") + text[i:close + 1]
            i = close + 1
        elif char == "`":
            close = text.find("`", i + 1)
            close = len(text) if close < 0 else close
            nested.append(text[i + 1:close])
            word = (word or "") + text[i:close + 1]
            i = close + 1
        elif char == "#" and word is None:
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        elif text.startswith("<<<", i):
            end_word()
            target = []  # a here-string is text, not a file
            i += 3
        elif char == "<" and (heredoc := HEREDOC.match(text, i)):
            end_word()
            heredocs.append((bool(heredoc.group(1)), next((g for g in heredoc.groups()[1:] if g is not None), "")))
            i = heredoc.end()
        elif char in "<>" or text.startswith("&>", i):
            if word is not None and word.isdigit():
                word = None  # the file descriptor of `2>`
            end_word()
            target = current.inputs if char == "<" else current.outputs
            i += 1
            while i < len(text) and text[i] in "<>&|":
                i += 1
        elif char == "\n":
            end_command()
            i = _skip_heredocs(text, i + 1, heredocs)
            heredocs = []
        elif char in ";&|()":
            end_command()
            depth = max(0, depth + {"(": 1, ")": -1}.get(char, 0))
            i += 1
        elif char in " \t\r":
            end_word()
            i += 1
        else:
            word = (word or "") + char
            i += 1
    end_command()
    return out


def _operands(command: str, args: list[str]) -> list[str]:
    """The file operands: for sed and awk, without the program and the options' values."""
    if command not in ("sed", "awk"):
        return args
    program = SED_PROGRAM if command == "sed" else AWK_PROGRAM
    operands, given, skip = [], False, False
    for arg in args:
        if skip:
            skip = False
        elif found := program.match(arg):
            given, skip = True, not any(found.groups())
        elif command == "awk" and AWK_VALUE.match(arg):
            skip = True
        elif not arg.startswith("-") or arg == "-":
            operands.append(arg)
    return operands if given else operands[1:]


def skill_files(text: str, cwd: str | None = None) -> tuple[list[str], list[str]]:
    """(skills whose SKILL.md the command reads, skills whose SKILL.md it edits), each named once."""
    reads: dict[str, None] = {}
    edits: dict[str, None] = {}
    folders = [cwd or ""]  # the working folder at each subshell depth

    def collect(paths: list[str], into: dict[str, None]) -> None:
        for path in paths:
            name = skill_of_path(posixpath.normpath(posixpath.join(folders[-1], path)))
            if name:
                into[name] = None

    try:
        commands = simple_commands(text)
    except RecursionError:  # nested past any command a person or an agent writes
        commands = []
    for simple in commands:
        del folders[simple.depth + 1:]
        folders += folders[-1:] * (simple.depth + 1 - len(folders))
        words = list(simple.words)
        while words and (words[0] in PREFIXES or ASSIGNMENT.match(words[0])):
            prefix = words.pop(0)
            while prefix == "env" and words and words[0].startswith("-"):
                words.pop(0)
        command, args = (posixpath.basename(words[0]), words[1:]) if words else ("", [])
        collect(simple.outputs, edits)
        if command == "cd" and args:
            folders[-1] = posixpath.join(folders[-1], args[-1])
        elif command == "tee" or (command == "sed" and any(SED_IN_PLACE.match(a) for a in args)):
            collect(args, edits)
        elif command in READERS:
            collect([*_operands(command, args), *simple.inputs], reads)
    return list(reads), list(edits)
