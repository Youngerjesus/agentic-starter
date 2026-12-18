#!/usr/bin/env python3
import json
from pathlib import Path
import tomllib

import yaml


ROOT = Path(__file__).resolve().parents[2]
SETTINGS_PATH = ROOT / ".claude/settings.json"
AGENTS_DIR = ROOT / ".claude/agents"
EXPECTED_MODEL = "opus"
ADVISOR_MODEL = "fable"
SONNET_WORKER_MODEL = "claude-sonnet-5-5"
REVIEW_SIDE_ROLES = {
    "acceptance-criteria-specificity-reviewer",
    "claude-review-orchestrator",
    "debug-causal-synthesis-reviewer",
    "debug-verifier",
    "grill-me-handoff-reviewer",
    "implementation-finding-arbiter",
    "oac-verifier",
    "performance-arbiter",
    "performance-challenger",
    "performance-reviewer",
    "performance-verifier",
    "problem-solution-fit-challenger",
    "problem-solution-fit-synthesis-reviewer",
    "reference-fidelity-reviewer",
    "requirement-adversary-reviewer",
    "requirement-clarifier-post-draft-reviewer",
    "requirement-outcome-reviewer",
    "requirement-finding-arbiter",
    "requirement-shortcut-substitution-reviewer",
    "review-scope-arbiter",
    "reviewer",
    "root-cause-solution-reviewer",
    "scenario-reviewer",
    "security-reviewer",
    "solution-refiner-reviewer",
    "testing-reviewer",
    "thinking-in-systems-reviewer",
    "visual-qa-reviewer",
}


def read_agent(path: Path) -> dict:
    """Parse a Claude Code subagent file: YAML frontmatter plus the prompt body."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise AssertionError(f"{path.relative_to(ROOT)} must start with YAML frontmatter")
    header, separator, body = text[4:].partition("\n---\n")
    if not separator:
        raise AssertionError(f"{path.relative_to(ROOT)} has unterminated frontmatter")
    agent = yaml.safe_load(header)
    agent["prompt"] = body.strip()
    return agent


def is_read_only(agent: dict) -> bool:
    write_tools = {"Edit", "Write", "NotebookEdit"}
    if "tools" in agent:
        return not write_tools & {tool.strip() for tool in agent["tools"].split(",")}
    disallowed = {tool.strip() for tool in agent.get("disallowedTools", "").split(",")}
    return write_tools <= disallowed


def load_agents() -> dict[str, dict]:
    agents = {path.stem: read_agent(path) for path in sorted(AGENTS_DIR.glob("*.md"))}
    if not agents:
        raise AssertionError("at least one registered agent is required")
    for stem, agent in agents.items():
        if agent.get("name") != stem:
            raise AssertionError(f"{stem}: frontmatter name must match the file name")
        if not isinstance(agent.get("description"), str) or not agent["description"].strip():
            raise AssertionError(f"{stem}: description is required")
        if not agent["prompt"]:
            raise AssertionError(f"{stem}: prompt body is required")
    return agents


def assert_default_model_policy(settings: dict) -> None:
    if settings.get("model") != EXPECTED_MODEL:
        raise AssertionError(f"default model must be {EXPECTED_MODEL}")
    if settings.get("effortLevel") != "medium":
        raise AssertionError("default effort level must be medium")
    if settings.get("env", {}).get("CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH") != "4":
        raise AssertionError("nested subagent depth must stay at the inherited limit of 4")


def assert_outer_orchestrator_model_policy(agents: dict[str, dict]) -> None:
    role = agents.get("claude-agy-task-orchestrator")
    if role is None:
        raise AssertionError("claude-agy-task-orchestrator must remain registered")
    if (role.get("model"), role.get("effort")) != ("opus", "medium"):
        raise AssertionError("Task Orchestrator must use opus at medium effort")

    advisor = agents["astra-strategic-advisor"]
    if (advisor.get("model"), advisor.get("effort")) != ("fable", "high"):
        raise AssertionError("Astra Strategic Advisor must use fable at high effort")
    if not is_read_only(advisor):
        raise AssertionError("Astra Strategic Advisor must remain read-only")


def assert_performance_root_model_policy(agents: dict[str, dict]) -> None:
    role = agents.get("performance-root")
    if role is None:
        raise AssertionError("performance-root must remain registered")
    if (role.get("model"), role.get("effort"), is_read_only(role)) != ("opus", "high", True):
        raise AssertionError("Performance Search Root must use opus high with read-only coordination")


def assert_all_agent_model_policy(agents: dict[str, dict]) -> None:
    missing_review_roles = REVIEW_SIDE_ROLES - agents.keys()
    if missing_review_roles:
        raise AssertionError(f"missing review-side roles: {sorted(missing_review_roles)}")

    failures: list[str] = []
    for role, agent in sorted(agents.items()):
        expected_model = ADVISOR_MODEL if role == "astra-strategic-advisor" else SONNET_WORKER_MODEL if role == "sonnet-worker" else EXPECTED_MODEL
        if agent.get("model") != expected_model:
            failures.append(f"{role}: model must be {expected_model}")
        high = REVIEW_SIDE_ROLES | {"astra-strategic-advisor", "performance-root"}
        expected_effort = "high" if role in high or role.endswith("-reviewer") else "medium"
        if agent.get("effort") != expected_effort:
            failures.append(f"{role}: effort must be {expected_effort}")
    if failures:
        raise AssertionError("agent model policy violations: " + "; ".join(failures))


def assert_oac_verifier_registration(agents: dict[str, dict]) -> None:
    role = agents.get("oac-verifier")
    if role is None:
        raise AssertionError("oac-verifier must remain registered")
    if not is_read_only(role):
        raise AssertionError("OAC Verifier must remain read-only")


def assert_testing_reviewer_rejects_timing_dependent_success_proof(agents: dict[str, dict]) -> None:
    reviewer = agents.get("testing-reviewer")
    if reviewer is None:
        raise AssertionError("testing-reviewer must remain registered")
    instructions = reviewer["prompt"]

    policies: list[dict] = []
    remaining = instructions
    while "```toml" in remaining:
        _, _, after_start = remaining.partition("```toml")
        body, delimiter, remaining = after_start.partition("```")
        if not delimiter:
            raise AssertionError("unterminated TOML policy block in testing-reviewer instructions")
        policies.append(tomllib.loads(body))
    timing_policies = [
        policy["testing_review"]["timing_dependent_success"]
        for policy in policies
        if isinstance(policy.get("testing_review"), dict)
        and isinstance(policy["testing_review"].get("timing_dependent_success"), dict)
    ]
    if len(timing_policies) != 1:
        raise AssertionError("testing-reviewer must expose exactly one timing-success policy")
    policy = timing_policies[0]
    expected = {
        "finding_severity": "BLOCK",
        "forbidden_success_evidence": {"elapsed_time", "sleep", "grace_period", "finishes_within_threshold"},
        "permitted_success_evidence": {"event", "barrier", "state", "receipt", "injected_observer"},
        "timeouts_allowed_only_for": "failure_bounds",
    }
    actual = {
        "finding_severity": policy.get("finding_severity"),
        "forbidden_success_evidence": set(policy.get("forbidden_success_evidence", [])),
        "permitted_success_evidence": set(policy.get("permitted_success_evidence", [])),
        "timeouts_allowed_only_for": policy.get("timeouts_allowed_only_for"),
    }
    if actual != expected:
        raise AssertionError(f"testing-reviewer timing-success policy mismatch: {actual!r}")


def main() -> int:
    agents = load_agents()
    assert_default_model_policy(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
    assert_outer_orchestrator_model_policy(agents)
    assert_performance_root_model_policy(agents)
    assert_all_agent_model_policy(agents)
    assert_oac_verifier_registration(agents)
    assert_testing_reviewer_rejects_timing_dependent_success_proof(agents)
    print("agent model policy verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
