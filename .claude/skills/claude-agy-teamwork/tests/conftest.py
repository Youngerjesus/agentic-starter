from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.pop("CLAUDE_AGY_PROVIDER_CONTEXT", None)


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
if str(SKILL_ROOT) not in sys.path:
    sys.path.insert(0, str(SKILL_ROOT))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

collect_ignore = ["fixtures"]


import pytest


@pytest.fixture
def semantic_process_observer(monkeypatch, request):
    """Keep fake-provider semantics independent of host-wide process scans."""
    from tests.execution_unit_fixtures import DirectProcessObserver
    from claude_agy_teamwork import execution_unit, provider_runtime

    observer = DirectProcessObserver()
    supervisor_type = execution_unit.ExecutionUnitSupervisor
    handoff_check = execution_unit.assert_provider_handoff_quiescent

    class DirectChildSupervisor(supervisor_type):
        def __init__(self, **kwargs):
            super().__init__(
                **kwargs, observer=observer,
                clock=observer.clock, sleeper=observer.sleep,
            )

        def attach_direct_parent(self, process):
            observer.bind(process, self.quarantine_path)
            return super().attach_direct_parent(process)

    def check_handoff(*args, **kwargs):
        return handoff_check(*args, **kwargs, observer=observer)

    monkeypatch.setattr(provider_runtime, "ExecutionUnitSupervisor", DirectChildSupervisor)
    monkeypatch.setattr(execution_unit, "assert_provider_handoff_quiescent", check_handoff)
    return observer


@pytest.fixture
def owned_process_inventory(monkeypatch):
    """Scope host-wide provider inventories to the processes an offline test owns.

    Handoff and abandonment quiescence take a full host snapshot that fails closed
    on any same-user process whose CWD the kernel withholds, or when ``ps`` misses
    its deadline. Under concurrent suites and xdist workers that outcome depends on
    unrelated host load, not on the recovery semantics these tests check. Tests
    using this fixture launch no provider process, so the inventory they own is
    empty; real host scans stay covered by test_execution_unit and
    test_handoff_quiescence.
    """
    from claude_agy_teamwork import execution_unit

    monkeypatch.setattr(
        execution_unit.PosixProcessObserver, "snapshot", lambda self, *, deadline=None: (),
    )


@pytest.fixture
def real_static_analysis():
    """Opt in to the actual static subprocess boundary for dedicated integration tests."""


@pytest.fixture(autouse=True)
def isolate_static_analysis_external_boundary(monkeypatch, request):
    """Unrelated lifecycle tests substitute tools explicitly, never in production."""
    if 'real_static_analysis' in request.fixturenames:
        return
    import json
    from claude_agy_teamwork import engine_review

    def substituted_report(project_root, scopes, *, output_path=None):
        report = {
            'execution_status': 'incomplete',
            'project_root': str(project_root),
            'requested_scopes': list(scopes),
            'diagnostics': [],
            'limitations': ['External static analysis boundary substituted by the test fixture; actual tools not run.'],
            'review_disposition': 'not_assessed',
            'source_modified': False,
        }
        if output_path is not None:
            output_path.write_text(json.dumps(report), encoding='utf-8')
        return report

    monkeypatch.setattr(engine_review, 'run_quality_report', substituted_report)
