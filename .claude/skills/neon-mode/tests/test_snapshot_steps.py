"""`--verify-snapshot` attribution (AC-004 (b)) and the steps-file loader (plan section 3 U1)."""
from __future__ import annotations

import os
import sqlite3
import subprocess
from pathlib import Path

import pytest
import yaml

from neon_mode import amrows, snapshot
from neon_mode.runtime import NeonError, load_config
from neon_mode.steps import load_steps, parse_steps



def git_repo(path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(path)], check=True)


def test_snapshot_attributes_changes_to_writers_neon_or_nobody(env):
    git_repo(env.repo)
    (env.repo / ".runtime").mkdir()
    work = env.tmp / "work"
    work.mkdir()
    config = {"snapshot": {"writers_version": "v-test", "roots": ["."], "skip_dirs": [".git"],
                           "writers": [{"name": "collector", "paths": [".runtime"]}], "am_rows_command": None}}
    before = snapshot.take(config, env.repo, work)
    (env.repo / ".runtime" / "ticks.db").write_text("x")      # inside the writer list
    (work / "plan.md").write_text("neon wrote this")           # agy's own working folder
    (env.repo / "stray.txt").write_text("?")                   # nobody's
    after = snapshot.take(config, env.repo, work)
    result = snapshot.attribute(config, env.repo, work, before, after, snapshot.am_rows(config, "conv-1"))
    assert result["by_writer"] == {"collector": 1}
    assert result["neon"] == [str(work / "plan.md")]
    assert str(env.repo / "stray.txt") in result["unattributed"]
    assert "git:status --porcelain --ignored" in result["unattributed"]
    assert result["verdict"] == "fail" and result["writers_version"] == "v-test"
    assert result["neon_am_rows"] == "미측정(am_rows_command 없음)"
    clean = snapshot.attribute(config, env.repo, work, after, snapshot.take(config, env.repo, work), 0)
    assert clean["verdict"] == "pass" and clean["changed"] == 0


def test_a_snapshot_without_a_successful_am_check_never_passes(env):
    """Codex review round 1 #5: the am check unconfigured is 미측정, a failed or silent am command is an error."""
    work = env.tmp / "work"
    work.mkdir()
    config = {"snapshot": {"am_rows_command": None}}
    unmeasured = snapshot.am_rows(config, "conv-1")
    assert unmeasured == "미측정(am_rows_command 없음)"
    failing = dict(config, snapshot={"am_rows_command": "exit 1"})
    silent = dict(config, snapshot={"am_rows_command": "true"})
    garbled = dict(config, snapshot={"am_rows_command": "echo many"})
    for broken in (failing, silent, garbled):
        assert snapshot.am_rows(broken, "conv-1").startswith("오류(")
    counted = dict(config, snapshot={"am_rows_command": "echo {conversation_id} >/dev/null; echo 2"})
    assert snapshot.am_rows(counted, "conv-1") == 2
    assert snapshot.am_rows(dict(config, snapshot={"am_rows_command": "echo 0"}), "conv-1") == 0
    base = {"snapshot": {"writers_version": "v-test", "writers": []}}
    same = {"a": "1"}
    verdicts = {name: snapshot.attribute(base, env.repo, work, same, same, value)["verdict"]
                for name, value in (("unmeasured", unmeasured), ("error", snapshot.am_rows(failing, "conv-1")),
                                    ("none", 0), ("rows", 2))}
    assert verdicts == {"unmeasured": "미측정", "error": "오류", "none": "pass", "rows": "fail"}


class SqliteStore:
    """The store's session-key columns in SQLite, behind the two calls `amrows` makes."""

    def __init__(self):
        self.db = sqlite3.connect(":memory:")
        for table, column in amrows.KEY_COLUMNS:
            self.db.execute(f"CREATE TABLE {table} ({column} text)")

    def add(self, table, key):
        self.db.execute(f"INSERT INTO {table} VALUES (?)", [key])

    def execute(self, sql, params):
        return self.db.execute(sql.replace("%s", "?"), params)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None


def test_am_rows_counts_the_rows_of_one_conversation(monkeypatch, capsys):
    store = SqliteStore()
    store.add("decision_records", "agy:conv-1")
    store.add("decision_records", "agy:conv-2")
    store.add("evidence", "conv-1")
    store.add("evidence", None)
    store.add("deliveries", "claude:conv-1")
    opened = {}
    monkeypatch.setattr(amrows, "open_store", lambda **kw: (opened.update(kw), store)[1])
    assert amrows.main(["conv-1"]) == 0 and capsys.readouterr().out == "3\n"
    assert amrows.main(["unknown"]) == 0 and capsys.readouterr().out == "0\n"
    assert opened == {"read_only": True}


def test_am_rows_of_an_unreachable_store_is_an_error_never_zero(monkeypatch, capsys):
    def unreachable(**kw):
        raise OSError("cannot connect")
    monkeypatch.setattr(amrows, "open_store", unreachable)
    assert amrows.main(["conv-1"]) == 1
    shown = capsys.readouterr()
    assert shown.out == "" and "cannot connect" in shown.err
    assert amrows.main([""]) == 2 and capsys.readouterr().out == ""


def test_the_configured_am_command_runs_from_any_folder_and_its_failure_is_an_error(env, monkeypatch):
    """The real config value, with a store that cannot be reached (an empty AGENT_MEMORY_HOME: no config.toml)."""
    config = load_config(os.devnull)
    assert config["snapshot"]["am_rows_command"] == "scripts/am-rows {conversation_id}"
    monkeypatch.delenv("AGENT_MEMORY_SKILL_DIR", raising=False)
    monkeypatch.chdir(env.tmp)
    monkeypatch.setenv("AGENT_MEMORY_HOME", str(env.tmp / "no-agent-memory"))
    value = snapshot.am_rows(config, "conv-1")
    assert value.startswith("오류(종료 1: agent memory not read"), value


def test_call_with_verify_snapshot_records_the_attribution(env):
    git_repo(env.repo)
    env.save_config(snapshot={"writers_version": "v-test", "roots": ["."], "skip_dirs": [".git"], "writers": [],
                              "am_rows_command": None})
    env.rt = env.runtime()
    env.plan(["ok", "ok"])
    run_id = env.start()["run_id"]
    env.neon("call", "--run", run_id, "--step", "draft", "--verify-snapshot")
    snap = env.run(run_id)["calls"][0]["attempts"][0]["snapshot"]
    assert snap["verdict"] == "미측정" and snap["neon"] == [] and snap["unattributed"] == []
    env.save_config(snapshot={**env.overrides["snapshot"], "am_rows_command": "echo 0"})
    env.rt = env.runtime()
    env.neon("call", "--run", run_id, "--step", "synthesis", "--verify-snapshot")
    snap = env.run(run_id)["calls"][1]["attempts"][0]["snapshot"]
    assert snap["verdict"] == "pass" and snap["neon_am_rows"] == 0


def steps_data(**change):
    data = {"skill": "demo", "sources": ["skills/demo/SKILL.md"], "final_steps": ["questions"], "sections": [
        {"id": "s1", "class": "main_author", "output": "questions", "step": "questions",
         "references": ["skills/demo/ref-a.md"]},
        {"id": "s2", "class": "hands_on", "output": "test run"}]}
    data.update(change)
    return data


def test_steps_file_loads(env):
    steps = parse_steps(steps_data(), "x", env.repo)
    assert steps.main_author("questions").references == ("skills/demo/ref-a.md",)
    with pytest.raises(NeonError, match="no main_author step 'test run'"):
        steps.main_author("test run")
    assert load_steps(env.rt.config, "demo", env.repo).skill == "demo"


@pytest.mark.parametrize("change, message", [
    ({"sections": [{"id": "a", "class": "thinker", "output": "x"}]}, "class must be one of"),
    ({"sections": [{"id": "a", "class": "main_author", "output": "x", "references": []}]}, "unique step name"),
    ({"sections": [{"id": "a", "class": "main_author", "output": "x", "step": "s"}]}, "must list its references"),
    ({"sections": [{"id": "a", "class": "helper", "output": "x", "step": "s"}]}, "only a main_author"),
    ({"sections": [{"id": "a", "class": "helper", "output": "x"}, {"id": "a", "class": "helper", "output": "y"}]},
     "unique name"),
    ({"sources": ["skills/demo/missing.md"]}, "is not a file under the repository"),
    ({"sources": ["../outside.md"]}, "is not a file under the repository"),
    ({"extra": 1}, "unknown keys"),
    ({"sections": []}, "non-empty list"),
    ({"final_steps": None}, "final_steps must be a list"),
    ({"final_steps": []}, "at least one step"),
    ({"final_steps": ["questions", "questions"]}, "each once"),
    ({"final_steps": ["unknown"]}, "'unknown', which is not a main_author step"),
    ({"final_steps": ["s2"]}, "'s2', which is not a main_author step"),
])
def test_steps_file_problems_are_named(env, change, message):
    with pytest.raises(NeonError, match=message):
        parse_steps(steps_data(**change), "x", env.repo)


def test_steps_file_must_name_its_own_skill(env):
    (env.steps / "other.yaml").write_text(yaml.safe_dump(steps_data()))
    with pytest.raises(NeonError, match="expected 'other'"):
        load_steps(env.rt.config, "other", env.repo)
