---
name: performance-engineering
description: Optimize a measured software performance problem with a difficulty-tiered team (simple - optimizer plus independent verifier; hard - Root, optimizers, blind challenger, arbiter and verifier), while preserving accepted behavior and constraints.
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

Keep four judgments separate: acceptance (do the approved outcome and hard gates
hold), feasibility (does the outcome look attainable, with uncertainty), sufficiency
(does the result serve the actual goal), and stopping (does another experiment have
enough expected value for its cost and risk). Target achievement or budget
exhaustion alone does not prove goal sufficiency.

## Difficulty tiers

Classify the task at the start and record the tier and its reasons in the search
map (see the template) or, for the simple tier, in the optimizer's report. The
classification is part of the working contract and may only change by recorded
escalation.

- **Simple tier** applies only when all hold: one identified bottleneck, one
  hypothesis, a local change, and a clear, cheap, low-noise measurement.
- **Hard tier** applies when any hold: multiple bottlenecks or interacting
  hypotheses, a structural/cross-cutting change, competing hypotheses, noisy or
  expensive measurement, or operational impact (production, shared resources,
  data integrity risk). When unsure, choose hard.
- **Escalate simple to hard** as soon as evidence shows a hard-tier trait: the
  measured path shows a second bottleneck, the hypothesis is refuted and
  alternatives compete, the change spreads beyond a local edit, variance prevents
  a clear before/after separation, or the Verifier reports a substantive FAIL
  tied to such a trait. Record the escalation and its evidence; keep prior
  measurements and negatives, then continue with the hard-tier roles. Never
  de-escalate to dodge the hard-tier review.

Simple tier: exactly two agents. One `performance-optimizer` measures a baseline,
makes the change and re-measures; one independent `performance-verifier` (fresh,
read-only, not the optimizer) checks the claim against the raw results. There is
no `performance-root`, no `performance-challenger`, no `performance-arbiter`, and
the minimum-three-cycle rule does not apply. An improvement claim rests on
repeated before/after measurements under comparable conditions (state the number
of runs and the variance) plus the existing tests passing; speedups inside the
noise are not claims. The Verifier's independence is kept; a substantive FAIL is
fixed by the optimizer and re-verified on the changed candidate.

Hard tier: the full structure below (Roles, Workflow including blind challenge,
cycles and arbitration).

Workflow applicability: steps 1 (evidence), 3 (causal experiment, single
hypothesis), 6 (Verifier before stopping) and 7 (conclude) apply to both tiers. In
the simple tier the `.performance/` search map and direction reporting of step 2
are optional: record the tier, baseline/after runs and variance in the Optimizer's
report. Steps 4-5 (blind challenge, cycles, arbitration) and Root orchestration are
hard-tier only.

## Roles (hard tier; simple tier uses only Optimizer and Verifier)

- **User Root** is the user-facing agent. It owns human dialogue, accepted
  objectives/invariants/scope/budget, human-reserved escalation, and final
  acceptance/completion/commit/integration. It reads the search Root's original reports.
- **Performance Search Root** (`performance-root`, opus high, read-only) is the
  delegated entrypoint orchestrator of the hard tier. It owns search direction and map, hypotheses,
  branch assignments/bases/owners, joins, integration/selection/revert, and the
  search-stop/reopen recommendation. It cannot waive the contract, enlarge
  scope/budget, claim task acceptance, or commit/merge. Below, **Root** means this agent.
- **Optimizer** (`performance-optimizer`, opus medium) implements authorized
  experiments in one isolated, owned git worktree and reports measured results.
- **Challenger** (`performance-challenger`, opus high, read-only leaf; hard tier
  only) forms blind hypotheses from raw evidence, then compares against Root's
  stop proposal in the same context.
- **Arbiter** (`performance-arbiter`, opus high, read-only leaf; hard tier only)
  adjudicates the third and every later stopping cycle, and earlier material
  disputes, from both sides' originals.
- **Verifier** (`performance-verifier`, opus high, read-only) serves both tiers: a
  fresh agent, independent of every Optimizer, that checks the current candidate
  (simple tier) or the candidate and any proposal to stop (hard tier). The
  Optimizer never approves its own candidate.

In the hard tier Root dispatches the current independent work, records pending owners/bases and
report paths, and may end the invocation with a nonfinal dispatch status; the
controller waits for results and resumes the same Root with accessible report paths.
Do not spend tokens in a live polling loop. If the runtime cannot resume the same
Root, say so rather than claiming the lifecycle was exercised. Workers do not
inherit orchestration authority.

Choose parallelism from independent useful hypotheses and expected benefit versus
coordination/compute cost. Give each mutating Optimizer an isolated worktree and
narrow ownership; serialize benchmarks that contend for shared resources.
Workers must not merge or edit each other's trees.

New agent registrations load in a fresh Claude Code session. If a role is not in the
current agent list, say so and use a `general-purpose` subagent given the role's
prompt body; a generic fallback gains no tool restrictions, so require read-only
conduct for every read-only role (Verifier, Challenger, Arbiter) and report that limit.

Handoffs follow ROOT-02A (`docs/rules/delegation.md`).

## Data operating model

Read in four layers: the search map for current direction and decisions; needed
experiment results for definitions and comparisons; large raw data through tool
calculation and necessary slices; and historical/rejected experiments when
revisiting the related hypothesis. Do not load all raw files or history into model
context. Use bounded or streaming queries for large logs, traces and arrays. Report
source paths, units, denominators, repetitions, query scope and missing/failed
observations, and keep factual calculations separate from Root interpretation.
Include data generation/storage and query cost in the budget. Never silently delete,
truncate or sample away accepted evidence, omit inconvenient runs, weaken gates or
re-measure until pass; if observation cannot fit the budget, report the gap or route
the retention tradeoff through User Root. No manifest/ledger framework is needed.

## Workflow

1. **Establish evidence.** Run representative baseline workloads with repeated
   measurements, reporting variation, environment, warm/cold state and measurement
   overhead. Keep correctness checks separate from speed. Profile the measured path
   and connect costs to system behavior before choosing changes. For memory goals,
   distinguish whole-process RSS from allocation attribution; allocation reduction
   alone does not prove RSS improvement. If observations are unavailable, state the
   gap; do not manufacture bottlenecks.
2. **Map and report direction.** Root and workers keep branches and experiments under
   local, Git-untracked `.performance/<task-name>/` using
   [the optional template](templates/search-map.md); never force-add it. Record
   branch ownership/base, definitions and deltas against both original and immediate
   parent, variation, kept/reverted/failed choices, and unexplored regions. Workers
   update only their assigned reports; Root consolidates the map. Before experiments
   and at material direction changes, report the bottleneck model, intended
   intervention, expected effect and tradeoffs to User Root for the human.
3. **Experiment causally.** Root assigns a grounded hypothesis and a discriminating
   experiment. The Optimizer predicts an observable effect, changes one meaningful
   mechanism within authorization, and measures under comparable conditions. Root
   joins results and selects, integrates or reverts, preserving negative evidence.
   Consider interactions and shifted bottlenecks rather than chasing the easiest
   score. Near-boundary variability requires disclosure, never rounding a failure
   into a pass or rerunning until a favorable result appears.
4. **Challenge each plateau/stop proposal blind first (hard tier).** Root starts a
   fresh Challenger with a fresh context, the accepted contract, raw current
   source/data, baseline/current measurements and profiles only. Withhold
   Root/Optimizer conclusions, the proposal and the annotated map. After its
   independent hypotheses report is persisted, give the proposal/map paths to the
   same actual Challenger context for comparison, including overlooked regions,
   negatives and shifted bottlenecks. Contaminated, inaccessible or interrupted
   review is nonfinal: retain costs and arrange a valid review without claiming
   blind independence. Continuation arguments must name a concrete hypothesis
   grounded in source/measurements/profiles with expected benefit, verification
   cost and risk; generic demands for more work cannot veto stopping.
5. **Count and arbitrate (hard tier).** Normal supported stopping requires **at
   least three completed valid cycles**. A cycle is a Root plateau/stop proposal
   followed by valid blind and same-context comparison review, plus independent
   Arbiter review before the decision on the third and every later cycle. Supply
   the Arbiter both sides' original reports, raw evidence, prior dispositions,
   remaining budget, expected value and unexplored regions. An invalid or
   interrupted attempt counts costs, not a completed cycle; a failed Arbiter
   leaves that ordinal unresolved. Branch changes, reviewer replacement and
   reopening never reset the count. Never overrun a user cap to reach three
   cycles: exhausted budget permits honest termination without accepted
   completion or supported-stop proof. Recommendations do not replace Root's
   search decision or User Root's final acceptance. Root then decides continuation
   or a provisional search-stop recommendation, subject to the fresh Verifier in
   step 6. This cycle rule and the
   Challenger/Arbiter roles apply only to the hard tier.
6. **Verify before stopping (both tiers).** Before recommending a supported stop
   (including when targets are met), obtain an independent Verifier review of the
   current candidate, raw results, approved goals and, in the hard tier, the search
   map and review dispositions. Check goal sufficiency, Goodhart
   risks, correctness/integrity, regressions and meaningful unexplored regions by
   direct observation where available, cross-checking top-down from the goal and
   bottom-up from results. Unexecuted observations remain gaps. A substantive FAIL
   reopens Root-owned work: investigate, assign a bounded experiment, and obtain a
   fresh review of the changed candidate. Do not retry review of identical rejected
   source hoping for a PASS. Environment interruptions are nonfinal and may be retried.
   Continuation arguments must name a concrete hypothesis with expected benefit and
   cost; generic demands for more work do not block stopping.
7. **Conclude honestly.** Distinguish accepted completion, supported plateau under
   current constraints, budget termination with unmet goals, and evidence gaps. A
   plateau is not a universal impossibility claim. Fixed hard gates stay fixed: a
   ratio of 1.251 fails a maximum of 1.25, and noise, rounding or a plausible next fix
   cannot waive it. Present outcomes, validity limits, residual risks, unexplored
   alternatives, the Verifier's disposition and Root's recommendation. User Root
   decides task acceptance and termination from the originals.

## Budget and human decisions

Count all actual optimizer, reviewer, consultation, failed and coordination work
against the agreed budget, with units and definitions; missing fields stay
unavailable. Consult `astra-strategic-advisor` (read-only; Fable, Opus 5.5 fallback via
`model: "opus"`) before a consequential architecture choice, an expensive
hard-to-reverse decision, or a repeated unknown-cause failure; routine search
steps do not need it. Human-reserved scope, invariant,
architecture, cost or product tradeoffs go to User Root as concrete options with
measured benefit, cost and risk; do not implement them before human acceptance.

## Output and verification

Deliver a concise direction report, current measurements with variation,
correctness/goal/regression review, search-map location, residual/unexplored regions,
known costs/gaps, Root's recommendation, and User Root's separate acceptance decision.
Verify wiring with `python3 .claude/skills/performance-engineering/tests/test_role_wiring.py`;
it checks registration and tier wiring only, so semantic behavior needs direct inspection.

## Anti-Patterns

- Calling a noisy speedup, proxy score, skipped work or weakened invariant success.
- Letting Optimizers own orchestration, approve their own candidate, or hide branch ownership.
- Treating target achievement or exhausted budget as a supported stop without Verifier review.
- Skipping the tier record, applying hard-tier cycles to a simple task, or keeping a task simple after evidence shows it is hard.
- Disclosing Root conclusions during blind review or replacing the Challenger context for comparison.
- Unlimited challenge loops or generic continuation demands instead of grounded hypotheses.
- Treating fewer than three completed cycles, or bypassing third/later-cycle arbitration, as a supported hard-tier stop.
- Repeated review of identical source after a substantive FAIL instead of reopening work.
- Contending benchmarks, hidden costs, hardcoded workloads or universal example limits.
