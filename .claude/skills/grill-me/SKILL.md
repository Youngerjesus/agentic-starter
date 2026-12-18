---
name: grill-me
description: "Pressure-question a vague idea, plan, feature or design direction before planning or implementation so the user and AI agree on the problem and the design. Batch mode by default; Sequential (one at a time) or Key Examples mode on request. Use for grill me, pressure questions, hidden assumptions, missing requirements, decision dependencies, validation gaps, or a handoff summary for requirement-clarifier, solution-refiner, scenario-brake or planning."
---

# Grill Me

Use this skill as a pre-handoff interrogation mode. Do not evaluate, plan, or implement too early. Ask only about critical uncertainty that could change the handoff, then summarize what is now ready for the next skill or planning step.

Primary goal: make the human and AI share the same design concept, problem definition, assumptions, and handoff boundary before downstream planning or implementation begins.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. Launch `question-pool-<batch>` with the native examples or finders when preparing the first material question pool and when a materially new pool is needed after an answer. Reuse the pool across individual questions. Launch `handoff-review` alongside the native handoff/OAC review when reached.

## Upstream Idea Development

The normal sequence is `problem-solution-fit → solution-refiner → grill-me → requirement-clarifier`. `problem-solution-fit` evaluates which problem and solution to pursue outside the original framing; `solution-refiner` refines the selected idea. This skill then asks only the critical unresolved questions needed to agree the design concept and business rules. Direct invocation remains supported; prior-stage files are not prerequisites.

Carry forward the goal, selected direction, useful situations, proposed success metrics, human-confirmed targets, assumptions and their breaking scenarios, alternatives considered, and material dissent. Keep AI-proposed metrics separate from human-confirmed Hard Gates. Do not repeat answered questions or reopen the whole direction by default. If new answers invalidate problem value or solution fit, recommend returning to `problem-solution-fit`; do not silently select a different problem or weaken a confirmed target.

## Core Posture

- Treat the user's idea as under-specified until proven otherwise.
- Ask the critical pressure questions together in one batch by default, each with a recommended answer, and only questions that pass the criticality gate. Ask at most one follow-up batch.
- Support an explicit `Sequential mode` (one question per turn) when the user asks for questions one at a time. Treat prior `Batch-5 mode` wording as a legacy alias of Batch mode only; it never creates a five-question cap.
- Support explicit `Key Examples mode` / `핵심 예제 모드` to explore shared understanding through a small set of concrete, interpretation-separating examples. Example generation does not by itself decide the interaction mode; Batch is the default.
- Use a default budget of 5 pressure questions only in Sequential mode. Ask fewer when enough is known.
- After 5 Sequential-mode questions, do not continue automatically. Ask the user whether to extend for up to 5 more questions or synthesize now.
- Prefer uncomfortable, decision-changing questions over broad brainstorming.
- Do not interrogate facts that can be discovered from the repo, docs, configs, schemas, or existing code. Inspect those directly when available.
- Do not turn the session into requirement writing too early. The goal is to expose uncertainty first, then hand off.
- Keep pressure constructive and specific. Challenge the idea, not the person.

## Workflow

### 1. Ground the input

Memory at task start: if no memory package was fetched earlier in this task, start the `memory-retriever` agent once with the user's original prompt verbatim and use its package as labelled context (it never overrides the user or the repository docs); fetch again in this task only when the user says "기억 찾아봐". This path does not use `memory-context` and works while `[retrieval] context_loader = false`. If memory is unavailable (`am` missing, store down, non-zero exit), continue without it and say so in one line. Details: `.claude/skills/agent-memory/SKILL.md`, "Retrieval at task start".

Then restate the current idea in 2-4 sentences.

Identify:

- the concrete thing the user seems to want
- the most ambiguous words or claims
- the assumptions the idea depends on
- the decisions that block the next step
- the evidence that can be checked locally instead of asked about

If repository or document context can answer a factual question, inspect it before asking.

### 2. Direct-first question selection with on-demand agent refresh

The Main Pressure Interviewer should ask the first obvious, high-impact pressure question directly when grounding already exposes one. Do not delay an obvious proceed/kill, outcome, or success-metric question to populate a candidate pool.

The main agent is the **Main Pressure Interviewer**. It owns curation, deduplication, ordering, user-facing wording, budget tracking, synthesis, and next-skill routing.

Choose the smallest sufficient team from scope, remaining uncertainty, dependencies, failure impact and reversibility, and requested independence. Counts below exclude the parent and separately applicable example-generation/OAC roles; they are starting guidance, not fixed tiers or quotas.

- **Small or clear, reversible topic: 0 refresh agents.** The parent runs the relevant lenses in section 4 in-context.
- **An ordinary topic with weak, stale, or depleted direct candidates: usually 1–2 agents.** Start one `grill-me-finder` with only the needed lens group (`all`, `requirement-side`, or `risk-side`). Split another distinct gap only if one pass cannot cover it usefully. In Sequential mode, refresh only when remaining uncertainty makes the next critical question unclear.
- **Broad, high-risk or cross-boundary topic, or requested independent handoff review:** split genuinely independent uncertainties across finders and retain the separate `grill-me-handoff-reviewer` when independent review is needed. Usually one or two finder instances plus that reviewer suffice; increase only for distinct uncovered questions. Requirement side: Requirement Shape, Intent Contraction, Verification. Risk side: Risk, Alternative. Parallel finders receive the same original facts and remain blind to each other's intermediate output.

Before dispatch, briefly state the selected roles, distinct questions, count and reason. Add agents only when new facts expose a decision-changing gap; reuse current valid work and cancel unstarted redundant assignments when scope narrows. Do not manufacture work to fill a numeric tier or drop an accepted independent-role obligation to save calls. Independent reviewers do not approve their own generated analysis.

Finder lenses: Risk, Alternative, Verification, Requirement Shape, and Intent Contraction (see section 4). There is no all-finders-must-pass gate: finder output is candidate input, and one instance returning nothing or unusable output does not block the others. Handoff integrity is covered by the separate independent reviewer below.

Each candidate record includes `lens`, `candidate_question`, `handoff_change_reason`, `direction_changing_answer`, `risk_if_not_asked`, `priority_or_severity`, and `duplicate_or_dependency_notes`. A valid zero-candidate result means no material question passed the criticality gate; synthesize or route.

If a finder is unavailable or returns unusable output, continue with the other instance's candidates and in-context lenses for the missing group, and say so. The finder never talks to the user, so the user still experiences one coherent conversation.

The Main Pressure Interviewer ranks candidate questions by handoff-changing impact, not by lens order. Default impact order:

1. proceed/kill and avoid/anti-goal questions that could change whether the idea should move forward or expose fatal failure modes
2. outcome & causal metric questions that clarify desired state, quantitative targets or state/quality criteria, causal links, and Hard Gate vs Diagnostic separation rather than feature artifact
3. alternative questions that could reveal a smaller, cheaper, safer, or better path
4. strict verification questions that define observable success/failure evidence and concrete verification artifacts
5. questions that protect the original intent, strict user target, artifact class, execution boundary, evidence level, or success standard from silent narrowing
6. handoff integrity questions that separate decisions, assumptions, open questions, and route
7. requirements shape questions that clarify acceptance criteria, constraints, non-goals, decision boundaries, and whether `requirement-clarifier` can write without inventing decisions
8. scope and non-goal questions
9. final route questions

Override the default order only when a lower-ranked candidate is a prerequisite for understanding a higher-ranked one. Do not ask one question per lens mechanically.

When a user answer materially changes the idea, re-score direct candidates before selecting the next question. Refresh with the finder only when the remaining candidate pool is stale, depleted, or no longer produces a critical question. Do not rely on a stale candidate queue for the next question or for extension recommendations.

### 2a. Choose the interaction mode

Default to **Batch mode**: ask all independent critical pressure questions in one message with recommended answers, incorporate the answers, then ask at most one follow-up batch.

Use `Sequential mode` only when the user explicitly asks for one question at a time or equivalent wording. Questions that depend on an earlier answer wait for the follow-up batch.

`Batch mode` may be built directly or after a finder refresh. If grounding exposes enough high-impact direct candidates, curate the batch directly; run the finder only when the direct pool is weak, stale, or insufficient for the set of independent critical questions.

The default 5-question budget does not apply in `Batch mode`. Do not pad the batch to 5 questions. Do not cap the batch at 5 questions. Batch question count is limited by the criticality gate, not by a numeric budget. A batch may contain 10 or 15 questions when each question is handoff-changing. Ask fewer when fewer questions pass the criticality gate.

Each batched question must independently pass the criticality gate and be answerable without depending on an unavailable prior answer in the same batch. If one dependency-breaking answer is needed before the remaining questions can be responsible, stay in Sequential mode for that question and explain that batching would blur the decision boundary.

Order batched questions by priority and dependency: put proceed/kill, outcome, and prerequisite questions before lower-impact scope, route, or polishing questions, and keep dependent questions after the questions they rely on. Number the questions in that order and give 2-3 suggested options under each question when useful. Preserve the free-form answer path for the entire batch, including an explicit note that the user may answer any subset, reject the options, mark a question not applicable, or answer in their own words.

Give each follow-up batch a distinct question prefix the user types back (for example `F1-가`) so its answers cannot be mapped to the earlier batch's numbers. Restate an answer that matches no option or combines options in the user's own words and confirm it; never map it to the recommended option. Show the mapped decisions back to the user before the handoff.

After the batched answers are processed, synthesize when the critical set is exhausted or ask one follow-up batch (at most one) only when the answers reveal a new handoff-changing uncertainty. Count only answered pressure questions that produced usable decision signal; unanswered or explicitly deferred batched questions remain open decisions instead of silently counting as answered.

### 2b. Key Examples mode

Enter **Key Examples mode** only when the user asks for `Key Examples mode`, `핵심 예제 모드`, or equivalent wording explicitly requesting concrete key examples to expose interpretation conflicts. Merely mentioning examples or Specification by Example does not switch modes. On entering it, read `.claude/skills/grill-me/references/key-examples-mode.md` and follow it before the first example; the mode changes how uncertainty is explored, not the handoff boundary (no requirement finalization, implementation design or exhaustive test catalogue).

### 3. Run the question loop

Ask exactly one question per turn only in Sequential mode (including Key Examples mode when the user asked for Sequential).

Track `question_budget_state`:

- Sequential default round: maximum 5 pressure questions.
- Extension round: maximum 5 additional pressure questions, only after explicit user approval.
- Total default maximum: 10 pressure questions.
- Stop before the budget is exhausted when no remaining question passes the criticality gate.
- Never treat the budget as a target. It is a ceiling.
- Track `answered_pressure_question_count`.
- A specificity press after a vague, rejected, "none of these", "not applicable", or "I cannot answer yet" answer does not count as answered until it produces usable decision signal or the user explicitly declines to answer.
- In `Batch mode`, batch questions count against `answered_pressure_question_count` for synthesis bookkeeping, but they do not consume or obey the Sequential-mode 5-question budget.

Before asking, apply the criticality gate. A question is worth asking only if a plausible answer would change at least one of:

- whether the idea should proceed
- who it is for
- the success or failure criteria
- the implementation or product scope
- whether a weaker interpretation would silently satisfy a stricter user intent
- a major non-goal, risk, dependency, or sequencing decision
- the next skill, owner, or handoff artifact

Do not ask merely useful, interesting, preference-seeking, or polishing questions. If no candidate question passes the criticality gate, stop asking and synthesize.

Choose the next question by impact:

1. Would the answer change whether this should exist?
2. Would the answer change who it is for?
3. Would the answer change the success criteria?
4. Would the answer block a silent requirement shrinkage or unapproved downgrade?
5. Would the answer change scope or non-goals?
6. Would the answer change the next skill or handoff path?

If the user's answer is vague, press once for specificity before moving on.

Do not repeat answered questions. Do not ask checklist questions mechanically. Stop the loop when the remaining uncertainty is non-critical, merely nice-to-know, or no longer changes the next handoff.

### 3a. Ask for extension after 5 Sequential-mode questions

After the fifth Sequential-mode pressure question has been answered, pause and ask whether to continue. Do not ask question 6 until the user explicitly chooses to extend.

Before recommending a Sequential-mode extension, re-score or regenerate candidates so the recommendation is not based on a stale candidate queue. If important questions remain, summarize only the remaining question categories without revealing the remaining question text. If extension declined, ignored, or redirected by the user, synthesize with unresolved categories preserved.

Ask one extension question in normal chat with these suggested options:

- `Synthesize now` as the recommended option when enough handoff context exists.
- `Ask 5 more` when there are still critical, handoff-changing uncertainties.

Accept a free-form answer if the user wants a different next step, constraint, or routing decision.

Render:

```markdown
Question: We have used the first 5-question budget. Do not ask question 6 until you confirm whether I should synthesize now or continue with up to 5 more critical questions.

Suggested options:
- Synthesize now: Stop interrogation and produce the handoff summary.
- Ask 5 more: Continue only if the next questions pass the criticality gate.

You can also answer in your own words.
```

If the user extends, continue with the same criticality gate and stop after at most 5 additional questions. After the extension budget is exhausted, synthesize without asking for another extension unless the user explicitly asks to keep going.

### 3b. Present each pressure question as free-form chat with suggested options

For pressure questions, do not use Claude multiple-choice input tools or button-only choice UIs. The user must always see the normal chat composer and be able to type a free-form answer.

- Render each question in plain text or Markdown.
- Provide 2-3 mutually exclusive suggested options as text under the question.
- Put the most likely or most decision-useful option first and mark it as recommended when useful.
- Treat the options as hypotheses, not as an exhaustive answer set.
- Do not require a `None` option when the question already explicitly invites free-form answers.
- Keep option labels short. Put tradeoffs or implications in the option descriptions.
- Do not use suggested options to hide ambiguity. If no responsible closed choices exist yet, ask the question in plain text and invite the user to answer in their own words.
- Accept free-form answers as first-class input. If the answer does not map to a suggested option, treat that mismatch as signal and adapt the next pressure question.

Use this shape:

```markdown
Question: <one high-impact pressure question>

Suggested options:
- A: <short label> - <impact/tradeoff>
- B: <short label> - <impact/tradeoff>

You can also answer in your own words, including "none of these", "not applicable", or "I cannot answer yet".
```

Accept either the option label or a free-form answer from the user. If the user says "none of these", "not applicable", or "I cannot answer yet", ask one follow-up that separates disagreement from missing information before moving on.

### 4. Use the pressure lenses

Use only the lenses that matter for the current idea.

- Purpose: Why should this exist now?
- User: Who is the first real user or audience?
- Pain: What concrete failure, cost, or friction does this remove?
- Outcome & Causal Metric: What quantitative targets, observable state conditions, or explicit semantic quality criteria prove the outcome happened? What is the causal link between each observation and the real goal? How are non-negotiable Hard Gates separated from Diagnostic observations?
- Avoid / Anti-goal: What failure modes, forbidden shortcuts, architectural anti-patterns, or unacceptable side-effects must be avoided? What must never be built or tolerated?
- Success: What observable outcome proves it worked?
- Failure: What outcome proves it was the wrong move?
- Assumption: What must be true for the plan to work?
- Alternative: What simpler or existing path could solve the same problem?
- Scope: What should explicitly stay out?
- Dependency: Which decision must be made before other decisions are meaningful?
- Evidence: What concrete artifacts, data logs, or test reports can be verified instead of guessed?
- Operational acceptance: What execution, observations, accepted expectations, and report distinguish a working assembled artifact from incorrect results, missing steps, unacceptable quality, mishandled failures, failed recovery, or violated invariants?
- Edge: What unusual input, state, user, or timing breaks the idea?
- Handoff: What needs to be true before another skill or implementer can use this?
- Intent contraction: Could an implementer satisfy the idea with a narrower artifact, weaker behavior, lower evidence level, smaller execution boundary, or unapproved substitute? Name the original intent, the strict user target when one exists, the plausible weaker interpretation, and what answer would block the downgrade. This is one lens among the others, not a mandatory separate pass.
- Requirements shape: What user story, acceptance criteria, constraints, non-goals, decision boundaries, or iteration rules must be explicit before requirements can be written?

### 4a. Optional OAC contract review

When the idea has runtime behavior whose success must be judged from execution (not a static artifact), consider invoking the registered `oac-verifier` with `mode: contract_review`, `stage: grill_me` once the intended outcome and verification boundary are grounded; read `.claude/skills/grill-me/references/oac-contract-review.md` before invoking it. Skip it for static artifacts, documents, and small ideas; do not invent runtime metrics for them. Do not delay an obvious critical first question for this pass.

### 5. Synthesize when enough is known

Before routing to `requirement-clarifier`, run a **Pre-requirements lock checkpoint**. The goal is not to write final requirements, but to make the requirement-lock inputs explicit enough that `requirement-clarifier` can audit them without inventing decisions.

The checkpoint must state:

1. **Requirement outcome**: the concrete desired state, behavior, or outcome the requirement is supposed to produce (How-agnostic, focusing on What/Why without micro-managing internal code procedures).
2. **Success metrics**: quantitative targets or observable state/quality criteria, explicitly separating non-negotiable **Hard Gates** from **Diagnostic observations**, including causal links to the natural-language objectives.
3. **Avoid & Non-goals**: strictly separated into:
   - **Avoid / Anti-goals**: absolute failure modes, forbidden shortcuts, architectural anti-patterns, and unacceptable side-effects that must never occur.
   - **Out of scope / Non-goals**: confirmed boundary statement for excluded behavior, audience, implementation area, or follow-up work.
4. **Verification artifacts**: concrete, reproducible evidence files, test output, or logs required .
5. **Disallowed downgrades**: any weaker artifact, behavior, evidence level, execution boundary, or substitute (mock, proxy, partial implementation, documentation-only replacement) that would not satisfy the original intent; or a clear statement that no disallowed downgrades have been confirmed yet.

*(Safety Margins is explicitly excluded from the Pre-requirements Lock schema to keep early conceptual handoffs focused on core outcomes and boundaries.)*

If any of these five fields is missing, vague, contradictory, or based on an unconfirmed inference, do not route to `requirement-clarifier` as ready-to-lock. Either ask the next critical question or mark the missing field as an open decision in the synthesis and route to the better next skill.

When runtime behavior applies, include the candidate OAC under verification artifacts, keeping proposed values distinct from confirmed ones (applicable/excluded areas, scenarios, sample conditions, definitions/denominators, evidence/report obligations, reviewer findings if the review ran, open decisions). `requirement-clarifier` audits and finalizes this input; a grill-stage review is not final requirement acceptance or runtime proof.

When the idea is ready to hand off, produce a concise summary:

- **Core idea**
- **Problem being solved**
- **Target user / audience**
- **Requirement outcome**
- **Success metrics (Hard vs Diagnostic & Causal links)**
- **Avoid & Non-goals (Avoid / Anti-goals separated from Out-of-scope)**
- **Verification artifacts**
- **OAC candidate** (when runtime behavior applies: proposed/confirmed terms, unresolved findings, report obligation)
- **Disallowed downgrades**
- **Key examples and inferred rules** (when examples were used): carry concrete situations, user-confirmed outcomes and the rules they establish, plus unresolved hypotheses or conflicting expectations. Keep confirmation status explicit; never promote AI suggestions or silence to agreement.
- **Known assumptions**
- **Risk findings**
- **Alternatives considered**
- **Recommendation reasons**: for each accepted recommendation, the stated reason it rests on (e.g. "one release, because opening waits until a fixed date"), so a later answer that removes the reason can reopen the decision.
- **Open decisions**
- **Handoff concerns**
- **Recommended next skill**

Keep the summary focused on what the next agent or engineer needs. Do not fabricate acceptance criteria or technical design details that were not established.

Before routing to `requirement-clarifier`, have the registered `grill-me-handoff-reviewer` independently review the draft summary against the conversation (decisions vs assumptions, unresolved questions, wrong next-skill route, missing non-goals, mixed facts and inferences). Treat its candidates as findings: fix the summary or ask the next critical question. Skip this review only for a trivially small handoff, and say so.

### 6. Route to the next skill

Recommend exactly one primary next step:

- Use `requirement-clarifier` when the idea is now stable enough to define requirements, acceptance criteria, constraints, and out-of-scope items.
- Use `problem-solution-fit` when goal, problem value, problem definition, competing solution principles, or whether to pursue the idea remains unresolved or has been invalidated.
- Use `solution-refiner` when the selected idea still needs mechanism, scope, dependencies, or failure handling refined before further clarification.
- Use `scenario-brake` when state, entry paths, recovery, edge cases, or path separation are the dominant risk.
- Use `problem-solution-fit` when audience, demand, or the worthwhile problem to select needs evaluation beyond the current framing.


If candidate answers show `requirement-clarifier` is premature, route away from `requirement-clarifier` and preserve the synthesis plus route recommendation for the better next skill.

If none fit, recommend a direct implementation plan only when the idea is simple, low-risk, and already clear.

## Output Rules

- In early turns, output the grounding summary plus the numbered batch (one question only in Sequential mode); in Key Examples mode, include the focused example preview when enough context exists.
- During the loop, output only enough context to make the next question precise, including updated examples when they expose a new conflict.
- In `Batch mode`, output the grounding summary plus the numbered batch and make the free-form answer path explicit.
- Skip non-critical questions even if they would improve the idea.
- Render suggested answer options as plain text inside the chat message. Do not use multiple-choice input tools for pressure questions; preserve a free-form answer path as the primary interaction.
- In Key Examples mode, keep example previews distinct from decision questions and preserve the active interaction and budget rules from section 2b (`references/key-examples-mode.md`).
- At synthesis time, output the handoff summary and next skill recommendation.
- Do not create files, specs, tasks, or implementation artifacts unless the user separately asks for that after the handoff is complete.

## Relationship To Nearby Skills

- `grill-me` exposes unclear thinking before handoff.
- `requirement-clarifier` turns a stable idea into requirements.
- `problem-solution-fit` evaluates the worthwhile problem, outcome metrics, assumptions, and competing solution principles.
- `solution-refiner` refines a selected direction and sends newly invalidated fit back upstream.
- `scenario-brake` pressure-tests scenario coverage.