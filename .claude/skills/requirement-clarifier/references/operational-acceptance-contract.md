# Operational Acceptance Contract (OAC)

Use OAC to require `Implement → Execute → Observe → Compare → Report` for an
artifact whose intended outcome depends on runtime behavior. An implementation
and passing component tests alone do not establish the assembled artifact's
operation in its accepted real or realistic environment.

## Applicability and authority

Inspect every requirement for meaningful whole-artifact runtime behavior. Map
every important runtime requirement to at least one observable; document why
runtime evidence does not apply to static or structural outcomes and retain their
appropriate direct checks. Mixed work applies OAC to its runtime portion. Do not
force artificial traffic, latency, or recovery metrics onto a static artifact.

Put the OAC under `Verification Method` in `requirements.md`; `Success Metrics`
owns metric and state/quality criterion definitions, Hard Gate/Diagnostic
classification, targets, and their causal links. Reference those entries rather
than create competing target definitions.
Use ordinary existing report, log, and transcript locations; OAC does not require
a new schema, ledger, attestation, persistence service, or verification harness.

Keep AI-proposed values separate from human-confirmed targets. Determine
acceptance metrics, invariants, thresholds, and scenario premises before
implementation. Reviewer agreement and user silence cannot accept new thresholds.
After acceptance, removing a required metric or weakening thresholds, samples,
execution scope, external boundaries, or evidence requires explicit user approval.
Preserve contradictions as open decisions rather than select the easier value.
Generalizing this guidance does not remove any previously accepted measurements,
thresholds, reporting duties, sample conditions, or required execution paths.

## Derive observations from outcomes

Start with the accepted outcome: what observation would distinguish correct
operation from a concrete failure? Derive the key observations from that question
and the task's domain. The common observation areas below help find gaps; they do
not prescribe a universal telemetry checklist or require every internal step to
be measured. Select meaningful process checkpoints that establish the outcome
and explain where failure occurs.

Evidence can be quantitative measurements, directly inspected result-state
conditions, or semantic quality assessments against explicit criteria. Use
independent direct inspection for non-mechanical meaning. Counts, text presence
and a favorable aggregate cannot replace the required state or semantic outcome.
For each chosen observation, define the accepted criterion and the evidence
needed to distinguish satisfaction, violation and insufficient observation.

## Contract contents

For each applicable scenario define:

- Domain purpose and requirement/AC references; the failure the observations must
  distinguish from correct operation.
- Initial state, actors, concrete inputs, environment, meaningful assembled path,
  observation start/end boundaries, duration or workload, minimum sample conditions,
  and termination conditions. Use domain-grounded values; one hour is an example,
  not a universal execution duration.
- Realistic substitutions at external boundaries and what they cannot prove.
  Do not stub the behavior under test. Realistic replay may prove the accepted
  replay boundary without establishing production behavior.
- Every key observation's metric or state/quality criterion, applicability
  premises, evidence/assessment method, and reference to the accepted
  target/invariant in `Success Metrics`. For quantitative observations define
  units, time basis, collection/aggregation, sample population and relevant
  numerator/denominator; for state/semantic observations define the result to
  inspect and explicit assessment criteria.
- Criterion category, Hard Gate/Diagnostic classification, and evidence sufficient
  to distinguish satisfaction, violation, and insufficient observation.
- Applicable and excluded observation areas with reasons, report destination and
  required contents, reproducible execution/observation method, and independent
  comparison or recalculation method.
- Missing-data, no-trigger, zero-denominator, sample-shortfall, and unexecuted-path
  treatment. Define scenario coverage for retry, recovery, and forbidden outcomes
  when those properties matter to the accepted requirement.
- Observability feasibility: for each key observation, the mechanism that will
  produce it in the named environment (fault switch, diagnostic field, test-send
  path, seeded state) and whether that environment can send and receive each
  external signal it relies on (e.g. webhooks do not reach localhost; a PG sandbox
  may send no payment notices). A mechanism that does not exist yet is an
  implementation obligation of the requirement, not an assumption; the OAC
  Verifier checks this in its contract review.
- Product metric recording (optional): when the requirement creates or changes a
  recording that a product metric depends on (an event, counter or stored state
  behind an accepted `VISION.md` success metric or a user-accepted entry of the
  `metrics-review` metric tree; candidates do not qualify), add
  an observation that the recording is produced correctly on the real path in the
  test run: fires once per qualifying action, carries the fields the metric needs,
  and does not fire on non-qualifying actions. Classify it Hard Gate or Diagnostic
  in `Success Metrics` like any other observation. Only the recording's correctness is
  judged here; the product metric's value over time belongs to `metrics-review`
  and is never a completion gate of the requirement.

Preserve this chain for every applicable requirement:
`Requirement → Observable → Metric/State/Quality Criterion → Accepted Target/Invariant → Runtime Evidence → Verdict`.
An alive process, connected socket, unit-test result, or positive count must not
replace evidence that the intended business outcome occurred correctly.

## Seven observation areas

Review all seven areas; require observations relevant to the accepted outcome
and explain exclusions. Their order is an observation framework, not seven
mandatory features, fixed metrics, or seven automatic Hard Gates.

| Area | Common question and observations when applicable |
| --- | --- |
| 1. Input | What inputs and initial conditions were exercised, and did they cover the required scope? Observe relevant amount, validity, coverage or freshness. Availability alone cannot establish qualifying input. |
| 2. Process | Which meaningful steps ran, and where was input stopped, omitted or transformed? Use relevant stage counts, path traces or intermediate-state checks. Count comparisons need units/cohorts and fan-out, merge, retry, deduplication and pending-work accounting. |
| 3. Output | Did the intended result occur correctly in its required final state? Inspect domain correctness and input-to-result consistency, including legitimate inactivity or rejected/suppressed outputs. |
| 4. Quality | Did accuracy, usefulness, performance or other accepted quality conditions hold? Select domain-relevant metrics, state checks or explicit semantic criteria. Distributions need measurement endpoints, units, population, samples and contracted statistics; assess meaningful tails where relevant without imposing every percentile on every task. |
| 5. Failure | What errors, rejections, omissions or retries occurred, and how were they handled? Report relevant counts/rates or concrete outcomes and reasons. Rates require actual denominators; 0/0 is undefined, never zero-error or 100%-success proof. |
| 6. Recovery | Where recovery is required, did interruption restore the necessary behavior and state? Observe actual transitions/recovery and relevant duration/attempts. A healthy final snapshot alone cannot prove recovery; no attempts means no recovery-success-rate evidence. |
| 7. Invariants | Were preservation conditions or forbidden results violated? Inspect actual result state or observations for accepted integrity, consistency, duplication or other domain boundaries. Zero violations need relevant path exposure and observation coverage. |

For example, a latency contract may choose `count`, `mean`, `p50`, `p95`, `p99`
and `max` where those statistics establish its goal. A result-state condition or
semantic quality criterion may need a direct result check or independent
assessment instead. Required statistics and criteria come from the accepted
contract, not from copying this example.

Derive domain-specific observations without treating examples as automatic gates:

| Example task | Possible observations tied to its accepted outcome |
| --- | --- |
| Search | Exercised queries, retrieval path, returned results, relevance against explicit criteria, and response time when contracted. |
| File conversion | Input content and formats, transformation path, output fidelity, omissions/corruption, and handled conversion failures. |
| UI workflow | Initial state and user actions, actual interaction path, task completion and persisted state, recovery from a relevant failure when contracted. |
| Background job | Eligible work, processing checkpoints, valid final results, failed/pending work, and restart/retry consistency when required. |

Do not infer an unconditional `outputs > 0`: an opportunity-bearing, eligible
scenario can require activity; a no-opportunity or authorized risk-suppression
scenario can require inactivity. If eligible inputs exist but no result occurs,
trace intervening rejection/suppression conditions rather than automatically
assume a bug. Conversely, an always-idle artifact cannot pass an accepted activity
scenario.

An accepted recovery guarantee needs actual recovery attempts and downstream
behavior after recovery. With no attempts, `recovery_success_rate` is undefined.
Exercise relevant repeated-operation paths when checking duplicate prevention.
Counts alone cannot prove freshness, state consistency, semantic quality, or
intended outcome completion.

Inspect forbidden outcomes implied by the accepted goal and boundaries. For each
relevant Negative Invariant, define the forbidden result, applicable conditions
and window, risk path to exercise, existing observable or result-state check,
and violation rule. A new product restriction needs human confirmation. Use
ordinary logs and actual result-state checks rather than create a universal
detector-validation framework. Zero violations speak only to the observed scope.

## Three criterion categories and completion force

These categories describe what to observe; Hard Gate/Diagnostic separately
describes acceptance force.

- **Positive Expectation:** activity or result that must happen under its stated
  scenario premises, such as actual ingestion and an eligible input producing the
  intended result.
- **Negative Invariant:** a forbidden domain outcome; a confirmed absolute safety
  invariant is a Hard Gate and any observed violation fails it.
- **Quality Boundary:** accuracy, usefulness, performance or other quality that
  satisfies explicit criteria or agreed tolerances; it may be a Hard Gate or
  Diagnostic target.

Reporting obligations and value thresholds are separate. A Diagnostic metric can
be mandatory to measure and report without its unfavorable value causing FAIL.
Do not invent buffers or convert all observations into Hard Gates. Example
volumes, rates, duration and quality targets are not universal thresholds; ground
each real criterion in the accepted outcome, domain and scenario.

When a Hard Gate counts bad items after a change (missed, lost, late, wrong), fix
the counting basis before results are seen: count the items the change newly
causes, by looking each one up in the before run, and report the items that were
already bad before the change as a separate number. A gate that counts every bad
item in the after run cannot tell the change's effect from a pre-existing fault.

## Independent review and execution boundary

Use the dedicated registered `oac-verifier` (**OAC Verifier**), separate from general
requirements reviewers. Before implementation, use `mode: contract_review` with
`stage: grill_me` or `stage: requirement_clarifier`. At these stages
`runtime_verdict: NOT_RUN` is required: `OAC_SHIP` approves only contract adequacy,
not user acceptance, artifact execution, or runtime satisfaction. Findings name a
concrete observable failure that the candidate contract could miss.

The implementer must execute the accepted artifact, collect observations, compare
with the pre-agreed contract, and submit the report and original observations.
The submitted evidence must come from that implementation's actual agreed
execution, with the command/entrypoint, target, environment/scenario and window
stated in the existing report. Existing stdout, logs, queries or result artifacts
are sufficient when they support the contracted measurements; an invented metric
table, an unrelated program or an old run cannot replace the required current
implementation execution. Required observations remain explicit when unavailable.

Verifier checks use direct inspection/recalculation or a bounded authorized
re-execution to resolve concrete gaps. Do not require new hashes, manifests,
signed receipts, attestations, provenance ledgers, runner infrastructure or a new
evidence service. Missing optional metadata alone does not block a directly
resolvable claim. Preserve accepted fidelity, populations and evidence boundaries;
identify the exact missing observation instead of expanding the proof mechanism.

Carry the OAC and report obligation to the implementation/verification owner;
that owner invokes OAC Verifier with `mode: runtime_review` and
`stage: post_implementation` to inspect the actual report and independently execute
or recalculate/directly reconcile evidence within authorized boundaries. Top-down
raw observations → aggregates and bottom-up metrics → sample populations/funnel
or domain reconciliation must agree where computational integrity applies.
When observations are anomalous, the Verifier must investigate the affected
current implementation rather than only restate the metric or request a future
code review. First check measurement semantics and raw-data calculations, then
trace the relevant input/processing/output and instrumentation code. Use a bounded
safe reproduction or existing focused check when it can distinguish causes and
is authorized; never modify the candidate or mutate live/shared state. Connect
bug findings to the triggering conditions, expected/actual result, responsible
file and symbol/lines, causal evidence, accepted requirement and correction
direction. Distinguish reproduced defects, causes established by direct
inspection, unresolved hypotheses and explained non-defects. Suspicion alone is
not a bug, Diagnostic misses do not become Hard Gates, and an observed Hard Gate
violation remains FAIL even when its cause cannot be determined. Include the
trace, check results and limitations in existing findings/reporting; add no
separate ledger or mandatory artifact. This investigation applies only to
runtime_review; contract_review does not execute the future workload.
Unavailable capabilities remain explicit gaps; reviewer prose or file existence
cannot replace direct execution evidence. Contract review never launches the
future workload or adds unapproved production side effects.

The implementation/verification owner carries these duties through completion:
for an applicable accepted OAC, code and component-test completion cannot replace
the required implementation-run report and independent runtime assessment.
Missing required evidence remains NOT_RUN/INCONCLUSIVE, not verified completion.
Use existing reports and review flow; this obligation adds no separate provenance
gate, state schema or persistence system.

## Runtime report and verdict

The future report must contain execution conditions, environment and input/scenario
identity, start/end and duration or workload as relevant, substitutions and limits,
all applicable observation areas, anomalies, and evidence locations. Compare
accepted expectations and actual results rather than list favorable measurements.
Include quantitative results, directly inspected state, or semantic assessments
as appropriate, with the criteria and original evidence used for each verdict.
Use this compact mapping alongside domain-appropriate layer detail:

| Requirement / purpose and observation | Category | Hard Gate / Diagnostic | Accepted expectation and premises | Actual result; relevant samples, units and denominator | Verdict | Original evidence / limits |
| --- | --- | --- | --- | --- | --- | --- |
| Accepted requirement and Success Metrics reference | Positive Expectation / Negative Invariant / Quality Boundary | Accepted classification | Accepted metric target, state/quality criterion or invariant | Actual measurement, inspected state or semantic assessment, or explicit missing reason | PASS / FAIL / WARN / INCONCLUSIVE / NOT_RUN / NOT_APPLICABLE | Inspectable original observations, assessment basis and scope |

Report relevant transitions as a timeline; distributions with sample count and
all contracted statistics; rates with numerator and denominator; process counts
with units and retry/pending accounting; invariants with exposure and observed
violations. State/semantic checks need the inspected result and assessment basis.
Show excluded areas and reasons. Include observed anomalies, their domain impact,
investigation recommendations, unresolved gaps, and the overall verdict.

- `FAIL`: an observed required Hard Gate or negative safety invariant is violated;
  other missing evidence cannot hide the violation.
- `INCONCLUSIVE`: required execution occurred but samples, instrumentation,
  coverage, premises, or evidence are insufficient to judge all required outcomes.
- `NOT_RUN`: the required runtime execution has not been performed.
- `NOT_APPLICABLE`: the justified outcome has no applicable runtime verification.
- `WARN`: all required execution, evidence, reporting, and Hard Gates are satisfied,
  but Diagnostic targets or non-blocking anomalies warrant attention.
- `PASS`: all required execution, evidence, reporting, and Hard Gates are satisfied,
  with no contracted Diagnostic warning.

Do not claim evidence-complete or runtime verification complete for `FAIL`,
`INCONCLUSIVE`, or `NOT_RUN`. Distinguish code completion from evidence completion;
an unexecuted path or zero-sample negative count cannot become PASS.
