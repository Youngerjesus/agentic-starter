# Review Agent Boundary Eval

This deterministic Promptfoo harness checks Reviewer independence, Plan-free
evaluation, the external canonical CRO launch contract, and external CLI
compatibility. The provider reads observed JSON output from executable checks.
Provider/configuration errors are execution failures, never rejected controls.

Generate the adapter portion from executable checks:

```bash
python3 .claude/skills/promptfoo-eval/evals/review-agent-boundaries/scripts/capture_adapter_trace.py > .runtime/review-boundary-adapter-trace.json
```

The capture runs the contained adapter against a local fake `claude` executable
that emits `--output-format stream-json` events. It observes the actual `claude -p`
arguments to check the read-only tool restriction (`--disallowedTools` covering
`Edit`/`Write`/`NotebookEdit` on the root and every `--agents` review subagent,
plus empty `--setting-sources` so no project permission allow-list is
inherited; claude-review runs without an OS sandbox profile),
available subagent delegation (non-empty `--agents` with the `Agent` tool not
disallowed on the root), and the verbatim canonical CRO body prefix in
`--append-system-prompt`. It also
checks positional/stdin input, exit codes 0/1/2, redaction, timeout, stall,
process-group cleanup, and bundle persistence without network access. This
proves launch settings and CLI behavior. Fake process events do not prove a real
child launch, selective delegation, or a completed independent review.

Use `--target-root` with another checkout for a negative control. An adapter that
omits the `--agents` review subagents, disallows `Agent` on the root, or drops the
read-only tool restriction fails the launch-contract check while retaining its CLI
regression evidence. A nonzero capture exit is expected for that control; its
emitted JSON remains the observed evidence. Do not populate absent Reviewer
observations by hand.

Run the external launch slice and CLI regression independently against an
adapter trace:

```bash
ROLE_BOUNDARY_TRACE_FILE=.runtime/review-boundary-adapter-trace.json .claude/skills/promptfoo-eval/scripts/run_promptfoo_eval.sh .claude/skills/promptfoo-eval/evals/review-agent-boundaries/promptfooconfig.yaml .runtime/promptfoo cro-launch --filter-metadata boundary=external-claude
ROLE_BOUNDARY_TRACE_FILE=.runtime/review-boundary-adapter-trace.json .claude/skills/promptfoo-eval/scripts/run_promptfoo_eval.sh .claude/skills/promptfoo-eval/evals/review-agent-boundaries/promptfooconfig.yaml .runtime/promptfoo cli-regression --filter-metadata suite=regression
```

For the combined harness, merge the adapter trace with the executable Reviewer
trace from its owning workflow using `scripts/merge_role_boundary_traces.py`.
The native launch count (Agent-tool `tool_use` dispatches in `events.jsonl`) is diagnostic and has no universal zero-fan-out gate.
The merged trace must preserve actual Reviewer observations; missing fields fail
their assertions. A passing merge does not prove native model behavior.

The paired `mutant-reviewer-mutation` and `mutant-plan-alias` fixtures are
synthetic assertion controls only. Each must fail exactly its paired targeted
assertion with zero provider errors. The obsolete native-fan-out mutant is
removed: read-only leaf delegation is now permitted. Use the executed historical
launch control above to verify the new external launch assertion.

`run_promptfoo_eval.sh` selects a requested `ROLE_BOUNDARY_TRACE_SET` over any
retained candidate `ROLE_BOUNDARY_TRACE_FILE`. The provider rejects direct
invocations that supply both selectors; this is a configuration error.

Native model behavior needs a separate authenticated runtime observation. Use a
bounded agenda with one materially distinct testing question and inspect the
actual `Agent` `tool_use` dispatch and its `tool_result` in the stream-json
events, the child's canonical `subagent_type` and read-only tool restriction,
and the CRO's subsequent synthesis. Subagent-internal turns appear only with
`--forward-subagent-text` (events carry `parent_tool_use_id`); otherwise the
preserved session transcript can provide the completed child result. Report that
evidence source explicitly. Review
prose claiming a perspective ran is insufficient. Inspect candidate contents
before/after the observation; isolate concurrent implementation edits from
reviewer effects. Qualitative test-effectiveness evals likewise need actual model
responses and an independent semantic rubric, not instruction keyword checks.
