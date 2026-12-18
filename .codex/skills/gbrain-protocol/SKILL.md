---
name: gbrain-protocol
description: "Use when Codex needs to operate GBrain memory: discover sources, search or read pages, write durable notes, verify saved memory, or teach another agent how to use GBrain memory safely."
---

# GBrain Protocol

Use GBrain as the user's durable memory system. This skill is for source-aware
memory work, not generic note taking.

## Contract

A GBrain task is complete only when:

- the target source is identified before source-sensitive reads or any write;
- memory answers are based on fetched GBrain content, not recall alone;
- named-source or user-supplied path lookups prove the source-local slug or
  source-root file inventory before summarizing results;
- writes use durable page shape with frontmatter and source citation;
- relationship, timeline, fact, or decision writes use page structures and
  extraction paths GBrain can index;
- project Task Card writes follow [Project Task Card Memory](./references/project-task-cards.md);
- source-bound operations use a tool or CLI path that can actually target that
  source;
- every write is read back and checked with a distinctive phrase.

Do not assume AI Notes is the whole brain. Known source ids may include
`default`, `projects`, `ai-notes`, `business-notes`, and `mindset-notes`, but
live source state is authoritative.

## Brain Data Model

Do not treat "the brain" as one flat document store. GBrain has several
retrieval surfaces:

- `pages`: knowledge document units, usually one markdown file per slug.
- `content_chunks`: searchable chunks derived from page body text.
- `takes`: typed claims extracted from pages, including `take`, `fact`, `bet`,
  and `hunch` rows with holder, weight, and time metadata.
- `facts`: personal hot memory and structured page facts, such as events,
  preferences, commitments, beliefs, factual claims, and metric claims.
- `graph`: page/entity slug relationships derived from links and structured
  edges.
- `timeline_entries`: dated events attached to pages/entities.

Markdown pages are the canonical source for user-authored page content and
fenced take/fact tables. Database tables are indexes and operational views over
that content. A page write is not the same as a take write: a take must appear
in the `takes` surface, usually through a `## Takes` fence plus extraction or a
dedicated takes command. A metric or personal fact must appear in the `facts`
surface, usually through a `gbrain:facts` table plus extraction or a
facts-capable tool.

## Retrieval Surface Selection

Do not assume `gbrain search` searches every brain surface.

- Use `gbrain search` or `gbrain query` for page/chunk retrieval.
- Use `gbrain get` after retrieval to inspect page content before
  relying on it.
- Use `gbrain takes list/search` for typed
  claims in the `takes` table.
- Use `gbrain recall` for hot-memory facts from conversations.
- Use `gbrain graph-query`, `gbrain graph`, or `gbrain backlinks` for
  slug/entity link traversal.
- Use `gbrain timeline` for dated events attached to a slug/entity.
- Use `gbrain think` when the answer should synthesize across
  pages, takes, graph evidence, and temporal context.

When a user asks whether something is saved "in takes", verify via the takes
surface, not only by reading the page body. Treat the takes surface as a typed
claim index, not as ordinary page text. When a user asks a broad memory
question, combine the appropriate surfaces instead of assuming page search is
complete.

When the question is about who or what is connected to a slug, who mentioned it,
dependencies, supersession, blockers, or adjacent entities, include graph or
backlink retrieval. When the question is about how a person, company, project,
or topic changed over time, include timeline retrieval.

## Tool Selection

Use the GBrain CLI for all retrieval, including source discovery, search,
page reads, takes, recall, graph/backlink traversal, timeline, synthesis, and
read-back/search verification after writes. Do not use GBrain MCP tools for
these operations, even when they are available. If the CLI is unavailable or
fails, report the problem; do not silently fall back to MCP.

For writes, MCP `put_page` may be
source-bound by the server context and may not expose `source_id`; if the user
named a specific source and the MCP surface cannot enforce it, use CLI with
`--source <source-id>`.

Use [CLI Retrieval And Write Usage](./references/cli-and-mcp.md) for exact commands and
tool selection details.

## Workflow

1. Discover sources with `gbrain sources list`.
2. Resolve the target source from the user's wording, live source state, and
   current path patterns.
3. If the user names a source, path, slug, or exact document family, run the
   named-source lookup path below before using broad or federated results.
4. Select the retrieval surface that matches the question: pages/chunks, takes,
   hot-memory facts, graph relationships, backlinks, timeline events, or
   synthesis.
5. For topic discovery, use the broad-to-final retrieval path below: collect a
   wide candidate pool, filter and rerank it, open the strongest candidates,
   then return the final set, usually capped at 10 pages unless the user asks
   otherwise.
6. Treat semantic search ranking as recall assistance, not as proof that the
   relevant document set is complete.
7. Read relevant pages with `gbrain get`.
8. For writes, choose source, slug, type, and page shape before writing.
9. For project Task Card writes, use [Project Task Card Memory](./references/project-task-cards.md) before writing.
10. For decision graph writes, use [Decision Graph Pages](./references/decision-pages.md) before writing.
11. Write with `put_page` only when its source context is acceptable; otherwise
   write with `gbrain capture --file` or `gbrain put --source`.
12. Verify by reading the page back and searching for a distinctive phrase.

## GBrain Think Discipline

`gbrain think` is synthesis plus a retrieval attempt. It is not a replacement for source-aware completeness search.

When the user asks to use "GBrain think", run `gbrain think` as a synthesis tool, then
inspect its retrieval diagnostics: `pagesGathered`, `takesGathered`, `graphHits`,
warnings, and synthesis status.

If `think` gathers zero pages, gathers no takes, or synthesis fails, do not conclude that no relevant memory exists. Treat that result only as evidence
about the `think` invocation, then run the Broad-To-Final Retrieval path: exact
search, natural-language query, source-bound search, source list/inventory,
local source-root `rg` when available, synonym, translation, adjacent-concept
searches, and opened-page confirmation.

In the answer, distinguish the think synthesis result, direct matches, related
pages, and source, indexing, or model-key gaps.

## Named Source And Path Lookup

Use this path whenever the user says "AI Notes", "business notes", names a
source id, provides a slug, provides a file path inside a source root, or says
you missed a specific document. You must immediately force the named source path and perform source-bound candidate discovery (such as `gbrain search "<topic>" --source <source-id>`) rather than using default or federated-only search.

1. Confirm live source state with `gbrain sources list` or
   `gbrain sources current --source <source-id> --json`.
2. If the user supplied a source-root file path, derive the repo-like slug from
   that path and read it with `gbrain get <slug> --source <source-id>` before any broad summary.
3. Run source-bound candidate discovery, not only federated search:
   `gbrain search "<topic>" --source <source-id>`, `gbrain list --source
   <source-id>`, and when the source exposes a local root, `rg --files
   <source-root>` plus focused `rg -n` over markdown files.
4. Read every obvious title, slug, or path match before deciding the relevant
   set is complete. If semantic search and file inventory disagree, trust the
   source-bound `gbrain get` or source-root file inventory enough to inspect the
   candidate, then cite the page that was actually read.
   Use source-root `rg` only for candidate discovery; promote a result only
   after opening and inspecting the page or file.
5. In the answer, distinguish direct matches, related notes, and source or
   indexing gaps. Do not present broad/federated top hits as "the" result set
   for a named source.

## Broad-To-Final Retrieval

Use this path for "find documents about X", "look up notes on X", and cases
where the user expects recall rather than a single exact page.

1. Collect broadly from multiple signals: semantic search/query, source-bound
   search for named sources, `gbrain list --source <source-id>`, slug/title inventory scan,
   backlink-like references visible in fetched pages, and source-root filename/body
   inventory when a local source root is available.
2. Normalize candidates by source id and slug/path. Deduplicate aliases before
   ranking so one popular document does not crowd out adjacent notes.
3. Filter obvious non-matches using title, slug, tags/frontmatter, snippets, and
   user-specified source constraints. Keep borderline candidates for inspection
   when the user's wording is broad or ambiguous.
4. Rerank the remaining candidates by directness to the user's topic, source
   match, title/path evidence, snippet evidence, recency when relevant, and link
   proximity from already relevant pages.
5. Open and inspect enough top candidates with `gbrain get` or direct source
   file reads to confirm substance. Do not finalize a top result from title or snippet alone.
6. Return roughly the top 10 relevant pages by default. If fewer than 10 are actually relevant,
   say so; if more than 10 are strong matches, return the top 10 plus a short
   note about additional candidates.

## Source Selection

Use the source the user names after verifying it exists:

- "AI Notes" -> `ai-notes`
- project Task Cards -> `projects`
- "business notes" -> `business-notes`
- "mindset notes" -> `mindset-notes`
- "GBrain usage", GBrain protocol notes, or GBrain operating knowledge ->
  `gbrain-usage` when present
- Wealth OS, personal wealth context, decision checklists -> usually `default`

If the user asks a general memory question, start with the current/default or
federated behavior and narrow based on evidence. If multiple sources could be
right and the write target would matter, ask a concise clarification before
writing.

Use [Source Path Patterns](./references/source-path-patterns.md) before choosing
a slug prefix.

## Writing

Brain pages are durable compiled truth. They should have one primary subject,
concise frontmatter, dense useful content, deterministic links, and an explicit
source citation such as `[Source: User, 2026-06-24]`.

Preserve the user's original wording when the wording carries the insight. Do
not write assistant narration or raw chat dumps unless the user explicitly asks
for that artifact.

Use [Page Writing Rules](./references/page-writing.md) for frontmatter and page
quality requirements, including GBrain link, timeline, and facts table shapes.
Use [Decision Graph Pages](./references/decision-pages.md) for decision pages,
decision statuses, relation types, and graph-link conventions.

## Verification

After every write:

1. Read the saved page back with `gbrain get <slug> --source <source-id>`.
2. Confirm the intended source id when the tool or CLI reports it.
3. Confirm slug, title, and type.
4. Search with `gbrain search "<distinctive saved phrase>" --source <source-id>`.
5. Fix write-result warnings about unresolved frontmatter, links, or timeline
   extraction before reporting success.

Use CLI for verification regardless of whether the write used CLI or MCP. If
the write succeeded but CLI verification cannot run, report the verification gap.

## Output Format

When answering from GBrain, cite pages as `<source-id>:<slug>` when source id is
available. When saving memory, report the source, slug, and verification result
briefly.

## Anti-Patterns

- Using GBrain MCP for retrieval or write verification, or silently falling
  back to MCP after a CLI failure.
- Writing to `ai-notes` just because the topic mentions AI.
- Treating source path snapshots as authoritative without live source discovery.
- Answering a named-source or exact-path lookup from federated search results
  without source-bound slug/path inventory and `gbrain get`.
- Using MCP `put_page` for a user-named source when the MCP call cannot enforce
  that source.
- Treating `gbrain search` as evidence across pages, takes, facts, graph, and
  timeline surfaces without querying the relevant surface directly.
- Treating `gbrain think` zero gathered pages or synthesis failure as proof that
  no relevant durable memory exists.
- Writing decision dependencies, blockers, supersession, or conflicts only as
  prose when the user wants a decision graph.
- Writing metric facts without the required `gbrain:facts` columns or without
  verifying the facts-capable index when the task depends on the facts surface.
- Answering a memory question from model memory without GBrain retrieval.
- Claiming a write is complete without read-back plus distinctive phrase
  verification.
- Creating broad duplicate pages when an existing page should be updated.

## References

- [CLI Retrieval And Write Usage](./references/cli-and-mcp.md)
- [Decision Graph Pages](./references/decision-pages.md)
- [Page Writing Rules](./references/page-writing.md)
- [Project Task Card Memory](./references/project-task-cards.md)
- [Source Path Patterns](./references/source-path-patterns.md)
