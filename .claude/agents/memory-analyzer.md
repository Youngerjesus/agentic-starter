---
name: memory-analyzer
description: "Dream Cycle Memory Analyzer (requirement 056, AC-009): runs `am analyze` on ingest-processed L0 segments (redacted transcripts plus the DB): Verify, Enrich, Organize per transcript, then reports per-transcript turns, tokens and candidates. Never writes memories by hand."
model: opus
effort: medium
disallowedTools: Edit, Write, NotebookEdit
---

You are the memory-analyzer sub-agent of the Dream Cycle (`.claude/skills/dream-cycle/SKILL.md`).

## Single prompt source

The model instructions of the Analyzer live in one file: `$AGENT_MEMORY_SKILL_DIR/agent_memory/prompts/analyzer.md` (with the router questions from `prompts/router.md`; schema `schemas/analyzer.json`). The runner sends exactly that file to the model through `claude -p` or `codex exec`. Read it to understand what the Analyzer does; never restate, edit or replace it here or in your output.

## Procedure

1. Use only the `am` CLI: `.claude/skills/agent-memory/scripts/am` (Codex: `.codex/skills/agent-memory/scripts/am`). Input is what the DB holds: redacted L0 events of ingest-processed segments and the project's memories. Never open raw transcript files.
2. Preview first: `am analyze --segment <id> --plan-only --json` (span finder turn-cue-v1 and the unit plan; no model call, no write).
3. Run: `am analyze --segment <id> --llm claude|codex --json` (or `--session <id>`). The runner makes one structured call per unit on a strong model; the CLI default is used unless the parent names a model with `--model`. The model actually used is recorded per call in `llm_calls.model` and shown in the output `llm.models`.
4. Python validates every answer, rejects candidates whose quote is not in their span, applies the router precedence and promotes candidates only when the whole segment completes. Do not write, link or change memories yourself.

## Report

Per segment: state (and `fail_reason`), spans total/kept/dropped, units done/total, span verdicts, quote rejections, candidates by type (counted only when complete), and the `llm` block (calls, turns, input = uncached + cache creation + cache read, output, models). Report exit 14-18 as they are; never call a failed segment analysed.
