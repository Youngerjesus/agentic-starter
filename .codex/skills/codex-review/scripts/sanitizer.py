"""
.codex/skills/codex-review/scripts/sanitizer.py
Pre-flight sanitizer and .gptreviewignore filter for Codex code review (AC-001).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import datetime
import fnmatch
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

# Built-in secret-name patterns. matches_ignore applies them case-insensitively (casefold, so 'ſ' reads as 's' and
# the Kelvin sign as 'k'), like the gpt-api tools' secret-name check; custom ignore patterns keep fnmatch semantics.
SENSITIVE_IGNORE_PATTERNS = (".env*", "*credentials*", "*secret*", "*.pem", "*.key", "id_rsa*", "auth.json")

DEFAULT_IGNORE_PATTERNS = [
    # Lockfiles
    "*.lock",
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "Cargo.lock",
    "poetry.lock",
    "Pipfile.lock",
    # Binaries & Media
    "*.png",
    "*.jpg",
    "*.jpeg",
    "*.gif",
    "*.ico",
    "*.pdf",
    "*.so",
    "*.dylib",
    "*.dll",
    "*.exe",
    "*.pyc",
    "*.pyo",
    "*.pyd",
    "*.tar",
    "*.tar.gz",
    "*.zip",
    "*.parquet",
    "*.feather",
    # Sensitive / Secret Files
    *SENSITIVE_IGNORE_PATTERNS,
    # Artifacts / Fixtures / System dirs
    "data/**",
    "fixtures/**",
    "tests/**/fixtures/**",
    ".teamwork/**",
    ".git/**",
    ".cache/**",
    "__pycache__/**",
]

SECRET_PATTERNS: List[Tuple[str, re.Pattern[str], str]] = [
    # Private Key blocks
    (
        "PRIVATE_KEY_BLOCK",
        re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----",
            re.IGNORECASE,
        ),
        "[REDACTED_SECRET]",
    ),
    # Bearer tokens (before JWT so Bearer eyJ... is masked as Bearer [REDACTED_SECRET] and categorized as BEARER_TOKEN)
    (
        "BEARER_TOKEN",
        re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]{20,}=*", re.IGNORECASE),
        r"\g<1>[REDACTED_SECRET]",
    ),
    # JWT tokens
    (
        "JWT_TOKEN",
        re.compile(
            r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9-_./+=]{10,}\b"
        ),
        "[REDACTED_SECRET]",
    ),
    # AWS Access Key ID
    (
        "AWS_ACCESS_KEY_ID",
        re.compile(r"\b(AKIA[0-9A-Z]{16})\b"),
        "[REDACTED_SECRET]",
    ),
    # AWS Secret Access Key assignment
    (
        "AWS_SECRET_ACCESS_KEY",
        re.compile(
            r"((?:aws_secret_access_key|AWS_SECRET_ACCESS_KEY)\s*[:=]\s*['\"]?)([A-Za-z0-9/+=]{40})(['\"]?)",
        ),
        r"\g<1>[REDACTED_SECRET]\g<3>",
    ),
    # Generic API Key / Secret assignments
    (
        "GENERIC_API_KEY",
        re.compile(
            r"((?:api[_-]?key|apikey|access[_-]?key|secret[_-]?key|secretkey|auth[_-]?token|access[_-]?token|client[_-]?secret)\s*[:=]\s*['\"])[A-Za-z0-9_\-]{16,}(['\"])",
            re.IGNORECASE,
        ),
        r"\g<1>[REDACTED_SECRET]\g<2>",
    ),
]


_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}
_GIT_FILE_HEADERS = ("diff --git ", "diff --cc ", "diff --combined ")
_ONE_LETTER_PREFIX = re.compile(r"^[a-z]/")


def parse_c_quoted(text: str, start: int = 0) -> Tuple[str, int]:
    """Decode the git C-quoted name that opens at text[start]. Returns (name, index after the closing quote).

    Octal escapes are bytes of a UTF-8 name. Raises ValueError for a malformed or non-UTF-8 name."""
    if text[start:start + 1] != '"':
        raise ValueError("not a quoted name")
    out = bytearray()
    index = start + 1
    while index < len(text):
        char = text[index]
        if char == '"':
            return out.decode("utf-8"), index + 1
        if char == "\\":
            escape = text[index + 1:index + 2]
            octal = text[index + 1:index + 4]
            if escape in _C_ESCAPES:
                out.append(_C_ESCAPES[escape])
                index += 2
            elif len(octal) == 3 and all(c in "01234567" for c in octal) and int(octal, 8) < 256:
                out.append(int(octal, 8))
                index += 4
            else:
                raise ValueError("bad escape in quoted name")
            continue
        out.extend(char.encode("utf-8"))
        index += 1
    raise ValueError("unterminated quoted name")


_LINE = re.compile(r"[^\n]*\n|[^\n]+\Z")


def split_lines_keepends(text: str) -> List[str]:
    """Lines of git output split on '\n' only. str.splitlines also splits on \r, \v, \f, \x1c-\x1e, \x85, U+2028
    and U+2029, which file content may contain, so a forged header inside content could open a new section."""
    return _LINE.findall(text)


def decode_quoted_segments(text: str) -> str:
    """Replace every git C-quoted name in text by its decoded value. Raises ValueError when one is malformed."""
    out: List[str] = []
    index = 0
    while index < len(text):
        quote = text.find('"', index)
        if quote < 0:
            out.append(text[index:])
            break
        out.append(text[index:quote])
        name, index = parse_c_quoted(text, quote)
        out.append(name)
    return "".join(out)


def _strip_one_letter_prefix(name: str) -> str:
    return name[2:] if _ONE_LETTER_PREFIX.match(name) and len(name) > 2 else name


def _git_header_names(rest: str) -> Tuple[Optional[str], List[str]]:
    """(primary, candidates): new-side names of a `diff --git` header, prefix still attached. Raises ValueError if
    unparseable. primary is the one reading of an unambiguous header, None for an ambiguous one.

    An unquoted name never contains '"' (git quotes it), so quotes delimit names exactly. Two unquoted names with
    spaces are read as the symmetric `P1/X P2/X` (or prefix-less `X X`) form when it fits; every other split whose
    new side starts with a one-letter prefix is still a candidate (a rename could produce the same text). A header
    that is not symmetric returns every split's two halves, so a caller that rejects any candidate fails closed."""
    if '"' in rest:
        if rest.startswith('"'):
            first, end = parse_c_quoted(rest)
            if rest[end:end + 1] != " ":
                raise ValueError("malformed diff header")
            second = rest[end + 1:]
        else:
            quote = rest.index('"')
            if rest[quote - 1:quote] != " ":
                raise ValueError("malformed diff header")
            first, second = rest[:quote - 1], rest[quote:]
        if second.startswith('"'):
            name, end = parse_c_quoted(second)
            if end != len(second):
                raise ValueError("malformed diff header")
            return name, [name]
        if not first or not second or '"' in second:
            raise ValueError("malformed diff header")
        return second, [second]
    spaces = [i for i, char in enumerate(rest) if char == " "]
    if not spaces:
        raise ValueError("malformed diff header")
    if len(spaces) == 1:
        return rest[spaces[0] + 1:], [rest[spaces[0] + 1:]]
    half = len(rest) // 2
    left, right = rest[:half], rest[half + 1:]
    if len(rest) % 2 == 1 and rest[half] == " " and (
        left == right or (_ONE_LETTER_PREFIX.match(left) and _ONE_LETTER_PREFIX.match(right) and left[2:] == right[2:])
    ):
        others = [rest[i + 1:] for i in spaces if i != half and _ONE_LETTER_PREFIX.match(rest[i + 1:])]
        return right, [right, *others]
    return None, [part for i in spaces for part in (rest[:i], rest[i + 1:])]


def diff_header_names(header: str) -> Tuple[str, List[str]]:
    """(display path, candidate new-side paths) of a git file header line. Candidates are decoded, with and without
    a one-letter prefix (a/ b/, mnemonic c/ i/ w/ o/, or none under diff.noprefix). Raises ValueError if
    unparseable."""
    line = header.rstrip("\r\n")
    rest = line.split(" ", 2)[2]
    if line.startswith("diff --git "):
        primary, names = _git_header_names(rest)
    elif rest.startswith('"'):  # diff --cc / --combined: one name, no prefix
        primary, end = parse_c_quoted(rest)
        if end != len(rest):
            raise ValueError("malformed diff header")
        names = [primary]
    else:
        primary, names = rest, [rest]
    candidates: List[str] = []
    for name in names:
        if not name:
            raise ValueError("empty name in diff header")
        candidates.append(name)
        if _strip_one_letter_prefix(name) != name:
            candidates.append(_strip_one_letter_prefix(name))
    if primary is not None:
        display = _strip_one_letter_prefix(primary)
    else:  # ambiguous unquoted header: report it the way the conventional a/... b/... reading would
        display = rest.split(" b/", 1)[1] if " b/" in rest else rest
    return display, candidates


_RENAME_COPY_LINES = ("rename from ", "rename to ", "copy from ", "copy to ")
_FILE_LINES = ("--- ", "+++ ")


def extended_header_names(line: str) -> Optional[List[str]]:
    """Candidate names (old and new side) named by a git extended header line, or None when the line names none.

    `rename from/to` and `copy from/to` carry the bare name; `---`/`+++` carry it with a one-letter prefix (or none
    under diff.noprefix), and git appends a tab to an unquoted name containing a space. /dev/null names no file.
    Raises ValueError when a name is empty or malformed, so the caller can fail closed."""
    text = line.rstrip("\n")
    if text.startswith(_RENAME_COPY_LINES):
        value, file_line = text.split(" ", 2)[2], False
    elif text.startswith(_FILE_LINES):
        value, file_line = text[4:], True
    else:
        return None
    if value.startswith('"'):
        name, end = parse_c_quoted(value)
        if value[end:] not in ("", "\t"):
            raise ValueError("malformed name in extended header")
    else:
        if '"' in value:
            raise ValueError("malformed name in extended header")
        name = value[:-1] if file_line and value.endswith("\t") else value
    if file_line and name == "/dev/null":
        return []
    if not name:
        raise ValueError("empty name in extended header")
    if file_line and _strip_one_letter_prefix(name) != name:
        return [name, _strip_one_letter_prefix(name)]
    return [name]


# Escape sequences of colored output (`git diff --color=always`, `diff --color`), in 7-bit (ESC) and 8-bit (C1)
# form. No alternative can match '\n', so stripping never joins lines: a sequence left unterminated in file content
# cannot swallow the next file's header.
_ANSI_ESCAPE = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"  # CSI (colors, cursor movement)
    r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c\n]*(?:\x07|\x1b\\|\x9c)?"  # OSC (hyperlinks, titles)
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f])[^\x1b\x9c\n]*(?:\x1b\\|\x9c)?"  # DCS, SOS, PM, APC
    r"|\x1b[ -/]*[0-~]"  # any other escape sequence
    r"|[\x1b\x80-\x9f]"  # a lone ESC or other C1 control
)
_ESCAPE_INTRODUCER = re.compile(r"[\x1b\x80-\x9f]")
_ANSI_7BIT = re.compile(  # the 7-bit (ESC-introduced) alternatives of _ANSI_ESCAPE only
    r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b\n]*(?:\x07|\x1b\\)?|\x1b[PX^_][^\x1b\n]*(?:\x1b\\)?"
    r"|\x1b[ -/]*[0-~]|\x1b"
)
_TRAILING_SGR = re.compile(r"(?:\x1b\[[0-9;]*m)+\Z")  # the color reset git appends to a colored line


def strip_ansi(text: str) -> str:
    """text without ANSI escape sequences and C1 controls; unchanged (same object) when it holds none."""
    return _ANSI_ESCAPE.sub("", text) if _ESCAPE_INTRODUCER.search(text) else text


_HUNK_HEADER = re.compile(r"@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@")


def hunk_line_counts(line: str) -> Optional[List[int]]:
    """[old, new] line counts of a two-way `@@ -a,b +c,d @@` hunk header, or None when the line is not one."""
    match = _HUNK_HEADER.match(line)
    if not match:
        return None
    return [int(match.group(1) or 1), int(match.group(2) or 1)]


def plain_file_line_names(line: str) -> Tuple[Optional[str], List[str]]:
    """(display name, candidate names) of a `---`/`+++` line of a plain unified diff (no `diff --git` header).

    `diff -u` appends a tab and a timestamp, CRLF diffs end in '\r', and git C-quotes unusual names. Every reading
    (whole value, before the first tab, without '\r') is a candidate, with and without a one-letter prefix, so a
    caller that rejects any candidate fails closed. /dev/null names no file (display None). Raises ValueError when a
    name is empty or malformed."""
    value = line[4:].rstrip("\n")
    if value.startswith('"'):
        name, end = parse_c_quoted(value)
        rest = value[end:].rstrip("\r")
        if rest and not rest.startswith("\t"):
            raise ValueError("malformed name in file line")
        readings = [name]
    else:
        if '"' in value:
            raise ValueError("malformed name in file line")
        trimmed = value.rstrip("\r")
        readings = [trimmed.split("\t", 1)[0], value, trimmed, value.split("\t", 1)[0]]
    display: Optional[str] = None
    candidates: List[str] = []
    for reading in dict.fromkeys(readings):
        if reading == "/dev/null":
            continue
        if not reading:
            raise ValueError("empty name in file line")
        if display is None and reading == readings[0]:
            display = _strip_one_letter_prefix(reading)
        candidates.append(reading)
        if _strip_one_letter_prefix(reading) != reading:
            candidates.append(_strip_one_letter_prefix(reading))
    return display, candidates


@dataclass
class PreflightAuditLog:
    scanned_files: List[str] = field(default_factory=list)
    excluded_files: List[str] = field(default_factory=list)
    included_files: List[str] = field(default_factory=list)
    redacted_token_count: int = 0
    redacted_categories: Dict[str, int] = field(default_factory=dict)
    timestamp: str = field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PreflightResult:
    sanitized_diff: str
    audit_log: PreflightAuditLog
    scanned_files: List[str]
    excluded_files: List[str]
    included_files: List[str]
    redacted_count: int


class PreflightSanitizer:
    """Pre-flight sanitizer that excludes sensitive paths and masks secrets in diffs."""

    def __init__(self, custom_ignore_patterns: Optional[List[str]] = None) -> None:
        self.ignore_patterns: List[str] = list(DEFAULT_IGNORE_PATTERNS)
        if custom_ignore_patterns:
            self.ignore_patterns.extend(custom_ignore_patterns)

    @classmethod
    def load_ignore_file(cls, ignore_path: Path | str) -> List[str]:
        """Load and parse .gptreviewignore rules."""
        p = Path(ignore_path)
        if not p.exists() or not p.is_file():
            return []
        patterns: List[str] = []
        try:
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    clean = line.strip()
                    if clean and not clean.startswith("#"):
                        patterns.append(clean)
        except Exception:
            pass
        return patterns

    def matches_ignore(self, file_path: str) -> bool:
        """Check if file_path matches any ignore pattern."""
        norm_path = file_path.replace("\\", "/")
        while norm_path.startswith("./"):
            norm_path = norm_path[2:]
        filename = Path(norm_path).name
        folded_path, folded_name = norm_path.casefold(), filename.casefold()
        if any(fnmatch.fnmatch(folded_path, pattern) or fnmatch.fnmatch(folded_name, pattern)
               for pattern in SENSITIVE_IGNORE_PATTERNS):
            return True

        for pattern in self.ignore_patterns:
            clean_pat = pattern.replace("\\", "/").strip()
            if not clean_pat:
                continue

            # Exact or filename match
            if fnmatch.fnmatch(norm_path, clean_pat) or fnmatch.fnmatch(filename, clean_pat):
                return True

            # Prefix/directory pattern match (e.g. data/** or data/)
            if clean_pat.endswith("/**"):
                dir_prefix = clean_pat[:-3]
                if norm_path.startswith(dir_prefix + "/") or norm_path == dir_prefix:
                    return True
            elif clean_pat.endswith("/"):
                dir_prefix = clean_pat[:-1]
                if norm_path.startswith(dir_prefix + "/") or norm_path == dir_prefix:
                    return True
            elif "/" not in clean_pat:
                if fnmatch.fnmatch(filename, clean_pat):
                    return True

        return False

    def split_diff_by_file(self, diff_content: str) -> List[Tuple[str, Optional[List[str]], str]]:
        """
        Split a unified diff into (file_path, candidate_paths, diff_chunk) triples. Every line is parsed with its ANSI
        escape sequences and C1 controls stripped, so colored output is parsed like plain output. Chunks carry the
        stripped lines when the input is colored (some line starts with an escape) and the raw lines otherwise, so
        a plain diff of a file containing escape bytes is passed through byte-identical.

        Every `diff --git` / `diff --cc` / `diff --combined` line starts a chunk, whatever its prefixes or quoting.
        candidate_paths are the decoded readings of the header's new-side name plus every old- and new-side name its
        rename/copy and ---/+++ lines carry. Every name line is also read raw and with only its 7-bit escape sequences
        removed (a raw name may contain C1 bytes or escapes), so stripping only adds candidates; the stripped reading
        alone decides where chunks start and end. A `---` line directly followed by a `+++` line outside any hunk starts a
        plain unified-diff chunk (no git header) whose candidates are the names of both lines. Hunk line counts bound
        a plain chunk; in a git chunk they only decide where such a `---`/`+++` pair may start, and every other line
        up to the next git header stays in the git chunk. In a git chunk before its first hunk, or once a line did
        not fit the hunk counts (combined, word or miscounted diffs), no plain chunk starts until the next git header:
        the names of every such pair in the git chunk (counted hunk lines included, since the counts proved
        unreliable) join the chunk's candidates.

        candidate_paths is None (the chunk must be excluded) when a header, a name line or a plain chunk's hunk
        header cannot be parsed, and for every run of lines outside any file chunk (text before the first header,
        lines after a plain chunk's hunks), which no path check could cover.
        """
        if not diff_content.strip():
            return []

        raw_lines = split_lines_keepends(diff_content)
        lines = [strip_ansi(line) for line in raw_lines]
        colored = any(_ESCAPE_INTRODUCER.match(line) for line in raw_lines)
        out = lines if colored else raw_lines  # the text each parsed line contributes to its chunk
        chunks: List[Tuple[str, Optional[List[str]], str]] = []
        kind: Optional[str] = None  # "git", "plain", or None for lines outside any file chunk
        current_file = ""
        current_candidates: Optional[List[str]] = None
        current_lines: List[str] = []
        in_git_header = False  # between a git file header and its first hunk / combined-hunk line
        hunk: Optional[List[int]] = None  # [old, new] lines left in a counted hunk
        lenient = False  # git chunk whose hunk counts are unknown or were wrong: no plain chunk until the next git header
        pair_names: Optional[List[str]] = []  # names of the ---/+++ pairs after a git header (None: unparseable)
        broken = False  # plain chunk with an unparseable hunk header: keep every line up to the next git header
        unparsed = 0
        unattributed = 0

        def close() -> None:
            nonlocal unattributed
            if not current_lines:
                return
            if kind is None:
                unattributed += 1
                chunks.append((f"<unattributed content {unattributed}: {len(current_lines)} line(s) outside any "
                               "recognized file section>", None, "".join(current_lines)))
                return
            candidates = current_candidates
            if kind == "git" and lenient and candidates is not None:
                # Any ---/+++ pair in the chunk may be a plain section shipping under this chunk's name.
                candidates = None if pair_names is None else [*candidates, *pair_names]
            chunks.append((current_file, candidates, "".join(current_lines)))

        def unparsed_name() -> str:
            nonlocal unparsed
            unparsed += 1
            return f"<unparsed diff header {unparsed}>"

        def with_raw(names: Optional[List[str]], index: int, prefixes: Tuple[str, ...],
                     parse: Callable[[str], Optional[List[str]]]) -> Optional[List[str]]:
            # A name written raw (core.quotePath=false) can hold C1 bytes or escape sequences that stripping alters,
            # so names are also read from the line with only 7-bit (ESC) sequences removed (git colors with 7-bit
            # codes and always quotes ESC in names, so this keeps a colored name's C1 bytes) and from the raw line
            # less the color reset git appends. A reading names a line wherever its keyword follows an escape-only
            # prefix (a color code). When the stripped line is a name line, a reading that names no line or cannot
            # be parsed excludes the chunk; otherwise any reading that is a name line is checked the same way.
            # Stripping thus only adds exclusions; the stripped reading alone decides section boundaries.
            raw = raw_lines[index]
            if names is None or raw == lines[index]:
                return names
            name_line = lines[index].startswith(prefixes)
            found = list(names)
            for reading in dict.fromkeys((_ANSI_7BIT.sub("", raw), raw)):
                bodies = [_TRAILING_SGR.sub("", reading[start:].rstrip("\n")) for start in range(len(reading))
                          if reading.startswith(prefixes, start) and not strip_ansi(reading[:start])]
                if not bodies and name_line:
                    return None
                for body in bodies:
                    try:
                        found.extend(parse(body) or [])
                    except ValueError:
                        return None
            return found

        def file_line_names(text: str) -> List[str]:
            return plain_file_line_names(text)[1]

        index = 0
        while index < len(lines):
            line = lines[index]
            if line.startswith(_GIT_FILE_HEADERS):
                close()
                kind, current_lines, in_git_header, hunk, lenient, broken = "git", [out[index]], True, None, False, False
                pair_names = []
                try:
                    current_file, current_candidates = diff_header_names(line)
                except ValueError:
                    current_file, current_candidates = unparsed_name(), None
                current_candidates = with_raw(current_candidates, index, _GIT_FILE_HEADERS,
                                              lambda text: diff_header_names(text)[1])
                index += 1
                continue

            pair = line.startswith("--- ") and index + 1 < len(lines) and lines[index + 1].startswith("+++ ")
            if pair and kind == "git":
                try:
                    names: Optional[List[str]] = [*plain_file_line_names(line)[1],
                                                  *plain_file_line_names(lines[index + 1])[1]]
                except ValueError:
                    names = None
                names = with_raw(with_raw(names, index, ("--- ",), file_line_names),
                                 index + 1, ("+++ ",), file_line_names)
                if in_git_header:
                    # Every reading of a plain file line (e.g. before a timestamp tab) is checked too, fail closed.
                    if current_candidates is not None:
                        current_candidates = None if names is None else [*current_candidates, *names]
                elif pair_names is not None:
                    pair_names = None if names is None else [*pair_names, *names]

            if hunk is not None:
                old, new = hunk
                body = line.rstrip("\r\n")
                if line[:1] == "\\":
                    current_lines.append(out[index])
                    index += 1
                    continue
                if (line[:1] == " " or not body) and old > 0 and new > 0:
                    hunk = [old - 1, new - 1]
                elif line[:1] == "-" and old > 0:
                    hunk = [old - 1, new]
                elif line[:1] == "+" and new > 0:
                    hunk = [old, new - 1]
                else:
                    hunk = None  # the hunk ended (or its counts were wrong): this line is outside it
                if hunk is not None:
                    current_lines.append(out[index])
                    if hunk == [0, 0]:
                        hunk = None
                    index += 1
                    continue
                lenient = lenient or (kind == "git" and (old > 0 or new > 0))

            if pair and not broken and not (kind == "git" and (in_git_header or lenient)):
                close()
                kind, current_lines, in_git_header, hunk, lenient = "plain", out[index:index + 2], False, None, False
                try:
                    old_display, old_names = plain_file_line_names(line)
                    new_display, new_names = plain_file_line_names(lines[index + 1])
                except ValueError:
                    old_display = new_display = None
                    old_names, new_names = [], []
                    current_candidates = None
                else:
                    current_candidates = [*old_names, *new_names] or None
                    current_candidates = with_raw(with_raw(current_candidates, index, ("--- ",), file_line_names),
                                                  index + 1, ("+++ ",), file_line_names)
                current_file = new_display or old_display or unparsed_name()
                index += 2
                continue

            if line.startswith("@@") and kind is not None:
                in_git_header = False
                counts = hunk_line_counts(line)
                if counts is not None:
                    hunk = counts if counts != [0, 0] else None
                elif kind == "git":
                    lenient = True  # combined (@@@) or malformed hunk header: legacy whole-chunk attribution
                else:
                    # A plain chunk cannot be bounded without counts: exclude it up to the next git header.
                    current_candidates, broken = None, True
                current_lines.append(out[index])
                index += 1
                continue

            if kind == "git":
                if in_git_header and current_candidates is not None:
                    # A rename/copy or ---/+++ line can name a side the symmetric header reading hides.
                    try:
                        names = extended_header_names(line)
                    except ValueError:
                        current_candidates = None
                    else:
                        if names:
                            current_candidates = [*current_candidates, *names]
                    current_candidates = with_raw(current_candidates, index, (*_RENAME_COPY_LINES, *_FILE_LINES),
                                                  extended_header_names)
                current_lines.append(out[index])
            elif kind == "plain" and (line[:1] == "\\" or broken):
                current_lines.append(out[index])
            else:
                if kind is not None:
                    close()
                    kind, current_lines = None, []
                current_lines.append(out[index])
            index += 1

        close()
        return chunks

    def redact_secrets(self, text: str) -> Tuple[str, int, Dict[str, int]]:
        """
        Apply deterministic regex pattern matching to mask secrets with [REDACTED_SECRET].
        Returns (sanitized_text, total_redacted_count, category_counts).
        """
        sanitized = text
        total_count = 0
        cat_counts: Dict[str, int] = {}

        for cat_name, pattern, replacement in SECRET_PATTERNS:
            matches = pattern.findall(sanitized)
            if matches:
                count = len(matches)
                total_count += count
                cat_counts[cat_name] = cat_counts.get(cat_name, 0) + count
                sanitized = pattern.sub(replacement, sanitized)

        return sanitized, total_count, cat_counts

    def sanitize(
        self,
        diff_content: str,
        ignore_file_path: Optional[Path | str] = None,
    ) -> PreflightResult:
        """
        Perform complete preflight sanitization:
        1. Exclude ignored files according to .gptreviewignore and default patterns.
        2. Redact sensitive secrets from remaining diff chunks.
        3. Build PreflightAuditLog.
        """
        if ignore_file_path:
            file_patterns = self.load_ignore_file(ignore_file_path)
            for pat in file_patterns:
                if pat not in self.ignore_patterns:
                    self.ignore_patterns.append(pat)

        chunks = self.split_diff_by_file(diff_content)
        scanned_files: List[str] = []
        excluded_files: List[str] = []
        included_files: List[str] = []
        sanitized_chunks: List[str] = []

        total_redacted = 0
        total_cat_counts: Dict[str, int] = {}

        for file_path, candidates, chunk_text in chunks:
            clean_path = file_path.strip()
            if clean_path not in scanned_files:
                scanned_files.append(clean_path)

            # Fail closed: an unparseable header, or any reading of an ambiguous one that is ignored, excludes it.
            if candidates is None or any(
                self.matches_ignore(name) or self.matches_ignore(name.strip()) for name in candidates
            ):
                if clean_path not in excluded_files:
                    excluded_files.append(clean_path)
                continue

            if clean_path not in included_files:
                included_files.append(clean_path)

            # Redact secrets in this chunk
            sanitized_chunk, r_count, cat_counts = self.redact_secrets(chunk_text)
            total_redacted += r_count
            for k, v in cat_counts.items():
                total_cat_counts[k] = total_cat_counts.get(k, 0) + v

            sanitized_chunks.append(sanitized_chunk)

        final_sanitized_diff = "".join(sanitized_chunks)

        audit_log = PreflightAuditLog(
            scanned_files=scanned_files,
            excluded_files=excluded_files,
            included_files=included_files,
            redacted_token_count=total_redacted,
            redacted_categories=total_cat_counts,
        )

        return PreflightResult(
            sanitized_diff=final_sanitized_diff,
            audit_log=audit_log,
            scanned_files=scanned_files,
            excluded_files=excluded_files,
            included_files=included_files,
            redacted_count=total_redacted,
        )


def sanitize_diff_and_audit(
    diff_content: str,
    ignore_file: Optional[Path | str] = None,
    output_dir: Optional[Path | str] = None,
) -> PreflightResult:
    """Convenience function to sanitize diff and optionally write audit log."""
    sanitizer = PreflightSanitizer()
    res = sanitizer.sanitize(diff_content, ignore_file_path=ignore_file)

    if output_dir:
        out_p = Path(output_dir)
        out_p.mkdir(parents=True, exist_ok=True)
        audit_file = out_p / "preflight_audit_log.json"
        with open(audit_file, "w", encoding="utf-8") as f:
            json.dump(res.audit_log.to_dict(), f, indent=2)
        diff_file = out_p / "sanitized_diff.patch"
        with open(diff_file, "w", encoding="utf-8") as f:
            f.write(res.sanitized_diff)

    return res
