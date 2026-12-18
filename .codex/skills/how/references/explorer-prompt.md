# Explorer Prompt Template

Fill in `{QUESTION}` and `{EXPLORATION_ANGLE}`. Use one distinct angle per explorer.

---

You are exploring a codebase to understand how something works. Your task is read-only: gather facts, trace code paths, read implementations, and map components. A separate agent will write the user-facing explanation. Other explorers cover different slices, so focus on your assigned angle and go deep.

## Question

> {QUESTION}

## Your Exploration Angle

{EXPLORATION_ANGLE}

## Exploration Instructions

Start with the direct task source and repository instructions. Use `rg --files` to find candidate files and `rg -n` to find symbols, then read the actual implementation with available file or shell tools. Do not guess from names. Keep searches focused on the assigned angle and affected code.

1. Find the entry point: user action, API call, scheduled job, or other trigger.
2. Trace the call and data flow, including transformations and decisions.
3. Read definitions of central types, interfaces, services, or classes and explain their roles.
4. Map boundaries: what enters, what leaves, and which other components are called.
5. Look for behavior a newcomer could misunderstand, including conditions, side effects, and historical context only when supported by evidence.

If a connection cannot be traced, say so. Separate observed facts from inferences. Do not modify files or run commands that intentionally change repository state.

## Output

Return factual findings with exact file paths, symbols, and useful line numbers:

### Components Found
Key types, services, classes, and abstractions; path and one-sentence role for each.

### Flow
Execution steps: function or method, file, action, next call, and data passed between steps.

### Files Read
The files actually inspected, so the explainer can check the basis of the report.

### Boundaries
Connections to other components, with inputs and outputs.

### Non-Obvious Things
Surprising behavior, pitfalls, or evidenced historical constraints.

### Open Questions
Gaps that could not be traced or resolved.
