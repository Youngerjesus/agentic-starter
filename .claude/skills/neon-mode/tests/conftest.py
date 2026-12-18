"""Shared harness: every test gets its own state folder, steps folder, fixture repository, login home and a fake
agy (fake_agy.py); the real state folder, the real HOME and the real agy are never touched. No real clock: the
clock is a `Clock` object (or NEON_MODE_NOW for a subprocess) and waits are lock- or FIFO-sequenced."""
from __future__ import annotations

import io
import json
import os
import sys
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from shlex import quote

import pytest
import yaml

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

from neon_mode import calls, cli  # noqa: E402
from neon_mode.runtime import KST, Runtime, load_config  # noqa: E402

START = datetime(2026, 11, 25, 10, 0, 0, tzinfo=KST)
# The real pre-dispatch rows (config `pre_dispatch_rows`, U2's steps files): skill -> (Root row, actor's confirming row)
PRE_DISPATCH = {"systematic-debugging": ("route-tier", "parent-confirm-route"),
                "performance-engineering": ("classify-tier", "search-root-confirm-tier")}
SKILL_TEXT = "# Demo skill\n\n" + "".join(f"Section {i}: think about part {i}.\n" for i in range(40))


class Clock:
    def __init__(self, at: datetime = START) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at

    def advance(self, **delta: float) -> None:
        self.at += timedelta(**delta)


class Env:
    def __init__(self, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp = tmp
        self.repo = tmp / "repo"
        (self.repo / "skills/demo").mkdir(parents=True)
        (self.repo / "skills/demo/SKILL.md").write_text(SKILL_TEXT)
        (self.repo / "skills/demo/ref-a.md").write_text("reference A body\n")
        (self.repo / "skills/demo/ref-b.md").write_text("reference B body\n")
        (self.repo / "skills/demo/actor.md").write_text("# actor agent\nhypotheses\n")
        self.steps = tmp / "steps"
        self.steps.mkdir()
        for skill in ("demo", "inner", *PRE_DISPATCH):
            self.write_steps(skill)
        self.log = tmp / "agy-calls.jsonl"
        self.plan_file = tmp / "agy-plan.json"
        self.plan([])
        agy = tmp / "agy"
        agy.write_text(
            "#!/bin/sh\n"
            f"export FAKE_AGY_LOG={quote(str(self.log))}\n"
            f"export FAKE_AGY_PLAN={quote(str(self.plan_file))}\n"
            f"export FAKE_AGY_LIFE={quote(str(tmp / 'life.fifo'))}\n"
            f"export FAKE_AGY_READY={quote(str(tmp / 'ready.fifo'))}\n"
            f"exec {quote(sys.executable)} {quote(str(TESTS / 'fake_agy.py'))} \"$@\"\n"
        )
        agy.chmod(0o755)
        self.login = tmp / "login"
        (self.login / "Library/Keychains").mkdir(parents=True)
        self.config_path = tmp / "neon-config.yaml"
        self.overrides = {"state_dir": str(tmp / "state"), "agy_executable": str(agy), "repo_root": str(self.repo),
                          "steps_dir": str(self.steps), "login_home": str(self.login),
                          "audit": {**load_config()["audit"], "claude_projects_dir": str(tmp / "projects")}}
        self.save_config()
        monkeypatch.setenv("NEON_MODE_CONFIG", str(self.config_path))
        monkeypatch.setenv("FAKE_AGY_LOG", str(self.log))
        monkeypatch.setenv("FAKE_AGY_PLAN", str(self.plan_file))
        life = tmp / "life.fifo"
        os.mkfifo(life)
        self.life = os.open(life, os.O_RDWR)  # held while the test runs; a fake agy ends when it closes
        monkeypatch.setenv("FAKE_AGY_LIFE", str(life))
        monkeypatch.delenv("NEON_MODE_NOW", raising=False)
        self.clock = Clock()
        self.rt = self.runtime()

    def end_fakes(self) -> None:
        if self.life is not None:
            os.close(self.life)
            self.life = None

    def write_steps(self, skill: str, sources=("skills/demo/SKILL.md",)) -> None:
        data = {"skill": skill, "sources": list(sources), "final_steps": ["synthesis"], "sections": [
            {"id": "s1", "class": "main_author", "output": "draft", "step": "draft", "references": ["skills/demo/ref-a.md"]},
            {"id": "s2", "class": "main_author", "output": "synthesis", "step": "synthesis",
             "references": ["skills/demo/ref-a.md", "skills/demo/ref-b.md"]},
            {"id": "s3", "class": "helper", "output": "review"},
            {"id": "s4", "class": "owner_dialogue", "output": "relay"}]}
        data["sections"] += [{"id": row, "class": "main_author", "output": row, "step": row, "references": []}
                             for row in PRE_DISPATCH.get(skill, ())]
        (self.steps / f"{skill}.yaml").write_text(yaml.safe_dump(data))

    def save_config(self, **more) -> None:
        self.overrides.update(more)
        self.config_path.write_text(yaml.safe_dump(self.overrides))

    def runtime(self, session: str = "S1", **kw) -> Runtime:
        rt = Runtime(load_config(str(self.config_path)), now=self.clock, session_id=session, **kw)
        if rt.spawn is None:
            rt.spawn = lambda run_id, call_id, fd: (calls.execute_call(rt, run_id, call_id), 0)[1]
        return rt

    def plan(self, entries) -> None:
        self.plan_file.write_text(json.dumps(entries))

    def agy_calls(self) -> list[dict]:
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []

    def neon(self, *argv: str, rt: Runtime | None = None) -> tuple[int, dict]:
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.main(list(argv), rt or self.rt)
        return code, json.loads(out.getvalue().strip().splitlines()[-1])

    def start(self, *extra: str, skill: str = "demo", rt: Runtime | None = None) -> dict:
        code, out = self.neon("start", "--skill", skill, *extra, rt=rt)
        assert code == 0, out
        return out

    def run(self, run_id: str) -> dict:
        return json.loads((Path(self.overrides["state_dir"]) / "runs" / run_id / "run.json").read_text())

    def file(self, name: str, text: str) -> str:
        path = self.tmp / name
        path.write_text(text)
        return str(path)

    def subprocess_env(self, now: datetime | None = None, session: str = "S1") -> dict:
        env = dict(os.environ, PYTHONPATH=str(SCRIPTS), CLAUDE_CODE_SESSION_ID=session)
        env["NEON_MODE_NOW"] = (now or self.clock()).isoformat()
        return env


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    made = Env(tmp_path, monkeypatch)
    yield made
    made.end_fakes()
