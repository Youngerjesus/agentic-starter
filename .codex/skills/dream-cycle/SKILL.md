---
name: dream-cycle
description: "Run the agent-memory Dream Cycle from Codex (requirement 056, AC-009): the session stage at session end (through reflect) and the nightly stage, check its liveness, and keep in-progress task state in L1. Use when a Codex session ends, when asked to run or check the nightly memory job, or to record, read or close in-progress task state (L1)."
---

# Dream Cycle for Codex

The same `am dream` as Claude Code, through the Codex wrapper. The full procedure (stages, outputs, exit codes, launchd job, L1 commands) is `.claude/skills/dream-cycle/SKILL.md`; read it before the first use.

## Workflow

```bash
AM=.codex/skills/agent-memory/scripts/am
$AM dream --stage session --llm codex --json    # session end: local only, never blocks reflect
$AM dream --status --json                       # read-only liveness; show `liveness.anomalies`
$AM dream --stage night --dry-run --json        # window, CLI and queue sizes; nothing written
$AM dream --stage night --project <slug> --only-stages lessons --dry-run --json   # named stages only; thresholds and limits shown
```

- Confirm the intended projects with `--dry-run` and inspect `projects[]` in the final result. A full night covers registered projects subject to the configured exclusions. `--project <slug>` scopes the run to one project.
- Exit 21 means another night holds the lock of a project this night covers (per-project lock and cursor, migration 35). Thresholds, night caps, the runner (`[night_runner]`, `--llm CLI[:MODEL]`) and the session kinds the model stages read (`[analysis_session_kinds]`, default Claude main only) are config.toml tables; `--only-stages` and `--no-caps` are explained in `.claude/skills/dream-cycle/SKILL.md`.
- On a non-zero exit, report the `error` in one line, run `$AM dream --status --json`, show its anomalies and continue.
- L1: set with `$AM write ... --layer L1 --scope task --scope-key <task> --status active`, get with `$AM l1 --project <slug>`, clear with `$AM l1-close --project <slug> --scope-key <task>`.
- For a status request, read `$AM dream --status --json`, `$AM observe --status --project <slug> --json` and the newest `report.md`. Report the night's result and available observer findings in plain Korean, including any missing or stale report.
- After an approved night workflow that includes manual observation, or when the owner explicitly requests an observer run, run `$AM observe --project <slug> --json` once per covered project after the night leaves `running`. When the scheduled observer is active, use its saved report and status for routine follow-up. See the Claude copy, "After a night: observer report".

## Anti-Patterns

The owner loads, enables and writes the launchd job.
