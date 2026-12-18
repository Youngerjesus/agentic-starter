"""`call --verify-snapshot` (AC-004 (b), S1-S6 only): a fingerprint of everything a Neon call could have written,
taken before and after the call, and the attribution of each difference: a writer of the configured list, Neon
(anything in agy's working folder or am rows under its conversation), or unattributed (counted as a failure)."""
from __future__ import annotations

import hashlib
import os
import subprocess
from pathlib import Path
from typing import Any

from . import SKILL_DIR
from .runtime import expand


def _walk(root: Path, skip: list[str], into: dict[str, str]) -> None:
    if not root.exists():
        return
    for folder, dirs, files in os.walk(root):
        rel_folder = Path(folder).relative_to(root)
        dirs[:] = [d for d in dirs if str(rel_folder / d) not in skip and d not in skip]
        for name in files:
            path = Path(folder, name)
            try:
                st = path.lstat()
            except OSError:
                continue
            into[str(path)] = f"{st.st_size}:{st.st_mtime_ns}:{st.st_mode}"


def _git_text(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True)
    return hashlib.sha256((done.stdout + done.stderr).encode()).hexdigest()


def take(config: dict[str, Any], repo: Path, workdir: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    cfg = config["snapshot"]
    for root in cfg["roots"]:
        base = expand(root)
        _walk(base if base.is_absolute() else repo / base, list(cfg.get("skip_dirs", [])), snap)
    _walk(workdir, [], snap)
    snap["git:status --porcelain --ignored"] = _git_text(repo, "status", "--porcelain", "--ignored")
    snap["git:refs"] = _git_text(repo, "for-each-ref")
    snap["git:stash"] = _git_text(repo, "stash", "list")
    return snap


def am_rows(config: dict[str, Any], conversation: str | None) -> int | str:
    """The number of agent-memory rows written under the conversation, read from `am_rows_command`'s output (one
    non-negative integer; run in the skill folder). Not measured ("미측정(...)") when no command is configured or the attempt has no
    conversation; an error ("오류(...)") when the command fails, prints nothing or prints anything but one integer:
    only a command that succeeded can say 0."""
    command = config["snapshot"].get("am_rows_command")
    if not command:
        return "미측정(am_rows_command 없음)"
    if not conversation:
        return "미측정(대화 id 없음)"
    done = subprocess.run(command.replace("{conversation_id}", conversation), shell=True, cwd=SKILL_DIR,
                          capture_output=True, text=True)
    text = done.stdout.strip()
    if done.returncode != 0:
        return f"오류(종료 {done.returncode}: {(done.stderr.strip() or text)[:200] or '출력 없음'})"
    if not text.isdigit():
        return f"오류(정수 하나가 아닌 출력: {text[:200]!r})" if text else "오류(출력 없음)"
    return int(text)


def attribute(config: dict[str, Any], repo: Path, workdir: Path, before: dict[str, str], after: dict[str, str],
              neon_am_rows: int | str) -> dict[str, Any]:
    """verdict: fail (a Neon write, am rows, or an unattributed change), else 미측정 / 오류 when the am check did not
    succeed, else pass."""
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    writers = []
    for writer in config["snapshot"]["writers"]:
        paths = [expand(p) for p in writer["paths"]]
        writers.append((writer["name"], [p if p.is_absolute() else repo / p for p in paths]))
    by_writer: dict[str, int] = {}
    neon, unattributed = [], []
    work = str(workdir)
    for key in changed:
        if key == work or key.startswith(work + os.sep):
            neon.append(key)
            continue
        owner = next((name for name, paths in writers
                      if any(key == str(p) or key.startswith(str(p) + os.sep) for p in paths)), None)
        if owner:
            by_writer[owner] = by_writer.get(owner, 0) + 1
        else:
            unattributed.append(key)
    measured = isinstance(neon_am_rows, int)
    if neon or unattributed or (measured and neon_am_rows > 0):
        verdict = "fail"
    elif not measured:
        verdict = "미측정" if neon_am_rows.startswith("미측정") else "오류"
    else:
        verdict = "pass"
    return {"writers_version": config["snapshot"]["writers_version"], "changed": len(changed),
            "by_writer": by_writer, "neon": neon, "neon_am_rows": neon_am_rows, "unattributed": unattributed,
            "verdict": verdict}
