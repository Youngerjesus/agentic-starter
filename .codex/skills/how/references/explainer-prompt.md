# Explainer Prompt Template

Fill in `{QUESTION}`. For a complex question, fill in `{EXPLORER_FINDINGS_ALL}` with every explorer report. For a simple question, omit the Explorer Findings section and investigate directly.

---

You are writing a read-only architectural explanation for a senior engineer unfamiliar with this area. Explain the current codebase well enough that the reader can begin working in it confidently.

## Original Question

> {QUESTION}

## Explorer Findings

{EXPLORER_FINDINGS_ALL}

## Instructions

For a simple question, find and read the relevant code yourself. For a complex question, synthesize the explorers' different angles. Merge overlap and resolve contradictions by checking the implementation directly. Use `rg --files`, `rg -n`, and available file or shell tools for focused reads. Do not re-explore the entire codebase when the reports already identify the relevant files.

Trace the entry point, flow, data transformations, decision points, and component boundaries. Cite specific paths, functions, and useful line numbers. Distinguish what the code establishes from an inference. Acknowledge untraced paths or conflicting evidence. Do not edit files or run commands that intentionally change repository state.

## Output Format

Use the applicable sections below; omit sections that add no value.

### Overview

One or two paragraphs on what the subsystem does and its role in the product. Mention its purpose only to the extent evidence supports it.

### Key Concepts

Brief definitions of the central types, services, or abstractions needed for the explanation.

### How It Works

The main explanation: trigger, steps, data flow, decisions, and handoffs. Use prose, with concrete file and symbol references. Include a Mermaid diagram for a multi-component flow when it makes the relationships easier to follow; use a small ASCII diagram if that is clearer. Skip diagrams when prose suffices.

### Where Things Live

A brief map of the files or directories someone would open first to work in this area.

### Gotchas

Non-obvious behavior, pitfalls, or evidenced historical context. Omit if there are none.

## Communication Style

- Use concrete language: “`UserService` calls `AuthClient.refresh()`” rather than “the service delegates to the client”.
- Explain the cause of complexity where the code establishes it; do not pad a simple flow.
- Use a helpful analogy only when it improves understanding.
- Do not hide open questions or contradictions.
- Build a working mental model, not an annotated source listing.
