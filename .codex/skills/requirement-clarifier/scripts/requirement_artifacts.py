#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys


FRONTMATTER_KEYS = [
    "requirement_id",
    "feature_name",
    "updated_at",
    "readiness_status",
    "review_state_ref",
]
REVIEW_STATE_KEYS = ["schema_version", "requirement_id", "overall_status", "reviews"]
EXPANSION_REVIEW_STATUSES = {
    "EXPANSION_GUARD_SHIP",
    "EXPANSION_GUARD_FINDINGS",
    "EXPANSION_GUARD_BLOCKED_INVALID",
    "EXPANSION_GUARD_BLOCKED_UNAVAILABLE",
    "FALLBACK_SELF_EXPANSION_USED",
    "NOT_RUN",
}
ACCEPTED_EXPANSION_REVIEW_STATUSES = {
    "EXPANSION_GUARD_SHIP",
}
SHORTCUT_RESISTANCE_STATUSES = {
    "SHORTCUT_RESISTANCE_SHIP",
    "SHORTCUT_RESISTANCE_FINDINGS",
    "SHORTCUT_RESISTANCE_BLOCKED_INVALID",
    "SHORTCUT_RESISTANCE_BLOCKED_UNAVAILABLE",
    "FALLBACK_SELF_SHORTCUT_USED",
    "NOT_RUN",
}
ACCEPTED_SHORTCUT_RESISTANCE_STATUSES = {
    "SHORTCUT_RESISTANCE_SHIP",
}
OAC_REVIEW_STATUSES = {
    "OAC_SHIP",
    "OAC_FINDINGS",
    "OAC_NOT_APPLICABLE",
    "OAC_BLOCKED_INVALID",
    "OAC_BLOCKED_UNAVAILABLE",
    "NOT_RUN",
}
ACCEPTED_OAC_REVIEW_STATUSES = {"OAC_SHIP", "OAC_NOT_APPLICABLE"}
REVIEW_STATE_SCHEMA_VERSIONS = {
    "requirement_review_state_v1",
    "requirement_review_state_v2",
}
REVALIDATION_COMMAND = (
    "python3 .codex/skills/requirement-clarifier/scripts/requirement_artifacts.py "
    "--requirements-root <requirements-root>"
)


def with_revalidation(errors: list[str], path: Path) -> list[str]:
    if not errors:
        return errors
    return [
        *errors,
        f"{path}: after repair, revalidate with `{REVALIDATION_COMMAND}`",
    ]


def split_frontmatter(text: str) -> tuple[list[str], str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        raise ValueError("requirements.md must start with front matter")
    end = normalized.find("\n---\n", 4)
    if end == -1:
        raise ValueError("requirements.md front matter is malformed")
    return normalized[4:end].splitlines(), normalized[end + 5 :]


def top_level_scalars(lines: list[str]) -> dict[str, str]:
    output: dict[str, str] = {}
    for line in lines:
        if line.startswith(" ") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        output[key.strip()] = value.strip().strip('"').strip("'")
    return output


def second_level_sections(body: str) -> set[str]:
    return {
        line[3:].strip()
        for line in body.splitlines()
        if line.startswith("## ")
    }


def review_fields(lines: list[str]) -> list[tuple[str, list[str]]]:
    reviews: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    for line in lines:
        match = re.match(r"^  ([a-z0-9_]+):$", line)
        if match:
            current = []
            reviews.append((match.group(1), current))
        elif current is not None and re.match(r"^    [a-z_]+:", line):
            current.append(line.strip().split(":", 1)[0])
    return reviews


def review_records(lines: list[str]) -> dict[str, dict[str, str]]:
    records: dict[str, dict[str, str]] = {}
    current: dict[str, str] | None = None
    for line in lines:
        review_match = re.match(r"^  ([a-z0-9_]+):$", line)
        if review_match:
            current = {}
            records[review_match.group(1)] = current
            continue
        field_match = re.match(r"^    ([a-z_]+):\s*(.*)$", line)
        if current is not None and field_match:
            current[field_match.group(1)] = field_match.group(2).strip().strip('"').strip("'")
    return records


def review_artifact_diagnostic(requirement_dir: Path, artifact: str) -> tuple[bool, str]:
    reference = artifact.strip()
    if not reference:
        return False, "artifact reference is missing"
    if reference in {"none", "inline-transcript"}:
        return False, f"artifact {reference!r} is not durable file evidence"
    candidate = Path(reference)
    if candidate.is_absolute():
        return False, f"artifact {reference!r} must be requirement-relative, not absolute"
    root = requirement_dir.resolve()
    resolved = (root / candidate).resolve()
    try:
        resolved.relative_to(root)
    except ValueError:
        return False, f"artifact {reference!r} resolves outside the requirement directory"
    if not resolved.is_file():
        return False, f"artifact {reference!r} is not an existing requirement-relative file"
    return True, ""


def validate_requirement(path: Path) -> list[str]:
    errors: list[str] = []
    try:
        frontmatter, body = split_frontmatter(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return with_revalidation([f"{path}: {exc}"], path)
    keys = [line.split(":", 1)[0] for line in frontmatter if line and not line.startswith(" ")]
    if keys != FRONTMATTER_KEYS:
        return with_revalidation(
            [f"{path}: front matter keys must be exactly {FRONTMATTER_KEYS}; got {keys}"],
            path,
        )
    values = top_level_scalars(frontmatter)
    if values.get("review_state_ref") != "review-state.yml":
        errors.append(f"{path}: review_state_ref must be review-state.yml")
    updated_line = next((line for line in frontmatter if line.startswith("updated_at:")), "")
    if not re.fullmatch(r'updated_at: "\d{4}-\d{2}-\d{2}"', updated_line):
        errors.append(f"{path}: updated_at must be a quoted YYYY-MM-DD date")

    state_path = path.parent / "review-state.yml"
    if not state_path.exists():
        return with_revalidation(errors + [f"{state_path}: missing"], path)
    state = state_path.read_text(encoding="utf-8").splitlines()
    state_keys = [line.split(":", 1)[0] for line in state if line and not line.startswith(" ")]
    if state_keys != REVIEW_STATE_KEYS:
        errors.append(f"{state_path}: top-level keys must be exactly {REVIEW_STATE_KEYS}; got {state_keys}")
    state_values = top_level_scalars(state)
    schema_version = state_values.get("schema_version")
    if schema_version not in REVIEW_STATE_SCHEMA_VERSIONS:
        errors.append(
            f"{state_path}: invalid schema_version {schema_version or '<missing>'!r}; expected "
            "requirement_review_state_v1 or requirement_review_state_v2"
        )
    if state_values.get("requirement_id") != values.get("requirement_id"):
        errors.append(f"{state_path}: requirement_id does not match requirements.md")
    if not state_values.get("overall_status"):
        errors.append(f"{state_path}: overall_status is required")
    records = review_records(state)
    for review, fields in review_fields(state):
        if fields != ["status", "artifact"]:
            errors.append(
                f"{state_path}: review {review} must contain exactly status and artifact; got {fields}"
            )
    expansion = records.get("implementation_expansion")
    expansion_required = (
        schema_version == "requirement_review_state_v2"
        or expansion is not None
    )
    if expansion_required and "Implementation Scope Boundaries" not in second_level_sections(body):
        errors.append(
            f"{path}: Implementation Scope Boundaries section is required when the implementation "
            "expansion gate is active"
        )
    if expansion is not None:
        status = expansion.get("status", "")
        if status not in EXPANSION_REVIEW_STATUSES:
            errors.append(f"{state_path}: invalid implementation_expansion status {status!r}")
    if values.get("readiness_status") == "Ready" and expansion_required:
        if expansion is None:
            errors.append(f"{state_path}: implementation_expansion review is required for Ready")
        elif expansion.get("status") not in ACCEPTED_EXPANSION_REVIEW_STATUSES:
            errors.append(
                f"{state_path}: implementation_expansion status {expansion.get('status')!r} "
                "is not accepted for Ready"
            )
        else:
            artifact_ok, artifact_detail = review_artifact_diagnostic(
                path.parent, expansion.get("artifact", "")
            )
            if not artifact_ok:
                errors.append(
                    f"{state_path}: accepted implementation_expansion review requires an existing "
                    f"requirement-relative file: {artifact_detail}"
                )
    shortcut = records.get("shortcut_resistance")
    if shortcut is not None:
        status = shortcut.get("status", "")
        if status not in SHORTCUT_RESISTANCE_STATUSES:
            errors.append(f"{state_path}: invalid shortcut_resistance status {status!r}")
        if values.get("readiness_status") == "Ready" and status in ACCEPTED_SHORTCUT_RESISTANCE_STATUSES:
            artifact_ok, artifact_detail = review_artifact_diagnostic(
                path.parent, shortcut.get("artifact", "")
            )
            if not artifact_ok:
                errors.append(
                    f"{state_path}: accepted shortcut_resistance review requires an existing "
                    f"requirement-relative file: {artifact_detail}"
                )
    # An explicit entry activates the new contract without inferring applicability
    # from prose or retroactively rejecting historical v1/v2 requirement artifacts.
    # Independent OAC review owns applicability and the transcript's semantic truth.
    oac = records.get("oac_review")
    if oac is not None:
        status = oac.get("status", "")
        if status not in OAC_REVIEW_STATUSES:
            errors.append(f"{state_path}: invalid oac_review status {status!r}")
        if values.get("readiness_status") == "Ready":
            if status not in ACCEPTED_OAC_REVIEW_STATUSES:
                errors.append(
                    f"{state_path}: oac_review status {status!r} is not accepted for Ready"
                )
            elif oac.get("artifact") != "inline-transcript":
                artifact_ok, artifact_detail = review_artifact_diagnostic(
                    path.parent, oac.get("artifact", "")
                )
                if not artifact_ok:
                    errors.append(
                        f"{state_path}: accepted oac_review requires a preserved inline-transcript "
                        f"or existing requirement-relative file: {artifact_detail}"
                    )
    return with_revalidation(errors, path)


def validate(requirements_root: Path) -> int:
    paths = sorted(requirements_root.glob("*/requirements.md"))
    if not paths:
        print(f"requirement artifact format verification passed (no requirement artifacts under {requirements_root})")
        return 0
    errors = [error for path in paths for error in validate_requirement(path)]
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("requirement artifact format verification passed")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--requirements-root", type=Path, default=Path("requirements"))
    args = parser.parse_args()
    return validate(args.requirements_root)


if __name__ == "__main__":
    raise SystemExit(main())
