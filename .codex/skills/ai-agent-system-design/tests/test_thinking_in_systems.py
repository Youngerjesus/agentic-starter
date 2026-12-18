#!/usr/bin/env python3
"""Tests for the integrated design package, existing roles, and systems_audit helper."""

from __future__ import annotations

import copy
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest

import yaml


SKILL_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SKILL_DIR.parents[2]
SCRIPT_PATH = SKILL_DIR / "scripts" / "systems_audit.py"

SPEC = spec_from_file_location("systems_audit", SCRIPT_PATH)
assert SPEC and SPEC.loader
AUDIT = module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)


def healthy_harness_model() -> dict:
    return {
        "paradigm": "Predictive educational value comes from matching core reasoning insights through divergent generation and multi-lens convergent filtering with adaptive feedback.",
        "global_objective": "Produce a verified, diverse set of high-quality items where every passed item satisfies strict correctness and learning-value gates.",
        "elements": [
            {
                "id": "generator",
                "local_objective": "Generate diverse candidate items anchored to validated perspectives and prior rejection diagnostics.",
                "alignment_mechanism": "Receives structured failure-mode histograms from Filter 1/2 to avoid repeating dead-end patterns.",
                "local_health": 0.92,
            },
            {
                "id": "evaluator_filter",
                "local_objective": "Evaluate mathematical correctness, novelty, and learning value without arrival-order bias.",
                "alignment_mechanism": "Separates fatal defects (FAIL) from repairable gaps (REVISE_REQUIRED) and emits structured bottleneck telemetry.",
                "local_health": 0.95,
            },
            {
                "id": "challenger",
                "local_objective": "Audit whether unexplored perspective axes remain before run termination.",
                "alignment_mechanism": "Reopens exploration when pass yield or perspective coverage is prematurely narrow.",
                "local_health": 0.90,
            },
        ],
        "interconnections": [
            {"from": "generator", "to": "evaluator_filter", "kind": "flow"},
            {"from": "evaluator_filter", "to": "generator", "kind": "information_flow"},
            {"from": "challenger", "to": "generator", "kind": "feedback"},
        ],
        "stocks": [
            {
                "name": "candidate_pool",
                "buffer_capacity": 40,
                "inflows": [{"name": "candidate_generation"}],
                "outflows": [
                    {"name": "passed_items", "kind": "accepted"},
                    {
                        "name": "rejected_items",
                        "kind": "rejection",
                        "information_flow": "failure_diagnostics_to_generator",
                    },
                ],
                "inflow_count": 40,
                "accepted_outflow_count": 6,
                "rejected_outflow_count": 30,
                "stock_delta": 4,
            }
        ],
        "feedback_loops": [
            {
                "name": "revision_and_failure_learning_loop",
                "type": "B",
                "observation_delay": 1,
                "control_delay": 1,
                "state_change_window": 5,
            },
            {
                "name": "perspective_knowledge_compounding",
                "type": "R",
                "bounded_by": "revision_and_failure_learning_loop",
                "observation_delay": 2,
                "control_delay": 1,
                "state_change_window": 5,
            },
        ],
        "observability": {
            "measures_whole_system": True,
            "metrics": ["end_to_end_yield", "stock_conservation", "rejection_reason_entropy"],
        },
        "control": {
            "mode": "observe_learn_adapt",
        },
        "resilience": "Durable staging buffer, bounded 3+3 revision budgets, and multi-perspective fallback.",
        "self_organization": "Meta-optimization loop updates perspective allocation and generation constraints from observed rejection distributions.",
        "system_traps": {
            "seeking_the_wrong_goal": "CLEAR",
            "rule_beating": "CLEAR",
            "drift_to_low_performance": "CLEAR",
            "success_to_the_successful": "CLEAR",
            "shifting_the_burden": "CLEAR",
            "escalation": "CLEAR",
        },
        "leverage_points": [
            {
                "level": "information_flow",
                "intervention": "Route structured filter rejection reasons back into generator constraints.",
            },
            {
                "level": "self_organization",
                "intervention": "Challenger audit adapts exploration allocation across runs.",
            },
        ],
    }


class ThinkingInSystemsSkillContractTest(unittest.TestCase):
    def test_codex_and_claude_skills_exist_and_resolve_links_and_parity(self) -> None:
        for port in (".codex", ".claude"):
            skill_file = REPO_ROOT / port / "skills" / "ai-agent-system-design" / "SKILL.md"
            self.assertTrue(skill_file.is_file(), f"missing {skill_file}")
            text = skill_file.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\nname: ai-agent-system-design\ndescription: "))
            links = [m.group(1) for m in re.finditer(r"\]\(([^)]+)\)", text)]
            for link in links:
                target = (skill_file.parent / link.split("#", 1)[0]).resolve()
                self.assertTrue(target.exists(), f"broken link {link} in {skill_file}")

            for ref_name in ("meadows-framework.md", "tri-model-consultation.md"):
                ref_file = REPO_ROOT / port / "skills" / "ai-agent-system-design" / "references" / ref_name
                self.assertTrue(ref_file.is_file(), f"missing {ref_file}")
                ref_links = [m.group(1) for m in re.finditer(r"\]\(([^)]+)\)", ref_file.read_text(encoding="utf-8"))]
                for link in ref_links:
                    target = (ref_file.parent / link.split("#", 1)[0]).resolve()
                    self.assertTrue(target.exists(), f"broken link {link} in {ref_file}")

        for rel in (
            "references/meadows-framework.md",
            "references/tri-model-consultation.md",
            "scripts/systems_audit.py",
            "tests/test_thinking_in_systems.py",
        ):
            codex_content = (REPO_ROOT / ".codex" / "skills" / "ai-agent-system-design" / rel).read_text(encoding="utf-8")
            claude_content = (REPO_ROOT / ".claude" / "skills" / "ai-agent-system-design" / rel).read_text(encoding="utf-8")
            self.assertEqual(codex_content, claude_content, f"port parity drift in {rel}")

    def test_integrated_package_checks_owned_sources_and_portable_hosts(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(SKILL_DIR / "scripts/verify_package.py")],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["relocated_hosts"], ["codex", "claude"])

    def test_codex_and_claude_agents_are_registered_and_read_only(self) -> None:
        config = tomllib.loads((REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8"))
        agents_table = config.get("agents", {})
        for role in ("thinking-in-systems-architect", "thinking-in-systems-reviewer"):
            self.assertIn(role, agents_table)
            toml_path = REPO_ROOT / ".codex" / agents_table[role]["config_file"]
            self.assertTrue(toml_path.is_file())
            parsed = tomllib.loads(toml_path.read_text(encoding="utf-8"))
            expected_model = "gpt-6.2-sol" if role == "thinking-in-systems-architect" else "gpt-6.3-astra"
            self.assertEqual(parsed.get("model"), expected_model)
            self.assertEqual(parsed.get("model_reasoning_effort"), "high")
            self.assertEqual(parsed.get("sandbox_mode"), "read-only")

            md_path = REPO_ROOT / ".claude" / "agents" / f"{role}.md"
            self.assertTrue(md_path.is_file())
            md_text = md_path.read_text(encoding="utf-8")
            header, sep, body = md_text[4:].partition("\n---\n")
            self.assertTrue(sep)
            frontmatter = yaml.safe_load(header)
            self.assertEqual(frontmatter.get("name"), role)
            self.assertEqual(frontmatter.get("model"), "opus")
            expected_effort = "high" if role.endswith("-reviewer") else "medium"
            self.assertEqual(frontmatter.get("effort"), expected_effort)
            disallowed = {t.strip() for t in frontmatter.get("disallowedTools", "").split(",")}
            self.assertTrue({"Edit", "Write", "NotebookEdit"} <= disallowed)
            self.assertEqual(body.strip(), parsed.get("developer_instructions", "").strip())


class SystemsAuditValidatorTest(unittest.TestCase):
    def test_healthy_model_passes(self) -> None:
        report = AUDIT.audit_system_model(healthy_harness_model())
        self.assertTrue(report["healthy"], report)
        self.assertEqual(report["verdict"], "SYSTEM_SOUND")
        self.assertEqual(report["critical_count"], 0)
        self.assertEqual(report["major_count"], 0)

    def test_detects_sub_optimization_zero_yield_paradox_single_and_multi_stage(self) -> None:
        model = copy.deepcopy(healthy_harness_model())
        model["stocks"][0]["accepted_outflow_count"] = 0
        model["stocks"][0]["rejected_outflow_count"] = 40
        model["stocks"][0]["stock_delta"] = 0
        report = AUDIT.audit_system_model(model)
        self.assertFalse(report["healthy"])
        self.assertEqual(report["verdict"], "GOAL_MISALIGNMENT_BLOCKS_YIELD")
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("sub_optimization_zero_yield", codes)

        # Multi-stage pipeline: Stage 1 (evaluation) passes 15, Stage 2 (filtering) passes 0
        multi = copy.deepcopy(healthy_harness_model())
        multi["stocks"] = [
            {
                "name": "evaluation_stage_pool",
                "buffer_capacity": 40,
                "inflows": [{"name": "candidate_generation"}],
                "outflows": [
                    {"name": "evaluated_candidates", "kind": "accepted"},
                    {"name": "eval_rejections", "kind": "rejection", "information_flow": "eval_diagnostics_to_generator"},
                ],
                "inflow_count": 40,
                "accepted_outflow_count": 15,
                "rejected_outflow_count": 25,
                "stock_delta": 0,
            },
            {
                "name": "final_filter_stage_pool",
                "buffer_capacity": 20,
                "inflows": [{"name": "evaluated_candidates"}],
                "outflows": [
                    {"name": "final_accepted_items", "kind": "accepted"},
                    {"name": "filter_rejections", "kind": "rejection", "information_flow": "filter_diagnostics_to_generator"},
                ],
                "inflow_count": 15,
                "accepted_outflow_count": 0,
                "rejected_outflow_count": 15,
                "stock_delta": 0,
            },
        ]
        multi_report = AUDIT.audit_system_model(multi)
        self.assertFalse(multi_report["healthy"])
        self.assertEqual(multi_report["verdict"], "GOAL_MISALIGNMENT_BLOCKS_YIELD")
        multi_codes = {issue["code"] for issue in multi_report["issues"]}
        self.assertIn("sub_optimization_zero_yield", multi_codes)

    def test_detects_dead_end_rejection_linear_and_disconnected_interconnections(self) -> None:
        model = copy.deepcopy(healthy_harness_model())
        model["stocks"][0]["outflows"][1].pop("information_flow")
        model["interconnections"] = [
            {"from": "generator", "to": "evaluator_filter", "kind": "flow"},
            {"from": "evaluator_filter", "to": "ghost_module", "kind": "flow"},
        ]
        report = AUDIT.audit_system_model(model)
        self.assertFalse(report["healthy"])
        self.assertEqual(report["verdict"], "STRUCTURAL_TRAP_DETECTED")
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("dead_end_rejection", codes)
        self.assertIn("linear_only_interconnections", codes)
        self.assertIn("disconnected_element", codes)
        self.assertIn("unknown_interconnection_endpoint", codes)

    def test_detects_uncompensated_delay_and_unbounded_reinforcing_loop(self) -> None:
        model = copy.deepcopy(healthy_harness_model())
        model["feedback_loops"][0] = {
            "name": "revision_and_failure_learning_loop",
            "type": "B",
            "observation_delay": 2,
            "decision_delay": 2,
            "actuation_delay": 1,
            "state_change_window": 5,  # boundary: 2 + 2 + 1 == 5
        }
        model["feedback_loops"][1].pop("bounded_by")
        report = AUDIT.audit_system_model(model)
        self.assertFalse(report["healthy"])
        self.assertEqual(report["verdict"], "LOOP_OR_DELAY_RISK")
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("uncompensated_delay_risk", codes)
        self.assertIn("unbounded_reinforcing_loop", codes)

        # Adding delay_mitigation clears the delay risk
        model["feedback_loops"][0]["delay_mitigation"] = "Immediate per-candidate streaming diagnostics"
        model["feedback_loops"][1]["bounded_by"] = "revision_and_failure_learning_loop"
        report_fixed = AUDIT.audit_system_model(model)
        self.assertTrue(report_fixed["healthy"], report_fixed)

    def test_detects_active_system_trap_and_parameter_only_fix(self) -> None:
        # Even when high-leverage interventions exist, an ACTIVE_TRAP must fail health and flag STRUCTURAL_TRAP_DETECTED
        active_trap_model = copy.deepcopy(healthy_harness_model())
        active_trap_model["system_traps"]["seeking_the_wrong_goal"] = "ACTIVE_TRAP"
        active_report = AUDIT.audit_system_model(active_trap_model)
        self.assertFalse(active_report["healthy"])
        self.assertEqual(active_report["verdict"], "STRUCTURAL_TRAP_DETECTED")
        active_codes = {issue["code"] for issue in active_report["issues"]}
        self.assertIn("active_system_trap", active_codes)

        # Parameter-only fix for active/at-risk trap triggers low_leverage_parameter_only_for_trap
        model = copy.deepcopy(healthy_harness_model())
        model["system_traps"]["escalation"] = "AT_RISK"
        model["leverage_points"] = [{"level": "parameter", "intervention": "Change threshold from 3.0 to 2.8"}]
        report = AUDIT.audit_system_model(model)
        self.assertFalse(report["healthy"])
        self.assertEqual(report["verdict"], "STRUCTURAL_TRAP_DETECTED")
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("unmitigated_at_risk_trap", codes)
        self.assertIn("low_leverage_parameter_only_for_trap", codes)

    def test_detects_stock_conservation_violation_and_over_control(self) -> None:
        model = copy.deepcopy(healthy_harness_model())
        model["stocks"][0]["accepted_outflow_count"] = 10
        model["control"]["mode"] = "rigid_total_control"
        report = AUDIT.audit_system_model(model)
        self.assertFalse(report["healthy"])
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("stock_conservation_violation", codes)
        self.assertIn("over_control_rigidity", codes)

    def test_edge_cases_empty_and_malformed_inputs(self) -> None:
        with self.assertRaises(ValueError):
            AUDIT.audit_system_model([])  # type: ignore[arg-type]

        empty_report = AUDIT.audit_system_model({})
        self.assertFalse(empty_report["healthy"])
        self.assertEqual(empty_report["verdict"], "NEEDS_EVIDENCE")
        empty_codes = {issue["code"] for issue in empty_report["issues"]}
        self.assertTrue(
            {
                "missing_paradigm",
                "missing_global_objective",
                "missing_elements",
                "missing_stocks",
                "missing_feedback_loops",
                "missing_whole_system_observability",
                "missing_resilience",
                "missing_self_organization",
                "missing_system_traps",
                "missing_leverage_points",
            }
            <= empty_codes
        )

        # Conflated goal/paradigm, non-numeric stock counts, and invalid leverage level
        bad = copy.deepcopy(healthy_harness_model())
        bad["paradigm"] = "Maximize pass count"
        bad["global_objective"] = "maximize pass count"
        bad["stocks"][0]["inflow_count"] = "not-a-number"
        bad["leverage_points"] = [{"level": "nonexistent_level", "intervention": "Invalid"}]
        bad_report = AUDIT.audit_system_model(bad)
        bad_codes = {issue["code"] for issue in bad_report["issues"]}
        self.assertIn("conflated_goal_and_paradigm", bad_codes)
        self.assertIn("invalid_stock_flow_numbers", bad_codes)
        self.assertIn("invalid_leverage_point_level", bad_codes)

    def test_tri_model_preflight_validates_three_distinct_frontier_families(self) -> None:
        valid_plan = [
            {"slot": "codex", "model": "gpt-6.2-sol", "provider_family": "openai"},
            {"slot": "claude", "model": "opus", "provider_family": "anthropic"},
            {"slot": "agy", "model": "gemini-3.1-pro", "provider_family": "google"},
        ]
        res = AUDIT.validate_tri_model_preflight(valid_plan)
        self.assertTrue(res["valid"], res)
        self.assertEqual(res["families"], ["anthropic", "google", "openai"])

        # Wrong count
        self.assertFalse(AUDIT.validate_tri_model_preflight([])["valid"])
        self.assertFalse(AUDIT.validate_tri_model_preflight(valid_plan[:2])["valid"])

        # Duplicate slot
        dup_plan = [
            {"slot": "codex", "model": "gpt-6.2-sol", "provider_family": "openai"},
            {"slot": "codex", "model": "gpt-6.2-sol", "provider_family": "openai"},
            {"slot": "claude", "model": "opus", "provider_family": "anthropic"},
        ]
        dup_res = AUDIT.validate_tri_model_preflight(dup_plan)
        self.assertFalse(dup_res["valid"])
        self.assertTrue(any("Duplicate participant slot" in err for err in dup_res["errors"]))

        # Identity traps: AGY routed to Claude/Opus/Sonnet or Claude routed to o3
        for bad_agy_model in ("claude-opus-4", "opus", "sonnet-4.5", "o3-pro"):
            trap_plan = [
                {"slot": "codex", "model": "gpt-6.2-sol", "provider_family": "openai"},
                {"slot": "claude", "model": "opus", "provider_family": "anthropic"},
                {"slot": "agy", "model": bad_agy_model, "provider_family": "google"},
            ]
            trap_res = AUDIT.validate_tri_model_preflight(trap_plan)
            self.assertFalse(trap_res["valid"], bad_agy_model)
            self.assertTrue(any("Identity trap" in err for err in trap_res["errors"]))

        # Unresolved identity cannot count toward verified diversity
        unresolved_plan = [
            {"slot": "codex", "model": "gpt-6.2-sol", "provider_family": "openai"},
            {"slot": "claude", "model": "opus", "provider_family": "anthropic"},
            {"slot": "agy", "model": "gemini-3.1-pro", "provider_family": "google", "identity_evidence": "unresolved"},
        ]
        unresolved_res = AUDIT.validate_tri_model_preflight(unresolved_plan)
        self.assertFalse(unresolved_res["valid"])
        self.assertTrue(any("Unresolved identity" in err for err in unresolved_res["errors"]))

    def test_cli_entrypoints_and_error_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            model_path = Path(tmp) / "model.json"
            model_path.write_text(json.dumps(healthy_harness_model()), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "audit", str(model_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertTrue(payload["healthy"])

            tri_path = Path(tmp) / "tri.json"
            tri_path.write_text(
                json.dumps(
                    [
                        {"slot": "codex", "model": "gpt-6.2-sol", "provider_family": "openai"},
                        {"slot": "claude", "model": "opus", "provider_family": "anthropic"},
                        {"slot": "agy", "model": "gemini-3.1-pro", "provider_family": "google"},
                    ]
                ),
                encoding="utf-8",
            )
            tri_proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "tri-preflight", str(tri_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(tri_proc.returncode, 0, tri_proc.stderr)
            self.assertTrue(json.loads(tri_proc.stdout)["valid"])

            # Non-object JSON handled cleanly without traceback
            bad_path = Path(tmp) / "bad.json"
            bad_path.write_text("[]", encoding="utf-8")
            bad_proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "audit", str(bad_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad_proc.returncode, 1)
            bad_payload = json.loads(bad_proc.stdout)
            self.assertFalse(bad_payload["healthy"])
            self.assertEqual(bad_payload["verdict"], "NEEDS_EVIDENCE")

    def test_parse_cli_output_and_verify_tri_model_run(self) -> None:
        codex_stdout = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "t-1"}),
                json.dumps({"type": "turn.started"}),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"id": "item_1", "type": "agent_message", "text": "Codex systems analysis: close balancing loop."},
                    }
                ),
                json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 50}}),
            ]
        )
        claude_stdout = json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": "Claude systems analysis: route rejection reasons as Information Flow.",
                "total_cost_usd": 0.05,
                "modelUsage": {"claude-opus-5-5": {"inputTokens": 120, "outputTokens": 60}},
            }
        )
        agy_stdout = "\n".join(
            [
                json.dumps({"event": "init", "init": {"model": "gemini-4-argon-medium"}}),
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "response": "Gemini systems analysis: align local metrics with global yield.",
                            "usage": {"input_tokens": 110, "output_tokens": 55},
                        },
                    }
                ),
            ]
        )

        res = AUDIT.verify_tri_model_run(
            [
                {"slot": "codex", "model": "gpt-6.2-sol", "stdout": codex_stdout},
                {"slot": "claude", "model": "opus", "stdout": claude_stdout},
                {"slot": "agy", "model": "gemini-4-argon-medium", "stdout": agy_stdout},
            ]
        )
        self.assertTrue(res["valid"], res)
        self.assertEqual(res["families"], ["anthropic", "google", "openai"])

        # Detect leaked plan-mode or tool XML tags, max_tokens truncation, and permission_denials in Claude output
        for leaked_snippet in (
            '<invoke name="Write"><parameter name="file_path">/tmp/plan.md</parameter></invoke>',
            '<invoke name="Read"><parameter name="file_path">SKILL.md</parameter></invoke>',
            "<function_calls><invoke name='Bash'></invoke></function_calls>",
        ):
            leaked_claude = json.dumps(
                {
                    "type": "result",
                    "subtype": "success",
                    "is_error": False,
                    "result": leaked_snippet,
                    "modelUsage": {"claude-opus-5-5": {}},
                }
            )
            bad_claude = AUDIT.parse_cli_output("claude", leaked_claude, fallback_model="opus")
            self.assertFalse(bad_claude["valid"], leaked_snippet)
            self.assertTrue(any("leaked" in err for err in bad_claude["errors"]))

        truncated_claude = json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "stop_reason": "max_tokens",
                "permission_denials": [{"tool": "Write"}],
                "result": "Truncated output",
                "modelUsage": {"claude-opus-5-5": {}},
            }
        )
        bad_trunc_claude = AUDIT.parse_cli_output("claude", truncated_claude, fallback_model="opus")
        self.assertFalse(bad_trunc_claude["valid"])
        self.assertTrue(any("max_tokens" in err for err in bad_trunc_claude["errors"]))
        self.assertTrue(any("permission_denials" in err for err in bad_trunc_claude["errors"]))

        # Detect incomplete Codex stream missing turn.completed
        incomplete_codex = json.dumps(
            {"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": "Partial"}}
        )
        bad_codex = AUDIT.parse_cli_output("codex", incomplete_codex, fallback_model="gpt-6.2-sol")
        self.assertFalse(bad_codex["valid"])
        self.assertTrue(any("turn.completed" in err for err in bad_codex["errors"]))

        # Detect Codex stream where command_execution occurs after preamble agent_message without a final post-command response
        preamble_only_codex = "\n".join(
            [
                json.dumps({"type": "thread.started", "thread_id": "t-2"}),
                json.dumps({"type": "turn.started"}),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"id": "item_1", "type": "agent_message", "text": "I will read SKILL.md first."},
                    }
                ),
                json.dumps(
                    {
                        "type": "item.started",
                        "item": {"id": "item_2", "type": "command_execution", "command": "cat SKILL.md"},
                    }
                ),
                json.dumps(
                    {
                        "type": "item.completed",
                        "item": {"id": "item_2", "type": "command_execution", "command": "cat SKILL.md", "exit_code": 0},
                    }
                ),
                json.dumps({"type": "turn.completed", "usage": {"input_tokens": 100, "output_tokens": 20}}),
            ]
        )
        bad_preamble_codex = AUDIT.parse_cli_output("codex", preamble_only_codex, fallback_model="gpt-6.2-sol")
        self.assertFalse(bad_preamble_codex["valid"])
        self.assertTrue(any("final post-command response" in err for err in bad_preamble_codex["errors"]))

        # Detect truncated/corrupted AGY NDJSON stream (mid-stream drop before result event) and error events
        truncated_agy = "\n".join(
            [
                json.dumps({"event": "init", "init": {"model": "gemini-4-argon-medium"}}),
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {"step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "text_delta": "Partial"},
                    }
                ),
                '{"event":"step_update","step_update":{"broken_json":',
            ]
        )
        bad_trunc_agy = AUDIT.parse_cli_output("agy", truncated_agy, fallback_model="gemini-4-argon-medium")
        self.assertFalse(bad_trunc_agy["valid"])
        self.assertTrue(any("Invalid AGY stream-json line 3" in err for err in bad_trunc_agy["errors"]))
        self.assertTrue(any("did not finish with status='SUCCESS'" in err for err in bad_trunc_agy["errors"]))

        # Detect AGY identity trap from observed init.model even if caller claimed gemini
        trap_agy = "\n".join(
            [
                json.dumps({"event": "init", "init": {"model": "claude-opus-5-5-high"}}),
                json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "Analysis"}}),
            ]
        )
        trap_run = AUDIT.verify_tri_model_run(
            [
                {"slot": "codex", "model": "gpt-6.2-sol", "stdout": codex_stdout},
                {"slot": "claude", "model": "opus", "stdout": claude_stdout},
                {"slot": "agy", "model": "gemini-4-argon-medium", "stdout": trap_agy},
            ]
        )
        self.assertFalse(trap_run["valid"])
        self.assertTrue(any("Identity trap on 'agy'" in err for err in trap_run["errors"]))

        # Detect non-zero returncode in verify_tri_model_run manifest entry
        nonzero_rc_run = AUDIT.verify_tri_model_run(
            [
                {"slot": "codex", "model": "gpt-6.2-sol", "returncode": 124, "stdout": codex_stdout},
                {"slot": "claude", "model": "opus", "stdout": claude_stdout},
                {"slot": "agy", "model": "gemini-4-argon-medium", "stdout": agy_stdout},
            ]
        )
        self.assertFalse(nonzero_rc_run["valid"])
        self.assertTrue(any("non-zero returncode=124" in err for err in nonzero_rc_run["errors"]))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            (tmp_dir / "codex.jsonl").write_text(codex_stdout, encoding="utf-8")
            (tmp_dir / "claude.json").write_text(claude_stdout, encoding="utf-8")
            (tmp_dir / "agy.ndjson").write_text(agy_stdout, encoding="utf-8")
            manifest = tmp_dir / "manifest.json"
            manifest.write_text(
                json.dumps(
                    [
                        {"slot": "codex", "model": "gpt-6.2-sol", "stdout_path": "codex.jsonl"},
                        {"slot": "claude", "model": "opus", "stdout_path": "claude.json"},
                        {"slot": "agy", "model": "gemini-4-argon-medium", "stdout_path": "agy.ndjson"},
                    ]
                ),
                encoding="utf-8",
            )
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "verify-tri-run", str(manifest)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(json.loads(proc.stdout)["valid"])


if __name__ == "__main__":
    unittest.main()
