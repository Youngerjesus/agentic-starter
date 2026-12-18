# Agentic Starter

A project template for teams that use Codex, Claude Code, Gemini, or Antigravity. It gives agents a shared set of working rules, a place to record decisions, and the same offline checks to run before handing work to the next session.

[Create a repository from this template](https://github.com/Youngerjesus/agentic-starter/generate) · [Setup guide](GETTING_STARTED.md) · [System map](docs/system-map.md) · [Skill guide](docs/skill-routing.md) · [Document map](docs/document-map.md)

## Quick start

Create a repository from the template and clone your new repository. To try the starter itself, run the following commands with Git, Bash, and Python 3.12 or later.

```bash
git clone https://github.com/Youngerjesus/agentic-starter.git
cd agentic-starter
python3 -m venv .venv
export PYTHON="$PWD/.venv/bin/python"
"$PYTHON" -m pip install "pytest>=8.4,<9" pytest-xdist PyYAML "jsonschema>=4.18,<5"
scripts/verify
```

The expected summary is `4 ok, 0 failed`. The default checks run offline without a model account or API key. In a new shell, set `PYTHON` again from the repository root. Some Antigravity isolation tests use macOS system tools.

## Choose your agent

| Host | Instructions | Configuration |
| --- | --- | --- |
| Codex | [AGENTS.md](AGENTS.md) | [Models and concurrency](.codex/config.toml) · [Agents](.codex/agents/) · [Skills](.codex/skills/) |
| Claude Code | [CLAUDE.md](CLAUDE.md) | [Settings and protected-path hook](.claude/settings.json) · [Agents](.claude/agents/) · [Skills](.claude/skills/) |
| Gemini / Antigravity | [GEMINI.md](GEMINI.md) | [Shared skill paths](.agents/skills.json) · [Linked skills](.agents/skills/) |

Install and sign in to the host you plan to use. Check its model names, reasoning effort, and concurrency limits against your account and budget. Keep the hidden directories and relative symlinks together because some skills share files across hosts.

The shared instructions default to Korean responses. To change the language or project rules, edit `CLAUDE.md`, run `cp CLAUDE.md AGENTS.md`, and update the project name in `GEMINI.md`.

## Start a project

1. Describe the user, problem, and success criteria in [VISION.md](VISION.md). Replace this README with your project's setup, development, and test commands.
2. Put product code in [src/](src/README.md). Keep shared agent utilities such as the [agy login guard](scripts/agy_login/README.md) in `scripts/`.
3. Review the [tracking policy](GETTING_STARTED.md#first-rule). The starter ignores work under `requirements/`, `goal-requirements/`, `plans/`, and `contexts/` by default. Adjust [.gitignore](.gitignore) before sharing those files with teammates.
4. Store task artifacts in [.runtime/](.runtime/) under a folder for each task. Git can track these files, including logs. Check them for credentials, personal paths, and private conversations before staging.

For a first session, try this prompt.

> I want to import customers from a CSV file. Read VISION.md and ask how to handle duplicate rows and invalid email addresses. Draft acceptance criteria with sample inputs and expected results. Wait for approval before implementing anything or consulting another model.

| Task | Skills |
| --- | --- |
| Define the problem and a measurable outcome | [problem-solution-fit](.codex/skills/problem-solution-fit/SKILL.md) → [solution-refiner](.codex/skills/solution-refiner/SKILL.md) |
| Resolve open questions and document requirements | [grill-me](.claude/skills/grill-me/SKILL.md) → [requirement-clarifier](.claude/skills/requirement-clarifier/SKILL.md) |
| Write tests and investigate failures | [tdd-workflow](.codex/skills/tdd-workflow/SKILL.md) · [systematic-debugging](.claude/skills/systematic-debugging/SKILL.md) |
| Review changes and transfer context | [Codex review](.codex/skills/codex-review/SKILL.md) · [Claude review](.claude/skills/claude-review/SKILL.md) · [Agy review](.codex/skills/agy-review/SKILL.md) · [handoff](.codex/skills/handoff/SKILL.md) |

## Verification

| Command | Coverage |
| --- | --- |
| `scripts/verify` | Diff whitespace, shared imports, skill links, and module documentation |
| `scripts/verify --regression` | Full offline application regression suite |
| `scripts/verify --codex-tooling` | Codex agents, skills, and verification tools |
| `scripts/verify --claude-tooling` | Claude Code agents, skills, and verification tools |

Follow the [verification guide](docs/rules/verification.md) when adding application tests. After adding or renaming a skill, run `"$PYTHON" scripts/dev/sync_agents_skills.py` and commit any updated links.

## Optional integrations

- **[Agent Memory](.claude/skills/agent-memory/SKILL.md)** requires a separate installation and a registered project. Follow the [installation guide](.claude/skills/agent-memory/references/installation.md) to locate the external package and prepare PostgreSQL. Set `AGENT_MEMORY_SKILL_DIR` locally, run `.codex/skills/agent-memory/scripts/install --check`, then check `.codex/skills/agent-memory/scripts/am map --json` before recording decisions. The starter includes no database, session history, or scheduled jobs.
- **[Neon](.claude/skills/neon-mode/SKILL.md)** and [multi-model consultation](.codex/skills/multi-model-consultation/SKILL.md) can send material to external providers. Confirm the allowed inputs, credentials, and cost before use.
- **Playwright MCP** is opt-in. Review the command and package version in [.mcp.example.json](.mcp.example.json) before copying it to a local `.mcp.json`.

Keep secrets in your local environment and inspect `git diff --cached` before publishing. The login and review tests contain synthetic tokens for redaction checks.

## Credits and licenses

- [Anthropic Knowledge Work Plugins](https://github.com/anthropics/knowledge-work-plugins/tree/e91a134584eb798bac7fb0379358006a2b63b965) provided product, design, engineering, marketing, sales, and data review guidance adapted for project-local skills. [Apache 2.0](docs/licenses/anthropic-knowledge-work-plugins.txt)
- [Superpowers](https://github.com/obra/superpowers) by Jesse Vincent supplied debugging references, exercises, and scripts adapted for these hosts. [MIT](docs/licenses/obra-superpowers.txt)
- [gstack](https://github.com/garrytan/gstack) and [GBrain](https://github.com/garrytan/gbrain) by Garry Tan informed the review, benchmarking, memory, and skill optimization workflows. [MIT](docs/licenses/garrytan-gstack.txt)
- [Skills](https://github.com/mattpocock/skills) by Matt Pocock inspired the design interview in `grill-me`. [MIT](docs/licenses/mattpocock-skills.txt)
