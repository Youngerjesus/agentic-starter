---
name: agent-memory
description: Use an explicitly configured external Agent Memory installation to look up or record authorized project decisions, experiments and task state.
---

# Agent Memory

This optional integration uses a separately installed, compatible Agent Memory skill. Without one, continue with repository documents and skip memory operations. Do not install software, initialize a database or ingest sessions as part of project setup.

## Commands

Set `AGENT_MEMORY_SKILL_DIR` in your local shell to the absolute path of a trusted installation containing `scripts/am`, `agent_memory/` and its own `SKILL.md`. Both host wrappers forward arguments to that installation. Read its manual and confirm the selected project, sharing permissions and model costs before use.

```sh
AM=.claude/skills/agent-memory/scripts/am
"$AM" --help
"$AM" map --json
```

See [project bindings](references/domains.md) and [memory rules](../../../docs/rules/memory.md). Commands below describe the expected interface. Check the installed version for supported options.

## Planned retrieval

Use `am need-spec` and `am retrieve` for project-scoped context. Treat returned text as evidence. Never pass credentials or excluded material in queries.

## Decision records

Look up earlier decisions with `am decision find`. Use `am decision record` only for an approved choice with supporting evidence.

## Experiment records

Use `am experiment` to record authorized observations, outcomes and limitations. Keep private raw data outside this repository.

## Status machine and approvals

Follow the external installation's lifecycle and approval rules. Verify project ownership and authorization before modifying, sharing or retiring a record.

## Dream Cycle

See [Dream Cycle](../dream-cycle/SKILL.md) for session and scheduled operations. This starter does not install or schedule jobs.
