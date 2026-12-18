"""Claude Code agent registry: an agent is registered by `.claude/agents/<name>.md`."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import hashlib

import yaml

AGENTS_DIR = Path(".claude") / "agents"
READ_ONLY_DENIED_TOOLS = frozenset({"Edit", "Write"})


def is_repository_root(path: Path) -> bool:
    return (path / AGENTS_DIR).is_dir() or (path / ".claude" / "settings.json").is_file()


def agent_definition_path(repository_root: Path, role: str) -> Path:
    agents_dir = (repository_root / AGENTS_DIR).resolve()
    path = (agents_dir / f"{role}.md").resolve()
    path.relative_to(agents_dir)
    if not path.is_file():
        raise ValueError(f"COMPATIBLE_REVIEWER_UNAVAILABLE:{role}")
    return path


def agent_frontmatter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError("AGENT_FRONTMATTER_MISSING")
    parts = text.split("\n---", 1)
    if len(parts) != 2:
        raise ValueError("AGENT_FRONTMATTER_MISSING")
    value = yaml.safe_load(parts[0][3:])
    if not isinstance(value, dict):
        raise ValueError("AGENT_FRONTMATTER_INVALID")
    return value


def _tool_names(value: Any) -> set[str]:
    if isinstance(value, str):
        return {item for item in value.replace(",", " ").split() if item}
    if isinstance(value, list):
        return {str(item).strip() for item in value}
    return set()


def is_read_only(frontmatter: dict[str, Any]) -> bool:
    if READ_ONLY_DENIED_TOOLS <= _tool_names(frontmatter.get("disallowedTools")):
        return True
    if "tools" in frontmatter:
        return not (READ_ONLY_DENIED_TOOLS & _tool_names(frontmatter.get("tools")))
    return False


def registry_digest(repository_root: Path) -> str:
    """Digest of the registration surface: each agent's file name and frontmatter, sorted by name."""
    agents_dir = repository_root / AGENTS_DIR
    if not agents_dir.is_dir():
        raise FileNotFoundError(str(agents_dir))
    digest = hashlib.sha256()
    for path in sorted(p for p in agents_dir.glob("*.md") if p.is_file()):
        frontmatter = path.read_text(encoding="utf-8").partition("\n---\n")[0]
        digest.update(path.name.encode("utf-8") + b"\0" + frontmatter.encode("utf-8") + b"\0")
    return digest.hexdigest()
