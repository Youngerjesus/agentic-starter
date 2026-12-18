#!/usr/bin/env python3
from __future__ import annotations

import json
from pathlib import Path
import tomllib
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[4]
SKILL_DIR = ROOT / ".claude" / "skills" / "systematic-debugging"
CONTRACT_PATH = SKILL_DIR / "references" / "orchestration-contract.toml"
SETTINGS_PATH = ROOT / ".claude" / "settings.json"
AGENTS_DIR = ROOT / ".claude" / "agents"
WRITE_TOOLS = {"Edit", "Write", "NotebookEdit"}
PARENT = "debug-parent-orchestrator"
HAPPY = {
    "reproduction_status": "reproduced",
    "evidence_aggregate_status": "usable",
    "parent_revalidation_status": "passed",
    "contradiction_status": "resolved",
    "causal_review_verdict": "no_material_objection",
    "root_cause_gate": "passed",
    "mutation_authorization": "approved",
    "fix_result": "passed",
    "verifier_verdict": "PASS",
}


def load_agent(role_id: str) -> dict:
    """Parse .claude/agents/<role_id>.md: YAML frontmatter plus the prompt body."""
    text = (AGENTS_DIR / f"{role_id}.md").read_text(encoding="utf-8")
    header, separator, body = text.removeprefix("---\n").partition("\n---\n")
    if not text.startswith("---\n") or not separator:
        raise AssertionError(f"{role_id}.md must start with a closed YAML frontmatter block")
    agent = yaml.safe_load(header)
    agent["prompt"] = body.strip()
    return agent


def disallowed(agent: dict) -> set[str]:
    return {tool.strip() for tool in agent.get("disallowedTools", "").split(",") if tool.strip()}


def agent_filesystem(agent: dict) -> str:
    blocked = disallowed(agent)
    if WRITE_TOOLS <= blocked:
        return "read-only"
    return "workspace-write" if not WRITE_TOOLS & blocked else "partial"


def evaluate_flow(contract: dict, state: dict[str, object]) -> tuple[str, dict[str, str]]:
    """Walk the stages in order; stop at the first unmet requirement."""
    stages = sorted(contract["stages"], key=lambda item: item["sequence"])
    terminalization = contract["terminalization"]
    stage_states = {stage["id"]: "not-started" for stage in stages}
    terminal_status = "success"
    for stage in stages:
        if stage["id"] == terminalization["return_stage"]:
            continue
        stage_states[stage["id"]] = "in-progress"
        for requirement in stage.get("requirements", []):
            value = state.get(requirement["field"], terminalization["missing_input_value"])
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
    stage_states[terminalization["return_stage"]] = "completed"
    return terminal_status, stage_states


class HierarchicalDebuggingContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.contract = tomllib.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
        cls.settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        cls.registered = {path.stem for path in AGENTS_DIR.glob("*.md")}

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
        self.assertEqual(topology["parent_role"], PARENT)
        self.assertEqual(topology["complex_parent_count"], 1)
        self.assertLessEqual(
            topology["required_max_depth"],
            int(self.settings["env"]["CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH"]),
        )
        routing = self.contract["routing"]
        self.assertFalse(routing["trivial"]["hierarchical"])
        self.assertFalse(routing["standard"]["hierarchical"])
        for route in ("complex", "architecture_brake", "explicit_multi_agent"):
            self.assertTrue(routing[route]["hierarchical"])
            self.assertEqual(routing[route]["entry_role"], PARENT)

    def test_roles_are_registered_with_matching_permissions(self) -> None:
        roles = self.contract["roles"]
        for role_id, role in roles.items():
            with self.subTest(role=role_id):
                self.assertIn(role_id, self.registered)
                agent = load_agent(role_id)
                self.assertEqual(agent["name"], role_id)
                self.assertEqual(agent_filesystem(agent), role["filesystem"])
        writers = sorted(r for r, role in roles.items() if role["filesystem"] == "workspace-write")
        self.assertEqual(writers, ["debug-fix-worker"])
        self.assertEqual(load_agent("debug-causal-synthesis-reviewer")["effort"], "high")
        self.assertEqual(load_agent("debug-verifier")["effort"], "high")

    def test_only_the_parent_can_spawn(self) -> None:
        for role_id, role in self.contract["roles"].items():
            with self.subTest(role=role_id):
                blocked = disallowed(load_agent(role_id))
                if role_id == PARENT:
                    self.assertTrue(role["spawns"])
                    self.assertNotIn("Agent", blocked)
                else:
                    self.assertFalse(role["spawns"])
                    self.assertIn("Agent", blocked)

    def test_merged_agents_are_gone_and_investigation_uses_generic_explorer_role(self) -> None:
        for removed in (
            "debug-direct-cause-explorer",
            "debug-deeper-cause-explorer",
            "debug-masked-failure-explorer",
            "debug-path-coverage-explorer",
            "debug-architecture-brake-reviewer",
        ):
            self.assertNotIn(removed, self.registered)
        self.assertEqual(self.contract["stages"][0]["child_roles"], ["debug-explorer"])
        lenses = self.contract["roles"]["debug-explorer"]["lenses"]
        prompt = load_agent("debug-explorer")["prompt"]
        for lens in lenses:
            self.assertIn(lens, prompt)
        self.assertIn("architecture-brake", self.contract["roles"]["debug-causal-synthesis-reviewer"]["lenses"])

    def test_stage_order_and_happy_path(self) -> None:
        expected = [
            "investigation",
            "parent_synthesis",
            "causal_review",
            "root_cause_claim_gate",
            "mutation_authority_check",
            "fix_worker",
            "independent_verifier",
            "parent_return_packet",
        ]
        stages = sorted(self.contract["stages"], key=lambda item: item["sequence"])
        self.assertEqual([s["id"] for s in stages], expected)
        self.assertEqual([s["predecessor"] for s in stages], [""] + expected[:-1])
        status, stage_states = evaluate_flow(self.contract, HAPPY)
        self.assertEqual(status, "success")
        self.assertEqual(set(stage_states.values()), {"completed"})

    def test_each_blocking_value_stops_at_its_boundary_and_skips_downstream(self) -> None:
        order = [s["id"] for s in sorted(self.contract["stages"], key=lambda i: i["sequence"])]
        statuses = set(self.contract["terminalization"]["terminal_status_enum"])
        for stage in self.contract["stages"]:
            for requirement in stage.get("requirements", []):
                for value in requirement["blocked_values"]:
                    with self.subTest(stage=stage["id"], field=requirement["field"], value=value):
                        state = dict(HAPPY, **{requirement["field"]: value})
                        status, stage_states = evaluate_flow(self.contract, state)
                        self.assertIn(status, statuses)
                        self.assertNotEqual(status, "success")
                        self.assertEqual(stage_states[stage["id"]], "blocked")
                        for later in order[order.index(stage["id"]) + 1 : -1]:
                            self.assertEqual(stage_states[later], "not-started")
                        self.assertEqual(stage_states["parent_return_packet"], "completed")

    def test_missing_inputs_fail_closed(self) -> None:
        status, stage_states = evaluate_flow(self.contract, {})
        self.assertEqual(status, "non-reproducing")
        self.assertEqual(stage_states["parent_synthesis"], "not-started")

    def test_specific_terminal_statuses(self) -> None:
        cases = {
            ("reproduction_status", "partial"): "inconclusive",
            ("causal_review_verdict", "inconclusive"): "inconclusive",
            ("root_cause_gate", "architecture-brake"): "architecture-brake",
            ("mutation_authorization", "unclear"): "blocked",
            ("verifier_verdict", "FAIL"): "blocked",
            ("verifier_verdict", "INCONCLUSIVE"): "inconclusive",
        }
        for (field, value), expected in cases.items():
            with self.subTest(field=field, value=value):
                status, _ = evaluate_flow(self.contract, dict(HAPPY, **{field: value}))
                self.assertEqual(status, expected)

    def test_return_packet_fields_map_to_stages(self) -> None:
        packet = self.contract["return_packet"]
        stage_ids = {stage["id"] for stage in self.contract["stages"]}
        self.assertEqual(packet["owner"], PARENT)
        self.assertIn(packet["terminal_status_field"], packet["required_fields"])
        for field, stage in packet["stage_fields"].items():
            self.assertIn(field, packet["required_fields"])
            self.assertIn(stage, stage_ids)
        for field in packet["architecture_brake_not_applicable_fields"]:
            self.assertIn(field, packet["stage_fields"])
        self.assertEqual(set(packet["sentinel_values"]), {"not-started", "not-applicable"})

    def test_delegated_evidence_and_user_communication_authority_are_explicit(self) -> None:
        topology = self.contract["topology"]
        self.assertEqual(topology["delegated_evidence_authority"], "input-only")
        self.assertTrue(topology["parent_must_revalidate_material_evidence"])
        self.assertEqual(topology["user_communication_owner"], "claude-session-root")
        self.assertEqual(topology["mutation_authority_interpreter"], "claude-session-root")
        roles = self.contract["roles"]
        self.assertFalse(roles[PARENT]["user_facing"])
        self.assertFalse(roles["debug-causal-synthesis-reviewer"]["can_approve_implementation"])
        self.assertFalse(roles["debug-causal-synthesis-reviewer"]["can_declare_final_root_cause"])
        self.assertTrue(roles["debug-fix-worker"]["requires_explicit_user_mutation_authority"])
        self.assertFalse(roles["debug-verifier"]["requires_spec_contracts"])
        self.assertTrue(roles["debug-verifier"]["independent_from_fix_worker"])


if __name__ == "__main__":
    unittest.main()
