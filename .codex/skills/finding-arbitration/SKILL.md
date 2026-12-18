---
name: finding-arbitration
description: Adjudicate disputed or critical review findings across requirement and implementation stages via independent finding arbiters.
---

# Finding Arbitration

Canonical mechanism for evaluating whether review findings require arbitration, routing triggered finding clusters to independent, read-only stage arbiters (`requirement-finding-arbiter`, `implementation-finding-arbiter`), validating structured result artifacts, and enforcing legal dispositions.

## Contract

- **Schema version**: `finding-arbitration-v1`
- **Canonical contract**: `references/finding_arbitration_contract.toml`
- **Reference documentation**: `references/finding-arbitration.md`
- **Stages & Roles**:
  - `requirement`: owner `requirement-clarifier`, role `requirement-finding-arbiter`, gate `requirement-finding-arbitration`
  - `implementation`: caller owner `parent-or-task-orchestrator`, role `implementation-finding-arbiter`, gate `implementation-finding-arbitration`
- **Fallback policy**: `structured_blocked` (missing, stale, malformed, or unresolved arbitration cannot fall back to self-approval)
- **Caller boundary**: The parent agent or current delegated Task Orchestrator evaluates and invokes implementation arbitration. A Reviewer must return the finding to that caller and cannot invoke an Arbiter.
- **Launch authority**: The current Root or delegated Task Orchestrator may directly launch an independent Arbiter. The trigger script classifies findings only; no pre-launch receipt or runtime-binding proof is required.

## Workflow

1. **Trigger Evaluation**:
   After a Reviewer returns a finding, the parent agent or current delegated Task Orchestrator constructs a typed trigger input before any mutation and executes:
   ```bash
   python3 .codex/skills/finding-arbitration/scripts/finding_arbitration.py trigger --input <trigger-input.json>
   ```
   Arbitration is required if reported severity is `critical`, main proposed action is `reject` or `defer`, or any boolean trigger reason is true (`proposes_new_component`, `changes_threat_model`, `changes_product_scope`, `reviewer_conflict`, `repeated_without_independent_evidence`, `repair_chain_new_finding`, `reappeared_after_rejection`).
   A clean, non-conflicting path records a structured skip reason in the review state. Reviewers only return evidence; they never run this workflow or dispatch an Arbiter.

2. **Finding Clustering & Arbiter Invocation**:
   When triggered, the authorized caller merges semantically duplicate findings into clusters (reviewer count is not independent evidence) and invokes the registered read-only stage arbiter (`requirement-finding-arbiter` or `implementation-finding-arbiter`). The Arbiter is a leaf and returns advisory evidence to the same caller.

3. **Artifact Result Validation**:
   Validate the arbiter output artifact before consuming:
   ```bash
   python3 .codex/skills/finding-arbitration/scripts/finding_arbitration.py validate \
     --artifact <artifact.json> \
     --stage <requirement|implementation> \
     --role <role> \
     --requirement-id <requirement-id> \
     --checkpoint-id <checkpoint-id> \
     --input-fingerprint <sha256:fingerprint>
   ```
   The validator strictly enforces field presence, enum values, and cross-field invariants.

4. **Disposition Enforcement**:
   - Only `FIX` permits repair/editing.
   - `COLLECT_EVIDENCE` blocks on gathering test, log, or runtime evidence.
   - `ESCALATE_TO_USER` blocks on the named human decision.
   - `REJECT_FALSE_POSITIVE`, `REJECT_OUT_OF_SCOPE`, and `DEFER` record durable rationale with authority and evidence references.

## Anti-Patterns

- **Unilateral Rejection/Deferral**: Main agents must never unilaterally reject or defer a review finding without arbiter adjudication (or a user decision).
- **Vote Counting**: Treating multiple reviewers repeating the same finding as independent evidence.
- **Self-Approval Fallback**: Allowing the conflicted owner to self-approve or bypass when an arbiter is missing, times out, or errors; `structured_blocked` is mandatory.
- **Unvalidated Artifact Consumption**: Proceeding with an unvalidated or mismatched arbitration JSON artifact.
- **Reviewer-Originated Arbitration**: Letting a Reviewer, Review Skill, severity label, or finding artifact invoke an Arbiter.
