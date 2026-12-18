from pathlib import Path
import subprocess
import pytest


def _find_repo_root() -> Path:
    cur = Path(__file__).resolve().parent
    for p in [cur, *cur.parents]:
        if (p / "scripts" / "claude-agy-teamwork").is_file():
            return p
    return Path(__file__).resolve().parents[4]


ROOT = _find_repo_root()


def test_repo_launcher_is_narrow_and_forwards_arguments() -> None:
    launcher = ROOT / "scripts" / "claude-agy-teamwork"
    if not launcher.is_file():
        pytest.skip("repository launcher not present in scoped snapshot")

    assert launcher.is_file()
    assert launcher.stat().st_mode & 0o111

    text = launcher.read_text(encoding="utf-8")
    assert "exec python3 -m claude_agy_teamwork.cli" in text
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


def test_repo_launcher_rejects_workspace_override() -> None:
    launcher = ROOT / "scripts" / "claude-agy-teamwork"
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
