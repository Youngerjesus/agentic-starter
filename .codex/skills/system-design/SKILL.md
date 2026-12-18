---
name: system-design
description: Design an end-to-end system, service, API or component blueprint from functional requirements, scale, latency, availability and delivery constraints. Use for service boundaries, request/data flow, reliability and growth tradeoffs; use architecture for a focused ADR and data-system-designer for data-intensive correctness. The invoking host leads, with a parallel Neon companion by default.
---

# System Design

Develop a system design that connects the user's outcome to concrete boundaries, flows, reliability choices and validation needs.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. After grounding requirements and scale, launch `design-challenge` while Root drafts the design and applicable native specialists assess their boundaries. A separately requested provider consultation can cover this stage without a duplicate agy call.

## Routing and authority

- AI 에이전트 시스템 전체의 목표·역할·권한·정보·기억·운영·메타 개선 설계/검토는 [ai-agent-system-design](../ai-agent-system-design/SKILL.md)을 사용한다. 피드백·저량/유량·지연 등 집중 동학 분석과 다른 복합 시스템 동학은 [ai-agent-system-design의 동학 심화](../ai-agent-system-design/references/systems-thinking-workflow.md)로 연결한다.
- Use `architecture` for a focused decision/ADR or review of general architectural choices. Use this skill for the integrated blueprint; record major choices as proposed ADRs only when useful.
- `data-system-designer` owns storage, cache, queue/stream, replication, partitioning, consistency, transaction, migration and correctness-sensitive data design; `data-system-reviewer` owns review. Integrate its conclusions into the service blueprint instead of recreating its specialist workflow.
- Use `root-cause-solution` for solution design after an evidenced cause, and `requirement-clarifier` when product scope must be accepted before proceeding.
- Read direct task sources, accepted requirements and applicable `User Intent.md` first. Use relevant code/docs to understand existing constraints. Report material conflicts and preserve non-goals.
- Remain in read-only analysis/proposal mode. Do not modify implementation, tests, configuration, settings or plugins, create tracker tasks, deploy, or start an implementation workflow. Return the design in chat; write a design artifact only when requested or already authorized. A design recommendation or accepted design is separate from explicit implementation approval.

For substantive system design or review, Codex Root directly dispatches the read-only `Architecture Agent` (`architecture-agent`) during design, before implementation. Give it the decision, constraints and source paths for ownership, interface and dependency analysis. Weigh its evidence in the proposal. Reuse advice across skills for the same decision and inputs. Keep Neon, systems dynamics and independent reviews distinct. Host-only excludes external calls. For explicit solo work or unavailable delegation, analyze locally and disclose the limitation.

## Working mode

**Default: Neon companion.** Root owns the analysis and synthesis. With a host-only override, do the work within the host and label self-review honestly.

**Explicit multi-model:** follow [multi-model-consultation](../multi-model-consultation/SKILL.md) for participant/model discovery, user-selected counts and budgets, independent collection and CLI/failure policy. Codex Root owns the integrated design and synthesizes evidence, tradeoffs and dissent without voting.

## Workflow

1. **Requirements and constraints.** Capture actors, jobs, functional scope, non-goals, security/privacy boundaries, integrations, team, timeline and existing stack. Separate accepted targets from provisional assumptions for latency (percentile and units), availability (window), throughput (average/peak), storage growth and cost. Ask only for unknowns that change architecture; otherwise show conditional alternatives.
2. **Estimate before choosing.** Derive request rates, concurrency, read/write mix, payload/storage growth and peak/recovery load from stated inputs. Show units, time horizon and headroom; distinguish calculated bounds from benchmarks. Cross-check totals through another calculation (for example daily events against per-second rate); missing input means an explicit range, not invented precision. Scale estimates justify components; they do not prove performance.
3. **High-level design.** Show a compact Mermaid/ASCII component diagram, ownership and trust/deployment boundaries. Trace entrypoint to response and any asynchronous completion. Name APIs, dependencies, source of truth and derived state, and why each component exists. Prefer a simple design until a requirement justifies distribution.
4. **Contracts and deep dives.** Detail key API operations, authentication/authorization, payloads, errors, timeout/retry/idempotency behavior, versioning and compatibility. Name data entities, access patterns and retention; use `data-system-designer` for data invariants, persistence/caching, queue/event design and consistency. Mark integration assumptions and interface owners.
5. **Scale and reliability.** Identify bottlenecks, capacity limits and when horizontal versus vertical scaling pays off. Walk through dependency outage, overload, partial failure, duplicate/retried request and restart/recovery where relevant. Explain backpressure, bounded retries, failover/redundancy, degraded behavior, blast radius and recovery ownership. Avoid adding cache/queue/multi-region as a checklist ritual.
6. **Operations and evolution.** Tie metrics, logs, traces and alerts to user outcomes and failure detection. Identify deployment/rollout, rollback, compatibility and migration requirements; delegate data migration correctness to `data-system-*`. Include security risks, operating cost and maintenance burden.
7. **Tradeoffs and challenge.** Compare viable alternatives on complexity, cost, team familiarity, time to market, maintainability and requirements fit. With self-review alone label self-review. In multi-model mode collect blind outputs before critique; reconcile with evidence, preserve dissent and state unresolved decisions. Do not infer correctness from consensus.
8. **Validation and handoff.** Define proposed proof tests/measurements for major assumptions, expected outcomes, failure/recovery invariants and remaining unknowns. Separate what was inspected/calculated from what still needs execution. State growth/revisit triggers and stop at the design proposal boundary.

## Output

Produce a structured design, sized to the problem:

- Goal, sources, functional/non-functional requirements, non-goals and labelled assumptions.
- Capacity estimates with units, derivations, cross-check and uncertainty.
- Component diagram and normal/asynchronous request/data flows.
- API/data contracts, key decisions and specialist design references when used.
- Failure/degradation/recovery, security and operational ownership.
- Alternatives, recommendation, tradeoffs, consequences and growth/revisit triggers.
- Proposed validation, unresolved decisions and implementation approval boundary.
- Mode/participants, identity evidence, independent opinions and retained dissent if consulted; actual unavailable/timeout attempts and evidence limits.

## Anti-patterns

- Overbuilding without load or reliability drivers; copying a generic distributed-system diagram.
- Conflating estimates, document review, local static checks and observed runtime performance.
- Silently substituting providers, lowering scope or initiating implementation to close a design gap.

## Verification resource

The shared [semantic scenarios](../multi-model-consultation/tests/scenarios.md) cover these design skills and general consultation. The shared skill owns CLI protocol and tests; static checks do not prove reasoning quality or live model instruction following.
