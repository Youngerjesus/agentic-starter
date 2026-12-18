"""Reconcile the independent regression inventory with actual pytest events."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from random import Random
from time import monotonic

import pytest

from scripts.verification.regression_approvals import collection_proof


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _write(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _file(nodeid):
    return nodeid.partition("::")[0]


def _duplicates(ids):
    return sorted(nodeid for nodeid, count in Counter(ids).items() if count > 1)


def _difference(errors, label, expected, actual):
    for direction, delta in (("missing", set(expected) - set(actual)),
                             ("unexpected", set(actual) - set(expected))):
        errors.extend(f"{label}: {direction} {value}" for value in sorted(delta))


def _scope_results(inventory, scopes, population, omitted, skipped, errors):
    by_file = defaultdict(list)
    for nodeid in population:
        by_file[_file(nodeid)].append(nodeid)
    omitted_by_file = defaultdict(list)
    for nodeid in sorted(omitted):
        omitted_by_file[_file(nodeid)].append(nodeid)
    results = {}
    for key in scopes:
        selectors = inventory["scopes"].get(key, [])
        reasons = inventory.get("scope_reasons", {}).get(key, {})
        errors.extend(inventory.get("scope_errors", {}).get(key, []))
        if not selectors:
            available = ", ".join(sorted(inventory["scopes"]))
            errors.append(f"{key}: no scope selectors; specify a known scope or map its tests "
                          f"in config/regression.yaml. Available scopes: {available}")
        matched = set()
        unresolved = []
        omitted_files = {}
        for selector in selectors:
            if "::" in selector and selector in population:
                matched.add(selector)
            elif selector in by_file:
                matched.update(by_file[selector])
            elif selector in omitted_by_file:
                omitted_files[selector] = {
                    "reason": "all collected IDs are approved omissions",
                    "ids": omitted_by_file[selector],
                }
            elif selector not in skipped:
                unresolved.append(selector)
                errors.append(f"{key}: unresolved selector {selector}; update config/regression.yaml")
        results[key] = {
            "selectors": selectors, "reasons": reasons, "matched": sorted(matched),
            "unresolved": sorted(unresolved), "omitted_files": omitted_files,
            "collected_count": len(matched),
            "selected_count": 0, "executed_count": 0, "skipped_count": 0,
            "duration_seconds": 0.0,
        }
    return results


def _select(request, previous, population, scopes, errors):
    mode = request["mode"]
    related = {nodeid for detail in scopes.values() for nodeid in detail["matched"]}
    seed = request["seed"]
    if mode == "targeted":
        targets = request["targets"]
        selected = set()
        for target in targets:
            path, sep, node = target.partition("::")
            path = Path(path).as_posix()
            if sep:
                matches = population & {path + sep + node}
            else:
                matches = {item for item in population if _file(item) == path or _file(item).startswith(path + "/")}
            if not matches:
                errors.append(f"no active test matched --focus {target}")
            selected.update(matches)
        return selected
    if mode == "recheck":
        pending = set(previous.get("failed", [])).union(previous.get("unverified", {}))
        if (
            previous.get("mode") == "recheck"
            and previous.get("selection_valid") is True
            and previous.get("execution_count_complete") is False
        ):
            pending.update(previous.get("selected", []))
        if not pending:
            errors.append("previous run recorded no failed or unverified test IDs to recheck")
        for nodeid in sorted(pending - population):
            errors.append(f"recheck: missing prior failed or unverified ID {nodeid}; review its new path or ID")
        return pending & population

    if mode == "replay":
        if not previous.get("selection_valid"):
            errors.append("previous run has no valid selection to replay")
        _difference(errors, "replay population", previous.get("population", []), population)
        old_scopes = previous.get("scope_results", {})
        _difference(errors, "replay scopes", old_scopes, scopes)
        for key in old_scopes.keys() & scopes.keys():
            _difference(errors, f"replay scope {key}", old_scopes[key]["matched"],
                        scopes[key]["matched"])
            _difference(errors, f"replay scope {key} selectors",
                        old_scopes[key]["selectors"], scopes[key]["selectors"])
        if previous.get("candidate") != request["candidate"]:
            errors.append("replay: candidate content changed")
        mode = previous.get("selection_mode")
        seed = previous.get("seed")
    if mode == "full":
        selected = population
    elif mode in {"fast", "focus"}:
        remaining = sorted(population - related)
        selected = related | set(Random(seed).sample(remaining, (len(remaining) + 9) // 10))
    else:
        errors.append(f"cannot replay selection mode {mode!r}")
        return set()
    if request["mode"] == "replay":
        _difference(errors, "replay selected", previous.get("selected", []), selected)
    return selected


def _sandbox_unavailable():
    # A nested sandbox can be forbidden even when the executable is present.
    if sys.platform != "darwin":
        return "macOS sandbox-exec required"
    try:
        probe = subprocess.run(
            ["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)", "/usr/bin/true"],
            capture_output=True, text=True, errors="replace", check=False,
        )
    except OSError as exc:
        return f"macOS sandbox-exec unavailable: {exc}"
    if probe.returncode:
        return f"macOS sandbox-exec exited {probe.returncode}: {probe.stderr.strip()}"
    return None


def _plutil_unavailable():
    if sys.platform != "darwin" or not os.access("/usr/bin/plutil", os.X_OK):
        return "macOS plutil required"
    return None


def pytest_configure(config):
    known = {mark.partition(":")[0].strip() for mark in config.getini("markers")}
    for name, tool in (("requires_macos_sandbox", "sandbox-exec"), ("requires_macos_plutil", "plutil")):
        if name not in known:
            config.addinivalue_line("markers", f"{name}: exercises real macOS {tool}")
    try:
        path = Path(os.environ["VERIFY_REGRESSION_REQUEST"])
        request = _read(path)
        files = request["inventory"]["files"]
        mode = request["mode"]
        if mode not in {"full", "fast", "focus", "replay", "recheck", "targeted"}:
            raise ValueError(f"unknown mode {mode!r}")
        if (mode in {"replay", "recheck"}) != bool(request["previous"]):
            raise ValueError(f"incompatible previous run for {mode}")
        previous = _read(request["previous"]) if request["previous"] else {}
        config.args = [str(config.rootpath / filename) for filename in files]
        config.pluginmanager.register(RegressionRun(config, path.parent, request, previous))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise pytest.UsageError(f"regression request: {exc}") from exc


class RegressionRun:
    def __init__(self, config, directory, request, previous):
        self.directory = directory
        self.request = request
        self.previous = previous
        self.inventory = request["inventory"]
        self.worker = getattr(config, "workerinput", {}).get("workerid")
        self.distributed = bool(config.getoption("numprocesses", default=0))
        self.started = monotonic()
        self.execution_start = None
        self.raw = []
        self.pending_ids = {}
        self.started_files = []
        self.checked_files = False
        self.collection_skipped = {}
        self.collection_errors = []
        self.own_deselection = None
        self.phase_reports = defaultdict(dict)
        self.durations = defaultdict(float)
        self.failures = []
        self.failed_phase_workers = set()
        self.worker_test_failures = []
        self.expected_workers = 0
        self.worker_count = 0
        self.result = {
            key: request[key] for key in ("mode", "scopes", "seed", "candidate", "previous")
        }
        selection_mode = request["mode"]
        if selection_mode == "replay":
            self.result["scopes"] = previous.get("scopes", [])
            self.result["seed"] = previous.get("seed")
            selection_mode = previous.get("selection_mode")
        self.result.update(
            population=[], selected=[], failed=[], errors=[], executed=[], skipped={}, unverified={},
            scope_results={}, collection_skipped={}, collection_files=[], collection_seconds=0.0,
            execution_seconds=0.0, elapsed_seconds=0.0, selection_mode=selection_mode,
            selection_valid=False, execution_count_complete=False, status="running", approval_collections={},
        )

    def _save(self):
        _write(self.directory / "result.json", self.result)

    def pytest_sessionstart(self, session):
        if self.worker is None:
            self._save()
        self.collection_errors.extend(self.inventory.get("errors", []))
        self.collection_errors.extend(
            f"duplicate inventory file: {path}" for path in _duplicates(self.inventory["files"])
        )
        self.collection_errors.extend(
            f"inventory file missing at collection: {path}"
            for path in self.inventory["files"] if not (session.config.rootpath / path).is_file()
        )
        if not self.inventory["files"]:
            self.collection_errors.append("empty pytest file inventory")

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_setupnodes(self, specs):
        self.expected_workers = len(specs)

    def pytest_collectstart(self, collector):
        if isinstance(collector, pytest.File):
            self.started_files.append(collector.nodeid)

    def pytest_itemcollected(self, item):
        self.raw.append(item.nodeid)

    def pytest_deselected(self, items):
        if items is not self.own_deselection:
            self.collection_errors.extend(f"unexpected deselection: {item.nodeid}" for item in items)

    def pytest_collectreport(self, report):
        if report.failed:
            self.collection_errors.append(f"collection error {report.nodeid}: {report.longrepr}")
        elif report.skipped:
            self.collection_skipped[report.nodeid] = self._reason(report)

    @staticmethod
    def _reason(report):
        if isinstance(report.longrepr, tuple):
            return str(report.longrepr[-1])
        return str(report.longrepr or getattr(report, "wasxfail", ""))

    def _check_file_collection(self):
        self.checked_files = True
        errors = self.collection_errors
        files = set(self.inventory["files"])
        observed = {_file(nodeid) for nodeid in self.raw} | set(self.collection_skipped)
        _difference(errors, "file collection started", files, self.started_files)
        errors.extend(f"duplicate file collection: {path}" for path in _duplicates(self.started_files))
        for path in sorted(set(self.started_files) - observed):
            errors.append(f"collected file yielded no tests or module skip: {path}")
        for path in sorted(observed - files):
            errors.append(f"unexpected collected file: {path}")

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_collection_modifyitems(self, config, items):
        # Let pytest and all other plugins order/filter first. Only this inventory may
        # remove tests. Keep the remaining order (including fast_test_io's heavy-first sort).
        yield
        errors = self.collection_errors
        found = [item.nodeid for item in items]
        _difference(errors, "collection before selection", self.raw, found)
        for nodeid in _duplicates(self.raw) + _duplicates(found):
            errors.append(f"duplicate collected ID: {nodeid}")

        self._check_file_collection()
        for group, report in self.inventory.get("approvals", {}).items():
            if report["effective"] == "excluded":
                continue
            paths = set(report["source_files"])
            actual = sorted(nodeid for nodeid in self.raw if _file(nodeid) in paths)
            _difference(errors, f"approval {group} source_ids", report["source_ids"], actual)
            if report["state"] == "pending":
                self.pending_ids[group] = actual
        omitted = set(self.inventory.get("omit_ids", []))
        for nodeid in sorted(omitted - set(self.raw)):
            errors.append(f"approved omitted ID missing from collection: {nodeid}")
        population = set(self.raw) - omitted
        for nodeid in sorted(set(self.inventory.get("required_ids", [])) - population):
            errors.append(f"required migration ID missing from population: {nodeid}")
        if not population:
            errors.append("empty test population")

        scopes = self.result["scopes"]
        mode = self.result["selection_mode"]
        if mode == "focus" and not scopes:
            errors.append("focus requires at least one scope")
        if mode != "focus" and scopes:
            errors.append(f"scopes are incompatible with selection mode {mode!r}")
        details = _scope_results(self.inventory, scopes, population, omitted & set(self.raw),
                                 self.collection_skipped, errors)
        selected = _select(self.request, self.previous, population, details, errors)
        if errors:
            selected = set()
        for detail in details.values():
            detail["selected_count"] = len(selected.intersection(detail["matched"]))
        self.result.update(population=sorted(population), selected=sorted(selected), scope_results=details)

        deselected = [item for item in items if item.nodeid not in selected]
        items[:] = [item for item in items if item.nodeid in selected]
        for marker, probe in (("requires_macos_sandbox", _sandbox_unavailable),
                              ("requires_macos_plutil", _plutil_unavailable)):
            native = [item for item in items if item.get_closest_marker(marker)]
            if native and (reason := probe()):
                for item in native:
                    item.add_marker(pytest.mark.skipif(True, reason=reason), append=False)
        if deselected:
            self.own_deselection = deselected
            try:
                config.hook.pytest_deselected(items=deselected)
            finally:
                self.own_deselection = None

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_collection_finish(self, session):
        self._finish_collection(session)
        yield

    def _finish_collection(self, session):
        if not self.checked_files:
            self._check_file_collection()
        actual = [item.nodeid for item in session.items]
        _difference(self.collection_errors, "collection after selection", self.result["selected"], actual)
        self.collection_errors.extend(f"duplicate selected ID: {nodeid}" for nodeid in _duplicates(actual))
        if not self.result["population"]:
            self.collection_errors.append("empty test population")
        self.result.update(
            selection_valid=not self.collection_errors and bool(actual),
            collection_skipped=self.collection_skipped,
            collection_files=sorted(self.started_files),
            errors=sorted(set(self.collection_errors)),
            collection_seconds=monotonic() - self.started,
        )
        if self.worker:
            _write(self.directory / f"collection-{self.worker}.json", {**self.result, "pending_ids": self.pending_ids})
        else:
            self.execution_start = monotonic()
            self._save()

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(self, node, ids):
        worker = node.gateway.id
        witness = _read(self.directory / f"collection-{worker}.json")
        self.worker_count += 1
        self.collection_errors.extend(witness["errors"])
        _difference(self.collection_errors, f"{worker} reported selection", witness["selected"], ids)
        if _duplicates(ids):
            self.collection_errors.append(f"{worker} reported duplicate selected IDs: {_duplicates(ids)}")
        evidence = ("population", "selected", "scope_results", "collection_skipped", "collection_files")
        if self.worker_count == 1:
            self.result.update({key: witness[key] for key in evidence})
            self.pending_ids = witness["pending_ids"]
        else:
            if self.pending_ids != witness["pending_ids"]:
                self.collection_errors.append(f"{worker} pending approval IDs differ from the first worker")
            for key in ("population", "selected", "collection_files"):
                _difference(self.collection_errors, f"{worker} {key}", self.result[key], witness[key])
            for key in ("scope_results", "collection_skipped"):
                if self.result[key] != witness[key]:
                    self.collection_errors.append(f"{worker} {key} differs from the first worker")
        self.result.update(
            selection_valid=not self.collection_errors and self.worker_count == self.expected_workers
            and bool(self.result["selected"]),
            errors=sorted(set(self.collection_errors)),
            collection_seconds=monotonic() - self.started,
        )
        self.execution_start = monotonic()
        self._save()
        if self.collection_errors:
            raise pytest.UsageError("\n".join(self.result["errors"]))

    @pytest.hookimpl(optionalhook=True)
    def pytest_testnodedown(self, node, error):
        worker = node.gateway.id
        if error:
            self.collection_errors.append(f"worker {worker} exited: {error}")
        elif (status := node.workeroutput["exitstatus"]) != pytest.ExitCode.OK:
            message = f"worker {worker} exited with status {status}"
            if status == pytest.ExitCode.TESTS_FAILED and worker in self.failed_phase_workers:
                self.worker_test_failures.append(message)
            else:
                self.collection_errors.append(message)

    def pytest_internalerror(self, excrepr):
        self.collection_errors.append(f"pytest internal error: {excrepr}")

    def pytest_keyboard_interrupt(self, excinfo):
        self.collection_errors.append(f"pytest interrupted: {excinfo.value}")

    def _record_phase(self, journal, report, reason):
        record = {"id": report.nodeid, "phase": report.when, "reason": reason}
        with (self.directory / journal).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=True) + "\n")
        return record

    @staticmethod
    def _native(report):
        return "requires_macos_sandbox" in report.keywords or "requires_macos_plutil" in report.keywords

    @pytest.hookimpl(wrapper=True, trylast=True)
    def pytest_runtest_makereport(self, item, call):
        # Observe the original skip before 003's outer wrapper turns it into
        # a failure. A string on the report also travels to the xdist controller.
        report = yield
        if report.skipped and self._native(report):
            report.regression_native_skip = self._reason(report)
        return report

    def pytest_runtest_logreport(self, report):
        if self.worker is not None:
            return
        nodeid = report.nodeid
        phases = self.phase_reports[nodeid]
        if report.when in phases:
            self.collection_errors.append(f"duplicate {report.when} report: {nodeid}")
        native_reason = getattr(report, "regression_native_skip", None)
        phases[report.when] = "skipped" if native_reason is not None else report.outcome
        self.durations[nodeid] += getattr(report, "duration", 0.0)
        if (report.skipped or native_reason is not None) and nodeid not in self.result["unverified"]:
            reason = native_reason if native_reason is not None else self._reason(report)
            # Keep the first missing observation per ID even if cleanup skips too.
            self.result["skipped"][nodeid] = reason
            if native_reason is not None or self._native(report) or self.request["mode"] == "recheck":
                self.result["unverified"][nodeid] = reason
                self._record_phase("unverified.jsonl", report, reason)
        if report.failed:
            if report.when in {"setup", "call", "teardown"} and hasattr(report, "node"):
                self.failed_phase_workers.add(report.node.gateway.id)
            self.failures.append(self._record_phase("failures.jsonl", report, str(report.longrepr)))

    @pytest.hookimpl(wrapper=True, tryfirst=True)
    def pytest_sessionfinish(self, session, exitstatus):
        yield
        if self.worker is not None:
            return
        errors = self.collection_errors
        selected = set(self.result["selected"])
        _difference(errors, "test result", selected, self.phase_reports)
        executed = set()
        for nodeid, phases in self.phase_reports.items():
            expected = {"setup", "teardown"}
            if phases.get("setup") == "passed":
                expected.add("call")
            for phase in sorted(expected - phases.keys()):
                errors.append(f"missing {phase} report: {nodeid}")
            for phase in sorted(phases.keys() - expected):
                errors.append(f"unexpected {phase} report: {nodeid}")
            if phases.get("call") in {"passed", "failed"}:
                executed.add(nodeid)
        if self.distributed and self.worker_count < self.expected_workers:
            errors.append(f"worker collections missing: {self.worker_count}/{self.expected_workers}")
        # Interrupt hooks, worker errors and missing phase reports are recorded
        # before count diagnostics. A later session hook can rewrite the exit code.
        complete = (self.result["selection_valid"] and not errors
                    and exitstatus in (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED))
        if complete and not executed:
            errors.append("no selected test completed a non-skipped call phase")
        if self.request["mode"] == "recheck":
            unchecked = (selected - executed) | (selected & self.result["skipped"].keys())
            errors.extend(f"recheck: prior failed ID still unverified: {nodeid}"
                          for nodeid in sorted(unchecked))
        related = set()
        for key, detail in self.result["scope_results"].items():
            related.update(detail["matched"])
            detail["executed_count"] = len(executed.intersection(detail["matched"])) if complete else None
            detail["skipped_count"] = len(self.result["skipped"].keys() & set(detail["matched"]))
            detail["unverified_count"] = len(self.result["unverified"].keys() & set(detail["matched"]))
            detail["allowed_skipped_count"] = detail["skipped_count"] - detail["unverified_count"]
            detail["duration_seconds"] = sum(self.durations.get(nodeid, 0.0)
                                             for nodeid in detail["matched"])
            if detail["executed_count"] == 0:
                errors.append(f"{key}: zero tests executed")
        # A failing obsolete assertion is still evidence of what pytest collected.
        # Do not publish proof for interrupted, incomplete or inconsistent reports.
        calls_failed = bool(self.failures) and all(f["phase"] == "call" for f in self.failures)
        normal_exit = exitstatus == pytest.ExitCode.OK and not self.failures
        test_failure = exitstatus == pytest.ExitCode.TESTS_FAILED and calls_failed
        if (normal_exit or test_failure) and not errors and self.result["selection_valid"]:
            for group, ids in self.pending_ids.items():
                report = self.inventory["approvals"][group]
                self.result["approval_collections"][group] = collection_proof(
                    group, report["source_hashes"], report["shared_inputs"], ids,
                )
        for nodeid, reason in self.result["unverified"].items():
            errors.append(f"unverified {nodeid}: {reason}")
        errors.extend(self.worker_test_failures)
        if exitstatus != pytest.ExitCode.OK:
            errors.append(f"pytest exited with status {int(exitstatus)}")
        elif errors or self.failures or not self.result["selection_valid"]:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
        ended = monotonic()
        self.result.update(
            executed=sorted(executed),
            related_count=len(related),
            execution_count_complete=complete,
            related_executed_count=len(executed & related) if complete else None,
            test_duration_seconds=dict(self.durations),
            failed=sorted({failure["id"] for failure in self.failures}),
            failures=self.failures,
            errors=sorted(set(errors)),
            exitstatus=int(session.exitstatus),
            status="passed" if session.exitstatus == pytest.ExitCode.OK else "failed",
            elapsed_seconds=ended - self.started,
            execution_seconds=ended - self.execution_start if self.execution_start else 0.0,
            workers=self.expected_workers or 1,
        )
        self._save()

    def pytest_terminal_summary(self, terminalreporter):
        if self.result["errors"]:
            terminalreporter.section("regression verification")
            for error in self.result["errors"]:
                terminalreporter.write_line(error)
