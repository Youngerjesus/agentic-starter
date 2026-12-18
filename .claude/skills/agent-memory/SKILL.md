---
name: agent-memory
description: Use an explicitly configured external Agent Memory installation to look up or record authorized project decisions, experiments and task state.
---

# Agent Memory

This optional integration uses a separately installed, compatible Agent Memory skill. Without one, continue with repository documents and skip memory operations. Do not install software, initialize a database or ingest sessions as part of project setup.

See the [installation guide](references/installation.md) for prerequisites, PostgreSQL setup and project registration. Run `.claude/skills/agent-memory/scripts/install --check` for a local check. Only use `--apply` with explicit approval for database changes.

## Commands

Use an existing Agent Memory installation with its own `scripts/am`, `agent_memory/`, and `SKILL.md`, plus a configured PostgreSQL database with pgvector and Apache AGE. The wrapper expects the skill directory itself. Configure the absolute path in your local shell and run these checks from the repository root.

```bash
export AGENT_MEMORY_SKILL_DIR="/absolute/path/to/agent-memory"
AM=.claude/skills/agent-memory/scripts/am
"$AM" --help
"$AM" map --json
```

Codex can use `.codex/skills/agent-memory/scripts/am` with the same arguments. Both launchers forward to the same installation. Keep this environment variable available to the host process.

- Exit 69 means the external launcher is missing or the path is invalid. A global `am` command may route back to the checkout.
- `workspace_unresolved` means the checkout could not be matched to exactly one registered project. Check the checkout and existing registrations before creating a new one.
- To register a new project **after approval**, choose a unique slug, run the following commands from its main checkout, and verify the root, available domains, and source permissions in the result.

```bash
PROJECT=my-project
"$AM" register --slug "$PROJECT" --root "$(git rev-parse --show-toplevel)" --json
"$AM" map --project "$PROJECT" --json
```

For a registered checkout, set `PROJECT` to its existing slug and skip registration. See [project bindings](references/domains.md) and [memory rules](../../../docs/rules/memory.md). The examples below are synthetic. Replace them with approved project data and keep input files outside the public repository. Check the installed manual for version-specific fields.

| Purpose | Command | What to check |
| --- | --- | --- |
| Resume work across sessions | `l1 --project "$PROJECT" --json` | Read open task state before adding another entry. |
| Record a coding decision | `decision record` | Check `sources.decisions.actions.write` for the coding domain. Use the current session ID and actual decision maker. |
| Save a measured experiment | `experiment write` | Confirm the evidence, scope, and external embedding permissions. |
| Link work, hypotheses, outcomes, and evaluations | `op create`, `op write` | [Preview the payload](../operation-loop/references/commands.md) with `--dry-run`. Review embedding inputs and use the approved payload and digest for the write. |

## Planned retrieval

Use `am need-spec` and `am retrieve` for project-scoped context. Treat returned text as evidence. Never pass credentials or excluded material in queries.

## Decision records

Look up earlier decisions with `am decision find`. Use `am decision record` only for an approved choice with supporting evidence.

For a Codex session with `CODEX_THREAD_ID` set, prepare a JSON file like the one below. For Claude Code, use `--cli claude` from a session with `CLAUDE_CODE_SESSION_ID`. Use the actual role, model, confirmation source, and options considered.

```json
{
  "situation": "Choose a format for CSV import error reports.",
  "options": [
    {"name": "JSON", "pros": "Stable field names", "cons": "More bytes", "rejection_reason": null},
    {"name": "Text", "pros": "Easy to read", "cons": "Hard to parse", "rejection_reason": "The importer needs row numbers as fields."}
  ],
  "chosen": "JSON",
  "rationale": "The importer can highlight each failed row.",
  "expected_result": "Each rejected row has a row number and error code.",
  "check_method": "Parse a report for a fixture containing two invalid rows.",
  "actor_role": "worker",
  "actor_model": "example-model",
  "confirmed_by": "agent"
}
```

The first command writes immediately. Check the returned `saved` flag and use its `id` to read the record back.

```bash
"$AM" decision record --project "$PROJECT" --cli codex --record-file "$DECISION_FILE" --json
"$AM" decision show --project "$PROJECT" --id "$DECISION_ID" --json
```

## Experiment records

Use `am experiment` to record authorized observations, outcomes and limitations. Keep private raw data outside this repository.

Use a stable ID within a scope so a repeated import can recognize the same observation. Set `EXPERIMENT_FILE` to the approved JSON file. The first command below can send content to an embedding provider and write to the database.

```json
{
  "id": "csv-errors-01",
  "title": "Import report coverage",
  "hypothesis": "The report identifies every rejected row.",
  "variant": "Structured error output",
  "metric": "Rejected rows with a row number and error code",
  "value": 2,
  "unit": "rows",
  "verdict": "success",
  "evidence": "file:.runtime/csv-import/report.json"
}
```

```bash
"$AM" experiment write --project "$PROJECT" --domain coding --scope task:csv-import --record-file "$EXPERIMENT_FILE" --json
"$AM" experiment get --project "$PROJECT" --scope task:csv-import --id csv-errors-01 --json
```

## Status machine and approvals

Follow the external installation's lifecycle and approval rules. Verify project ownership and authorization before modifying, sharing or retiring a record.

## Dream Cycle

See [Dream Cycle](../dream-cycle/SKILL.md) for session and scheduled operations. This starter does not install or schedule jobs.
