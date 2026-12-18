---
name: claude-agy-teamwork
description: Run Agy teamwork with independent CRO review in one canonical workspace; when two consecutive confirmed repair rounds stagnate or ten Agy rounds remain unresolved, transfer execution to independent Claude workers and reviewers under Root and Task Orchestrator.
version: 5.5.0
---

# Claude Agy Teamwork

Use this skill when Agy should initially own implementation and its internal review while Claude preserves scope and independently reviews the frozen result. Confirmed repair stagnation or the ten-round limit ends the Agy execution flow and transfers responsibility to Claude orchestration in the same task.

## Roles

- **Native Agy Boost** owns provider-native multi-agent development: decomposition, managed agent selection, implementation, internal review, result collection and repair. Every fresh WORK or repair round, including a settled handoff, activates the real native `/boost` slash command at the CLI boundary with slash expansion enabled. The provider chooses its native roles (for example `DeepCoder`); the Harness does not recreate the obsolete mandatory custom Worker/Review Orchestrator hierarchy or demand an invented reviewer JSON PASS. Within the same WORK round, an unfinished native invocation continues with a plain prompt in its exact conversation, retaining original provider-attested activation and parent invocation evidence; it does not launch another `/boost`. A settled partial SUCCESS is never frozen. Native Agy manages its delegation, result collection and internal settlement. Delegation is optional. The Harness validates the parent invocation and its own local execution unit; it never reads child or descendant execution records. Native agents inherit the selected parent model and canonical workspace. Give agents the accepted requirements path (or complete Goal when no path is configured), task allowed paths and all repair cases. Missing access is an explicit blocker.
- **Claude Review Orchestrator (CRO)** independently inspects one frozen candidate without receiving Agy's work summary, tests, repair evidence, internal conclusion, or other claims. The Task Orchestrator sends the frozen candidate to the installed `claude-review-orchestrator` subagent (Claude Review Orchestrator, Opus at high effort) through the `Agent` tool for review. CRO reads the requirements, snapshot, tests, verifier semantics, evidence, and real artifacts itself; it may review alone or selectively call independent read-only leaf reviewers suited to the observed risk. CRO proposes findings but cannot admit them, authorize repair, or decide completion.
- **Task Orchestrator** fixes the accepted stage scope, owns the outer execution orchestration and the watchdog, sends each frozen candidate to independent CRO, and returns concise round outcomes to Root during Agy execution. After Claude takeover it dispatches independent Claude workers and reviewers, manages their repair cycles, and reports major progress every thirty minutes. Task Orchestrator decides retain, verified close, and duplicate merge within accepted scope; Root retains scope, architecture, final completion, and commit authority. Task Orchestrator remains active across Agy worker, CRO, Arbiter, and repair cycles until Root closeout or termination. Its watchdog is the deterministic, read-only Harness `watch` command run as a background shell command for each Agy provider wait, never an LLM subagent; the Task Orchestrator is woken by its completion and is not the Watchdog itself. It admits only concrete accepted-requirement failures, groups findings by cause with every reproduction case preserved, and records retain/close/duplicate-merge decisions. It escalates scope or architecture changes to Root. It never manages Agy's internal Workers or Reviewers, self-reviews, or implements.
- **Incident Solver** is one temporary, Root-delegated owner for a substantial escalated investigation or recovery. It investigates the causal issue end to end, coordinates read-only investigators and independent verifiers when useful, and returns a concise evidence-backed resolution or decision request. It cannot take Root's reserved decisions, override Task Orchestrator's in-scope issue decisions, implement, or change the Agy candidate outside the existing gates.
- **Finding Arbiter** provides an independent collaboration-level consultation when the Task Orchestrator requests one for scope conflict, dispute, or repeated review. Current checkpoint tasks use advisory arbitration when a concrete dispute warrants it. Unmigrated legacy tasks retain their generation-3+ execution-reference gate until explicit migration.
- **Root Orchestrator** is the user-facing Claude agent and the scope, progress, plan, and final synthesis authority. It owns scope, production reframe, destructive recovery, architecture and exception decisions, final completion, and commit. Root handles a simple reserved decision directly and delegates substantial escalated issue investigation to one incident-scoped Solver. It consumes compressed evidence and does not spend its primary context continuously polling routine process state. The Task Orchestrator owns in-scope issue retain, verified close, and duplicate merge decisions.
- **Harness** executes, freezes, hashes, persists, resumes, and binds these actions. It never invents missing reviewer or Agy judgments.

## Standard flow

```text
native Agy /boost -> provider-managed development, review and repair
  -> acknowledged finish and settled candidate submission
  -> candidate freeze and digest
  -> Task Orchestrator sends frozen candidate to independent Claude Review Orchestrator
  -> Task Orchestrator imports the digest-bound review bundle into the Harness
  -> Task Orchestrator classifies findings and routes only admitted repairs
  -> CLEAN, or Agy repair while the convergence and ten-round limits permit it
  -> on a reached limit: settled Agy shutdown -> Root advice/plan -> Claude workers and independent reviewers
  -> concise end-of-round summary to Root
```

There is no separate external provider review outside the Agy invocation. Native Boost's internal review remains advisory evidence about Agy's own work; the independent CRO review supplies the outer separation.

After advisory CRO findings, Task Orchestrator records the current in-scope issue decisions. Any-generation collaboration-level Arbiter consultation is advisory for scope conflict, dispute, or repeated finding. The legacy mandatory generation gate applies only before checkpoint migration.

`run` and `resume` stop at `FROZEN`; they never launch Claude. After the installed CRO returns its structured bundle, the Task Orchestrator imports it with `scripts/claude-agy-teamwork import-review --task-id TASK --review-file /absolute/review.json`. The bundle must bind the exact frozen `candidate_digest`; schema or digest mismatch is rejected, successful import persists it immutably and advances to `REVIEWED`, and an execution status of `UNAVAILABLE` remains an evidence gap rather than being rewritten as candidate failure.

Round completion requires the independent CRO review to be completed and no admitted/open blockers. A CRO `FINDINGS` result may conclude `CLEAN` only when every finding has an evidence-backed `REJECT`, `DOWNGRADE`, `OUT_OF_SCOPE`, `DUPLICATE`, or `RESOLVED` decision; an admitted finding remains an open blocker. Fresh passing current checks and an independent full accepted-requirements review are also mandatory for `CLEAN`. This permits Task-Orchestrator-recorded non-admission of evidence-backed findings without requiring a same-candidate repair and re-review; every changed candidate still requires a fresh independent CRO review.

A Root-visible round completion report is emitted only after the entire logical cycle settles: Agy -> FROZEN -> independent CRO -> operational finding classification -> any needed Arbiter decision and repair routing/repair closure, including a fresh independent CRO review if repair changed the candidate. FROZEN alone is not round completion, and CRO completion with an unresolved finding disposition is not round completion. Immediate mid-cycle Root escalation is limited to a concrete problem or Root-owned judgment; after Root resolves and hands back the matter, the Task Orchestrator continues the same cycle.

## Repair convergence and Claude takeover

Task Orchestrator judges each completed repair round as `NET_PROGRESS`, `STAGNATION`, `REGRESSION`, or `UNKNOWN` from independent CRO observations. CRO or its independent execution leaf runs the same reproduction cases and relevant new regression cases. Task Orchestrator directly inspects those results, setups/inputs, expected behavior, closure criteria, runtime conditions, current check relevance and independent CRO confirmation before deciding whether the comparison is meaningful. Reuse existing review, check and cause-group artifacts; do not add a progress ledger. Agy's report, number of fixes/findings, changed IDs, wording, or code volume cannot establish progress. Missing or noncomparable execution evidence requires `UNKNOWN`, never an inferred improvement or stagnation.

Judge the net accepted-requirement outcome by severity, breadth and frequency of impact, contribution to the core goal, and resolution of the causal problem. Closing a minor issue while worsening a major one may be `REGRESSION`; fewer findings alone is not `NET_PROGRESS`. New evidence demands beyond accepted closure criteria must be classified against scope first. A critical regression involving data loss, security or a core contract cannot be offset by other improvements: use `REGRESSION`, immediately escalate to Root before any decision that could produce CLEAN, and admit the concrete blocking finding through the existing decision/cause workflow so `CLEAN` remains blocked. Critical regression alone does not trigger automatic Claude takeover. No new clearance state or command is introduced. Report noncritical regression separately and reconsider the causal approach.

Initial implementation establishes the baseline and does not consume the stagnant-repair streak. Each confirmed `STAGNATION` repair increments the streak once. `NET_PROGRESS` resets it; `UNKNOWN` and `REGRESSION` preserve it. Two consecutive confirmed stagnant repair rounds trigger sticky Claude transfer; preserved UNKNOWN/regression rounds do not manufacture stagnation or reset prior confirmed stagnation. This replaces the former per-condition extra-repair rule: recurring failure alone may coexist with genuine net progress.

Count one Agy implementation or repair followed by completed CRO review as one Agy round, including initial implementation. Internal Agy worker/reviewer loops and interrupted provider retries are not additional completed outer rounds. Permit at most ten Agy rounds. At unresolved round ten, transfer before an eleventh Agy round; a clean round ten completes normally. The stagnation limit takes priority when reached earlier. Unavailable CRO or provider error is neither a successful review nor a fabricated failure.

Task Orchestrator records its semantic judgment and fresh failed-condition associations using current task state and round/revision/candidate binding. The judgment cites existing before/after CRO, direct-reproduction or current-check references and exact candidate bindings. The Harness validates those citations against the owned bound review/check artifacts, rejects an unavailable comparison unless UNKNOWN (a newly observed critical regression still escalates immediately), rejects changed same-basis reclassification, and applies the streak policy; it does not establish semantic truth from caller JSON. Transfer requires no additional user approval, preserves original requirements, partial work, all open cases and closure criteria, and waits for actual local Agy execution-unit and canonical-workspace process quiescence. Ambiguous live state blocks Claude writes and is reported to Root. Transfer is sticky: Agy dispatch/repair stops, and no Agy Watchdog continues into Claude work.

The user-facing Claude remains Root Orchestrator. Existing Task Orchestrator stays under Root, dispatches independent Claude implementation workers and distinct non-implementing reviewers, and manages execution and repair. Root owns progress, plans, approach changes, scope/architecture/exception decisions, final completion and commit; neither Root nor Task Orchestrator implements or self-reviews. Use the accepted requirements and existing canonical workspace/checkpoint, inspect preserved partial work, and keep the current-check and independent full-requirements-review gates. Ending this skill's Agy flow does not waive the completion criteria or manufacture completion. After sticky transfer, the Agy engine cannot dispatch or freeze the Claude candidate. Execute accepted checks and independent full-requirements review through Claude orchestration outside that terminated flow; do not use Agy audit/finalize to certify Claude completion. See [current checkpoint operations](references/latest-checkpoint.md) for `record-loop` and `handoff-claude` bindings.

At transfer and when the same condition recurs under Claude, Root requests read-only Astra Strategic Advisor advice and synthesizes the next plan. If Astra is unavailable on both Fable and the Opus 5.5 fallback, state that fact and delegate independent investigation/review rather than waiting indefinitely. Claude has no inherited ten-round cap: Root changes the approach based on fresh causal evidence or stops and reports causes, attempts and alternatives when no in-scope solution remains. A repeated identical edit is not a new causal approach.

## Task Orchestrator watchdog and Root delegation

- The Task Orchestrator owns the watchdog. The watchdog is the deterministic, read-only Harness command `scripts/claude-agy-teamwork watch --task-id TASK` (`provider_watch.py`), not an LLM subagent. For each Agy provider round the Task Orchestrator starts `run`, `resume`, or `repair` as a background shell command and, with it, exactly one background `watch`, then ends its turn; the watch's completion notification wakes it. It never waits on a background subagent: a runtime ends an orchestrator that waits on one long before an Agy round completes, which left a subagent watchdog with no live owner. The watch reports only to the Task Orchestrator through that notification.
- A watch is started only while `scripts/claude-agy-teamwork run`, `resume`, or `repair` actually executes an Agy provider; it is not started for normal collaboration workers, CRO, Arbiter, context-sync, or idle phases. It waits up to `--start-grace-seconds` (default 120) for the provider attempt to appear and otherwise exits `IDLE`. The Task Orchestrator stays alive to receive those direct completion events until Root closeout. It remains active across Agy worker, CRO, Arbiter, and repair cycles until Root closeout or termination.
- The watch observes round phase, revision and `active_operation`, the latest attempt's execution-unit registry, its outcome (`finish_observation`, settlement), whether its recorded owned processes are still live, and only the tail of the persisted stream. It checks at intervals no longer than 60 seconds (`--interval-seconds`, default 15). Unchanged healthy liveness is silent, and stream growth alone is liveness, not progress. It exits with exactly one JSON event on PASS/finish, every phase transition, parser error, or abnormal exit/state-process mismatch: `FINISH_OBSERVED`, `TRANSITION` (phase, revision, `active_operation`, registry closure, abandonment or settlement change), `STREAM_PARSE_ERROR`, or `PROVIDER_DEAD` (an ACTIVE unit whose recorded processes are absent on two consecutive observations, meaning the harness parent died). An unobservable process is never reported dead. The Task Orchestrator then decides: it relaunches `watch` while the provider round continues; on `PROVIDER_DEAD` the next `run`/`resume`/`repair` dispatch reconciles the dead attempt automatically (or Root/TO runs `reconcile-dead-provider`).
- During one continuous no-progress episode, the watchdog emits one no-progress notification only at ten minutes per continuous episode (`NO_PROGRESS`, `--no-progress-seconds 600`); the Task Orchestrator then relaunches it with `--no-progress-reported`, so further unchanged no-progress time stays silent until such progress occurs, and only material lifecycle progress resets that episode: a phase transition, `active_operation` change, acknowledged PASS/finish, or terminal state that advances the current invocation.
- When a finish is rejected, the Task Orchestrator inspects the actual Harness parser error and current parent stream or bound original parent transcript. It reads the stream with tail/grep for the last finish and ACK records and never reads the whole stream file. It checks the parent's current finish/ACK, parent-owned background tasks, invocation binding and local process quiescence. The Watchdog and Harness never open child or descendant transcripts, require their ACK/idle/lifecycle records, or interpret their internal reviewer verdicts. Missing, malformed or unfinished child records cannot block submission or recovery. A provider `killed` marker before acknowledged finish is an interruption; the same marker after acknowledged finish is normal post-completion cleanup.
- The watch reports only those observations and their ordering to the Task Orchestrator. It must not bypass a gate, resume work, or mutate Harness state based on this classification.
- The Task Orchestrator also reports Agy context pressure when the provider exposes structured current-context token use and context-limit values: both values, the resulting ratio, and whether the current context has reached 100% of its limit. Per-call output token usage is not current-context use. If those fields are unavailable, it reports usage as unknown; history bytes and checkpoint truncation are diagnostic signals, not token counts. A repeated 500 or checkpoint truncation is reported as a handoff recommendation for Task Orchestrator judgment, never as authority to interrupt an active invocation or create a session.
- Before a next WORK invocation at a settled repair boundary, the Task Orchestrator uses a reported current-context ratio of at least 100% to choose `--new-conversation`. When usage is unknown, it decides from explicit truncation or repeated backend failure and reports the uncertainty; it does not infer a token threshold from log bytes. A recommendation during an active or ambiguous invocation waits for a confirmed boundary.
- The watch reports the boundary on Agy finish→FROZEN or an Agy terminal state and the Task Orchestrator does not relaunch it, so watching immediately terminates at Agy `FROZEN` or terminal state. It must not remain live during CRO review, arbitration, or repair-idle phases. The watchdog never resumes work. It reports repeated failure, stale finish, digest drift, ambiguous orphan registries, reframe needs, or any continuation decision to the Task Orchestrator for filtered Root escalation when required. CRO completion or failure reports directly to the Task Orchestrator.
- The watchdog cannot edit candidate code, judge or admit findings, treat old structured output as a current finish, create a workspace or conversation, rewrite a frozen candidate, retry ambiguous state, or change verifier/state files to hide failure.
- The Task Orchestrator filters watch events and must not forward recurring heartbeat or periodic liveness to Root. Root waits event-first for up to thirty minutes on background-task completion notifications and `SendMessage` reports, and the Task Orchestrator does not wake Root with periodic watchdog liveness. During Agy execution Root receives only an actual issue or judgment need, a Root-requiring phase transition, or a concise end-of-round summary. After Claude takeover Task Orchestrator also reports major progress every thirty minutes: resolved and unresolved issues, actual verification results and next plan. These reports are substantive task status, never process liveness. Completion, a Root-owned issue or a decision request is reported immediately without waiting for the thirty-minute boundary. No persistent automation service is added; a periodic check (Root reports hourly on work over an hour, `docs/rules/reporting.md` ROOT-18R; Task Orchestrator at most every thirty minutes) is allowed only with its stop rule: pause while waiting on the user or a limit, stay silent when nothing changed, and delete it at closeout. A Task Orchestrator message or user input wakes Root immediately; otherwise Root performs one status check at the boundary rather than polling frequently.
- Task Orchestrator resolves routine issues within its delegated scope, including bounded retries, direct status checks, and ordinary operational recovery. It escalates only a Root-reserved decision or an issue needing substantial investigation or recovery across its boundary. An escalation packet states the observed failure and sequence, task identity, round and phase, current `active_operation` or operation identity, actions already tried, affected invariant, and the exact decision or help needed. Include the candidate digest when frozen; explicitly report it as unavailable during `PRODUCING`. It does not turn a routine watchdog observation into a Root interruption.
- Root handles a simple reserved decision directly. For substantial escalated work, Root appoints one incident-scoped Solver with the packet, permitted actions, and stop conditions; Root remains responsible for synthesis and durable decisions. The Solver investigates and verifies the issue, may coordinate bounded workers or independent verifiers, and returns observed cause, actions and results, residual risk, and any Root decision required. Root hands the resulting decision or authorized action to the Task Orchestrator; the Task Orchestrator continues the same cycle. Before acting on a returned solution, revalidate task identity, round, phase, and active operation or operation identity during `PRODUCING`, or the candidate digest when frozen; if state changed, reassess the action instead of applying stale advice.
- The Solver cannot decide issue admission or closure, widen scope, decide architecture or destructive recovery, or declare completion. It must not mutate the Agy canonical workspace or frozen candidate, switch the active Agy conversation, bypass Harness/Agy/CRO gates, or use a separate repair path. Before transfer the Task Orchestrator routes in-scope admitted repair through the existing Agy flow only while the convergence and ten-round limits permit it; after transfer it dispatches Claude workers and independent reviewers. Scope or exception decisions return to Root.
- Delegate live smoke, direct execution, and context-heavy read-only investigation to a context-appropriate subagent. Use Sonnet for bounded, known mechanical investigation and repetitive execution; use Opus for Claude-side implementation and tests, and Opus at high effort for reviewers. The worker returns only the exact command, observed result, and limitations. Task Orchestrator owns in-scope issue decisions; Root owns reserved decisions and final synthesis.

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

Read `references/flutter-sdk.md` before a task that needs a Flutter or Dart build, `--flutter-sdk`, or a Flutter pub cache.

### Workspace, finish and repair rules (every task)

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

Prevent host warnings instead of resolving them mid-round. Freeze requirements, spec and GOAL before `init`. During `PRODUCING`, do not edit host-scope files: queue the change, or record a `reframe` on an idle round (`references/root-production-admin.md`). Do not override `--agy-timeout-seconds` below its default: a deadline kill combined with a host change during the round is a dead end with no resume path. Preserve User Intent objectives, strict targets, non-goals and exceptions; newly supplied task sources need a fresh independent full-source review before acceptance. A collection error never proves completion.

Read `references/finish-internals.md` before `init` with companion documents, before `refresh-task-sources`, `resolve-safety-warning` or `withdraw-finish`, when a host or snapshot warning appears, and when a finish, its evidence, completion registration or output collection is disputed or fails.

## Finalize-only recovery

Read `references/recovery.md` before any finalize-only recovery or other Task Orchestrator recovery command.

## Canonical state

Each round contains:

```text
round-N/
├─ round-state.json
├─ production-reframe.json (optional, PRODUCING only)
├─ claude-review.json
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

Read `references/root-production-admin.md` before a Root idle production handoff, a Root production reframe, or reconciling a dead harness parent or abandoning an interrupted provider with `abandon-provider` (the harness reconciles at dispatch; a dead continuation is never retried automatically and goes to the Task Orchestrator for Claude fallback).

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
confirmation for **every** case. Claude PASS does not close an existing blocker.
`CLEAN` also requires independent review of the **full accepted requirements**, even
with zero open issues. `CLEAN` means ready for Root's final completion decision;
it never grants commit authority. Failed/unknown checks cannot close issues.

Native Boost agents receive compact open cause groups and cases,
the current workspace, and accepted requirements. Use `review-context` for the
independent CRO: it contains the frozen candidate, requirements, open cases and
outer current checks, excluding Agy summaries, internal verdicts and repair claims.
Checks run in a disposable copy. Check stdout/stderr appear in the packet as bounded tail excerpts (full output via `evidence_path` / `check-detail`). Regenerated reports and check stdout are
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

Read `references/recovery.md` (operational recovery section) before running any recover-* command or a root-recovery exception.

## Optional named local PostgreSQL capability

Read `references/local-postgres.md` before a task that needs `--local-db` or `--local-db-write` (read-only by default; write only at the first opt-in).

## Safety retained

- Project tracked and non-ignored untracked files within declared scopes. Also project the configured `--requirements-path` and selected optional/explicit companion sources, even when Git ignores them; do not copy other ignored siblings or directories. Initializing retries recover that missing source before publishing READY, and the source remains candidate-bound. The explicitly configured requirements source must remain a plain in-workspace file with plain directory ancestors.
- Never publish out-of-scope entries: publication, canonical-workspace candidate identity and isolated check copies exclude them (special entries still fail). Builds and tests legitimately leave generated entries such as caches, so out-of-scope live entries never block WORK dispatch, recovery, abandonment, handoff, reframe, prepare-repair, audit, reopen or safety decisions; each records them as a task diagnostic. Task Orchestrator decides whether to relocate confirmed generated artifacts through `recover-generated` after process quiescence or leave them excluded.
- Permit workspace and snapshot symlink entries, including directory and dangling links. Preserve link text when projecting and copying; bind that text in candidate identity without traversing or sealing referents. Seal the containing directories so links cannot be replaced. Reject special entries. Canonical roots and harness-owned state/evidence retain their distinct substitution protections.
- Never include `.claude-agy-teamwork` execution residue in candidate identity.
- Run Agy in the task's persistent canonical workspace and require its owned process unit to become quiescent before snapshotting.
- Bind Git discovery to private task metadata whose work tree is the canonical workspace; never allow ancestor host-repository discovery.
- Preserve host source changes as warnings and wait for Task Orchestrator judgment before new submission or review; never automatically roll back user changes.
- Redact persisted provider output.
- Persist the Agy conversation ID in round and task state as soon as its `init` event is observed, before terminal output, so interrupted `PRODUCING` resumes the established conversation and exact canonical workspace.
- Copy to a temporary snapshot and observe source-before/source-after/copied/current digests and read-only protection. Mismatch or sealing/read-only failure warns and waits for TO; selected path/digest and fresh CRO binding remain required.
- Task Orchestrator invokes CRO read-only against the frozen candidate through collaboration, then imports its digest-bound bundle; delegate any needed writable or live execution to a separate bounded worker outside the candidate.
- The Agy provider hard limit (`--agy-timeout-seconds`, also passed as `--print-timeout`) defaults to 14460 seconds: four hours plus a 60-second margin. The Claude timeout stays 1800 seconds.
- A provider timeout is an unknown operation outcome; resume from durable state instead of silently redispatching completed work.
- Existing `claude-agy-task-v1` tasks fail closed and require explicit recovery or migration; the Harness never guesses their old per-round workspace.

## Post-completion audit and admission lifecycle

The harness alone runs and records the post-completion audit; callers never inject it, a binding mismatch fails it, and only audit findings reopen a task. Read `references/post-completion-audit.md` for the bindings and the admission lifecycle.

## Commands

New tasks may explicitly select `--candidate-identity-algorithm claude-agy-candidate-v2-pyc`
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
scripts/claude-agy-teamwork preflight
scripts/claude-agy-teamwork init --task-id TASK --goal "..." --scope src,tests,requirements \
  --requirements-path requirements/REQUIREMENT_ID/requirements.md \
  --external-read-only-dir /absolute/existing/data
scripts/claude-agy-teamwork run --task-id TASK
scripts/claude-agy-teamwork status --task-id TASK
scripts/claude-agy-teamwork migrate-checkpoint --task-id TASK --expected-round N --expected-revision REV --live-workspace-digest SHA256
scripts/claude-agy-teamwork check --task-id TASK --argv-json '["python3","-m","pytest","-q"]' --case-id CASE
scripts/claude-agy-teamwork abandon-check --task-id TASK --expected-round N --expected-revision REV --expected-attempt ATTEMPT --expected-candidate-digest SHA256
scripts/claude-agy-teamwork reconcile-dead-provider --task-id TASK
scripts/claude-agy-teamwork review-context --task-id TASK
scripts/claude-agy-teamwork resume --task-id TASK
scripts/claude-agy-teamwork prepare-repair --task-id TASK --predecessor-digest SHA256
scripts/claude-agy-teamwork reframe --task-id TASK --reframe-file /absolute/path/reframe.json
scripts/claude-agy-teamwork import-review --task-id TASK --review-file /absolute/path/review.json
scripts/claude-agy-teamwork decide --task-id TASK --decision-file /absolute/path/decision.json
scripts/claude-agy-teamwork audit --task-id TASK
scripts/claude-agy-teamwork reopen --task-id TASK --decision-file /absolute/path/decision.json
scripts/claude-agy-teamwork repair --task-id TASK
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


Opus implementation workers own Claude-side implementation and tests for this Harness. Astra (`astra-strategic-advisor`, Fable at high effort, Opus 5.5 fallback) is read-only advisory, design, and review only; never assign Astra direct implementation or file edits. Native Boost owns its provider-side development roles.

Root and Task Orchestrator use Opus at medium effort for ordinary work and outer coordination. CRO and its leaf reviewers, the Finding Arbiter, and the post-completion audit (`claude -p --model opus --effort high`, read-only) use Opus at high effort. Those two `claude -p` runs load no user/project settings (`--setting-sources ""`, so no inherited allow-list), deny `Edit`/`Write`/`NotebookEdit`, and run Bash only inside an OS sandbox that denies writes to the candidate and all network access; without an available sandbox, Bash falls back to a permission prompt that `--permission-mode dontAsk` denies. The watchdog is the deterministic Harness `watch` command and uses no model. Bounded, known mechanical investigation and repetitive execution may use Sonnet; this does not change the Agy provider or its internal roles.

Root or an incident-scoped Solver may consult the existing read-only Astra Strategic Advisor (Fable at high effort; Opus 5.5 fallback via the `Agent` tool's `model: "opus"` override when Fable is unavailable or over quota) before or during investigation when a concrete decision must be right the first time, complex architecture or repository-wide analysis has high consequences, or a material failure has an unknown cause or recurs. Astra supplies advice only and never edits files or implements. Task Orchestrator retains in-scope issue decisions; Root retains scope, architecture, exceptions, final completion, and commit authority. Routine task starts and final acceptance do not by themselves require Astra consultation.

Claude takeover and same-condition recurrence under Claude require an Astra consultation request, unlike routine Agy task starts. Advice unavailable on both Fable and the Opus 5.5 fallback falls back to independent investigation; Astra never implements or acts as completion authority.
