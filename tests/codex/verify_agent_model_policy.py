#!/usr/bin/env python3
from pathlib import Path
import tomllib


ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / ".codex/config.toml"
AGENTS_DIR = ROOT / ".codex/agents"
EXPECTED_MODEL = "gpt-6.2-sol"
ASTRA_MODEL = "gpt-6.3-astra"
ORCHESTRATOR_ROLES = (
    "task-orchestrator",
    "codex-agy-task-orchestrator",
    "codex-review-orchestrator",
    "debug-parent-orchestrator",
    "performance-root",
)
TASK_ROLE_EFFORT = {
    "worker": "medium",
    "sonnet-worker": "medium",
    "agent-environment-designer": "medium",
    "refactoring-agent": "medium",
    "architecture-agent": "high",
}
ALLOWED_AGENT_ROLE_KEYS = frozenset(
    {
        "name",
        "description",
        "model",
        "model_reasoning_effort",
        "sandbox_mode",
        "developer_instructions",
        "nickname_candidates",
    }
)


def read_toml(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def is_reviewer(role: str) -> bool:
    return role == "reviewer" or role.endswith(("-reviewer", "-verifier", "-arbiter", "-challenger"))


def registered_reviewer_configs(config: dict) -> dict[str, Path]:
    reviewers: dict[str, Path] = {}
    for agent_name, registration in config.get("agents", {}).items():
        if not is_reviewer(agent_name):
            continue
        if not isinstance(registration, dict):
            raise AssertionError(f"{agent_name} registration must be a TOML table")
        config_file = registration.get("config_file")
        if not isinstance(config_file, str) or not config_file:
            raise AssertionError(f"{agent_name} must declare config_file")
        reviewers[agent_name] = CONFIG_PATH.parent / config_file
    if not reviewers:
        raise AssertionError("at least one registered reviewer is required")
    return reviewers


def assert_default_model_policy(config: dict) -> None:
    if config.get("model") != EXPECTED_MODEL:
        raise AssertionError(f"default model must be {EXPECTED_MODEL}")
    if config.get("model_reasoning_effort") != "medium":
        raise AssertionError("default model reasoning effort must be medium")


def assert_orchestrator_model_policy(config: dict) -> None:
    for name in ORCHESTRATOR_ROLES:
        registration = config.get("agents", {}).get(name)
        role_path = f"agents/{name}.toml"
        if not isinstance(registration, dict) or registration.get("config_file") != role_path:
            raise AssertionError(f"{name} must use its dedicated role config")
        role = read_toml(CONFIG_PATH.parent / role_path)
        if (role.get("model"), role.get("model_reasoning_effort")) != (ASTRA_MODEL, "high"):
            raise AssertionError(f"{name} must use {ASTRA_MODEL} at high reasoning")
        if name == "performance-root" and role.get("sandbox_mode") != "read-only":
            raise AssertionError("Performance Search Root must remain read-only")


def assert_advisor_model_policy() -> None:
    advisor = read_toml(AGENTS_DIR / "astra-strategic-advisor.toml")
    if (advisor.get("model"), advisor.get("model_reasoning_effort")) != ("gpt-6.2-astra", "high"):
        raise AssertionError("Astra Strategic Advisor must remain gpt-6.2-astra at high reasoning")
    if advisor.get("sandbox_mode") != "read-only":
        raise AssertionError("Astra Strategic Advisor must remain read-only")


def assert_reviewer_model_policy(config: dict) -> None:
    reviewer_configs = registered_reviewer_configs(config)

    failures: list[str] = []
    for agent_name, path in sorted(reviewer_configs.items()):
        if not path.is_file():
            failures.append(f"{agent_name}: missing {path.relative_to(ROOT)}")
            continue
        agent = read_toml(path)
        if agent.get("model") != ASTRA_MODEL:
            failures.append(f"{agent_name}: model must be {ASTRA_MODEL}")
        if agent.get("model_reasoning_effort") != "high":
            failures.append(f"{agent_name}: model_reasoning_effort must be high")
    if failures:
        raise AssertionError("reviewer model policy violations: " + "; ".join(failures))


def assert_all_agent_model_policy(config: dict) -> None:
    configured = {path.stem: path for path in AGENTS_DIR.glob("*.toml")}

    failures: list[str] = []
    for role in TASK_ROLE_EFFORT:
        registration = config["agents"].get(role, {})
        if role not in configured or registration.get("config_file") != f"agents/{role}.toml":
            failures.append(f"{role}: missing dedicated role configuration")
    for role, path in sorted(configured.items()):
        if role in ORCHESTRATOR_ROLES or role == "astra-strategic-advisor":
            continue
        agent = read_toml(path)
        reviewer = is_reviewer(role)
        effort = "high" if reviewer else TASK_ROLE_EFFORT.get(role)
        expected_model = ASTRA_MODEL if effort else EXPECTED_MODEL
        if agent.get("model") != expected_model:
            failures.append(f"{role}: model must be {expected_model}")
        if effort and agent.get("model_reasoning_effort") != effort:
            failures.append(f"{role}: model_reasoning_effort must be {effort}")
    if failures:
        raise AssertionError("agent model policy violations: " + "; ".join(failures))


def assert_all_agent_role_toml_schema() -> None:
    configured = {path.stem: path for path in AGENTS_DIR.glob("*.toml")}

    failures: list[str] = []
    for role, path in sorted(configured.items()):
        agent = read_toml(path)
        unknown = sorted(set(agent.keys()) - ALLOWED_AGENT_ROLE_KEYS)
        if unknown:
            failures.append(f"{role}: unsupported Codex agent TOML keys {unknown}")
        for key, value in sorted(agent.items()):
            if key not in ALLOWED_AGENT_ROLE_KEYS:
                continue
            if key == "nickname_candidates":
                if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                    failures.append(f"{role}: nickname_candidates must be a list of strings")
            elif not isinstance(value, str):
                failures.append(f"{role}: {key} must be a string")
    if failures:
        raise AssertionError("agent role TOML schema violations: " + "; ".join(failures))


def assert_oac_verifier_registration(config: dict) -> None:
    registration = config.get("agents", {}).get("oac-verifier")
    if not isinstance(registration, dict):
        raise AssertionError("oac-verifier must remain registered")
    if registration.get("config_file") != "agents/oac-verifier.toml":
        raise AssertionError("oac-verifier must use its dedicated role config")
    role = read_toml(CONFIG_PATH.parent / registration["config_file"])
    if role.get("name") != "OAC Verifier" or role.get("sandbox_mode") != "read-only":
        raise AssertionError("OAC Verifier must retain its dedicated name and read-only sandbox")


def assert_testing_reviewer_rejects_timing_dependent_success_proof(config: dict) -> None:
    registration = config.get("agents", {}).get("testing-reviewer")
    if not isinstance(registration, dict):
        raise AssertionError("testing-reviewer must remain registered")
    config_file = registration.get("config_file")
    if not isinstance(config_file, str):
        raise AssertionError("testing-reviewer must declare a config_file")
    reviewer = read_toml(CONFIG_PATH.parent / config_file)
    instructions = reviewer.get("developer_instructions")
    if not isinstance(instructions, str):
        raise AssertionError("testing-reviewer instructions must be a string")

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
    config = read_toml(CONFIG_PATH)
    assert_default_model_policy(config)
    assert_orchestrator_model_policy(config)
    assert_advisor_model_policy()
    assert_reviewer_model_policy(config)
    assert_all_agent_model_policy(config)
    assert_all_agent_role_toml_schema()
    assert_oac_verifier_registration(config)
    assert_testing_reviewer_rejects_timing_dependent_success_proof(config)
    print("agent model policy verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
