#!/usr/bin/env python3
from __future__ import annotations

from pathlib import Path
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[4]
SKILL_DIR = ROOT / ".codex" / "skills" / "systematic-debugging"
CONTRACT_PATH = SKILL_DIR / "references" / "orchestration-contract.toml"
CONFIG_PATH = ROOT / ".codex" / "config.toml"


def load_toml(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def first_block(contract: dict, state: dict[str, object]) -> tuple[str, str] | None:
    for stage in sorted(contract["stages"], key=lambda item: item["sequence"]):
        for requirement in stage.get("requirements", []):
            if state.get(requirement["field"]) not in requirement["allowed"]:
                return stage["id"], requirement["block_outcome"]
    return None


def evaluate_flow(
    contract: dict, state: dict[str, object]
) -> tuple[str, dict[str, str], dict[str, object]]:
    stages = sorted(contract["stages"], key=lambda item: item["sequence"])
    stage_states = {stage["id"]: "not-started" for stage in stages}
    terminalization = contract["terminalization"]
    return_stage = terminalization["return_stage"]
    terminal_status = "success"
    for stage in stages:
        if stage["id"] == return_stage:
            continue
        stage_states[stage["id"]] = "in-progress"
        for requirement in stage.get("requirements", []):
            value = state.get(
                requirement["field"], terminalization["missing_input_value"]
            )
            if value in requirement["allowed"]:
                continue
            transition = next(
                item
                for item in terminalization["transitions"]
                if item["boundary"] == stage["id"]
                and item["field"] == requirement["field"]
                and value in item["values"]
            )
            stage_states[stage["id"]] = "blocked"
            terminal_status = transition["terminal_status"]
            break
        if terminal_status != "success":
            break
        stage_states[stage["id"]] = "completed"
    fields = state.get("packet_fields", default_packet_fields(state))
    assert isinstance(fields, dict)
    packet = construct_return_packet(
        contract, terminal_status, fields, stage_states=stage_states
    )
    if validate_return_packet(
        contract, packet, terminal_status, stage_states=stage_states
    ) == "valid":
        stage_states[return_stage] = "completed"
    return terminal_status, stage_states, packet


def default_packet_fields(state: dict[str, object]) -> dict[str, object]:
    return {
        "symptom": "observed debugging symptom",
        "expected": "expected debugging behavior",
        "reproduction-status": str(state.get("reproduction_status", "missing")),
        "evidence-inventory": ["material evidence inventory"],
        "parent-revalidation": ["parent revalidation evidence"],
        "hypothesis-space": ["bounded causal hypothesis"],
        "causal-synthesis": ["direct-to-deeper causal chain"],
        "causal-review-verdict": str(state.get("causal_review_verdict", "missing")),
        "root-cause-gate": str(state.get("root_cause_gate", "missing")),
        "mutation-authority-status": str(
            state.get("mutation_authorization_validation", "missing")
        ),
        "fix-result": str(state.get("fix_record_validation", "missing")),
        "verifier-verdict": str(state.get("verifier_handoff_validation", "missing")),
        "remaining-gaps": ["none"],
    }


def construct_return_packet(
    contract: dict,
    terminal_status: str,
    fields: dict[str, object],
    *,
    stage_states: dict[str, str] | None = None,
) -> dict[str, object]:
    packet_contract = contract["return_packet"]
    packet = dict(fields)
    packet[packet_contract["terminal_status_field"]] = terminal_status
    if stage_states is not None:
        for field, stage in packet_contract["stage_fields"].items():
            if stage_states[stage] != "not-started":
                continue
            if (
                terminal_status == "architecture-brake"
                and field in packet_contract["architecture_brake_not_applicable_fields"]
            ):
                packet[field] = "not-applicable"
            else:
                packet[field] = "not-started"
    return packet


def validate_return_packet(
    contract: dict,
    packet: object,
    expected_terminal_status: str,
    *,
    stage_states: dict[str, str] | None = None,
) -> str:
    if not isinstance(packet, dict):
        return "invalid:packet-required"
    packet_contract = contract["return_packet"]
    if any(field not in packet for field in packet_contract["required_fields"]):
        return "invalid:incomplete-packet"
    if not packet_contract["null_allowed"] and any(
        packet[field] is None for field in packet_contract["required_fields"]
    ):
        return "invalid:null-field"
    terminal_field = packet_contract["terminal_status_field"]
    terminal_status = packet[terminal_field]
    if terminal_status not in contract["terminalization"]["terminal_status_enum"]:
        return "invalid:terminal-status"
    if terminal_status != expected_terminal_status:
        return "invalid:terminal-status-mismatch"
    sentinels = set(packet_contract["sentinel_values"])
    if stage_states is not None:
        for field, stage in packet_contract["stage_fields"].items():
            value = packet[field]
            if stage_states[stage] == "not-started":
                expected_sentinel = (
                    "not-applicable"
                    if terminal_status == "architecture-brake"
                    and field
                    in packet_contract["architecture_brake_not_applicable_fields"]
                    else "not-started"
                )
                if value != expected_sentinel:
                    return "invalid:stage-sentinel"
            elif isinstance(value, str) and value in sentinels:
                return "invalid:unexpected-sentinel"
    for field, kind in packet_contract["field_kinds"].items():
        value = packet[field]
        if kind == "terminal-status-enum":
            valid_kind = value in contract["terminalization"]["terminal_status_enum"]
        elif kind == "non-empty-string":
            valid_kind = isinstance(value, str) and bool(value.strip())
        elif kind == "list-of-nonempty-string":
            valid_kind = matches_contract_type(value, kind)
        elif kind == "stage-string-or-sentinel":
            valid_kind = value in sentinels or (
                isinstance(value, str) and bool(value.strip())
            )
        elif kind == "stage-list-or-sentinel":
            valid_kind = value in sentinels if isinstance(value, str) else matches_contract_type(
                value, "list-of-nonempty-string"
            )
        else:
            raise AssertionError(f"unsupported packet field kind {kind}")
        if not valid_kind:
            return "invalid:field-kind"
    return "valid"


def validate_authorization(
    schema: dict, authorization: object, context: dict[str, object]
) -> str:
    if not isinstance(authorization, dict):
        return "invalid:record-required"
    for field in schema["required_fields"]:
        if field not in authorization:
            return "invalid:missing-field"
    if any(
        field not in context or not matches_contract_type(context[field], expected_type)
        for field, expected_type in schema["context_types"].items()
    ):
        return "invalid:context-type"
    if any(
        not matches_contract_type(authorization[field], expected_type)
        for field, expected_type in schema["field_types"].items()
    ):
        return "invalid:authorization-type"
    for field in schema["non_empty_fields"]:
        if not authorization[field]:
            return "invalid:empty-field"
    if authorization[schema["approval_field"]] not in schema["approval_allowed"]:
        return "invalid:approval-state"
    if authorization[schema["freshness_field"]] not in schema["freshness_allowed"]:
        return "invalid:stale"
    for binding in schema["bindings"]:
        if authorization[binding["record_field"]] != context[binding["context_field"]]:
            return f"invalid:{binding['mismatch_outcome']}"
    if not set(context["requested_behaviors"]).issubset(
        authorization[schema["behavior_scope_field"]]
    ):
        return "invalid:behavior-out-of-scope"
    if not set(context["requested_files"]).issubset(
        authorization[schema["file_scope_field"]]
    ):
        return "invalid:file-out-of-scope"
    return "valid"


def matches_contract_type(value: object, expected_type: str) -> bool:
    if expected_type == "non-empty-string":
        return isinstance(value, str) and bool(value.strip())
    if expected_type == "integer-not-bool":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "list-of-nonempty-string":
        return (
            isinstance(value, list)
            and bool(value)
            and all(isinstance(item, str) and bool(item.strip()) for item in value)
        )
    if expected_type == "exact-true":
        return value is True
    if expected_type == "boolean":
        return isinstance(value, bool)
    raise AssertionError(f"unsupported contract type {expected_type}")


def validate_typed_record(schema: dict, record: object) -> str:
    if not isinstance(record, dict):
        return "invalid:record-required"
    for field in schema["required_fields"]:
        if field not in record:
            return "invalid:missing-field"
    for field in schema["non_empty_fields"]:
        if not record[field]:
            return "invalid:empty-evidence"
    for field, expected_type in schema["field_types"].items():
        value = record[field]
        if not matches_contract_type(value, expected_type):
            return "invalid:type"
    if record[schema["status_field"]] not in schema["status_allowed"]:
        return "invalid:status"
    if record[schema["producer_field"]] != schema["producer_value"]:
        return "invalid:producer"
    return "valid"


def aggregate_evidence_health(schema: dict, items: object) -> str:
    if not isinstance(items, list) or not items:
        return "missing"
    for item in items:
        if not isinstance(item, dict):
            return "unsourced"
        if any(not item.get(field) for field in schema["required_fields"]):
            return "unsourced"
        health = item["health"]
        if health not in schema["health_enum"]:
            return "unsourced"
        freshness = item["freshness"]
        if freshness not in schema["freshness_enum"]:
            return "unsourced"
        if health == schema["success_health"] and freshness != schema["success_freshness"]:
            return "stale"
        if health != schema["success_health"]:
            return health
    return schema["success_health"]


def validate_fix_verifier_handoff(
    contract: dict, fix_record: object, verifier_record: object
) -> str:
    records = contract["records"]
    fix_status = validate_typed_record(records["fix_result"], fix_record)
    if fix_status != "valid":
        return f"invalid:fix:{fix_status.removeprefix('invalid:')}"
    assert isinstance(fix_record, dict)
    if fix_record[records["fix_result"]["status_field"]] != "passed":
        return "invalid:fix:not-passed"
    verifier_status = validate_typed_record(records["verifier_result"], verifier_record)
    if verifier_status != "valid":
        return f"invalid:verifier:{verifier_status.removeprefix('invalid:')}"
    invariant = contract["invariants"]["fix_verifier_handoff"]
    assert isinstance(verifier_record, dict)
    if fix_record[invariant["fix_identity_field"]] == verifier_record[
        invariant["verifier_identity_field"]
    ]:
        return "invalid:non-independent-identities"
    if fix_record[invariant["produced_handoff_field"]] != verifier_record[
        invariant["consumed_handoff_field"]
    ]:
        return "invalid:handoff-mismatch"
    return f"valid-{verifier_record['verdict'].lower()}"


class HierarchicalDebuggingContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.contract = load_toml(CONTRACT_PATH)
        cls.config = load_toml(CONFIG_PATH)

    def test_investigation_availability_does_not_require_all_roles(self) -> None:
        # Structural contract check only; prompt behavior needs independent review.
        scaling = self.contract["investigation_scaling"]
        self.assertEqual(scaling["child_roles_policy"], "eligible-not-required")
        self.assertEqual(scaling["coverage_owner"], "debug-parent-orchestrator")
        self.assertEqual(
            scaling["coverage_policy"],
            "all-causal-gate-lenses-via-parent-or-selected-children",
        )
        self.assertEqual(
            scaling["expansion_policy"],
            "named-unresolved-question-with-finite-task-sized-bound",
        )
        self.assertEqual(scaling["reuse_policy"], "reuse-relevant-child-before-adding-another")
        self.assertEqual(scaling["stop_policy"], "resolved-or-no-new-evidence-or-bound-exhausted")
        eligible = self.contract["stages"][0]["child_roles"]
        for role in eligible:
            self.assertEqual(self.contract["roles"][role]["filesystem"], "read-only")
        for route in ("trivial", "standard"):
            self.assertFalse(self.contract["routing"][route]["hierarchical"])

    def test_complex_route_has_exactly_one_task_scoped_parent(self) -> None:
        topology = self.contract["topology"]
        self.assertEqual(topology["session_root_role"], "codex-session-root")
        self.assertEqual(topology["parent_role"], "debug-parent-orchestrator")
        self.assertEqual(topology["complex_parent_count"], 1)
        self.assertLessEqual(topology["required_max_depth"], self.config["agents"]["max_depth"])

        routing = self.contract["routing"]
        self.assertFalse(routing["trivial"]["hierarchical"])
        self.assertFalse(routing["standard"]["hierarchical"])
        self.assertTrue(routing["complex"]["hierarchical"])
        self.assertTrue(routing["architecture_brake"]["hierarchical"])
        self.assertTrue(routing["explicit_multi_agent"]["hierarchical"])
        self.assertEqual(routing["complex"]["entry_role"], topology["parent_role"])
        self.assertEqual(
            routing["architecture_brake"]["entry_role"], topology["parent_role"]
        )
        self.assertEqual(
            routing["explicit_multi_agent"]["entry_role"], topology["parent_role"]
        )

    def test_roles_are_registered_with_typed_permissions(self) -> None:
        registered = self.config["agents"]
        roles = self.contract["roles"]
        expected_permissions = {
            "debug-parent-orchestrator": "read-only",
            "debug-causal-synthesis-reviewer": "read-only",
            "debug-fix-worker": "workspace-write",
            "debug-verifier": "read-only",
        }
        for role_id, permission in expected_permissions.items():
            with self.subTest(role=role_id):
                role = roles[role_id]
                self.assertEqual(role["filesystem"], permission)
                registration = registered[role_id]
                agent_path = ROOT / ".codex" / registration["config_file"]
                agent = load_toml(agent_path)
                self.assertEqual(agent["sandbox_mode"], permission)

        investigation_roles = self.contract["stages"][0]["child_roles"]
        for role_id in investigation_roles:
            with self.subTest(investigation_role=role_id):
                registration = registered[role_id]
                agent_path = ROOT / ".codex" / registration["config_file"]
                agent = load_toml(agent_path)
                self.assertEqual(roles[role_id]["filesystem"], "read-only")
                self.assertEqual(agent["sandbox_mode"], "read-only")

        reviewer = load_toml(
            ROOT / ".codex" / registered["debug-causal-synthesis-reviewer"]["config_file"]
        )
        self.assertEqual(reviewer["model"], "gpt-6.3-astra")
        self.assertEqual(reviewer["model_reasoning_effort"], "high")
        writers = sorted(
            role_id
            for role_id, role in roles.items()
            if role["filesystem"] == "workspace-write"
        )
        self.assertEqual(writers, ["debug-fix-worker"])

    def test_parent_is_the_only_task_local_spawner_by_instruction_policy(self) -> None:
        roles = self.contract["roles"]
        registered = self.config["agents"]
        parent_id = self.contract["topology"]["parent_role"]
        self.assertEqual(roles[parent_id]["spawn_policy"], "sole-task-local-spawner")
        self.assertEqual(roles[parent_id]["enforcement"], "instruction")
        self.assertNotIn("can_spawn", roles[parent_id])
        for role_id, role in roles.items():
            if role_id == parent_id:
                continue
            with self.subTest(role=role_id):
                self.assertEqual(role["spawn_policy"], "must-not-spawn")
                self.assertEqual(role["enforcement"], "instruction")
                self.assertNotIn("can_spawn", role)
                self.assertIn(role_id, registered)

    def test_happy_path_is_strictly_ordered_and_passes(self) -> None:
        expected_order = [
            "investigation",
            "parent_synthesis",
            "causal_review",
            "root_cause_claim_gate",
            "mutation_authority_check",
            "fix_worker",
            "independent_verifier",
            "parent_return_packet",
        ]
        ordered = [
            stage["id"]
            for stage in sorted(self.contract["stages"], key=lambda item: item["sequence"])
        ]
        self.assertEqual(ordered, expected_order)
        predecessors = [stage["predecessor"] for stage in self.contract["stages"]]
        self.assertEqual(predecessors, [""] + expected_order[:-1])
        self.assertTrue(self.contract["stages"][0]["parallel_children"])

        state = {
            "reproduction_status": "reproduced",
            "evidence_aggregate_status": "usable",
            "parent_revalidation_status": "passed",
            "contradiction_status": "resolved",
            "causal_review_verdict": "no_material_objection",
            "root_cause_gate": "passed",
            "mutation_authorization_validation": "valid",
            "fix_record_validation": "valid-passed",
            "verifier_handoff_validation": "valid-pass",
        }
        self.assertIsNone(first_block(self.contract, state))

    def test_fail_closed_scenarios_stop_at_the_expected_boundary(self) -> None:
        happy = {
            "reproduction_status": "reproduced",
            "evidence_aggregate_status": "usable",
            "parent_revalidation_status": "passed",
            "contradiction_status": "resolved",
            "causal_review_verdict": "no_material_objection",
            "root_cause_gate": "passed",
            "mutation_authorization_validation": "valid",
            "fix_record_validation": "valid-passed",
            "verifier_handoff_validation": "valid-pass",
        }
        scenarios = {
            "missing evidence": (
                {"evidence_aggregate_status": "missing"},
                ("investigation", "blocked:evidence-unusable"),
            ),
            "contradictory evidence": (
                {"contradiction_status": "unresolved"},
                ("parent_synthesis", "blocked:contradictory-evidence"),
            ),
            "causal review rejection": (
                {"causal_review_verdict": "material_objection"},
                ("causal_review", "blocked:causal-review-rejected"),
            ),
            "absent mutation approval": (
                {"mutation_authorization_validation": "invalid:missing-field"},
                ("mutation_authority_check", "blocked:mutation-not-authorized"),
            ),
            "fix failure": (
                {"fix_record_validation": "valid-failed"},
                ("fix_worker", "blocked:fix-failed"),
            ),
            "verifier failure": (
                {"verifier_handoff_validation": "valid-fail"},
                ("independent_verifier", "blocked:verification-failed"),
            ),
            "non-reproducing issue": (
                {"reproduction_status": "not_reproduced"},
                ("investigation", "blocked:non-reproducing"),
            ),
        }
        for name, (changes, expected) in scenarios.items():
            with self.subTest(name=name):
                state = happy | changes
                self.assertEqual(first_block(self.contract, state), expected)

    def test_every_terminal_outcome_returns_packet_and_skips_downstream_work(self) -> None:
        happy = {
            "reproduction_status": "reproduced",
            "evidence_aggregate_status": "usable",
            "parent_revalidation_status": "passed",
            "contradiction_status": "resolved",
            "causal_review_verdict": "no_material_objection",
            "root_cause_gate": "passed",
            "mutation_authorization_validation": "valid",
            "fix_record_validation": "valid-passed",
            "verifier_handoff_validation": "valid-pass",
        }
        terminalization = self.contract["terminalization"]
        self.assertEqual(terminalization["packet_policy"], "complete-required-fields")
        self.assertEqual(terminalization["downstream_stage_state"], "not-started")
        self.assertIn("terminal-status", self.contract["return_packet"]["required_fields"])
        self.assertEqual(
            terminalization["terminal_status_enum"],
            ["success", "blocked", "inconclusive", "non-reproducing", "architecture-brake"],
        )
        scenarios = {
            "success": ({}, "success", None),
            "non-reproducing": (
                {"reproduction_status": "not_reproduced"},
                "non-reproducing",
                "investigation",
            ),
            "blocked": (
                {"evidence_aggregate_status": "missing"},
                "blocked",
                "investigation",
            ),
            "inconclusive": (
                {"causal_review_verdict": "inconclusive"},
                "inconclusive",
                "causal_review",
            ),
            "architecture-brake": (
                {"root_cause_gate": "architecture-brake"},
                "architecture-brake",
                "root_cause_claim_gate",
            ),
        }
        ordered_ids = [stage["id"] for stage in self.contract["stages"]]
        for name, (changes, expected_status, blocked_stage) in scenarios.items():
            with self.subTest(name=name):
                status, stage_states, packet = evaluate_flow(self.contract, happy | changes)
                self.assertEqual(status, expected_status)
                self.assertEqual(stage_states[terminalization["return_stage"]], "completed")
                self.assertEqual(
                    validate_return_packet(
                        self.contract, packet, status, stage_states=stage_states
                    ),
                    "valid",
                )
                if expected_status == "success":
                    self.assertTrue(
                        all(
                            packet[field]
                            not in self.contract["return_packet"]["sentinel_values"]
                            for field in self.contract["return_packet"]["stage_fields"]
                        )
                    )
                if expected_status == "non-reproducing":
                    self.assertTrue(
                        all(
                            packet[field] == "not-started"
                            for field in self.contract["return_packet"]["stage_fields"]
                        )
                    )
                if expected_status == "architecture-brake":
                    self.assertTrue(
                        all(
                            packet[field] == "not-applicable"
                            for field in self.contract["return_packet"]
                            ["architecture_brake_not_applicable_fields"]
                        )
                    )
                if blocked_stage is None:
                    self.assertTrue(
                        all(value == "completed" for value in stage_states.values())
                    )
                    continue
                blocked_index = ordered_ids.index(blocked_stage)
                for downstream in ordered_ids[blocked_index + 1 : -1]:
                    self.assertEqual(stage_states[downstream], "not-started")

    def test_terminalization_covers_every_typed_blocking_value(self) -> None:
        transitions = self.contract["terminalization"]["transitions"]
        covered = {
            (item["boundary"], item["field"], value)
            for item in transitions
            for value in item["values"]
        }
        for stage in self.contract["stages"]:
            for requirement in stage.get("requirements", []):
                for value in requirement["blocked_values"]:
                    self.assertIn((stage["id"], requirement["field"], value), covered)

    def test_mutation_authorization_is_bound_fresh_and_scope_limited(self) -> None:
        schema = self.contract["records"]["mutation_authorization"]
        context = {
            "debug_id": "debug-42",
            "causal_gate_revision": 3,
            "causal_gate_digest": "sha256:gate-current",
            "requested_behaviors": ["fix-ordering"],
            "requested_files": ["src/example/service.py", "tests/example/test_service.py"],
        }
        valid = {
            "debug_id": "debug-42",
            "causal_gate_revision": 3,
            "causal_gate_digest": "sha256:gate-current",
            "authorized_behaviors": ["fix-ordering"],
            "authorized_files": ["src/example/service.py", "tests/example/test_service.py"],
            "approval_state": "approved",
            "current": True,
        }
        self.assertEqual(validate_authorization(schema, valid, context), "valid")
        cases = {
            "scalar": ("explicit_user_approval", "invalid:record-required"),
            "missing": (
                {key: value for key, value in valid.items() if key != "debug_id"},
                "invalid:missing-field",
            ),
            "stale": (valid | {"current": False}, "invalid:stale"),
            "debug mismatch": (
                valid | {"debug_id": "debug-other"},
                "invalid:debug-id-mismatch",
            ),
            "gate mismatch": (
                valid | {"causal_gate_digest": "sha256:stale"},
                "invalid:gate-mismatch",
            ),
            "ambiguous": (
                valid | {"approval_state": "ambiguous"},
                "invalid:approval-state",
            ),
            "behavior scope": (
                valid | {"authorized_behaviors": ["other"]},
                "invalid:behavior-out-of-scope",
            ),
            "file scope": (
                valid | {"authorized_files": ["src/example/service.py"]},
                "invalid:file-out-of-scope",
            ),
        }
        for name, (authorization, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(
                    validate_authorization(schema, authorization, context), expected
                )

    def test_mutation_authorization_rejects_malformed_record_and_context_types(self) -> None:
        schema = self.contract["records"]["mutation_authorization"]
        context = {
            "debug_id": "debug-42",
            "causal_gate_revision": 3,
            "causal_gate_digest": "sha256:gate-current",
            "requested_behaviors": ["fix-ordering"],
            "requested_files": ["src/example/service.py"],
        }
        valid = {
            "debug_id": "debug-42",
            "causal_gate_revision": 3,
            "causal_gate_digest": "sha256:gate-current",
            "authorized_behaviors": ["fix-ordering"],
            "authorized_files": ["src/example/service.py"],
            "approval_state": "approved",
            "current": True,
        }
        malformed_records = [
            valid | {"debug_id": 42},
            valid | {"causal_gate_digest": 7},
            valid | {"causal_gate_revision": True},
            valid | {"authorized_behaviors": "fix-ordering"},
            valid | {"authorized_files": {"path": "src/example/service.py"}},
            valid | {"authorized_behaviors": ["fix-ordering", 1]},
            valid | {"authorized_files": [""]},
            valid | {"approval_state": 1},
            valid | {"current": 1},
        ]
        for authorization in malformed_records:
            with self.subTest(authorization=authorization):
                self.assertEqual(
                    validate_authorization(schema, authorization, context),
                    "invalid:authorization-type",
                )

        malformed_contexts = [
            context | {"debug_id": 42},
            context | {"causal_gate_revision": True},
            context | {"causal_gate_digest": 7},
            context | {"requested_behaviors": "fix-ordering"},
            context | {"requested_files": ["src/example/service.py", 1]},
        ]
        for malformed_context in malformed_contexts:
            with self.subTest(context=malformed_context):
                self.assertEqual(
                    validate_authorization(schema, valid, malformed_context),
                    "invalid:context-type",
                )

    def test_fix_and_verifier_records_require_independent_evidence_handoff(self) -> None:
        fix_record = {
            "producer_role": "debug-fix-worker",
            "worker_id": "worker-1",
            "changed_files": ["src/example/service.py", "tests/example/test_service.py"],
            "red_commands": ["python -m pytest tests/example/test_service.py"],
            "red_observations": ["ordering regression reproduced"],
            "green_commands": ["python -m pytest tests/example/test_service.py"],
            "green_observations": ["focused reproduction passed"],
            "focused_checks": ["python -m pytest tests/example"],
            "handoff_id": "handoff-1",
            "result": "passed",
        }
        verifier_record = {
            "producer_role": "debug-verifier",
            "verifier_id": "verifier-1",
            "consumed_handoff_id": "handoff-1",
            "verdict": "PASS",
            "commands": ["python -m pytest tests/example/test_service.py"],
            "observations": ["original reproduction and focused regression passed"],
            "path_coverage": ["retry path", "resume path"],
        }
        self.assertEqual(
            validate_fix_verifier_handoff(self.contract, fix_record, verifier_record),
            "valid-pass",
        )
        cases = {
            "failed fix cannot hand off pass": (
                fix_record | {"result": "failed"},
                verifier_record,
                "invalid:fix:not-passed",
            ),
            "blocked fix cannot hand off pass": (
                fix_record | {"result": "blocked"},
                verifier_record,
                "invalid:fix:not-passed",
            ),
            "scalar pass": (fix_record, "PASS", "invalid:verifier:record-required"),
            "missing fix evidence": (
                fix_record | {"red_commands": []},
                verifier_record,
                "invalid:fix:empty-evidence",
            ),
            "missing verifier evidence": (
                fix_record,
                verifier_record | {"commands": []},
                "invalid:verifier:empty-evidence",
            ),
            "identical identities": (
                fix_record,
                verifier_record | {"verifier_id": "worker-1"},
                "invalid:non-independent-identities",
            ),
            "handoff mismatch": (
                fix_record,
                verifier_record | {"consumed_handoff_id": "handoff-other"},
                "invalid:handoff-mismatch",
            ),
            "scalar collection": (
                fix_record | {"changed_files": "src/example/service.py"},
                verifier_record,
                "invalid:fix:type",
            ),
            "mapping collection": (
                fix_record | {"red_commands": {"command": "pytest"}},
                verifier_record,
                "invalid:fix:type",
            ),
            "mixed collection": (
                fix_record | {"green_observations": ["passed", 1]},
                verifier_record,
                "invalid:fix:type",
            ),
            "empty element": (
                fix_record,
                verifier_record | {"path_coverage": [""]},
                "invalid:verifier:type",
            ),
            "malformed identity": (
                fix_record | {"worker_id": 7},
                verifier_record,
                "invalid:fix:type",
            ),
        }
        for name, (fix, verifier, expected) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(
                    validate_fix_verifier_handoff(self.contract, fix, verifier), expected
                )

    def test_material_evidence_health_is_validated_per_item(self) -> None:
        schema = self.contract["records"]["material_evidence"]
        usable = {
            "evidence_id": "e-1",
            "claim": "ordering diverges before persistence",
            "source": "src/example/service.py:42",
            "observation": "actual order differs from invariant",
            "freshness": "current",
            "health": "usable",
        }
        self.assertEqual(aggregate_evidence_health(schema, [usable]), "usable")
        for health in ["stale", "partial", "contradictory", "unsourced", "out-of-lens"]:
            with self.subTest(health=health):
                self.assertEqual(
                    aggregate_evidence_health(schema, [usable | {"health": health}]),
                    health,
                )
        self.assertEqual(aggregate_evidence_health(schema, []), "missing")
        self.assertEqual(
            aggregate_evidence_health(schema, [usable | {"freshness": "stale"}]),
            "stale",
        )
        self.assertEqual(
            aggregate_evidence_health(schema, [usable | {"freshness": "yesterday"}]),
            "unsourced",
        )

    def test_enumerated_negative_states_fail_closed_with_downstream_not_started(self) -> None:
        happy = {
            "reproduction_status": "reproduced",
            "evidence_aggregate_status": "usable",
            "parent_revalidation_status": "passed",
            "contradiction_status": "resolved",
            "causal_review_verdict": "no_material_objection",
            "root_cause_gate": "passed",
            "mutation_authorization_validation": "valid",
            "fix_record_validation": "valid-passed",
            "verifier_handoff_validation": "valid-pass",
        }
        cases = {
            "failed parent revalidation": (
                {"parent_revalidation_status": "failed"},
                "blocked",
                "parent_synthesis",
            ),
            "missing parent revalidation": (
                {"parent_revalidation_status": "missing"},
                "blocked",
                "parent_synthesis",
            ),
            "causal reviewer inconclusive": (
                {"causal_review_verdict": "inconclusive"},
                "inconclusive",
                "causal_review",
            ),
            "ambiguous authority": (
                {"mutation_authorization_validation": "invalid:approval-state"},
                "blocked",
                "mutation_authority_check",
            ),
            "missing authority": (
                {"mutation_authorization_validation": "invalid:record-required"},
                "blocked",
                "mutation_authority_check",
            ),
            "verifier inconclusive": (
                {"verifier_handoff_validation": "valid-inconclusive"},
                "inconclusive",
                "independent_verifier",
            ),
            "root cause rejected": (
                {"root_cause_gate": "rejected"},
                "blocked",
                "root_cause_claim_gate",
            ),
            "architecture brake": (
                {"root_cause_gate": "architecture-brake"},
                "architecture-brake",
                "root_cause_claim_gate",
            ),
        }
        for health in ["stale", "partial", "unsourced", "out-of-lens"]:
            cases[f"evidence {health}"] = (
                {"evidence_aggregate_status": health},
                "blocked",
                "investigation",
            )

        ordered_ids = [stage["id"] for stage in self.contract["stages"]]
        return_stage = self.contract["terminalization"]["return_stage"]
        for name, (changes, expected_status, blocked_stage) in cases.items():
            with self.subTest(name=name):
                status, stage_states, packet = evaluate_flow(self.contract, happy | changes)
                self.assertEqual(status, expected_status)
                self.assertEqual(stage_states[blocked_stage], "blocked")
                self.assertEqual(stage_states[return_stage], "completed")
                self.assertEqual(
                    validate_return_packet(
                        self.contract, packet, status, stage_states=stage_states
                    ),
                    "valid",
                )
                blocked_index = ordered_ids.index(blocked_stage)
                for downstream in ordered_ids[blocked_index + 1 : -1]:
                    self.assertEqual(stage_states[downstream], "not-started")

    def test_absent_stage_fields_normalize_to_missing_and_return_packet(self) -> None:
        happy = {
            "reproduction_status": "reproduced",
            "evidence_aggregate_status": "usable",
            "parent_revalidation_status": "passed",
            "contradiction_status": "resolved",
            "causal_review_verdict": "no_material_objection",
            "root_cause_gate": "passed",
            "mutation_authorization_validation": "valid",
            "fix_record_validation": "valid-passed",
            "verifier_handoff_validation": "valid-pass",
        }
        required_stage_fields = [
            requirement["field"]
            for stage in self.contract["stages"]
            for requirement in stage.get("requirements", [])
        ]
        return_stage = self.contract["terminalization"]["return_stage"]
        for field in required_stage_fields:
            with self.subTest(field=field):
                state = dict(happy)
                del state[field]
                terminal_status, stage_states, packet = evaluate_flow(self.contract, state)
                self.assertIn(
                    terminal_status,
                    self.contract["terminalization"]["terminal_status_enum"],
                )
                self.assertEqual(stage_states[return_stage], "completed")
                self.assertEqual(
                    validate_return_packet(
                        self.contract,
                        packet,
                        terminal_status,
                        stage_states=stage_states,
                    ),
                    "valid",
                )

    def test_return_packet_is_complete_and_matches_terminal_transition(self) -> None:
        required_fields = self.contract["return_packet"]["required_fields"]
        values = default_packet_fields({})
        packet = construct_return_packet(self.contract, "blocked", values)
        self.assertEqual(validate_return_packet(self.contract, packet, "blocked"), "valid")

        incomplete = dict(packet)
        del incomplete["evidence-inventory"]
        self.assertEqual(
            validate_return_packet(self.contract, incomplete, "blocked"),
            "invalid:incomplete-packet",
        )
        self.assertEqual(
            validate_return_packet(self.contract, packet, "inconclusive"),
            "invalid:terminal-status-mismatch",
        )
        malformed = packet | {"terminal-status": "maybe"}
        self.assertEqual(
            validate_return_packet(self.contract, malformed, "blocked"),
            "invalid:terminal-status",
        )
        self.assertEqual(
            validate_return_packet(
                self.contract, packet | {"symptom": None}, "blocked"
            ),
            "invalid:null-field",
        )
        self.assertEqual(
            validate_return_packet(
                self.contract, packet | {"evidence-inventory": "evidence"}, "blocked"
            ),
            "invalid:field-kind",
        )

        success_state = {
            "reproduction_status": "reproduced",
            "evidence_aggregate_status": "usable",
            "parent_revalidation_status": "passed",
            "contradiction_status": "resolved",
            "causal_review_verdict": "no_material_objection",
            "root_cause_gate": "passed",
            "mutation_authorization_validation": "valid",
            "fix_record_validation": "valid-passed",
            "verifier_handoff_validation": "valid-pass",
        }
        status, stage_states, success_packet = evaluate_flow(
            self.contract, success_state
        )
        inconsistent = success_packet | {"verifier-verdict": "not-started"}
        self.assertEqual(
            validate_return_packet(
                self.contract, inconsistent, status, stage_states=stage_states
            ),
            "invalid:unexpected-sentinel",
        )
        invalid_state = success_state | {
            "packet_fields": default_packet_fields(success_state) | {"symptom": None}
        }
        invalid_status, invalid_stage_states, invalid_packet = evaluate_flow(
            self.contract, invalid_state
        )
        self.assertEqual(
            validate_return_packet(
                self.contract,
                invalid_packet,
                invalid_status,
                stage_states=invalid_stage_states,
            ),
            "invalid:null-field",
        )
        self.assertEqual(
            invalid_stage_states[self.contract["terminalization"]["return_stage"]],
            "not-started",
        )

    def test_return_packet_declares_field_kinds_and_terminal_sentinels(self) -> None:
        packet_contract = self.contract["return_packet"]
        self.assertEqual(
            set(packet_contract["field_kinds"]),
            set(packet_contract["required_fields"]),
        )
        self.assertEqual(
            set(packet_contract["stage_fields"]),
            {
                "parent-revalidation",
                "causal-synthesis",
                "causal-review-verdict",
                "root-cause-gate",
                "mutation-authority-status",
                "fix-result",
                "verifier-verdict",
            },
        )
        self.assertEqual(
            packet_contract["sentinel_values"], ["not-started", "not-applicable"]
        )
        self.assertEqual(
            packet_contract["architecture_brake_not_applicable_fields"],
            ["mutation-authority-status", "fix-result", "verifier-verdict"],
        )

    def test_delegated_evidence_and_user_communication_authority_are_explicit(self) -> None:
        topology = self.contract["topology"]
        self.assertEqual(topology["delegated_evidence_authority"], "input-only")
        self.assertTrue(topology["parent_must_revalidate_material_evidence"])
        self.assertEqual(
            topology["user_communication_owner"], "codex-session-root"
        )
        self.assertEqual(
            topology["mutation_authority_interpreter"], "codex-session-root"
        )
        self.assertEqual(topology["progress_update_policy"], "milestone-or-meaningful-status")

        parent = self.contract["roles"]["debug-parent-orchestrator"]
        self.assertFalse(parent["user_facing"])
        self.assertEqual(parent["spawn_scope"], "task-local-children-only")
        reviewer = self.contract["roles"]["debug-causal-synthesis-reviewer"]
        self.assertFalse(reviewer["can_approve_implementation"])
        self.assertFalse(reviewer["can_declare_final_root_cause"])
        verifier = self.contract["roles"]["debug-verifier"]
        self.assertTrue(verifier["independent_from_fix_worker"])
        self.assertFalse(verifier["requires_spec_contracts"])


if __name__ == "__main__":
    unittest.main()
