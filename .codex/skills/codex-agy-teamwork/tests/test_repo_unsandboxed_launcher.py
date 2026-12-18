from pathlib import Path
import subprocess
import pytest


def _find_repo_root() -> Path:
    cur = Path(__file__).resolve().parent
    for p in [cur, *cur.parents]:
        if (p / "scripts" / "codex-agy-teamwork").is_file():
            return p
    return Path(__file__).resolve().parents[4]


ROOT = _find_repo_root()


def test_repo_launcher_is_narrow_and_forwards_arguments() -> None:
    launcher = ROOT / "scripts" / "codex-agy-teamwork"
    if not launcher.is_file():
        pytest.skip("repository launcher not present in scoped snapshot")

    assert launcher.is_file()
    assert launcher.stat().st_mode & 0o111

    text = launcher.read_text(encoding="utf-8")
    assert "exec python3 -m codex_agy_teamwork.cli" in text
    assert '--workspace "$REPO_ROOT" "$@"' in text
    assert "eval " not in text


def test_starter_does_not_preapprove_shell_commands() -> None:
    import json

    for rule in (ROOT / ".codex/rules").glob("*.rules"):
        assert 'decision = "allow"' not in rule.read_text(encoding="utf-8")
    settings = ROOT / ".claude/settings.json"
    if settings.exists():
        data = json.loads(settings.read_text(encoding="utf-8"))
        assert not data.get("enableAllProjectMcpServers")
        assert not any(entry.startswith("Bash") for entry in data.get("permissions", {}).get("allow", []))


def test_skill_routes_operator_commands_through_the_dedicated_launcher() -> None:
    skill_file = Path(__file__).resolve().parents[1] / "SKILL.md"
    skill = skill_file.read_text(encoding="utf-8")

    for command in (
        "preflight",
        "init",
        "run",
        "status",
        "resume",
        "decide",
        "repair",
    ):
        assert f"scripts/codex-agy-teamwork {command}" in skill

    assert "PYTHONPATH=.codex/skills/codex-agy-teamwork/scripts python3 -m" not in skill


def test_repo_launcher_rejects_workspace_override() -> None:
    launcher = ROOT / "scripts" / "codex-agy-teamwork"
    if not launcher.is_file():
        pytest.skip("repository launcher not present in scoped snapshot")
    result = subprocess.run(
        [str(launcher), "--workspace", "/tmp", "--version"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 2
    assert "--workspace is fixed to the repository root" in result.stderr
