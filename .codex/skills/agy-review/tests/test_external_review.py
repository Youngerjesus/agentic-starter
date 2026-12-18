"""Both hosts must issue the same read-only review command."""

from pathlib import Path
import shlex

import yaml

ROOT = Path(__file__).resolve().parents[4]


def test_external_review_entrypoints():
    source = ROOT / ".codex/skills/agy-review/SKILL.md"
    mirror = ROOT / ".claude/skills/agy-review/SKILL.md"
    assert mirror.resolve().is_relative_to(ROOT / ".claude/skills")
    assert mirror.read_bytes() == source.read_bytes()
    text = source.read_text()
    assert yaml.safe_load(text.split("---", 2)[1])["name"] == "agy-review"
    command = shlex.split(text.split("```bash", 1)[1].split("```", 1)[0].replace("\\\n", ""))
    assert (ROOT / command[0]).is_file()
    assert command[1:] == [
        "companion", "--skill", "external-review", "--stage", "review-$round",
        "--run-dir", "$run_dir", "--brief", "$run_dir/brief.md",
    ]
