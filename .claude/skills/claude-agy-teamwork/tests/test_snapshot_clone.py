from __future__ import annotations

import errno
import os
import platform
from pathlib import Path

import pytest

from claude_agy_teamwork import engine as engine_module
from claude_agy_teamwork.engine import SimpleHarnessEngine
from claude_agy_teamwork.security import capture_candidate_identity, require_tree_read_only


@pytest.mark.skipif(platform.system() != "Darwin", reason="Darwin clonefile only")
def test_published_snapshot_uses_independent_clone_and_stays_sealed(tmp_path, monkeypatch):
    source = tmp_path / "live"
    source.mkdir()
    original = source / "value.txt"
    original.write_bytes(b"candidate" * 1024)
    expected = capture_candidate_identity(source, "candidate").digest
    clone_calls = []
    real_clonefile = engine_module._clonefile

    def track_clone(source_path: str, destination_path: str) -> None:
        clone_calls.append((source_path, destination_path))
        real_clonefile(source_path, destination_path)

    monkeypatch.setattr(engine_module, "_clonefile", track_clone)
    engine = SimpleHarnessEngine(tmp_path)
    snapshot, digest = engine._publish_snapshot(
        source, tmp_path / "snapshots", ("value.txt",), identity_root="candidate"
    )

    assert len(clone_calls) == 1
    assert digest == expected
    assert os.stat(original).st_ino != os.stat(snapshot / "value.txt").st_ino
    require_tree_read_only(snapshot)
    original.write_bytes(b"changed")
    assert (snapshot / "value.txt").read_bytes() == b"candidate" * 1024
    assert capture_candidate_identity(snapshot, "candidate").digest == expected


@pytest.mark.parametrize("unsupported", [errno.ENOTSUP, errno.EXDEV, errno.ENOSYS])
def test_clone_falls_back_only_for_unsupported_conditions(tmp_path, monkeypatch, unsupported):
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.write_bytes(b"candidate")
    monkeypatch.setattr(engine_module.platform, "system", lambda: "Darwin")

    def unavailable(_source: str, target: str) -> None:
        Path(target).write_bytes(b"partial clone")
        raise OSError(unsupported, "clone unavailable")

    monkeypatch.setattr(engine_module, "_clonefile", unavailable)
    assert engine_module._copy_snapshot_file(str(source), str(destination)) == str(destination)
    assert destination.read_bytes() == source.read_bytes()
    assert os.stat(source).st_ino != os.stat(destination).st_ino


def test_clone_unexpected_error_propagates_without_byte_copy(tmp_path, monkeypatch):
    source = tmp_path / "source"
    destination = tmp_path / "destination"
    source.write_bytes(b"candidate")
    monkeypatch.setattr(engine_module.platform, "system", lambda: "Darwin")

    def denied(_source: str, _destination: str) -> None:
        raise OSError(errno.EACCES, "denied")

    monkeypatch.setattr(engine_module, "_clonefile", denied)
    with pytest.raises(OSError) as exc:
        engine_module._copy_snapshot_file(str(source), str(destination))
    assert exc.value.errno == errno.EACCES
    assert not destination.exists()


@pytest.mark.parametrize('fault', ['copy', 'seal', 'readonly', 'publish'])
def test_snapshot_observation_warns_and_binds_actual_copy(tmp_path, monkeypatch, fault):
    source = tmp_path / 'live'
    source.mkdir()
    (source / 'value.txt').write_text('candidate')
    before = capture_candidate_identity(source, 'candidate').digest
    engine = SimpleHarnessEngine(tmp_path)
    if fault == 'copy':
        original = engine_module._copy_snapshot_file
        def changed(source_path, target):
            result = original(source_path, target)
            Path(source_path).write_text('ended writer changed source')
            return result
        monkeypatch.setattr(engine_module, '_copy_snapshot_file', changed)
    elif fault == 'seal':
        original = engine_module.seal_tree_read_only
        def changed(root):
            (root / 'value.txt').write_text('sealed candidate')
            original(root)
        monkeypatch.setattr(engine_module, 'seal_tree_read_only', changed)
    elif fault == 'readonly':
        def unavailable(root):
            raise engine_module.SecurityError('read-only guarantee unavailable')
        monkeypatch.setattr(engine_module, 'require_tree_read_only', unavailable)
    else:
        original = engine_module.os.replace
        def changed(old, new):
            original(old, new)
            engine._make_owner_writable(Path(new))
            (Path(new) / 'value.txt').write_text('published candidate')
        monkeypatch.setattr(engine_module.os, 'replace', changed)
    warnings = []
    snapshot, digest = engine._publish_snapshot(source, tmp_path / 'snapshots', ('value.txt',),
        identity_root='candidate', warnings=warnings)
    assert warnings
    assert digest == capture_candidate_identity(snapshot, 'candidate').digest
    if fault in {'seal', 'publish'}:
        assert digest != before
    if fault == 'copy':
        assert digest == before
        assert digest != capture_candidate_identity(source, 'candidate').digest
