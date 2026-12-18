from __future__ import annotations

from collections import Counter
from pathlib import Path
import hashlib
import json
import re
from typing import Any

from .model import AcceptanceCriterion, RequirementDoc


INCLUDED_FRONTMATTER = [
    "requirement_id",
    "feature_name",
    "updated_at",
    "readiness_status",
    "review_state_ref",
]
INCLUDED_SECTIONS = [
    "User Story",
    "Problem / Intent / Outcome",
    "Acceptance Criteria",
    "Out of Scope / Avoid",
    "Success Metrics",
    "Failure Condition",
    "Edge Cases",
    "Constraints",
    "Contract Preservation",
]
OPTIONAL_SEMANTIC_SECTIONS = ["Implementation Scope Boundaries"]
SEMANTIC_SECTIONS = INCLUDED_SECTIONS + OPTIONAL_SEMANTIC_SECTIONS
EXCLUDED_SECTIONS = {
    "Evidence Reviewed",
    "Post-Draft Stress Questions",
    "Requirement Review Agent Provenance",
    "Iteration Policy",
}


def normalize_text(value: str) -> str:
    lines = [line.rstrip() for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).strip()


def parse_scalar(value: str) -> Any:
    raw = value.strip()
    if raw in {"true", "false"}:
        return raw == "true"
    if raw in {"null", "~"}:
        return None
    if (raw.startswith('"') and raw.endswith('"')) or (raw.startswith("'") and raw.endswith("'")):
        return raw[1:-1]
    return raw


def parse_simple_mapping(text: str) -> dict[str, Any]:
    rows = [
        (len(line) - len(line.lstrip(" ")), line.strip())
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]

    def parse_block(index: int, indent: int) -> tuple[Any, int]:
        if index >= len(rows):
            return {}, index
        if rows[index][1].startswith("- "):
            output: list[Any] = []
            while index < len(rows) and rows[index][0] == indent and rows[index][1].startswith("- "):
                item = rows[index][1][2:].strip()
                index += 1
                if item.endswith(":") and ":" in item:
                    key = item[:-1].strip()
                    child, index = parse_block(index, rows[index][0] if index < len(rows) and rows[index][0] > indent else indent + 2)
                    output.append({key: child})
                elif ": " in item:
                    key, value = item.split(": ", 1)
                    output.append({key.strip(): parse_scalar(value)})
                elif index < len(rows) and rows[index][0] > indent:
                    child, index = parse_block(index, rows[index][0])
                    output.append({item: child})
                else:
                    output.append(parse_scalar(item))
            return output, index
        output: dict[str, Any] = {}
        while index < len(rows) and rows[index][0] == indent and not rows[index][1].startswith("- "):
            line = rows[index][1]
            if ":" not in line:
                index += 1
                continue
            key, value = line.split(":", 1)
            key = key.strip()
            index += 1
            if value.strip():
                output[key] = parse_scalar(value)
            elif index < len(rows) and rows[index][0] > indent:
                child, index = parse_block(index, rows[index][0])
                output[key] = child
            else:
                output[key] = {}
        return output, index

    parsed, _ = parse_block(0, rows[0][0] if rows else 0)
    return parsed if isinstance(parsed, dict) else {}


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        return {}, normalized
    end = normalized.find("\n---\n", 4)
    if end == -1:
        return {}, normalized
    return parse_simple_mapping(normalized[4:end]), normalized[end + 5 :]


def parse_sections(body: str) -> tuple[dict[str, str], list[str]]:
    sections: dict[str, list[str]] = {}
    counts: Counter[str] = Counter()
    current: str | None = None
    for line in body.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            counts[current] += 1
            sections.setdefault(current, [])
            continue
        if current is not None:
            sections[current].append(line)
    duplicates = [key for key, count in counts.items() if count > 1 and key in SEMANTIC_SECTIONS]
    return {key: normalize_text("\n".join(value)) for key, value in sections.items()}, duplicates


def normalize_ac_id(ac_id: str) -> str:
    match = re.fullmatch(r"AC-(\d+)([a-z]?)", ac_id, re.IGNORECASE)
    if not match:
        return ac_id.upper()
    return f"AC-{int(match.group(1))}{match.group(2).lower()}"


def parse_acceptance_criteria(section: str) -> tuple[list[AcceptanceCriterion], list[str], list[str]]:
    criteria: list[AcceptanceCriterion] = []
    current_id: str | None = None
    current_lines: list[str] = []

    for line in section.splitlines():
        h_match = re.match(r"^#{2,4}\s+(?:\*\*)?AC[- ]?(\d+[a-z]?)(?:\*\*)?(?:\s*[:—–-]\s*(.*))?$", line, re.IGNORECASE)
        if h_match:
            if current_id is not None:
                criteria.append(build_ac(current_id, current_lines))
            ac_num = h_match.group(1)
            current_id = f"AC-{ac_num}"
            current_lines = [h_match.group(2).strip()] if h_match.group(2) else []
            continue

        if line.startswith("- ") or line.startswith("* "):
            content = line[2:].strip()
            m = re.match(r"^(?:\*\*)?AC[- ]?(\d+[a-z]?)(?:\*\*)?", content, re.IGNORECASE)
            if m:
                if current_id is not None:
                    criteria.append(build_ac(current_id, current_lines))
                current_id = f"AC-{m.group(1)}"
                rest = content[m.end():].strip()
                if re.search(r"(?:\*\*)?:\s*(?:\*\*)?$", rest):
                    current_lines = []
                else:
                    m_bold_colon = re.search(r"(?:\*\*:|:\*\*)\s*(.*)$", rest)
                    if m_bold_colon:
                        current_lines = [m_bold_colon.group(1).strip()]
                    else:
                        colon_split = re.split(r":\s+", rest, maxsplit=1)
                        if len(colon_split) == 2:
                            current_lines = [colon_split[1].strip()]
                        else:
                            current_lines = [re.sub(r"^[—–-]\s*", "", rest).strip()]
                continue

        if current_id is not None:
            current_lines.append(line.strip())

    if current_id is not None:
        criteria.append(build_ac(current_id, current_lines))

    counts = Counter(item.ac_id for item in criteria)
    duplicates = [ac_id for ac_id, count in counts.items() if count > 1]
    normalized: dict[str, list[str]] = {}
    for item in criteria:
        normalized.setdefault(normalize_ac_id(item.ac_id), []).append(item.ac_id)
    collisions = ["/".join(ids) for ids in normalized.values() if len(set(ids)) > 1]
    return criteria, duplicates, collisions


def build_ac(ac_id: str, lines: list[str]) -> AcceptanceCriterion:
    text_parts: list[str] = []
    verification_parts: list[str] = []
    for line in lines:
        if line.startswith("- Verification:"):
            verification_parts.append(line.split(":", 1)[1].strip())
        elif line:
            text_parts.append(line)
    return AcceptanceCriterion(ac_id, normalize_text(" ".join(text_parts)), normalize_text(" ".join(verification_parts)))


def read_requirement(requirement_dir: Path) -> RequirementDoc:
    path = requirement_dir / "requirements.md"
    frontmatter, body = split_frontmatter(path.read_text(encoding="utf-8"))
    sections, duplicate_sections = parse_sections(body)
    criteria, duplicates, collisions = parse_acceptance_criteria(sections.get("Acceptance Criteria", ""))
    missing_sections = [section for section in INCLUDED_SECTIONS if section not in sections]
    return RequirementDoc(path, frontmatter, sections, criteria, duplicates, duplicate_sections, missing_sections, collisions)


def read_review_state(requirement_dir: Path) -> dict[str, Any]:
    doc = read_requirement(requirement_dir)
    ref = str(doc.frontmatter.get("review_state_ref", "review-state.yml"))
    if Path(ref).name != ref:
        return {}
    path = requirement_dir / ref
    return parse_simple_mapping(path.read_text(encoding="utf-8")) if path.exists() else {}


def implementation_expansion_gate_active(review_state: dict[str, Any]) -> bool:
    reviews = review_state.get("reviews", {})
    review_map = reviews if isinstance(reviews, dict) else {}
    return (
        review_state.get("schema_version") == "requirement_review_state_v2"
        or "implementation_expansion" in review_map
    )


def read_review_triggers(requirement_dir: Path) -> list[str]:
    path = requirement_dir / "evaluation" / "review-triggers.yml"
    if not path.exists():
        return []
    value = parse_simple_mapping(path.read_text(encoding="utf-8")).get("triggers", [])
    return [str(item) for item in value] if isinstance(value, list) else []


def stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def semantic_payload(requirement_dir: Path) -> dict[str, Any]:
    doc = read_requirement(requirement_dir)
    review_state = read_review_state(requirement_dir)
    frontmatter = {}
    for key in INCLUDED_FRONTMATTER:
        frontmatter[key] = doc.frontmatter.get(key)
    sections = {}
    for key in INCLUDED_SECTIONS:
        sections[key] = doc.sections.get(key)
    if implementation_expansion_gate_active(review_state):
        for key in OPTIONAL_SEMANTIC_SECTIONS:
            if key in doc.sections:
                sections[key] = doc.sections[key]
    return {
        "frontmatter": frontmatter,
        "sections": sections,
    }


def legacy_requirement_hash(requirement_dir: Path) -> str:
    """The pre-v2 hash is retained solely for exact, already-approved human skips."""
    return hashlib.sha256(stable_json(semantic_payload(requirement_dir)).encode()).hexdigest()


def requirement_hash(requirement_dir: Path) -> str:
    payload = semantic_payload(requirement_dir)
    if read_review_state(requirement_dir).get("schema_version") == "requirement_review_state_v1":
        return hashlib.sha256(stable_json(payload).encode()).hexdigest()
    payload["frontmatter"].pop("updated_at", None)
    return hashlib.sha256(stable_json(payload).encode()).hexdigest()


def ac_digest(criterion: AcceptanceCriterion) -> str:
    payload = {"acceptance_criterion_id": criterion.ac_id, "text": criterion.text, "verification": criterion.verification}
    return hashlib.sha256(stable_json(payload).encode()).hexdigest()
