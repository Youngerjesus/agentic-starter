---
name: context-loading
description: Use the read-only context-loader for Operation Loop prior-experience lookup. For code exploration before implementation, optionally delegate when the affected area is large or unclear or when the user asks for delegated exploration.
---

# Context Loading

Use this skill when the parent needs codebase context to work safely but broad exploratory reading would flood its own context. It is optional: when the affected files and patterns are already clear, or a few focused reads are enough, read them directly and skip the sub-agent.

For code exploration, this skill prepares implementation. It does not implement, approve, verify completion, or replace `tdd-workflow`.

## Operation Loop lookup

For [Operation Loop prior experience](../operation-loop/SKILL.md), delegate the lookup to `context-loader` even for an unregistered idea, a resumed operation, or a question about another project. Pass the problem, intent, hypotheses, current project, search scope, time cutoff and safety constraints. Ask the loader to choose the queries, follow evidence and counterexamples, and report source IDs and versions, outcomes and reasons.

The loader runs authorized reads from the current project. If it cannot reach PostgreSQL, have it plan the reads and send the exact commands and arguments to the parent first. As transport, run only the requested, authorized read commands from the current project and return minimal permitted results, errors or denials to the same loader for analysis and follow-ups. The implementation context workflow, parent-side fallback, and optional requirement 056 project memory retrieval below apply to code exploration. Report an unavailable or failed Operation lookup.

## When To Use

- The user asks for context loading, delegated exploration, or keeping the parent context clean.
- The task crosses module, package, service, or repo boundaries and the affected implementation path or existing pattern is not clear.
- The parent cannot state a focused test strategy without reading broadly.
- The task touches a safety-sensitive boundary, persistence or state behavior, an external side effect, or a verification contract and the surrounding code is unfamiliar.

File count alone is not a reason. If the user says not to use subagents, honor that and keep parent-side exploration focused.

## Workflow

1. State the implementation question.
2. Invoke `context-loader` with a concrete read-only exploration task and ask for its compact report.
3. If the sub-agent is unavailable, times out, or returns an unusable report, continue with focused parent-side reads and note the residual context risk. Do not treat missing output as a "no findings" report, loop on retries, or block on `TaskStop` cleanup.
4. Treat command results from exploration as exploratory evidence only; keep baseline failures, missing dependencies, skipped checks, and timeouts separate from post-implementation verification.
5. After the report returns, directly inspect the reported change candidate files and relevant tests before editing, and re-check the report if it looks stale or contradicted by that inspection. After an interruption or resume, revalidate it against the current worktree.
6. Continue with `tdd-workflow` when code changes are needed.

## Project Memory

When the agent-memory store is installed (requirement 056), the `context-loader` first writes a need spec from the task prompt and runs `scripts/memory-context --llm claude` (stdin: the need spec), which calls `am retrieve` and returns a context package of memory IDs, contents, status labels and evidence links. This step fails open: on any problem (no install or venv, DB down, CLI error, timeout; default 100 s, below the 120 s default Bash tool timeout; `--timeout` or `MEMORY_CONTEXT_TIMEOUT`, and a caller that raises it sets its own tool timeout above it) it prints `{"ok": false, "memory": "unavailable", ...}`, exits 0, and context loading proceeds unchanged. The report then has a `retrieved memory` field (IDs, or `no memory found`, or `memory: unavailable`). Retrieved items are leads to check against the code, not facts.

This memory step is **switched off by default** (requirement 056, plan C25 item 5). It runs only when the agent-memory config (`~/.agent-memory/config.toml`, or `$AGENT_MEMORY_HOME/config.toml`) has:

```toml
[retrieval]
context_loader = true
```

When it is off (no such table or key, `false`, or any other value), `memory-context` prints `{"ok": false, "memory": "off", "reason": "switched_off"}`, exits 0 at once and runs no `am` (no DB work, no model call); the `context-loader` records `memory: unavailable (switched_off)` and goes on. To turn it on, set `context_loader = true` in that file; set `false` (or remove the line) to turn it off. The night memory job and the `am` commands do not read this switch.

## Context-Loader Boundaries

The `context-loader` may deeply inspect the codebase and run local exploratory commands (search, file inspection, test collection, targeted tests, type checks, lint). It must not intentionally modify, create, format, delete, or move files, and must not create report files, task files, specs, or queue entries. Unexpected durable repository changes must be reported to the parent.

## Report

The report covers inspected files or directories, core findings, change candidate files, a test strategy and the retrieved memory. It may add risks, unknowns, existing patterns, and command evidence, and should separate observed facts from inferences when that matters for safety. It must not choose the implementation approach for the parent, and it is not acceptance or completion evidence.

## Anti-Patterns

- Treating sub-agent timeout or unusable output as a usable context report.
- Letting a context-loader choose the implementation approach for the parent.
- Re-running context loading repeatedly without a changed task or missing context.
- Claiming context loading as completion or acceptance evidence.
