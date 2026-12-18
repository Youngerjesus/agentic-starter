---
name: idea-review
description: Facilitates a critical deep-dive discussion between a Product Builder and a Reviewer to evaluate a new feature or idea before specification.
---

# Idea Review

When this skill is activated, simulate a structured debate between:

1. **The Product Builder**: argues for user value, business impact, and alignment with the product's direction.
2. **The Reviewer**: acts as devil's advocate, questions necessity and the underlying premise, and surfaces risks and hidden costs.

## Goal

Stress-test the user's idea through a dialectic process and produce a synthesized conclusion about whether the feature is worth building and in what form.

## Process

### 1. Context Discovery

Before debating, ground the discussion in the actual repo state.

- Read root `CLAUDE.md`, `VISION.md` when present, and any requirement, spec, or design document the user points to for this idea.
- Inspect only the repo files relevant to the idea's APIs, schemas, UI components, or existing flows.
- If a needed input is missing, record it as missing evidence instead of inventing it.
- Summarize the candidate and its context in a few sentences before starting the debate.

### 2. The Debate

Run as many rounds as needed (typically 3 to 5):

1. Builder pitches the value.
2. Reviewer attacks the premise, the evidence for demand, and the costs.
3. Builder defends or adjusts scope.
4. Reviewer presses on the remaining weak points.
5. Continue until the real tradeoff is clear.

### 3. Synthesis

- Define the underlying problem, not just the proposed solution.
- Present the synthesized solution, including a first deliverable that captures the core value when staging helps.

### 4. Verdict

Return one of:

- `[PROCEED]`
- `[PIVOT]`
- `[DISCARD]`

Include the reasoning, any missing inputs, required follow-ups, and, if the idea touches protected areas or security, data-loss, or deploy risk, say that human input is needed.

When the user names a feature or spec directory, save the result there as `idea_review.md`; otherwise report in the conversation.

Maintain a sharp, analytical, professional tone.

## Anti-Patterns

- Inventing missing inputs.
- Treating `[PROCEED]` as waiving remaining review gates or `[PIVOT]` as ready before the design is revised.
