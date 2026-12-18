---
name: code-gardening
description: Diagnose code complexity and dependencies read-only, or perform explicitly approved behavior-preserving structural improvements within an agreed whole-invocation budget. Python analysis is supported; use for code gardening, not general debugging or performance optimization.
---

# Code Gardening

## Routing and contract

Use `diagnose` for structural investigation, including a reviewer or user's concern that tools did not find. Use `garden` for approved improvements that reduce the information needed to understand, change, and verify code. Numbers guide investigation; better numbers alone do not establish useful improvement.

`implementation-brake` owns candidate correctness review; `systematic-debugging` owns investigation of observed failures; `performance-engineering` owns measured performance optimization. Pass evidence to their existing workflows when applicable. This skill adds no reviewer dispatch, acceptance authority, automatic repair loop, or generic recovery framework.

References (load directly as needed):

- [Python execution and interpretation](references/python.md)
- [Common reporting and classification](references/report-policy.md)
- [Validated knowledge](references/knowledge.md)
- Analyzer: `scripts/analyze.py`

The procedure is language-neutral. Only Python has executable analysis support now; report unsupported languages as unverified, rather than claiming coverage.

## Required inputs

Identify project root, explicit scopes, mode, accepted objective/invariants, project verification commands, existing mandatory gates, and output location (or retained execution output). Read the direct task contract and any supplied User Intent first. Resolve scope conflicts before changing code.

`garden` additionally requires explicit mutation approval and agreed wall-clock plus token or monetary limits for this invocation. Confirm a trusted counter/control source and its measurement coverage before starting. Setup, diagnostics, edits, verification, and review all consume the same budget. A user's explicit unlimited authorization is valid for that invocation only; never inherit it as the reusable default. If a requested cost bound cannot be observed/enforced, explain the limitation and obtain agreement on a supported budget before gardening. Never estimate exact tokens from characters.

## Workflow

1. Record initial user changes and affected behavior/consumers. `diagnose` never edits source, tests, or configuration, including fixes suggested by linters. Keep tool environments and caches outside tracked code; use a fresh caller-selected report path. Default output is compact (<= 20,000 bytes) with on-demand selective detail retrieval (`--file`, `--function`, `--rule`) and optional external detail persistence (`--detail-output`). Existing output files or symlinks are preserved; a failed output write exits 2 and emits incomplete JSON on stdout.
2. Establish coverage and a same-condition baseline using the language guide. Include hidden directories when in scope. Inspect complexity, use/dependency paths, ownership and state together. Mark omitted tools and dynamic/embedded code limits. Classify tool and human findings using the report policy.
3. In `diagnose`, return findings, uncertainty and useful follow-up options. In `garden`, select an independently useful unit based on expected understanding/change cost, impact, risk, and total verification/review cost. Explain the expected simplification through actual consumers. Preserve public behavior, CLI/errors, data, lifecycle/recovery, reexports and patch/injection points.
4. Before each edit, check remaining wall/cost allowance and reserve enough for affected verification and review. If insufficient, defer the unit. Offer larger work with concrete scope, expected effort/cost, value evidence and uncertainty; expansion requires approval. Do not manufacture savings percentages.
5. Perform the smallest coherent approved unit. Re-run affected behavioral checks, static analysis under comparable conditions, and affected review on the current candidate. Prior PASS does not approve edited code. Use project-native verification; repository-wide checks only when their contracts are affected.
6. At either limit, stop optional investigation and new edits. Only mandatory verification or safe recovery of a started unit may exceed the limit; report the reason and observed overrun. Never use this exception to continue a repair/improvement loop. If checks fail, cannot run, or behavior preservation remains unproved and the unit cannot be safely completed within allowance, restore only your changes to that failed/unverifiable unit while preserving initial user changes. Check for concurrent changes first; if restoration conflicts, stop editing and report the current state and user decision needed. Do not reset the user's whole worktree.
7. Report verified, deferred, unverified, or restored units separately. Compare actual responsibility/state/dependency tracking before and after; explain numeric exceptions. Save portable knowledge only after current behavior verification and independent semantic review. Until then, label it unvalidated/project-only.

Checkpoints: diagnosis end, before editing, verification/recovery end, and budget boundary. Record observed elapsed time and available cost counters at each, including unavailable measurements. Ordinary task output is sufficient; do not create a new persistent budget or verification ledger.

## Output

Use the report policy for diagnose, garden and static consumers. The default transport is a compact summary disclosing exact totals and omitted sample counts. Selective details can be retrieved on-demand without dumping entire raw reports into context. A complete analyzer execution is not a code-review PASS. Warnings do not authorize edits or automatically trigger another review round. Major confirmed defects and existing gate violations follow the original contract; incomplete analysis remains incomplete.


## Anti-Patterns

Do not split functions mechanically, add indirection to game complexity, delete F401 reexports without consumer evidence, weaken rules/exclusions/types to improve scores, treat static edges as full runtime traces, or use lint-only cleanup as meaningful structural gardening. Retain diagnostic warnings and explain exceptions rather than inventing a universal zero-warning gate.
