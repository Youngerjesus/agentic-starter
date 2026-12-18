---
name: how
description: Explain how a codebase function, subsystem, or architectural layer works, including runtime flow, ownership, and placement questions, by tracing the implementation read-only.
---

# How

Use this skill for questions such as “how does X work?”, “where should this live?”, “which package owns this?”, and “is this the right layer?”. Build a working mental model from current code, at the depth a senior engineer needs to begin working in the area. For the motivation behind a decision, explain only what the code or an applicable source establishes; do not invent historical reasons.

This is a read-only explanation workflow. It does not implement changes, choose a new architecture, or replace implementation-oriented `context-loading`.

## Workflow

1. **Scope the question.** Read the direct task source and relevant repository instructions. If the scope is ambiguous, state a reasonable interpretation and proceed so the user can redirect.
2. **Choose the investigation path.**
   - **Direct:** one function, small utility, single module, or narrow placement question. Read the code yourself and answer; no subagent is needed.
   - **Broad:** a subsystem across many files, packages, or services, or a cross-cutting architectural question whose tracing would flood the parent context. Divide it into 2–4 distinct investigation angles and spawn `Explore` subagents in parallel, each with a specific angle and [Explorer Prompt](./references/explorer-prompt.md). Then either write the explanation yourself from their reports or, for a very large result, spawn one read-only `general-purpose` explainer using [Explainer Prompt](./references/explainer-prompt.md) with every explorer report.
3. **Delegation notes.** Tell every subagent its work is read-only, leave `model` unset, and wait for completion notifications. If delegation is unavailable, do the same bounded read-only investigation directly.
4. **Reconcile the evidence.** Resolve overlaps or contradictions by inspecting the relevant code directly. Treat agent reports as leads, not authority. Identify paths that could not be traced and distinguish observed behavior from inference.
5. **Present the explanation.** Include the applicable sections from Overview, Key Concepts, How It Works, Where Things Live, and Gotchas. Cite concrete files, symbols, and useful line numbers. Add a diagram only when it clarifies a multi-component flow.

## Output Expectations

- Start with what the component does and the entry point or ownership boundary that orients the reader.
- Trace the meaningful runtime or data path, including decision points and handoffs.
- Explain placement questions using the actual package boundaries and callers found in code.
- Keep the explanation cohesive rather than producing an annotated source listing.
- State unresolved gaps plainly; do not turn guesses or filenames into facts.

## Anti-Patterns

- Treating a symbol name, comment, or explorer summary as proof without inspecting the implementation.
- Spawning explorers for a narrow question or giving multiple explorers the same angle.
- Importing `Task`, `Glob`, `Grep`, `Read`, model slugs, or host-specific frontmatter from the original skill.
- Running mutating commands, editing files, or offering an implementation as the answer to a read-only question.
- Hiding contradictions, unknowns, or meaningful boundary conditions behind a clean narrative.
