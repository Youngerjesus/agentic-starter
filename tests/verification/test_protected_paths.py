import json
import os
import shlex
import subprocess
from pathlib import Path

import pytest

from scripts.dev import protected_paths

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def world(tmp_path, monkeypatch):
    dev = tmp_path / "dev"
    external = tmp_path / "owner files"
    directory = external / "protected"
    dev.mkdir()
    directory.mkdir(parents=True)
    (directory / "readme.txt").touch()
    file = external / "sealed.txt"
    db = external / "catalog.db"
    file.touch()
    db.touch()
    config = external / "guard.json"
    config.write_text(json.dumps({
        "files": [str(file)],
        "directories": [str(directory)],
        "sqlite_databases": [str(db)],
    }), encoding="utf-8")
    monkeypatch.setenv(protected_paths.CONFIG_VARIABLE, str(config))
    return dev, directory, file, db, config


def call(tool, payload, cwd):
    return {"tool_name": tool, "tool_input": payload, "cwd": str(cwd)}


def bash(world, command, cwd=None):
    dev, directory, file, db, config = world
    values = {key: shlex.quote(str(path)) for key, path in
              zip(("dev", "protected", "file", "db", "config", "parent"),
                  (dev, directory, file, db, config, directory.parent))}
    return protected_paths.decide(call("Bash", {"command": command.format(**values)}, cwd or dev))


@pytest.mark.parametrize("tool,field", [("Edit", "file_path"), ("Write", "file_path"),
                                        ("MultiEdit", "file_path"), ("NotebookEdit", "notebook_path")])
def test_edit_tools_distinguish_protected_paths(world, tool, field):
    dev, directory, file, db, config = world
    for target in (file, db, config, directory / "new.py"):
        assert "보호" in protected_paths.decide(call(tool, {field: str(target)}, dev))
    assert protected_paths.decide(call(tool, {field: "local.py"}, dev)) is None
    assert protected_paths.decide(call("Read", {"file_path": str(file)}, dev)) is None


@pytest.mark.parametrize("suffix", ["-wal", "-shm", "-journal"])
def test_sqlite_companions_are_protected_before_creation(world, suffix):
    dev, _, _, db, _ = world
    assert "보호 파일" in protected_paths.decide(call("Write", {"file_path": str(db) + suffix}, dev))


def test_preserves_lexical_and_physical_dotdot(world):
    dev, directory, file, _, _ = world
    alias = dev / "alias"
    alias.symlink_to(directory, target_is_directory=True)
    assert "보호 폴더" in bash(world, "touch alias/new.txt")
    assert "보호 파일" in bash(world, "touch alias/../sealed.txt")
    assert "보호 파일" in bash(world, "cd -P alias/.. && touch sealed.txt")
    assert bash(world, "cd -L alias/.. && touch sealed.txt") is None
    lexical = directory / "relative"
    lexical.symlink_to(dev, target_is_directory=True)
    assert "보호 폴더" in bash(world, "touch {protected}/relative/local.txt")
    assert "보호 파일" in bash(world, "touch {dev}/../'owner files'/sealed.txt")


@pytest.mark.parametrize("command", [
    "echo x > {file}", "echo x >>{db}-wal", "ls &> {config}", "ls 2>{protected}/error",
    "cat <> {file}", "echo x | tee -a {file}", "cp -t {protected} source",
    "cp sealed.txt {parent}", "cp --target-directory={parent} sealed.txt",
    "mv {protected}/readme.txt elsewhere", "mv {parent} nowhere", "rm -rf {parent}",
    "find {protected} -delete", "sed -i 's/a/b/' {file}", "sort -o {file} foo",
    "cd {protected} && echo x > new.txt", "cd {protected} && touch rel.txt",
    "cd {protected} && (cd {dev}) && touch rel.txt",
    "cd {protected} && cd {dev} | cat; touch rel.txt",
    "(cd {dev}) && {{ cd {protected}; }} && touch rel.txt",
    "sqlite3 {db} 'select 1'", "python3 -c \"open('{file}', 'w')\"",
    "python3 - <<'EOF'\nopen({file}, 'w')\nEOF", "echo open {file} | python3",
    "cd {protected}; echo $(touch relative)", "cd {protected}; cat < $(touch relative)",
    "echo $(touch {file})", "X={protected}; echo x > \"$GUARD_TEST_UNSET/file\"",
    "env -u X nohup touch {file}", "git diff --output={file}", "git archive HEAD -o {file}",
    "git -C {protected} commit -m x", "git -C {dev} -C {protected} worktree add copy",
    "git --git-dir={protected}/.git commit -m x", "git --work-tree={protected} restore .",
    "git --git-dir={protected}/.git restore --staged .",
    "git worktree add -b example {protected}/worktree", "git worktree move {parent} elsewhere",
    "git worktree remove --force {parent}", "git -C {protected} -c core.pager=custom log",
])
def test_shell_blocks_reference_write_patterns(world, command):
    assert bash(world, command) is not None


@pytest.mark.parametrize("command", [
    "cat {file}", "head -5 {db}", "sed -n '1p' {file}", "sed -e '1p' {file}",
    "cat < {file} > local.txt", "diff {file} local.txt", "find {protected} -name '*.txt'",
    "cp {file} local.txt", "cp -R {protected} localdir", "echo {file}", "touch local.txt",
    "touch {protected}-unrelated/file", "touch {file}.backup", "touch {parent}/unrelated",
    "cd {protected} && touch {dev}/local.txt", "(cd {protected} && ls) && touch local.txt",
    "cd {protected} | cat; touch local.txt", "cd {protected}; echo $(cat readme.txt)",
    "git -C {protected} status --porcelain",
    "git -C {protected} worktree list", "git worktree add -b local elsewhere",
    "git commit -m 'document the path' ", "python3 -m pytest -q",
])
def test_shell_allows_reads_and_unrelated_writes(world, command):
    assert bash(world, command) is None


@pytest.mark.parametrize("command", [
    "git restore .", "git restore nested", "git -C nested restore .",
    "git restore --staged --worktree .", "git restore --staged -W .",
    "git reset --hard", "git -C nested reset --hard",
])
def test_git_working_tree_writes_cover_individually_protected_files(world, command):
    dev, _, _, _, config = world
    nested = dev / "nested"
    nested.mkdir()
    sealed = nested / "sealed.txt"
    sealed.write_text("old", encoding="utf-8")
    config.write_text(json.dumps({"files": [str(sealed)]}), encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(dev)], check=True, capture_output=True)

    assert bash(world, command) is not None
    assert bash(world, "git -C nested status") is None
    assert bash(world, "git restore -- local.txt") is None
    assert bash(world, "git reset --soft HEAD") is None


def test_git_index_only_restore_checks_index_instead_of_working_tree_paths(world):
    dev, _, _, _, config = world
    sealed = dev / "sealed.txt"
    sealed.touch()
    subprocess.run(["git", "init", "-q", str(dev)], check=True, capture_output=True)
    config.write_text(json.dumps({"files": [str(sealed)]}), encoding="utf-8")

    assert bash(world, "git restore --staged .") is None
    assert bash(world, "git restore --staged -- sealed.txt") is None

    index = dev / ".git" / "index"
    config.write_text(json.dumps({"files": [str(index)]}), encoding="utf-8")
    assert "보호 파일" in bash(world, "git restore --staged .")
    assert "보호 파일" in bash(world, "git restore --staged --worktree .")


@pytest.mark.parametrize("option", ["-R", "-rp", "--recursive", "-a"])
def test_recursive_copy_checks_mapped_destination(world, option):
    dev, _, _, _, config = world
    source = dev / "source" / "nested"
    target = dev / "target" / "nested"
    for folder in (source, target):
        folder.mkdir(parents=True)
        (folder / "protected.txt").touch()
    config.write_text(json.dumps({"files": [str(target / "protected.txt")]}), encoding="utf-8")

    assert bash(world, f"cp {option} source/nested target") is not None
    assert bash(world, f"cp {option} source/nested target/nested") is None
    assert bash(world, f"cp {option} target/nested unrelated") is None
    (source / "protected.txt").rename(source / "local.txt")
    assert bash(world, f"cp {option} source/nested target") is None


@pytest.mark.parametrize("command", [
    "sed -n 'w sealed.txt' source.txt",
    "sed -ne 'w sealed.txt' source.txt",
    "sed -n -e '1w sealed.txt' source.txt",
    "sed -n '/x/w sealed.txt' source.txt",
    "sort -osealed.txt source.txt",
    "sort -rosealed.txt source.txt",
    "sort -ro sealed.txt source.txt",
    "sort -o sealed.txt source.txt",
    "plutil -replace Mode -string after sealed.txt",
    "plutil -replace Mode -string after -o sealed.txt source.txt",
    "plutil -extract Mode raw -o sealed.txt source.txt",
    "plutil -extract Mode xml1 sealed.txt",
    "plutil -extract Mode binary1 sealed.txt",
    "plutil -extract Mode json sealed.txt",
])
def test_explicit_writer_targets_are_checked(world, command):
    assert bash(world, command, cwd=world[2].parent) is not None


@pytest.mark.parametrize("command", [
    "sed -n '1p' sealed.txt",
    "sed -n 'w local.txt' sealed.txt",
    "sed -n '/x/p' sealed.txt",
    "sed -n '/x/w local.txt' sealed.txt",
    "sort sealed.txt",
    "sort -olocal.txt sealed.txt",
    "sort -rolocal.txt sealed.txt",
    "sort -r sealed.txt",
    "sort -o local.txt sealed.txt",
    "plutil -lint sealed.txt",
    "plutil -convert xml1 -o local.txt sealed.txt",
    "plutil -replace Mode -string sealed.txt local.txt",
    "plutil -replace Mode -string after -o local.txt sealed.txt",
    "plutil -extract Mode raw -o - sealed.txt",
    "plutil -extract Mode raw sealed.txt",
    "plutil -extract Mode xml1 -o local.txt sealed.txt",
])
def test_only_actual_output_paths_are_checked(world, command):
    assert bash(world, command, cwd=world[2].parent) is None


def test_git_worktree_shares_protected_metadata(world):
    dev, directory, *_ = world

    def git(*args):
        subprocess.run(["git", "-C", str(directory), *args], check=True, capture_output=True, timeout=10)

    git("init", "-q")
    git("add", "readme.txt")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c",
        "commit.gpgsign=false", "commit", "-qm", "initial")
    checkout = dev / "checkout"
    git("worktree", "add", "-q", str(checkout))
    assert "worktree" in bash(world, "git commit -am x", cwd=checkout)
    assert "worktree" in bash(world, "git restore --staged .", cwd=checkout)
    assert bash(world, "git log -1", cwd=checkout) is None


@pytest.mark.parametrize("content", ["not json", "[]", '{"dirs":[]}', '{"files":"string"}',
                                     '{"files":["relative"]}', '{"files":[],"files":[]}',
                                     '{"files":[null]}', '{"files":["/bad\\u0000path"]}'])
def test_explicit_bad_config_fails_closed(world, content):
    world[-1].write_text(content, encoding="utf-8")
    assert "보호 경로 설정" in bash(world, "echo x > local.txt")
    assert "보호 경로 설정" in bash(world, "cat {file}")


def test_explicit_missing_directory_or_blank_config_fails_closed(world, monkeypatch):
    for path in (world[-1].with_name("missing.json"), world[1], ""):
        monkeypatch.setenv(protected_paths.CONFIG_VARIABLE, str(path))
        assert "보호 경로 설정" in bash(world, "ls")


def test_config_schema_checks_path_kind(world):
    dev, directory, file, _, config = world
    config.write_text(json.dumps({"directories": [str(file)]}), encoding="utf-8")
    assert "경로 종류" in bash(world, "ls")
    config.write_text(json.dumps({"files": [str(directory)]}), encoding="utf-8")
    assert "경로 종류" in bash(world, "ls")


def test_absent_and_empty_config_preserve_dev_actions(world, monkeypatch):
    assert bash(world, "echo x > {file}")
    monkeypatch.delenv(protected_paths.CONFIG_VARIABLE)
    assert bash(world, "echo x > {file}; git -C {protected} worktree add local") is None
    monkeypatch.setenv(protected_paths.CONFIG_VARIABLE, str(world[-1]))
    world[-1].write_text("{}", encoding="utf-8")
    assert bash(world, "echo x > {file}") is None


def test_settings_command_and_real_cli_exit(world, monkeypatch):
    settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))
    entry, = [entry for entry in settings["hooks"]["PreToolUse"]
              if any("protected_paths.py" in hook["command"] for hook in entry["hooks"])]
    assert set(entry["matcher"].split("|")) == {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"}
    hook = next(hook for hook in entry["hooks"] if "protected_paths.py" in hook["command"])
    assert hook["type"] == "command"
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(ROOT))

    def invoke(payload):
        return subprocess.run(hook["command"], shell=True, cwd=world[0], env=os.environ,
                              input=payload, text=True, capture_output=True, timeout=10)

    payload = json.dumps(call("Write", {"file_path": str(world[2])}, world[0]))
    refused = invoke(payload)
    assert refused.returncode == 2
    assert "protected-paths:" in refused.stderr and "보호 파일" in refused.stderr
    assert refused.stdout == ""
    assert invoke("not json").returncode == 2
    monkeypatch.delenv(protected_paths.CONFIG_VARIABLE)
    allowed = invoke(payload)
    assert (allowed.returncode, allowed.stdout, allowed.stderr) == (0, "", "")
