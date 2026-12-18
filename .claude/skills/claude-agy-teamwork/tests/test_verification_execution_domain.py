from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.linux_known_defects import skip_linux_zombie_observer


class VerificationExecutionDomainTests(unittest.TestCase):
    def _api(self):
        try:
            from claude_agy_teamwork.verification_execution import (
                VerificationExecutionDomain,
            )
        except ImportError as exc:
            self.fail(f"verification-domain ownership API is missing: {exc}")
        return VerificationExecutionDomain

    def test_leaf_is_released_only_after_durable_active_and_closes_with_two_empty_observations(self):
        VerificationExecutionDomain = self._api()
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            marker = repo / "observed.json"
            code = (
                "import json,os,pathlib;"
                "registry=pathlib.Path(os.environ['CLAUDE_TOOLING_OWNERSHIP_REGISTRY']);"
                f"pathlib.Path({str(marker)!r}).write_text(registry.read_text())"
            )
            domain = VerificationExecutionDomain.allocate(repo, unit_id="leaf-1")
            process = domain.launch(
                [sys.executable, "-c", code], cwd=repo, env=os.environ.copy()
            )
            status = domain.wait(process, deadline=time.monotonic() + 5)
            receipt = domain.close(process, forced=status != 0)

            observed = json.loads(marker.read_text(encoding="utf-8"))
            self.assertEqual(
                observed["schema_version"],
                "claude-tooling-verification-domain-registry-v1",
            )
            self.assertEqual(observed["state"], "ACTIVE")
            self.assertEqual(
                receipt.schema_version,
                "claude-tooling-verification-domain-closure-v1",
            )
            self.assertTrue(receipt.quiescent)
            self.assertEqual(len(receipt.empty_observations), 2)
            self.assertEqual(
                json.loads(domain.receipt_path.read_text(encoding="utf-8"))["state"],
                "CLOSED",
            )

    def test_registered_detached_unit_is_acknowledged_before_detach_and_closed(self):
        VerificationExecutionDomain = self._api()
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            late_marker = repo / "late-marker"
            detached_code = (
                "import time,pathlib;time.sleep(3);"
                f"pathlib.Path({str(late_marker)!r}).write_text('escaped')"
            )
            leaf_code = (
                "import sys;"
                "from claude_agy_teamwork.verification_execution import launch_registered_detached;"
                f"launch_registered_detached([sys.executable,'-c',{detached_code!r}]);"
                "raise SystemExit(23)"
            )
            domain = VerificationExecutionDomain.allocate(repo, unit_id="detached-1")
            process = domain.launch(
                [sys.executable, "-c", leaf_code], cwd=repo, env=os.environ.copy()
            )
            status = domain.wait(process, deadline=time.monotonic() + 5)
            receipt = domain.close(process, forced=status != 0)

            self.assertEqual(status, 23)
            self.assertTrue(receipt.quiescent, receipt)
            self.assertEqual(len(receipt.registered_detached_identities), 1)
            registered = receipt.registered_detached_identities[0]
            self.assertEqual(registered["pgid"], registered["pid"])
            self.assertFalse(late_marker.exists())

    def test_registered_detached_group_includes_nested_descendants(self):
        VerificationExecutionDomain = self._api()
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            nested_pid = repo / "nested-pid"
            late_marker = repo / "nested-late-marker"
            nested_code = (
                "import time,pathlib;time.sleep(2);"
                f"pathlib.Path({str(late_marker)!r}).write_text('escaped')"
            )
            detached_code = (
                "import subprocess,sys,time,pathlib;"
                f"child=subprocess.Popen([sys.executable,'-c',{nested_code!r}]);"
                f"pathlib.Path({str(nested_pid)!r}).write_text(str(child.pid));"
                "time.sleep(0.2)"
            )
            leaf_code = (
                "import pathlib,sys,time;"
                "from claude_agy_teamwork.verification_execution import launch_registered_detached;"
                f"launch_registered_detached([sys.executable,'-c',{detached_code!r}]);"
                f"marker=pathlib.Path({str(nested_pid)!r});"
                "deadline=time.monotonic()+3;"
                "\nwhile not marker.exists() and time.monotonic()<deadline: time.sleep(0.01);"
                "\ntime.sleep(0.4);raise SystemExit(23)"
            )
            domain = VerificationExecutionDomain.allocate(repo, unit_id="nested-1")
            process = domain.launch(
                [sys.executable, "-c", leaf_code], cwd=repo, env=os.environ.copy()
            )
            status = domain.wait(process, deadline=time.monotonic() + 5)
            receipt = domain.close(process, forced=status != 0)

            self.assertEqual(status, 23)
            self.assertTrue(receipt.quiescent, receipt)
            self.assertGreaterEqual(receipt.observed_owned_count, 3)
            time.sleep(2.1)
            self.assertFalse(late_marker.exists())

    def test_registered_detached_unit_can_pre_register_nested_detach_before_escape(self):
        VerificationExecutionDomain = self._api()
        import claude_agy_teamwork.verification_execution as verification

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            nested_ready = repo / "nested-ready"
            late_marker = repo / "nested-late-marker"
            nested_code = (
                "import pathlib,time;time.sleep(2);"
                f"pathlib.Path({str(late_marker)!r}).write_text('escaped')"
            )
            detached_code = (
                "import pathlib,sys,time;"
                "from claude_agy_teamwork.verification_execution import launch_registered_detached;"
                f"launch_registered_detached([sys.executable,'-c',{nested_code!r}]);"
                f"pathlib.Path({str(nested_ready)!r}).write_text('ready');"
                "time.sleep(30)"
            )
            leaf_code = (
                "import pathlib,sys,time;"
                "from claude_agy_teamwork.verification_execution import launch_registered_detached;"
                f"launch_registered_detached([sys.executable,'-c',{detached_code!r}]);"
                f"marker=pathlib.Path({str(nested_ready)!r});"
                "deadline=time.monotonic()+5;"
                "\nwhile not marker.exists() and time.monotonic()<deadline: time.sleep(0.01);"
                "\nif not marker.exists(): raise SystemExit(24);"
                "\nraise SystemExit(23)"
            )
            domain = VerificationExecutionDomain.allocate(repo, unit_id="nested-detach-1")
            process = domain.launch(
                [sys.executable, "-c", leaf_code], cwd=repo, env=os.environ.copy()
            )
            try:
                status = domain.wait(process, deadline=time.monotonic() + 8)
                receipt = domain.close(process, forced=status != 0)

                self.assertEqual(status, 23)
                self.assertTrue(receipt.quiescent, receipt)
                self.assertEqual(len(receipt.registered_detached_identities), 2)
                time.sleep(2.1)
                self.assertFalse(late_marker.exists())
            finally:
                for identity in domain._authoritative_identities():
                    current = verification._TaskLocalObserver.identity_for_pid(
                        identity.pid
                    )
                    if current == identity:
                        try:
                            os.kill(identity.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                if process.poll() is None:
                    process.kill()
                try:
                    process.wait(timeout=2)
                except Exception:
                    pass


    def test_registration_or_observer_uncertainty_cannot_become_closed(self):
        VerificationExecutionDomain = self._api()
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            domain = VerificationExecutionDomain.allocate(repo, unit_id="uncertain-1")
            process = domain.launch(
                [sys.executable, "-c", "import time;time.sleep(30)"],
                cwd=repo,
                env=os.environ.copy(),
            )
            (domain.registration_root / "bad.request.json").write_text(
                '{"schema_version":"unknown"}\n', encoding="utf-8"
            )
            receipt = domain.close(process, forced=True)

            self.assertFalse(receipt.quiescent)
            self.assertEqual(receipt.state, "UNCERTAIN")
            self.assertTrue(receipt.observer_errors)
            self.assertNotEqual(
                json.loads(domain.registry_path.read_text(encoding="utf-8"))["state"],
                "CLOSED",
            )

    def test_late_registration_failure_still_cleans_authoritative_detached_identity(self):
        VerificationExecutionDomain = self._api()
        import claude_agy_teamwork.verification_execution as verification

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            detached_code = "import time;time.sleep(30)"
            leaf_code = (
                "import os,pathlib,sys,time;"
                "from claude_agy_teamwork.verification_execution import launch_registered_detached;"
                f"launch_registered_detached([sys.executable,'-c',{detached_code!r}]);"
                "root=pathlib.Path(os.environ['CLAUDE_TOOLING_OWNERSHIP_ROOT']);"
                "(root/'registrations'/'later.request.json').write_text('{\"schema_version\":\"unknown\"}');"
                "time.sleep(30)"
            )
            domain = VerificationExecutionDomain.allocate(repo, unit_id="late-error-1")
            process = domain.launch(
                [sys.executable, "-c", leaf_code], cwd=repo, env=os.environ.copy()
            )
            authoritative = ()
            try:
                with self.assertRaises(verification.VerificationOwnershipError):
                    domain.wait(process, deadline=time.monotonic() + 5)
                authoritative = tuple(domain.registered.values())
                self.assertEqual(len(authoritative), 1)

                receipt = domain.close(process, forced=True)

                self.assertEqual(receipt.state, "UNCERTAIN")
                self.assertFalse(receipt.quiescent)
                self.assertTrue(receipt.observer_errors)
                self.assertEqual(receipt.empty_observations, ())
                self.assertIsNone(
                    verification._TaskLocalObserver.identity_for_pid(process.pid)
                )
                for identity in authoritative:
                    self.assertIsNone(
                        verification._TaskLocalObserver.identity_for_pid(identity.pid)
                    )
            finally:
                cleanup_identities = list(authoritative)
                if domain.direct_identity is not None:
                    cleanup_identities.append(domain.direct_identity)
                for identity in cleanup_identities:
                    current = verification._TaskLocalObserver.identity_for_pid(
                        identity.pid
                    )
                    if current == identity:
                        try:
                            os.kill(identity.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                if process.poll() is None:
                    process.kill()
                try:
                    process.wait(timeout=2)
                except Exception:
                    pass

    def test_malformed_registration_cannot_hide_member_of_registered_group_from_cleanup(self):
        VerificationExecutionDomain = self._api()
        import claude_agy_teamwork.verification_execution as verification

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            trigger = repo / "spawn-nested"
            nested_pid_path = repo / "nested-pid"
            malformed_path_record = repo / "malformed-ready"
            late_marker = repo / "nested-late-marker"
            nested_code = (
                "import pathlib,signal,time;"
                "signal.signal(signal.SIGINT,signal.SIG_IGN);"
                "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
                "time.sleep(1.2);"
                f"pathlib.Path({str(late_marker)!r}).write_text('escaped')"
            )
            detached_code = (
                "import os,pathlib,subprocess,sys,time;"
                f"trigger=pathlib.Path({str(trigger)!r});"
                "deadline=time.monotonic()+5;"
                "\nwhile not trigger.exists() and time.monotonic()<deadline: time.sleep(0.01);"
                f"\nchild=subprocess.Popen([sys.executable,'-c',{nested_code!r}]);"
                f"\npathlib.Path({str(nested_pid_path)!r}).write_text(str(child.pid));"
                "\nroot=pathlib.Path(os.environ['CLAUDE_TOOLING_OWNERSHIP_ROOT']);"
                "\n(root/'registrations'/'malformed.request.json').write_text('{\"schema_version\":\"unknown\"}')"
                f"\npathlib.Path({str(malformed_path_record)!r}).write_text('ready')"
                "\ntime.sleep(30)"
            )
            leaf_code = (
                "import sys,time;"
                "from claude_agy_teamwork.verification_execution import launch_registered_detached;"
                f"launch_registered_detached([sys.executable,'-c',{detached_code!r}]);"
                "time.sleep(30)"
            )
            domain = VerificationExecutionDomain.allocate(repo, unit_id="malformed-nested-1")
            process = domain.launch(
                [sys.executable, "-c", leaf_code], cwd=repo, env=os.environ.copy()
            )
            nested_identity = None
            try:
                deadline = time.monotonic() + 5
                while not domain.registered and time.monotonic() < deadline:
                    domain.refresh()
                    time.sleep(0.01)
                self.assertEqual(len(domain.registered), 1)
                trigger.touch()
                while not malformed_path_record.is_file() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(malformed_path_record.is_file())
                nested_identity = verification._TaskLocalObserver.identity_for_pid(
                    int(nested_pid_path.read_text(encoding="utf-8"))
                )
                self.assertIsNotNone(nested_identity)
                assert nested_identity is not None
                self.assertNotIn(nested_identity, domain.observed)

                with self.assertRaises(verification.VerificationOwnershipError):
                    domain.refresh()
                self.assertIn(nested_identity, domain.observed)
                receipt = domain.close(process, forced=True)

                self.assertEqual(receipt.state, "UNCERTAIN")
                self.assertFalse(receipt.quiescent)
                self.assertTrue(receipt.observer_errors)
                time.sleep(1.3)
                self.assertFalse(late_marker.exists())
            finally:
                cleanup = set(domain._authoritative_identities())
                if nested_identity is not None:
                    cleanup.add(nested_identity)
                for identity in cleanup:
                    current = verification._TaskLocalObserver.identity_for_pid(
                        identity.pid
                    )
                    if current == identity:
                        try:
                            os.kill(identity.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                if process.poll() is None:
                    process.kill()
                try:
                    process.wait(timeout=2)
                except Exception:
                    pass

    def test_uncertain_cleanup_requires_repeated_absence_for_nested_detached_pid(self):
        VerificationExecutionDomain = self._api()
        import claude_agy_teamwork.verification_execution as verification

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            nested_pid_path = repo / "nested-pid"
            nested_ready = repo / "nested-ready"
            release_marker = repo / "release-marker"
            late_marker = repo / "nested-late-marker"
            nested_code = (
                "import pathlib,signal,time;"
                "signal.signal(signal.SIGINT,signal.SIG_IGN);"
                "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
                f"pathlib.Path({str(nested_ready)!r}).write_text('ready');"
                f"trigger=pathlib.Path({str(release_marker)!r});"
                "\nwhile not trigger.exists(): time.sleep(0.01)"
                f"\npathlib.Path({str(late_marker)!r}).write_text('escaped')"
            )
            detached_code = (
                "import pathlib,subprocess,sys,time;"
                f"child=subprocess.Popen([sys.executable,'-c',{nested_code!r}]);"
                f"pathlib.Path({str(nested_pid_path)!r}).write_text(str(child.pid));"
                "time.sleep(30)"
            )
            leaf_code = (
                "import sys,time;"
                "from claude_agy_teamwork.verification_execution import launch_registered_detached;"
                f"launch_registered_detached([sys.executable,'-c',{detached_code!r}]);"
                "time.sleep(30)"
            )
            domain = VerificationExecutionDomain.allocate(repo, unit_id="transient-empty-1")
            process = domain.launch(
                [sys.executable, "-c", leaf_code], cwd=repo, env=os.environ.copy()
            )
            nested_identity = None
            original_observer = verification._TaskLocalObserver.identity_for_pid
            original_kill = os.kill
            try:
                observation_deadline = time.monotonic() + 5
                while time.monotonic() < observation_deadline:
                    domain.refresh()
                    if nested_pid_path.is_file() and nested_ready.is_file():
                        nested_pid = int(nested_pid_path.read_text(encoding="utf-8"))
                        nested_identity = next(
                            (
                                identity
                                for identity in domain.observed
                                if identity.pid == nested_pid
                            ),
                            None,
                        )
                        if nested_identity is not None:
                            break
                    time.sleep(0.02)
                self.assertIsNotNone(nested_identity)
                assert nested_identity is not None
                (domain.registration_root / "later.request.json").write_text(
                    '{"schema_version":"unknown"}\n', encoding="utf-8"
                )
                with self.assertRaises(verification.VerificationOwnershipError):
                    domain.refresh()

                state = {
                    "kill_suppressed": False,
                    "transient_empty_returns": 0,
                    "retry_kill_delivered": False,
                }

                def kill_with_one_lost_delivery(pid, sig):
                    if (
                        pid == nested_identity.pid
                        and sig == signal.SIGKILL
                        and not state["kill_suppressed"]
                    ):
                        state["kill_suppressed"] = True
                        return None
                    if (
                        pid == nested_identity.pid
                        and sig == signal.SIGKILL
                        and state["kill_suppressed"]
                    ):
                        state["retry_kill_delivered"] = True
                    return original_kill(pid, sig)

                def observe_with_one_transient_empty(
                    pid, *, timeout=2.0, deadline=None
                ):
                    if (
                        pid == nested_identity.pid
                        and state["kill_suppressed"]
                        and state["transient_empty_returns"] == 0
                    ):
                        state["transient_empty_returns"] += 1
                        return None
                    return original_observer(
                        pid, timeout=timeout, deadline=deadline
                    )

                with (
                    patch.object(
                        verification._TaskLocalObserver,
                        "identity_for_pid",
                        side_effect=observe_with_one_transient_empty,
                    ),
                    patch.object(
                        verification.os,
                        "kill",
                        side_effect=kill_with_one_lost_delivery,
                    ),
                ):
                    receipt = domain.close(process, forced=True)

                self.assertEqual(receipt.state, "UNCERTAIN")
                self.assertFalse(receipt.quiescent)
                self.assertTrue(receipt.observer_errors)
                self.assertTrue(state["kill_suppressed"])
                self.assertEqual(state["transient_empty_returns"], 1)
                self.assertTrue(state["retry_kill_delivered"])
                self.assertNotEqual(
                    original_observer(nested_identity.pid), nested_identity
                )
                self.assertFalse(late_marker.exists())
                release_marker.write_text("release", encoding="utf-8")
                self.assertNotEqual(
                    original_observer(nested_identity.pid), nested_identity
                )
                self.assertFalse(late_marker.exists())
            finally:
                cleanup = set(domain._authoritative_identities())
                if nested_identity is not None:
                    cleanup.add(nested_identity)
                for identity in cleanup:
                    current = original_observer(identity.pid)
                    if current == identity:
                        try:
                            original_kill(identity.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                if process.poll() is None:
                    process.kill()
                try:
                    process.wait(timeout=2)
                except Exception:
                    pass

    def test_concurrent_domains_do_not_cross_own_leaf_groups(self):
        VerificationExecutionDomain = self._api()
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            first = VerificationExecutionDomain.allocate(repo, unit_id="first")
            second = VerificationExecutionDomain.allocate(repo, unit_id="second")
            first_process = first.launch(
                [sys.executable, "-c", "import time;time.sleep(30)"],
                cwd=repo,
                env=os.environ.copy(),
            )
            second_process = second.launch(
                [sys.executable, "-c", "import time;time.sleep(30)"],
                cwd=repo,
                env=os.environ.copy(),
            )
            first_receipt = first.close(first_process, forced=True)
            self.assertTrue(first_receipt.quiescent, first_receipt)
            self.assertIsNone(second_process.poll())
            self.assertNotIn(
                second_process.pid,
                {item.pid for item in first.observed},
            )
            second_receipt = second.close(second_process, forced=True)
            self.assertTrue(second_receipt.quiescent, second_receipt)

    def test_signal_requires_exact_pid_start_identity_revalidation(self):
        VerificationExecutionDomain = self._api()
        import claude_agy_teamwork.verification_execution as verification

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            domain = VerificationExecutionDomain.allocate(repo, unit_id="identity-1")
            process = domain.launch(
                [sys.executable, "-c", "import time;time.sleep(30)"],
                cwd=repo,
                env=os.environ.copy(),
            )
            identity = domain.direct_identity
            self.assertIsNotNone(identity)
            assert identity is not None
            mismatched = verification.VerificationProcessIdentity(
                identity.pid, identity.os_start_identity + "-reused", identity.pgid
            )
            with (
                patch.object(
                    verification._TaskLocalObserver,
                    "identity_for_pid",
                    return_value=mismatched,
                ),
                patch.object(verification.os, "kill") as kill,
                self.assertRaises(verification.VerificationOwnershipError),
            ):
                domain._signal((identity,), signal.SIGTERM, "SIGTERM")
            kill.assert_not_called()
            with (
                patch.object(
                    verification._TaskLocalObserver,
                    "identity_for_pid",
                    return_value=mismatched,
                ),
                patch.object(verification.os, "kill") as uncertain_kill,
            ):
                domain._best_effort_signal(
                    (identity,), signal.SIGKILL, "UNCERTAIN_SIGKILL"
                )
            uncertain_kill.assert_not_called()
            self.assertTrue(domain.observer_errors)
            process.kill()
            process.wait(timeout=60)

    def test_close_caps_every_observer_call_to_one_shared_deadline(self):
        VerificationExecutionDomain = self._api()
        import claude_agy_teamwork.verification_execution as verification

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            domain = VerificationExecutionDomain.allocate(
                repo, unit_id="shared-close-deadline-1"
            )
            identities = {
                pid: verification.VerificationProcessIdentity(
                    pid, f"Mon Sep 22 12:00:0{index} 2026", pid
                )
                for index, pid in enumerate((101, 201, 301), 1)
            }
            domain.direct_identity = identities[101]
            domain.registered = {
                201: identities[201],
                301: identities[301],
            }
            domain.observed.update(identities.values())

            clock = {"now": 0.0}
            observer_calls = []

            def monotonic():
                return clock["now"]

            def sleep(seconds):
                clock["now"] += seconds

            def slow_observer(argv, **kwargs):
                timeout = kwargs["timeout"]
                observer_calls.append((clock["now"], timeout))
                duration = min(0.12, timeout)
                clock["now"] += duration
                if timeout < 0.12:
                    raise subprocess.TimeoutExpired(argv, timeout)
                pid = int(argv[2])
                if argv[0] == "/usr/bin/pgrep":
                    stdout = f"{pid}\n"
                else:
                    identity = identities[pid]
                    stdout = (
                        f"{identity.pid} {identity.pgid} "
                        f"{identity.os_start_identity}\n"
                    )
                return subprocess.CompletedProcess(argv, 0, stdout, "")

            class ReapedProcess:
                returncode = 0

                def poll(self):
                    return self.returncode

            close_bound = 0.7
            with (
                patch.object(verification.sys, "platform", "linux"),
                patch.object(verification, "_CLOSE_BOUND_SECONDS", close_bound),
                patch.object(verification.time, "monotonic", side_effect=monotonic),
                patch.object(verification.time, "sleep", side_effect=sleep),
                patch.object(
                    verification.subprocess, "run", side_effect=slow_observer
                ),
                patch.object(verification.os, "kill"),
            ):
                receipt = domain.close(ReapedProcess(), forced=True)

            self.assertEqual(receipt.state, "UNCERTAIN")
            self.assertTrue(receipt.observer_errors)
            self.assertLessEqual(clock["now"], close_bound + 1e-9)
            self.assertTrue(observer_calls)
            self.assertTrue(
                all(
                    0 < timeout <= close_bound - started_at + 1e-9
                    for started_at, timeout in observer_calls
                ),
                observer_calls,
            )

    def test_uncertain_cleanup_records_still_live_exact_identity_unresolved(self):
        VerificationExecutionDomain = self._api()
        import claude_agy_teamwork.verification_execution as verification

        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            domain = VerificationExecutionDomain.allocate(repo, unit_id="unresolved-1")
            process = domain.launch(
                [sys.executable, "-c", "import time;time.sleep(30)"],
                cwd=repo,
                env=os.environ.copy(),
            )
            identity = domain.direct_identity
            self.assertIsNotNone(identity)
            assert identity is not None
            try:
                with (
                    patch.object(
                        verification, "_CLOSE_BOUND_SECONDS", 0.2
                    ),
                    patch.object(
                        verification.os,
                        "kill",
                        side_effect=PermissionError("signal denied"),
                    ),
                ):
                    receipt = domain.close(process, forced=True)

                self.assertEqual(receipt.state, "UNCERTAIN")
                self.assertFalse(receipt.quiescent)
                self.assertIn(identity.to_dict(), receipt.unresolved_identities)
                self.assertTrue(
                    any("signal denied" in error for error in receipt.observer_errors)
                )
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=60)


if __name__ == "__main__":
    unittest.main()
