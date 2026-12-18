#!/usr/bin/env python3
"""Verify that generated artifacts remain observable without textual diff expansion."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


class PolicyError(RuntimeError):
    pass


def git(*args: str, repo: Path = REPO_ROOT) -> bytes:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise PolicyError(f"git {' '.join(args)} failed: {detail}")
    return completed.stdout


def nul_paths(output: bytes) -> list[str]:
    return [
        item.decode("utf-8", errors="surrogateescape")
        for item in output.split(b"\0")
        if item
    ]


def check_diff_attributes(paths: list[str], *, repo: Path = REPO_ROOT) -> dict[str, str]:
    fields = nul_paths(git("check-attr", "-z", "diff", "--", *paths, repo=repo))
    if len(fields) != len(paths) * 3:
        raise PolicyError(
            f"git check-attr returned {len(fields)} fields for {len(paths)} paths"
        )

    resolved: dict[str, str] = {}
    for offset in range(0, len(fields), 3):
        path, attribute, value = fields[offset : offset + 3]
        if attribute != "diff":
            raise PolicyError(f"unexpected attribute record for {path}: {attribute}")
        resolved[path] = value
    return resolved


def verify_raw_identity(path: str, baseline: str, *, repo: Path) -> None:
    fields = git(
        "diff", "--raw", "-z", "--no-abbrev", baseline, "HEAD", "--", path, repo=repo
    ).split(b"\0")
    records = [field for field in fields if field]
    if len(records) != 2:
        raise PolicyError(f"unexpected raw diff record count for {path}: {len(records)}")

    metadata, raw_path = records
    decoded_path = raw_path.decode("utf-8", errors="surrogateescape")
    if decoded_path != path:
        raise PolicyError(f"raw diff path mismatch: expected {path}, got {decoded_path}")
    if not metadata.startswith(b":"):
        raise PolicyError(f"raw diff metadata is malformed for {path}")

    parts = metadata[1:].split()
    if len(parts) != 5:
        raise PolicyError(f"raw diff metadata field count is invalid for {path}")
    _old_mode, _new_mode, _old_oid, new_oid, _status = parts
    expected_oid = git("rev-parse", f"HEAD:{path}", repo=repo).strip()
    if new_oid != expected_oid:
        raise PolicyError(
            f"raw diff omitted the HEAD blob identity for {path}: "
            f"expected {expected_oid.decode()}, got {new_oid.decode()}"
        )


def verify_fixture(attributes: bytes) -> int:
    """Exercise changed blobs independently of this checkout's history or artifacts."""
    with tempfile.TemporaryDirectory(prefix="artifact-diff-policy-") as directory:
        repo = Path(directory)
        git("init", "-q", repo=repo)
        (repo / ".gitattributes").write_bytes(attributes)
        artifact_paths = ["artifacts/sample.md", "artifacts/sample.json", "artifacts/sample.jsonl"]
        code_path = "src/policy_probe.py"
        for path in [*artifact_paths, code_path]:
            target = repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("before-policy-probe\n", encoding="utf-8")
        git("add", ".", repo=repo)
        commit_args = ("-c", "user.name=Policy Fixture", "-c", "user.email=fixture@example.invalid",
                       "-c", "commit.gpgsign=false", "commit", "-qm")
        git(*commit_args, "baseline", repo=repo)
        baseline = git("rev-parse", "HEAD", repo=repo).decode().strip()
        for path in [*artifact_paths, code_path]:
            (repo / path).write_text("after-policy-probe\n", encoding="utf-8")
        git("add", ".", repo=repo)
        git(*commit_args, "changed blobs", repo=repo)

        resolved = check_diff_attributes([*artifact_paths, code_path], repo=repo)
        for path in artifact_paths:
            if resolved[path] != "unset":
                raise PolicyError(f"generated artifact {path} must resolve diff=unset; got {resolved[path]}")
        if resolved[code_path] != "unspecified":
            raise PolicyError(f"reviewable code path {code_path} must leave diff unspecified; got {resolved[code_path]}")
        visible = set(nul_paths(git("diff", "--name-only", "-z", baseline, "HEAD", repo=repo)))
        for path in [*artifact_paths, code_path]:
            if path not in visible:
                raise PolicyError(f"git diff --name-only omitted changed path {path}")
            verify_raw_identity(path, baseline, repo=repo)
            patch = git("diff", "--no-ext-diff", "--no-textconv", baseline, "HEAD", "--", path, repo=repo)
            if path in artifact_paths:
                if b"Binary files" not in patch or b"after-policy-probe" in patch:
                    raise PolicyError(f"generated artifact text was not suppressed for {path}")
            elif b"+after-policy-probe" not in patch:
                raise PolicyError(f"reviewable code text was suppressed for {path}")
        return len(artifact_paths)


def main() -> int:
    artifact_count = verify_fixture((REPO_ROOT / ".gitattributes").read_bytes())
    print(f"artifact diff policy verified: samples={artifact_count}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PolicyError as exc:
        print(f"artifact diff policy violation: {exc}", file=sys.stderr)
        raise SystemExit(1)
