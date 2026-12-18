# Current-task execution context and cost

Collect this context read-only before dispatching reflection reviewers. Reuse existing runtime records; do not introduce persistent telemetry, manifests, or a new tracking system.

## Bound the task and discover its agents

- Identify the task being reflected on and the triggering user turn. Use its actual start and completion timestamps when exposed. For an unfinished task, use an explicit observation cutoff and label the report `in progress`; for missing boundaries, state which boundary is unavailable. Do not silently include earlier tasks in the chat.
- Identify the current task's agent tree from the `Agent` tool dispatches, `SendMessage` resumes, and background-task notifications in the active conversation (Claude Code has no live agent-tree listing; `TaskList` is the todo list, not a subagent inventory).
- Follow only explicit current-task parent-child IDs and exact record paths exposed by the host or already linked task records, recursively through task orchestrators and workers. Read accessible child transcripts/results through available read-only tools by range or grep (final result, timestamps, usage records), not in full. Do not discover children by searching unrelated chats or globbing transcript directories. If a known child record is inaccessible, record its ID, what evidence is available, and the gap; an unavailable API is also a limitation, not permission to broaden discovery.
- Keep the analyzed task's Root, Task Orchestrators, workers, and reviewers separate from the agents spawned by this reflection. Report actual roles rather than assuming every task used all three hierarchy levels. Parent summaries prove only what was transmitted to the parent, not the complete child execution.

For each known task agent, capture its ID/parent, assigned role and scope, dependencies and parallel work, observable start/end/status, retries or reassignments, result handoffs, and synthesis or completion decisions with their stated basis. Include only what linked records support; distinguish unknown from absent. Supply reviewers the same collected context and precise turn/record citations, including gaps.

## Measure without double counting

- Report task wall elapsed time as end minus start, or cutoff minus start for an ongoing task. Agent elapsed sum is optional and must be labeled separately: parallel agent durations overlap, and their sum is not task wall time or model compute time. Missing timing boundaries make the corresponding duration unavailable.
- Use actual runtime token usage for the bounded task and known descendants. Describe input, output, cache, and total according to the source's conventions; cached input may already be included in input. Never add cache tokens again without an explicit disjoint convention. Preserve unknown categories as unknown.
- Prefer an authoritative task aggregate whose inclusion scope is documented. Otherwise sum disjoint agent/turn usage only. Do not combine parent-inclusive totals with their child totals or add repeated cumulative snapshots. Compute a bounded delta from compatible start/end cumulative counters only when their agent/task scope and reset behavior are known. Deduplicate repeated records by their explicit identity. If aggregation semantics are unknown, show the available readings without claiming a total.
- A total is complete only when its records cover the task scope and known descendants without overlap. Otherwise report a `partial measured subtotal` with the included agents/time range and missing coverage, or `unavailable` when no safe subtotal exists. Do not estimate usage, infer tokens from transcript length, or convert account usage-limit percentages into task tokens.
- Report reflection tokens and elapsed time separately, including this reflection's root work and its reviewers/synthesizer when records exist. Take a final available usage/timing snapshot and state its cutoff; do not claim it includes a final response that has not yet been measured. If original-task and reflection usage cannot be separated, label the available combined scope and mark both requested separate totals unavailable.

## Required report

Always include, even when there are no durable findings:

1. **Execution flow:** the observed hierarchy and a concise account of assignments, dependencies/parallel work, retries, handoffs, and upper-level synthesis/completion decisions. Cite the linked records supporting the account and identify inaccessible evidence.
2. **Task cost:** task start/end or observation cutoff, wall elapsed time, measured token total or partial/unavailable status, token conventions and inclusion scope, and material gaps. If supplied, label agent elapsed sum separately.
3. **Reflection cost:** the separately measured token usage and wall elapsed time through the stated final observation cutoff, with the same coverage limits.

Pass the same context and limitations to the synthesizer with the reviewer outputs. Keep its existing Accepted / Rejected / Backlog format unchanged; the parent presents this execution report alongside that result.
