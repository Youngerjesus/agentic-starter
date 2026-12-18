# Performance search: <task-name>

Keep this working document local and Git-untracked under `.performance/`; never
force-add it. Root consolidates assigned worker reports. Link accessible originals
and needed experiment sections/raw-query entry points rather than copying reports,
raw vectors or huge file listings into handoffs.

## Difficulty tier
Record at start: `simple` or `hard`, with the criteria that apply (bottleneck count,
hypotheses, local vs structural change, measurement noise, operational impact).
Simple: Optimizer + Verifier only, repeated before/after runs with variance, no
min-3-cycle/Challenger/Arbiter. Hard: Root, Optimizers, Challenger, Arbiter,
Verifier. Record any simple-to-hard escalation here with its evidence and date;
never de-escalate.

## Contract and system direction
Real goal, hard targets, invariants, constraints, workload/environment, context,
intermediate objectives, budget and human-reserved decisions. Root bottleneck
model and uncertainty; supported controller event-wait/resume mechanism or execution gap;
original source, raw baseline/current measurements and profiles with their paths. Distinguish acceptance, feasibility, sufficiency and
stopping. Keep hard gates and diagnostic definitions fixed before outcomes.

## Data access and cost
See the data operating model in SKILL.md. Record, for queries, source, units,
denominators, repetitions, scope and missing/failed observations; link originals
and raw-query entry points rather than loading all raw data or history. Keep factual
comparisons separate from Root interpretation. Budget data generation, storage and
query cost. Preserve negative history and inconvenient runs; no silent deletion,
sampling away accepted evidence, gate weakening or rerun-to-pass.

## Branches and experiments
| Branch / worker / owned paths / base | Hypothesis and grounding | Definition / workload / conditions | Original and immediate-parent deltas / variation | Choice and rationale | Known cost / missing fields |
| --- | --- | --- | --- | --- | --- |
| | Predicted observable effect | Comparable measurements; unavailable comparisons explained | Raw result/profile paths; negatives included | kept / reverted / failed / pending; Root selection/integration decision | Units and measurement definitions |

Record pending work and owners, nonfinal dispatch, invocation-end/event/resume
observations and gaps, dependencies, joins and integration checks. Controller waits
outside Root and resumes the same Root on result/failure/user steering. Search
Root owns search selections and decisions; User Root owns final task acceptance/
completion. Separate parallel exploration
from serialized shared-resource measurements when contention breaks comparability.
For memory goals distinguish whole-process RSS and attribution, with relevant
initialization/zero-event/checkpoint/output/history, cardinality and sharing
coverage; state exclusions and observation gaps.

## Unexplored regions
Concrete alternatives, source/profile/measurement grounding, cheapest discriminating
check, expected value, verification cost/risk and why deferred. Do not turn imagined
possibilities into obligations. Record shifted bottlenecks and feasibility uncertainty.

## Stop proposals
For each proposal: current result and target status; negatives, residual
bottlenecks and unexplored regions; uncertainty, remaining budget and expected value;
Root continuation/selection/revert/stop decision and rationale. Respect user caps;
budget exhaustion may terminate without accepted completion or supported stop.

## Challenge cycles and arbitration (hard tier only)
Per cycle: Root proposal path, blind Challenger report path (written before the
proposal/map was disclosed), same-context comparison path, Arbiter report path
(required from cycle three), disposition, and cost. Count only completed valid
cycles (minimum three for a normal supported stop); list invalid/interrupted
attempts separately. Record each ordinal as completed or unresolved (a failed
Arbiter leaves its ordinal unresolved). Branch changes, reviewer replacement and
reopening never reset the count. Not used in the simple tier.

## Independent verification and reopening
Verifier report path (a fresh agent independent of the Optimizers) for the current supported-stop candidate, observed versus
required outcomes, Goodhart/correctness/integrity/regression/unexplored-region
findings and gaps. Substantive FAIL reopens Root work; record next experiment/change
and new review rather than identical-source stochastic retries. Distinguish
transport/environment interruption from substantive failure.

## Cost coverage
All known role/consultation/coordination/preparation/failed-attempt costs and
unavailable fields. State units and denominators, cumulative resumed-thread versus
invocation usage, wall sum/occupied time/elapsed time and observed resource/lock
waiting separately where available. No fabricated accounting or hidden retries.

## Final outcome
Record Search Root search-stop/reopen recommendation separately from User Root
acceptance/completion decision. Separate acceptance, goal sufficiency, feasibility
uncertainty and termination reason. Record fixed-gate verdicts, diagnostic observations, variation/near-boundary
uncertainty, independent dispositions, validity limits and remaining risks. A
plateau applies only to the current constraints and observations; a plausible next
fix is unproved. Link original result/log locations and explain unobserved paths.
