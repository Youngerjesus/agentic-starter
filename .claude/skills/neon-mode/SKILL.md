---
name: neon-mode
description: Run one independent read-only agy companion alongside the invoking host and its agents at a designated skill stage. Use when a participating Claude Code or Codex skill links here.
---

# Neon mode

Claude Code runs the Claude workflow and Claude agents. Codex runs the Codex workflow and Codex agents.
The invoking host owns questions, drafts, decisions, edits, reviewer selection, and synthesis. Neon adds one
independent opinion per stage batch named by the skill. An agy session already doing this work uses its own
agents when useful and does not open another Neon workflow.

## Workflow

### Choose the mode once

Use Neon by default across participating skills when the external provider, evidence access and applicable costs are already authorized. Follow the owner's explicit choice for this run, including
a host-only choice such as “Claude로” or “Codex로”. Carry the choice into nested skills and hierarchical roles.
If authorization is absent, continue with the invoking host and record the reason. With authorization and no explicit mode, use `default_mode` from this package's `config.yaml` (`claude` is the historical configuration value for
host-only). A shared quota, auth, or model block makes the companion unavailable. Continue the native workflow and
report the actual reason. When the owner opts out, issue zero companion calls. Use an already-authorized agy opinion
covering the same stage once, including an approved cross-review or an explicitly selected multi-model consultation.

Checking existing block records needs only read access to `block.lock` and `failures.jsonl`. Readers take a
shared lock on the same file writers lock exclusively. Creating a missing lock or appending a failure still
requires write access. Only a missing ledger counts as no records. Lookup, locking and read errors stop
the check and surface the reason. A later `sandbox_apply` error means the host refused to start the
companion's sandbox.

### Dispatch and join

1. Use one private, untracked run directory, such as one created with `mktemp -d`, for this skill invocation.
   Keep the same path for resumed turns and pass it to the stage owner. Stage names identify meaningful batches
   (for example the initial hypothesis search or a frozen draft's review round). Document assembly, per-question
   wording, per-lens analysis, corrections, handoff formatting and individual substeps do not create extra calls.
2. Before dispatch, save a short brief outside tracked files with the stage's goal, constraints, expected output
   and accessible absolute source paths with sections or line ranges. Confirm authorization for the project
   files agy can read in the shared environment. Brief paths guide the reviewer. The sandbox permits reads
   of accessible paths outside the brief unless a read rule blocks them. If approval is limited to selected
   files and other project files are readable by agy, continue with the invoking host. For blind analysis
   provide the same raw evidence to agy and native reviewers, before anyone sees the others' conclusions.
   For review, freeze the candidate until every reviewer has finished. Use paths plus changed ranges in a
   focused recheck. Keep secrets and large source extracts out of the brief.
3. Launch the command below in a **background shell execution** in the same dispatch batch as the relevant native
   agents. In Claude Code use Bash with `run_in_background` then dispatch the Claude agents. In Codex use a short
   `yield_time_ms` on the command then dispatch the Codex collaboration agents. Continue Root's independent work
   and do not wait for agy or poll it before the native dispatch. With a persistent hierarchical controller,
   include the brief, run directory and stage key in the native dispatch packet. The controller runs the command
   and delivers its result to the same stage owner when required evidence arrives.

   ```bash
   PYTHON="$(pyenv which python3)" .claude/skills/neon-mode/scripts/neon companion \
     --skill <skill> --stage <stage> --run-dir <run-dir> --brief <brief-file>
   ```

   Set `PYTHON` to the repository's Python interpreter with its tooling dependencies. Use the returned background
   execution handle and `<run-dir>/<skill>--<stage>/result.json` to collect. The launcher claims the stage directory
   before starting, so repeating the same command cannot create a second call. It starts one fresh agy conversation
   with the configured model (Neon XHigh for all architecture, system-design and ai-agent-system-design stages via `companion.consult_skills` and `consult_model`, and for requirement-clarifier and external reviews via `review_models`), bounded runtime and no automatic retry. agy can
   organize its own internal specialists and returns one result. Reading and read-only shell work are allowed.
   Use the exact skill name as `--skill` for design (`architecture`, `system-design`, or `ai-agent-system-design`). Other names use their own routing. The tool hook refuses only the names in
   `companion.denied_tools` and `denied_tool_prefixes` (file writes, connectors, browser); agy's other tools pass.
   The macOS sandbox permits writes only in disposable provider scratch and blocks loopback network and protected
   local services. The read rules block `.env` and its variants and sensitive paths in the source login home,
   including existing hidden folders, `.ssh`, `.config`, `.codex`, `.local/share`, and
   `.local/state`. When agy is installed under a hidden login folder, the runner copies only the executable to a
   separate temporary directory outside writable scratch for macOS TLS verification. Repository, Git, memory and external mutations are forbidden. macOS cannot start this
   sandbox inside another command sandbox. If the host applies its own command sandbox, use a host-authorized
   command path that can start the companion's own sandbox. When unavailable, keep the native work going and
   record the sandbox start failure.
4. Join at the first decision that needs the opinions. Inspect `response_file` on success and record the actual model,
   stage, elapsed time and evidence path where relevant. A finished answer is always kept. Check `warnings` in
   `result.json` for refused tools, unconfirmed models or unconfirmed input delivery and mention material warnings.
   If unavailable, continue with native evidence, report the
   reason and preserve all required native gates. If `block_record_error` is present, report that storing the
   shared failure record failed and keep the original provider failure from `reason`. A missing native reviewer
   still follows the skill's own fallback or blocking rule. Check material disagreements against original
   evidence. Root writes and owns the resulting artifact. Do not send the result or repair back to agy for rewriting.

For a historical run already opened with `neon start`, see [the previous procedure](legacy.md). Its CLI, step
tables, audit and state remain available for those runs. Start new work with `neon companion`.

## Anti-Patterns

- Treating a completed call as an approved review when the reviewer could not read the candidate.
  For a checkout under the protected `~/.codex` directory, supply a verified copy of the relevant
  tracked files and diff in an accessible, private run directory. Keep credentials out of that copy.
- Deleting a lock or clearing failure records to resolve a permissions error.
