#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any
from urllib.parse import unquote


REQUIRED_SECTIONS = ["## Workflow", "## Anti-Patterns"]
# Structural aliases for existing procedures and explicit boundaries, not a
# semantic assertion that the instructions are correct or sufficient.
SECTION_TITLES = {
    "## Workflow": {
        "workflow", "core workflow", "mandatory workflow", "standard flow",
        "process", "cli execution guide", "execution boundary",
    },
    "## Anti-Patterns": {
        "anti-patterns", "rules", "operating rules", "constraints", "boundaries",
        "non-authorship invariant", "core architectural invariants",
        "safety rules", "safety retained", "failure handling",
        "prompt-writing rules", "output rules", "evidence rules",
    },
}
# A shell variable such as $B is portable; private paths and foreign tool
# contracts remain findings. Binary availability needs direct execution.
FORBIDDEN_LEAKS = (
    "/Users/",
    "/home/",
    "AskUserQuestion",
    "subagent_type:",
    ".claude/settings.json",
    ".claude/settings.local.json",
)
LIFECYCLE_TEST = "tests/codex/verify_skill_lifecycle_pack.py"
SKILL_REFERENCE = re.compile(
    r"""(?<![\w./~$\\-])(?P<prefix>(?:[\w.{}$~+-]*/)*)(?P<pack>\.(?:codex|claude)/skills)"""
    r"""(?P<tail>/[^\s`"'()\[\],:;|#]*)?(?![\w/-])"""
)
# Inline destinations may use angle brackets, an optional title, and an anchor.
MARKDOWN_DESTINATION = re.compile(
    r"""(?<=\]\()[ \t]*(?:<(?P<angle>[^<>\n]*)>|(?P<bare>[^\s()]*))"""
    r"""(?:[ \t]+(?:"[^"\n]*"|'[^'\n]*'|\([^()\n]*\)))?[ \t]*(?=\))"""
)
NAMED_PACK = re.compile(r"(?:^|/)(\.(?:codex|claude)/skills)(?:/|$)")
URL_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
PATH_COMPONENT = re.compile(r"[\w.@+-]+")
PLACEHOLDER = re.compile(r"<[\w-]+>")


def verify_mode_commands(root: Path, mode: str) -> tuple[list[str], str | None]:
    verify = root / "scripts" / "verify"
    if not verify.is_file() or not os.access(verify, os.X_OK):
        return [], "scripts/verify is missing or not executable"
    with tempfile.TemporaryDirectory() as directory:
        temporary = Path(directory)
        capture = temporary / "commands.log"
        fake_python = temporary / "python"
        fake_python.write_text(
            f"#!{sys.executable}\n"
            "import os, sys\n"
            "with open(os.environ['SKILLPACK_VERIFY_CAPTURE_PATH'], 'a', encoding='utf-8') as stream:\n"
            "    stream.write(sys.argv[1] + '\\n')\n",
            encoding="utf-8",
        )
        fake_python.chmod(0o755)
        environment = os.environ.copy()
        environment["PYTHON"] = str(fake_python)
        environment["VERIFY_REGRESSION_OUTPUT_DIR"] = directory
        environment["SKILLPACK_VERIFY_CAPTURE_PATH"] = str(capture)
        # Use the verifier's existing capture interface so its guardian does not
        # swallow nested dispatch when the fake interpreter intercepts it.
        environment["VERIFY_CAPTURE_PATH"] = str(capture)
        try:
            result = subprocess.run(
                [str(verify), mode],
                cwd=root,
                env=environment,
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return [], f"scripts/verify {mode} could not be inspected: {error}"
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
            return [], f"scripts/verify {mode} could not be inspected: {detail}"
        commands = capture.read_text(encoding="utf-8").splitlines() if capture.exists() else []
        return commands, None


def check_skillpack(root: Path) -> dict[str, Any]:
    root = root.resolve()
    skills_dir = root / ".codex" / "skills"
    issues: list[dict[str, Any]] = []
    skill_files = sorted(skills_dir.glob("*/SKILL.md")) if skills_dir.exists() else []
    for skill_file in skill_files:
        skill = skill_file.parent.name
        text = skill_file.read_text(encoding="utf-8")
        frontmatter = parse_frontmatter(text)
        if frontmatter.get("name") != skill:
            issues.append(issue(skill, "critical", "frontmatter_name", f"name must be {skill}"))
        if not frontmatter.get("description"):
            issues.append(issue(skill, "major", "frontmatter_description", "description is required"))
        sections = populated_section_titles(text)
        for section in REQUIRED_SECTIONS:
            if not has_section(sections, section):
                issues.append(issue(skill, "major", "missing_section", f"{section} or equivalent populated guidance is required"))
        issues.extend(check_references(root, skill_file, text))
    lifecycle_present = any((skills_dir / name / "SKILL.md").exists() for name in ["skill-optimizer", "skillify", "skillpack-check"])
    if lifecycle_present:
        commands, inspection_error = verify_mode_commands(root, "--codex-tooling")
        if inspection_error:
            issues.append(issue("repo", "major", "verify_missing_lifecycle", inspection_error))
        elif LIFECYCLE_TEST not in commands:
            issues.append(issue("repo", "major", "verify_missing_lifecycle", "scripts/verify --codex-tooling must run lifecycle verification"))
    actions = [format_action(row) for row in issues if row["severity"] in {"critical", "major"}]
    healthy = not actions
    return {
        "healthy": healthy,
        "summary": "Codex skillpack healthy" if healthy else f"Codex skillpack needs attention: {len(actions)} action(s)",
        "actions": actions,
        "skills_checked": len(skill_files),
        "issues": issues,
    }


def check_references(root: Path, skill_file: Path, body: str) -> list[dict[str, str]]:
    skill = skill_file.parent.name
    findings = [
        issue(skill, "major", "host_specific_leak", f"forbidden host-specific token {token!r}")
        for token in FORBIDDEN_LEAKS if token in body
    ]
    if re.search(r"(?<![\w-])allowed-tools[ \t]*:", body):
        findings.append(issue(skill, "major", "host_specific_leak", "forbidden host-specific key 'allowed-tools'"))
    reference_findings = set()

    def check_destination(match: re.Match[str]) -> str:
        destination = match["angle"] if match["angle"] is not None else match["bare"]
        if URL_SCHEME.match(destination) or destination.startswith("//"):
            return " "
        relative = unquote(re.split(r"[?#]", destination, maxsplit=1)[0])
        if relative.startswith(("/", "~", "$")):
            reference_findings.add((
                "host_specific_leak", f"use a document-relative link instead of {destination!r}",
            ))
        elif relative and not valid_markdown_reference(root, skill_file, relative):
            reference_findings.add((
                "invalid_skill_reference", f"unresolved local Markdown destination {destination!r}",
            ))
        return " "

    prose = MARKDOWN_DESTINATION.sub(check_destination, body)
    for match in SKILL_REFERENCE.finditer(prose):
        prefix = match["prefix"]
        tail = match["tail"] or ""
        following = prose[match.end():match.end() + 1]
        reference = match[0]
        if tail.endswith(".") and not tail.endswith("..") and following not in ("`", '"', "'", ")"):
            tail = tail[:-1]
            reference = reference[:-1]
        if prefix.startswith(("/", "~", "$")):
            reference_findings.add((
                "host_specific_leak", f"use a checkout-relative skill path instead of {reference!r}",
            ))
        elif not valid_skill_reference(root, skill_file, prefix, match["pack"], tail):
            reference_findings.add((
                "invalid_skill_reference", f"unresolved or malformed checkout skill path {reference!r}",
            ))
    findings.extend(issue(skill, "major", code, message) for code, message in sorted(reference_findings))
    return findings


def valid_markdown_reference(root: Path, skill_file: Path, relative: str) -> bool:
    addressed = skill_file.parent / relative
    lexical_target = Path(os.path.normpath(addressed))
    try:
        target = addressed.resolve(strict=True)
        required_root = root
        if named_pack := NAMED_PACK.search(relative):
            pack = root / named_pack[1]
            if not lexical_target.is_relative_to(pack):
                return False
            required_root = pack.resolve(strict=True)
        return (
            lexical_target.is_relative_to(root)
            and required_root.is_relative_to(root)
            and target.is_relative_to(required_root)
            and (target.is_dir() or (target.is_file() and not relative.endswith("/")))
        )
    except (OSError, RuntimeError, ValueError):
        return False


def valid_skill_reference(root: Path, skill_file: Path, prefix: str, pack: str, tail: str) -> bool:
    if prefix and any(part not in {".", ".."} for part in prefix[:-1].split("/")):
        return False
    base = skill_file.parent if prefix.startswith("../") else root
    pack_dir = root / pack
    parts = tail.removesuffix("/")[1:].split("/") if tail not in {"", "/"} else []
    if any(part in {"", ".", ".."} for part in parts):
        return False
    if any(not (PATH_COMPONENT.fullmatch(part) or PLACEHOLDER.fullmatch(part) or part in {"*", "**"}) for part in parts):
        return False
    try:
        resolved_pack = pack_dir.resolve(strict=True)
        if not resolved_pack.is_dir() or not resolved_pack.is_relative_to(root):
            return False
        if (base / prefix / pack).resolve(strict=True) != resolved_pack:
            return False
        # Explicit placeholders document paths whose values the caller supplies,
        # including output files. The concrete directory prefix must exist.
        for index, part in enumerate(parts):
            if PLACEHOLDER.fullmatch(part):
                parent = resolved_pack.joinpath(*parts[:index]).resolve(strict=True)
                return parent.is_dir() and parent.is_relative_to(resolved_pack)
        if any(part in {"*", "**"} for part in parts):
            matches = list(resolved_pack.glob("/".join(parts)))
            return bool(matches) and all(
                candidate.resolve(strict=True).is_relative_to(resolved_pack)
                and (candidate.is_file() or candidate.is_dir())
                for candidate in matches
            )
        target = resolved_pack.joinpath(*parts).resolve(strict=True)
        return target.is_relative_to(resolved_pack) and (
            target.is_dir() or (target.is_file() and not tail.endswith("/"))
        )
    except (OSError, RuntimeError, ValueError):
        return False


def populated_section_titles(text: str) -> set[str]:
    """Read actual Markdown sections, excluding heading examples in fences."""
    lines = text.splitlines()
    heading_pattern = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$")
    fence_pattern = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
    headings: list[tuple[int, int, str]] = []
    fence: str | None = None
    for index, line in enumerate(lines):
        marker = fence_pattern.match(line)
        if fence is not None:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2].strip():
                fence = None
            continue
        if marker:
            fence = marker[1]
            continue
        heading = heading_pattern.match(line)
        if heading:
            title = re.sub(r"\s+#+\s*$", "", heading[2]).strip().casefold()
            title = re.sub(r"^\d+[.)]\s+", "", title)
            headings.append((index, len(heading[1]), title))
    populated: set[str] = set()
    for ordinal, (start, level, title) in enumerate(headings):
        if level < 2:
            continue
        end = next((i for i, other_level, _ in headings[ordinal + 1:] if other_level <= level), len(lines))
        if any(line.strip() and not heading_pattern.match(line) and not fence_pattern.match(line) for line in lines[start + 1:end]):
            populated.add(title)
    return populated


def has_section(titles: set[str], section: str) -> bool:
    if titles & SECTION_TITLES[section]:
        return True
    return section == "## Anti-Patterns" and any(re.search(r"\banti-patterns\b", title) for title in titles)


def issue(skill: str, severity: str, code: str, message: str) -> dict[str, str]:
    return {"skill": skill, "severity": severity, "code": code, "message": message}


def format_action(row: dict[str, str]) -> str:
    return f"Fix {row['skill']}: {row['message']}"


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}
    result: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if ":" not in line or line.startswith(" "):
            continue
        key, value = line.split(":", 1)
        result[key.strip()] = value.strip().strip("'\"")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Check Codex skillpack health")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    report = check_skillpack(args.root.resolve())
    if not args.quiet or not report["healthy"]:
        print(json.dumps(report, indent=2))
    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
