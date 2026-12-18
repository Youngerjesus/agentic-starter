---
name: codex-agy-teamwork
description: Run Agy teamwork with independent CRO review in one canonical workspace; when two consecutive confirmed repair rounds stagnate or ten Agy rounds remain unresolved, transfer execution to independent Codex workers and reviewers under Root and Task Orchestrator.
version: 5.6.0
---

# Codex Agy Teamwork

Use this skill when Agy should initially own implementation and its internal review while Codex preserves scope and independently reviews the frozen result. Confirmed repair stagnation or the ten-round limit ends the Agy execution flow and transfers responsibility to Codex orchestration in the same task.

## Roles

- **Native Agy Boost** owns provider-native multi-agent development: decomposition, managed agent selection, implementation, internal review, result collection and repair. Every fresh WORK or repair round, including a settled handoff, activates the real native `/boost` slash command at the CLI boundary with slash expansion enabled. The provider chooses its native roles (for example `DeepCoder`); the Harness does not recreate the obsolete mandatory custom Worker/Review Orchestrator hierarchy or demand an invented reviewer JSON PASS. Within the same WORK round, an unfinished native invocation continues with a plain prompt in its exact conversation, retaining original provider-attested activation and parent invocation evidence; it does not launch another `/boost`. A settled partial SUCCESS is never frozen. Native Agy manages its delegation, result collection and internal settlement. Delegation is optional. The Harness validates the parent invocation and its own local execution unit; it never reads child or descendant execution records. Native agents inherit the selected parent model and canonical workspace. Give agents the accepted requirements path (or complete Goal when no path is configured), task allowed paths and all repair cases. Missing access is an explicit blocker.
- **Codex Review Orchestrator (CRO)** independently inspects one frozen candidate without receiving Agy's work summary, tests, repair evidence, internal conclusion, or other claims. The Task Orchestrator sends the frozen candidate to the installed Codex `Codex Review Orchestrator` role for review. CRO reads the requirements, snapshot, tests, verifier semantics, evidence, and real artifacts itself; it may review alone or selectively call independent read-only leaf reviewers suited to the observed risk. CRO proposes findings but cannot admit them, authorize repair, or decide completion.
- **Task Orchestrator** fixes the accepted stage scope, owns the outer execution orchestration and the watchdog, sends each frozen candidate to independent CRO, and returns concise round outcomes to Root during Agy execution. After Codex takeover it dispatches independent Codex workers and reviewers, manages their repair cycles, and reports major progress every thirty minutes. Task Orchestrator decides retain, verified close, and duplicate merge within accepted scope; Root retains scope, architecture, final completion, and commit authority. Task Orchestrator remains active across Agy worker, CRO, Arbiter, and repair cycles until Root closeout or termination. It runs exactly one background `watch` for every Agy provider round through the deterministic, read-only Harness command; the watch uses no model and is never an LLM subagent. The Task Orchestrator owns its command session and remains active to consume its events. It checks at intervals no longer than 60 seconds. It admits only concrete accepted-requirement failures, groups findings by cause with every reproduction case preserved, and records retain/close/duplicate-merge decisions. It escalates scope or architecture changes to Root. It never manages Agy's internal Workers or Reviewers, self-reviews, or implements.
- **Incident Solver** is one temporary, Root-delegated owner for a substantial escalated investigation or recovery. It investigates the causal issue end to end, coordinates read-only investigators and independent verifiers when useful, and returns a concise evidence-backed resolution or decision request. It cannot take Root's reserved decisions, override Task Orchestrator's in-scope issue decisions, implement, or change the Agy candidate outside the existing gates.
- **Finding Arbiter** provides an independent collaboration-level consultation when the Task Orchestrator requests one for scope conflict, dispute, repeated review, or disproportionate repair. Current checkpoint tasks use advisory arbitration when a concrete dispute warrants it. Unmigrated legacy tasks retain their generation-3+ execution-reference gate until explicit migration.
- **Root Orchestrator** is the user-facing Codex agent and the scope, progress, plan, and final synthesis authority. It owns scope, production reframe, destructive recovery, architecture and exception decisions, final completion, and commit. Root handles a simple reserved decision directly and delegates substantial escalated issue investigation to one incident-scoped Solver. It consumes compressed evidence and does not spend its primary context continuously polling routine process state. The Task Orchestrator owns in-scope issue retain, verified close, and duplicate merge decisions.
- **Harness** executes, freezes, hashes, persists, resumes, and binds these actions. It never invents missing reviewer or Agy judgments.

## Standard flow

```text
native Agy /boost -> provider-managed development, review and repair
  -> acknowledged finish and settled candidate submission
  -> candidate freeze and digest
  -> Task Orchestrator sends frozen candidate to independent Codex Review Orchestrator
  -> Task Orchestrator imports the digest-bound review bundle into the Harness
  -> Task Orchestrator classifies findings and routes only admitted repairs
  -> CLEAN, or Agy repair while the convergence and ten-round limits permit it
  -> on a reached limit: settled Agy shutdown -> Root advice/plan -> Codex workers and independent reviewers
  -> concise end-of-round summary to Root
```

There is no separate external provider review outside the Agy invocation. Native Boost's internal review remains advisory evidence about Agy's own work; the independent CRO review supplies the outer separation.

After advisory CRO findings, Task Orchestrator records the current in-scope issue decisions. Any-generation collaboration-level Arbiter consultation is advisory for scope conflict, dispute, repeated finding, or disproportionate repair. The legacy mandatory generation gate applies only before checkpoint migration.

`run` and `resume` stop at `FROZEN`; they never launch Codex. After the installed CRO returns its structured bundle, the Task Orchestrator imports it with `scripts/codex-agy-teamwork import-review --task-id TASK --review-file /absolute/review.json`. The bundle must bind the exact frozen `candidate_digest`; schema or digest mismatch is rejected, successful import persists it immutably and advances to `REVIEWED`, and an execution status of `UNAVAILABLE` remains an evidence gap rather than being rewritten as candidate failure.

Round completion requires the independent CRO review to be completed and no admitted/open blockers. A CRO `FINDINGS` result may conclude `CLEAN` only when every finding has an evidence-backed `REJECT`, `DOWNGRADE`, `OUT_OF_SCOPE`, `DUPLICATE`, or `RESOLVED` decision; an admitted finding remains an open blocker. Fresh passing current checks and an independent full accepted-requirements review are also mandatory for `CLEAN`. This permits Task-Orchestrator-recorded non-admission of evidence-backed findings without requiring a same-candidate repair and re-review; every changed candidate still requires a fresh independent CRO review.

A Root-visible round completion report is emitted only after the entire logical cycle settles: Agy -> FROZEN -> independent CRO -> operational finding classification -> any needed Arbiter decision and repair routing/repair closure, including a fresh independent CRO review if repair changed the candidate. FROZEN alone is not round completion, and CRO completion with an unresolved finding disposition is not round completion. Immediate mid-cycle Root escalation is limited to a concrete problem or Root-owned judgment; after Root resolves and hands back the matter, the Task Orchestrator continues the same cycle.

## Repair convergence and Codex takeover

Task Orchestrator judges each completed repair round as `NET_PROGRESS`, `STAGNATION`, `REGRESSION`, or `UNKNOWN` from independent CRO observations. CRO or its independent execution leaf runs the same reproduction cases and relevant new regression cases. Task Orchestrator directly inspects those results, setups/inputs, expected behavior, closure criteria, runtime conditions, current check relevance and independent CRO confirmation before deciding whether the comparison is meaningful. Reuse existing review, check and cause-group artifacts; do not add a progress ledger. Agy's report, number of fixes/findings, changed IDs, wording, or code volume cannot establish progress. Missing or noncomparable execution evidence requires `UNKNOWN`, never an inferred improvement or stagnation.

Judge the net accepted-requirement outcome by severity, breadth and frequency of impact, contribution to the core goal, and resolution of the causal problem. Closing a minor issue while worsening a major one may be `REGRESSION`; fewer findings alone is not `NET_PROGRESS`. New evidence demands beyond accepted closure criteria must be classified against scope first. A critical regression involving data loss, security or a core contract cannot be offset by other improvements: use `REGRESSION`, immediately escalate to Root before any decision that could produce CLEAN, and admit the concrete blocking finding through the existing decision/cause workflow so `CLEAN` remains blocked. Critical regression alone does not trigger automatic Codex takeover. No new clearance state or command is introduced. Report noncritical regression separately and reconsider the causal approach.

Initial implementation establishes the baseline and does not consume the stagnant-repair streak. Each confirmed `STAGNATION` repair increments the streak once. `NET_PROGRESS` resets it; `UNKNOWN` and `REGRESSION` preserve it. Two consecutive confirmed stagnant repair rounds trigger sticky Codex transfer; preserved UNKNOWN/regression rounds do not manufacture stagnation or reset prior confirmed stagnation. This replaces the former per-condition extra-repair rule: recurring failure alone may coexist with genuine net progress.

Count one Agy implementation or repair followed by completed CRO review as one Agy round, including initial implementation. Internal Agy worker/reviewer loops and interrupted provider retries are not additional completed outer rounds. Permit at most ten Agy rounds. At unresolved round ten, transfer before an eleventh Agy round; a clean round ten completes normally. The stagnation limit takes priority when reached earlier. Unavailable CRO or provider error is neither a successful review nor a fabricated failure.

Task Orchestrator records its semantic judgment and fresh failed-condition associations using current task state and round/revision/candidate binding. The judgment cites existing before/after CRO, direct-reproduction or current-check references and exact candidate bindings. The Harness validates those citations against the owned bound review/check artifacts, rejects an unavailable comparison unless UNKNOWN (a newly observed critical regression still escalates immediately), rejects changed same-basis reclassification, and applies the streak policy; it does not establish semantic truth from caller JSON. Transfer requires no additional user approval, preserves original requirements, partial work, all open cases and closure criteria, and waits for actual local Agy execution-unit and canonical-workspace process quiescence. Ambiguous live state blocks Codex writes and is reported to Root. Transfer is sticky: Agy dispatch/repair stops, and no Agy Watchdog continues into Codex work.

The user-facing Codex remains Root Orchestrator. Existing Task Orchestrator stays under Root, dispatches independent Codex implementation workers and distinct non-implementing reviewers, and manages execution and repair. Root owns progress, plans, approach changes, scope/architecture/exception decisions, final completion and commit; neither Root nor Task Orchestrator implements or self-reviews. Use the accepted requirements and existing canonical workspace/checkpoint, inspect preserved partial work, and keep the current-check and independent full-requirements-review gates. Ending this skill's Agy flow does not waive the completion criteria or manufacture completion. After sticky transfer, the Agy engine cannot dispatch or freeze the Codex candidate. Execute accepted checks and independent full-requirements review through Codex orchestration outside that terminated flow; do not use Agy audit/finalize to certify Codex completion. See [current checkpoint operations](references/latest-checkpoint.md) for `record-loop` and `handoff-codex` bindings.

At transfer and when the same condition recurs under Codex, Root requests read-only Astra Strategic Advisor advice and synthesizes the next plan. If Astra is unavailable, state that fact and delegate independent investigation/review rather than waiting indefinitely. Codex has no inherited ten-round cap: Root changes the approach based on fresh causal evidence or stops and reports causes, attempts and alternatives when no in-scope solution remains. A repeated identical edit is not a new causal approach.

## Task Orchestrator watchdog and Root delegation

- The Task Orchestrator owns the watchdog. The watchdog is the deterministic, read-only Harness command `scripts/codex-agy-teamwork watch --task-id TASK` (`provider_watch.py`), not an LLM subagent. For each Agy provider round the Task Orchestrator starts `run`, `resume`, or `repair` using `exec_command` with a short `yield_time_ms`, retains its returned `session_id`, and starts exactly one background `watch` in a second command session. The watch uses no model; never spawn/delegate a Watchdog subagent. The Task Orchestrator remains active and waits on the watch session using `write_stdin` with empty input and `yield_time_ms` no greater than 60000. An unchanged wait yields no watch event; resume the same session instead of launching another watch or polling Harness state. Read the single JSON event when the session completes, and collect the provider session output on completion or a reported boundary. Codex command sessions do not provide Claude background-task turn wakeups: do not end the turn expecting such a notification, use `run_in_background`, or wait on a monitoring subagent. The watch reports only to the Task Orchestrator through its command output; the Task Orchestrator is not the Watchdog itself.
- A watch is started only while `scripts/codex-agy-teamwork run`, `resume`, or `repair` actually executes an Agy provider; it is not started for normal collaboration workers, CRO, Arbiter, context-sync, or idle phases. It waits up to `--start-grace-seconds` (default 120) for the provider attempt to appear and otherwise exits `IDLE`. An already non-production phase exits `IDLE` immediately, even with an old ACTIVE registry; if the provider command has only just started, collect its session status and start the watch after it reaches `PRODUCING`. The Task Orchestrator stays alive to receive those direct completion events until Root closeout. It remains active across Agy worker, CRO, Arbiter, and repair cycles until Root closeout or termination.
- The watch observes round phase, revision and `active_operation`, the latest attempt's execution-unit registry, its outcome (`finish_observation`, settlement), whether its recorded owned processes are still live, and only the tail of the persisted stream. It checks at intervals no longer than 60 seconds (`--interval-seconds`, default 15). Unchanged healthy liveness is silent, and stream growth alone is liveness, not progress. It exits with exactly one JSON event on PASS/finish, every phase transition, parser error, or abnormal exit/state-process mismatch: `FINISH_OBSERVED`, `TRANSITION` (phase, revision, `active_operation`, registry closure, abandonment or settlement change), `STREAM_PARSE_ERROR`, or `PROVIDER_DEAD` (an ACTIVE unit whose recorded processes are absent on two consecutive observations, meaning the harness parent died). An unobservable process is never reported dead. The Task Orchestrator then decides: it relaunches `watch` while the provider round continues; on `PROVIDER_DEAD` the next `run`/`resume`/`repair` dispatch reconciles the dead attempt automatically (or Root/TO runs `reconcile-dead-provider`).
- During one continuous no-progress episode, the watchdog emits one no-progress notification only at ten minutes per continuous episode (`NO_PROGRESS`, `--no-progress-seconds 600`); the Task Orchestrator then relaunches it with `--no-progress-reported`, so further unchanged no-progress time stays silent until such progress occurs, and only material lifecycle progress resets that episode: a phase transition, `active_operation` change, acknowledged PASS/finish, or terminal state that advances the current invocation.
- When a finish is rejected, the Task Orchestrator inspects the actual Harness parser error and current parent stream or bound original parent transcript. It reads the stream with tail/grep for the last finish and ACK records and never reads the whole stream file. It checks the parent's current finish/ACK, parent-owned background tasks, invocation binding and local process quiescence. The Watchdog and Harness never open child or descendant transcripts, require their ACK/idle/lifecycle records, or interpret their internal reviewer verdicts. Missing, malformed or unfinished child records cannot block submission or recovery. A provider `killed` marker before acknowledged finish is an interruption; the same marker after acknowledged finish is normal post-completion cleanup.
- The watch reports only those observations and their ordering to the Task Orchestrator. It must not bypass a gate, resume work, or mutate Harness state based on this classification.
- The Task Orchestrator also reports Agy context pressure when the provider exposes structured current-context token use and context-limit values: both values, the resulting ratio, and whether the current context has reached 100% of its limit. Per-call output token usage is not current-context use. If those fields are unavailable, it reports usage as unknown; history bytes and checkpoint truncation are diagnostic signals, not token counts. A repeated 500 or checkpoint truncation is reported as a handoff recommendation for Task Orchestrator judgment, never as authority to interrupt an active invocation or create a session.
- Before a next WORK invocation at a settled repair boundary, the Task Orchestrator uses a reported current-context ratio of at least 100% to choose `--new-conversation`. When usage is unknown, it decides from explicit truncation or repeated backend failure and reports the uncertainty; it does not infer a token threshold from log bytes. A recommendation during an active or ambiguous invocation waits for a confirmed boundary.
- The watch reports the boundary on Agy finish→FROZEN or an Agy terminal state and the Task Orchestrator does not relaunch it, so watching immediately terminates at Agy `FROZEN` or terminal state. It must not remain live during CRO review, arbitration, or repair-idle phases. The watchdog never resumes work. The Task Orchestrator interprets current parent diagnostics for repeated failure, stale finish, digest drift, ambiguous orphan registries, reframe needs and continuation decisions, and filters Root escalation when required. CRO completion or failure reports directly to the Task Orchestrator.
- The watchdog cannot edit candidate code, judge or admit findings, treat old structured output as a current finish, create a workspace or conversation, rewrite a frozen candidate, retry ambiguous state, or change verifier/state files to hide failure.
- The Task Orchestrator filters watch events and must not forward recurring heartbeat or periodic liveness to Root. Root waits event-first for up to thirty minutes with `wait_agent(timeout_ms=1800000)`, and the Task Orchestrator does not wake Root with periodic watchdog liveness. During Agy execution Root receives only an actual issue or judgment need, a Root-requiring phase transition, or a concise end-of-round summary. After Codex takeover Task Orchestrator also reports major progress every thirty minutes: resolved and unresolved issues, actual verification results and next plan. These reports are substantive task status, never process liveness. Completion, a Root-owned issue or a decision request is reported immediately without waiting for the thirty-minute boundary. No automation service is added. A Task Orchestrator message or user input wakes Root immediately; otherwise Root performs one status check at the boundary rather than polling frequently.
- Task Orchestrator resolves routine issues within its delegated scope, including bounded retries, direct status checks, and ordinary operational recovery. It escalates only a Root-reserved decision or an issue needing substantial investigation or recovery across its boundary. An escalation packet states the observed failure and sequence, task identity, round and phase, current `active_operation` or operation identity, actions already tried, affected invariant, and the exact decision or help needed. Include the candidate digest when frozen; explicitly report it as unavailable during `PRODUCING`. It does not turn a routine watchdog observation into a Root interruption.
- Root handles a simple reserved decision directly. For substantial escalated work, Root appoints one incident-scoped Solver with the packet, permitted actions, and stop conditions; Root remains responsible for synthesis and durable decisions. The Solver investigates and verifies the issue, may coordinate bounded workers or independent verifiers, and returns observed cause, actions and results, residual risk, and any Root decision required. Root hands the resulting decision or authorized action to the Task Orchestrator; the Task Orchestrator continues the same cycle. Before acting on a returned solution, revalidate task identity, round, phase, and active operation or operation identity during `PRODUCING`, or the candidate digest when frozen; if state changed, reassess the action instead of applying stale advice.
- The Solver cannot decide issue admission or closure, widen scope, decide architecture or destructive recovery, or declare completion. It must not mutate the Agy canonical workspace or frozen candidate, switch the active Agy conversation, bypass Harness/Agy/CRO gates, or use a separate repair path. Before transfer the Task Orchestrator routes in-scope admitted repair through the existing Agy flow only while the convergence and ten-round limits permit it; after transfer it dispatches Codex workers and independent reviewers. Scope or exception decisions return to Root.
- Delegate live smoke, direct execution, and context-heavy read-only investigation to a context-appropriate subagent. Use GPT-6 Luna for bounded, known mechanical investigation and repetitive execution; use GPT-6 Sol for Codex-side implementation and tests. The worker returns only the exact command, observed result, and limitations. Task Orchestrator owns in-scope issue decisions; Root owns reserved decisions and final synthesis.

## CRO review boundary and anti-patterns

- CRO first determines whether the candidate contains external integrations, data pipelines, concurrency or reconnect behavior, requirement-critical real artifacts, and what direct evidence would make the result credible. It invokes only the leaf perspectives needed for those risks.
- CRO treats the verifier as a review target: the question is not merely whether it reported PASS, but whether direct inspection or a negative control shows it catches a meaningful accepted-requirement failure.
- Directly executable behavior should be executed by CRO or a bounded execution leaf. A contained review environment's inability to execute is `UNAVAILABLE`, not candidate failure; Root may resolve it with an independently delegated direct run.
- A reopened finding is blocker-eligible only when fresh reproduction shows that the previous closure criterion actually fails. Requiring evidence stronger than the accepted closure criterion is a new requirement, not a reopened blocker.
- Blocking findings are limited to observable accepted-requirement failures, regressions, and safety or security failures. CRO must ask: “Did this review newly demonstrate a real failure, or only demand a stronger proof method for behavior that already passed?”
- Do not substitute hand-authored fixtures, provenance ledgers, log-trust systems, or meta-verifiers for a direct run when direct execution is possible. Such machinery is permitted only when the behavior cannot be executed directly and the accepted requirement genuinely needs it.
- CRO's bundle is advisory. Task Orchestrator records in-scope issue decisions; scope changes and final completion return to Root.

At most one Agy conversation is active for a task at a time. One canonical writable workspace shares the complete task lifecycle. `init` materializes that workspace exactly once and persists its exact path and stable task identity. A settled `REPAIR_REQUIRED` round may hand off to a new conversation with `run --new-conversation` (or `resume`/`repair` with that flag) before the next WORK invocation. The Task Orchestrator checks context pressure and chooses this explicit handoff; the Harness rejects the flag during active or ambiguous production and keeps the old round's identity and frozen candidate. The new conversation receives the accepted goal, current workspace candidate, and admitted repair obligations, then continues through native Boost. Historical parent results do not satisfy the current parent invocation finish/ACK requirement. Interrupted production resumes its already bound conversation; no session is found through string search.

The Agy terminal sandbox defaults to ON. A trusted task initializer may select
`--native-sandbox off` only at `init`; the choice is stored in task configuration
and reused for every WORK, resume, repair, new conversation, and finalize-only
invocation. The Harness never adds `--dangerously-skip-permissions`. Native Boost
children inherit the parent terminal setting and workspace. OFF removes OS
enforcement of the terminal's private-file and directory boundary. Task scopes,
provider tool permissions, source-drift diagnostics and TO decisions, review, and parent invocation/process gates still
apply, but prompts and tool permissions do not replace OS isolation.

The Harness establishes private Git metadata outside the candidate tree and binds
provider `GIT_DIR`/`GIT_WORK_TREE` discovery to the canonical workspace. The metadata
does not enter `candidate-v1` identity. Agy may read only explicitly configured,
validated external read-only data roots outside that workspace. It must never write,
copy, or synchronize those roots, or read or write other outside-workspace files,
including an ancestor host repository, except for the explicit task-bound Flutter SDK
capability described below. Missing
repository-level tooling or verification is a Root-owned follow-up, not permission to
use other absolute host paths. The Harness compares the declared host source scopes before
and after every WORK invocation. A change is a warning for Task Orchestrator
judgment, with existing finish evidence and candidate preserved until its decision.
It does not authorize outside-workspace writes or automatic rollback of user edits.

### Opt-in host Flutter SDK capability

Use `--flutter-sdk` at `init` or an idle task's `run`, `resume`, or `repair` when
the accepted task needs Flutter or Dart builds. The Harness resolves `flutter` and
Git from absolute host PATH entries independent of the candidate, follows the
installed Flutter executable to the real SDK root, and binds that root, its actual
Git HEAD and Git-described version to task state. Dirty tracked SDK files,
including altered launchers, block access. Subsequent rounds keep the binding; a
missing, replaced, or updated host SDK blocks dispatch for explicit resolution.
The SDK must contain a real `.git` directory, `bin/flutter`, `bin/dart`, and
`bin/cache`; a copied SDK without Git metadata or a candidate-controlled
executable is rejected.

Before provider launch the Harness creates a task-owned copy of the verified SDK
under the task directory, outside the candidate and controls. On this Darwin host,
the copy uses APFS clonefile semantics and retains real Git metadata; source and
launcher contents remain independent of the shared installation. Subsequent rounds
validate and reuse that exact copy, while an incomplete staging directory blocks
until operational recovery. The task-owned native project permits read access to
the copied SDK tree, write access to the copy's `bin/cache`, the exact canonical
workspace, and the task-owned pub cache. When sandboxing is ON, the terminal receives the copy's
`bin` directory for SDK execution, its cache for writes, and the exact canonical
workspace for app source and build outputs. Direct native Seatbelt
checks confirmed that this combination executes a task-owned binary and writes
the task-owned cache while denying writes to other files in `bin` and controls.
Before dispatch, the Harness reads Flutter lockfiles in the canonical workspace
and clones only their exact public `pub.dev` package directories and matching
checksum metadata from the host's public pub cache into the task-owned `PUB_CACHE`.
It rejects redirected package paths and digest mismatches, and requires PyYAML
to parse lockfiles. This permits offline dependency resolution without exposing
the host pub-cache configuration or credentials. For web and iOS tasks, the
provider environment sets `ANDROID_HOME` and `ANDROID_SDK_ROOT` empty so Flutter
does not inspect an unrelated private Android installation at startup.
No shared SDK cache write, SDK installation, upgrade, or source edit is authorized;
with sandboxing OFF these restrictions depend on the task contract and review,
not terminal OS enforcement. The task-owned SDK clone, public pub-cache seeding,
launchers, and output paths are provisioned in either mode.

The Harness prepends task-owned `flutter` and `dart` launchers to provider PATH.
They remove the task's `GIT_DIR`/`GIT_WORK_TREE`/`GIT_CEILING_DIRECTORIES` overrides
only for those SDK commands, so Flutter sees the copied SDK's real Git metadata; ordinary
commands retain the task-private workspace Git boundary. `PUB_CACHE` points to the
task-owned `<task_dir>/controls/flutter-pub-cache`; the WORK prompt states that absolute
path and requires native children to export exactly it, never a relative path (a relative
`PUB_CACHE` creates an out-of-scope tree inside the workspace). App `.dart_tool` and build outputs remain inside
the canonical workspace and task scope. Pass the exact exception and allowed paths
to native Boost children. The task's local PostgreSQL project, when configured,
retains its private-path deny rules and named database limits alongside these
narrow SDK grants. Other outside-workspace source, configuration, credential, and
home-directory access remains prohibited.

If Agy accidentally writes a generated report to a task-specific temporary path
outside the canonical workspace, Agy's outside-workspace write remains prohibited.
After the producer is quiescent, the Task Orchestrator may recover that observed,
task-specific report by copying its exact regular-file bytes into task-controlled
evidence; reject symlinks and special files. This grants no general permission to
read arbitrary host paths. Validate the report schema,
recompute source identities and the policy digest against the current candidate inputs,
and compare its content with the promoted report while ignoring only documented
non-semantic timestamp and path fields. Require the independent verifier and CRO
review where applicable before accepting closure. A matching location alone proves
neither report content nor closure, but location alone does not require a full
re-audit when these checks establish the report's identity and meaning. Never weaken
candidate or source checks or hand-edit round state to perform recovery.

Within each producer invocation, Agy must keep the invocation alive until every
background implementation, review, and test task it started is terminal and the work
is quiescent. Scheduling a task or completing one wait interval is not completion.
Agy must use available task or command status mechanisms to poll or wait, inspect all
results, repair failures, and invoke finish in that same invocation. Each native Boost child delivers its final result to its exact parent only
after its work and any child/background work are terminal. Native orchestrators manage
the runtime status of direct children before reporting; an actual native finish is optional.
This native responsibility does not authorize Harness or Watchdog child-record inspection. Agy must not claim completion
or invoke finish while any background task remains active.

The Harness retains actual execution-unit cleanup signals in its closure receipt.
For a native Boost invocation, signals sent after an acknowledged, fully validated
parent finish can be diagnostic when parent-owned background work is settled,
and closure proves quiescence without observer errors or unresolved identities.
It still rejects incomplete finish, active or unknown work, timeout, and source or
candidate changes after the observed finish. This rule does not reclassify older
interrupted provider units or authorize automatic quota redispatch.

For a CRO repair with a directly executable reproduction or test, Agy runs the same
reproduction before implementation to confirm the failure and after repair to confirm
closure. It does not weaken, skip, conditionally bypass, replace with a mock, or swap
in an easier proxy. If no runnable reproduction exists or the environment cannot run
it, Agy does not manufacture RED evidence; native review directly inspects
the code and relevant failure path and records the limitation. Normal, failure, and
reconnect matrices apply only when relevant to the admitted finding.

Rounds do not own writable environments. A round owns state, provider evidence, and a digest-bound review snapshot copied from the canonical workspace. The Harness observes the live projection before and after copying and the published snapshot using the same identity algorithm. Digest mismatch, sealing or read-only failure is a warning routed to Task Orchestrator before progression. Review must bind the actual selected candidate path and current digest. Read-only permissions reduce accidental mutation; if that protection fails, do not describe the candidate as immutable.

## Agy finish contract

Agy reports these five fields with their existing types:

```json
{
  "work_summary": "...",
  "tests_run": ["..."],
  "repair_evidence": ["..."],
  "internal_review_completed": true,
  "unresolved_blockers": []
}
```

Additional fields, empty summary or diagnostic strings, long strings and repeated
array entries do not reject finish. Preserve submitted reports and command order,
including repeated commands. The five required fields must still parse as a string,
three string arrays and a boolean. Additional fields cannot replace Harness-owned
task, conversation, candidate, scope or authority bindings. `internal_review_completed`
and `unresolved_blockers` are advisory reports: false or nonempty values permit
submission and remain unchanged. Independent CRO, current checks and admitted open
blockers still control CLEAN; finish never certifies quality or task completion.

### Current finish evidence and invocation binding

Register a readable report when this task/conversation/invocation's own actual finish has
its successful acknowledgement. Missing, rejected, failed, stale, withdrawn or other-conversation
finish is insufficient. Preserve current finish identity and ACK status/reason in errors. Only
this finish's acknowledgement connection is required: unrelated sibling or historical receipts,
ordinal arithmetic, argument equality and extra-field equality are not completion gates.
Historical INVALID argument rejection and ERROR do not negate a later acknowledged finish.
Execution-critical arguments are validated at execution boundaries; ordinary history, optional,
extra and display arguments are not rescreened at completion.

Unknown informational events, result placement, truncated ACTIVE/delegation lifecycles,
child lists/log URIs, metadata variations and exact output sentences or system-message
envelopes are informational. The Harness and Watchdog never open descendant transcripts.
No sentence/regex/presence matching establishes semantic completion or settlement.
Native Boost activation and current invocation binding retain their execution contracts.

### Completion registration and actual process quiescence

Completion registration is separate from execution-unit shutdown, candidate freeze and
independent review. Preserve an acknowledged finish and its report even if owned execution
is live/unknown, cleanup fails, host-source warnings arise or task documents need refresh.
Logs or errors after result cannot discard received completion. Do not dispatch another Agy
attempt because registration or cleanup failed. Actual execution-unit process quiescence
remains mandatory before freezing a candidate or granting Codex writes; ambiguous live
state blocks those operations. Registration never fabricates shutdown or candidate correctness.

### Selected task sources and settled refresh

`init --requirements-path` selects the configured requirements plus optional same-directory
`User Intent.md` and `root-dispatch.md`, including Git-ignored files. Use `--user-intent-path`
and `--root-dispatch-path` for explicit alternate workspace-relative companions. Explicitly
requested missing files fail before execution; absent undisclosed optional files are fine.
All selected files must be regular contained nonsymlink files within task scope. Copy only
selected ignored files, never an ignored sibling directory. Paths and direct-reading instructions
reach WORK/resume/repair/handoff/Codex fallback/CRO. Preserve User Intent objectives, strict
targets, non-goals and exceptions; report source conflicts explicitly. Inputs cannot widen scope.

At an idle, proven quiescent boundary, `refresh-task-sources --task-id TASK` (or matching
READY `init`) provisions missing selected files without replacing existing candidate documents,
rewriting original finish/ACK, forcing a fresh Agy run or withdrawing an old report. Existing
completion remains historical evidence. Newly supplied sources require fresh independent
current full-source review through the current-candidate recovery boundary before acceptance;
old candidate/review results do not prove conformity. Prompt construction tests prove input
delivery only, never actual model reading or live compliance.

### Output collection and acquired-result errors

Pipe readers drain stdout/stderr independently and enqueue records. Conversation and
finish observation run synchronously on the main thread within the original invocation
deadline, including original-transcript fallback. Unsupported main-thread/signal contexts
hold before provider launch. Readers never execute callbacks, and no callback writer may
remain after the invocation boundary. Deadline interruption unwinds callback finally
blocks. EOF, read/decode failure, callback failure and timeout remain distinct diagnostics.

Execution-unit cleanup runs before pipe-quiescence admission. Secure stdout/stderr writes
are attempted independently; acquisition or closure faults preserve an actual parsed
finish and the safely redacted stream projection in the existing outcome path for recovery.
A failed stream serializer can retain a projection only through the existing successful
SecurityGuard primitive. If safe projection is unavailable, record the missing scope and
safe diagnostics; never persist raw finish or stdout. Recover still requires original
ACK/current candidate identity and actual process/capability termination. Collection errors
do not certify settlement. The first original termination exception from observation, collection, closure, redaction
or secure persistence is retained in actual catch order through independent safe preservation and cleanup,
then rethrown after engine persistence. An unavailable security primitive never permits
raw stdout or finish fallback.
Capability teardown and independent persistence faults preserve safely writable actual
completion facts for recover-finish. Recovery checks the same current ACK/candidate and
observed stopped execution. A live DB/SDK connection holds even if cleanup returned
normally; harmless remaining directories alone do not. An identical general replay
preserves its already-bound review result.

### Host and snapshot warnings

Host source changes outside the canonical workspace; source-before/source-after/copied
digest mismatch; sealing or post-publication snapshot changes; and failed read-only
protection are warnings. Preserve existing finish, provider evidence, candidate and state,
then wait before any new submission or next review for Task Orchestrator's decision:
continue, recapture, recover or stop. Silence neither approves continuation nor turns a
valid finish into failure. Existing evidence may supply changed paths, diff, observation
time, current files/digests, impact and uncertainty. Missing historical diff does not add
a finish gate or require a new source-history store. Never automatically overwrite or
roll back user changes.

Task Orchestrator directly inspects the actual candidate, available parent-operation
evidence and local process observations. A continue decision binds FROZEN/review to the selected candidate_path and
current digest, including when read-only protection failed. Describe the observed
mutability honestly. Completed historical writes that explain mismatch do not imply a
current ACTIVE writer; actual concurrent writing still blocks. Candidate absence, unknown
identity or canonical scope violation remains unresolved. Changes after review require
fresh checks/review on the changed candidate; an old review cannot certify CLEAN.

Use `resolve-safety-warning --task-id TASK --decision continue|recapture|recover|stop
--reason "<observed basis>"` for the TO disposition, then inspect the returned state.
When the held WORK already has a valid retained finish and candidate, continue completes
submission itself and returns FROZEN. Proceed to current checks and independent CRO;
`recover-finish` is not a next step for that FROZEN result. For an idle bound FROZEN
candidate awaiting FINALIZE with `finish=None`, continue may clear a read-only warning
on that same selected candidate while preserving `finish=None`. Then `resume` must run
the same-conversation bounded FINALIZE and obtain current actual finish/ACK before
completion or CLEAN; the TO decision creates no finish. An incomplete or recover-held
unpublished PRODUCING result requires explicit recovery of its retained settled provider
evidence before submission; use `recover-finish` only at that recovery boundary, without
replaying WORK merely to clear a warning. Recapture selects current content; recover
follows explicit in-scope operational recovery; stop preserves the held state. Each
decision still requires actual candidate binding and quiescence; it never fabricates
finish or a passing review.

These principles apply to WORK, continuation, reactivation, recover-finish, finalize-only
and applicable legacy recovery. No parser bypass may discard current parent original ACK or local runtime
checks. Warnings use ordinary outcome/status/stderr evidence and TO authority; no separate
attestation, persistent verification ledger or monitoring service is required.

### Withdrawal and recovery boundaries

For idle unpublished PRODUCING with a report needing substantive repair, Task Orchestrator
uses `withdraw-finish --task-id TASK --provider-evidence WORK_ATTEMPT --expected-round ROUND
--expected-revision REVISION --conversation-id CONVERSATION --expected-finish-step STEP
--candidate-digest CURRENT_DIGEST`. Exact task, revision, parent conversation, settled
attempt, actual finish and current candidate must match. Preserve original streams and
transcripts; store withdrawal only in the existing outcome. An old withdrawn report cannot
be published. Explicit run/resume continues the same parent with a plain prompt and a
fresh production epoch/finish. Providers cannot withdraw reports. Published candidates
retain their review-to-repair/reopen route. Current binding and quiescence must be checked
before a recovery action; stale advice never authorizes dispatch.

## Finalize-only recovery

When a FROZEN candidate lacks finish after a legacy/interrupted transition:

1. Inspect the actual selected candidate, current digest and any warnings.
2. Resume the same bound Agy conversation in plan mode without writes or new Boost.
3. Require the current reserved attempt's actual finish and completed acknowledgement,
   with its parseable report; stream or bound original transcript may supply it.
4. Check actual candidate identity and parent-owned background-task settlement and local process quiescence. A valid acknowledged
   FINALIZE report is stored in FROZEN before subsequent host/snapshot warnings hold
   progression; those warnings preserve finish and do not consume a failed-finalizer
   attempt. Wait for Task Orchestrator's continue/recapture/recover/stop decision.
5. Inspect the resolution result. With retained finish and selected candidate confirmed,
   proceed to current checks and fresh independent CRO review. Do not redispatch FINALIZE
   or call `recover-finish` merely because a completed FINALIZE produced a warning.

Finalize-only does not create a round, workspace, conversation or review generation.
Two or more historical failures alone do not permanently exhaust recovery. Task
Orchestrator can authorize a finite additional attempt budget after verifying quiescence,
unchanged target conversation/attempt binding, the selected candidate and resolution of
the previous cause. Unresolved causes, active work, uncertain targets or exhausted extra
budget block retry. Repeated same-cause/state automatic retry is forbidden. A new finalizer
conversation is forbidden. Original reports/errors and the convergence/outer-round counts
remain unchanged by this recovery decision.

```bash
scripts/codex-agy-teamwork approve-finalize-retry --task-id TASK \
  --conversation-id CONVERSATION --candidate-digest SHA256 \
  --additional-attempts N --cause-resolution "<resolved cause and observed safety>"
scripts/codex-agy-teamwork resume --task-id TASK
```

The positive finite `N` is the additional budget for this explicit recovery decision;
it is not a new fixed product retry threshold. Approval itself performs no provider
dispatch, changes no report and supplies no success.

## Canonical state

Each round contains:

```text
round-N/
├─ round-state.json
├─ production-reframe.json (optional, PRODUCING only)
├─ codex-review.json
├─ finding-decision.json
├─ audit.json (optional, post-completion)
└─ audit-decision.json (optional, post-completion)
```

`round-state.json` is the only progression authority. Evidence-file presence never advances a phase. Persist evidence first, bind its digest, then atomically replace `round-state.json` under the round lock.

Task state separately binds the canonical workspace path, stable workspace identity, and Agy conversation. A task-level exclusive operation lock covers provider dispatch, execution-unit quiescence, snapshot publication, review/adjudication execution, and the resulting state transition. Provider evidence is stored in a unique task/round-external attempt directory so a stable provider cwd cannot overwrite an earlier attempt.

```text
PRODUCING -> FROZEN -> REVIEWED -> CLEAN | REPAIR_REQUIRED
```

An operation failure stays in the current phase. Store only the current operation/error; do not create parallel lifecycle axes.

If an admitted repair produces the predecessor digest, submit the same candidate with an unchanged-candidate warning and obtain fresh independent CRO review. Digest equality alone proves neither repair failure nor progress/stagnation. It cannot complete a round, increment the streak or create CLEAN before the existing review and TO decision flow.

`prepare-repair` creates the next round's idle, unpublished `PRODUCING` state from
the current `REPAIR_REQUIRED` round without invoking Agy or starting a Watchdog.
Supply the exact predecessor digest. Current checkpoint tasks validate the
latest basis, canonical workspace, latest confirmed snapshot, and current open
cause groups. They do not reconstruct historical rounds. Unmigrated legacy tasks
still validate their historical review/decision lineage before migration. An exact
replay of the untouched prepared state is idempotent; stale input, drift, a live
provider, or any other phase fails closed. Root may
then record a production reframe on that idle round. `run`, `resume`, or `repair`
continues that same round with native Boost, followed by
the usual freeze, independent CRO review, current issue decisions, and Root completion gates.

### Root idle production conversation handoff

For repeated current-provider failures such as truncated parent records, Root
may run `prepare-handoff` at an idle, unpublished repair `PRODUCING` boundary.
This administrative command does not dispatch a provider or start a Watchdog.
It requires exact expected round, pre-handoff revision, conversation, predecessor
and current live workspace digest. Obtain the live digest with the Harness
candidate identity function; an arbitrary directory checksum is not equivalent.
The task lock covers validation and atomic round-state replacement.

The Harness validates the predecessor snapshot, review/decision lineage, every
carried obligation, scope, task/workspace identity, and existing reframe bindings.
All WORK execution units must have valid closure or already-bound abandonment
evidence, with a fresh read-only process observation proving no owned or canonical
workspace process remains live. Missing, partial, uncertain, stale or malformed
evidence rejects the transition. Unbound publication artifacts also reject it.
Historical attempts do not contain durable round identifiers: their logs explain
the incident but are not retrospectively asserted to belong to a particular round.
Root's exact current-state instruction authorizes this idle boundary.

One `production_handoff` context in `round-state.json` preserves the original
conversation/revision, config bindings, live digest, reframe ref, obligation and
review-history bindings. Only the current conversation becomes pending (`null`).
Prior rounds, provider evidence, reframe bytes, candidate files and all obligations
remain intact. The reframe is validated against that preserved original context,
including the narrow legacy revision rule; it is never rewritten for the successor.
No candidate, finish, review generation or finding decision is created.

This bounded transition supports one handoff per round, where the original
conversation equals the settled predecessor's conversation and the round has no
previous handoff marker. An exact prepare replay while still idle `PRODUCING` is
idempotent and never resets a successor that has already initialized. Other
conversation histories require separate Root recovery; do not edit durable state.

Then `resume` (without `--new-conversation`) launches WORK in the same canonical
workspace and requires native Boost through the
current parent finish/ACK, parent background-task and local process gates, with original transcript fallback. Quiescence and lineage are rechecked
before dispatch. A `HANDOFF_START` operation is reserved before starting a pending
successor; its observed init atomically binds the new conversation and clears that
reservation. A crash before durable init leaves an unknown operation and fails
closed rather than creating another conversation. Escalate that exact state to
Root; no automatic retry or manual state reset is supported. After durable init,
a failed WORK resumes the exact successor, preserving partial producer work.
A successor that produces the predecessor digest submits that candidate with
an unchanged-candidate warning and fresh independent CRO review. Unknown operations and interrupted publication
remain blocked. Record any Root reframe before preparing handoff; post-handoff
reframe writes are rejected before creating evidence.

```bash
scripts/codex-agy-teamwork prepare-handoff --task-id TASK \
  --expected-round N --expected-revision REV \
  --expected-conversation OLD_CONVERSATION \
  --predecessor-digest PREDECESSOR_SHA256 --live-workspace-digest LIVE_SHA256
# Task Orchestrator then runs the provider in the background with one background `watch`:
scripts/codex-agy-teamwork resume --task-id TASK
```

### Root production reframe

Root may append one `production-reframe.json` to an unpublished `PRODUCING`
round with an existing bound conversation and no active round operation. In a
repair round, the predecessor remains required and the input covers every carried
finding as before. In
round 1, the predecessor, carried findings, repair obligations, and completed
review history must all be empty; the existing provider check must establish
closed, quiescent execution before recording the reframe. The input contains only
a human directive and one outcome statement for every carried finding, so round 1
uses `"finding_outcomes": {}`. It is not a finding decision and cannot resolve or
replace historical repair obligations.

The evidence binds the task, round and pre-reframe revision, current live digest,
predecessor, conversation, canonical workspace identity, scope, prior repair-
obligation content digest, goal digest, completed-review history digest, and any
interrupted-provider abandonment receipts. The recorded live digest is immutable
provenance for the reframe moment; later partial producer edits may evolve the live
digest without replacing that evidence or blocking same-round, same-conversation
retry. Producer retry still requires an unpublished `PRODUCING` round and exact
round, conversation, workspace, predecessor, goal, scope, obligation, and history
lineage. An
exact replay is idempotent; changed input or stale bindings fail closed. Reframing
does not create a round, workspace, conversation, candidate, review, or generation.
Subsequent producer prompts use the superseding directive plus any carried finding
outcomes and omit the older mechanism-prescriptive obligation text. Round 1 resumes
the same conversation through provider-native Boost; the reframe does
not waive later external or full-requirements acceptance.

Evidence written by the immediately preceding reframe implementation may omit both
`goal_digest` and `review_history_digest`. Producer resume accepts only that exact
legacy omission, with all other fields exact, the evidence digest still bound, the
current task goal loaded from durable task configuration, and the unchanged
predecessor-ending review history at exactly the post-record revision. One missing
field, mismatched present values, extra fields, lineage drift, or byte tampering fails
closed. Compatibility reading never rewrites or migrates the historical evidence.

An interrupted provider registry is never discovered as mutation authority, deleted,
or rewritten by reframe. Root explicitly supplies exactly one registry path, its
current byte digest, unit ID, and direct PID/start identity. The Harness accepts only
that exact `ACTIVE` registry inside the task's provider evidence. Before recording
reframe, a read-only inventory counts unresolved `ACTIVE` registries: zero permits a
no-binding reframe, exactly one requires all five exact bindings, and more than one
fails closed without changing state, registries, or receipt paths. The inventory is
detection only and never selects mutation authority. The exact reconciler verifies every
recorded owned PID/start identity is absent, and appends an `ABANDONED_UNKNOWN`, non-
quiescent receipt bound to the original registry digest. PID reuse with a different
start identity counts as absence; a still-live exact identity or any observer
failure rejects the operation without writing a receipt. Other registries remain
untouched.

The provider environment is marked as non-administrative, and reframe is also
rejected when invoked from inside the canonical workspace. Agy cannot use its WORK
invocation to mutate reframe state.

`abandon-provider` exposes the exact interrupted-provider reconciliation independently
of reframe, including an initial unpublished round with no repair predecessor.
Root supplies `--task-id`, `--expected-round`, `--expected-revision`,
`--expected-conversation`, and all five `--abandoned-*` bindings shown above.
It requires an idle unpublished `PRODUCING` round and rejects provider or canonical
workspace callers, stale bindings, and other unresolved ACTIVE registries. Out-of-scope
workspace entries never block abandonment: the result lists them as
`out_of_scope_entries` so TO decides whether to `recover-generated` them or leave them.
Fresh read-only process observation must prove both every recorded exact identity
and any unrecorded process in the canonical workspace absent before appending the
existing `ABANDONED_UNKNOWN`, `quiescent:false` receipt. It changes no registry,
round, task, workspace, or conversation and never manufactures finish evidence.
Exact replay verifies the original receipt and bindings. Fresh WORK with native
Boost in the same round/conversation is permitted only for the exact historical
Root-approved missing-outcome exception described in the finish contract, after
`resume` revalidates its receipt, ACTIVE registry and fresh full process absence.
An unsettled native outcome without a finish whose attempt carries an exactly bound
abandonment receipt is historical evidence, not a pending invocation: after a fresh
full quiescence proof the next WORK is a fresh `/boost` dispatch, never a stream
continuation of the abandoned attempt (see the one-shot recovery continuation below). Missing or
interrupted stream output alone is not a finish; current original transcript evidence
can establish an actual completed finish and its acknowledgement.
Repair-round reframe additionally requires a predecessor before any receipt is written.

### Dead harness-parent reconciliation

A normal WORK run always closes its execution unit (`CLOSED` plus a quiescent closure
receipt) before persisting `agy.stdout.ndjson`. An `ACTIVE` registry with neither a
closure nor an abandonment receipt therefore means the harness parent itself was killed
mid-run. At the start of every `run`/`resume`/`repair` dispatch, inside the task lock and
before quiescence checks, and on demand through
`reconcile-dead-provider --task-id TASK`, the Harness inventories
`provider-evidence/work-*` for an idle unpublished `PRODUCING` round. An attempt is dead
only when every recorded owned identity is absent and one fresh full process snapshot
shows no live process in the canonical workspace; a live, reused-but-matching, or
unobservable process fails closed with no evidence written.

While a WORK run is in progress the Harness appends each redacted record to
`agy.stdout.partial.ndjson` with the same redaction as the final stream; the partial
file is removed once the unchanged final `agy.stdout.ndjson` is written. The pending
outcome also records the validated conversation. The JSON result classifies every attempt:
- `RECOVER_FINISHED`: the observed finish still binds the current candidate and source
  scope, its conversation was recorded and a redacted stream (final, partial or
  projection) was persisted. The unit is closed observation-only and the normal
  `recover-finish` settles that stream under its unchanged rules; dispatch returns its
  result.
- `RECOVER_CONTINUED`: every other dead attempt receives the exact `ABANDONED_UNKNOWN`
  receipt (a finish observation without any persisted stream takes this path), as does
  an attempt left `CLOSED`, unsettled and streamless by a failed `recover-finish`. The
  current round then owes exactly one automatic recovery continuation: the next
  `run`/`resume`/`repair` durably claims `recovery-continuation.json` in the dead attempt
  before dispatch and starts a fresh native WORK in the same conversation and canonical
  workspace (partial work preserved). Its prompt states the external interruption and
  asks Agy to inspect the workspace, finish the work and emit the normal finish. It is
  judged only on its own stream; no prior-stream evidence is invented. Only dead-harness
  attempts qualify: reconciliation writes `dead-harness-reconciliation.json` with the
  receipt it creates, and an attempt Root abandoned explicitly through `abandon-provider`
  or reframe is history only and never earns an automatic continuation.
- `ABANDONED`: the continuation was already consumed (`continuation: consumed`), or the
  dead attempt was itself a recovery continuation (`escalate`). A dead continuation is
  never retried automatically: dispatch fails explicitly and the Task Orchestrator
  escalates to Codex fallback.
- `CLOSED`/`NOT_ACTIVE`/`ALREADY_ABANDONED`: untouched.

The explicit `reconcile-dead-provider` command never dispatches WORK: it reports
`RECOVER_CONTINUED` as `continuation: pending-next-dispatch`, settles a
`RECOVER_FINISHED` attempt through `recover-finish`, and also reports
`out_of_scope_entries`. Reconciliation never applies the workspace scope gate.

## Current checkpoint and cause groups

New CLI `init` tasks use the current checkpoint. Existing tasks activate it only
with `migrate-checkpoint`; no normal command implicitly migrates a task. The
Python compatibility API accepts `latest_checkpoint=True` for new tasks.

`task.json.current_round` is the atomic pointer selecting the current
`round-state.json`; round-state is the only progression authority for that selected
round. No directory scan can override the pointer. `latest_basis` stores accepted
requirements identity, canonical workspace identity, the confirmed input snapshot,
carried issue cases and the compact reviewed-digest set. A published current
`candidate_digest`/`candidate_path` supersedes that input candidate for review.
Each new round has its own digest-bound `basis/` copy, so prior round directories are not
normal resume inputs. Feedback and rounds remain for audit; do not delete them as
part of normal operation. Provider quiescence evidence remains required for safe
dispatch and handoff; it is not replaced by review history.

Publish the basis snapshot and round state first, then atomically replace the task
pointer before dispatch. A crash before the pointer cannot select a staged round.
Migration staged state blocks legacy resume and requires exact migration replay.
An active or unknown operation, active/ambiguous provider, invalid pointer, changed
requirements or missing/unidentifiable basis fails closed without falling back
to older rounds. Snapshot mismatch uses the warning/TO decision flow and must bind
the actual selected current candidate. Migration does not increment the legacy revision, rewrite reframe
bytes, fabricate prior checks, or certify old closures. See
[activation and migration](references/latest-checkpoint.md).

Each open issue is a cause group containing every reproduction case:
`case_id`, `cause`, `setup_input`, `expected_result`, `closure_criterion`.
New CRO findings include `cases`; Task Orchestrator chooses the grouping based on
cause, without automated text similarity. `CARRY` retains a group; `DUPLICATE`
merges its cases into an open target. Duplicate chains, cycles, and conflicting
case identities are rejected. Legacy findings remain one case each, explicitly
labelled when their setup was not recorded; no reproduction evidence is invented.

`RESOLVED` requires fresh current-candidate `check` execution plus independent CRO
confirmation for **every** case. Codex PASS does not close an existing blocker.
`CLEAN` also requires independent review of the **full accepted requirements**, even
with zero open issues. `CLEAN` means ready for Root's final completion decision;
it never grants commit authority. Failed/unknown checks cannot close issues.

Native Boost agents receive compact open cause groups and cases,
the current workspace, and accepted requirements. Use `review-context` for the
independent CRO: it contains the frozen candidate, requirements, open cases and
outer current checks, excluding Agy summaries, internal verdicts and repair claims.
Checks run in a disposable copy. Regenerated reports and check stdout are
diagnostics only; for actual-source cases the CRO inspects the selected original
candidate report and executed source evidence before confirming closure.
The CRO independently inspects code and check relevance; a command exit code alone
cannot establish semantic correctness. Its `current_confirmation` binds the round,
requirements digest, current `check_ids`, confirmed case IDs and whether it reviewed
the full requirements. No automatic generation-based Arbiter is needed for current
checkpoint issue decisions; Root still handles scope/architecture disputes.

Legacy tasks without the pointer retain the former decision protocol solely for
safe compatibility and migration. Do not label them activated or use legacy CLEAN
as evidence for current-checkpoint completion.

## Task Orchestrator operational recovery

The provider owns complete parent structured record delivery. Consume only the current
parent's authoritative `transcript_full.jsonl` when original-record recovery is needed;
`transcript.jsonl` is a display export and cannot replace original call/ACK identity.
The Harness and Watchdog never inspect child or descendant execution records, including
historical custom-teamwork reviewer reports. Internal report normalization and child
verdict/candidate interpretation are not recovery requirements.

`recover-finish` reparses the existing settled parent invocation, checks current
task/conversation/epoch, actual parent finish acknowledgement, parent-owned background
tasks and local execution-unit quiescence, and routes host/snapshot warnings to TO before
publishing the selected current candidate and returning FROZEN for independent CRO review.
The provider outcome records the completed in-scope source identity as well as full
candidate identity, so relocating only out-of-scope generated artifacts does not
invalidate that binding. Every submitted candidate still receives fresh outer
independent CRO review. Do not rerun implementation merely to repair parent formatting.

Provider settlement is recorded before strict candidate capture. If capture rejects a generated link, `outcome.json` retains the actual finish/conversation and capture diagnostics, with unavailable identities explicitly null. Capture failure still blocks publication; it does not authorize following links or accepting source changes.

Agy stdout persistence decodes each valid physical JSON record, applies the existing secret guard to string values, and reencodes JSON. Keys, arrays, scalars, record ordering and newline framing are retained; escaped quotes and backslashes cannot be consumed from serialized record syntax by redaction. Live acceptance still parses the original in-memory provider stream. Blank physical lines and unknown informational native events do not block completion. Non-native protocol contracts retain their applicable validation, and malformed records persist as explicitly malformed redacted diagnostics rather than repaired protocol events. `provider_runtime.redact_agy_stream(text, guard)` is the same narrowly scoped serializer available for Root's in-memory sanitization.

After Root-authorized generated-artifact relocation, Root may explicitly recover an unavailable or changed historical candidate binding with `recover-finish --task-id TASK --provider-evidence WORK_ATTEMPT --root-recovery-exception --current-candidate-review REPORT.json`. REPORT uses the existing Codex review bundle schema, binds the exact current candidate, and supplies `current_confirmation` for the current round and existing accepted-requirements digest with `full_requirements_review: true`. Empty check IDs are permitted for an unpublished first round. Root must obtain actual independent full accepted-stage inspection; the flag is not permission to invent a review or an old reviewer identity. The original provider outcome remains untouched. The original parent stream must still pass its current invocation/epoch, current finish/own ACK protocol in the exact task/conversation, and the current workspace must satisfy canonical scope, actual selected candidate identity and quiescence checks; host/snapshot warnings follow TO judgment before progression. Provider invocations cannot use recovery. Later substantive work affects candidate currentness and review, not preservation of the acknowledged report.

The exception accepts completed PASS or FINDINGS reviews and always imports the supplied report. Publication, finish and review become one atomic round-state transition; exact replay preserves the same snapshot and findings after an interruption. FINDINGS proceed through normal finding admission and repair, and REVIEWED or FROZEN alone does not mean task completion. Normal historical-binding recovery retains its unpublished PRODUCING boundary, canonical scope and current candidate binding; host/snapshot diagnostics follow the same warning/TO decision policy.

For a specifically authorized legacy redaction-corrupted record, Root may derive a sanitized stream in memory from the exact uniquely identified authoritative Output, first proving that applying the old redactor reproduces the damaged record byte for byte. Preserve the original evidence and never write raw secret-bearing reconstruction. With the explicit current-review exception, `--provider-stream /absolute/WORK_ATTEMPT/agy.sanitized.ndjson` selects only a plain nonsymlink direct file inside that exact provider-evidence directory. The default remains `agy.stdout.ndjson`. The override does not fabricate fields or bypass conversation, parent invocation, independent CRO, actual finish/ACK, canonical scope, selected-candidate/current-review or quiescence checks; ambiguous authoritative content remains blocked.

Task Orchestrator may use `recover-generated --task-id TASK --expected-round ROUND --expected-revision REVISION --path RELATIVE_PATH --provider-generated-confirmed` for known caches, temporary probes, reports, or provider state. Inspect actual contents and provider activity to establish generated ownership; a filename alone is insufficient. After quiescence the command preserves nominated artifacts intact under the task's `recovered-generated` directory, outside the candidate, and keeps source-scope guards. This host recovery boundary resolves provider sandbox deletion denials without widening provider host access. Repeat `--path` for additional confirmed items. User files, source edits, unclear ownership, symlinks, and special entries require Root judgment. Routine confirmed generated cleanup needs no repeated Root approval.

For exact generated entries that routine guards reject, Root may explicitly add `--root-recovery-exception` after inspecting the nominated tree and confirming generated ownership with `--provider-generated-confirmed`. This permits source-scope descendants, source-like generated files, and link entries, including links to external or missing targets. The command relocates link entries intact and never reads or follows their targets. It reconstructs the original host projection under the task's original identity algorithm and reports host drift for TO judgment; initial projected files and validated predecessor inputs remain protected. Scope roots, overlapping nominations, linked ancestors, special entries, mixed unsafe batches, stale or active state, and cross-volume moves are rejected before relocation. Source-scope cleanup changes the reviewed source identity, so Root supplies a fresh independent current-candidate review through the explicit `recover-finish` exception. This does not authorize moving or scanning external regular files.

## Optional named local PostgreSQL capability

Agy's terminal uses the task's persisted sandbox setting; local PostgreSQL access is supplied by a task-local native stdio MCP plugin. The plugin never executes candidate Python or shell commands on the host. Sandbox OFF is permitted with a named database, but removes OS enforcement that keeps terminal commands away from private configuration and the host database service. The DB plugin's named-role, SQL interface, AST/function, transaction, and result limits remain active; those guards do not constrain arbitrary unsandboxed terminal access. Ordinary tasks retain their existing provider environment and role routing.

Install `requirements-local-db.txt` into a dedicated host Python environment, then opt in at `init`, or at an idle existing task's `run`, `resume`, or `repair`:

```bash
scripts/codex-agy-teamwork resume --task-id TASK --local-db NAMED_DATABASE \
  --local-db-python /absolute/dedicated-runtime/bin/python
```

The default is read only. Include `--local-db-write` on the initial opt-in to permit bounded data and schema changes. The named database, interpreter and access mode are fixed for that task; repeat identical options or omit them on subsequent resumes. Configuration changes are rejected. The host connection uses `PGHOST` (localhost by default), `PGPORT`, `PGUSER` and `PGPASSWORD`; supply credentials through the trusted host environment, never the goal, CLI arguments, candidate or plugin config. A superuser, database/role creator, replication or RLS-bypass role, or a role inheriting other roles, is rejected. The implicit `pg_database_owner` membership of the named database's owner is permitted.

The tool is `call_mcp_tool` with `ServerName: mpdb_db`, `ToolName: query`, and `Arguments: {"sql": "SELECT %s AS value", "params": [42]}`. `params` is optional and accepts positional arrays or named objects using psycopg placeholders. Driver quoting precedes real PostgreSQL AST validation; SQL-looking parameter values remain values. Each call is one atomic transaction. Explicit transaction wrappers require `BEGIN` first and `COMMIT` or `ROLLBACK` last; incomplete wrappers are rejected before executing writes. Errors and result byte-cap failures roll back the call.

Supported statements are SELECT, ordinary INSERT/UPDATE/DELETE, and table/index/schema creation, alteration, deletion and truncation. Nested mutation is forbidden in read-only mode. Administrative statements, role changes, extensions, functions/procedures, COPY, filesystem operations and external-connection functions are rejected. Functions are limited to the explicitly listed DB-only builtins in `local_db.py` and are AST-qualified to `pg_catalog`, with a fixed `pg_catalog,public` search path; Explicit operators, ORDER BY USING operators and index opclasses in custom schemas, and explicit custom types, are rejected by the SQL AST boundary. Supported builtin types and explicitly selected index opclasses are resolved in pg_catalog; ordinary implicit operators, collations and serial column shorthand retain PostgreSQL semantics. Direct custom stored function calls and unsupported SQL require a separate capability decision. Existing views, triggers, implicit dispatch and SECURITY DEFINER objects remain governed by the least-privilege role and trusted database contents: review those grants before opting in. This capability does not guarantee that existing database objects cannot invoke stored code. Limits are 64 KiB SQL, 64 KiB parameters, eight statements, 200 returned rows per result, 64 KiB total output, five seconds per statement and one second per lock wait. Truncated rows are explicitly marked.

The host executor and private credentials stay outside candidate and added directories. With sandboxing ON, the task's native project denies credential reads and writes to private configuration, executor, plugin, task options and the configured interpreter/dependency roots, including resolved aliases. With sandboxing OFF, those native project grants do not provide an OS terminal boundary. Directory permissions use literal paths, which cover descendants; permission globs are unsupported by the terminal sandbox. Python isolated mode excludes candidate imports and startup hooks. DB and service credentials, including `CATALOG_DB_*`, are removed from the opted-in Agy environment. Missing dependencies, invalid boundaries, conflicting user plugins/projects and unsupported platforms fail closed. A bounded native CLI parser check rejects unsupported required flags without calling a model; exact task project/policy serialization and runtime paths are checked during setup. This boundary has been exercised on the current Darwin installation. The native CLI exposes no trustworthy installed-version API, so an upgrade or policy/configuration change requires renewed direct isolation checks before use; compatibility with untested versions is not claimed. No paid model probe runs automatically on every invocation.

The MCP capability belongs to the task's native project. Native Boost chooses agent types; do not override its role protocol to recreate custom workers. DB-dependent agents must actually inherit the MCP tool. If a native agent lacks it, the parent performs the bounded query and passes its result instead of inventing access. Review queries remain read only. Existing current-parent finish, acknowledgement, parent background-task settlement, host isolation and local process gates remain required.

Each dispatch installs only the task plugin and task-owned native project. Resume restores the same project identity and capability. After execution, it removes the plugin, revokes private configuration, stops servers using their exact PID/start identity, and restores prior task-project bytes. Interrupted task-owned setup is reconciled on reentry; unrelated user plugins/projects are preserved. Verification uses separately owned disposable databases and least-privilege roles, and cleans them without changing the main application's database ownership or data.

## Safety retained

- Project tracked and non-ignored untracked files within declared scopes. Also project the configured `--requirements-path` and selected optional/explicit companion sources, even when Git ignores them; do not copy other ignored siblings or directories. Initializing retries recover that missing source before publishing READY, and the source remains candidate-bound. The explicitly configured requirements source must remain a plain in-workspace file with plain directory ancestors.
- Never publish out-of-scope entries: publication, canonical-workspace candidate identity and isolated check copies exclude them (special entries still fail). Builds and tests legitimately leave generated entries such as caches, so out-of-scope live entries never block WORK dispatch, recovery, abandonment, handoff, reframe, prepare-repair, audit, reopen or safety decisions; each records them as a task diagnostic. Task Orchestrator decides whether to relocate confirmed generated artifacts through `recover-generated` after process quiescence or leave them excluded.
- Permit workspace and snapshot symlink entries, including directory and dangling links. Preserve link text when projecting and copying; bind that text in candidate identity without traversing or sealing referents. Seal the containing directories so links cannot be replaced. Reject special entries. Canonical roots and harness-owned state/evidence retain their distinct substitution protections.
- Never include `.codex-agy-teamwork` execution residue in candidate identity.
- Run Agy in the task's persistent canonical workspace and require its owned process unit to become quiescent before snapshotting.
- Bind Git discovery to private task metadata whose work tree is the canonical workspace; never allow ancestor host-repository discovery.
- Preserve host source changes as warnings and wait for Task Orchestrator judgment before new submission or review; never automatically roll back user changes.
- Redact persisted provider output.
- Persist the Agy conversation ID in round and task state as soon as its `init` event is observed, before terminal output, so interrupted `PRODUCING` resumes the established conversation and exact canonical workspace.
- Copy to a temporary snapshot and observe source-before/source-after/copied/current digests and read-only protection. Mismatch or sealing/read-only failure warns and waits for TO; selected path/digest and fresh CRO binding remain required.
- Task Orchestrator invokes CRO read-only against the frozen candidate through collaboration, then imports its digest-bound bundle; delegate any needed writable or live execution to a separate bounded worker outside the candidate.
- The Agy provider hard limit (`--agy-timeout-seconds`, also passed as `--print-timeout`) defaults to 14460 seconds: four hours plus a 60-second margin. The Codex timeout stays 1800 seconds.
- A provider timeout is an unknown operation outcome; resume from durable state instead of silently redispatching completed work.
- Existing `codex-agy-task-v1` tasks fail closed and require explicit recovery or migration; the Harness never guesses their old per-round workspace.

## Post-completion audit and admission lifecycle

A completed `CLEAN` round can undergo a minimal append-only post-completion audit and admission lifecycle while preserving the existing `CLEAN` round review and finding decision byte-for-byte:

1. **Harness-owned Read-only Audit**:
   - The Harness executes a reserved read-only audit against the frozen candidate snapshot and derives findings solely from validated provider output, returning a unique attempt/execution identity and evidence reference/digest via `AuditExecutionResult`.
   - Caller injection of findings, audit files, or execution provenance is prohibited.
   - The Harness binds exact task, round revision, scope identity, canonical workspace identity, conversation, candidate digest, original review and decision refs, execution provenance (`execution_id`, `evidence_path`, `evidence_digest`), audit digest, exact finding content, violated accepted obligations, and evidence into `audit.json`.
   - Authoritative Binding Validation: Before every audit read or admission use (`read_audit`, `audit_findings`, `record_audit` replay, and `record_audit_admission` / `reopen`), the completed audit's bindings are strictly validated against current authoritative task configuration and round state across all 10 dimensions:
     1. `task_id` (must match `task.json`)
     2. `round_number` (must match round state)
     3. `round_revision` relationship (`revision == audit_round_rev + 1` pre-admission, or `audit_round_rev + 2` post-admission)
     4. `scope_digest` (must match round state and authoritative scope digest independently derived from `task.json` scopes via `hashlib.sha256(json.dumps(config["scopes"], separators=(",", ":")).encode()).hexdigest()`; reordered or altered scopes fail closed)
     5. `canonical_workspace_path` (must match `task.json`)
     6. `workspace_identity` (must match `task.json`)
     7. `conversation_id` (must match round state)
     8. `candidate_digest` (must match round state)
     9. `original_review_ref` (must match round state `codex_review_ref`)
     10. `original_decision_ref` (must match round state `finding_decision_ref`)
   - Any mismatch or configuration/state drift fails closed before findings are returned or admission state is written.
   - Idempotent Audit Replay: Replaying the exact same audit returns the existing bound state without provider redispatch. Both pre-admission and post-admission replays validate persisted execution evidence, all authoritative bindings, and exact equality of the complete normalized audit payload (including execution provenance), allowing only the documented revision relationship difference (`audit_round_rev + 2` post-admission). Changed provenance, findings, conversation, scope, or workspace identity strictly fail closed.
   - Execution evidence validation parses and strictly validates the bound execution-unit closure receipt from the hashed evidence tree (`execution-unit/execution-unit-closure.json`), requiring `unit_id == execution_provenance.execution_id` and quiescent completion; missing, malformed, non-quiescent, or mismatched receipts fail closed during audit recording and every subsequent read/use.
   - Tampering, external finding injection, stale drift in revision/digest/scope/workspace, missing/substituted/mismatched execution evidence, and evidence-file presence without bound state all fail closed.

2. **Reopen / Admit Operation**:
   - A separate reopen/admit operation transitions `CLEAN` to `REPAIR_REQUIRED` only for blocking findings admitted from that exact completed audit.
   - It does not create a candidate, finish, workspace, conversation, or review generation.
   - Validates all 10 authoritative bindings against current task configuration and round state before admission recording or any legacy Arbiter dispatch; any drift fails closed (`EngineExecutionError`).
   - In unmigrated legacy audit flow, generations 1-2 use Root decisions; generation 3+ automatically launches the existing Finding Arbiter with exact `audit_digest` and `finding_content_digest` binding. Current checkpoint in-scope issue decisions belong to Task Orchestrator.
   - Admission replay checks durable state first before any Arbiter dispatch (zero provider redispatch on replay; changed decisions fail closed).
   - Rejected, downgraded, or out-of-scope findings leave the round in `CLEAN`.
   - Current-checkpoint audit duplicates merge every case into an open target and require a case-specific closure criterion; closing the target requires current checks and independent confirmation for all merged cases.
   - Idempotent: replaying the same admission decisions returns the existing state; changed decisions fail closed.

3. **Repair Resume**:
   - An admitted blocking finding produces repair obligations.
   - Before Codex transfer and only while the convergence and ten-round limits permit it, existing `repair` (or `run`) resumes the current Agy conversation and canonical workspace for round N+1. At this settled boundary, Task Orchestrator may pass `--new-conversation` to hand off before repair.

## Commands

New tasks may explicitly select `--candidate-identity-algorithm codex-agy-candidate-v2-pyc`
at `init` to ignore only direct regular `__pycache__/*.pyc` in candidate identity.
Existing tasks retain v1; `.runtime` reports always remain candidate-bound.

New tasks may repeat `--external-read-only-dir /absolute/path` at `init` to
grant existing data directories to Agy and its native Boost children. The roots
must be plain directories outside task state and projected source scopes. The
Harness scans entry metadata to reject links, special files, hard links, and
unreadable subtrees without reading data file contents. Canonical root paths are
fixed in task configuration. The macOS provider and disposable-check sandboxes
permit reads while denying writes, deletes, permission changes, and renames to
these roots. The data stays outside the task workspace, snapshots, and disposable
check copies; the Harness does not copy, hash, chmod, rename, or delete it.

```bash
scripts/codex-agy-teamwork preflight
scripts/codex-agy-teamwork init --task-id TASK --goal "..." --scope src,tests,requirements \
  --requirements-path requirements/REQUIREMENT_ID/requirements.md \
  --external-read-only-dir /absolute/existing/data
scripts/codex-agy-teamwork run --task-id TASK
scripts/codex-agy-teamwork status --task-id TASK
scripts/codex-agy-teamwork migrate-checkpoint --task-id TASK --expected-round N --expected-revision REV --live-workspace-digest SHA256
scripts/codex-agy-teamwork check --task-id TASK --argv-json '["python3","-m","pytest","-q"]' --case-id CASE
scripts/codex-agy-teamwork abandon-check --task-id TASK --expected-round N --expected-revision REV --expected-attempt ATTEMPT --expected-candidate-digest SHA256
scripts/codex-agy-teamwork reconcile-dead-provider --task-id TASK
scripts/codex-agy-teamwork review-context --task-id TASK
scripts/codex-agy-teamwork resume --task-id TASK
scripts/codex-agy-teamwork prepare-repair --task-id TASK --predecessor-digest SHA256
scripts/codex-agy-teamwork reframe --task-id TASK --reframe-file /absolute/path/reframe.json
scripts/codex-agy-teamwork import-review --task-id TASK --review-file /absolute/path/review.json
scripts/codex-agy-teamwork decide --task-id TASK --decision-file /absolute/path/decision.json
scripts/codex-agy-teamwork audit --task-id TASK
scripts/codex-agy-teamwork reopen --task-id TASK --decision-file /absolute/path/decision.json
scripts/codex-agy-teamwork repair --task-id TASK
```

`decision.json` contains only `decisions`. Each upheld decision includes `rationale` and `closure_criterion`. It never contains caller-authored authority or Arbiter output.

`reframe.json` contains exactly `directive` and `finding_outcomes`, where
`finding_outcomes` maps every currently carried finding ID to a non-empty human
outcome statement; an initial round with no carried findings uses an empty map.
Decision, resolution, and authority fields are rejected.
When reconciling one interrupted provider unit, Root additionally supplies all five
CLI bindings together: `--abandoned-registry`, `--abandoned-registry-digest`,
`--abandoned-unit-id`, `--abandoned-pid`, and `--abandoned-start-identity`. Partial
bindings fail closed; these administrative bindings never enter `reframe.json`.

`audit.json` is generated strictly by the Harness containing `findings` (with `finding_id`, `description`, `violated_obligation` / `violated_accepted_obligation`, and `evidence_refs`) and harness execution provenance. Caller injection is rejected.

`reopen` (alias `admit`) accepts `--decision-file` with `decisions`. Only unmigrated legacy generation-3+ tasks launch the Finding Arbiter for audit findings. Current checkpoint in-scope audit decisions belong to Task Orchestrator.

While Agy owns execution, `run`, `resume`, and `repair` all resume from `round-state.json`: a frozen missing finish uses finalize-only in the same workspace, a finalized frozen candidate waits for the Task Orchestrator's CRO review and `import-review`, and `REPAIR_REQUIRED` starts the next round in the current Agy conversation and workspace unless `--new-conversation` explicitly starts a successor there. They also continue an idle round created by `prepare-repair`.

Root may authorize one interrupted first native invocation to continue with
`resume --continue-interrupted-attempt work-HEX --expected-round N
--expected-revision REV --expected-conversation UUID`. Supply all four exact
bindings together and keep the same task, workspace, project and parent
conversation. This is an explicit operational recovery decision, not a normal
resume. It requires an unpublished idle PRODUCING round, the original pending
native-Boost outcome and provider-attested activation. A genuine ERROR/interrupted
terminal requires its provider-backed restart stop notice. A first invocation with
no terminal result instead requires an exact CLOSED local execution unit, fully
acknowledged original parent operations, settled parent-owned background tasks and
an exact parent management observation settling every known delegation. A running,
unlisted or unknown provider producer blocks dispatch even when local processes are
absent. Child records never supply this observation. It also requires
host warning resolution under TO judgment, valid external read-only roots and
fresh local process absence. Active or unknown operations, another pending attempt, prior continuation
ancestry, missing parent stop/settlement evidence or changed bindings fail closed.
The failure outcome retains its genuine acquired conversation, actual invocation
start, process returncode, termination classification, acquisition errors and local
closure. Missing or conflicting acquisition stays an explicit failure; a retained
binding never supplies a terminal result, finish or ACK. WORK task/round identity
becomes visible immediately from a genuinely validated acquired prefix. Final invalid
acquisition restores only this attempt's introduced binding through checked existing
owners; preexisting identity and an exact successor HANDOFF_START unknown reservation
remain protected. Raised storage writes are read back under owner locks; uncertain or
changed ownership fails closed. A valid init without a trailing newline binds late
from the final authentic acquired result. Raw unvalidated init cannot bind WORK identity.
Current finish/candidate observation still runs at the live original receipt boundary.
Every acknowledged send_message recipient also requires exact post-message parent
management settlement, even when no creation receipt for that recipient was streamed.

The original outcome and stream stay unchanged and pending. Recovery sends one
plain prompt to that parent; it never launches another `/boost`, project or parent
conversation. Current parent finish/ACK, current invocation/epoch, parent-owned
background-task settlement and local execution-unit quiescence must be verified.
No child or descendant records, result ACKs or idle observations are required.
Later ordinary work skips that preserved interrupted attempt only after revalidating
the successful current parent invocation and finish against the bound outcome.
Missing current finish or quota failure stops recovery without automatic
redispatch; the usual candidate freeze and independent CRO gates remain required.

The Harness never self-certifies requirement completion. Root must still inspect current verification evidence before declaring the task complete.

## Model routing and Astra consultation


New tasks default to Gemini 4 Argon High (`gemini-4-argon-high`) with native `--effort=high`; tasks created with the previous defaults `gemini-4-argon-medium` or `gemini-3.8-flash-high` keep their persisted model and can still resume, and `init --agy-model gemini-4-argon-medium` explicitly selects Argon Medium with native `--effort=medium`. `init --agy-model claude-sonnet-5-5-medium` explicitly selects Claude Sonnet 5.5 Medium with native `--effort=medium`; Gemini 4 Argon High, `gemini-3.8-flash-high` and legacy Sonnet High (`claude-sonnet-5-5-high`) use native `--effort=high`. These are the only supported model IDs. Reinitializing without `--agy-model` preserves the persisted selection; an explicit conflicting model fails without overwriting it. Every native Boost child uses `Model inherit` and `Workspace inherit`; do not override a child's model. A task with persisted Sonnet Medium or High keeps that selection. Only on confirmed provider **individual quota exhaustion** for selected Sonnet does the Harness switch that task to Gemini. Generic `RESOURCE_EXHAUSTED`, capacity or per-minute rate limits, global AI-credit balance errors, network/500 errors and timeouts do not authorize a model switch.

The Harness emits a flushed CLI stderr notice containing source and target models at the settled switch and stores `agy_model` and `agy_model_switch` (source, target, reason, conversation) in ordinary task configuration. **Task Orchestrator forwards that switch notice to the user immediately**, including when recovery is required; it does not wait for round completion. Explain that Gemini is selected for continuation if dispatch has paused. Read the task’s existing `task.json` for notice recovery after interruption. Subsequent resumes and repair rounds keep the selected model. Tasks predating model state adopt Gemini at their next authorized dispatch; an already persisted model remains selected. This does not create a task, conversation, workspace, candidate or review generation.

Automatic Sonnet-to-Gemini continuation runs only after the failed provider execution unit closes quiescently, the terminal stream binds the quota to the current conversation, every parent step and parent-owned background task is settled. It reuses that conversation and canonical workspace with a plain continuation prompt, retaining the original native Boost activation; it does not invoke `/boost` again while continuing that pipeline. A new repair round activates native Boost for its new work. Unknown or active parent tool/task state, failed parent invocation, malformed parent stream, cleanup signals or timeout cannot trigger automatic redispatch. When quota is confirmed but parent or local execution-unit settlement is unresolved, Gemini selection and notice are preserved and the Harness stops: Task Orchestrator must inspect the parent records and local process state before explicit resume. Child or descendant records never authorize or block this continuation. A parent finish attempt requires finish recovery rather than automatic reimplementation. A valid completed finish followed by quota is accepted once; Gemini applies only to the next necessary dispatch. Gemini exhaustion stops with no second fallback or retry loop.


Codex-side implementation and tests use the registered worker roles for fallback. Codex orchestrators, reviewers and finding arbiters use GPT-6.3 Astra at high reasoning within their registered ownership and write boundaries. Native Boost owns its provider-side development roles.

Root uses GPT-6 Sol at medium reasoning for ordinary work. The Task Orchestrator uses GPT-6.3 Astra at high reasoning for stage coordination. The watchdog is the deterministic Harness `watch` command and uses no model. Bounded, known mechanical investigation and repetitive execution may use GPT-6 Luna; this does not change the Agy provider or its internal roles.

Root or an incident-scoped Solver may consult the existing read-only GPT-6.2 Astra Strategic Advisor before or during investigation when a concrete decision must be right the first time, complex architecture or repository-wide analysis has high consequences, or a material failure has an unknown cause or recurs. Astra supplies advice only and never edits files or implements. Task Orchestrator retains in-scope issue decisions; Root retains scope, architecture, exceptions, final completion, and commit authority. Routine task starts and final acceptance do not by themselves require Astra consultation.

Codex takeover and same-condition recurrence under Codex require an Astra consultation request, unlike routine Agy task starts. Unavailable advice falls back to independent investigation; Astra never implements or acts as completion authority.
