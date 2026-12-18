---
name: how
description: Explain how a codebase function, subsystem, or architectural layer works, including runtime flow, ownership, and placement questions, by tracing the implementation read-only.
---

# How

Use this skill for questions such as “how does X work?”, “where should this live?”, “which package owns this?”, and “is this the right layer?”. Build a working mental model from current code, at the depth a senior engineer needs to begin working in the area. For the motivation behind a decision, explain only what the code or an applicable source establishes; do not invent historical reasons.

This is a read-only explanation workflow. It does not implement changes, choose a new architecture, or replace implementation-oriented `context-loading`.

## Workflow

1. **Scope the question.** Read the direct task source and relevant repository instructions. If the scope is ambiguous, state a reasonable interpretation and proceed so the user can redirect. Prefer the simple path when uncertain.
2. **Choose the investigation path.**
   - **Simple:** one function, small utility, single module, or narrow placement question. Spawn one read-only `default` subagent to investigate and write the explanation in one pass using [Explainer Prompt](./references/explainer-prompt.md), omitting the explorer-findings section.
   - **Complex:** a subsystem across files, packages, or services, or a cross-cutting architectural question. Divide it into 2–4 distinct investigation angles. Spawn the `explorer` subagents in parallel, each with a specific angle and [Explorer Prompt](./references/explorer-prompt.md). After all findings arrive, spawn one read-only `default` explainer subagent using [Explainer Prompt](./references/explainer-prompt.md) and include every explorer report.
3. **Use Codex delegation.** Use `collaboration.spawn_agent` with `agent_type: "explorer"` for complex-path investigators and `agent_type: "default"` for the explainer. Tell every agent its work is read-only. Leave `model` unset so Codex uses the current configured model; do not carry over model slugs or `pstack-models.mdc` routing from another host. Assign distinct investigation angles, and use `collaboration.wait_agent` for results. If delegation is unavailable, perform the same bounded read-only investigation directly and disclose that fallback in the answer.
4. **Reconcile the evidence.** The explainer resolves overlaps or contradictions by inspecting the relevant code directly. Treat agent reports as leads, not authority. Identify paths that could not be traced and distinguish observed behavior from inference.
5. **Present the explanation.** Use the explainer's result with only light edits for clarity and conversation context. Include the applicable sections from Overview, Key Concepts, How It Works, Where Things Live, and Gotchas. Cite concrete files, symbols, and useful line numbers. Add a diagram only when it clarifies a multi-component flow.

## Output Expectations

- Start with what the component does and the entry point or ownership boundary that orients the reader.
- Trace the meaningful runtime or data path, including decision points and handoffs.
- Explain placement questions using the actual package boundaries and callers found in code.
- Keep the explanation cohesive rather than producing an annotated source listing.
- State unresolved gaps plainly; do not turn guesses or filenames into facts.

## Anti-Patterns

- Treating a symbol name, comment, or explorer summary as proof without inspecting the implementation.
- Spawning parallel explorers for a narrow question or giving multiple explorers the same angle.
- Importing `Task`, `Glob`, `Grep`, `Read`, model slugs, or host-specific frontmatter from the original skill.
- Running mutating commands, editing files, or offering an implementation as the answer to a read-only question.
- Hiding contradictions, unknowns, or meaningful boundary conditions behind a clean narrative.
