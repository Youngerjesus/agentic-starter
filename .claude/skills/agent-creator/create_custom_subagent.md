# Creating a Custom Claude Code Subagent

## File Layout

Create one file: `.claude/agents/<agent-name>.md`. Claude Code registers every
project subagent found there; there is no separate registry. The `name` in the
frontmatter must equal the file name without `.md`.

## Naming

- Use lowercase hyphenated ids such as `security-reviewer` or `docs-editor`.
- Keep the name tied to one responsibility.

## Minimal Template

```markdown
---
name: <agent-name>
description: "One-sentence routing hint that says what this agent does and when to use it."
model: opus
effort: high
disallowedTools: Edit, Write, NotebookEdit
---

You are a focused reviewer for <domain>.

Responsibilities:
- ...

Constraints:
- ...
```

## Repository Model Policy

- `model: opus` for every role.
- `effort: medium` for implementers, explorers, and orchestrators; `effort: high`
  for reviewers, arbiters, verifiers, and other review-side roles.
- Read-only roles list `disallowedTools: Edit, Write, NotebookEdit`. Leave it out
  for roles that implement changes. Use `tools:` instead when the role needs an
  explicit allow-list.
- Subagents can start nested subagents with the `Agent` tool up to the depth set by
  `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` in `.claude/settings.json`. Add `Agent` to
  `disallowedTools` for a leaf role that must never delegate.

## Design Checklist

- The description says when to use the role, not just what it is.
- The instructions define what the agent must avoid.
- The tool restrictions match the job.
- The output format is explicit when reviews or reports are expected.
- The role does not duplicate an existing built-in or project role without a clear reason.
