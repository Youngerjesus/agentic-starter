# GBrain CLI Retrieval And Write Usage

Use this reference for GBrain CLI retrieval commands and source-aware writes.

## Use CLI For All Retrieval

Use CLI for source discovery, search, page reads, takes, recall, graph/backlink
traversal, timeline, synthesis, and verification after writes. GBrain MCP
retrieval tools must not be used even when available. If CLI is unavailable or
fails, report the problem instead of silently switching to MCP.

The commands below cover the retrieval surfaces. For an operation or option
not shown here, inspect `gbrain --help` or the relevant subcommand's `--help`
before using it.

Always inspect returned source metadata when present. Cite retrieved pages as
`<source-id>:<slug>` when possible.

## CLI Commands

Source discovery:

```bash
gbrain sources list
gbrain sources current --json
gbrain sources current --source <source-id> --json
```

Reads:

```bash
gbrain search "keyword or entity"
gbrain query "natural language question"
gbrain ask "natural language question"
gbrain get <slug>
gbrain list --type <type>
```

`gbrain ask` is an alias for `gbrain query`.

Surface-specific retrieval:

```bash
gbrain takes list "claim or entity"
gbrain takes search "claim or entity"
gbrain recall "person, preference, event, or commitment"
gbrain graph-query "<slug-or-entity>"
gbrain graph "<slug-or-entity>"
gbrain backlinks "<slug-or-entity>"
gbrain timeline "<slug-or-entity>"
```

Use `gbrain takes list/search` for typed claims, `gbrain recall` for
conversation-derived hot-memory facts, and `gbrain graph-query` for page/entity
relationships. Page/chunk search does not prove that these other surfaces lack
matches.

Use `gbrain graph` for a broad neighborhood traversal, `gbrain graph-query` for
typed or directional edge traversal, `gbrain backlinks` to find pages that
mention or point at a slug, and `gbrain timeline` for dated events attached to a
slug/entity.

Think/synthesis:

```bash
gbrain think "<question>"
```

Use `gbrain think` for synthesis over retrieved evidence, not as exhaustive
search. After every `think`, inspect gathered page, take, and graph counts plus
warnings. If gather is empty or synthesis fails, continue with broad-to-final
retrieval.

Reads with explicit source:

```bash
gbrain search "keyword or entity" --source <source-id>
gbrain query "natural language question" --source <source-id>
gbrain get <slug> --source <source-id>
gbrain list --source <source-id>
```

Named source or path lookup:

```bash
gbrain sources list
gbrain sources current --source <source-id> --json
gbrain get <slug-derived-from-source-root-path> --source <source-id>
gbrain search "keyword or entity" --source <source-id>
gbrain list --source <source-id>
rg --files <source-root>
rg -n --glob '*.md' -i "keyword|related phrase" <source-root>
```

If the user gives a file path inside a source root, derive the slug from the
path relative to that root and read it with source-bound `gbrain get` before
summarizing semantic search results. Use source-root `rg` only for candidate
discovery; promote a candidate to an answer by reading the GBrain page or the
source file directly and citing the page/source id.

Broad-to-final retrieval flow:

```bash
gbrain search "broad topic"
gbrain query "natural language version of broad topic"
gbrain search "broad topic" --source <source-id>
gbrain list --source <source-id>
rg --files <source-root>
rg -n --glob '*.md' -i "topic|synonym|related phrase" <source-root>
gbrain get <candidate-slug> --source <source-id>
```

Use the broad commands to build a candidate pool, then filter and rerank by
source, title/path, tags/frontmatter, snippets, links, and user constraints.
Open the strongest candidates before final ranking, then return the final top 10 relevant pages by default.

Writes:

```bash
gbrain capture --file <file.md> --source <source-id> --slug <slug> --type <type>
gbrain put <slug> --source <source-id> < file.md
```

MCP is permitted for writes only under the existing source-bound write policy.
MCP `put_page` does not expose `source_id` on every client surface. Treat it as
safe only when the server context is already the intended source or when the
write target is not source-sensitive. Use the CLI write commands above when
the user names a source and MCP cannot enforce that source. After an MCP write,
read back and search through CLI using the verification commands below.

Graph and timeline writes:

```bash
gbrain link <from-slug> <to-slug> --link-type <type>
gbrain unlink <from-slug> <to-slug> --link-type <type>
gbrain timeline-add <slug> <YYYY-MM-DD> "event text"
```

Prefer markdown links and timeline lines in the canonical page when the
relationship or event belongs in durable authored content. Use explicit
`gbrain link` or `gbrain timeline-add` when the user asks to add a graph edge or
event directly, or when updating the DB edge/timeline layer is the requested
artifact.

Verification:

```bash
gbrain get <slug> --source <source-id>
gbrain search "<distinctive saved phrase>" --source <source-id>
```

## Source Selection

Use the source the user named. If the user did not name a source, start with the
resolved/default source or broad search. Do not force `ai-notes` unless the user
asked for AI Notes or the content clearly belongs in that collection.

Use `ai-notes` for the user's AI Notes collection after verifying it exists:

```bash
gbrain sources current --source ai-notes --json
```

## Local-Only/Admin Operations

Use CLI for operations that touch local files, embeddings, extraction,
maintenance, or setup:

```bash
gbrain sync --source <source-id>
gbrain embed --stale --source <source-id>
gbrain extract links
gbrain extract timeline
gbrain extract all
gbrain doctor
gbrain dream
gbrain autopilot
gbrain init
```

Do not route local-only/admin operations through remote MCP.

## PGLite Owner Safety

If `gbrain serve` already owns a PGLite brain, do not directly instantiate the
PGLite engine from custom code. Use normal CLI commands for retrieval; the MCP
write rules above still apply. Direct engine opens can stall on the file lock.
