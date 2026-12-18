# OAC contract review (grill-me)

Read from `SKILL.md` 4a. when the trigger there applies. Full procedure:

#### 4a. Optional OAC contract review

When the idea has runtime behavior whose success must be judged from execution (not a static artifact), consider invoking the registered `oac-verifier` with `mode: contract_review`, `stage: grill_me` once the intended outcome and verification boundary are grounded. Skip it for static artifacts, documents, and small ideas; do not invent runtime metrics for them. Do not delay an obvious critical first question for this pass.

Supply the original intent, strict targets, checked domain facts, current answers, proposed versus human-confirmed metrics and state/quality criteria, whole-artifact scenarios, and unresolved decisions. The review walks `Requirement -> Observable -> Metric/State/Quality Criterion -> Accepted Target/Invariant -> Runtime Evidence -> Verdict` across input, process, output, quality, failure, recovery, and invariants, recording excluded areas with reasons.

Inspect the reviewer's actual findings and applicability reasoning. This pre-implementation pass has `runtime_verdict: NOT_RUN`; contract adequacy never proves runtime execution or user acceptance, and a clean result does not approve AI-proposed thresholds. Example volumes, durations, and rates are not accepted requirements until supported by the domain and confirmed by the user when decision-bearing. Rates need denominators, and zero recovery attempts or zero outputs prove nothing without qualifying inputs.

The Main Pressure Interviewer keeps question ownership: promote only findings that pass the criticality gate within the active mode and budget, and carry the rest into synthesis as open decisions. Keep the candidate OAC and review in conversation; this step creates no files and does not run the future workload.
