# Common reporting policy

Use the same meanings in skill, analyzer, verify and CRO output. Default report payload is compact (<= 20,000 bytes) with exact counts and distributions, capped sample lists disclosing totals and omitted counts, and on-demand selective detail retrieval (`--file`, `--function`, `--rule`). Detail reports are preserved outside reviewed candidates via `--detail-output` without duplicating raw diagnostics in default payloads; no new ledger or attestation is required.


## Finding classification

Every action candidate contains location, rule or observation, evidence, concrete impact, confidence and proposed action. Accept tool-external user/reviewer findings on equal terms; submitting a finding alone does not approve edits.

- **Confirmed defect:** reproduction, valid failing test, or direct source and actual-consumer inspection demonstrates required behavior violation. State impact. A major defect materially blocks the requested outcome or threatens data, compatibility or execution/lifecycle preservation; high CC alone is not major. Minor confirmed defects remain follow-up unless the original contract makes them mandatory.
- **Existing mandatory gate violation:** identify the agreed criterion, scope, exception policy and observed violation. Follow that contract; never waive it because the diagnostic seems minor.
- **Complexity/structure warning:** numbers or tracking concerns without demonstrated behavior/gate violation. Report as follow-up; no automatic repair or extra CRO loop.
- **Indeterminate:** insufficient information, tools or coverage. Specify missing observation; do not convert it to clean PASS.

A numeric outlier with correct behavior can be a warning; low CC with a demonstrated process/state defect is still a defect. Merely extracting wrappers to lower numbers can worsen responsibility tracking and fails the improvement objective.

When a diagnose report lists several follow-up warnings or debt items, they may be ordered by impact (1-5), risk (1-5) and effort (1-5, lower effort ranks higher): `(impact + risk) x (6 - effort)`. This is only a sorting aid for follow-up options; it never changes a finding's classification and is not a gate. Adapted from Anthropic's `engineering:tech-debt` plugin skill.

## Required observations

Report invocation mode, current candidate, project/scopes/exclusions, Python target denominator and production/test distinction; tool versions/configurations/rules/analysis roots; each tool's actual inputs, success/failure/coverage and raw location; numeric distributions/rule counts; optional graphs, paths and omitted-tool reasons; classified findings; source mutation status; verification/review conditions, current outcomes and unobserved paths; deferred work and concrete proposals.

Separate **execution status** (complete/incomplete/not run), **existing code-review verdict**, and **improvement status** (verified/deferred/unverified/restored). Complete analysis with warnings is not code quality approval. Required analysis missing or zero input is incomplete even when a component succeeds. Report all results, including favorable, unfavorable and missing observations.

For garden add agreed whole-invocation wall/cost limits or explicit unlimited authority, trusted measurement source/coverage, observed consumption/checkpoints/exception overrun, selected-unit rationale, preserved initial changes, before/after structural meaning, affected contract checks and restoration/conflict outcome. Missing token telemetry stays unavailable; artificial supplied cost-counter exercises are boundary tests, not measured model usage.

For each accepted outcome/metric provide purpose, expectation, actual result, unit/sample/denominator, raw evidence location, verdict and limits. Cover input→processing→output differences, quality variation, failures/recovery and forbidden outcomes. Explain exclusions appropriate to the task. Metrics are diagnostics unless an accepted contract explicitly makes them gates. Do not change gates after seeing results.

## Static consumers

Verify/CRO may run the analyzer without an AI garden invocation. They consume the compact summary by default, query selective details on-demand, and preserve their existing checks, execution cleanup/limits and review authority. Read-only warning reporting never changes source. Major confirmed defects/existing gate violations enter the existing decision path; ordinary warnings remain follow-up. Report incomplete/not-run quality analysis separately from the preexisting review verdict. After gardening, refresh affected verification/review and static checks for the current candidate.

## Knowledge entry shape

Record a general principle, applicability conditions, counterexample/risk, observed before/after mechanism, verification required, and non-sensitive evidence reference. Keep project raw data in its project report. Never publish secrets, host paths or unvalidated conjectures as reusable verified knowledge; explain measurement limits rather than inventing cost savings.
