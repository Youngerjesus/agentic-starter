# Historical Neon mode

This procedure applies to requirement 038 runs started with the legacy main-author workflow.
New Claude Code and Codex invocations use the companion procedure in `SKILL.md`.

Neon mode puts agy `gemini-4-neon-high` ("Neon") in the main-author seat of a target skill: the thinking,
synthesis, drafts, recommendations, hypotheses, next experiments, judgments and the questions the skill asks.
Claude keeps everything else: relaying the owner's answers, all hands-on work (commands, tests, files, git,
worktrees, `am` writes, subagents), the skill's own Claude helpers, and an independent Claude review of Neon's
result.

The target skills (fixed list): requirement-clarifier, grill-me, problem-solution-fit, solution-refiner,
architecture, system-design, ai-agent-system-design, brainstorm, root-cause-solution, scenario-brake,
requirement-stress-questioner, performance-engineering, systematic-debugging.

## Who follows this

- **Follows it:** the Claude Code Root of a session, and the two hierarchical actors that hold a main-author step
  inside their skill: `debug-parent-orchestrator` (systematic-debugging) and `performance-root`
  (performance-engineering).
- **Does not follow it:** agy sessions (Neon itself, agy workers) and Codex sessions. If you are one of these,
  ignore the Neon mode entry instruction in a skill text.

## The CLI

`.claude/skills/neon-mode/scripts/neon <subcommand>`. Every subcommand prints one JSON line. Exit codes: 0 ok;
1 a check failed, or a call fell back or failed; 2 usage or local problem; 3 refused (Claude mode, closed run);
4 the run is busy with another call; 5 the block store is unreadable.

| Subcommand | What it does |
| :--- | :--- |
| `start --skill S [--owner neon\|claude --owner-quote "words" --owner-turn N] [--parent RUN]` | Decides the mode and writes the run's start line. Prints `run_id`, `mode`, `reason`. |
| `handoff --run RUN` | The packet for a hierarchical actor: mode, basis, conversation id (or "아직 없음"), record path. |
| `call --run RUN --step STEP [--actor NAME] [--material KIND:PATH ...] [--detach] [--verify-snapshot]` | One main-author step on Neon. |
| `wait --run RUN --call ID [--max-seconds N]` | Waits for a detached call: `done`, `running`, `failed` or `fallback`. |
| `note --run RUN [--helper NAME] [--review FILE] [--sendback N] [--disagreement N] [--shown-question FILE --neon-turn K] [--defect-case AM_ID]` | Records helpers, Claude reviews, the send-back, the remaining disagreements, a question as shown to the owner, a defect case. |
| `finish --run RUN [--sources FILE] [--output FILE]` | Checks the run and prints the main-author line and, with Neon calls, the cost line; then removes the run's HOME. |
| `audit --session ID` | AC-009: every target-skill invocation in the session has a run record with a true mode basis. |
| `session-summary` | The session's one-line total and "사례 n건 쌓임". |

All values (model, time limit, default mode, block duration, allowed read tools, writer list) are in
`.claude/skills/neon-mode/config.yaml`. The block records are machine-wide, under the configured `state_dir`.

## Procedure

### 1. First act: `neon start`

The first thing a target skill run does, before reading anything else for the skill, is:

```
neon start --skill <skill> [--owner neon|claude --owner-quote "<owner's words>" --owner-turn <n>] [--parent <outer run>]
```

- Pass `--owner` only when the owner said so for this run ("Claude로" / "Neon으로"). Quote the words and the turn;
  `audit` checks the quote against the session transcript.
- An inner skill (a target skill started inside another run) passes `--parent <outer run id>`. It inherits the outer
  run's current effective mode, but a block is looked at first.
- The mode is decided in this order: the owner's explicit word; the block (blocked or unreadable block store means
  Claude); for an inner run, the outer run's effective mode; the configured default (`neon`).
- Mode `claude`: run the skill exactly as before 038, with no agy call. The only differences are this start line,
  the main-author line "주 작성자: Claude(<reason>)" and the `finish` call.

### 2. Steps: `steps/<skill>.yaml`

Each target skill has a steps file next to this skill. Every section of the skill text (and of the hierarchical
actor's agent file) is classified as `main_author`, `helper`, `hands_on` or `owner_dialogue`. Only `main_author`
sections are Neon calls; each names its `step` and the reference files sent with it. Questions the skill asks are
written by Neon (main author); `owner_dialogue` is only relaying them and returning the answers. Run every
`main_author` step you actually reach through `neon call --step <step>`; do not write that step's output yourself.

`final_steps` names the steps that write the skill's final owner-facing output (or a gate that ends the skill early).
A Neon-mode run ends with its own call on one of them that ended `result`: the final text is Neon's, not yours. Keep a list of the steps the run
does not reach and why; `neon finish` asks for it (section 7).

### 3. A Neon call

```
neon call --run RUN --step STEP [--actor NAME] --material KIND:PATH ...
```

- The prompt is built by the CLI: a fixed role-boundary preamble + the whole skill text + the step's reference
  files + the materials. On a later turn of the same conversation the skill text is not repeated. Do not paste
  anything else into Neon's context.
- Material kinds are exactly: `skill-ref`, `owner-answer`, `root-decision`, `observation`, `review-finding`,
  `repo-path`. Never pass your own draft, conclusion or recommendation (AC-010). `repo-path` sends a path only.
  An `observation` holds only raw command output, quoted source lines, or a helper's report as returned; a Root
  synthesis, a hint to stop, or "no more questions" is not one.
- One run, one conversation: every call of the run resumes the same agy conversation (`-r`). The CLI never reuses
  another run's conversation.
- Neon runs in a fresh empty folder with a throwaway HOME, `--mode plan --sandbox --output-format stream-json
  --disable-slash-commands`. Any tool step other than an allowed read, or any refused action, is an AC-004
  violation: the result is thrown away and the step is retried once in a new conversation.
- Failures: a transient failure (time limit, failed exit or status, empty reply, a reply without its `NEON-END`
  line, model not confirmed, truncation not ruled out) is retried once, then the run falls back to Claude from that
  step. A lasting failure (usage limit, sign-in failure, missing model) writes a machine-wide block and falls back
  at once. A fallback changes the run's effective mode to `claude`; later calls of the run are refused.
- On `done` the output names `conversation_id`, `turn` and `response_file`. Read Neon's reply from that file.

### 4. Who calls how (long calls)

A Neon high call can take many minutes; a foreground Bash call is capped at 600 s. So:

- **Root:** `neon call ... --detach` (returns `call_id` at once), then repeat `neon wait --run RUN --call ID` (each
  wait returns within its `--max-seconds`, at most 590). Or run `neon wait` in the background and continue when it
  exits.
- **debug-parent-orchestrator:** `neon call ... --detach`, then repeat `neon wait --run RUN --call ID
  --max-seconds 540` until it is not `running`. Never end your turn while the call runs.
- **performance-root:** `neon call ... --detach`, then end your invocation with a nonfinal dispatch status that
  names the run id and the call id. When you are invoked again, call `neon wait --run RUN --call ID` and continue
  from its result.

`wait` also repairs a call whose CLI died: it kills the agy process group, records the attempt as a transient
failure and starts the one retry (or falls back after a second failure). A worker that fails before its attempt
ends the call `failed` with the reason; an error after an attempt started counts as that attempt's failure (a
lasting one still blocks and falls back). A call that died just after ending is reported with its result. While an earlier call of the run is unfinished, a new `call` is refused
(exit 4) with the `neon wait` command that repairs it; run that first. A call of a run swept as abandoned is
reported `failed` and never calls agy again.

### 5. Reading Neon's reply

Every reply ends with `NEON-END: result | question | request`.

- `question`: one `NEON-QUESTION n` block per question (question, options, recommendation, why it matters). Show
  them to the owner in plain Korean without changing their number, meaning or recommendation. Save what you showed
  and record it: `neon note --run RUN --shown-question FILE --neon-turn <turn>`. Put the owner's answers back with
  the next call as `--material owner-answer:FILE`. A small question with one interpretation consistent with earlier
  answers may be decided by Root (ROOT-01B): send it as `--material root-decision:FILE` in the form
  "Root 결정(ROOT-01B): answer, quoting the earlier answer it rests on", and say so in the report.
- `request`: `NEON-REQUEST` blocks ask for a helper, an owner question or hands-on work. Carry them out under the
  skill's own approval rules (ROOT-03A, debug-fix-worker's gate, performance-optimizer's worktree), then send the
  results back as `--material observation:FILE`. Neon never starts helpers, runs commands or writes files.
- `result`: the step's output is complete.

While a Neon call runs, the Claude side of the run (Root, the actor, their subagents) does not write.

Every Claude helper that Root or the actor starts during the run is recorded on the run when it is started, whatever
its job (memory-retriever, finders, explorers, reviewers): `neon note --run RUN --helper <agent name>`.

### 6. Claude cross-review (every run)

The skill's Claude helpers stay as they are. If none of them reviewed Neon's result in this run, start one separate
Claude reviewer on Neon's final result. Give every Claude reviewer both Neon's raw reply files and the final output,
and ask also: "did each conclusion come from Neon's reply?" and "did Root's edits change the meaning?". Record:
`neon note --run RUN --helper <name> --review <result file>`.

Send the findings back to Neon once, in the same conversation (`--material review-finding:FILE`), and record
`--sendback 1` (or `--sendback 0` with no findings). If they still disagree after that, report to the owner as
"Neon 의견 / Claude 검토 의견 / Claude Root 추천 / 근거" and record `--disagreement <n>`.

Fidelity of the final text: save the text you will show the owner to a file. When it is the run's last Neon reply that
ended `result`, verbatim (the `NEON-END` line left out), with nothing added but report lines, nothing more is needed.
Report lines: the main-author, `first_lines` and cost lines exactly as `finish` prints them, the not-reached lines of
the `--sources` file, its `- <conclusion> | source: Neon(...)` rows whose conclusion is a whole line of the reply, and
blank lines. `finish` prints its lines only on success, so pass the reply and add the printed lines after finish. When you added anything else, or changed or translated the reply, have a separate Claude reviewer compare Neon's raw replies with that file after the last Neon call, and end its result file with one line of
its own: `FIDELITY: pass` or `FIDELITY: fail`. Record it with `neon note --review`. A review already sent to Neon as
`review-finding`, one recorded before the last Neon call ended, or a file changed after it was recorded does not count.
On `fail`, fix the text and review it again into a new file.
What the owner is shown is that `--output` file; a shorter summary of it posted elsewhere links to it and adds no new
conclusion.

When a Claude review catches a real defect in Neon's draft, record it as a case in agent memory
(`am`, current registered project, with the run record path as evidence) and note its id:
`neon note --run RUN --defect-case <id>`.

### 7. Source table (AC-010)

Every decision, question, recommendation and conclusion in the final output carries a source line:

```
- <conclusion> | source: Neon(<conversation id>, <turn>)
- <wording> | source: Root 추가(format: <reason>)
```

Allowed Root kinds: `format` (format, translation, relay), `sendback` (a review finding sent back to Neon and
fixed), `claude-only` (a marked Claude-only step after a fallback). Nothing else.

The same file carries one line for each `main_author` step of the skill that has no call in the run:

```
- <step> | not-reached: <why the run did not reach it>
```

Write it only for a step the run really did not reach. A step you reached is called, not listed; a line for a called
step or an unknown name, or a second line for the same step, is refused. No line is needed for the pre-dispatch row,
or, after the run's own fallback, for the final steps and the steps from the fallback on in the steps file (a step
before that point which was only reached after the fallback gets a line saying so; when the fallback came on a step
that was done before, the point is the furthest step done by then). The calls of an inner run of the same skill cover
its outer run's steps, but never stand for the outer run's own final step (section 8). Its fallback or block does not free the outer run: a step the inner run then did on Claude is
called in the outer run, or gets a line naming the inner run's fallback.

### 8. `neon finish`

```
neon finish --run RUN --sources <file holding the source table and the not-reached lines> --output <the final text shown to the owner>
```

It refuses (exit 1, `problems`) when a source line is wrong, when a run with Neon calls has no recorded Claude
review, when a call is still running, and for a Neon-mode run also when:

- on none of the skill's `final_steps` the run's latest own call ended `result`, and the run did not fall back. A
  question, a request, a failed call or an inner run's call does not count. An inner run of the same skill with a done
  call of its own may leave the final step to its outer run while that run is of the same session, open and in Neon
  mode; otherwise it calls one itself;
- a `main_author` step has neither a call nor a not-reached line (section 7);
- the run has Neon calls and `--output` is missing, or is neither Neon's last reply with report lines only nor
  has a Claude fidelity review (section 6). Claude-mode and fallen-back runs need no `--output`.

On success it stores the not-reached lines and the output's path and sha256 in the run record, and prints:

- `not_reached`: the steps said not to have been reached, with the reasons;
- `main_author`: put it in the final output, e.g. "주 작성자: Neon high(대화 …)" or
  "주 작성자: Claude(<reason>)", with "Neon 실패(이유) → Claude 단독(어느 단계부터)" after a fallback;
- `first_lines`: put them on the first line of the report (ROOT-18G): a fallback, or "Neon 차단(이유, 풀리는 때)";
- `cost` (only when there were Neon calls): put this line in the completion report.

### 9. Session end

In the completion report, add the line from `neon session-summary`. To check that no target-skill
run went unrecorded, run `neon audit --session <session id>`. It counts Skill calls, slash commands and every read of
a target SKILL.md, by the Read tool or by a Bash command (`cat`, `sed`, `head` and the like), so a Bash read outside an
open run needs its own `neon start` too. A later run of a skill already loaded in the session needs no new Skill call
when the earlier runs of that skill are finished and the owner spoke in between.

## Hierarchical actors

Root never calls Neon before dispatching a hierarchical actor. It runs `neon start`, then passes the output of
`neon handoff --run RUN` to the actor. The actor uses that same run id with `--actor <its name>` on every call: one
run, one conversation, and the actor opens it. The actor never decides the mode: mode `claude` means no agy call;
the CLI rechecks the block before each call and may drop the run to Claude, never raise it.
The skill's pre-dispatch row (systematic-debugging `route-tier`, performance-engineering `classify-tier`; the
`pre_dispatch_rows` setting) then has no Root call: `neon finish` and `neon audit` accept that only when the actor
made a Neon call on the confirming row (`parent-confirm-route`, `search-root-confirm-tier`) in the run. On a local
route Root's own Neon call on the pre-dispatch row is required.

## Limits

- `--verify-snapshot` is for the verification runs S1-S6 only.
- A message over 190,976 bytes is refused before the call: split the material or pass it as a file path.
