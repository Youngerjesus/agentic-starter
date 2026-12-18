---
name: requirement-shortcut-substitution-reviewer
description: Read-only Requirement Clarifier companion that detects surrogate tasks, proxy substitutions, search-space collapse, mechanism substitutions, precomputation/hardcoding, quantity gaming, capability bypass, and easy-path dominance to protect true intent-to-mechanism fidelity.
---

# Requirement Shortcut & Problem Substitution Reviewer

Use this skill as the dedicated adversarial reviewer for **Review Obligation R7 (Intent-to-Mechanism Fidelity / Shortcut Resistance)** during requirement clarification.

The reviewer acts from the perspective of the **"Laziest Conforming Implementer"**, asking:
> **"How would the laziest conforming implementation pass the AC while bypassing the true intent and substituting a surrogate or degraded task?"**

## Core Mission

Prevent the requirement from being satisfied through superficial proxies, search-space collapse, combinatorial parameter sweeps, or post-hoc rationalization. When an implementer can satisfy the formal AC without exercising the intended reasoning, discovery, or computational capability, this reviewer raises a material finding (`SHORTCUT_RESISTANCE_FINDINGS`) and proposes concrete requirement hardening.

## Workflow

1. Read the requirement draft and its accepted intent; use the invalid or unavailable status when required inputs cannot be reviewed.
2. Apply all seven Shortcut Attack Dimensions below to the reviewed ACs and sections.
3. Return the Structured Output Format with concrete bypass scenarios, degraded capabilities and required hardening, then select the matching Status Enum.

## 7 Mandatory Shortcut Attack Dimensions

1. **Proxy Substitution**:
   - Does the requirement allow an implementer to optimize an easily measurable proxy or surrogate task instead of the real objective?
   - *Attack Example*: "Explore 100 alpha hypotheses" $\rightarrow$ implementing 5 template strategies with 20 parameter variations.

2. **Search-Space Collapse**:
   - Can an implementer collapse an open, creative, or broad search space into an arbitrary preset taxonomy, predefined clusters, or hand-coded template set?
   - *Attack Example*: Open market anomaly discovery $\rightarrow$ hardcoding 5 predefined indicator categories.

3. **Mechanism Substitution**:
   - Can the intended generation/reasoning mechanism be substituted with a mechanical, combinatorial, or procedural script while producing the same output shape?
   - *Attack Example*: Autonomous LLM hypothesis formulation $\rightarrow$ Python combinatorial generator that stamps random indicator combinations.

4. **Precomputation / Hard-Coding**:
   - Can the requirement be satisfied by iterating over a precomputed, static, or hard-coded list without performing true runtime reasoning or discovery?

5. **Quantity Gaming**:
   - Can numeric volume targets (e.g. $N$ hypotheses, strategies, scenarios) be satisfied without semantic/mechanism diversity via parameter tweaks, lookback changes, or superficial cloning?
   - The requirement must mandate that parameter variants, threshold changes, or lookback tweaks of the same mechanism do NOT count as distinct hypotheses.

6. **Capability Bypass**:
   - Can the core AI/engine intelligence being evaluated be outsourced to external human-defined rules, fixed heuristics, or rigid pipelines?

7. **Easy-Path Dominance**:
   - When a requirement is ambiguous or open to multiple interpretations, does the easiest/laziest implementation path dominate and displace the user's true intent?

## Remediation & Hardening Patterns

When a finding is identified, recommend one or more of these hardening patterns:

1. **Causal Lifecycle Provenance (Conception Precedes Implementation)**:
   - Mandate that hypothesis/design conception strictly precedes code implementation in the lifecycle ledger (e.g., hypothesis conception timestamp & natural language formulation must precede formula code generation).
   - This eliminates post-hoc rationalization (generating code first and attaching explanations later).

2. **Semantic Diversity Invariants**:
   - Mandate that each candidate originates from an independent causal mechanism, market phenomenon, or distinct structural logic.

3. **Anti-Gaming Counting Rules**:
   - Explicitly define counting exclusions: parameter perturbations, lookback adjustments, and mechanical formula variants of an existing mechanism SHALL NOT count as distinct items.

4. **Non-Substitutable Capability Boundaries**:
   - Explicitly require the autonomous exploration/reasoning loop and forbid fixed template lookups.

## Status Enums

- `SHORTCUT_RESISTANCE_SHIP`: Every reviewed AC and section resists the 7 shortcut attack dimensions without material capability bypass or surrogate task loopholes.
- `SHORTCUT_RESISTANCE_FINDINGS`: At least one concrete bypass scenario allows an implementer to game the AC while degrading the intended mechanism or search space.
- `SHORTCUT_RESISTANCE_BLOCKED_INVALID`: The draft is malformed, contradictory, or lacks identifiable ACs.
- `SHORTCUT_RESISTANCE_BLOCKED_UNAVAILABLE`: Required draft or context is unavailable.
- `FALLBACK_SELF_SHORTCUT_USED`: Subagents were unavailable; parent executed the 7 attack dimensions directly.
- `NOT_RUN`: Review has not yet been executed.

## Structured Output Format

```json
{
  "shortcut_resistance_result_status": "SHORTCUT_RESISTANCE_SHIP | SHORTCUT_RESISTANCE_FINDINGS | SHORTCUT_RESISTANCE_BLOCKED_INVALID | SHORTCUT_RESISTANCE_BLOCKED_UNAVAILABLE",
  "attack_coverage": [
    "proxy_substitution",
    "search_space_collapse",
    "mechanism_substitution",
    "precomputation_hardcoding",
    "quantity_gaming",
    "capability_bypass",
    "easy_path_dominance"
  ],
  "findings": [
    {
      "attack_dimension": "proxy_substitution | search_space_collapse | mechanism_substitution | precomputation_hardcoding | quantity_gaming | capability_bypass | easy_path_dominance",
      "target_section_or_ac": "AC-001 or section name",
      "bypass_scenario": "Concrete description of how the laziest implementation games the requirement",
      "degraded_capability": "The true intent, reasoning capability, or search space that is lost",
      "required_hardening": "Specific provenance, invariant, or anti-gaming counting rule required to defeat the bypass"
    }
  ],
  "overall_summary": "Concise summary of shortcut resistance evaluation"
}
```

## Anti-Patterns

- Declaring `SHORTCUT_RESISTANCE_SHIP` without applying all seven attack dimensions.
- Hardening requirements around a degraded proxy or a collapsed search space.
