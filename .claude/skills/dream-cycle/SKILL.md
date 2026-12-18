---
name: dream-cycle
description: "Run the agent-memory Dream Cycle (requirement 056, AC-009): the session stage at session end (through reflect) and the nightly stage (launchd 03:30 KST), each a probe -> (night: auto-memory import) -> ingest -> Memory Analyzer -> (night: Memory Organizer -> L0 TTL cleanup) run with one `runs` row; check its liveness; keep in-progress task state in L1. Use when a session ends, when asked to run or check the nightly memory job, to install or remove its launchd job, or to record, read or close in-progress task state (L1)."
---

# Dream Cycle

Requires a compatible external [Agent Memory installation](../agent-memory/SKILL.md). Skip these steps when it is unavailable. Follow the installed manual for exit codes, stage details, and scheduling.

```bash
AM=.claude/skills/agent-memory/scripts/am      # Codex: .codex/skills/agent-memory/scripts/am
```

## Workflow

### Session stage (session end, local only)

`reflect` runs this once per session; it never blocks reflect.

```bash
$AM dream --stage session --llm claude --json          # Codex sessions: --llm codex
```

- Probe, then ingest of the ending session up to its current end (its own ledger segment; the night resumes from that offset), then the Analyzer on that session's segments. No Organizer, no purge, and it never moves the night window.
- Defaults: the project holding the current folder, the newest transcript of `--llm` under it (`--session <id>` to name one).
- Output: `run` (state, token totals per role from `llm_calls`), `projects[].analysis`, `anomalies`, `liveness`.
- Show `liveness.anomalies` to the user when not empty (no night run yet, heartbeat older than 26 h, last night failed or stale, a running row past its deadline, a wrapper marker without a run row, `cursor_stalled`). On a non-zero exit, report the `error` in one line, run `$AM dream --status --json` and show its `liveness.anomalies`, and carry on.

## Night stage (launchd, 03:30 KST)

```bash
$AM dream --stage night --dry-run --json   # window, CLI, queue sizes; no run row, no model call, no write
$AM dream --stage night --project <slug> --only-stages lessons --json   # named stages only (any of the 19), cursor untouched
$AM dream --stage night --no-caps --dry-run --json      # what an uncapped night would do
$AM dream --stage night --json             # what the launchd wrapper runs
$AM dream --status --json                  # read-only liveness
```

Projects: A full night covers registered projects, subject to the configured exclusions. Use `--project <slug>` to run one project. Use `--dry-run` to confirm the planned scope, and check `projects[]` in the result for each intended project.

Stages: probe -> auto-memory import per project (`automem.import_notes`: new or edited Claude auto-memory notes -> L2 candidates; idempotent; a failure is an anomaly) -> ingest of the window `[last successful night's window_end, now)` per registered project -> L0 backfill (newest KST day first, at most 4,000 segments, stops below 10 GB free disk) -> Analyzer (retries first, then segments with 2+ user turns newest first, window and backfill alike; at most `--limit 40` segments per night, one night input-token budget for all model stages (`--night-token-budget`, default 0 = no cap; the launchd wrapper passes 3,000,000; a started unit always finishes, the rest wait for the next night); the rest stay queued) -> independent claim verification per project (Claude nights only, at most 5 claims per night, `--verify-claims-limit`; fresh isolated sessions read only the project's files; a SUPPORTED answer whose citations were read becomes one L0 evidence item, unless the same-source guard finds the cited lines written by the memory's source or echo-set sessions (`same_source`) or cannot show their origin (`provenance_unknown`); Codex and Agy nights record `skipped: codex_unsupported` and `skipped: agy_unsupported` respectively (structural: listed in `stages_not_run_by_design`, not a failure); by hand: `$AM verify-claims --project <slug> --llm claude --limit N --json`) -> lifecycle per project (`incidents.apply_project`, the 056 incident policy of 2026-11-12, no LLM, also after a failed probe: distinct incidents per L2/L3 memory recorded; an L3 candidate -> verified on a new incident after it was written or a counted claim verification, never an L2; candidates with no new incident evidence for 30 (L2) / 90 (L3) days -> `dormant`, woken by new evidence; the project row's `promotion` has evaluated, promoted, dormant, woken, `l3_eligible`, ids, the incident distribution and the alerts (over 500 deliverable memories, candidates older than 30 days), which `am report` shows) -> `failed_blocked` segments into the approval batch (approve = accept as failed, reject = retry) -> Organizer per project (codify guard first: pending L4/L5 proposals whose source is not verified/active go `stale`; at most 5 new L4/L5 proposals, verified/active sources only) -> TTL cleanup of that project only (`am_purge_expired_l0(batch, project id)`). The CLI alternates: without `--llm`, the one whose last successful night is oldest; that CLI is probed every night, and when its probe fails for the 2nd night or more in a row the other CLI is probed and runs in the same run (`fallback_from`, anomaly `cli_fallback:<from>-><to>`; if its probe fails too, the run fails; a single failure fails the run as before). The summary shows `cursor` (age, nights without success; anomaly `cursor_stalled` at 2+ nights or a window over 48 h) and `backlog` (ingest and analysis segments still pending, queue beyond the cap); show both to the user when stalled or non-zero. Segment or Organizer failures are recorded in `anomalies` and retried next night. A failed probe skips only the Analyzer and Organizer (import, ingest and TTL cleanup still run) and ends the run `failed` (exit 17); a failed probe, an open breaker (exit 16, `run_failed(runner)`) or another failure (exit 20) ends the run `failed` and the window does not advance; a run failed only for stages not done (limit reached, breaker, held lock, budget-starved stage, over-budget unit; exit 20) keeps its anomaly and still advances the window. Each project keeps its own window and lock (migration 35, `am install` first): exit 21 = another night holds the lock of a project this night covers. Thresholds and caps live in config.toml (`[decision_lesson_min_records]`, `[l3_min_incidents]`, `[night_limits]`, per project too); `--only-stages` runs just the named stages (never moves the cursor); `--no-caps` lifts the count caps but not the token budget, disk floor or deadline; `--llm CLI[:MODEL]` or `[night_runner]` names the night runner (see the per-stage `runners` in `--dry-run` for overrides); `[analysis_session_kinds]` (default Claude main sessions only) says which sessions the model stages read. Details: `.claude/skills/agent-memory/SKILL.md` ("Dream Cycle").

Decision stages (058, night only, after the Analyzer): 3c catch-up of decisions not recorded live, at each project's `[decision_capture]` depth (`auto` is decided per session by code; counts per depth and reason in the brief), 3d outcomes, later-session follow-up and expiry, 3e lessons. Usage: `.claude/skills/agent-memory/SKILL.md` ("Decision records").


Agents: `memory-analyzer` and `memory-organizer` (`.claude/agents/`, Codex `.codex/agents/*.toml`) run or inspect one stage on request; their model prompts are the single sources `agent_memory/prompts/analyzer.md` and `organizer.md`.

## After a night: observer report (Root)

The owner learns whether the Dream Cycle works through Root, not through a new alert path (owner 2026-11-24: "루트 에이전트인 너가 감시자 에이전트를 별도로 키고, 거기서 나온 결과를 알려주면", decision record `3bd1f6aa`).

- **Status request.** Read `am dream --status --json`, `am observe --status --project <slug> --json` and the newest `report.md`. Report the night's state, cursor, backlog and anomalies, then the available findings and proposals, in plain Korean. Report a stale or missing observation report as a problem.
- **Approved manual observation.** After a full night run that Root started ends, run the observer once per covered project when the approved night workflow includes manual observation. An explicit request to run the observer also follows this path. Start it only after the night's run row has left `running`. Concurrent night writes make the observer's read-only check return "판정 불가".
  ```bash
  $AM observe --project <slug> --json        # collector + read-only observer model (real model calls)
  $AM observe --status --project <slug> --json   # read-only: last report age, ledger, night job state
  ```
  The report is `~/.agent-memory/generated/<slug>/observer/<KST day>/report.md` (findings and metrics beside it); open proposals are in `.../observer/proposals.jsonl`. Report "목표 미달" and "실행 안 됨" signals first, "관측 부족" only as a limit. A proposal is decided by the owner (`am observe decide`), never by Root.
- **Fully automated (later).** Once the owner loads the observer launchd job (below), the observer runs by itself after the night and leaves its files. Root then does not run it again: at session start or when asked, Root reads `am observe --status` and the newest `report.md` and reports them the same way. A stale or missing report ("관찰 보고가 N일 넘게 없음") is itself reported as a problem.

## Scheduling

The external installation owns launchd configuration. Only the owner can enable a schedule. No jobs are included here.

## L1: in-progress task state

Use L1 for the state of a task that spans sessions (what is done, what is next, blockers). One task key per task (`--scope-key`, e.g. the requirement or branch name).

- set: `$AM write --project <slug> --layer L1 --domain <domain> --type observation --scope task --scope-key <task> --status active --title "<task>: state" --content "<done / next / blocked>" --reason "task state" --evidence session:<cli>:<session id>`
- get: `$AM l1 --project <slug> [--scope-key <task>]`
- clear: `$AM l1-close --project <slug> --scope-key <task>` when the task is finished (rows are archived, not deleted).

At session end `reflect` lists the project's open L1 rows; the user decides which finished tasks to close, and new state is set for work left open.
