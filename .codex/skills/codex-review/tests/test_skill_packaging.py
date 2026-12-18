"""Packaging smoke checks only; runtime tests own semantic acceptance."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import yaml

ROOT_DIR = Path(__file__).resolve().parents[4]

AGENTS_SKILL_PATH = ROOT_DIR / ".agents" / "skills" / "codex-review" / "SKILL.md"
CODEX_SKILL_PATH = ROOT_DIR / ".codex" / "skills" / "codex-review" / "SKILL.md"
RUNNER_SCRIPT_PATH = ROOT_DIR / ".codex" / "skills" / "codex-review" / "scripts" / "runner.py"
CLASSIFIER_SCRIPT_PATH = ROOT_DIR / ".codex" / "skills" / "codex-review" / "scripts" / "classifier.py"
CLASSIFIER_TEST_PATH = ROOT_DIR / ".codex" / "skills" / "codex-review" / "tests" / "test_risk_classifier.py"


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        raise ValueError("File does not start with YAML frontmatter delimiter '---'")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("File does not contain closing YAML frontmatter delimiter '---'")
    data = yaml.safe_load(parts[1])
    return data or {}


def parse_level_two_sections(text: str) -> dict[str, str]:
    """Parse level-two Markdown sections without treating a word scan as policy."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    return {name: "\n".join(lines).strip() for name, lines in sections.items()}


def test_skill_files_exist_and_synchronized():
    """Verify that both .agents/skills and .codex/skills definitions exist and are identical."""
    assert AGENTS_SKILL_PATH.is_file(), f"Missing {AGENTS_SKILL_PATH}"
    assert CODEX_SKILL_PATH.is_file(), f"Missing {CODEX_SKILL_PATH}"

    agents_content = AGENTS_SKILL_PATH.read_text(encoding="utf-8")
    codex_content = CODEX_SKILL_PATH.read_text(encoding="utf-8")

    assert agents_content == codex_content, "Skill definitions in .agents and .codex must match exactly"


def test_yaml_frontmatter_structure():
    """Validate YAML frontmatter fields (name, description)."""
    text = AGENTS_SKILL_PATH.read_text(encoding="utf-8")
    frontmatter = parse_frontmatter(text)

    assert frontmatter.get("name") == "codex-review", "Skill name must be 'codex-review'"
    description = frontmatter.get("description", "")
    assert len(description) > 20, "Skill description must be comprehensive"

    assert "external headless" in description.lower()
    assert "adapter" in description.lower()


def test_executable_runner_command():
    """Packaging smoke: runner exists and exposes the intended entry surface."""
    assert RUNNER_SCRIPT_PATH.is_file(), f"Missing runner script at {RUNNER_SCRIPT_PATH}"

    res = subprocess.run(
        [sys.executable, str(RUNNER_SCRIPT_PATH), "--help"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert res.returncode == 0, f"runner.py --help failed with stderr: {res.stderr}"
    assert "External headless Codex review adapter" in res.stdout
    assert "review_request" in res.stdout
    assert "--force" not in res.stdout


def test_superseded_diff_risk_classifier_is_not_packaged() -> None:
    """Packaging smoke: removed review-trigger semantics cannot be imported accidentally."""
    assert not CLASSIFIER_SCRIPT_PATH.exists()
    assert not CLASSIFIER_TEST_PATH.exists()


def test_optional_adapter_parameters_are_documented():
    """The optional backend is usable without turning its flags into review semantics."""
    text = AGENTS_SKILL_PATH.read_text(encoding="utf-8")

    expected_parameters = [
        "--diff-file",
        "-d",
        "--task-name",
        "-t",
        "--output-dir",
        "-o",
        "--ignore-file",
        "--json",
        "--timeout",
        "--schema",
    ]

    for param in expected_parameters:
        assert param in text, f"Parameter '{param}' must be documented in SKILL.md"


def test_failure_codes_documented_in_skill():
    """Verify that all supervisor failure codes are documented with recovery actions."""
    text = AGENTS_SKILL_PATH.read_text(encoding="utf-8")

    expected_failure_codes = [
        "CODEX_STARTUP_FAILED",
        "CODEX_AUTH_FAILED",
        "CODEX_STALL_CONFIRMED",
        "CODEX_ABSOLUTE_TIMEOUT",
        "CODEX_OUTPUT_INVALID",
        "CODEX_INTERRUPT_TIMEOUT",
    ]

    for code in expected_failure_codes:
        assert code in text, f"Failure code '{code}' must be documented in SKILL.md"


def test_skill_defines_external_only_execution_boundary():
    text = AGENTS_SKILL_PATH.read_text(encoding="utf-8")
    sections = parse_level_two_sections(text)

    assert set(sections) >= {
        "Input Contract",
        "Execution Boundary",
        "Result Contract",
        "Boundaries",
    }
    execution = sections["Execution Boundary"]
    assert "exactly one" in execution
    assert "read-only" in execution
    assert "`multi_agent` enabled" in execution
    assert "delegation" in execution


def test_headless_bundle_is_documented_as_optional_and_lightweight():
    text = AGENTS_SKILL_PATH.read_text(encoding="utf-8")
    section = parse_level_two_sections(text)["Result Contract"]

    expected_artifacts = [
        "metadata.json",
        "events.jsonl",
        "stderr.log",
        "sanitized_diff.patch",
        "preflight_audit_log.json",
        "review_report.md",
    ]

    for art in expected_artifacts:
        assert art in section, f"Attempt bundle artifact '{art}' must be documented"

    assert "review_findings.json" in section
    assert "only when `--schema` is supplied" in section


def test_skill_does_not_require_packets_stage_modes_or_file_agendas():
    text = AGENTS_SKILL_PATH.read_text(encoding="utf-8")

    assert "--agenda-file" not in text
    assert "requirement | implementation" not in text
    assert "mandatory packet" not in text.lower()
    assert "SHIP token" not in text
    assert "freshness token" not in text


def test_no_hardcoded_developer_paths():
    """Ensure SKILL.md contains no leaked hardcoded local machine paths."""
    text = AGENTS_SKILL_PATH.read_text(encoding="utf-8")
    assert "/Users/" not in text, "SKILL.md must not contain local user home paths (/Users/)"
