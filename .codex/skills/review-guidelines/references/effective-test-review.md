# Effective Test Review

Assess whether tests distinguish accepted behavior from meaningful defects in the
affected contract. Start with the caller's scope and the current implementation
and tests. Specification-derived test adequacy is this perspective's concern;
requirement drafting, exact implementation conformance, and core-goal outcome
judgment retain their own owners.

Choose the perspectives that can materially change the test-sufficiency finding.
Do not demand every technique, 100% coverage, a universal mutation score, or new
verification machinery. A small safe refactor may need only the existing focused
regressions. A missing technique alone is not a defect.

## Specification-Derived Cases and Observable Assertions

- Derive input equivalence partitions, boundaries, decision combinations,
  negative/failure paths, and regression cases from accepted behavior. Include
  security enforcement only when the affected contract implies it.
- Check what each assertion establishes: observable outputs, persisted or
  in-memory state transitions, and required side effects. Executing a path, calling
  a mock, or reporting success alone may not prove the promised result.
- Identify the specific wrong behavior that would pass. Do not turn an ambiguous
  contract into a new requirement; return the material context need to the caller.

## Oracles, Contracts, and Properties

- Establish why expected results are independently trustworthy. Copying the
  production calculation, calling the same helper on both sides, or deriving the
  expected value from the actual result can reproduce a defect in the oracle.
  Prefer accepted examples, independent calculations, or contract-based checks
  appropriate to the behavior.
- Review preconditions, postconditions, and invariants. For generated tests,
  assess valid and invalid domains, boundaries, distributions, and whether filters
  or assumptions exclude relevant cases. Check that assertions are non-vacuous:
  a generator that always yields zero fees cannot protect positive-fee behavior.
- Check failing-case shrinking and a reproducible seed or recorded minimal
  counterexample where the framework supports them. This does not create a
  universal requirement for an extra seed artifact.
- Use metamorphic relations or stateful sequence/model properties only when
  relevant and justified by accepted behavior. Inspect ordering, re-entry, and
  state conservation when the affected contract requires them; do not invent
  unsupported relations or substitute a model that copies the production logic.

## Structural Coverage as a Diagnostic

Inspect unexercised branches, conditions, and error paths that could hide relevant
defects. Line/branch coverage, test count, and aggregate scores help locate risks;
they do not establish assertion quality or semantic acceptance. Explain the
contract-relevant gap rather than prescribe a percentage.

## Targeted Mutation and Negative Controls

- For changed or domain-critical behavior, consider plausible small faults such
  as changing a boundary comparison, omitting a calculation or required side
  effect, accepting invalid input, or suppressing a failure. Choose faults that
  violate the accepted contract and help resolve material uncertainty.
- Establish a passing baseline with the same relevant tests and environment
  before interpreting controls. Count detection only when the intended relevant
  assertion fails because of the injected wrong behavior. Syntax/import errors,
  setup failures, timeouts, or an unrelated test failure are not that proof.
- Keep the reviewed candidate immutable. A caller-authorized existing runner may
  use a disposable scratch copy with isolated outputs and verify the baseline and
  fault there. Read-only leaf reviewers do not author or apply mutations, initiate
  repairs, or grant permission; inspect executed results or return a bounded
  proposed control for the caller to arrange when their boundary prevents it.
- Distinguish actually executed controls from suggested or mental scenarios.
  Never claim a defect was detected, or a mutation was killed, without execution
  evidence. For survivor analysis, distinguish equivalent behavior,
  out-of-contract faults, uncovered relevant behavior, and a weak oracle that
  observes the path but does not reject its wrong result. Uncertain equivalence
  remains uncertain; aggregate scores do not resolve it.
- Report concrete contract-violating survivors as test gaps with the observed
  wrong behavior. Do not require a mutation tool or treat absent mutation results
  as a blocker by themselves.

## Test Boundaries and Quality

Assess whether test doubles preserve relevant dependency behavior or mask actual
serialization, persistence, authorization, or integration failures. Recommend the
smallest useful test level for the risk, including integration tests only where
the interaction matters. Review testability, isolation, determinism, reproducible
failures, clear assertions, and maintenance cost in proportion to that risk.

Success needs observable event/state evidence. Elapsed time, sleeps, grace
periods, or finishing within a threshold cannot prove success; timeouts may bound
failure only. The testing-reviewer role retains its explicit blocking policy for
timing-dependent success evidence.

## Findings and Evidence

State the missed wrong behavior, accepted-contract relation, affected location,
current evidence, and smallest correction or evidence need. Label direct
execution, inspection/inference, and unexecuted proposals separately. Treat a
concrete material unprotected contract as a finding; keep optional hardening
separate. Report perspectives actually used and checks actually run. Findings
remain evidence for the authorized caller, not scope or completion authority.
