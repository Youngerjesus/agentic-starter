"""gpt-api bundle key scrub: every file is scrubbed on its own and a file that cannot be scrubbed fails the run closed.

Fake key and fake transport; nothing reaches the network.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any, Iterator

import pytest

SKILL_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SKILL_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SKILL_SCRIPTS))

import gpt_api_backend  # noqa: E402
from gpt_api_backend import GptApiReviewer  # noqa: E402
import runner  # noqa: E402

KEY = "sk-test-fake-key-0123456789abcdef"
AGENDA = "Review the handler for correctness."
RUN_ID = "run_fixed"

pytestmark = pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                                reason="file permissions do not restrict root")


def completion(text: str) -> bytes:
    return json.dumps({
        "id": "resp_1", "object": "response", "model": "gpt-6.2-sol", "status": "completed", "error": None,
        "incomplete_details": None,
        "output": [{"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
                    "content": [{"type": "output_text", "text": text, "annotations": []}]}],
        "usage": {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 200},
    }).encode()


class FakeTransport:
    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)

    def __call__(self, url: str, body: bytes, headers: dict[str, str], timeout_s: float):
        return self.responses.pop(0)


@pytest.fixture()
def bundle(tmp_path: Path, monkeypatch) -> Iterator[Path]:
    """The run's bundle directory, created before the run so a test can plant files in it."""
    monkeypatch.setattr(gpt_api_backend.CodexSupervisor, "generate_run_id", lambda self: RUN_ID)
    # Only the bundle scrub can catch the key: the in-memory scrub of review text and errors is disabled.
    monkeypatch.setattr(GptApiReviewer, "scrub", lambda self, text: text)
    path = tmp_path / "out" / RUN_ID
    path.mkdir(parents=True)
    yield path
    for root, dirs, files in os.walk(tmp_path):  # restore permissions so tmp_path can be cleaned up
        for name in dirs + files:
            with_path = Path(root) / name
            if not with_path.is_symlink():
                os.chmod(with_path, 0o700)


def run(tmp_path: Path, *responses: Any):
    reviewer = GptApiReviewer(output_base_dir=tmp_path / "out", transport=FakeTransport(*responses),
                              sleep=lambda s: None, environ={"OPENAI_API_KEY": KEY})
    return reviewer.run_review(AGENDA, cwd=tmp_path)


def files_with_key(root: Path) -> list[str]:
    hits = []
    for dirpath, _, names in os.walk(root):
        for name in names:
            path = Path(dirpath) / name
            if KEY.encode() in path.read_bytes():
                hits.append(str(path.relative_to(root)))
    return hits


def emit(meta: Any, findings: Any, bundle_dir: Path, capsys) -> dict[str, Any]:
    assert runner.emit_result(SimpleNamespace(json=True, engine="gpt-api"), meta, findings, bundle_dir) == 1
    captured = capsys.readouterr()
    assert KEY not in captured.out and KEY not in captured.err
    return {"payload": json.loads(captured.out), "err": captured.err}


def test_scrub_continues_past_unscrubbable_files_walks_nested_ones_and_fails_closed(
        tmp_path: Path, bundle: Path, capsys) -> None:
    locked = bundle / "aaa_locked.log"  # unreadable: its content cannot be checked
    locked.write_text(f"Authorization: Bearer {KEY}\n", encoding="utf-8")
    locked.chmod(0o000)
    read_only = bundle / "aab_read_only.log"  # readable but cannot be rewritten
    read_only.write_text(f"key={KEY}\n", encoding="utf-8")
    read_only.chmod(0o444)
    nested = bundle / "nested" / "deep"
    nested.mkdir(parents=True)
    raw = b"\xff\xfe not utf-8 \x80 "
    (nested / "trace.bin").write_bytes(raw + f"Bearer {KEY}".encode() + b"\x80")

    meta, findings, bundle_dir = run(tmp_path, (200, completion(f"Review: handler returns 1. Echoed {KEY}.")))

    assert files_with_key(bundle_dir) == []
    assert not locked.exists() and not read_only.exists()
    # Bytes that are not UTF-8 are kept; only the key is replaced.
    assert (nested / "trace.bin").read_bytes() == raw + b"Bearer [REDACTED_SECRET]\x80"
    assert (meta.supervisor_status, meta.supervisor_failure_reason, meta.exit_code, findings) == (
        "FAILED", "GPT_API_SCRUB_FAILED", 1, None)
    assert meta.scrub_removed_files == ["aaa_locked.log", "aab_read_only.log"]
    assert meta.scrub_unremovable_files == []
    saved = json.loads((bundle_dir / "metadata.json").read_text(encoding="utf-8"))
    assert saved == meta.to_dict()
    assert "aaa_locked.log" in (bundle_dir / "stderr.log").read_text(encoding="utf-8")

    backend_err = capsys.readouterr().err
    assert "GPT_API_SCRUB_FAILED" in backend_err and "aab_read_only.log" in backend_err and KEY not in backend_err
    result = emit(meta, findings, bundle_dir, capsys)
    assert result["payload"]["status"] == "FAILED"
    assert result["payload"]["metadata"]["scrub_removed_files"] == ["aaa_locked.log", "aab_read_only.log"]


def test_a_scrub_failure_keeps_the_earlier_failure_reason(tmp_path: Path, bundle: Path, capsys) -> None:
    locked = bundle / "locked.log"
    locked.write_text(KEY, encoding="utf-8")
    locked.chmod(0o000)
    error = json.dumps({"error": {"message": f"Incorrect API key provided: {KEY}"}}).encode()

    meta, findings, bundle_dir = run(tmp_path, (401, error))

    assert files_with_key(bundle_dir) == [] and not locked.exists()
    assert (meta.supervisor_status, meta.supervisor_failure_reason, meta.exit_code) == ("FAILED", "GPT_API_AUTH", 1)
    assert meta.scrub_removed_files == ["locked.log"]
    assert json.loads((bundle_dir / "metadata.json").read_text(encoding="utf-8")) == meta.to_dict()
    assert "locked.log" in capsys.readouterr().err
    assert emit(meta, findings, bundle_dir, capsys)["payload"]["metadata"]["scrub_removed_files"] == ["locked.log"]


def test_a_clean_scrub_never_downgrades_a_failed_run(tmp_path: Path, bundle: Path, capsys) -> None:
    error = json.dumps({"error": {"message": f"Incorrect API key provided: {KEY}"}}).encode()

    meta, findings, bundle_dir = run(tmp_path, (401, error))

    assert files_with_key(bundle_dir) == []
    assert "Incorrect API key" in (bundle_dir / "stderr.log").read_text(encoding="utf-8")
    assert (meta.supervisor_status, meta.supervisor_failure_reason, meta.exit_code) == ("FAILED", "GPT_API_AUTH", 1)
    assert (meta.scrub_removed_files, meta.scrub_unremovable_files) == ([], [])
    assert json.loads((bundle_dir / "metadata.json").read_text(encoding="utf-8"))["supervisor_status"] == "FAILED"
    assert emit(meta, findings, bundle_dir, capsys)["payload"]["status"] == "FAILED"


def test_a_file_that_can_be_neither_scrubbed_nor_removed_takes_the_bundle_with_it(
        tmp_path: Path, bundle: Path, capsys) -> None:
    sealed = bundle / "sealed"
    sealed.mkdir()
    (sealed / "secret.log").write_text(KEY, encoding="utf-8")
    (sealed / "secret.log").chmod(0o000)  # cannot be read or truncated
    sealed.chmod(0o555)  # cannot be deleted

    meta, findings, bundle_dir = run(tmp_path, (200, completion(f"Review: echoed {KEY}.")))

    assert (meta.supervisor_status, meta.supervisor_failure_reason, meta.exit_code, findings) == (
        "FAILED", "GPT_API_SCRUB_FAILED", 1, None)
    assert meta.scrub_unremovable_files == ["sealed/secret.log"]
    # Everything else in the bundle is gone; only the sealed directory and a FAILED metadata.json remain.
    assert sorted(p.name for p in bundle_dir.iterdir()) == ["metadata.json", "sealed"]
    saved_text = (bundle_dir / "metadata.json").read_text(encoding="utf-8")
    assert KEY not in saved_text and json.loads(saved_text) == meta.to_dict()
    err = capsys.readouterr().err
    assert "sealed/secret.log" in err and KEY not in err


def test_a_symlinked_directory_is_unlinked_never_followed(tmp_path: Path, bundle: Path, capsys) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "leak.log").write_text(f"key={KEY}\n", encoding="utf-8")
    (bundle / "linked_dir").symlink_to(outside, target_is_directory=True)

    meta, findings, bundle_dir = run(tmp_path, (200, completion("Review: handler returns 1.")))

    assert not (bundle_dir / "linked_dir").is_symlink() and not (bundle_dir / "linked_dir").exists()
    assert (outside / "leak.log").read_text(encoding="utf-8") == f"key={KEY}\n"  # the target is untouched
    assert (meta.supervisor_status, meta.supervisor_failure_reason, meta.exit_code, findings) == (
        "FAILED", "GPT_API_SCRUB_FAILED", 1, None)
    assert meta.scrub_removed_files == ["linked_dir"] and meta.scrub_unremovable_files == []
    assert KEY not in capsys.readouterr().err
    assert emit(meta, findings, bundle_dir, capsys)["payload"]["status"] == "FAILED"
