import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest

import pytest
from pathlib import Path
from unittest.mock import patch

from tests.execution_unit_fixtures import attach_quiescent_execution_unit


class _FakeObserver:
    backend = "fake"
    version = "posix-process-observer-v1"

    def __init__(self, snapshots):
        self.snapshots = list(snapshots)
        self.index = 0

    def snapshot(self, *, deadline=None):
        value = self.snapshots[min(self.index, len(self.snapshots) - 1)]
        self.index += 1
        if isinstance(value, Exception):
            raise value
        return tuple(value)

    def identity_for_pid(self, pid, *, deadline=None):
        value = self.snapshots[min(self.index, len(self.snapshots) - 1)]
        if isinstance(value, Exception):
            raise value
        return next(
            (record.identity for record in value if record.identity.pid == pid), None
        )


class _FakeProcess:
    def __init__(self, pid):
        self.pid = pid

    def poll(self):
        return None


class _FakeClock:
    def __init__(self):
        self.now = 1.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _CostlyObserver(_FakeObserver):
    def __init__(self, snapshots, clock, cost=1.0):
        super().__init__(snapshots)
        self.clock = clock
        self.cost = cost

    def snapshot(self, *, deadline=None):
        self.clock.now += self.cost
        return super().snapshot()


class _MutableObserver:
    backend = "fake"
    version = "posix-process-observer-v1"

    def __init__(self, records=()):
        self.records = {record.identity.pid: record for record in records}

    def snapshot(self, *, deadline=None):
        return tuple(self.records.values())

    def identity_for_pid(self, pid, *, deadline=None):
        record = self.records.get(pid)
        return record.identity if record is not None else None

    def remove(self, pid):
        self.records.pop(pid, None)


class ExecutionUnitSupervisorIntegrationTests(unittest.TestCase):
    def test_codex_tooling_adapter_uses_unique_task_owned_roots(self):
        from codex_agy_teamwork.execution_unit import CodexToolingExecutionUnitAdapter

        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp) / "repo"
            repo.mkdir()
            first = CodexToolingExecutionUnitAdapter.allocate(repo)
            second = CodexToolingExecutionUnitAdapter.allocate(repo)
            try:
                self.assertNotEqual(first.unit_root, second.unit_root)
                self.assertNotEqual(first.quarantine_path, repo)
                self.assertNotEqual(first.evidence_root, repo)
                self.assertEqual(first.quarantine_path.parent, first.unit_root)
                self.assertEqual(first.evidence_root.parent, first.unit_root)
                self.assertTrue(first.quarantine_path.is_dir())
                self.assertTrue(first.evidence_root.is_dir())
            finally:
                first.dispose_if_quiescent(quiescent=True, direct_reaped=True)
                second.dispose_if_quiescent(quiescent=True, direct_reaped=True)
            self.assertFalse(first.unit_root.exists())
            self.assertFalse(second.unit_root.exists())

    @pytest.mark.lifecycle
    def test_detached_setsid_process_in_quarantine_is_closed(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitSupervisor,
            PosixProcessObserver,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "quarantine"
            quarantine.mkdir()
            evidence = root / "evidence"
            child_pid_file = quarantine / "child.pid"
            parent_script = root / "parent.py"
            parent_script.write_text(
                "import os,subprocess,sys,time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)\n"
                "open('child.pid','w').write(str(child.pid))\n"
                "time.sleep(60)\n",
                encoding="utf-8",
            )

            observer = PosixProcessObserver()
            supervisor = ExecutionUnitSupervisor(
                unit_id="detached-test",
                quarantine_path=quarantine,
                evidence_root=evidence,
                observer=observer,
                scan_interval_seconds=0.05,
            )
            supervisor.establish_baseline()
            parent = subprocess.Popen(
                [sys.executable, str(parent_script)],
                cwd=quarantine,
                start_new_session=True,
            )
            parent_identity = None
            child_identity = None
            try:
                parent_identity = supervisor.attach_direct_parent(parent)
                deadline = time.monotonic() + 5
                while not child_pid_file.exists() and time.monotonic() < deadline:
                    supervisor.refresh()
                    time.sleep(0.02)
                self.assertTrue(child_pid_file.exists())
                child_pid = int(child_pid_file.read_text(encoding="utf-8"))
                supervisor.refresh()
                child_identity = next(
                    identity for identity in supervisor.owned
                    if identity.pid == child_pid
                )
                receipt = supervisor.close(parent, forced=True, primary_error="test")
                parent.wait(timeout=2)

                self.assertTrue(receipt.quiescent, receipt)
                self.assertEqual(receipt.unresolved_identities, ())
                self.assertGreaterEqual(receipt.observed_owned_count, 2)
                self.assertTrue((evidence / "execution-unit-closure.json").is_file())
                durable = json.loads(
                    (evidence / "execution-unit-closure.json").read_text(encoding="utf-8")
                )
                self.assertTrue(durable["quiescent"])
                with self.assertRaises(ProcessLookupError):
                    os.kill(child_pid, 0)
            finally:
                for identity in (child_identity, parent_identity):
                    if identity is None:
                        continue
                    try:
                        observed = observer.identity_for_pid(
                            identity.pid, deadline=time.monotonic() + 1.0
                        )
                        if observed == identity:
                            os.kill(identity.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                try:
                    parent.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass

    @pytest.mark.lifecycle
    def test_provider_child_zombie_is_absent_for_quiescence(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitSupervisor,
            PosixProcessObserver,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "quarantine"
            quarantine.mkdir()
            trigger = root / "spawn"
            child_pid_file = root / "child.pid"
            heartbeat = quarantine / "heartbeat"
            child_script = root / "heartbeat.py"
            child_script.write_text(
                "import pathlib,sys,time\n"
                "heartbeat = pathlib.Path(sys.argv[1])\n"
                "while True:\n"
                "    with heartbeat.open('a', encoding='utf-8') as stream:\n"
                "        stream.write('beat\\n')\n"
                "    time.sleep(0.02)\n",
                encoding="utf-8",
            )
            provider_script = root / "provider.py"
            provider_script.write_text(
                "import pathlib,subprocess,sys,time\n"
                "trigger = pathlib.Path(sys.argv[1])\n"
                "while not trigger.exists():\n"
                "    time.sleep(0.01)\n"
                "child = subprocess.Popen(\n"
                "    [sys.executable, sys.argv[2], sys.argv[3]],\n"
                "    cwd=sys.argv[4], start_new_session=True,\n"
                ")\n"
                "pathlib.Path(sys.argv[5]).write_text(str(child.pid), encoding='utf-8')\n"
                "while True:\n"
                "    time.sleep(60)\n",
                encoding="utf-8",
            )

            observer = PosixProcessObserver()
            provider = subprocess.Popen(
                [
                    sys.executable,
                    str(provider_script),
                    str(trigger),
                    str(child_script),
                    str(heartbeat),
                    str(quarantine),
                    str(child_pid_file),
                ],
                cwd=root,
                start_new_session=True,
            )
            direct = None
            provider_identity = None
            direct_identity = None
            child_identity = None
            try:
                deadline = time.monotonic() + 3.0
                while provider_identity is None and time.monotonic() < deadline:
                    provider_identity = observer.identity_for_pid(
                        provider.pid, deadline=deadline
                    )
                self.assertIsNotNone(provider_identity)

                supervisor = ExecutionUnitSupervisor(
                    unit_id="provider-zombie",
                    quarantine_path=quarantine,
                    evidence_root=root / "evidence",
                    observer=observer,
                    scan_interval_seconds=0.05,
                )
                supervisor.establish_baseline()
                direct = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(60)"],
                    cwd=quarantine,
                    start_new_session=True,
                )
                direct_identity = supervisor.attach_direct_parent(direct)
                trigger.touch()

                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    supervisor.refresh(deadline=deadline)
                    if child_pid_file.exists() and heartbeat.exists():
                        child_pid = int(child_pid_file.read_text(encoding="utf-8"))
                        child_identity = next(
                            (
                                identity
                                for identity in supervisor.owned
                                if identity.pid == child_pid
                            ),
                            None,
                        )
                        if child_identity is not None:
                            break
                    time.sleep(0.02)
                self.assertIsNotNone(child_identity)
                self.assertTrue(heartbeat.exists())

                receipt = supervisor.close(direct, forced=True, primary_error="test")
                direct.wait(timeout=2)
                self.assertTrue(receipt.quiescent, receipt)
                state = subprocess.run(
                    ["ps", "-p", str(child_identity.pid), "-o", "state="],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=2,
                ).stdout.strip()
                self.assertTrue(state.startswith("Z"), state)
                heartbeat_after_close = heartbeat.read_bytes()
                time.sleep(0.2)
                self.assertEqual(heartbeat.read_bytes(), heartbeat_after_close)
            finally:
                for identity in (child_identity, direct_identity, provider_identity):
                    if identity is None:
                        continue
                    try:
                        observed = observer.identity_for_pid(
                            identity.pid, deadline=time.monotonic() + 1.0
                        )
                        if observed == identity:
                            os.kill(identity.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                for process in (direct, provider):
                    if process is None:
                        continue
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        pass


class ExecutionUnitDeterministicTests(unittest.TestCase):
    def _record(
        self, pid, start, ppid, pgid, cwd, *, uid=None, start_epoch_seconds=None
    ):
        from codex_agy_teamwork.execution_unit import ProcessIdentity, ProcessRecord

        return ProcessRecord(
            ProcessIdentity(pid, start), ppid, pgid, cwd, uid, start_epoch_seconds
        )

    def test_provider_orphan_reconciliation_is_append_only_and_idempotent(self):
        from codex_agy_teamwork.execution_unit import (
            ProcessIdentity,
            reconcile_abandoned_provider_execution_unit,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            unit = root / "provider-evidence" / "work-orphan" / "execution-unit"
            unit.mkdir(parents=True)
            registry = {
                "schema_version": "agy-execution-unit-registry-v1",
                "unit_id": "agy-123",
                "state": "ACTIVE",
                "quarantine_path": str(workspace),
                "direct_identity": {"pid": 123, "os_start_identity": "start-123"},
                "baseline_identities": [],
                "baseline_observed_at": 1.0,
                "owned_identities": [
                    {"pid": 123, "os_start_identity": "start-123", "depth": 0}
                ],
                "backend": "fake",
                "backend_version": "posix-process-observer-v1",
            }
            registry_path = unit / "execution-unit-registry.json"
            registry_path.write_text(json.dumps(registry), encoding="utf-8")
            original = registry_path.read_bytes()
            observer = _MutableObserver()

            digest = hashlib.sha256(original).hexdigest()
            first = reconcile_abandoned_provider_execution_unit(
                root / "provider-evidence",
                registry_path=registry_path,
                expected_registry_digest=digest,
                expected_unit_id="agy-123",
                expected_direct_identity=ProcessIdentity(123, "start-123"),
                expected_quarantine=workspace,
                observer=observer,
            )
            second = reconcile_abandoned_provider_execution_unit(
                root / "provider-evidence",
                registry_path=registry_path,
                expected_registry_digest=digest,
                expected_unit_id="agy-123",
                expected_direct_identity=ProcessIdentity(123, "start-123"),
                expected_quarantine=workspace,
                observer=observer,
            )

            self.assertEqual(first, second)
            self.assertEqual(registry_path.read_bytes(), original)
            receipt_path = unit / "execution-unit-abandonment.json"
            self.assertTrue(receipt_path.is_file())
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(receipt["status"], "ABANDONED_UNKNOWN")
            self.assertFalse(receipt["quiescent"])
            self.assertEqual(receipt["unit_id"], "agy-123")
            self.assertEqual(receipt["registry_path"], str(registry_path.resolve()))
            self.assertEqual(receipt["registry_digest"], hashlib.sha256(original).hexdigest())

    def test_provider_orphan_reconciliation_rejects_live_owned_identity(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitError,
            ProcessIdentity,
            reconcile_abandoned_provider_execution_unit,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            unit = root / "provider-evidence" / "work-live" / "execution-unit"
            unit.mkdir(parents=True)
            registry_path = unit / "execution-unit-registry.json"
            registry_path.write_text(json.dumps({
                "schema_version": "agy-execution-unit-registry-v1",
                "unit_id": "agy-live",
                "state": "ACTIVE",
                "quarantine_path": str(workspace),
                "direct_identity": {"pid": 456, "os_start_identity": "start-456"},
                "baseline_identities": [],
                "baseline_observed_at": 1.0,
                "owned_identities": [
                    {"pid": 456, "os_start_identity": "start-456", "depth": 0}
                ],
                "backend": "fake",
                "backend_version": "posix-process-observer-v1",
            }), encoding="utf-8")
            live = self._record(456, "start-456", 1, 456, str(workspace))
            digest = hashlib.sha256(registry_path.read_bytes()).hexdigest()

            with self.assertRaisesRegex(ExecutionUnitError, "still live"):
                reconcile_abandoned_provider_execution_unit(
                    root / "provider-evidence",
                    registry_path=registry_path,
                    expected_registry_digest=digest,
                    expected_unit_id="agy-live",
                    expected_direct_identity=ProcessIdentity(456, "start-456"),
                    expected_quarantine=workspace,
                    observer=_MutableObserver((live,)),
                )
            self.assertFalse((unit / "execution-unit-abandonment.json").exists())

    def test_provider_orphan_reconciliation_fails_closed_on_observer_error(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitError,
            ProcessIdentity,
            reconcile_abandoned_provider_execution_unit,
        )

        class BrokenObserver(_MutableObserver):
            def identity_for_pid(self, pid, *, deadline=None):
                raise ExecutionUnitError("ps observer failed")

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            unit = root / "provider-evidence" / "work-orphan" / "execution-unit"
            unit.mkdir(parents=True)
            registry_path = unit / "execution-unit-registry.json"
            registry_path.write_text(json.dumps({
                "schema_version": "agy-execution-unit-registry-v1",
                "unit_id": "agy-broken",
                "state": "ACTIVE",
                "quarantine_path": str(workspace),
                "direct_identity": {"pid": 789, "os_start_identity": "start-789"},
                "baseline_identities": [],
                "baseline_observed_at": 1.0,
                "owned_identities": [
                    {"pid": 789, "os_start_identity": "start-789", "depth": 0}
                ],
                "backend": "fake",
                "backend_version": "posix-process-observer-v1",
            }), encoding="utf-8")
            original = registry_path.read_bytes()

            with self.assertRaisesRegex(ExecutionUnitError, "ps observer failed"):
                reconcile_abandoned_provider_execution_unit(
                    root / "provider-evidence",
                    registry_path=registry_path,
                    expected_registry_digest=hashlib.sha256(original).hexdigest(),
                    expected_unit_id="agy-broken",
                    expected_direct_identity=ProcessIdentity(789, "start-789"),
                    expected_quarantine=workspace,
                    observer=BrokenObserver(),
                )
            self.assertEqual(registry_path.read_bytes(), original)
            self.assertFalse((unit / "execution-unit-abandonment.json").exists())

    def test_provider_orphan_reconciliation_binds_exact_active_registry(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitError,
            ProcessIdentity,
            reconcile_abandoned_provider_execution_unit,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            workspace = root / "workspace"
            workspace.mkdir()
            provider = root / "provider-evidence"
            registries = []
            for name, state, pid in (
                ("work-target", "ACTIVE", 100),
                ("work-unrelated", "ACTIVE", 200),
            ):
                unit = provider / name / "execution-unit"
                unit.mkdir(parents=True)
                registry_path = unit / "execution-unit-registry.json"
                registry_path.write_text(json.dumps({
                    "schema_version": "agy-execution-unit-registry-v1",
                    "unit_id": name,
                    "state": state,
                    "quarantine_path": str(workspace),
                    "direct_identity": {"pid": pid, "os_start_identity": f"start-{pid}"},
                    "baseline_identities": [],
                    "baseline_observed_at": 1.0,
                    "owned_identities": [
                        {"pid": pid, "os_start_identity": f"start-{pid}", "depth": 0}
                    ],
                    "backend": "fake",
                    "backend_version": "posix-process-observer-v1",
                }), encoding="utf-8")
                registries.append(registry_path)
            target, unrelated = registries
            original_unrelated = unrelated.read_bytes()

            reconcile_abandoned_provider_execution_unit(
                provider,
                registry_path=target,
                expected_registry_digest=hashlib.sha256(target.read_bytes()).hexdigest(),
                expected_unit_id="work-target",
                expected_direct_identity=ProcessIdentity(100, "start-100"),
                expected_quarantine=workspace,
                observer=_MutableObserver((
                    self._record(100, "reused-token", 1, 100, str(root)),
                )),
            )
            self.assertFalse(
                (unrelated.parent / "execution-unit-abandonment.json").exists()
            )
            self.assertEqual(unrelated.read_bytes(), original_unrelated)

            for changed in (
                {"expected_registry_digest": "0" * 64},
                {"expected_unit_id": "wrong-unit"},
                {"expected_direct_identity": ProcessIdentity(100, "wrong-start")},
            ):
                kwargs = {
                    "registry_path": target,
                    "expected_registry_digest": hashlib.sha256(target.read_bytes()).hexdigest(),
                    "expected_unit_id": "work-target",
                    "expected_direct_identity": ProcessIdentity(100, "start-100"),
                    "expected_quarantine": workspace,
                    "observer": _MutableObserver(),
                    **changed,
                }
                with self.assertRaises(ExecutionUnitError):
                    reconcile_abandoned_provider_execution_unit(provider, **kwargs)

            data = json.loads(target.read_text(encoding="utf-8"))
            data["state"] = "UNCERTAIN"
            target.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ExecutionUnitError, "ACTIVE"):
                reconcile_abandoned_provider_execution_unit(
                    provider,
                    registry_path=target,
                    expected_registry_digest=hashlib.sha256(target.read_bytes()).hexdigest(),
                    expected_unit_id="work-target",
                    expected_direct_identity=ProcessIdentity(100, "start-100"),
                    expected_quarantine=workspace,
                    observer=_MutableObserver(),
                )

    def test_posix_identity_lookup_distinguishes_absence_from_observer_failure(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitError,
            PosixProcessObserver,
        )

        observer = PosixProcessObserver()
        with patch("os.kill", side_effect=ProcessLookupError):
            self.assertIsNone(observer.identity_for_pid(123))
        for result in (
            (1, ""),
            (2, ""),
            (1, "unexpected output"),
            (0, "malformed"),
            (0, "123 not-a-start-time"),
            (0, "999 Sun Sep 20 19:43:56 2026"),
        ):
            with self.subTest(result=result), patch("os.kill", return_value=None), patch.object(
                observer, "_run", return_value=result
            ), self.assertRaises(ExecutionUnitError):
                observer.identity_for_pid(123)
        with patch("os.kill", return_value=None), patch.object(
            observer, "_run", side_effect=ExecutionUnitError("observer timeout")
        ), self.assertRaisesRegex(ExecutionUnitError, "observer timeout"):
            observer.identity_for_pid(123)

    @unittest.skipIf(sys.platform != "darwin", "macOS native CWD observation")
    def test_darwin_pid_cwds_reads_native_cwd_and_omits_reaped_pid(self):
        from codex_agy_teamwork.execution_unit import PosixProcessObserver

        with tempfile.TemporaryDirectory() as temp:
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"], cwd=temp
            )
            try:
                self.assertEqual(
                    PosixProcessObserver._darwin_pid_cwds({child.pid}),
                    {child.pid: os.path.realpath(temp)},
                )
                child.kill()
                child.wait(timeout=5)
                self.assertEqual(PosixProcessObserver._darwin_pid_cwds({child.pid}), {})
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5)
        self.assertEqual(PosixProcessObserver._darwin_pid_cwds(set()), {})
        self.assertEqual(PosixProcessObserver._timeout(None), 2.0)

    @unittest.skipIf(sys.platform != "darwin", "macOS native CWD observation")
    def test_darwin_pid_cwds_maps_deadline_and_kernel_failure_to_observer_error(self):
        from codex_agy_teamwork import darwin_verification_observer as native
        from codex_agy_teamwork.execution_unit import ExecutionUnitError, PosixProcessObserver

        with patch.object(native._libproc, "proc_pidinfo") as query:
            with self.assertRaisesRegex(ExecutionUnitError, "deadline exhausted"):
                PosixProcessObserver._darwin_pid_cwds(
                    {os.getpid()}, deadline=time.monotonic() - 1
                )
            query.assert_not_called()
        with patch.object(native._libproc, "proc_pidinfo", return_value=100):
            with self.assertRaisesRegex(ExecutionUnitError, "cwd observation failed"):
                PosixProcessObserver._darwin_pid_cwds({os.getpid()})

    @unittest.skipIf(sys.platform != "darwin", "macOS native CWD observation")
    def test_darwin_inspect_and_snapshot_observe_real_cwd_without_lsof(self):
        from codex_agy_teamwork import execution_observer
        from codex_agy_teamwork.execution_unit import PosixProcessObserver

        real_popen = execution_observer._OBSERVER_POPEN
        launched = []

        def recording_popen(argv, **kwargs):
            launched.append(list(argv))
            return real_popen(argv, **kwargs)

        observer = PosixProcessObserver()
        self.assertEqual(observer.backend, "darwin-libproc-ps")
        with tempfile.TemporaryDirectory() as temp:
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"], cwd=temp
            )
            try:
                with patch.object(execution_observer, "_OBSERVER_POPEN", side_effect=recording_popen):
                    # No wall-clock bound: it flakes under machine load. The
                    # no-lsof argv check below is the regression guard.
                    inspected = observer.inspect_pid(
                        child.pid, deadline=time.monotonic() + 30.0
                    )
                    records = observer.snapshot(deadline=time.monotonic() + 30.0)
                self.assertIsNotNone(inspected)
                self.assertEqual(inspected.identity.pid, child.pid)
                self.assertEqual(inspected.cwd, os.path.realpath(temp))
                matches = [r for r in records if r.identity.pid == child.pid]
                self.assertEqual(len(matches), 1)
                self.assertEqual(matches[0].identity, inspected.identity)
                self.assertEqual(matches[0].cwd, os.path.realpath(temp))
                self.assertTrue(launched)
                self.assertFalse(
                    [argv for argv in launched if argv[0].endswith("lsof")], launched
                )
            finally:
                child.kill()
                child.wait(timeout=5)

    @unittest.skipIf(sys.platform != "darwin", "macOS native CWD observation")
    def test_darwin_real_direct_parent_attaches_within_observation_budget(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitSupervisor,
            PosixProcessObserver,
        )

        with tempfile.TemporaryDirectory() as temp:
            quarantine = Path(temp) / "q"
            quarantine.mkdir()
            supervisor = ExecutionUnitSupervisor(
                unit_id="real-darwin-attach",
                quarantine_path=quarantine,
                evidence_root=Path(temp) / "evidence",
                observer=PosixProcessObserver(),
            )
            supervisor.establish_baseline()
            child = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                cwd=quarantine,
                start_new_session=True,
            )
            try:
                identity = supervisor.attach_direct_parent(child)
                self.assertEqual(identity.pid, child.pid)
                self.assertEqual(supervisor.direct_identity, identity)
                self.assertIn(identity, supervisor.owned)
            finally:
                child.kill()
                child.wait(timeout=5)

    def test_closure_receipt_rejects_scalar_binding_and_count_types(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitClosureReceipt

        valid = {
            "schema_version": "agy-execution-unit-closure-v1",
            "unit_id": "unit",
            "quarantine_path": "/tmp/unit",
            "direct_identity": {"pid": 10, "os_start_identity": "start"},
            "observed_owned_identities": [
                {"pid": 10, "os_start_identity": "start"}
            ],
            "observed_owned_count": 1,
            "signal_stages": [],
            "observer_errors": [],
            "unresolved_identities": [],
            "consecutive_empty_evidence": [
                {"ordinal": 1, "observed_at": 1.0, "live_owned_count": 0},
                {"ordinal": 2, "observed_at": 1.25, "live_owned_count": 0},
            ],
            "quiescent": True,
            "backend": "fake",
            "backend_version": "posix-process-observer-v1",
            "registry_path": "/tmp/evidence/execution-unit-registry.json",
        }
        for field, invalid in (
            ("unit_id", 1),
            ("quarantine_path", []),
            ("backend", None),
            ("backend_version", False),
            ("registry_path", {}),
            ("observed_owned_count", True),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                ExecutionUnitClosureReceipt.from_dict({**valid, field: invalid})

    def test_provider_baseline_child_cwd_controls_ownership_before_ancestry(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitSupervisor,
            PosixProcessObserver,
            ProcessIdentity,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            outside = root / "outside"
            outside.mkdir()
            started = time.time()
            daemon = self._record(10, "daemon", 1, 10, None)
            direct = self._record(20, "direct", 1, 20, str(quarantine))
            child = self._record(30, "child", 10, 10, None)
            stable = [
                (10, 1, 10, os.geteuid(), "daemon", started - 5),
                (20, 1, 20, os.geteuid(), "direct", started),
                (30, 10, 10, os.geteuid(), "child", started),
            ]
            confirmation = {
                pid: (ppid, pgid, uid, token, began)
                for pid, ppid, pgid, uid, token, began in stable
            }

            for child_cwd, should_own in ((quarantine, True), (outside, False)):
                with self.subTest(child_cwd=child_cwd):
                    observer = PosixProcessObserver()
                    queried = []

                    def cwd_batch(pids, deadline=None):
                        queried.append(set(pids))
                        return {30: str(child_cwd)} if 30 in pids else {}

                    with patch.object(
                        observer, "_stable_records", return_value=stable
                    ), patch.object(
                        observer, "_darwin_pid_cwds", side_effect=cwd_batch
                    ), patch.object(
                        observer, "_darwin_pid_states", return_value={20: "S"}
                    ), patch.object(
                        observer, "_ps_records", return_value=confirmation
                    ), patch(
                        "codex_agy_teamwork.execution_unit.platform.system",
                        return_value="Darwin",
                    ):
                        records = observer.snapshot_excluding(
                            {daemon.identity},
                            known_owned={direct.identity},
                            harness_pid=999,
                            deadline=time.monotonic() + 2.0,
                        )

                    self.assertIn({30}, queried)
                    live_observer = _MutableObserver(records)
                    supervisor = ExecutionUnitSupervisor(
                        unit_id=f"provider-{should_own}",
                        quarantine_path=quarantine,
                        evidence_root=root / f"evidence-{should_own}",
                        observer=live_observer,
                    )
                    supervisor.baseline = {daemon.identity}
                    supervisor._baseline_established = True
                    supervisor.owned = {direct.identity: 0}
                    supervisor.direct_identity = direct.identity
                    supervisor.refresh(records)
                    self.assertEqual(child.identity in supervisor.owned, should_own)
                    signaled = []

                    def remove(pid, sig):
                        signaled.append((pid, sig))
                        live_observer.remove(pid)

                    with patch(
                        "codex_agy_teamwork.execution_unit.os.kill",
                        side_effect=remove,
                    ):
                        receipt = supervisor.close(_FakeProcess(20), forced=True)
                    self.assertTrue(receipt.quiescent)
                    self.assertEqual(30 in {pid for pid, _sig in signaled}, should_own)
                    if not should_own:
                        self.assertEqual(
                            live_observer.identity_for_pid(30),
                            ProcessIdentity(30, "child"),
                        )

    def test_darwin_identity_stability_ignores_parent_and_group_changes(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitSupervisor,
            PosixProcessObserver,
            ProcessIdentity,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            started = time.time()
            first = {
                30: (10, 10, os.geteuid(), "same-start", started),
            }
            reparented = {
                30: (1, 30, os.geteuid(), "same-start", started),
            }
            regrouped = {
                30: (1, 31, os.geteuid(), "same-start", started),
            }
            reused = {
                30: (1, 31, os.geteuid(), "reused-start", started + 1),
            }

            for snapshot_kind in ("snapshot", "snapshot_excluding"):
                for confirmation, should_remain_live in (
                    (regrouped, True),
                    (reused, False),
                ):
                    with self.subTest(
                        snapshot_kind=snapshot_kind,
                        should_remain_live=should_remain_live,
                    ):
                        observer = PosixProcessObserver()
                        with patch.object(
                            observer,
                            "_ps_records",
                            side_effect=[first, reparented, confirmation],
                        ), patch.object(
                            observer,
                            "_darwin_pid_cwds",
                            side_effect=lambda pids, deadline=None: {
                                pid: str(quarantine) for pid in pids if pid == 30
                            },
                        ), patch.object(
                            observer,
                            "_darwin_pid_states",
                            return_value={30: "S"},
                        ), patch(
                            "codex_agy_teamwork.execution_unit.platform.system",
                            return_value="Darwin",
                        ):
                            if snapshot_kind == "snapshot":
                                records = observer.snapshot(
                                    deadline=time.monotonic() + 2.0
                                )
                            else:
                                records = observer.snapshot_excluding(
                                    set(),
                                    known_owned={ProcessIdentity(30, "same-start")},
                                    deadline=time.monotonic() + 2.0,
                                )

                        self.assertEqual(bool(records), should_remain_live)
                        if should_remain_live:
                            self.assertEqual(
                                records[0].identity,
                                ProcessIdentity(30, "same-start"),
                            )
                            self.assertEqual(
                                (records[0].ppid, records[0].pgid), (1, 31)
                            )
                            clock = _FakeClock()
                            live_observer = _MutableObserver(records)
                            supervisor = ExecutionUnitSupervisor(
                                unit_id=f"metadata-change-{snapshot_kind}",
                                quarantine_path=quarantine,
                                evidence_root=root
                                / f"metadata-change-{snapshot_kind}-evidence",
                                observer=live_observer,
                                clock=clock,
                                sleeper=clock.sleep,
                                scan_interval_seconds=0.05,
                            )
                            supervisor.baseline = set()
                            supervisor._baseline_established = True
                            supervisor.direct_identity = records[0].identity
                            supervisor.owned = {records[0].identity: 0}
                            with patch("codex_agy_teamwork.execution_unit.os.kill"):
                                receipt = supervisor.close(
                                    _FakeProcess(30), forced=True
                                )
                            self.assertFalse(receipt.quiescent)
                            self.assertIn(
                                records[0].identity, receipt.unresolved_identities
                            )
                        else:
                            clock = _FakeClock()
                            reused_record = self._record(
                                30,
                                "reused-start",
                                1,
                                31,
                                str(root),
                                uid=os.geteuid(),
                                start_epoch_seconds=started + 1,
                            )
                            live_observer = _MutableObserver((reused_record,))
                            supervisor = ExecutionUnitSupervisor(
                                unit_id=f"identity-reused-{snapshot_kind}",
                                quarantine_path=quarantine,
                                evidence_root=root
                                / f"identity-reused-{snapshot_kind}-evidence",
                                observer=live_observer,
                                clock=clock,
                                sleeper=clock.sleep,
                                scan_interval_seconds=0.05,
                            )
                            old_identity = ProcessIdentity(30, "same-start")
                            supervisor.baseline = {reused_record.identity}
                            supervisor._baseline_established = True
                            supervisor.direct_identity = old_identity
                            supervisor.owned = {old_identity: 0}
                            with patch(
                                "codex_agy_teamwork.execution_unit.os.kill"
                            ) as kill:
                                receipt = supervisor.close(
                                    _FakeProcess(30), forced=True
                                )
                            self.assertTrue(receipt.quiescent)
                            kill.assert_not_called()

    def test_baseline_and_outside_processes_are_excluded_and_owned_identity_is_retained(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            baseline = self._record(10, "base", 1, 10, str(quarantine))
            parent = self._record(20, "parent", 1, 20, str(quarantine))
            outside = self._record(30, "outside", 1, 30, str(root / "outside"))
            child = self._record(21, "child", 20, 21, str(quarantine / "nested"))
            reparented = self._record(21, "child", 1, 21, str(root / "outside"))
            observer = _FakeObserver(
                [(baseline,), (baseline, parent), (baseline, parent, outside, child), (reparented,)]
            )
            supervisor = ExecutionUnitSupervisor(
                unit_id="ownership",
                quarantine_path=quarantine,
                evidence_root=root / "evidence",
                observer=observer,
            )
            supervisor.establish_baseline()
            supervisor.attach_direct_parent(_FakeProcess(20))
            supervisor.refresh()
            supervisor.refresh()

            owned = {(item.pid, item.os_start_identity) for item in supervisor.owned}
            self.assertEqual(owned, {(20, "parent"), (21, "child")})
            self.assertNotIn((10, "base"), owned)
            self.assertNotIn((30, "outside"), owned)

    def test_pid1_baseline_does_not_hide_detached_missing_cwd_orphan(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            pid1 = self._record(1, "init", 0, 1, None)
            parent = self._record(20, "parent", 1, 20, str(quarantine))
            orphan = self._record(
                21, "orphan", 1, 20, None,
                uid=os.geteuid(), start_epoch_seconds=time.time(),
            )
            observer = _MutableObserver((pid1,))
            supervisor = ExecutionUnitSupervisor(
                unit_id="pid1-orphan", quarantine_path=quarantine,
                evidence_root=root / "evidence", observer=observer,
                scan_interval_seconds=0.05,
            )
            supervisor.establish_baseline()
            observer.records[parent.identity.pid] = parent
            supervisor.attach_direct_parent(_FakeProcess(parent.identity.pid))
            observer.records[orphan.identity.pid] = orphan

            with patch(
                "codex_agy_teamwork.execution_unit.os.kill",
                side_effect=lambda pid, _sig: observer.remove(pid),
            ):
                receipt = supervisor.close(_FakeProcess(parent.identity.pid), forced=False)

            self.assertFalse(receipt.quiescent)
            self.assertTrue(receipt.observer_errors or receipt.unresolved_identities)
            self.assertIn(orphan.identity.pid, observer.records)

    def test_live_exact_baseline_ancestry_with_outside_cwd_excludes_transient(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            outside = root / "outside"
            outside.mkdir()
            other_worker = self._record(10, "other-worker", 1, 10, None)
            parent = self._record(20, "parent", 1, 20, str(quarantine))
            unrelated = self._record(
                30, "unrelated", 10, 10, str(outside),
                uid=os.geteuid(), start_epoch_seconds=time.time(),
            )
            observer = _MutableObserver((other_worker,))
            supervisor = ExecutionUnitSupervisor(
                unit_id="unrelated-transient", quarantine_path=quarantine,
                evidence_root=root / "evidence", observer=observer,
            )
            supervisor.establish_baseline()
            observer.records[parent.identity.pid] = parent
            supervisor.attach_direct_parent(_FakeProcess(parent.identity.pid))
            observer.records[unrelated.identity.pid] = unrelated
            signaled = []

            def remove_owned(pid, sig):
                signaled.append((pid, sig))
                observer.remove(pid)

            with patch(
                "codex_agy_teamwork.execution_unit.os.kill", side_effect=remove_owned
            ):
                receipt = supervisor.close(_FakeProcess(parent.identity.pid), forced=False)

            self.assertTrue(receipt.quiescent)
            self.assertEqual({pid for pid, _sig in signaled}, {parent.identity.pid})
            self.assertIn(unrelated.identity.pid, observer.records)

    def test_reused_owned_pid_does_not_adopt_or_signal_its_outside_child(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            old_parent = self._record(20, "old", 1, 20, str(quarantine))
            reused_parent = self._record(20, "new", 1, 20, str(root / "outside"))
            outside_child = self._record(21, "outside-child", 20, 21, str(root / "outside"))
            observer = _FakeObserver(
                [(), (old_parent,)] + [(reused_parent, outside_child)] * 20
            )
            supervisor = ExecutionUnitSupervisor(
                unit_id="pid-reuse",
                quarantine_path=quarantine,
                evidence_root=root / "evidence",
                observer=observer,
                scan_interval_seconds=0.05,
            )
            supervisor.establish_baseline()
            supervisor.attach_direct_parent(_FakeProcess(20))
            with patch("codex_agy_teamwork.execution_unit.os.kill") as kill:
                receipt = supervisor.close(_FakeProcess(20), forced=True)

            self.assertTrue(receipt.quiescent)
            self.assertEqual(
                {(item.pid, item.os_start_identity) for item in receipt.observed_owned_identities},
                {(20, "old")},
            )
            kill.assert_not_called()

    def test_signal_revalidates_identity_immediately_before_individual_kill(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

        class ReplacingObserver(_MutableObserver):
            def __init__(self, old, replacement):
                super().__init__((old,))
                self.replacement = replacement

            def identity_for_pid(self, pid, *, deadline=None):
                self.records[pid] = self.replacement
                return self.replacement.identity

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            parent = self._record(20, "old", 1, 20, str(quarantine))
            replacement = self._record(20, "reused", 1, 20, str(root / "outside"))
            observer = ReplacingObserver(parent, replacement)
            supervisor = ExecutionUnitSupervisor(
                unit_id="signal-toctou", quarantine_path=quarantine,
                evidence_root=root / "evidence", observer=observer,
            )
            supervisor.baseline = set()
            supervisor._baseline_established = True
            supervisor.attach_direct_parent(_FakeProcess(parent.identity.pid))
            with patch("codex_agy_teamwork.execution_unit.os.kill") as kill:
                receipt = supervisor.close(_FakeProcess(parent.identity.pid), forced=False)

            self.assertTrue(receipt.quiescent)
            kill.assert_not_called()

    def test_observer_error_and_persistent_survivor_fail_closed_with_finite_deadlines(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            parent = self._record(20, "parent", 1, 20, str(quarantine))
            clock = _FakeClock()
            observer = _FakeObserver([(), (parent,)] + [(parent,)] * 60)
            supervisor = ExecutionUnitSupervisor(
                unit_id="survivor",
                quarantine_path=quarantine,
                evidence_root=root / "evidence",
                observer=observer,
                scan_interval_seconds=0.5,
                clock=clock,
                sleeper=clock.sleep,
            )
            supervisor.establish_baseline()
            supervisor.attach_direct_parent(_FakeProcess(20))
            with patch("codex_agy_teamwork.execution_unit.os.kill"), patch(
                "codex_agy_teamwork.execution_unit.os.killpg"
            ) as killpg:
                receipt = supervisor.close(
                    _FakeProcess(20), forced=True, primary_error="hard stop"
                )
            self.assertFalse(receipt.quiescent)
            self.assertTrue(receipt.unresolved_identities)
            self.assertLessEqual(clock.now, 7.1)
            killpg.assert_not_called()

            failing = ExecutionUnitSupervisor(
                unit_id="observer-error",
                quarantine_path=quarantine,
                evidence_root=root / "error-evidence",
                observer=_FakeObserver([(), (parent,), RuntimeError("observer down")]),
                clock=clock,
                sleeper=clock.sleep,
            )
            failing.establish_baseline()
            failing.attach_direct_parent(_FakeProcess(20))
            receipt = failing.close(_FakeProcess(20), forced=False)
            self.assertFalse(receipt.quiescent)
            self.assertTrue(receipt.observer_errors)

    def test_one_shared_closure_deadline_bounds_costly_observations(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            parent = self._record(20, "parent", 1, 20, str(quarantine))
            clock = _FakeClock()
            observer = _CostlyObserver([(), (parent,)] + [(parent,)] * 50, clock)
            supervisor = ExecutionUnitSupervisor(
                unit_id="bounded",
                quarantine_path=quarantine,
                evidence_root=root / "evidence",
                observer=observer,
                scan_interval_seconds=0.5,
                clock=clock,
                sleeper=clock.sleep,
            )
            supervisor.establish_baseline()
            supervisor.attach_direct_parent(_FakeProcess(20))
            started = clock.now
            with patch("codex_agy_teamwork.execution_unit.os.kill"):
                receipt = supervisor.close(_FakeProcess(20), forced=True)

            self.assertFalse(receipt.quiescent)
            self.assertLessEqual(clock.now - started, 8.0)

    def test_close_reuses_stage_observations_before_two_fresh_empty_proofs(self):
        from codex_agy_teamwork.execution_unit import ExecutionUnitSupervisor

        class CountingObserver(_MutableObserver):
            def __init__(self, records=()):
                super().__init__(records)
                self.snapshot_calls = 0

            def snapshot(self, *, deadline=None):
                self.snapshot_calls += 1
                return super().snapshot(deadline=deadline)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            parent = self._record(20, "parent", 1, 20, str(quarantine))
            observer = CountingObserver()
            supervisor = ExecutionUnitSupervisor(
                unit_id="minimal-observation-close",
                quarantine_path=quarantine,
                evidence_root=root / "evidence",
                observer=observer,
                scan_interval_seconds=0.05,
            )
            supervisor.establish_baseline()
            observer.records[parent.identity.pid] = parent
            supervisor.attach_direct_parent(_FakeProcess(parent.identity.pid))
            calls_before_close = observer.snapshot_calls

            with patch(
                "codex_agy_teamwork.execution_unit.os.kill",
                side_effect=lambda pid, _sig: observer.remove(pid),
            ):
                receipt = supervisor.close(_FakeProcess(parent.identity.pid), forced=False)

            self.assertTrue(receipt.quiescent, receipt)
            self.assertEqual(len(receipt.consecutive_empty_evidence), 2)
            self.assertEqual(observer.snapshot_calls - calls_before_close, 3)

    def test_darwin_unrelated_post_launch_process_without_cwd_is_not_owned(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitSupervisor,
            ProcessIdentity,
            PosixProcessObserver,
        )

        observer = PosixProcessObserver()
        with tempfile.TemporaryDirectory() as temp:
            quarantine = Path(temp) / "q"
            quarantine.mkdir()
            supervisor = ExecutionUnitSupervisor(
                unit_id="missing-cwd", quarantine_path=quarantine,
                evidence_root=Path(temp) / "evidence", observer=observer,
            )
            started = time.time()
            with patch.object(
                observer, "_stable_records",
                return_value=[(41, 1, 41, os.geteuid(), "start", started)],
            ), patch.object(
                observer, "_ps_records",
                return_value={41: (1, 41, os.geteuid(), "start", started)},
            ), patch.object(
                observer, "_darwin_pid_states", return_value={41: "S"}
            ), patch(
                "codex_agy_teamwork.execution_unit.platform.system", return_value="Darwin"
            ), patch.object(observer, "_darwin_pid_cwds", return_value={}):
                supervisor.establish_baseline()
                supervisor.baseline.clear()
                direct = ProcessIdentity(40, "direct")
                supervisor.direct_identity = direct
                supervisor.owned[direct] = 0
                self.assertEqual(supervisor.refresh(), ())

    def test_stale_registry_pid_reuse_closes_without_signal_and_corruption_fails_closed(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitError,
            reconcile_stale_execution_units,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            round_dir = root / "round-1"
            evidence = round_dir / "evidence"
            evidence.mkdir(parents=True)
            quarantine = round_dir / "quarantine"
            quarantine.mkdir()
            (round_dir / "capsule.json").write_text(
                json.dumps({"quarantine_path": str(quarantine)}), encoding="utf-8"
            )
            registry = {
                "schema_version": "agy-execution-unit-registry-v1",
                "unit_id": "stale",
                "state": "ACTIVE",
                "quarantine_path": str(quarantine),
                "direct_identity": {"pid": 40, "os_start_identity": "old"},
                "baseline_identities": [],
                "owned_identities": [
                    {"pid": 40, "os_start_identity": "old", "depth": 0}
                ],
                "backend": "fake",
                "backend_version": "posix-process-observer-v1",
            }
            (evidence / "execution-unit-registry.json").write_text(
                json.dumps(registry), encoding="utf-8"
            )
            reused = self._record(40, "new", 1, 40, str(quarantine))
            outside_child = self._record(41, "outside", 40, 41, str(root / "outside"))
            observer = _FakeObserver([(reused, outside_child)] * 10)
            with patch("codex_agy_teamwork.execution_unit.os.kill") as kill, patch(
                "codex_agy_teamwork.execution_unit.os.killpg"
            ) as killpg:
                receipts = reconcile_stale_execution_units(root, observer=observer)
            self.assertEqual(len(receipts), 1)
            self.assertTrue(receipts[0].quiescent)
            kill.assert_not_called()
            killpg.assert_not_called()

            registry["state"] = "ACTIVE"
            registry["owned_identities"] = "corrupt"
            (evidence / "execution-unit-registry.json").write_text(
                json.dumps(registry), encoding="utf-8"
            )
            with self.assertRaises(ExecutionUnitError):
                reconcile_stale_execution_units(root, observer=observer)

    def test_exact_live_stale_registry_closes_all_detached_descendants(self):
        from codex_agy_teamwork.execution_unit import reconcile_stale_execution_units

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            round_dir = root / "round-1"
            evidence = round_dir / "evidence"
            evidence.mkdir(parents=True)
            quarantine = round_dir / "quarantine"
            quarantine.mkdir()
            (round_dir / "capsule.json").write_text(
                json.dumps({"quarantine_path": str(quarantine)}), encoding="utf-8"
            )
            records = [
                self._record(40, "parent", 1, 40, str(quarantine)),
                self._record(41, "worker", 1, 41, str(quarantine / "worker")),
                self._record(42, "grandchild", 1, 42, str(quarantine / "grandchild")),
            ]
            registry = {
                "schema_version": "agy-execution-unit-registry-v1", "unit_id": "stale",
                "state": "ACTIVE", "quarantine_path": str(quarantine),
                "direct_identity": {"pid": 40, "os_start_identity": "parent"},
                "baseline_identities": [],
                "owned_identities": [
                    {**item.identity.to_dict(), "depth": index}
                    for index, item in enumerate(records)
                ],
                "backend": "fake", "backend_version": "posix-process-observer-v1",
            }
            (evidence / "execution-unit-registry.json").write_text(
                json.dumps(registry), encoding="utf-8"
            )
            observer = _MutableObserver(records)
            signaled = []

            def signal_and_remove(pid, sig):
                signaled.append((pid, sig))
                observer.remove(pid)

            with patch("codex_agy_teamwork.execution_unit.os.kill", side_effect=signal_and_remove):
                receipts = reconcile_stale_execution_units(root, observer=observer)

            self.assertTrue(receipts[0].quiescent)
            self.assertEqual({pid for pid, _sig in signaled}, {40, 41, 42})
            self.assertEqual(observer.snapshot(), ())

    def test_baselined_registry_recovers_popen_before_active_window(self):
        from codex_agy_teamwork.execution_unit import reconcile_stale_execution_units

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            round_dir = root / "round-smoke"
            evidence = round_dir / "evidence"
            evidence.mkdir(parents=True)
            quarantine = round_dir / "quarantine"
            quarantine.mkdir()
            (round_dir / "capsule.json").write_text(
                json.dumps({"quarantine_path": str(quarantine)}), encoding="utf-8"
            )
            parent = self._record(50, "parent", 1, 50, str(quarantine))
            child = self._record(51, "child", 50, 51, str(quarantine / "child"))
            registry = {
                "schema_version": "agy-execution-unit-registry-v1", "unit_id": "smoke",
                "state": "BASELINED", "quarantine_path": str(quarantine),
                "direct_identity": None, "baseline_identities": [],
                "owned_identities": [], "backend": "fake",
                "backend_version": "posix-process-observer-v1",
            }
            (evidence / "execution-unit-registry.json").write_text(
                json.dumps(registry), encoding="utf-8"
            )
            observer = _MutableObserver((parent, child))
            with patch(
                "codex_agy_teamwork.execution_unit.os.kill",
                side_effect=lambda pid, _sig: observer.remove(pid),
            ):
                receipts = reconcile_stale_execution_units(root, observer=observer)

            self.assertEqual(len(receipts), 1)
            self.assertTrue(receipts[0].quiescent)
            self.assertEqual(observer.snapshot(), ())

    def test_unowned_baselined_or_uncertain_registry_fails_closed_on_pid1_missing_cwd(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitError,
            reconcile_stale_execution_units,
        )

        for state in ("BASELINED", "UNCERTAIN"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                round_dir = root / "round-1"
                evidence = round_dir / "evidence"
                evidence.mkdir(parents=True)
                quarantine = round_dir / "quarantine"
                quarantine.mkdir()
                (round_dir / "capsule.json").write_text(
                    json.dumps({"quarantine_path": str(quarantine)}), encoding="utf-8"
                )
                pid1 = self._record(1, "init", 0, 1, None)
                baseline_time = time.time()
                orphan = self._record(
                    21, "orphan", 1, 21, None,
                    uid=os.geteuid(), start_epoch_seconds=baseline_time,
                )
                registry = {
                    "schema_version": "agy-execution-unit-registry-v1",
                    "unit_id": "stale", "state": state,
                    "quarantine_path": str(quarantine), "direct_identity": None,
                    "baseline_identities": [pid1.identity.to_dict()],
                    "baseline_observed_at": baseline_time,
                    "owned_identities": [], "backend": "fake",
                    "backend_version": "posix-process-observer-v1",
                }
                registry_path = evidence / "execution-unit-registry.json"
                registry_path.write_text(json.dumps(registry), encoding="utf-8")

                with self.assertRaises(ExecutionUnitError):
                    reconcile_stale_execution_units(
                        root, observer=_MutableObserver((pid1, orphan))
                    )
                self.assertNotEqual(
                    json.loads(registry_path.read_text(encoding="utf-8"))["state"],
                    "CLOSED",
                )

    def test_uncertain_registry_without_attached_identity_recovers_launch_window(self):
        from codex_agy_teamwork.execution_unit import reconcile_stale_execution_units

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            round_dir = root / "round-1"
            evidence = round_dir / "evidence"
            evidence.mkdir(parents=True)
            quarantine = round_dir / "quarantine"
            quarantine.mkdir()
            (round_dir / "capsule.json").write_text(
                json.dumps({"quarantine_path": str(quarantine)}), encoding="utf-8"
            )
            parent = self._record(40, "parent", 1, 40, str(quarantine))
            child = self._record(41, "child", 40, 41, str(quarantine / "child"))
            registry = {
                "schema_version": "agy-execution-unit-registry-v1",
                "unit_id": "stale", "state": "UNCERTAIN",
                "quarantine_path": str(quarantine), "direct_identity": None,
                "baseline_identities": [], "owned_identities": [],
                "backend": "fake", "backend_version": "posix-process-observer-v1",
            }
            (evidence / "execution-unit-registry.json").write_text(
                json.dumps(registry), encoding="utf-8"
            )
            observer = _MutableObserver((parent, child))
            with patch(
                "codex_agy_teamwork.execution_unit.os.kill",
                side_effect=lambda pid, _sig: observer.remove(pid),
            ):
                receipts = reconcile_stale_execution_units(root, observer=observer)

            self.assertEqual(len(receipts), 1)
            self.assertTrue(receipts[0].quiescent)
            self.assertEqual(observer.snapshot(), ())

    def test_registry_and_closure_write_faults_leave_unit_fail_closed(self):
        from codex_agy_teamwork.execution_unit import (
            ExecutionUnitSupervisor,
            _atomic_json,
        )

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            quarantine = root / "q"
            quarantine.mkdir()
            parent = self._record(40, "parent", 1, 40, str(quarantine))
            observer = _MutableObserver()
            supervisor = ExecutionUnitSupervisor(
                unit_id="write-fault", quarantine_path=quarantine,
                evidence_root=root / "evidence", observer=observer,
                scan_interval_seconds=0.05,
            )
            supervisor.establish_baseline()
            observer.records[40] = parent

            original_persist = supervisor._persist_registry
            failed = False

            def fail_active_once(state):
                nonlocal failed
                if state == "ACTIVE" and not failed:
                    failed = True
                    raise OSError("registry write failed")
                return original_persist(state)

            with patch.object(supervisor, "_persist_registry", side_effect=fail_active_once):
                with self.assertRaises(OSError):
                    supervisor.attach_direct_parent(_FakeProcess(40))
            with patch(
                "codex_agy_teamwork.execution_unit.os.kill",
                side_effect=lambda pid, _sig: observer.remove(pid),
            ), patch(
                "codex_agy_teamwork.execution_unit._atomic_json",
                side_effect=lambda path, value: (
                    (_ for _ in ()).throw(OSError("closure write failed"))
                    if path.name == "execution-unit-closure.json"
                    else _atomic_json(path, value)
                ),
            ):
                with self.assertRaisesRegex(OSError, "closure write failed"):
                    supervisor.close(_FakeProcess(40), forced=True)
            self.assertEqual(observer.snapshot(), ())


if __name__ == "__main__":
    unittest.main()


def test_direct_process_observer_requires_real_child_exit(tmp_path):
    from tests.execution_unit_fixtures import DirectProcessObserver

    process = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    observer = DirectProcessObserver()
    try:
        observer.bind(process, tmp_path)
        identity = observer.inspect_pid(process.pid).identity
        assert observer.identity_for_pid(process.pid) == identity
        assert [record.identity for record in observer.snapshot()] == [identity]
        observer.sleep(0.25)
        assert observer.clock() == 0.25
        process.communicate(timeout=5)
        assert observer.snapshot() == ()
        assert observer.identity_for_pid(process.pid) is None
        assert observer.inspect_pid(process.pid).identity == identity
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)

@pytest.mark.parametrize('failure_type', [OSError, KeyboardInterrupt])
@pytest.mark.parametrize('failed_name', ['execution-unit-closure.json', 'execution-unit-registry.json'])
def test_closure_persistence_boundaries_are_independent(tmp_path, monkeypatch, failed_name, failure_type):
    from codex_agy_teamwork import execution_unit as unit
    quarantine = tmp_path / 'q'; quarantine.mkdir()
    clock = _FakeClock()
    observer = _MutableObserver()
    supervisor = unit.ExecutionUnitSupervisor(unit_id='independent', quarantine_path=quarantine,
        evidence_root=tmp_path / 'evidence', observer=observer, clock=clock, sleeper=clock.sleep)
    supervisor.establish_baseline()
    identity = unit.ProcessIdentity(400, 'bound')
    observer.records[400] = unit.ProcessRecord(identity, 1, 400, str(quarantine))
    supervisor.attach_direct_parent(_FakeProcess(400))
    observer.remove(400)
    writes = []
    original = unit._atomic_json
    def write(path, value):
        writes.append(path.name)
        if path.name == failed_name:
            raise failure_type(f'{failed_name} failure')
        return original(path, value)
    monkeypatch.setattr(unit, '_atomic_json', write)
    with pytest.raises(unit.ExecutionUnitPersistenceError) as failure:
        supervisor.close(_FakeProcess(400), forced=False)
    assert failure.value.receipt.quiescent
    assert writes == ['execution-unit-closure.json', 'execution-unit-registry.json']
    other_name = 'execution-unit-registry.json' if failed_name.endswith('closure.json') else 'execution-unit-closure.json'
    assert (supervisor.evidence_root / other_name).is_file()
    monkeypatch.setattr(unit, '_atomic_json', original)
    assert supervisor.close(_FakeProcess(400), forced=False).quiescent
    assert (supervisor.evidence_root / failed_name).is_file()


@pytest.mark.parametrize('failed_name', ['execution-unit-closure.json', 'execution-unit-registry.json'])
def test_partial_closure_storage_recovery_freshly_proves_bound_absence(tmp_path, monkeypatch, failed_name):
    from codex_agy_teamwork import execution_unit as unit
    quarantine = tmp_path / 'q'; quarantine.mkdir()
    evidence = tmp_path / 'provider' / 'work-1' / 'execution-unit'
    clock = _FakeClock(); observer = _MutableObserver()
    supervisor = unit.ExecutionUnitSupervisor(unit_id='recover', quarantine_path=quarantine,
        evidence_root=evidence, observer=observer, clock=clock, sleeper=clock.sleep)
    supervisor.establish_baseline()
    identity = unit.ProcessIdentity(400, 'bound')
    observer.records[400] = unit.ProcessRecord(identity, 1, 400, str(quarantine))
    supervisor.attach_direct_parent(_FakeProcess(400)); observer.remove(400)
    original = unit._atomic_json
    def write(path, value):
        if path.name == failed_name:
            raise OSError('single storage fault')
        return original(path, value)
    monkeypatch.setattr(unit, '_atomic_json', write)
    with pytest.raises(unit.ExecutionUnitPersistenceError):
        supervisor.close(_FakeProcess(400), forced=False)
    monkeypatch.setattr(unit, '_atomic_json', original)
    receipts = unit.reconcile_provider_closure_storage(tmp_path / 'provider', expected_quarantine=quarantine,
                                                        observer=observer)
    assert len(receipts) == 1 and receipts[0].quiescent
    unit.assert_provider_handoff_quiescent(tmp_path / 'provider', expected_quarantine=quarantine,
                                          observer=observer)


def test_observation_only_closure_never_signals_reappearing_process(tmp_path, monkeypatch):
    from codex_agy_teamwork import execution_unit as unit
    quarantine = tmp_path / 'q'; quarantine.mkdir()
    clock = _FakeClock(); observer = _MutableObserver()
    supervisor = unit.ExecutionUnitSupervisor(unit_id='read-only', quarantine_path=quarantine,
        evidence_root=tmp_path / 'evidence', observer=observer, clock=clock, sleeper=clock.sleep)
    supervisor.establish_baseline()
    identity = unit.ProcessIdentity(400, 'bound')
    observer.records[400] = unit.ProcessRecord(identity, 1, 400, str(quarantine))
    supervisor.attach_direct_parent(_FakeProcess(400))
    signals = []
    monkeypatch.setattr(unit.os, 'kill', lambda *args: signals.append(args))
    receipt = supervisor.close(_FakeProcess(400), forced=False, allow_signals=False)
    assert not receipt.quiescent and receipt.unresolved_identities == (identity,)
    assert signals == [] and clock.now < 2


def test_closure_storage_recovery_rejects_nonobject_registry_without_writing(tmp_path):
    from codex_agy_teamwork import execution_unit as unit
    quarantine = tmp_path / 'q'; quarantine.mkdir()
    evidence = tmp_path / 'provider' / 'work-1' / 'execution-unit'; evidence.mkdir(parents=True)
    registry = evidence / 'execution-unit-registry.json'; registry.write_text('[]')
    with pytest.raises(unit.ExecutionUnitError, match='registry must be an object'):
        unit.reconcile_provider_closure_storage(tmp_path / 'provider', expected_quarantine=quarantine)
    assert registry.read_text() == '[]'
    assert not (evidence / 'execution-unit-closure.json').exists()
