---
name: requirement-clarifier
description: "Turn an ambiguous idea, a grill-me synthesis or a vague ask into a requirements/{requirement-id}/requirements.md contract before planning or implementation. Use when the user asks to clarify requirements, run a deep interview, define acceptance criteria, non-goals, edge cases and verification, or hand a requirements source of truth to planning."
---

# Requirement Clarifier

reference @./references/operational-acceptance-contract.md

Act as the Product Builder. Transform raw ideas, `grill-me` syntheses, deep-interview style answers, or partially formed plans into a clear requirements contract that strictly governs outcomes, boundary constraints, and verifiable evidence (Outcome/Boundary Control) rather than micro-managing code-level procedures.

The normal idea-development sequence is `problem-solution-fit → solution-refiner → grill-me → requirement-clarifier`: evaluate problem and solution fit, refine the selected idea, resolve critical design decisions, then capture accepted requirements. Direct invocation remains supported without mandatory upstream files. Reuse established goals, examples, metric definitions, assumptions, breaking scenarios, and dissent; keep proposed targets distinct from human-confirmed constraints. Upstream recommendations, reviewer agreement, or silence are not user acceptance and cannot establish binding Hard Gates or changed scope.

Do not implement. Do not micro-manage internal code procedures or prescribe rigid step-by-step implementation. Define the What, Why, desired outcome, boundaries (Avoid / Anti-goals vs Non-goals), acceptance criteria (what concrete artifacts and numerical thresholds are produced), Success Metrics Architecture (Hard Gates vs Diagnostic Metrics with causal links and anti-gaming artifacts), verification method, iteration policy when relevant, and handoff route, while protecting the implementing agent's implementation freedom (`Search Freely`).

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. For each material clarification batch, launch `questions-<batch>` with the native question/example agents and merge the candidates before asking the owner. For each post-draft review round launch one xhigh companion with the native reviewer roster on the same frozen draft (`review-1`, then `review-2` if needed). Root writes the questions, draft, and repairs. Draft separate documents concurrently when their inputs and paths are independent. Give each independently reviewed draft its own run directory. Bundle validated findings into one repair pass. Use at most two review rounds, with round 2 limited to changed sections and affected obligations.

## Contract

This skill is ready when it produces a requirement contract with explicit intent, scope, non-goals, acceptance criteria, verification, decision boundaries, residual risk, evidence provenance, and one clear next handoff route. It must not rely on unavailable or ambiguous routing names as if they were installed skills.

The output is:

```text
requirements/<requirement-id>/requirements.md
```

Use a short kebab-case `<requirement-id>` from the feature name unless the user provides one. The root `requirements/` directory is the requirements source read before Plan Mode and implementation planning.

When creating a new generated requirement id, inspect the existing sibling directories under `requirements/` and prefix the id with the next three-digit sequence number, starting at `001`. Use the highest existing leading three-digit numeric prefix plus one, such as `001-login-flow`, `002-login-tests`, then `003-login-docs`. Ignore sibling directories without that prefix when calculating the next number. If the user provides an exact requirement id or path, preserve it as given. Do not renumber existing requirement directories.

Do not create `contracts.md`. If strict executable contracts are needed after requirements stabilize, route to a direct implementation plan unless the user explicitly selects another installed spec tool.

## Workflow

0. Memory at task start: if no memory package was fetched earlier in this task, spawn the `memory-retriever` role once with the user's original prompt verbatim and use its package as labelled context (it never overrides the user or the repository docs); fetch again in this task only when the user says "기억 찾아봐". This path does not use `memory-context` and works while `[retrieval] context_loader = false`. If memory is unavailable (`am` missing, store down, non-zero exit), continue without it and say so in one line. Details: `.codex/skills/agent-memory/SKILL.md`, "Retrieval at task start".
1. Run preflight context intake before asking factual questions.
1a. Run the Goal Step-Back once: ask whether a different mechanism would serve the owner's ultimate goal better than the requested one (section 1a).
1b. On direct entry without answered `grill-me` key examples, invoke `grill-me-example-generator` first and open the first question batch with its key examples (section 1b).
2. Audit requirement readiness against the required fields and depth gate.
3. Ask one high-impact clarification question at a time until remaining uncertainty no longer changes scope, verification, safety, or handoff.
4. Run an alignment check against repo evidence, product direction, and avoid conditions; apply the Whole-Artifact Domain Behavioral Lens and Operational Acceptance Contract (OAC) when defining verification.
5. Play back the requirement before finalization when enough context exists.
6. Satisfy all core Review Obligations (R1–R7) using dependency-driven review execution and the 3-Way Finding Action Protocol (`FIX | ASK ARBITER | ASK USER`), applying the requirement quality gate, requirement-stress-questioner subagent pass, AC specificity reviewer gate, implementation expansion risk reviewer gate, requirement adversary reviewer gate (adversarial invariant & property-based attack gate), requirement shortcut substitution reviewer gate (intent-to-mechanism fidelity & shortcut resistance gate), dedicated OAC Verifier contract review, the adaptive review assignment, post-draft reviewer policy, and reviewer provenance recording.
7. Finalize `requirements/<requirement-id>/requirements.md` with compact front matter and persist all review state in the sibling `review-state.yml`.
8. After persisted `Ready` + `SHIP`, run the Post-SHIP Constraint Cost Advisory before the final handoff; its terminal result is visible but non-blocking.

## Session Provenance

Plan Mode must not automatically include, cite, or link a previously created `requirements/<requirement-id>/requirements.md` just because it exists on disk.

Only include a requirements document in the final Codex plan when it was created or updated in the current requirement-clarifier session, or when the user explicitly asks to reuse that exact existing document. Treat session provenance as runtime context, not durable `requirements.md` front matter; stale historical `current-session` labels are misleading. If current-session provenance is unavailable, do not present older requirements documents as product source-of-truth or required read-before-implementation artifacts in the Plan.

## Depth

Use the smallest depth that can produce a usable requirements contract.

- **Quick**: Narrow feature or already grilled idea. Ask up to 3 clarification questions.
- **Standard**: Default. Ask up to 7 clarification questions.
- **Deep**: Broad, high-risk, multi-surface, user-facing, or architecture-shaping work. Ask up to 12 clarification questions.

The question budget is a ceiling, not a target. Stop asking when remaining uncertainty would not change requirements, handoff route, or implementation safety.

## Deep-Interview Gates

When the user asks for a deep interview, wants to avoid assumptions, or the input is broad enough that Plan Mode would otherwise invent product decisions, run the clarification loop as a deep-interview gate before finalizing requirements.

Use the same depth labels, but add a readiness target:

- **Quick**: target ambiguity `<= 0.30`.
- **Standard**: target ambiguity `<= 0.20`.
- **Deep**: target ambiguity `<= 0.15`.

Ambiguity is a practical planning-risk score, not a mathematical proof. The named readiness gates below are authoritative; the numeric score is an advisory summary of unresolved readiness gaps. Do not block or unblock a requirement from the number alone.

Score from named gaps:

- Start from `0.00`.
- Add `0.05` for each required readiness field that is explicit but not yet testable.
- Add `0.10` for each required readiness field that is missing, contradictory, or based on an unconfirmed decision-bearing inference.
- Add `0.10` when brownfield context was needed but relevant code, docs, UI, or contracts were not inspected.
- Cap the score at `1.00`.

Re-score after material answers using the required fields from the readiness audit:

- Intent / desired outcome
- Target user and user story
- Scope and non-goals
- Constraints and avoid conditions
- Success, failure, and verification signals
- Edge cases and iteration policy
- Decision boundaries
- Brownfield context when existing code, docs, UI, or contracts are involved

Do not finalize merely because the numeric target is met. These readiness gates are mandatory:

- `Out of Scope / Avoid` must be explicit.
- `Decision Boundaries` must separate what the agent may decide from what the user must confirm, using the Owner Approval Test.
- At least one pressure pass must revisit an earlier answer through evidence, assumption, tradeoff, iteration, or boundary pressure unless the request is narrow, explicit, and low-risk.
- A closure audit must find that another question would not materially change requirements, verification, safety, or handoff route.

If the user asks to proceed while ambiguity remains above target, preserve the residual risk in the requirements document and mark the readiness status as `Risky but usable` or `Blocked` depending on whether planning can proceed safely.

## 1. Preflight Context Intake

Before asking the user, inspect available local context when it can answer factual questions:

- Existing requirements, PRDs, specs, tickets, docs, README files, `DESIGN.md`, plans, and issue notes.
- Relevant code, routes, components, tests, configs, schemas, API contracts, screenshots, or existing UX patterns.
- Prior `grill-me` synthesis or user-provided interview transcript.
- Requirement-local `User Intent.md` when present or specified: preserved as an authoritative anti-drift input.

Do not ask the user for facts that can be discovered from repository files, docs, configs, schemas, tests, or existing UI. Ask the user only for judgment, intent, priority, tradeoffs, business rules, or unresolved product decisions.

Before spawning drafters or reviewers, copy the `grill-me` handoff and any user notes into `requirements/<requirement-id>/reviews/grill-handoff/` and pass only repository paths, never scratchpad or temporary paths.

Record findings mentally or in the draft as:

- `[from-code][auto-confirmed]`: exact descriptive facts from source evidence.
- `[from-code]`: source-backed inference that may need confirmation.
- `[from-doc]`: facts from repo docs, requirements, specs, or design notes.
- `[from-research]`: externally sourced facts such as API behavior, standards, compatibility, or official guidance.
- `[from-user]`: goals, preferences, decisions, scope, non-goals, acceptance criteria, and business logic.

For `[from-research]`, record source URL or publication identifier, access date, and whether the source is official/primary or secondary. Prefer official sources for APIs, laws, standards, compatibility, pricing, or temporally unstable facts. If evidence is unavailable or incomplete, explicitly mark the item as `insufficient` and document what is missing before advancing readiness.

Treat descriptive facts as context, not user interview rounds. Any decision-bearing interpretation still belongs to the user.

### User Intent Preservation and Direct Reviewer Handoff

When a requirement-local `User Intent.md` is present (or specified):
- Requirement Clarifier preserves it as an authoritative anti-drift input before drafting or updating requirements.
- Hand off `User Intent.md` directly to the requirement reviewer alongside the drafted/updated requirements (`requirements/<requirement-id>/requirements.md`) so the reviewer compares whether requirements narrowed, substituted, or dropped strict targets or non-goals.
- No read receipts, hashes, or proof-of-reading artifacts are required or generated.
- User Intent alone cannot justify expanding mutation scope beyond accepted requirements. If a material conflict between User Intent and subsequent requirements exists, report the conflict to the user rather than silently overriding either document or expanding scope.

## 1a. Goal Step-Back

The owner's requested mechanism is one way to reach their ultimate goal, not the goal itself (ROOT-01A). Before the first clarification batch, check once whether a different mechanism would serve that ultimate goal better, so the owner can choose before acceptance criteria lock the mechanism in.

**When.** After Preflight Context Intake, before the first clarification batch. Run it once per requirement; rerun only when the owner changes the goal or the mechanism.

**Skip** only when one of these holds, and record the reason in one line under `Alternatives Considered`:

- `problem-solution-fit` already compared mechanisms for this request's current goal, mechanism, and constraints in the current task. Reuse its result; if it left an owner choice open (for example a recommended pivot), put that choice as the one step-back question in the first batch.
- The owner explicitly said the mechanism is settled for this request or declined alternatives.
- The mechanism is not a real choice: a bug fix restoring agreed behavior, a wording or rule edit, or a mechanical follow-up of an already accepted requirement.

**How.** Spawn the read-only `problem-solution-fit-solution-explorer` role with `output: clarifier` (its compact clarifier mode). Pass paths, not bodies (ROOT-02A): the owner's original request verbatim, `User Intent.md` when present, `VISION.md`, the memory package, preflight facts including existing capabilities that could already serve the goal, and sibling requirements that pursue the same goal. Quote the ultimate goal in the owner's words when they stated it; otherwise mark the inferred goal as a hypothesis. If the registered role is not exposed in this session, use a separate read-only agent that reads and applies the same instruction file. If no verdict can be obtained, record `step-back unavailable: <reason>` under `Alternatives Considered` and continue the normal clarification loop.

This step is pre-draft analysis, not a review lens: it is not a review round, gets no `review-state.yml` entry, and does not gate `Ready`.

**Using the result.** The output is analysis input, not owner acceptance. When both `ESCALATE_PSF` and `ASK_OWNER` could apply, `ESCALATE_PSF` wins.

- `KEEP_REQUESTED`: record it under `Alternatives Considered` and continue; ask nothing.
- `ASK_OWNER`: put exactly one question at the front of the first clarification batch: the quoted goal, the requested mechanism, the one or two strongest alternatives with their main tradeoff, and a recommendation. It counts toward the depth budget.
- `ESCALATE_PSF`: the alternative changes the goal or the problem itself, not only the mechanism, or the ranking is both uncertain and consequential. Recommend running the full `problem-solution-fit` before continuing instead of deciding inside this skill.

Until the owner chooses, draft against the requested mechanism; never substitute silently (see Intent Preservation). If the owner picks an alternative, record it under `Contract Preservation` as a confirmed interpretation change. If the owner keeps the requested mechanism, record that and do not raise the same alternatives again, including in review rounds.

**Record.** When a verdict was returned, save the raw step-back output verbatim to `requirements/<requirement-id>/reviews/goal-stepback.md`, and fill `Alternatives Considered` in `requirements.md`: ultimate goal (quoted or hypothesis), requested mechanism, alternatives with a one-line tradeoff each, recommendation, and the owner's choice with date (`no owner question` for `KEEP_REQUESTED`). When skipped or unavailable, the reason alone completes the record.

## 1b. Key Examples First

When the requirement does not arrive through `grill-me` with key examples the owner already answered (direct entry), show the owner concrete key examples before the abstract questions: the first clarification batch opens with them. (Owner 2026-12-13: "명시적인 grill me 없이, 바로 requirement clarifier 로 쓰게 되는 경우에 이것만 먼저 불러와서 핵심 예제를 봤으면 좋겠는데")

**Skip** only when the `grill-me` handoff already holds key examples the owner answered for this goal, or the change defines no new acceptance criteria (the `AGENTS.md` ROOT-18AC fast path). Write the reason in one line in `requirements/<requirement-id>/reviews/key-examples.md`.

**How.** After Preflight Context Intake, invoke the read-only `grill-me-example-generator` (default pre-draft mode, not the full `grill-me`), in parallel with the Goal Step-Back. Pass paths, not bodies (ROOT-02A): the owner's original request verbatim, `User Intent.md` when present, the memory package, preflight facts and open questions. Save its raw output verbatim to `requirements/<requirement-id>/reviews/key-examples.md`.

**Using the result.** Root picks 2-4 candidates with grounded facts and outcomes that really differ, and shows them in plain Korean at the top of the first clarification batch, each marked unresolved, with its decision question merged into the batch (deduplicated with the other questions; it counts toward the depth budget). Outcomes stay hypotheses until the owner answers; an answered example becomes a `Decision trace` row and may become an AC example. Ask the generator again only when an answer invalidates the remaining examples. For `no_material_examples` say so in one line and continue; for `blocked_input` fill the missing facts from sources first. If the generator is unavailable, say so and show Root-drafted examples labelled as such.

This step is pre-draft analysis, not a review round; the post-draft check of the same examples is the `key_examples` review below.

## 2. Requirement Readiness Audit

Audit the input before writing final requirements. Required fields:

- User story
- Problem / intent / desired outcome
- Alternatives considered (Goal Step-Back result, or the skip reason)
- Acceptance criteria (what concrete artifacts and numerical thresholds are produced, not code procedures)
- Out of scope / avoid conditions (with distinct `Avoid (Anti-goals)` and `Non-goals (Out of Scope)`)
- Success metrics (`Success Metrics Architecture` table specifying Metric Name, Type [Hard Gate vs Diagnostic], Target Threshold, Causal Link to Objective, and Anti-Gaming & Verification Artifact)
- Failure condition
- Edge cases
- Constraints
- Implementation Scope Boundaries (protecting agent's `Search Freely` implementation discretion while pruning premature process over-specifications)
- Contract preservation and capability gaps
- Verification method, including OAC applicability, operational evidence/report obligations, and dedicated contract review
- Iteration policy
- Decision boundaries
- Recommended next step
- Ambiguity / readiness summary when the deep-interview gate was used

For narrow single-pass work, `Iteration policy` may be explicitly recorded as `Not applicable: single-pass requirement`. For long-running Codex goal handoffs, it must define continuation, stop, escalation, and checkpoint rules.

When the feature includes LLM agents, subagents, reviewer agents, repair agents, worker agents, generated compiler artifacts, or any generated artifact crossing an agent/runtime boundary, the requirement must include an **Artifact Handoff Contract** before it can be marked `Ready`.

The Artifact Handoff Contract must capture at least:

- producer role
- consumer role
- artifact path or path-producing rule
- artifact purpose
- failure classification
- verification method

Treat "agent reads prior conversation context" as insufficient for generated artifact handoff unless the user explicitly accepts that risk in the requirement. Ask or record who reads each artifact before requirements are finalized when the feature includes subagents, reviewer agents, repair agents, worker agents, or generated compiler artifacts.

If the input came from `grill-me`, do not treat that synthesis as final requirements. First run this readiness audit and ask at least one clarification question unless every required field is explicitly answered and testable.

Do not finalize from inferred fields. Mark inference as an assumption or ask a clarification question.

Use this readiness status:

- **Ready**: all required fields are explicit, testable, and non-contradictory.
- **Risky but usable**: minor unresolved questions remain, but planning can proceed if risks are preserved.
- **Blocked**: unresolved questions would materially change scope, success, safety, design direction, or handoff path.

## 3. Clarification Loop

Ask the open questions together in one batch with recommended answers (the question rule in `CLAUDE.md`); ask one at a time only when the user asks for it. Write every question and status line in plain Korean, including short lines written right after reading subagent output in another language.

Each question must be high-impact enough that a plausible answer could change at least one of:

- Whether the feature should proceed
- Who it is for
- The problem or desired outcome
- Acceptance criteria or verification
- Scope, non-goals, avoid conditions, constraints, or edge cases
- Iteration and stop conditions for long-running goal execution
- Decision boundaries
- The next skill or handoff path

Prioritize questions in this order:

1. Intent and problem
2. Target user and user story
3. Success and failure conditions
4. Scope, non-goals, avoid conditions, and constraints
5. Edge cases, verification, and iteration policy
6. Decision boundaries and handoff route

Before offering the user categories, selection criteria or thresholds to choose from, count each one in the real data the feature will read (how many records each category holds now) and show the counts beside the options. Do not offer a category that holds none; say that it holds none and why. (2026-11-21, requirement 019: the owner was offered "크게 맞은 것" as a kind to pick, and the real pool held no such record.)

If an answer is vague, press once for specificity before moving on. If the answer reveals a more important uncertainty, follow that thread instead of mechanically covering every category.

Before finalization, run at least one pressure pass unless the requirement is already explicit and low-risk. Revisit an earlier answer through one of:

- Evidence: "What observable signal proves this?"
- Assumption: "What must be true for this to work?"
- Tradeoff: "What would you reject or defer to keep this bounded?"
- Iteration: "What should the agent keep trying, stop trying, or ask you about during a long-running goal?"
- Boundary: "What may the next agent decide without asking you?"

## 4. Alignment Check

Verify the requirement aligns with the project's North Star:

- Logical, data-driven, and testable
- Clear user value and problem framing
- Clear desired outcome, boundaries, anti-goals (`Avoid (Anti-goals)`), and non-goals (`Non-goals (Out of Scope)`)
- Success Metrics Architecture with explicit causal links defending against Goodhart gaming
- No premature process over-specifications or rigid code procedures constraining agent's `Search Freely` discretion
- No vague success criteria or self-reported checklist verification
- No conflict with discovered repo evidence, existing design contracts, or stated constraints

If a conflict exists, ask the next clarification question or record the conflict under Open Questions. Do not quietly resolve product contradictions for the user.

## Outcome Decomposition Gate

- [RC-01] Propose a bounded split before finalization when multiple outcomes can be accepted, planned, implemented, verified, or rolled back independently, or when one document would force unrelated owners, dependencies, or evidence into one handoff. File length, acceptance-criteria count, and task count alone never force a split.
- [RC-02] Each proposed slice identifies its outcome, scope, dependencies, preserved strict targets, and verification boundary. A split must preserve the complete original intent and may not silently drop or redistribute strict targets.
- [RC-03] Human approval is required before persisting multiple requirements or changing accepted scope. A pending, rejected, returned-for-revision, revised-but-pending, or stale proposal cannot fall through to `Ready`; clarification continues until the human approves the current split or explicitly approves proceeding unsplit.
- [RC-04] An explicitly approved unsplit path records the decision, complexity, and residual handoff risk. A cohesive broad requirement stays together without a split proposal when its outcome and verification boundary are genuinely shared.

## 5. Playback

When enough context exists, play the requirement back before finalization using:

- **User Story**
- **Problem / Intent / Outcome**
- **Acceptance Criteria** (What concrete artifacts & numerical thresholds)
- **Out of Scope / Avoid** (Avoid / Anti-goals vs Non-goals)
- **Success Metrics** (Success Metrics Architecture table)
- **Failure Condition**
- **Edge Cases**
- **Constraints**
- **Implementation Scope Boundaries** (Guardrails & Search Freely discretion)
- **Iteration Policy**
- **Decision Boundaries**
- **Decision trace** (owner's words → behavior → ACs)
- **Verification Method**
- **Readiness Status**
- **Recommended Next Step**

If the playback exposes a blocking gap, ask the next clarification question instead of writing a final document.

## Whole-Artifact Domain Behavioral Lens

Apply this lens to every requirement by considering the completed artifact as a whole in its intended domain, rather than selecting requirements by state, lifecycle, recovery, or termination complexity. Those concerns are possible examples, not applicability conditions.

Ask: **“When the completed artifact runs in a real or realistic domain environment, what observable behaviors, relations, or conditions must hold—or must never occur—for it to serve its intended purpose?”** Look beyond individually passing feature ACs: identify domain properties that expose an assembled artifact whose components pass while its overall behavior fails the purpose.

Record the justified findings compactly within the existing `Verification Method`, linked to the intended outcome and relevant ACs:

- **Domain role and purpose:** What the whole artifact does in the domain, and why the proposed property demonstrates correct operation.
- **Execution scenario:** Initial conditions, inputs, environment, and the meaningful whole-artifact path to exercise. Specify execution scope, any substituted external boundaries, and what the simulation or substitution cannot establish; avoid replacing the behavior under test with a stub, but do not impose a blanket mock prohibition.
- **Observable behavioral invariants:** Required or forbidden behaviors, relations, or conditions, with their domain justification and applicability conditions. Distinguish unconditional invariants from conditional invariants and scenario-specific expected activity; counts or activity thresholds require justified scenario premises. Include valid inactivity when the domain calls for it, so an always-idle artifact cannot pass an activity scenario and legitimate suppression does not fail an inactivity scenario.
- **Observation and verdict:** What will be observed, how satisfaction and violation will be distinguished, and any domain-grounded thresholds or tolerances. Use observations of the assembled artifact rather than self-report or merely repeating component ACs.

For example, a file converter may require the output to preserve the accepted input content and relationships; a UI workflow may require completed user actions to produce the correct persisted state; a background job may require retries to preserve result consistency. Qualifying inputs can justify required activity, while valid rejection or no eligible work can justify inactivity. Derive properties from the accepted domain and scenario rather than copying an example's metrics or thresholds.

If no meaningful whole-artifact behavioral invariant is justified, explain that conclusion briefly in `Verification Method` and retain the appropriate verification; do not invent properties or force runnable behavior onto a static artifact. This lens defines future verification during clarification. It does not execute the completed artifact or claim runtime results. The separate OAC Verifier gate below reviews the applicability and adequacy of that future contract; neither the lens nor OAC requires a new schema, state file, or harness.

## Operational Acceptance Contract and OAC Verifier Gate

Use the one-hop OAC reference for the seven observation areas, three criterion categories, measurement/assessment safeguards, future report contents, and runtime verdict rules. Inspect every requirement for important whole-artifact runtime outcomes, including mixed/static applicability; put the applicable OAC under the existing `Verification Method`. Derive key observations from accepted outcomes and concrete failures they must distinguish. Quantitative metrics, directly inspected state conditions, and explicit semantic quality criteria are valid observation forms; do not force meaning into proxy counts. Link their definitions, Hard Gate/Diagnostic classification, causal justification, and target references to `Success Metrics` instead of maintaining competing criteria.

Define scenario premises, initial state/inputs, environment, actual paths, observation boundaries, relevant duration/workload/samples/units/populations/denominators or assessment criteria, substitutions and limits, expected results, evidence, future report destination/contents, and missing-evidence treatment before implementation. Consider input, process, output, quality, failure, recovery, and invariants; require relevant observations and justify exclusions. Select meaningful process checkpoints rather than every internal step. Each report observation must carry requirement/purpose, accepted expectation, actual result, original evidence, verdict, and limits. Positive Expectation / Negative Invariant / Quality Boundary are a separate axis from Hard Gate / Diagnostic. A Diagnostic result can be non-blocking while observation and reporting remain mandatory. Do not turn example metrics, percentiles, activity or recovery rates into universal gates; previously accepted criteria, samples, execution scope, and reporting duties remain binding.

Once intent, concrete ACs, and the candidate OAC are available, invoke the registered `oac-verifier` (**OAC Verifier**) with `mode: contract_review` and `stage: requirement_clarifier`, before final post-draft readiness. Supply original intent and any `User Intent.md` directly; the current complete draft, ACs, Success Metrics, Verification Method/OAC, confirmed versus proposed terms, source evidence, prior grill-stage OAC review, substitutions/capability limits, open decisions, and intended implementation/verification handoff. The dedicated role reviews applicability and the measurement/report contract; general AC or post-draft approval does not substitute for it.

The role returns `oac_review_status: OAC_SHIP | OAC_FINDINGS | OAC_NOT_APPLICABLE | OAC_BLOCKED_INVALID | OAC_BLOCKED_UNAVAILABLE` and `runtime_verdict: NOT_RUN`. Inspect actual reasoning and requirement-to-observation mappings. `OAC_SHIP` means the applicable contract is adequate; `OAC_NOT_APPLICABLE` requires a justified static/non-runtime conclusion with appropriate checks. Neither accepts unconfirmed user decisions or proves runtime execution. Treat malformed/contradictory output or any early runtime PASS as `OAC_BLOCKED_INVALID`; record actual role/runtime failure as `OAC_BLOCKED_UNAVAILABLE` without a parent or generic-reviewer substitute.

For material findings use `FIX | ASK ARBITER | ASK USER`; a required new target or changed scope remains a user decision. Reuse a current adequate review only while its reasoning still covers the draft. Material changes to metrics, targets, scenarios, exposure/samples, scope, evidence/report obligations, or applicability require a targeted re-review by this dedicated role. Before finalization preserve its current result and findings in an ordinary existing review artifact or retained transcript, and record `reviews.oac_review` with only `status` and `artifact` in the existing `review-state.yml`.

For current-session contracts, applicable runtime OAC requires current `OAC_SHIP` before `Ready`; a reviewed non-runtime contract may use justified `OAC_NOT_APPLICABLE`. Missing applicable review, stale evidence, material findings, blocked/invalid/unavailable review, or an unrun review blocks `Ready`. Dedicated OAC review is distinct from runtime execution: the contract's future execution, observations, expected-versus-observed report and independent OAC runtime review must be carried to the implementation/verification owner as completion obligations. Do not claim runtime verification complete during clarification, and do not weaken accepted metrics or evidence after implementation without explicit user approval.

Existing historical v1/v2 requirement artifacts without an `oac_review` row remain compatible; do not retroactively add or block them. When creating or updating requirements in the current session, inspect applicability and record the invoked dedicated review, including a justified `OAC_NOT_APPLICABLE` result. An explicit row activates narrow status/reference validation without a schema migration. The validator checks mechanics only; independent reviewers inspect whether the row is required and whether its actual current artifact/transcript supports applicability and adequacy. No text-presence check can establish those semantic conclusions.

## Original Intent Preservation

Preserve the user's original intent before applying interpretation, normalization, decomposition, or implementation-oriented wording.

Do not reinterpret the user's request into a narrower, easier, more conventional, more locally convenient, or more agent-friendly version unless the user explicitly approves that change.

Flexible interpretation may clarify ambiguity, but it must not change the requested outcome, requested behavior, artifact class, execution boundary, evidence level, fidelity/completeness expectation, source/reference preservation, or success standard.

If the user's wording is ambiguous, preserve the broader plausible intent, ask a clarification question, or mark the requirement `Blocked`. Do not silently choose the narrower interpretation.

If implementation constraints make the original intent difficult or impossible, record the capability gap and ask the user before substituting a weaker target.

Interpretation may clarify intent, but it must not replace intent.

Proposing alternatives through the Goal Step-Back (section 1a) is not reinterpretation: it asks the owner to choose. Substituting a different mechanism still requires the owner's explicit choice.

## Strict Target And Flexible Clause Priority

When a requirement contains both a strict user target and a flexible interpretation clause, the strict user target is authoritative.

A strict user target includes any explicit requirement about requested behavior, artifact class, execution boundary, evidence level, acceptance threshold, source or reference preservation, parity, fidelity, completeness, user-visible output, non-goals, or disallowed substitutions.

A flexible interpretation clause includes any language that gives the agent discretion, such as adapting style, improving fit, simplifying, modernizing, aligning with local conventions, using judgment, preserving intent, or making reasonable substitutions.

Flexible clauses are secondary constraints only. They may guide execution inside the strict target, but they must not reduce, replace, reinterpret, bypass, or weaken the strict target.

If a flexible clause could plausibly be used to narrow the user's requested outcome, the requirement must do one of the following before it can be marked `Ready`:

- bound the flexible clause to a specific allowed range
- record explicit disallowed uses of the flexible clause
- require a deviation ledger for any intentional difference
- ask the user to choose priority
- mark the requirement `Blocked`

Agent discretion is allowed only inside the user's strict target, never as authority to narrow it.

## Decision Trace

Every decision the owner made (a `User Intent.md` statement, a numbered decision, an answer in the clarification loop) gets one row in the `Decision trace` table under `Contract Preservation`: the owner's words quoted (with the decision id when there is one; an id alone hides a reversal) → the behavior the owner will actually get, in plain words → the ACs, OAC items or constraints that carry it. A decision that nothing carries is written `none` with the reason. A rule the owner did not state gets no row and no owner decision id; it is listed as a `Root default` under `Decision Boundaries`.

Requirements drift from the owner's words in both directions, and mostly after review. Re-read the table against the owner's words, never against the previous draft, twice: before the first review round, and again after the last round's fixes are applied and before `Ready`. For each row look for:

- **Narrowing**: a smaller scope or a weaker target than the words.
- **Reversal**: the AC makes the opposite of the words true (for example, an advisory benchmark becomes a condition for using the feature).
- **Added caution the owner did not ask for**: a new gate, a default-off switch, a sample or observation requirement, or a block.

Then sweep the other way, because added caution has no row: read every AC, OAC sample or observation window, constraint and `Root default` that no row points to, and ask whether it is a gate, default-off switch, sample requirement or block. Anything found in either pass goes through the Owner Approval Test below; it is never kept silently. Show the final table in the completion report so the owner can confirm direction without reading the ACs.

## Owner Approval Test

One test decides who settles a choice. Use it while drafting, when handling a review finding, and when filling `Decision Boundaries`. The owner decides when any answer is yes:

1. **Money and safety**: does it touch live funds, risk limits, secrets or security posture, or something that cannot be undone?
2. **What the owner receives**: does it change the goal, scope or non-goals, ship a feature switched off by default, delay when the feature can be used (a new launch gate, sample or observation requirement), or block trades or actions that were allowed?
3. **What the owner said**: does it depart from a recorded decision, or fill in something the owner did not say as if it were decided?
4. **Cost and forks**: does it add paid calls beyond what was approved, put a new delay or quota dependency on a core path, or make a choice that is costly or impossible to undo later (stored data or its format, an external contract, a migration)? How the code is structured is the agent's.

When every answer is no, the agent decides, marks the choice `Root default` with its reason, and reports it. The value of a threshold kept in settings is the agent's (measure it); whether the threshold exists and what happens when it trips (block, expire, skip) is question 2.

Caution is not free. A finding that asks for a new gate, switch, sample requirement or block is tested exactly like a finding that asks to drop one.

## Requirement Quality Gate

Before a requirement can be accepted as `Ready`, validate the draft against this quality gate. The gate turns a plausible draft into a handoff-ready requirements source of truth by ensuring all 7 Review Obligations (R1–R7) are explicitly satisfied with recorded evidence:

- **R1 (Ambiguity & Hidden Assumptions)**: No unresolved interpretations or unverified brownfield/domain assumptions remain; every assumption is surfaced, validated against code/doc evidence, or labeled as an open question; material stress questions from `requirement-stress-questioner` or self-review are fully resolved or incorporated.
- **R2 (Acceptance-Criteria Specificity)**: Every criterion is pass/fail testable, includes an AC-to-verification mapping, specifies actor, trigger, input, precondition, observable result, state transition, edge cases, and failure paths, and specifies what concrete artifact and threshold is produced rather than prescribing internal code procedures ("어떻게 코드를 짰는가"가 아닌 "어떤 구체적 아티팩트와 수치 임계값인가"). Enforces the 5-pitfall defenses:
  1. Goodhart's Law defense (Causal links to objective & Anti-gaming verification artifacts)
  2. Overfitting defense (Independent evaluation & held-out datasets, rejecting self-reported checklist illusion)
  3. Constraint Explosion defense (Hard Gates vs Diagnostic Metrics separation)
  4. Computational Integrity (Bidirectional Top-Down and Bottom-Up cross-checks)
  5. Safety Margins (conservative constant buffers for volatile/uncertain variables).
  (AC Specificity Reviewer Gate: satisfying the `acceptance-criteria-specificity-reviewer` lens with `AC_SPECIFICITY_SHIP`, and Requirement Adversary Reviewer Gate: satisfying the `requirement-adversary-reviewer` lens with `ADVERSARY_SHIP`).
- **R3 (Intent Preservation & Anti-Narrowing)**: Original user intent and strict targets are preserved without arbitrary agent narrowing, normalization, convenience-driven simplification, or silent substitution. Discretion clauses may never weaken strict user targets. Ambiguous requests must preserve broader plausible intent or mark `Blocked`. When `User Intent.md` is present or specified, Requirement Clarifier preserves it as an authoritative anti-drift input and hands it off directly to requirement reviewers alongside drafted/updated requirements so the reviewer compares whether requirements narrowed, substituted, or dropped strict targets or non-goals. No read receipts, hashes, or proof-of-reading artifacts are required or generated, and User Intent alone cannot justify expanding mutation scope beyond accepted requirements. Preservation runs in both directions: the draft must not add a gate, default-off switch, sample requirement or block the owner did not ask for, and no AC may reverse a recorded decision (see Decision Trace).
- **R4 (Scope Creep & Implementation Expansion)**: Scope boundaries prevent speculative future-proofing, unrequested generalizations, architecture drift, and opportunistic cleanup, while actively **pruning premature process control and over-specifications** to protect the agent's **`Search Freely`** discretion under `Implementation Scope Boundaries` (Implementation Expansion Risk Reviewer Gate: satisfying the `implementation-expansion-risk-reviewer` lens with `EXPANSION_GUARD_SHIP`).
- **R5 (Verification Adequacy)**: Verification plans and evidence levels are objective, feasible, and sufficient to prove actual requirement satisfaction with reproducible commands, concrete immutable artifacts, and independent verification. Enforces bidirectional cross-checks for computational integrity and validates that metric targets causally link to natural language objectives. Reviews the Whole-Artifact Domain Behavioral Lens findings for domain justification, realistic execution scope, observable verdicts, and invariant applicability, or the justified absence of a meaningful behavioral invariant. Includes the dedicated OAC Verifier gate, pre-agreed operational measurement/report obligations, and justified applicability under `Verification Method`. Every source-backed claim appears in `Evidence Reviewed` with source type, location or reference, extracted fact, and confidence.
- **R6 (Unresolved Decision Boundaries)**: Clear division between agent discretion (`Agent may decide`) and user confirmation (`User must confirm`). The Owner Approval Test is the one rule that sorts them.
- **R7 (Intent-to-Mechanism Fidelity & Shortcut Resistance)**: Guarantees that the requirement cannot be satisfied through surrogate tasks, proxy substitutions, search-space collapse (collapsing open exploration into arbitrary preset taxonomies or fixed templates), mechanism substitutions (substituting autonomous LLM reasoning with combinatorial python scripts), precomputation/hard-coding, quantity gaming (counting threshold/lookback variants of the same mechanism as distinct items), capability bypass, or easy-path dominance. Enforces causal lifecycle provenance (conception strictly precedes implementation), semantic diversity invariants, non-substitutable capability boundaries, and anti-gaming counting exclusions (Requirement Shortcut Substitution Reviewer Gate: satisfying the `requirement-shortcut-substitution-reviewer` lens with `SHORTCUT_RESISTANCE_SHIP`).
- **Section completeness & Review state**: Every required section exists, is non-empty, and contains no placeholder text outside `Open Questions` or `Assumptions`. `requirements.md` front matter contains only `requirement_id`, `feature_name`, `updated_at`, `readiness_status`, and `review_state_ref`; `review-state.yml` records every review's structured status and artifact reference.
- **Contract preservation quality**: The requested behavior, execution boundary or artifact class, evidence level, known capability gaps, and allowed or disallowed substitutions are explicit enough that a later agent cannot silently downgrade the work.
- **Escape-hatch quality**: No flexible interpretation clause may weaken a strict user target. Any clause that permits discretion must be bounded, subordinate to strict targets, and paired with explicit downgrade rules (including a deviation ledger when required) when ambiguity could affect scope, fidelity, artifact class, evidence level, execution boundary, source/reference preservation, completeness, or user-visible behavior.
- **Readiness consistency**: `Ready` must not contain decision-bearing open questions; `Risky but usable` must preserve residual risk; `Blocked` must identify the blocking question or evidence gap. Machine-consumed readiness uses only structured statuses from `review-state.yml` or an explicit fallback status, never prose praise or substring matches.

## Review Obligations (R1–R7)

> [!IMPORTANT]
> **No Self-Approval Rule**: A requirement contract cannot reach `Ready` through main-agent self-approval alone. At least one independent subagent-based review pass validating the applicable R1–R7 obligations with structured evidence is strictly mandatory.

Rather than treating review as a rigid, disconnected procedural ceremony, requirement verification is structured around 7 core Review Obligations that must be satisfied with concrete evidence before a requirement can reach `Ready`:

- **R1 (Ambiguity & Hidden Assumptions)**: No unresolved interpretations or unverified brownfield/domain assumptions remain. Every assumption is surfaced, validated against code/doc evidence, or labeled as an open question. Material pressure questions from `requirement-stress-questioner` or self-review are fully incorporated or answered.
- **R2 (Acceptance-Criteria Specificity)**: Every acceptance criterion is pass/fail testable, maps directly to verification methods (`AC-to-verification mapping`), specifies actor, trigger, input, precondition, observable result, state transition, edge cases, and failure paths, and strictly defines **what concrete artifacts and numerical thresholds are produced rather than prescribing internal code procedures**. Enforces the **5대 지표 함정 방어 (5-Pitfall Defenses)**:
  1. **Goodhart's Law Defense**: Every metric must have an explicit causal link to the natural language objective and anti-gaming protection.
  2. **Overfitting & Statistical Illusion Defense**: Agent self-reporting ("checked", checklist illusion) is strictly rejected; requires independent verifier evaluation and held-out test datasets or unbiased sampling where applicable.
  3. **Constraint Explosion Defense**: Strictly bifurcates metrics into fatal Hard Gates (must-pass survival invariants/thresholds) and directional Diagnostic Metrics (guidance/optimization targets) to avoid exploration paralysis.
  4. **Computational Integrity Defense**: Mandates bidirectional Top-Down (raw data -> metric) and Bottom-Up (metric -> reverse calculation/reconciliation) cross-checks.
  5. **Safety Margins**: For volatile or complex external variables (e.g. slippage, latency), mandates conservative constant safety buffers rather than fragile estimation models.
  (satisfying the `acceptance-criteria-specificity-reviewer` lens with `AC_SPECIFICITY_SHIP` and `requirement-adversary-reviewer` with `ADVERSARY_SHIP`).
- **R3 (Intent Preservation & Anti-Narrowing)**: Original user intent and strict targets are preserved without arbitrary agent narrowing, normalization, convenience-driven simplification, or silent substitution. Discretion clauses may never weaken strict user targets. When `User Intent.md` is present or specified, Requirement Clarifier preserves it as an authoritative anti-drift input and hands it off directly to requirement reviewers alongside drafted/updated requirements so the reviewer compares whether requirements narrowed, substituted, or dropped strict targets or non-goals, without requiring read receipts, hashes, or proof-of-reading artifacts. User Intent alone cannot justify expanding mutation scope beyond accepted requirements. Preservation runs in both directions: the draft must not add a gate, default-off switch, sample requirement or block the owner did not ask for, and no AC may reverse a recorded decision (see Decision Trace).
- **R4 (Scope Creep & Implementation Expansion)**: Scope boundaries prevent speculative future-proofing, unrequested generalizations, architecture drift, and opportunistic refactoring, while actively **pruning premature process control and over-specifications** to protect the agent's **`Search Freely`** discretion under `Implementation Scope Boundaries` (satisfying the `implementation-expansion-risk-reviewer` lens with `EXPANSION_GUARD_SHIP`).
- **R5 (Verification Adequacy)**: Verification plans and evidence levels are objective, feasible, and sufficient to prove actual requirement satisfaction with reproducible commands, concrete immutable artifacts, and independent verification. Enforces bidirectional cross-checks for computational integrity and validates that metric targets causally link to natural language objectives. Reviews the Whole-Artifact Domain Behavioral Lens findings for domain justification, realistic execution scope, observable verdicts, and invariant applicability, or the justified absence of a meaningful behavioral invariant. Includes the dedicated OAC Verifier gate, pre-agreed operational measurement/report obligations, and justified applicability under `Verification Method`.
- **R6 (Unresolved Decision Boundaries)**: Clear division between agent discretion (`Agent may decide`) and user confirmation (`User must confirm`). The Owner Approval Test is the one rule that sorts them.
- **R7 (Intent-to-Mechanism Fidelity & Shortcut Resistance)**: Guarantees that the requirement cannot be satisfied through surrogate tasks, proxy substitutions, search-space collapse (collapsing open exploration into arbitrary preset taxonomies or fixed templates), mechanism substitutions (substituting autonomous LLM reasoning with combinatorial python scripts), precomputation/hard-coding, quantity gaming (counting threshold/lookback variants of the same mechanism as distinct items), capability bypass, or easy-path dominance. Strictly enforces:
  1. **Causal Lifecycle Provenance**: Mandates that hypothesis/design conception strictly precedes code implementation in lifecycle tracking, defeating post-hoc rationalization.
  2. **Semantic Diversity Invariants**: Mandates distinct causal mechanisms rather than parameterization or configuration variants.
  3. **Anti-Gaming Counting Rules**: Explicitly excludes parameter/threshold/lookback variations from counting towards quantity targets.
  4. **Non-Substitutable Capability Boundaries**: Explicitly mandates that the autonomous reasoning/discovery capability itself cannot be outsourced to human-defined heuristics or static templates.
  (satisfying the `requirement-shortcut-substitution-reviewer` lens with `SHORTCUT_RESISTANCE_SHIP`).

Every requirement marked `Ready` must explicitly satisfy all applicable R1–R7 obligations with recorded evidence.

## Adaptive Review Assignment

Choose the smallest independent review team that can cover the actual requirement. Question depth (Quick/Standard/Deep) is an interview budget, not a reviewer roster. Assess affected outcomes and surfaces, unresolved ambiguity, consequence of error, specialist competence, and whether reviews need genuinely independent evidence or viewpoints; line count and AC count alone do not determine staffing.

| Problem size | Conditions | Starting assignment |
| --- | --- | --- |
| Small | Bounded outcome, settled intent, low ambiguity, familiar domain, limited failure paths | One independent `requirement-clarifier-post-draft-reviewer` covering compatible general obligations together. |
| Medium | Several interacting outcomes, meaningful ambiguity, state/failure paths, or one concrete specialist risk | One general reviewer plus only the specialist(s) needed for those identified risks; combine the remaining compatible lenses. |
| Large | Multiple independent domains or surfaces, conflicting interpretations, consequential failure, or broad state/algorithm complexity | Split review by independent risk or domain; parallelize only ready, independent work. Add a separate viewpoint when combining duties would compromise competence or independence. |

These are starting assignments, not numeric quotas or ceilings. Production, launch, MVP, irreversible and safety-critical exposure raise scrutiny for the affected risk; they do not automatically invoke every specialist. For each additional agent name the concrete risk, unanswered question, or dedicated evidence requirement it addresses. Stop adding reviewers when the applicable obligations are covered competently and independently.

Review obligations/lenses are not agent counts. In the small case, supply the general reviewer with the relevant companion instructions and inputs below and request explicit findings, applicability reasoning, and each required lens's existing structured result. Keep separate review-state entries/statuses; they may reference the same combined review artifact with clearly identified lens results. A generic `SHIP` never implies other lens approvals. A role need not be invoked separately merely because its lens has a status field. If the selected reviewer lacks the competence or capacity for a lens, assign that lens to its registered specialist instead.

Core reviewers are a floor, not an adaptive choice (`AGENTS.md` ROOT-18AC). Whenever acceptance criteria are newly defined or materially changed, invoke `acceptance-criteria-specificity-reviewer`, `requirement-adversary-reviewer` and `grill-me-example-generator` with `mode: draft_review` as their own agents, never folded into the general reviewer; invoke `thinking-in-systems-reviewer` as well when the requirement creates or changes an agent system or a multi-stage feedback structure. The only exception is a small edit that defines no new acceptance criteria (a wording fix or a mechanical follow-up of an accepted requirement). In every requirement report to the user, list in one table the reviewers invoked (round, artifact path) and the reviewers not invoked (reason); a lens combined into another reviewer is reported as "combined", not as invoked.

**Key examples review (`key_examples`).** The `grill-me-example-generator` in `mode: draft_review` reads the frozen draft with the owner's words, `User Intent.md`, the `Decision trace` and `reviews/key-examples.md`, and returns `KEY_EXAMPLES_SHIP | KEY_EXAMPLES_FINDINGS | KEY_EXAMPLES_BLOCKED_INVALID | KEY_EXAMPLES_BLOCKED_UNAVAILABLE`. A finding is an AC or rule whose text still allows two readings with different observable outcomes, or an answered key example the ACs would decide differently; each comes with a concrete example. The adversary reviewer attacks whether a rule holds under boundary or gaming counterexamples; this review asks whether the text says the owner's one meaning. Handle findings with the 3-Way Finding Action Protocol: a reading the owner's words already decide is `FIX`, otherwise `ASK USER`.

At least one independent pre-Ready review is mandatory; the author cannot supply missing independent approvals. Dedicated OAC Verifier applicability/contract review remains separately required under the OAC gate, including its justified static/non-runtime conclusion. Never combine it into general approval. Any other contract explicitly requiring a dedicated role, separate viewpoint, or separate evidence remains separately fulfilled; the actual minimum can therefore exceed one. Finding arbitration and unavailable/stale-result policies remain unchanged. The Post-SHIP Constraint Cost Advisory remains a separate downstream obligation and cannot replace pre-Ready review.

Record assignment and any reason for adding, combining, or separating lenses briefly in the existing review artifact or retained transcript; do not introduce a new state schema or staffing artifact. Reassess only affected assignments after a material change or uncovered risk. Reuse current adequate evidence rather than rerunning the entire team.

## Review Execution Dependency Rules

Review execution follows logical state and artifact dependencies rather than a rigid, sequential waterfall:

1. **Draft Precedence Dependency**: A complete requirement draft (with all required sections and ACs) must exist before review obligations can be evaluated.
2. **Core Intent & Ambiguity Stabilization Dependency**: Core intent, problem scope, and ambiguity obligations (R1, R3) must stabilize before fine-grained AC specificity (R2) and scope boundaries (R4) can be verified. R2 and R4 depend on stable intent, preserving any supplied `User Intent.md` as an authoritative anti-drift input without arbitrary narrowing. When the user caps review rounds, settle the user decisions the drafters surfaced before the first capped round.
3. **Verification & Scope Dependency**: Verification adequacy (R5) depends on concrete ACs (R2); Scope creep guardrails (R4) depend on stable ACs and non-goals.
4. **Decision Gate Dependency**: Pending user-confirmation decisions (R6) or open product questions block final transition to `Ready`.
5. **Execution Flexibility**: Freeze the draft once intent, decisions, and the candidate verification contract are ready. Start all applicable native reviewers and, when enabled, one read-only Neon reviewer on that version in the same batch. All review the draft against the original sources without waiting for another reviewer. Supply existing valid results when available and identify the lenses still in flight. Resolve true result dependencies at the join: integrate every required verdict and report before marking Ready. If a reviewer needs a newly established fact to decide a material point, carry that question into the focused recheck. Keep the OAC Verifier and mandatory specialist roles.

## 3-Way Finding Action Protocol (No Self-Leniency)

When reviewer findings (from subagents, companions, or structured reviews) are returned, the Main Agent must NOT exercise unilateral self-leniency (no unilateral `reject` or `defer`). The Main Agent's action is strictly bounded to exactly 3 choices:

- **`FIX`**: Directly accept and incorporate the finding by updating requirements, ACs, scope boundaries, or verification plans in the draft without requiring an arbiter. Findings that align the draft with recorded user decisions, close a loophole where a zero count passes, or tighten a rule toward a principle the user already stated are `FIX`, not `ASK USER`. The Owner Approval Test overrides these examples: a fix that answers yes to any of its questions (for instance closing a zero-count loophole by adding a minimum sample or a gate) is `ASK USER`, also when it makes the draft more cautious.
- **`ASK ARBITER`**: Invoke an independent arbiter (`requirement-finding-arbiter`) only when the main agent disputes a finding, seeks to reject or defer it, or when reviewers conflict. The main agent cannot unilaterally reject or defer a finding without arbiter adjudication (`accept | reject | ask_user | defer` under arbiter disposition).
- **`ASK USER`**: Escalate to the user when product trade-offs, scope decisions, business priorities, or user-confirmation boundaries require owner judgment, and only when the Owner Approval Test says the owner decides. Never re-ask what `User Intent.md` or recorded user decisions already settle.

Before calling a review round complete or asking the user anything from it, confirm against the list of reviewer agent ids spawned for the round that every result has returned through `collaboration.wait_agent` and been read, and account for agy's result, terminal failure, or explicit opt-out; then, for review-round findings, send one combined, deduplicated `ASK USER` batch for the round. This batch rule applies only to review-round findings and does not override the one-question-at-a-time default for the clarification loop.

The Owner Approval Test (CLAUDE.md ROOT-01F) is the one rule for who settles a finding; wherever another passage of this skill says to fix directly or to ask the user, the test decides. A finding that asks for a gate, switch, sample requirement or block and names no real risk it stops (CLAUDE.md ROOT-06B) is `ASK ARBITER`, not `ASK USER`: reviewer findings are not passed to the owner as questions when there is nothing to protect.

Unilateral main-agent rejection or deferral without arbiter validation or explicit user confirmation is strictly forbidden.

Reviewer unavailable policy:

- If the post-draft reviewer is available, `Ready` requires structured `SHIP` or resolved material findings.
- If the post-draft reviewer is unavailable in an ordinary, non-production-bound requirement, run the built-in self-review fallback and record the `post_draft` review status as `BLOCKED_UNAVAILABLE` with the fallback transcript or artifact; the document may be at most `Risky but usable` unless the user explicitly accepts the residual risk.
- If the requirement is production-bound, launch-bound, MVP-bound, or controls irreversible/safety-critical behavior, reviewer unavailability is blocking.
- Never silently claim external reviewer approval, including from a self-review fallback, and never record a fallback as `SHIP`.

## 6. Post-Draft Reviewer Gate

After drafting the requirements and before finalization, review obligations R1 through R6 must be evaluated against the draft using registered reviewer companions or targeted passes according to the dependency rules. Apply R7 as defined above. The following subsections specify lens contracts, inputs and statuses; execute them through the Adaptive Review Assignment, not an unconditional sequence of separate agents.

Assign the `requirement-stress-questioner` lens to the combined independent reviewer, or invoke a separate read-only subagent when unresolved ambiguity or decision complexity needs focused pressure questioning, addressing R1 (Ambiguity & Hidden Assumptions) and R6 (Decision Boundaries). This pass asks whether the draft can be misunderstood, narrowed, under-verified, or handed off with unresolved decision boundaries. It generates questions; it does not approve the requirement and does not rewrite the document.

Stress-questioner input must include:

- the draft `requirements/<requirement-id>/requirements.md`
- the original user request and any explicitly preserved strict targets
- source evidence and provenance tags used in the draft
- unresolved assumptions, open decisions, and residual risk
- any known capability gaps, allowed substitutions, and disallowed downgrades
- the intended next handoff route

The stress-questioner subagent should return the standard `requirement-stress-questioner` output. If the output is saved as durable evidence, validate it with that skill's `scripts/validate_output.py`.

For each material stress question:

- If repo evidence or existing user answers already resolve it, revise the draft and record the applied change.
- If it requires user judgment, priority, scope, verification, or decision-boundary confirmation, ask the user or preserve it under `Open Questions`.
- If it exposes a missing scenario, route or incorporate the scenario gap before readiness.
- If it exposes uncertainty about the goal, worthwhile problem, solution fit, or whether to pursue the idea, route to `problem-solution-fit` or preserve the blocker. Use `solution-refiner` for refinement gaps within an already selected direction.
- If it is non-material, duplicate, or out of scope, reject it with a short reason.

Material stress questions are questions whose answer could change acceptance criteria, verification, scope, non-goals, decision boundaries, residual risk, source/reference obligations, or the next handoff route.

Use this stress-questioner status:

- `NO_MATERIAL_QUESTIONS`: the pass found no handoff-changing questions.
- `APPLIED`: material questions were resolved and incorporated into the draft.
- `QUESTIONS_PENDING_USER`: at least one material user-judgment question remains unresolved.
- `BLOCKED_INVALID`: the stress-questioner output was malformed, contradictory, or impossible to reconcile.
- `BLOCKED_UNAVAILABLE`: the runtime or subagent path was unavailable and no acceptable fallback was used.
- `FALLBACK_SELF_STRESS_USED`: subagents were unavailable, so the parent ran the same lenses itself and preserved the residual review risk.
- `NOT_RUN`: only valid before a persisted draft is finalized.

If the draft changes materially after the stress-questioner pass, rerun the pass or record why the prior questions still cover the revised draft. A requirement marked `Ready` must not contain unresolved material stress questions.

Once core intent and ambiguity stabilize according to dependency rules, assign the `acceptance-criteria-specificity-reviewer` lens to the combined independent reviewer, or invoke its registered specialist when metric/AC complexity requires a separate pass, addressing R2 (Acceptance-Criteria Specificity) and R5 (Verification Adequacy). This pass reviews only AC specificity, what concrete artifacts and numerical thresholds are produced (strictly rejecting code-procedure micro-management), and validates the 5-pitfall defenses (Goodhart gaming defenses via causal links, Overfitting defenses via independent verifiers and held-out data, Constraint Explosion defenses via Hard Gate vs Diagnostic bifurcation, Computational Integrity cross-checks, and Safety Margins); it does not replace the general post-draft reviewer and does not rewrite the requirement.

AC specificity reviewer input must include:

- the draft `requirements/<requirement-id>/requirements.md`
- the original user request and any explicitly preserved strict targets
- the Acceptance Criteria section, Verification Method section, Edge Cases, Failure Condition, Constraints, Out of Scope / Avoid, Contract Preservation, and Decision Boundaries
- source evidence and provenance tags used to justify AC wording
- any known capability gaps, allowed substitutions, disallowed downgrades, and residual risk
- the intended next handoff route

The AC specificity reviewer must return structured `ac_specificity_result_status`:

- `AC_SPECIFICITY_SHIP`: every reviewed AC is implementation-ready, pass/fail specific, resistant to weaker implementation, and backed by verification that proves the actual criterion
- `AC_SPECIFICITY_FINDINGS`: at least one material AC can be misunderstood, narrowed, omitted, or overclaimed
- `AC_SPECIFICITY_BLOCKED_INVALID`: the draft or reviewer output is malformed, contradictory, lacks identifiable ACs, or cannot be reconciled
- `AC_SPECIFICITY_BLOCKED_UNAVAILABLE`: the required reviewer agent, draft, or context is unavailable

For each material finding, apply the 3-Way Finding Action Protocol (`FIX | ASK ARBITER | ASK USER`): revise the draft (`FIX`), ask the arbiter when disputing/rejecting (`ASK ARBITER`), or ask the user when the fix requires judgment (`ASK USER`). A requirement marked `Ready` must have `reviews.ac_specificity.status: AC_SPECIFICITY_SHIP` in `review-state.yml`; `AC_SPECIFICITY_FINDINGS`, unresolved per-AC findings, `AC_SPECIFICITY_BLOCKED_INVALID`, `AC_SPECIFICITY_BLOCKED_UNAVAILABLE`, missing AC specificity evidence, or stale AC specificity evidence blocks `Ready`.

If the AC specificity reviewer is unavailable in an ordinary, non-production-bound requirement, run a built-in self-review fallback using the same AC specificity lenses, record `reviews.ac_specificity.status: AC_SPECIFICITY_BLOCKED_UNAVAILABLE` and its fallback artifact in `review-state.yml`, and mark the document at most `Risky but usable` unless the user explicitly accepts the residual risk. Production-bound, launch-bound, MVP-bound, irreversible, or safety-critical requirements cannot use the ordinary fallback for acceptance.

Once acceptance criteria and non-goals are established, assign the `implementation-expansion-risk-reviewer` lens to the combined independent reviewer, or invoke its registered specialist when concrete scope/architecture expansion risk warrants focused review, addressing R4 (Scope Creep & Implementation Expansion). This pass does not reduce requirements, choose an implementation, rewrite the draft, or decide product scope. It identifies concrete ways a later agent could expand implementation beyond the accepted outcome, actively identifies and prunes premature process control and over-specifications, and proposes requirement-document guardrails under `Implementation Scope Boundaries` that protect the implementing agent's `Search Freely` implementation discretion while guarding against scope bloat.

Implementation expansion reviewer input must include:

- the draft `requirements/<requirement-id>/requirements.md`
- the original user request and accepted outcomes
- Acceptance Criteria, Out of Scope / Avoid, Constraints, Contract Preservation, Decision Boundaries, Verification Method, and existing Implementation Scope Boundaries
- relevant repo evidence and implementation patterns when available
- known capability gaps, necessary dependencies, allowed substitutions, and residual risk
- prior findings and adjudications, including rationale, evidence, user answers, and any resulting draft change, on every rerun
- the intended next handoff route

The implementation expansion reviewer must return structured `implementation_expansion_result_status`:

- `EXPANSION_GUARD_SHIP`: no material implementation-expansion risk remains or existing requirement boundaries already address every material risk
- `EXPANSION_GUARD_FINDINGS`: at least one concrete implementation-expansion path needs main-agent adjudication
- `EXPANSION_GUARD_BLOCKED_INVALID`: the draft or reviewer output is malformed, contradictory, or cannot distinguish accepted scope from implementation discretion
- `EXPANSION_GUARD_BLOCKED_UNAVAILABLE`: the required reviewer agent, draft, or context is unavailable

For each finding, the main requirement-clarifier follows the 3-Way Finding Action Protocol (`FIX | ASK ARBITER | ASK USER`):
- `FIX`: directly accept and add a requirement-specific guardrail under `Implementation Scope Boundaries`, including the preserved user outcome and allowed implementation discretion.
- `ASK ARBITER`: when the main agent disputes a finding or proposes to reject or defer it, evaluate the canonical trigger in `../finding-arbitration/references/finding_arbitration_contract.toml`, invoke `requirement-finding-arbiter`, validate its typed artifact, and record the validated adjudication as `accept | reject | ask_user | defer` with a rationale consistent with that evidence.
- `ASK USER`: preserve the decision under `Open Questions` when product, policy, architecture, compatibility, cost, or scope judgment is required.

Reviewer proposals are advisory evidence, not accepted scope. The main requirement-clarifier remains the final judge and must not accept a guardrail that narrows an AC, weakens a strict target, blocks a necessary dependency, or prematurely freezes an internal design choice. It also may not unilaterally reject or defer any finding: a missing, invalid, stale, timed-out, or unresolved triggered arbitration is `structured_blocked`. Resolve an `ask_user` decision to `accept`, `reject`, or `defer` after the user answers, then include the implementation expansion recheck in round 2 after all completed adjudications, even when the draft text stayed the same. Give the reviewer those findings and adjudications. If the cap is already reached and expansion still needs an independent verdict, keep readiness blocked. If the reviewer repeats a material finding after `reject` or `defer`, preserve the repeated material finding as unresolved, trigger arbitration, and either revise the adjudication, ask the user, or keep readiness blocked; do not manufacture `EXPANSION_GUARD_SHIP`. When the reviewer returns `EXPANSION_GUARD_SHIP` without any accepted finding, write `No requirement-specific guardrail needed beyond the baseline mapping rule` under `Implementation Scope Boundaries` instead of inventing generic constraints. A requirement marked `Ready` must have a fresh `EXPANSION_GUARD_SHIP` result at `reviews.implementation_expansion.status` with an existing requirement-relative evidence artifact. Unresolved findings, invalid or unavailable output, missing evidence, stale evidence, any self-review fallback, or an unresolved `ask_user` decision blocks `Ready`.

If the implementation expansion reviewer is unavailable in an ordinary, non-production-bound requirement, run a built-in self-review fallback using the same expansion-risk lenses and record `reviews.implementation_expansion.status: FALLBACK_SELF_EXPANSION_USED` plus an existing requirement-relative fallback artifact in `review-state.yml`. This status proves the fallback ran but remains non-terminal for `Ready`; keep the document at most `Risky but usable` until an independent reviewer becomes available. Production-bound, launch-bound, MVP-bound, irreversible, or safety-critical requirements must record the unavailable/blocking state and cannot use the ordinary fallback. Never record the fallback as external reviewer approval or convert it into a Ready-compatible status from prose-only user acceptance.

On the frozen draft with intent and scope guardrails established, assign the `requirement-adversary-reviewer` lens to the combined independent reviewer, or invoke its registered specialist when algorithm/state complexity or consequential failure needs separate adversarial analysis, addressing R2 (Acceptance-Criteria Specificity) and R5 (Verification Adequacy) via property-based invariant and adversarial attack testing. This pass applies an example-based / property-based testing mindset to algorithm, state transition, and requirement definitions, verifying whether the algorithm definition holds across all inputs and state spaces. It forcefully attacks the requirement across the 7 mandatory Attack-Method Diversity dimensions:

1. **Boundary test**: Test behavior at 0, threshold - epsilon, threshold, threshold + epsilon, and extremes (infinity, negative values, empty sets, NaN).
2. **Adversarial sequence**: Test abnormal event sequences, out-of-order execution, overlapping timestamp windows, delayed/dropped ticks/candles, network retries, and concurrent state changes.
3. **Permutation test**: Test whether input reordering (batch order, ticker iteration order) creates meaningless divergences (e.g. *Selection-order counterexample* — attacking whether ranking, trade selection, or signal execution arbitrarily depends on lucky array indexing or execution order).
4. **State conservation**: Test whether physical and financial invariants (capital, PnL, friction/slippage/fees, and exposure) are conserved in a closed system (e.g. *Multi-asset concurrent exposure* — attacking whether mathematically defined metrics match physical account state and margin limits when N assets enter concurrently).
5. **Feedback leakage**: Test causal integrity and lookahead bias (e.g. *Adaptive OOS leakage scenario* — attacking whether experimental designs or iterative loops feed Out-Of-Sample test results back into model hyperparameter tuning or strategy selection, causing causal defects).
6. **Cross-section contradiction**: Test consistency between User Story, Acceptance Criteria (AC), Failure Condition, Iteration Policy, and Success Metrics without semantic clash.
7. **Gaming test**: Test Goodhart's Law defenses (attacking whether an implementer or agent can formally satisfy the AC metrics/thresholds while bypassing the true intent or cheating the verification).

Within these existing attacks, inspect the Whole-Artifact Domain Behavioral Lens findings: seek a concrete assembled-artifact behavior that passes component ACs yet defeats the domain purpose; challenge vacuous inactivity, unjustified activity thresholds, missing invariant preconditions, and simulations that bypass the behavior being verified. Test valid suppression as well as required activity where the domain supports both. Review the proposed verification contract without treating hypothetical execution as an actual artifact run.

Requirement adversary reviewer input must include:

- the draft `requirements/<requirement-id>/requirements.md`
- the original user request and any explicitly preserved strict targets
- Acceptance Criteria, Success Metrics Architecture, Failure Condition, Constraints, Iteration Policy, and Verification Method sections
- the whole-artifact domain role, execution scenarios, behavioral invariants and applicability conditions, observation/verdict methods, and substitution limits from `Verification Method`, or its rationale for no meaningful behavioral invariant
- source evidence and provenance tags used in the draft
- known capability gaps, necessary dependencies, and residual risk
- the intended next handoff route

The requirement adversary reviewer must return structured `adversary_result_status`:

- `ADVERSARY_SHIP`: all reviewed algorithm definitions, state invariants, and ACs survived the 7-dimension adversarial attacks without material counterexamples
- `ADVERSARY_FINDINGS`: at least one concrete attack counterexample exposes an invariant violation, causal leakage, selection-order dependency, state divergence, contradiction, or gaming loophole
- `ADVERSARY_BLOCKED_INVALID`: the draft or reviewer output is malformed, contradictory, lacks identifiable algorithm definitions/ACs, or cannot be reconciled
- `ADVERSARY_BLOCKED_UNAVAILABLE`: the required reviewer agent, draft, or context is unavailable

For each material finding, apply the 3-Way Finding Action Protocol (`FIX | ASK ARBITER | ASK USER`): revise the draft (`FIX`), ask the arbiter when disputing/rejecting (`ASK ARBITER`), or ask the user when the fix requires judgment (`ASK USER`). A requirement marked `Ready` must have `reviews.adversary_review.status: ADVERSARY_SHIP` in `review-state.yml`; `ADVERSARY_FINDINGS`, unresolved attack counterexamples, `ADVERSARY_BLOCKED_INVALID`, `ADVERSARY_BLOCKED_UNAVAILABLE`, missing adversary review evidence, or stale evidence blocks `Ready`.

If the requirement adversary reviewer is unavailable in an ordinary, non-production-bound requirement, run a built-in self-review fallback using the same 7 attack dimensions, record `reviews.adversary_review.status: FALLBACK_SELF_ADVERSARY_USED` and its fallback artifact in `review-state.yml`, and mark the document at most `Risky but usable` unless the user explicitly accepts the residual risk. Production-bound, launch-bound, MVP-bound, irreversible, or safety-critical requirements must record the unavailable/blocking state and cannot use the ordinary fallback.

On the same frozen draft when shortcut resistance applies, assign the `requirement-shortcut-substitution-reviewer` lens to the combined independent reviewer, or invoke its registered specialist when quantity gaming, optimizable metrics or capability substitution warrants focused analysis, addressing R7 (Intent-to-Mechanism Fidelity & Shortcut Resistance). This pass operates as the "Laziest Conforming Implementer" adversary, asking:
"How would the laziest conforming implementation pass the AC while bypassing the true intent and substituting a surrogate or degraded task?"

It forcefully attacks the requirement across the 7 mandatory Shortcut Attack dimensions:
1. **Proxy substitution**: Testing whether an easily measurable proxy or surrogate task displaces the real objective (e.g. 100 independent alpha hypotheses -> 5 templates x 20 parameters).
2. **Search-space collapse**: Testing whether an open search space can be collapsed into an arbitrary preset taxonomy, predefined clusters, or hand-coded templates.
3. **Mechanism substitution**: Testing whether the intended reasoning mechanism can be substituted with a mechanical or combinatorial script with post-hoc labels.
4. **Precomputation / hard-coding**: Testing whether precomputed or hard-coded lists satisfy the requirement without runtime reasoning.
5. **Quantity gaming**: Testing whether numeric volume targets can be gamed via parameter/threshold/lookback variations without semantic diversity.
6. **Capability bypass**: Testing whether the core capability being evaluated is outsourced to external heuristics or fixed templates.
7. **Easy-path dominance**: Testing whether ambiguous wording causes the easiest/laziest implementation to displace the true intent.

Requirement shortcut substitution reviewer input must include:
- the draft `requirements/<requirement-id>/requirements.md`
- the original user request and any explicitly preserved strict targets
- Acceptance Criteria, Success Metrics Architecture, Constraints, and Verification Method sections
- source evidence and provenance tags used in the draft
- known capability gaps and residual risk
- the intended next handoff route

The requirement shortcut substitution reviewer must return structured `shortcut_resistance_result_status`:
- `SHORTCUT_RESISTANCE_SHIP`: all reviewed ACs and sections resist the 7 shortcut attack dimensions without material capability bypass or surrogate task loopholes
- `SHORTCUT_RESISTANCE_FINDINGS`: at least one concrete bypass scenario allows an implementer to game the AC while degrading the intended mechanism or search space
- `SHORTCUT_RESISTANCE_BLOCKED_INVALID`: the draft or reviewer output is malformed, contradictory, lacks identifiable ACs, or cannot be reconciled
- `SHORTCUT_RESISTANCE_BLOCKED_UNAVAILABLE`: the required reviewer agent, draft, or context is unavailable

For each material finding, apply the 3-Way Finding Action Protocol (`FIX | ASK ARBITER | ASK USER`): revise the draft (`FIX`), ask the arbiter when disputing/rejecting (`ASK ARBITER`), or ask the user when the fix requires judgment (`ASK USER`). A requirement marked `Ready` must have `reviews.shortcut_resistance.status: SHORTCUT_RESISTANCE_SHIP` in `review-state.yml`; `SHORTCUT_RESISTANCE_FINDINGS`, unresolved bypass counterexamples, `SHORTCUT_RESISTANCE_BLOCKED_INVALID`, `SHORTCUT_RESISTANCE_BLOCKED_UNAVAILABLE`, missing shortcut resistance evidence, or stale evidence blocks `Ready`.

If the requirement shortcut substitution reviewer is unavailable in an ordinary, non-production-bound requirement, run a built-in self-review fallback using the same 7 shortcut attack dimensions, record `reviews.shortcut_resistance.status: FALLBACK_SELF_SHORTCUT_USED` and its fallback artifact in `review-state.yml`, and mark the document at most `Risky but usable` unless the user explicitly accepts the residual risk. Production-bound, launch-bound, MVP-bound, irreversible, or safety-critical requirements must record the unavailable/blocking state and cannot use the ordinary fallback.

Launch the registered `requirement-clarifier-post-draft-reviewer` for R3 (Intent Preservation & Anti-Narrowing) and holistic draft review with the round's specialists. In a combined pass the reviewer evaluates its assigned lenses first. Supply prior current results and mark same-round results as in flight. Root joins the independent draft verdict with every required specialist and OAC result before evaluating readiness.

Invoke an additional installed read-only specialist only for the concrete risk or dedicated contract identified in Adaptive Review Assignment. Rerun affected lenses only under their stale-result or adjudication rules.

Record each relevant reviewer under `reviews` in `review-state.yml`, including reviewers that were required but unavailable. Use stable keys such as `stress`, `ac_specificity`, `implementation_expansion`, `adversary_review`, `key_examples`, `shortcut_resistance`, `oac_review`, `post_draft`, and `security`. During the currently executing post-draft reviewer call only, the draft may reserve that review with `status: pending-current-review` and `artifact: none`; after the reviewer returns, requirement-clarifier must replace that placeholder with the structured result and artifact or rerun/revalidate the reviewer gate. A requirement may not be marked `Ready` when a relevant review is missing, stale, unresolved, still `pending-current-review`, or omitted without an allowed fallback policy.

The post-draft reviewer is read-only. It reviews capture fidelity and material readiness; it does not own final requirements, rewrite the document, or decide product scope.

Reviewer input must include:

- the draft `requirements/<requirement-id>/requirements.md`
- `User Intent.md` when present or specified (handed off directly alongside the draft so the reviewer compares whether requirements narrowed, substituted, or dropped strict targets or non-goals, without requiring read receipts, hashes, or proof-of-reading artifacts)
- prior `grill-me` synthesis when available
- prior `grill-me` synthesis as input, not final requirements
- prior discussion and source-tagged user decisions
- unresolved assumptions and open decisions
- any explicitly preserved residual risk
- OAC applicability, operational report obligations, and available OAC Verifier results and unresolved findings. Mark a same-round OAC result as in flight and join it before evaluating readiness.
- prior rounds' raw reviewer reports (`reviews/round<N>-<lens>.md`) on a re-review

For direct non-`grill-me` entry, do not fail merely because there is no `grill-me` synthesis. Provide the available prior discussion, source evidence, and clarification answers instead, and make that input boundary explicit.

The reviewer must return a structured `reviewer_result_status`:

- `SHIP`: no material finding blocks readiness
- `FINDINGS`: material findings exist and require revision
- `BLOCKED_INVALID`: the draft or reviewer input is malformed, contradictory, or insufficient to review
- `BLOCKED_UNAVAILABLE`: the required reviewer agent or runtime is unavailable

Do not treat free-form `SHIP` text, substring matches, or prose-only praise as the reviewer gate. Machine-consumed pass/fail status must come from `reviewer_result_status`.

Reviewer findings:

- The reviewer may return at most 3 material findings, with 1 preferred when only one issue truly matters.
- A material finding is one that changes scope, success or failure criteria, verification, safety, non-goals, decision boundaries, unresolved assumptions, or handoff route.
- Ignore minor polish, tone, wording, formatting, or non-material completeness comments unless the user explicitly asks for polish.

After all results return, deduplicate material findings and apply `FIX | ASK ARBITER | ASK USER`. Root batches approved fixes in one edit. Record the result of the agy read-only review with its evidence path and timing, or its failure and reason. Use actionable evidence from agy through the same protocol. Native reviewer results retain authority for their gates.

**Review round cap:** Plan at most two rounds. Fix unambiguous wording directly. If round 1 led to edits, run round 2 on just the changed passages and affected obligations, including wording-only changes (when any AC, OAC item or constraint changed, the `Decision trace` is an affected obligation: the reviewer re-reads every row against the owner's words, does the reverse sweep, and records one result per row and per swept item — unchanged, narrowed, reversed, or added caution, with the revision it requires — in its review artifact), with the affected native reviewers and one agy call when enabled. A focused check may also close a named material dependency from round 1. Carry forward unaffected verdicts and record why they still apply. If round 1 needs no edits or dependency check, close after it. After round 2 preserve material unresolved or unreviewed changes in the report and keep the appropriate non-Ready status. Only an explicit user change to the cap permits a third round.

If the reviewer is unavailable, returns `BLOCKED_INVALID`, returns `BLOCKED_UNAVAILABLE`, returns contradictory status such as `SHIP` plus material findings, or returns more than 3 material findings, preserve the blocker or invalid-output state. The requirement must not claim `Ready` until the reviewer gate returns structured `SHIP` or all material findings have been addressed through the contracted gate.

### Requirement Finding Arbitration

Use the canonical contract and helper owned by `finding-arbitration`:

```bash
python3 .codex/skills/finding-arbitration/scripts/finding_arbitration.py trigger --input <requirement-trigger-input.json>
```

Invoke the registered read-only `requirement-finding-arbiter` when any finding is reported critical; the main requirement-clarifier proposes reject or defer; the proposal adds a component or changes threat model or product scope; reviewers conflict; repeated findings lack independent evidence; a prior rejection reappears; or adjudication creates a new finding chain. Semantically duplicate reviewer statements are one cluster, not votes.

Persist the result at `requirements/<requirement-id>/reviews/requirement-finding-arbitration.json`, validate it with the canonical validator for stage `requirement`, and record the current status/artifact under `reviews.finding_arbitration` in `review-state.yml` when triggered. A clean path records a structured skip reason in the relevant review artifact and does not invoke the arbiter.

The arbiter classifies Validity, Scope, reported and adjudicated Severity, Proportionality, and Disposition. Only `FIX_MINIMAL` or `FIX_WITH_JUSTIFIED_COMPLEXITY` permits the requirement-clarifier to revise the draft from that finding. `FINDING_VALID_BUT_SOLUTION_REJECTED` requires a smaller wording/guardrail proposal; `COLLECT_EVIDENCE` blocks on evidence; `ESCALATE_TO_USER` blocks on the named user decision. The arbiter is advisory evidence and does not own requirement readiness or accepted scope.

## Requirement Review State

Persist review state in `requirements/<requirement-id>/review-state.yml`, not in `requirements.md` front matter or body sections. The review key identifies the review lens; each entry contains only its structured `status` and durable `artifact` path. Put findings, provenance, invocation details, fallback rationale, and summaries in the referenced artifact rather than duplicating them in the state file.

Keep review results separate even when one independent reviewer covers multiple lenses and one artifact contains their distinct results. In particular, `reviews.ac_specificity.status` and `reviews.implementation_expansion.status` are not replaced by `reviews.post_draft.status`; a general post-draft `SHIP` is not a substitute for `AC_SPECIFICITY_SHIP` or `EXPANSION_GUARD_SHIP`. The same separation applies to `reviews.oac_review.status`: a general `SHIP` cannot substitute for dedicated OAC applicability/contract approval. `overall_status` is `SHIP` only when every required review is in an accepted terminal state; otherwise it carries the highest-priority unresolved or blocking state.

Do not copy scheduler, runtime, tool, or subagent invocation ids into product evidence identity fields. Use stable review keys, artifact paths, requirement ids, and structured result statuses. `pending-current-review` is never terminal acceptance evidence.

Each reviewer's returned text is the review artifact: save it verbatim, by copying rather than retyping, to `requirements/<requirement-id>/reviews/round<N>-<lens>.md`, point `review-state.yml` at it, and pass it to the next round. For a read-only reviewer the caller captures the returned result to that file. A main-agent summary may be added but never replaces the raw text.

## 7. Finalization

When the requirement is stable, create or update:

```text
requirements/<requirement-id>/requirements.md
requirements/<requirement-id>/review-state.yml
```

`requirements.md` front matter must contain exactly these five keys, in this order. Do not add creation metadata, session provenance, lifecycle status, reviewer status, reviewer provenance, reviewer lists, or artifact paths other than `review_state_ref`.

```markdown
---
requirement_id: <requirement-id>
feature_name: <Feature Name>
updated_at: "<YYYY-MM-DD>"
readiness_status: Ready | Risky but usable | Blocked
review_state_ref: review-state.yml
---
```

Below the front matter, write the document body from the template in `.codex/skills/requirement-clarifier/references/requirements-template.md`. Read it before drafting or updating any `requirements.md`: it lists every section in order (Readiness Status through Open Questions), including the Success Metrics architecture, Avoid versus Non-goals, Contract Preservation, Decomposition Decision, Iteration Policy, Decision Boundaries, Verification Method with the OAC block, Artifact Handoff Contract, Ambiguity / Readiness Summary and the Planning Handoff text.

Use this separate review state. Add a review entry when that lens is required, invoked, pending, unavailable, or produced durable evidence. `artifact` is relative to the requirement directory unless an existing repository convention requires a repo-relative path.

```yaml
schema_version: requirement_review_state_v2
requirement_id: <requirement-id>
overall_status: SHIP | FINDINGS | BLOCKED_INVALID | BLOCKED_UNAVAILABLE | QUESTIONS_PENDING_USER | NOT_RUN

reviews:
  stress:
    status: NO_MATERIAL_QUESTIONS | APPLIED | QUESTIONS_PENDING_USER | BLOCKED_INVALID | BLOCKED_UNAVAILABLE | FALLBACK_SELF_STRESS_USED | NOT_RUN
    artifact: <path> | inline-transcript | none

  ac_specificity:
    status: AC_SPECIFICITY_SHIP | AC_SPECIFICITY_FINDINGS | AC_SPECIFICITY_BLOCKED_INVALID | AC_SPECIFICITY_BLOCKED_UNAVAILABLE | NOT_RUN
    artifact: <path> | inline-transcript | none

  implementation_expansion:
    status: EXPANSION_GUARD_SHIP | EXPANSION_GUARD_FINDINGS | EXPANSION_GUARD_BLOCKED_INVALID | EXPANSION_GUARD_BLOCKED_UNAVAILABLE | FALLBACK_SELF_EXPANSION_USED | NOT_RUN
    artifact: <path> | inline-transcript | none

  adversary_review:
    status: ADVERSARY_SHIP | ADVERSARY_FINDINGS | ADVERSARY_BLOCKED_INVALID | ADVERSARY_BLOCKED_UNAVAILABLE | FALLBACK_SELF_ADVERSARY_USED | NOT_RUN
    artifact: <path> | inline-transcript | none

  shortcut_resistance:
    status: SHORTCUT_RESISTANCE_SHIP | SHORTCUT_RESISTANCE_FINDINGS | SHORTCUT_RESISTANCE_BLOCKED_INVALID | SHORTCUT_RESISTANCE_BLOCKED_UNAVAILABLE | FALLBACK_SELF_SHORTCUT_USED | NOT_RUN
    artifact: <path> | inline-transcript | none

  oac_review:
    status: OAC_SHIP | OAC_FINDINGS | OAC_NOT_APPLICABLE | OAC_BLOCKED_INVALID | OAC_BLOCKED_UNAVAILABLE | NOT_RUN
    artifact: <path> | inline-transcript | none

  post_draft:
    status: SHIP | FINDINGS | BLOCKED_INVALID | BLOCKED_UNAVAILABLE | pending-current-review | NOT_RUN
    artifact: <path> | inline-transcript | none
```

`requirement_review_state_v2` is the current schema for requirements created or updated by this skill and makes the implementation expansion review mandatory. Existing `requirement_review_state_v1` artifacts are legacy-compatible and are not retroactively required to add this review unless they are updated to v2 or already contain an `implementation_expansion` entry.

OAC uses the existing optional `oac_review` row in either v1 or v2; current-session invocation/readiness follows the OAC gate above without retroactive migration. Accepted OAC state requires an existing requirement-relative review artifact or `inline-transcript` referencing the preserved current reviewer conversation. Status/reference validation is structural only; independent inspection must confirm the actual transcript and applicability reasoning, and the applicable runtime contract must reach `OAC_SHIP`.

Validate persisted requirement artifacts before handoff:

```text
python3 .codex/skills/requirement-clarifier/scripts/requirement_artifacts.py --requirements-root requirements
```

If any required field remains unresolved, keep it under `Open Questions` and do not claim the requirement is final. If unresolved questions block planning or implementation, ask the next clarification question instead of writing a final requirements document.

## Post-SHIP Constraint Cost Advisory

After the requirement artifacts are persisted and validated, invoke the independent `requirement-constraint-cost-reviewer` only when `requirements.md` has `readiness_status: Ready` and `review-state.yml` has `overall_status: SHIP`. This advisory is downstream of Requirement SHIP and remains separate from the pre-SHIP `implementation-expansion-risk-reviewer` readiness gate.

The Clarifier/orchestrating owner supplies the complete shipped requirement, original user intent and provenance, relevant repository or upstream constraints, the complete set of valid clause references, and the repository's canonical requirement semantic hash. The reviewer returns typed output only. The Clarifier/orchestrating owner uses `scripts/post_ship_constraint_cost_artifact.py` to validate and persist that output at `requirements/<requirement-id>/reviews/post-ship-constraint-cost.*`; the read-only reviewer never writes the artifact itself. Semantic usefulness remains an independent reviewer judgment and must not be inferred by keyword or substring logic.

Use the artifact for the current canonical semantic hash as the idempotency record for the active completion session and its resume path. Reuse a terminal current-hash artifact. When none exists, attempt the review once and wait only within the existing bounded subagent timeout policy. Do not retry indefinitely or add a scheduler, queue, daemon, notification service, persistence service, or parallel lifecycle state machine.

Validate the returned status and schema against the role contract. Map malformed or contradictory output to `BLOCKED_INVALID`. Map actual reviewer unavailability, timeout, interruption, cancellation, or non-return to `BLOCKED_UNAVAILABLE`. Persist the terminal failure artifact with its actual cause. These statuses describe the advisory only: they do not change Requirement SHIP, revoke readiness, or block the already-selected handoff.

For both successful and failed review, the final handoff must explicitly show the advisory status, a concise summary, and the requirement-relative artifact path. Silently storing the artifact is insufficient. Findings and suggested relaxations are evidence for the human; they never change the shipped requirement or count as approval.

Present the human options `keep`, `revise`, and `defer` without choosing one. `keep` and `defer` preserve requirement content, the current semantic hash, and SHIP. Only an explicit human `revise` re-enters Requirement Clarifier. If that revision changes the canonical semantic payload, the new hash makes the prior advisory and any downstream approval stale under the existing freshness rules.

This typed lifecycle contract is the deterministic integration surface; the prose above supplies its semantic interpretation:

```toml
[post_ship_constraint_cost_review]
reviewer_role = "requirement-constraint-cost-reviewer"
required_readiness_status = "Ready"
required_overall_status = "SHIP"
hash_authority = "canonical_requirement_semantic_hash"
artifact_path = "requirements/<requirement-id>/reviews/post-ship-constraint-cost.*"
reuse_terminal_current_hash_artifact = true
max_attempts_without_current_hash_artifact = 1
wait_policy = "existing_bounded_subagent_timeout"
show_status_summary_and_path_in_final_handoff = true
blocks_requirement_ship = false
blocks_selected_handoff = false
terminal_statuses = ["NO_MATERIAL_FINDINGS", "FINDINGS", "BLOCKED_INVALID", "BLOCKED_UNAVAILABLE"]
unavailable_causes = ["unavailable", "timeout", "interruption", "cancellation", "non_return"]
unavailable_status = "BLOCKED_UNAVAILABLE"
invalid_output_status = "BLOCKED_INVALID"
human_options = ["keep", "revise", "defer"]
reviewer_may_apply_human_option = false
keep_effect = "preserve_requirement_hash_and_ship"
defer_effect = "preserve_requirement_hash_and_ship"
revise_effect = "reenter_requirement_clarifier"
semantic_revision_effect = "new_hash_stales_prior_advisory_and_downstream_approval"
pre_ship_reviewer_role = "implementation-expansion-risk-reviewer"
post_ship_reviewer_replaces_pre_ship_reviewer = false
artifact_validator = ".codex/skills/requirement-clarifier/scripts/post_ship_constraint_cost_artifact.py:validate_terminal_artifact"
reviewer_output_classifier = ".codex/skills/requirement-clarifier/scripts/post_ship_constraint_cost_artifact.py:classify_reviewer_output"
runtime_failure_classifier = ".codex/skills/requirement-clarifier/scripts/post_ship_constraint_cost_artifact.py:classify_runtime_failure"
artifact_persister = ".codex/skills/requirement-clarifier/scripts/post_ship_constraint_cost_artifact.py:persist_terminal_artifact"
handoff_renderer = ".codex/skills/requirement-clarifier/scripts/post_ship_constraint_cost_artifact.py:render_handoff_envelope"
```

## Evaluation Contract Route Decisions

Before the final response, read `.codex/skills/requirement-clarifier/references/evaluation-routes.md` and classify the selected handoff route with its typed table. `goal_bootstrap`, `goal_resume` and `direct_plan` require the canonical `evaluation-contract-gate`: after relevance decisions and Requirement `SHIP`, write `requirements/<requirement-id>/evaluation/review-obligations.yml` (one row per minimum lens: security, performance, ux, devex) bound to the accepted requirement semantic hash, classifying the security lens by the concrete-boundary rule in that file. `design`, `decision` and `standalone` record the gate as not required until Plan is selected. This skill never generates the contract or approves its semantics.

## Handoff Routing

Recommend exactly one primary next step:

- Use `design-consultation` when product, UI/UX, frontend, visual language, IA, design-system, or interaction decisions need a durable `DESIGN.md` contract first.
- Use `problem-solution-fit` when goal, problem value, alternatives, or whether to pursue the solution remains unresolved or has been invalidated.
- Use `solution-refiner` when an already selected idea needs refinement of its mechanism, scope, dependencies, or failure handling.
- Use `scenario-brake` when state paths, recovery, entry paths, edge cases, or scenario separation are the dominant risk.
- Use `grill-me` when a selected idea still has critical unresolved design concepts, examples, or business rules that need an interactive interview before requirements can be accepted.
- Use `architecture` to write `requirements/<requirement-id>/architecture.md` before the plan only when the owner explicitly asks for a design document (owner 2026-12-12). Do not route there on your own judgment; when the ACs leave a direction-setting choice open (agent versus code, a new program versus an existing owner's tool), you may say so in one line of the completion report.
- Use `direct implementation plan` only when the feature is small, low-risk, and all required fields are explicit and testable.

Do not route to implementation when Readiness Status is `Blocked`.

## Anti-Patterns

- Naming unavailable or ambiguous skills as authoritative next steps.
- Treating a strong-looking requirements template as sufficient when non-goals, decision boundaries, verification, or residual risk are still vague.
- Over-specifying procedural code steps instead of outcome thresholds and concrete artifacts.
- Treating all metrics as hard pass/fail gates, causing constraint explosion and exploration paralysis.
- Defining metrics lacking causal links to natural language objectives, enabling Goodhart gaming.
- Accepting self-reported checklist assertions instead of independent verification and typed evidence.
- Substituting alive/connected status, unit-test results, selected favorable counts, or contract-stage `OAC_SHIP` for the future required runtime observations/report; inventing OAC thresholds or allowing unmeasured required metrics to PASS.
- Permitting shortcut substitutions, surrogate tasks, search-space collapses, quantity gaming, or post-hoc mechanism rationalization that displace intended capabilities.
- Conflating Avoid (Anti-goals) with Non-goals (Out of Scope).
- Constraining agent implementation freedom (`Search Freely`) without a concrete expansion risk or accepted guardrail.
- Asking the user for facts that local repo evidence can answer.
- Finalizing from inferred fields without labeling assumptions or preserving open questions.
- Claiming reviewer approval from prose, substring matches, or an unavailable reviewer fallback.
- Marking `Ready` without satisfying all applicable R1–R7 review obligations with recorded evidence.
- Violating execution dependency rules (e.g. evaluating fine-grained ACs or scope guardrails before core intent and ambiguity stabilize).
- Unilaterally rejecting or deferring reviewer findings without independent arbiter validation or explicit user confirmation.
- Adding generic or speculative guardrails that constrain necessary implementation discretion without a concrete expansion risk.
- Treating `requirement-stress-questioner` output as approval, or marking `Ready` while material stress questions remain unresolved.
- Creating execution plans, implementation details, or `contracts.md` from this skill.
- Assuming a skill is usable simply because it appears in an installed skillpack without repo-level verification of behavior or evidence contract.


## Stop Rules

Stop clarifying and synthesize when:

- All required fields are explicit and testable.
- Remaining uncertainty would not materially change scope, verification, safety, or handoff.
- The user asks to stop, in which case preserve residual risk and open questions.
- The depth budget is reached, in which case write only a `Risky but usable` or `Blocked` document depending on unresolved gaps.

Never hide residual risk to make the requirement look complete.
