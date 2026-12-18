---
name: architecture
description: Create or evaluate an architecture decision record (ADR), compare technologies and component boundaries, or review a design against requirements and constraints. Use for general architecture decisions; use system-design for an end-to-end service blueprint. The invoking host leads, with a parallel Neon companion by default.
---

# Architecture

Create an ADR or evaluate a proposed architecture. Keep decisions proportional to the problem and evidence.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. After grounding the decision, launch `options-and-tradeoffs` while Root compares the options and any applicable native specialists investigate. A separately requested provider consultation can cover this stage without a duplicate agy call.

## Routing and authority

- AI 에이전트 시스템 전체의 목표·역할·권한·정보·기억·운영·메타 개선 설계/검토는 [ai-agent-system-design](../ai-agent-system-design/SKILL.md)을 사용한다. 피드백·저량/유량·지연 등 집중 동학 분석과 다른 복합 시스템 동학은 [ai-agent-system-design의 동학 심화](../ai-agent-system-design/references/systems-thinking-workflow.md)로 연결한다.
- Use this skill for a consequential design choice, technology comparison, component boundary, ADR, or general design evaluation. Use `system-design` for the broader requirements-to-operations blueprint; return here for individual decisions within it.
- `data-system-designer` owns data-intensive design, transactions, consistency, storage, streams, migrations and data invariants; `data-system-reviewer` owns their review. Route the relevant portion there without duplicating its procedure.
- `root-cause-solution` owns intervention design after an evidenced root cause. Unresolved causes go to `systematic-debugging`; unresolved product scope goes to `requirement-clarifier`.
- Read the user's direct artifact, applicable accepted requirements and `User Intent.md` when present, and only relevant implementation/tests. Distinguish constraints from assumptions. Stop and report material contract conflicts.
- This is read-only analysis and proposal work. Do not change source, tests, configuration, settings, plugins, tickets or deployed systems. Return the design in the conversation; save a design artifact only when requested or already authorized. Proposed action items and an accepted ADR do not authorize implementation. Obtain explicit implementation approval through the repository workflow.

For substantive ADRs, design evaluations and requested requirement architecture documents, Codex Root directly dispatches the read-only `Architecture Agent` (`architecture-agent`) during design, before implementation. Give it the decision, constraints and source paths for ownership, interface and dependency analysis. Weigh its evidence in the proposal. Reuse advice across skills for the same decision and inputs. Keep Neon, systems dynamics and independent reviews distinct. Host-only excludes external calls. For explicit solo work or unavailable delegation, analyze locally and disclose the limitation.

## Working mode

**Default: Neon companion.** Root owns the analysis and synthesis. With a host-only override, do the work within the host and label self-review honestly.

**Explicit multi-model:** use [multi-model-consultation](../multi-model-consultation/SKILL.md), which owns participant/model discovery, user-selected counts and budgets, independent collection, CLI safety and failure handling. Codex Root retains this skill’s decision authority and synthesizes evidence, tradeoffs and dissent without voting.

## Workflow

1. Choose `create ADR`, `evaluate design` or `requirement architecture document` (its own section below). State the decision question, user outcome, non-goals, deciders and status. A new recommendation remains **Proposed** until the authorized decider accepts it; do not infer acceptance from model agreement.
2. Establish decision drivers: functional requirements, latency/availability/scale targets, security, compatibility, delivery time, team familiarity, operating burden and cost. Mark unknowns; ask only questions whose answers materially change the decision. Do not invent numeric requirements.
3. Inspect current architecture and prior ADRs if relevant and accessible. Cite file paths/sections and distinguish observed facts, estimates and hypotheses. Missing connectors are optional context gaps, not permission to invent prior decisions or install tools.
4. Compare plausible options, including keeping the current design when viable. For each, explain complexity, cost, scalability, familiarity, migration/reversibility, failure behavior and maintenance consequences against the same drivers. Avoid an ornamental alternatives list or a preferred option given weaker scrutiny.
5. Trace the selected option through a concrete normal path and its most consequential failure/recovery path. Identify ownership, trust and dependency boundaries; route state invariants to `data-system-*` where applicable.
6. With outside input, collect blind opinions before sharing a draft or another opinion. Resolve contradictions with evidence and constraints; retain material dissent and missing proof. With self-review alone, challenge the strongest alternative yourself and label this as self-review.
7. Recommend a decision with causal reasoning, rejected options, consequences, risks, and reversal/revisit triggers. If a missing fact controls the choice, make the recommendation conditional and name the needed experiment or decision.

## Requirement architecture document

Use this mode only when the owner explicitly asks for the design document of a requirement (owner 2026-12-12: written on explicit request, never on the agent's own judgment), before its plan. It exists because every AC can pass while the build goes a direction the owner did not want: the ACs leave open what an agent does versus what code does, whether a new program appears, where blocks sit, and whether a strategy the owner wants to swap can be swapped. The request authorizes saving the file `requirements/<requirement-id>/architecture.md`; it authorizes no implementation.

Read `requirements.md` (with its `Decision trace`), `User Intent.md` and the code the design touches. The file starts with `Status: Proposed` and becomes `Status: Confirmed by owner (<date>)` only on the owner's word. This mode uses the same Neon stage as the rest of the skill, run beside the two reviewers. Write, in this order:

1. **Direction summary (one page, plain Korean, for the owner)**: what gets built in one paragraph; the core scenario of section 2 in 3 to 5 steps and its key properties in their priority order, one line; who does what (agent, code, existing owner's tool, new program); what the owner can change in settings without a code change; what is blocked or gated and the real risk each block stops; the design choices made and the main alternative given up for each; and every open question the owner must settle, from section 4. The owner confirms this page and section 2; the rest serves the plan.
2. **Core scenarios and key properties** (before any structure, so the owner checks the use and what must hold first):
   - **Scenarios**: the end-to-end flow the owner or an agent actually goes through to get the outcome, from what starts it to the result they use, with the commands, states and records they see; usually one or two. Add the most consequential failure a person or time causes (a step forgotten, a state left open, an input that thins out over weeks) and what shows it. When the feature is one run from start to end, write that one flow here and no second one in section 3.
   - **Key properties**: the 3 to 5 properties this design must keep, drawn from the owner's words, the `Decision trace` and the Hard Gates of `requirements.md` (for example point-in-time correctness, experimental validity, operating parity, production isolation, restart safety). There is no fixed list: leave out a property nothing in this requirement threatens. For each, one table row: what it means here, what in the design keeps it, which Hard Gate or AC checks it (cite the ID, do not restate the check), and what it deliberately does not guarantee. Under the table, the order when two collide, marking which order the owner set and which is a Root default. These are the invariants of `.claude/rules/document_creation_rules.md`.
3. **Structure**: components, the internal flow of one normal run and of the most consequential technical failure, the boundaries between them, and where lasting state lives and who writes it.
4. **Design choices**: each open choice the ACs left, the options compared on the key properties of section 2 (and cost where it differs), the pick and what would reverse it. Sort each with the four questions of CLAUDE.md ROOT-01F; choices the owner must settle are listed as questions, not picked.
5. **What the plan inherits**: the constraints the plan must keep, assumptions about the code not yet checked, and choices left to the plan. Work breakdown stays in `plan.md`.

Have two reviewers read the draft, in parallel and independently of each other, before showing it to the owner:

- `architecture-fit-reviewer`: direction against the owner's words and this repository's design rules.
- `thinking-in-systems-reviewer`: parts that each pass while the whole misses the goal, delays and bottlenecks, over-control.

Add `scenario-recovery-observability-reviewer` and `scenario-path-separation-reviewer` only when state transitions and recovery dominate the design (an order path, a multi-step job that can stop halfway); they look for missing paths and so pull toward more guards. Handle findings with ROOT-01F: a finding that adds a gate, switch or block goes to the owner like one that removes one. Report which reviewers ran and which did not, with the reason.

## Output

Scale detail to the decision. For an ADR use:

```markdown
# ADR-[existing sequence or TBD]: [Title]
Status: Proposed | Accepted | Deprecated | Superseded
Date: [date]
Deciders: [authorized people/roles or unknown]
Mode: Neon companion | host-only | explicit multi-model [participants and identity evidence]

## Context and constraints
[Outcome, accepted sources, non-goals, measured facts and labelled assumptions]
## Decision
[Recommendation and conditions; acceptance authority/status]
## Options considered
[Comparable complexity, cost, scale, familiarity, migration and risk assessments]
## Trade-off analysis
[Why the recommendation meets the drivers; evidence, strongest objection and dissent]
## Consequences
[What becomes easier/harder, failure/recovery, reversibility, revisit triggers]
## Action items
[Proposed validation and implementation steps, owners/open questions; approval still required]
```

For evaluation, lead with findings ordered by consequence: violated driver, cited evidence, concrete failure scenario, recommendation and validation needed. Finish with viable alternatives, recommendation and residual uncertainty. Report actual consultation attempts/failures and unexecuted validation plainly.

## Anti-patterns

- Choosing by popularity, majority vote, model prestige or ungrounded numeric scoring.
- Claiming measurements or live provider behavior from documentation, CLI help or model prose.
- Treating design completion as implementation readiness or approval.
- Pulling in a full requirements/implementation process for a bounded ADR.

## Verification resource

The shared [semantic scenarios](../multi-model-consultation/tests/scenarios.md) cover these design skills and general consultation. The shared skill owns CLI protocol and tests; static checks do not prove reasoning quality or live model instruction following.
