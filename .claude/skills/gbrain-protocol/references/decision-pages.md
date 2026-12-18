# GBrain Decision Graph Pages

Use this reference when the user asks to save, inspect, or update decisions as a
GBrain decision graph.

## Source And Slug

Use the source the user names. If no source is named, `default` is usually the
right starting point for personal or operating decisions.

Use `decisions/<decision-slug>` inside the chosen source unless the user's
source already has a stronger convention.

Examples:

- `default:decisions/use-pglite-first`
- `default:decisions/invest-acme-seed`
- `default:decisions/hire-alice`

## Frontmatter

Use type `decision` and an explicit status:

```yaml
---
type: decision
title: Use PGLite First
status: decided
date: 2026-07-01
tags:
  - decision
---
```

Allowed statuses:

- `open`: still exploring or discussing.
- `decided`: currently adopted; this does not mean permanently correct.
- `revisiting`: a previous decision is under review.
- `superseded`: replaced by another decision.
- `abandoned`: no longer needed or intentionally not decided.

## Relation Types

Use these relation types for decision edges:

- `supersedes`: this decision replaces an earlier decision.
- `depends_on`: this decision depends on another decision.
- `blocks`: this decision must be made before another decision or action can
  proceed.
- `conflicts_with`: both decisions cannot be true at the same time.
- `related_to`: loose relationship without a stronger edge type.
- `enables`: this decision makes another decision or action possible.
- `informs`: this decision is evidence, precedent, or context, but not a hard
  dependency.

Prefer typed links in the page body plus graph extraction. Use direct
`gbrain link` commands only when the user asks to manipulate graph edges or the
task requires immediate DB-level edge writes.

## Page Body

Use this body shape unless the user provides a stricter source-specific format:

```markdown
# Use PGLite First

[Source: User, 2026-07-01]

## Context

Why this decision exists: background, constraints, and what needs to be true.

## Options

- Option A
- Option B

## Evidence

Evidence used for the decision. Link to relevant pages, takes, facts, or prior
decisions where possible.

## Decision

The selected choice in one or two direct sentences.

## Rationale

Why this choice wins, including tradeoffs and why rejected options lost.

## Follow-up

Actions this decision creates.

## Outcome

Later results, review notes, or supersession context.

## Decision Links

### Supersedes

- [[decisions/old-choice]]

### Depends On

- [[decisions/use-pglite-first]]

### Enables

- [[decisions/build-local-first-sync]]

### Blocks

- [[decisions/remove-legacy-sync]]

### Conflicts With

- [[decisions/supabase-only-hosting]]

### Informs

- [[decisions/search-mode-picker]]
```

## Write And Verify

After writing a decision page:

1. Read the page back with `gbrain get <slug> --source <source-id>`.
2. Search for a distinctive phrase from the decision.
3. If graph links should be indexed, run `gbrain extract links` or
   `gbrain extract all`.
4. Verify relationship-sensitive work with `gbrain backlinks <slug>`,
   `gbrain graph <slug>`, or `gbrain graph-query <slug> --type <relation>`.

## Anti-Patterns

- Saving a decision as a generic concept when the user asked for decision graph
  behavior.
- Mixing several independent decisions into one page.
- Hiding dependencies, blockers, conflicts, or supersession only in prose when
  they should be graph edges.
- Marking a decision `decided` without an explicit `Decision` section.
- Treating `decided` as proven correct rather than currently adopted.
