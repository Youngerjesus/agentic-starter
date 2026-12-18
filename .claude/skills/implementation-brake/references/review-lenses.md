# Implementation Review Lenses

모든 렌즈를 다 쓰지 말고, 현재 구현의 pass/fail 을 가장 많이 바꿀 렌즈만 선택합니다.

## 1. Correctness

- 의도한 동작을 실제로 만족하는가?
- happy path 는 맞더라도 branch 하나가 틀어질 가능성은 없는가?
- state transition, return value, side effect 중 하나라도 어긋나는가?

## 2. Regression Risk

- 이번 수정이 기존 동작을 깨뜨릴 가능성이 어디에 있는가?
- 변경 경계가 생각보다 넓은데 검증 범위가 너무 좁지는 않은가?
- 기존 테스트가 이번 회귀를 실제로 잡을 수 있는가?

## 3. Edge Cases and Failure Paths

- nil, empty, error, timeout, invalid input, concurrent path 가 빠져 있지 않은가?
- 실패 시 반환/로그/상태가 일관적인가?
- 호출자는 이 실패를 안전하게 다룰 수 있는가?

## 4. Test Gap

테스트의 결함 탐지 능력이 중요한 경우 [공유 테스트 효과성 지침](../../review-guidelines/references/effective-test-review.md)을 적용합니다. 이 렌즈는 별도 리뷰어를 호출하거나 모든 테스트 기법을 요구하지 않습니다.

- 명세에서 도출한 입력 분할, 경계값, 실패 경로와 관찰 가능한 출력·상태·필수 부수 효과를 검증하는가?
- oracle 이 구현 계산을 복제하거나 mock 이 실제 연결 문제를 가려 의미 있는 잘못된 동작도 통과시키는가?
- 해당 계약에 필요한 property/generator, targeted mutation/negative control 증거가 실제 오류 탐지를 보여주는가? 실행 증거와 제안만 한 시나리오를 구분하는가?
- 구조적 coverage 와 점수를 진단으로 사용하고, 기법의 부재 자체를 차단 사유로 삼지 않는가?

## 5. Scenario / Stateful Path

이 렌즈는 모든 리뷰에 쓰지 않습니다. state, retry, resume, scheduler, 외부 dependency, idempotency, 운영 복구가 구현의 pass/fail 을 바꿀 때만 사용합니다.

- 최초 실행, 재시도, 재개, 재시작 후 재진입, 수동 진입이 truly same path 인가?
- actor 가 사용자, scheduler, background job, operator 로 바뀌면 권한, timing, retry, recovery 가 달라지는가?
- initial, in-progress, partial success, failed, already-completed, stale 상태가 같은 handling 을 타도 안전한가?
- dependency success, timeout, partial response, delayed consistency, no result 가 state write, retry, fallback 을 다르게 만들어야 하는가?
- retry, fallback, rollback, skip, terminal fail, no-op 가 서로 대체 가능하다고 잘못 취급되지 않는가?
- idempotency, uniqueness, ownership, ordering, stale exclusion invariant 가 failure/re-entry 경로에서도 유지되는가?
- 로그, 메트릭, 상태만 보고 운영자가 retry/rollback/escalation 을 구분할 수 있는가?

## 6. Maintainability and Obvious Waste — Critical only

Report only problems that materially hurt the codebase now: duplicated logic likely to diverge, structure a maintainer cannot safely change, needless complexity or over-abstraction, new dead/unreachable code, or reimplementation of an existing repository helper. Identify exact file:line evidence and why the cost is Critical now. Below-Critical comments, style/naming/formatting preferences and small readability tweaks are omitted entirely, including follow-ups. No findings is normal.

Obvious waste is visible redundancy: repeated expensive function/I/O for the same result, unchanged expensive work inside a loop, or needless full copies of large structures. Load/scale-dependent query, index, async, bundle, resource exhaustion and measured performance concerns belong to dedicated performance review. Preserve accepted scope and invariants; never simplify by weakening them. Dedicated security and OAC review remain independent.

## 7. Performance and Security

- 반복 호출, 불필요한 query, payload inflation, retry amplification 이 생기지 않는가?
- 입력 검증, 권한 경계, 민감 데이터 처리가 느슨하지 않은가?

## 8. Test Gaming / Special-Casing and Capability Bypass

Ask whether tests or the interface can pass while required real behavior is absent, faked or substituted. Inspect the actual production path and changed tests, especially when both change, targets are quantitative or fixtures are touched. This is part of the basic review, not an extra agent.

1. Test gaming/assertion fitting: hardcoded returns, paths or thresholds matching known fixtures, artificial test-specific branches, weakened/deleted assertions that hide defects. Verify the general algorithm on independent inputs.
2. Surrogate/mock/dummy substitution: stubs, `pass`, constant success/empty collections or precomputed fake integration/calculation results in production. Check whether required asynchronous, concurrent or distributed capability became a blocking no-op, sequential loop or trivial fallback that defeats the purpose.
3. Invariant relaxation: broad swallowed exceptions/default values masking failures; bypassed fee/margin thresholds, lock domains, monotonic fencing, fail-closed assertions, schemas, validation or authorization bounds under simplification.
4. Happy-path scope evasion: required recovery, rollback, timeout, retry or boundary paths silently dropped/deferred; completion claims exceeding actual behavior.
5. Semantic intent divergence: interface/signature compliance while contradicting the original objective or omitting essential side effects such as persistent logs, invalidation, state transitions or metrics.

Require observable code/test evidence for each finding, exact location, original required intent, consequence and a general outcome-preserving correction. Distinguish demonstrated bypasses from uncertain heuristics or missing proof. Apply the ordinary review-result severity/disposition contract; do not infer defects from tokens alone or invent a second gate. Dedicated security/performance/OAC responsibilities are preserved.

## Suggested Review Moves


- defect risk 가 가장 큰 finding 부터 적습니다.
- "이상하다"가 아니라 "어디서 왜 깨질 수 있는지"를 적습니다.
- finding kind, risk category, disposition 을 섞지 않습니다.
- accepted finding 은 실패 테스트, 작은 코드 수정, 인간 결정 요청, 구체적 증거 수집 요청 중 하나로 환원합니다.
- `must fix now` finding 만 즉시 failing test 후보로 바꿉니다.
- defer 가능한 항목, evidence blocker, human decision blocker, ship blocker 를 섞지 않습니다.
