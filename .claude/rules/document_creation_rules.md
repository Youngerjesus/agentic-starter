---
paths:
  - "docs/**/*.md"
  - "requirements/**/*.md"
  - "plans/**/*.md"
  - "contexts/**/*.md"
---

# Rule: Documentation Creation Standards

Guidance for writing Context Detail Documents and Algorithm Specifications. The aim is clarity, consistency, and correctness for AI-assisted development.

## 1. Context Detail Document Structure

Context detail documents should use a structured Markdown format.

### Suggested Sections

1. **Overview**: Brief description of the module or feature.
2. **Input/Output Specifications**: input and output data and their types.
3. **Pseudo-code**: behavior as pseudo-code that captures the logical flow without tying it to a specific syntax.
4. **Constraints**:
   - **Tech Stack**: relevant technologies.
   - **Core Goals**: what must be achieved.
   - **Philosophy**: design principles.
   - **Requirements**: functional and non-functional requirements.

### Diagramming (Mermaid)

Use Mermaid diagrams to visualize behavior, not just structure:

- **Happy Path**: the ideal flow of execution.
- **Edge Cases**: flows for boundary conditions.
- **Exception Strategies**: how errors are handled and where the flow is redirected.

## 2. Algorithm Design Specifications

When documenting algorithms, include a "Blueprint" section with mathematical and logical rigor where it helps.

- **Mathematical Modeling**: express complex business logic as formulas where possible.
- **Invariants**: state the rules that never change and the conditions that must hold at specific checkpoints, using mathematical constraints to reduce ambiguity.
- **Atomic Steps**: break the algorithm into small, sequentially numbered units.
- **Data Flow**: use Mermaid sequence or flowchart diagrams to show how data transforms through the steps.

## 3. Pre-Implementation Check

Before implementing from such a document, look for logical contradictions, expected performance bottlenecks, and missed edge cases, and raise them with the user.
