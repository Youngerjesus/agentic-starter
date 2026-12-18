---
name: agent-creator
description: Guide for creating effective custom subagents in Claude Code. Use when a user wants a new specialized agent role for a repeatable task, domain, or review workflow.
---

# Agent Creator

This skill provides guidance for creating effective custom subagents in Claude Code.

reference @./create_custom_subagent.md

## Core Principles

1. Focus the agent on one clear job.
2. Make the description specific enough that Claude knows when to route to it.
3. Give the agent only the tools and permissions it needs.
4. Prefer a role-specific system prompt (the agent file body) over long parent prompts.

## Workflow

1. Clarify the agent's role, boundaries, and expected outputs.
2. Choose whether it should be read-only, implementation-focused, or mixed.
3. Create a dedicated Markdown role file `.claude/agents/<agent-name>.md`; the file itself registers the role.
4. Explain when the role should be invoked and when it should not.

## Anti-Patterns

- Duplicating an existing role without a distinct responsibility.
- Giving a role tools or permissions beyond its stated job.
