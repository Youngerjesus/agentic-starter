---
name: performance-engineering
description: Optimize a measured software performance problem with persistent Root orchestration, isolated experiments, blind challenges and independently verified stopping while preserving accepted behavior and constraints.
---

# Performance Engineering

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. The owner of each stage starts one companion alongside the existing work. Use `search-hypotheses` on initial evidence, `challenge-<cycle>` on each eligible blind challenge, and `candidate-verification` on final verification (add a candidate revision suffix if reopened). Share only the evidence allowed for that stage. On the delegated path, the controller launches and collects agy from the Search Root's dispatch packet along with the native agents, then returns result paths to the same Search Root. On a local/simple path Root owns dispatch. Preserve the native verifier, stopping rules, and budget.

## Routing and contract

Use for sustained optimization, performance plateaus, or deciding whether further
optimization is worthwhile. `benchmark` owns web measurement/reporting;
`performance-reviewer` owns concrete diff regression review. Reuse their evidence
when relevant; neither replaces this skill's search and independent stopping review.
This skill does not authorize mutations: investigation is read-only until the user
approves implementation. Preserve the accepted task and any User Intent first.

Keep a concise working contract: real objective; hard outcome targets; invariants;
constraints; representative workload/environment; context and prior evidence;
search space; intermediate objectives; available time/compute/cost budget; and
human-reserved decisions. Intermediate objectives guide experiments and never
replace the actual objective. Do not invent universal performance thresholds.

Acceptance asks whether the approved outcome and hard gates hold. Feasibility asks
whether that outcome appears attainable under current constraints, with uncertainty.
Sufficiency asks whether the observed result serves the actual goal. Stopping asks
whether another experiment has enough expected value for its cost and risk. Keep
these four judgments separate; target achievement or budget exhaustion alone
neither proves goal sufficiency nor authorizes accepted completion.

## Root ownership and execution

The user-facing primary agent is **User Root/Meta**. Every ordinary explicit
invocation delegates performance search to a separate persistent **Performance
Search Root** (`performance-root`, gpt-6.3-astra high), even when User Root itself
uses high effort. Keep these actors separate; User Root's model choice is unchanged.

User Root owns human dialogue, accepted objectives/invariants/scope/budget, progress
and system-direction communication, human-reserved escalation, task goal
registration and final acceptance/completion/commit/main integration. Do not
duplicate an existing active goal. User Root directly reads Search Root's returned
original reports. Search Root owns delegated search direction/coverage/map,
hypotheses, branch assignments/bases/owners, joins, integration/selection/revert and
independent search reviews. It returns an evidence-based search-stop/reopen
recommendation; it cannot waive the contract, enlarge scope/budget, claim overall
task acceptance or commit/merge independently. Below, **Root** means Performance
Search Root unless User Root is named explicitly. Search Root coordinates
read-only; medium Optimizer leaves mutate their isolated owned worktrees. Authorized
integration/source operations are performed by a controller or assigned Optimizer
under Search Root's search decisions, within User Root's contract.

Default lifecycle: **Search Root assigns work -> its model invocation ends ->
controller waits for events -> result arrival re-invokes the same Search Root**.
Root dispatches the
current independent work, records pending owners/bases and return report paths,
and ends that invocation with a nonfinal dispatch status. The controller waits
outside the Root model for results, failures or user steering, then resumes the
same actual Root context with accessible original result paths. Root joins results
before dependent integration/selection and issues the next assignment or decision.
The controller transports and waits; it does not select hypotheses, patches or
stopping outcomes. User Root stays available for human dialogue and receives
path-based search/result/escalation reports. Search Root must not consume tokens
in a live waiting/polling loop.

Use actual runtime support: collaboration runtimes with idle-agent follow-up can
wait in the controller and trigger the same Root agent on an event; persistent
CLI/process runtimes can end an invocation and resume its actual session. Confirm
which mechanism is available before dispatch. Do not assume that returning an
action, calling a wait tool inside Root or mentioning persistence implements this
boundary. If runtime cannot end/resume the same Root with external event waiting,
disclose the execution gap; do not claim the default lifecycle was exercised or
silently substitute a polling Root. Workers do not inherit orchestration authority.

Choose parallelism from independent useful hypotheses and expected benefit versus
coordination/compute cost, not a fixed width. Give each mutating Optimizer an
isolated Git worktree and narrow ownership. Workers may explore in parallel, but
serialize shared-resource benchmarks when contention invalidates comparison.
Sequential work remains valid when parallelism adds little value. Root plans and
assigns integration experiments; workers must not merge or edit each other's trees.

Registered roles: `performance-root` (gpt-6.3-astra high, read-only coordinating
non-leaf), `performance-optimizer` (gpt-6.2-sol medium),
`performance-challenger`, `performance-verifier`, `performance-arbiter`, and
`performance-reviewer` (gpt-6.3-astra high, independent read-only leaves). Reviewers never patch source,
spawn agents, accept scope changes or declare completion. They may write only
their designated local report when permitted by the runtime; with a registered
read-only sandbox, Root/runtime captures the response to that file instead.
Never bypass sandbox restrictions to persist a report. Keep reviewers independent
of Optimizers and keep separate final evaluation independent of the search.

New registrations become usable in a **fresh Codex process/session** launched from
this repository; files created during an existing session do not hot-load roles.
Use `agent_type` only when that role appears in the current role list. If unavailable,
transparently report the fallback: use a generic collaboration agent with the exact
`developer_instructions` read from the corresponding TOML, explicit model/effort
settings above, and a fresh context (`fork_turns="none"`). A generic fallback does
not gain a sandbox from a prompt: require read-only conduct for reviewers, isolate
its target, and do not claim sandbox enforcement. If this boundary cannot be
maintained, use a fresh process loading the read-only role or report the
execution/review gap. Search Root fallback must explicitly use
gpt-6.3-astra high, preserve non-leaf dispatch authority and the same-context
end/wait/resume lifecycle; never downgrade it to a medium Optimizer. Root/runtime
captures coordinating reports when Root's read-only sandbox prevents file writes.

Handoffs follow ROOT-02A (`docs/rules/delegation.md`);
never paste raw vectors, reports, summaries or huge file listings into agent messages. Return report
paths and short status. Use fresh contexts to avoid unnecessary inherited history.
For blind review, physically supplied inputs exclude Root/Optimizer conclusions,
proposals and interpreted maps until independent hypotheses are recorded. If raw
inputs or a report path are inaccessible, report the gap rather than reconstructing
contents or claiming review. Persist the blind report before comparison; resume
that same actual Challenger context for the comparison phase.

## Data operating model

Read in four layers: search map for current direction/decisions/remaining hypotheses;
needed experiment results for definitions/comparisons; large raw data through tool
calculation and necessary slices; separately preserved historical/rejected experiments
when revisiting the related hypothesis. Do not load all raw files or entire history
into model context. Blind Challenger access starts with raw-query entry points and
factual tool-derived baseline/current comparisons, excluding interpreted search maps
and Root conclusions; originals remain accessible for independent recomputation and
scope-relevant adversarial inspection.

Use bounded queries and streaming/chunked/out-of-core calculation as appropriate for
large logs/traces/arrays. Report source paths, units, denominators, repetitions, query
scope and missing/failed observations. Keep factual calculations separate from Root
interpretations. Ordinary experiment reports/search-map links and raw references
suffice; no universal manifest/catalog/ledger or storage framework is needed.
Include expected data generation/storage and query/CPU/IO cost in the budget. Keep
originals and negative history outside hot context; optional lossless compression or
archive organization may help. Volume control never authorizes silent deletion,
truncation, sampling away accepted evidence, omission of inconvenient runs, weakened
gates or remeasurement until pass. If storage/observation cannot fit the budget,
stop/report the gap or route concrete collection/retention tradeoffs through User
Root for authorization. Do not add profiling or retention infrastructure by default.

## Workflow

1. **Establish evidence.** Execute representative baseline workloads with repeated
   measurements, reporting variation, environment, warm/cold state and measurement
   overhead. Keep correctness and data integrity checks separate from speed. Profile
   the measured path and connect costs to system behavior before choosing changes.
   For memory goals, distinguish whole-process RSS from allocation attribution;
   choose suitable tools and compare initialization/zero-event, checkpoint/output/
   history coverage, cardinality and sharing patterns where relevant. Explain
   excluded observations. Allocation reduction alone does not prove RSS improvement.
   If observations are unavailable, state the gap; do not manufacture bottlenecks.
2. **Map and report direction.** Root and workers retain meaningful branches and
   experiments under local, Git-untracked `.performance/<task-name>/`, using
   [the optional template](templates/search-map.md). Never force-add this directory.
   Record branch ownership/base; definitions and deltas against both original and
   immediate parent when comparable; variation; kept/reverted/failed choices;
   meaningful unexplored regions; stopping attempts/completed cycles and prior
   dispositions; Root decisions; known costs and missing fields. Preserve rejected/history reports separately
   outside hot context and retrieve them when their hypothesis is revisited. Workers update
   only assigned reports; Root consolidates the shared map. It is a search aid,
   not acceptance authority or a provenance ledger. Before experiments and at
   material direction changes, report original direction evidence to User Root,
   which tells the human the bottleneck model, intended intervention, intermediate
   objective, expected effect, uncertainty and tradeoffs.
3. **Experiment causally.** Root assigns a grounded hypothesis and discriminating
   experiment. The Optimizer predicts an observable effect, changes one meaningful
   mechanism within authorization, and measures under comparable conditions.
   Root joins results, selects/integrates or reverts, preserving negative evidence.
   Consider interactions, shifted bottlenecks and representative workloads rather
   than chasing the easiest score. Revise feasibility with uncertainty, keeping
   hard gates fixed. Near-boundary variability requires disclosure, never rounding
   a failure into a pass or rerunning until a favorable result appears. A plausible
   next fix is unproved; exploratory evidence cannot establish workflow superiority.
4. **Challenge each plateau/stop proposal blind first.** Root starts a fresh
   Challenger with `fork_turns="none"`, accepted contract, raw current source/data,
   baseline/current measurements and profiles only. Withhold Root/Optimizer
   conclusions, proposal and annotated map. After its independent hypotheses
   report, give the Root proposal/map paths to the same actual Challenger context
   for comparison, including overlooked regions, negatives and shifted bottlenecks.
   Contaminated, inaccessible or interrupted review is nonfinal; retain costs and
   arrange a valid review without claiming blind independence.
5. **Count and arbitrate.** A proposal includes result/target status, residual
   bottlenecks, negatives, unexplored regions, uncertainty, remaining budget and
   expected value of further work. Challenger continuation must name a concrete
   hypothesis grounded in source/measurements/profiles, expected benefit,
   verification cost and risk. Generic demands for more work cannot veto stopping.
   Normal supported stopping requires **at least three completed valid cycles**.
   A cycle is a Root plateau/stop proposal followed by valid blind and same-context
   comparison review, plus independent Arbiter review before the decision on the
   third and every later cycle. Root then decides continuation or a provisional
   search-stop recommendation, subject to the fresh Verifier below.
   Supply Arbiter both sides' original reports, raw evidence, prior dispositions,
   remaining budget, expected value and unexplored regions. An invalid/interrupted
   attempt counts costs, not a completed cycle; failed Arbiter leaves that ordinal
   unresolved. Persist attempts separately from completed cycles. Branch changes,
   reviewer replacement and reopening never reset the task count. An earlier
   material dispute may also use Arbiter. Review recommendations do not replace
   Root's search decision or User Root's final task acceptance. Never overrun a
   user cap to obtain three cycles: exhausted budget
   permits honest termination without accepted completion or supported-stop proof.
6. **Verify supported stopping independently.** Before a final supported search-stop
   recommendation, obtain a
   fresh independent Verifier review of the current candidate, raw results,
   approved goals, search map and review dispositions, even when targets are met.
   Check goal sufficiency, Goodhart risks, correctness/integrity, regressions and
   meaningful unexplored regions through direct authorized observation where
   available. Cross-check outcomes top-down from the goal and bottom-up from work/
   results. Unexecuted observations remain gaps. Substantive FAIL reopens
   Root-owned work: investigate, assign a bounded experiment/fix and obtain fresh
   review of the changed candidate. Do not resample identical substantively rejected
   source with stochastic review retries to obtain PASS. Environment/transport
   interruptions remain nonfinal and may be retried with their costs disclosed.
7. **Conclude honestly.** Distinguish accepted completion, supported plateau under
   current constraints, budget termination with unmet goals, and evidence gaps.
   A plateau is never a universal impossibility claim. Preserve fixed hard gates:
   for example, observed RSS ratio 1.251004 fails an accepted maximum of 1.25;
   noise, rounding or a plausible next fix cannot waive that gate. This example is
   not a universal RSS threshold or evidence that memory is solved. The high-Root
   configuration is the user-selected variant; historical medium-Root H1 evidence
   does not prove its performance or workflow superiority. Present
   outcomes, validity limits, residual risks, useful unexplored alternatives,
   independent dispositions and Root's search recommendation. User Root separately
   decides task acceptance/completion and termination from those originals.

## Budget and human decisions

Root counts all actual optimizer, reviewer, consultation, failed/interrupted,
preparation and coordination work against the agreed budget. Report known tokens,
costs and timing with units/definitions; distinguish cumulative resumed-thread
usage from per-invocation totals and wall sum, occupied time, elapsed time and
resource/lock waiting when observed. Missing fields remain unavailable; do not
invent values or universal caps. Optional gpt-6.2-astra strategic consultation is
allowed when its expected value justifies cost, with independent acceptance intact.
Human-reserved scope, invariant, architecture, cost or product tradeoffs require
concrete options with measured benefit, cost, risk and effect on the original goal.
Route reserved decisions through User Root; do not implement them before human
acceptance. Search Root must not register duplicate goals, commit or merge.

## Output and verification

Deliver a concise system direction report, current measurements with variation,
correctness/goal/regression review, search-map location, residual/unexplored regions,
known costs/gaps, Search Root's recommendation and User Root's separate acceptance
and termination decisions. Verify wiring with `python3 .codex/skills/performance-engineering/tests/test_role_wiring.py`.
Role/skill semantic behavior requires independent direct inspection and actual
behavioral evaluation; structural tests do not establish that behavior. Run the
repository's applicable checks when changing this package. Small instruction-level
planning/stopping probes are weaker than a fresh end-to-end performance run;
report that boundary and any unavailable provider evidence honestly.

## Anti-Patterns

- Calling a noisy speedup, proxy score, skipped work or weakened invariant success.
- Disclosing Root conclusions during blind review or replacing its context for comparison.
- Letting Optimizers own orchestration, patching reviewers or hiding branch ownership.
- Treating target achievement, exhausted budget or fewer than three cycles as supported stop.
- Unlimited challenge loops, generic continuation or bypassing third/later-cycle arbitration.
- Repeated identical-source review after substantive FAIL instead of Root-owned reopening.
- Contending benchmarks, hidden costs, hardcoded workloads or universal example limits.
- Copying experiment-specific runtime machinery or inventing ledgers in this reusable skill.
