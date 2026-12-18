# GBrain Page Writing Rules

Use this reference when creating or updating GBrain pages.

## Page Shape

A good GBrain page is durable compiled truth:

- one primary subject;
- concise title;
- concrete facts or preserved original wording;
- short paragraphs;
- deterministic links;
- explicit source citation.

Do not write assistant narration. The page should not say "I created this" or
"Here is a summary."

## Frontmatter

Use frontmatter fields that are factual and useful for retrieval:

```yaml
---
type: concept
title: Example Title
date: 2026-06-24
tags:
  - ai-agents
source_note: User-provided text
captured_via: claude
---
```

Avoid ambiguous frontmatter keys that GBrain may treat as page references unless
the value is a real page reference. Prefer `source_note` for plain provenance
text.

## Source Citation

Use exact dates:

```markdown
[Source: User, 2026-06-24]
```

For external material, cite the actual URL or source metadata if available. Do
not invent URLs.

## Preserving User Material

When the user provides a guide, framework, essay, or original thinking:

- preserve the user's actual wording when the wording carries insight;
- remove surrounding assistant chatter if it is not part of the intended note;
- keep headings and structure when useful;
- do not over-summarize away the user's terminology.

## Links And Graph Edges

Use deterministic page links when a relationship belongs in durable authored
content. GBrain recognizes normal markdown links and Obsidian-style wiki links:

```markdown
Met with [Alice](people/alice) about [Acme](companies/acme).
Met with [[people/alice|Alice]] about [[companies/acme|Acme]].
```

After adding page links that should feed the graph layer, run extraction when
the task requires the graph index to be current:

```bash
gbrain extract links
gbrain extract all
```

Direct edge commands are also available when the requested artifact is the graph
edge itself:

```bash
gbrain link people/alice companies/acme --link-type works_at
gbrain link people/alice meetings/demo-day --link-type attended
```

Verify graph-sensitive writes with `gbrain backlinks <slug>`, `gbrain graph
<slug>`, or `gbrain graph-query <slug> --type <type>` as appropriate.

## Timeline Shape

For events that belong in a page body and should be extractable into timeline
entries, use dated lines like:

```markdown
- **2026-06-01** | Alice met Acme about seed round
- **2026-06-15** - Acme reported $50k MRR
```

Then run `gbrain extract timeline` or `gbrain extract all` when the task needs
the timeline index updated. If the user asks to add a timeline event directly,
use:

```bash
gbrain timeline-add companies/acme 2026-06-01 "Met Alice about seed round"
```

Verify timeline-sensitive writes with `gbrain timeline <slug>`.

## Facts Table Shape

Use a `gbrain:facts` fenced table when the user provides structured facts,
commitments, beliefs, preferences, events, or metric claims that should be
eligible for the facts surface.

```markdown
<!--- gbrain:facts:begin -->
| # | claim | kind | confidence | visibility | notability | valid_from | valid_until | source | context | claim_metric | claim_value | claim_unit | claim_period |
|---|-------|------|------------|------------|------------|------------|-------------|--------|---------|--------------|-------------|------------|--------------|
| 1 | MRR hit $50K in Jan 2026 | fact | 1.0 | private | high | 2026-01-15 |  | OH transcript |  | mrr | 50000 | USD | monthly |
<!--- gbrain:facts:end -->
```

Required default columns:

- `#`: row number.
- `claim`: fact or claim sentence.
- `kind`: `event`, `preference`, `commitment`, `belief`, or `fact`.
- `confidence`: number from `0` to `1`.
- `visibility`: `private` or `world`.
- `notability`: `high`, `medium`, or `low`.
- `valid_from`: date the claim starts being valid.
- `valid_until`: date the claim ends or is superseded; leave blank when open.
- `source`: provenance.
- `context`: short supplemental context.

Metric columns are optional but should be present when the fact is a measurable
claim: `claim_metric`, `claim_value`, `claim_unit`, and `claim_period`.

When the task depends on the facts surface, verify through a facts-capable tool
or report the verification gap. Reading the page body alone proves the table was
saved, but not that the facts index contains the rows.

## Verification

After writing:

1. Read the page back.
2. Confirm the source id when the tool or CLI reports it.
3. Confirm slug and title/type.
4. Search for a distinctive phrase.
5. Fix unresolved or incorrect frontmatter/link extraction if the write result
   reports it.
