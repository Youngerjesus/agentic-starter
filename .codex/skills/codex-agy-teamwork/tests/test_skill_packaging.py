from __future__ import annotations

from pathlib import Path
import tomllib


def parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise ValueError("Skill file must begin with YAML frontmatter")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise ValueError("Skill file must close YAML frontmatter")
    return dict(
        line.split(": ", 1)
        for line in text[4:end].splitlines()
        if ": " in line
    )


def test_discoverable_metadata_and_role_registration_parse() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (repo_root / '.codex/skills/codex-agy-teamwork/SKILL.md').read_text()
    config = tomllib.loads((repo_root / '.codex/config.toml').read_text())
    assert parse_frontmatter(skill)['name'] == 'codex-agy-teamwork'
    assert config['agents']['codex-agy-task-orchestrator']['description']


def test_skill_owns_runtime_package_and_tests() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill_root = repo_root / ".codex" / "skills" / "codex-agy-teamwork"

    assert (skill_root / "scripts" / "codex_agy_teamwork" / "cli.py").is_file()
    assert (skill_root / "tests" / "test_skill_packaging.py").is_file()
    assert not (repo_root / "src" / "codex_agy_teamwork").exists()
    assert not (repo_root / "tests" / "codex_agy_teamwork").exists()


def test_single_state_workflow_keeps_completion_authority_with_root() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (
        repo_root / ".codex" / "skills" / "codex-agy-teamwork" / "SKILL.md"
    ).read_text(encoding="utf-8")

    assert "There is no separate external provider review" in skill
    assert "`round-state.json` is the only progression authority" in skill
    assert "Codex PASS does not close an existing blocker" in skill
    assert "The Harness never self-certifies requirement completion" in skill
    assert "Post-completion audit and admission lifecycle" in skill
    assert "scripts/codex-agy-teamwork audit" in skill
    assert "scripts/codex-agy-teamwork reopen" in skill


def test_non_blocking_cro_findings_can_complete_cleanly_without_admitting_a_blocker() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (
        repo_root / ".codex" / "skills" / "codex-agy-teamwork" / "SKILL.md"
    ).read_text(encoding="utf-8")
    role = tomllib.loads(
        (
            repo_root
            / ".codex"
            / "agents"
            / "codex-agy-task-orchestrator.toml"
        ).read_text(encoding="utf-8")
    )

    assert (
        "A CRO `FINDINGS` result may conclude `CLEAN` only when every finding has an "
        "evidence-backed `REJECT`, `DOWNGRADE`, `OUT_OF_SCOPE`, `DUPLICATE`, or `RESOLVED` decision; "
        "an admitted finding remains an open blocker."
    ) in skill
    assert (
        "A CRO `FINDINGS` result may conclude `CLEAN` only when every finding has an "
        "evidence-backed `REJECT`, `DOWNGRADE`, `OUT_OF_SCOPE`, `DUPLICATE`, or `RESOLVED` decision; "
        "an admitted finding remains an open blocker."
    ) in role["developer_instructions"]
    assert (
        "all accepted-contract-required tests and verification pass under the project's scope-aware "
        "verification rules; unrelated test suites are not mandatory"
        in role["developer_instructions"]
    )


def test_root_visible_round_completion_waits_for_the_entire_logical_cycle_to_settle() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (
        repo_root / ".codex" / "skills" / "codex-agy-teamwork" / "SKILL.md"
    ).read_text(encoding="utf-8")
    role = tomllib.loads(
        (
            repo_root
            / ".codex"
            / "agents"
            / "codex-agy-task-orchestrator.toml"
        ).read_text(encoding="utf-8")
    )

    contract = (
        "A Root-visible round completion report is emitted only after the entire logical cycle "
        "settles: Agy -> FROZEN -> independent CRO -> operational finding classification -> any "
        "needed Arbiter decision and repair routing/repair closure, including a fresh independent "
        "CRO review if repair changed the candidate. FROZEN alone is not round completion, and CRO "
        "completion with an unresolved finding disposition is not round completion. Immediate "
        "mid-cycle Root escalation is limited to a concrete problem or Root-owned judgment; after "
        "Root resolves and hands back the matter, the Task Orchestrator continues the same cycle."
    )

    assert contract in skill
    assert contract in role["developer_instructions"]



def test_watchdog_prompt_distinguishes_cleanup_from_interruption() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (
        repo_root / ".codex" / "skills" / "codex-agy-teamwork" / "SKILL.md"
    ).read_text(encoding="utf-8")

    assert "actual Harness parser error" in skill
    assert "quiescence" in skill
    assert "before acknowledged finish" in skill
    assert "after acknowledged finish" in skill
    assert "must not bypass a gate, resume work, or mutate Harness state" in skill
    assert "The watchdog never resumes work" in skill


def test_task_orchestrator_owns_event_based_watchdog_boundary() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (
        repo_root / ".codex" / "skills" / "codex-agy-teamwork" / "SKILL.md"
    ).read_text(encoding="utf-8")
    config = tomllib.loads(
        (repo_root / ".codex" / "config.toml").read_text(encoding="utf-8")
    )
    role_path = repo_root / ".codex" / "agents" / "codex-agy-task-orchestrator.toml"

    assert "Task Orchestrator owns the watchdog" in skill
    assert "Unchanged healthy liveness is silent" in skill
    assert "PASS/finish, every phase transition, parser error, or abnormal exit/state-process mismatch" in skill
    assert "one no-progress notification only at ten minutes per continuous episode" in skill
    assert "only material lifecycle progress resets that episode" in skill
    assert "does not wake Root with periodic watchdog liveness" in skill
    assert "Root receives only an actual issue or judgment need, a Root-requiring phase transition, or a concise end-of-round summary" in skill
    assert "Root invokes CRO read-only against the frozen candidate" not in skill
    assert "Root's direct CRO review" not in skill
    assert "reframe needs, or any continuation decision to Root" not in skill

    registration = config["agents"]["codex-agy-task-orchestrator"]
    assert registration["config_file"] == "agents/codex-agy-task-orchestrator.toml"

    role = tomllib.loads(role_path.read_text(encoding="utf-8"))
    assert role["name"] == "Codex Agy Task Orchestrator"
    assert role["model"] == "gpt-6.3-astra"
    assert role["model_reasoning_effort"] == "high"
    instructions = role["developer_instructions"]
    assert "do not implement" in instructions
    assert "do not manage Agy internal Workers or Reviewers" in instructions
    assert "do not forward recurring heartbeat" in instructions
    assert "must not substitute for CRO review" in instructions
    assert "admit arbitrary out-of-scope findings" in instructions
    assert "independent CRO" in instructions


def test_incident_solver_routing_preserves_root_and_agy_boundaries() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (repo_root / ".codex/skills/codex-agy-teamwork/SKILL.md").read_text(encoding="utf-8")
    config = tomllib.loads((repo_root / ".codex/config.toml").read_text(encoding="utf-8"))
    task = tomllib.loads((repo_root / ".codex/agents/codex-agy-task-orchestrator.toml").read_text(encoding="utf-8"))
    solver_path = repo_root / ".codex/agents/codex-agy-solver.toml"
    assert config["agents"]["codex-agy-solver"]["config_file"] == "agents/codex-agy-solver.toml"
    solver = tomllib.loads(solver_path.read_text(encoding="utf-8"))
    astra = tomllib.loads((repo_root / ".codex/agents/astra-strategic-advisor.toml").read_text(encoding="utf-8"))
    cro = tomllib.loads((repo_root / ".codex/agents/codex-review-orchestrator.toml").read_text(encoding="utf-8"))
    allowed_keys = {
        "name",
        "description",
        "model",
        "model_reasoning_effort",
        "sandbox_mode",
        "developer_instructions",
        "nickname_candidates",
    }
    assert solver["model"] == "gpt-6.2-sol"
    for role_doc in (task, solver, astra, cro):
        assert set(role_doc.keys()) <= allowed_keys
        assert "agy_provider_dispatch_eligible" not in role_doc

    for contract in (skill, task["developer_instructions"]):
        assert "Task Orchestrator resolves routine issues within its delegated scope" in contract
        assert "Root handles a simple reserved decision directly" in contract
        assert "one incident-scoped Solver" in contract
        assert "Task Orchestrator continues the same cycle" in contract
        assert "task identity, round and phase" in contract
        assert "candidate digest when frozen" in contract
        assert "unavailable during `PRODUCING`" in contract

    instructions = solver["developer_instructions"]
    assert "Task Orchestrator owns in-scope issue retain, verified close, and duplicate merge decisions" in instructions
    assert "Root retains reserved decisions" in instructions
    assert "read-only Astra Strategic Advisor" in instructions
    assert "Revalidate those available identities" in instructions
    assert "candidate digest is unavailable then" in instructions
    assert "Do not mutate the Agy canonical workspace or frozen candidate" in instructions
    assert "Do not bypass Harness, Agy, or CRO gates" in instructions
    assert "requesting Root or incident-scoped Solver" in astra["developer_instructions"]
    assert "Root-reserved judgment for the Solver to route to Root" in astra["developer_instructions"]


def test_deterministic_watch_is_agy_only_and_cro_reports_to_task_orchestrator() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (
        repo_root / ".codex" / "skills" / "codex-agy-teamwork" / "SKILL.md"
    ).read_text(encoding="utf-8")
    role = tomllib.loads(
        (
            repo_root
            / ".codex"
            / "agents"
            / "codex-agy-task-orchestrator.toml"
        ).read_text(encoding="utf-8")
    )
    instructions = role["developer_instructions"]

    for contract in (skill, instructions):
        assert "exactly one background `watch`" in contract
        assert "scripts/codex-agy-teamwork watch --task-id TASK" in contract
        assert "watch uses no model" in contract
        assert "never spawn/delegate a Watchdog subagent" in contract or "Never spawn/delegate a Watchdog subagent" in contract
        assert "`exec_command`" in contract and "`write_stdin`" in contract
        assert "no greater than 60000" in contract
        assert "do not end the turn expecting" in contract or "never end your turn expecting" in contract
        assert "not the Watchdog itself" in contract
        assert "checks at intervals no longer than 60 seconds" in contract
        assert "checks no more often than every 60 seconds" not in contract
        assert "reports only to the Task Orchestrator" in contract
        assert "Unchanged healthy liveness is silent" in contract
        assert "PASS/finish, every phase transition, parser error, or abnormal exit/state-process mismatch" in contract
        assert "one no-progress notification only at ten minutes per continuous episode" in contract
        assert "only material lifecycle progress resets that episode" in contract
        assert "must not forward recurring heartbeat or periodic liveness to Root" in contract
        assert "on Agy finish→FROZEN or an Agy terminal state" in contract
        assert "immediately terminates" in contract
        assert "must not remain live during CRO review, arbitration, or repair-idle phases" in contract
        assert "CRO completion or failure reports directly to the Task Orchestrator" in contract

    assert not list((repo_root / ".codex" / "agents").glob("*watchdog*.toml"))


def test_task_orchestrator_role_registration_is_valid_toml() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    role = tomllib.loads((repo_root / '.codex/agents/codex-agy-task-orchestrator.toml').read_text())
    assert role['name'] == 'Codex Agy Task Orchestrator'
    assert 'agy_provider_dispatch_eligible' not in role
    assert set(role.keys()) <= {
        'name',
        'description',
        'model',
        'model_reasoning_effort',
        'sandbox_mode',
        'developer_instructions',
        'nickname_candidates',
    }


def test_root_delegates_substantial_incident_and_hands_back_same_cycle() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    skill = (
        repo_root / ".codex" / "skills" / "codex-agy-teamwork" / "SKILL.md"
    ).read_text(encoding="utf-8")
    role = tomllib.loads(
        (
            repo_root
            / ".codex"
            / "agents"
            / "codex-agy-task-orchestrator.toml"
        ).read_text(encoding="utf-8")
    )

    assert "Root handles a simple reserved decision directly" in skill
    assert "Root handles a simple reserved decision directly" in role["developer_instructions"]
    assert "one incident-scoped Solver" in skill
    assert "one incident-scoped Solver" in role["developer_instructions"]
    assert "Task Orchestrator continues the same cycle" in skill
    assert "Task Orchestrator continues the same cycle" in role["developer_instructions"]
