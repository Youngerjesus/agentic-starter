---
name: arena
description: Produce and compare independent parallel candidates for one non-trivial artifact, then synthesize and verify one result. Use when the user asks for arena, parallel competing attempts, or a candidate comparison before committing to a shape.
---

# Arena

Arena gives the **same task** to independent candidates, compares their complete outputs against a task-specific rubric, and synthesizes one coherent artifact. It is for competing approaches to one artifact, not for splitting a project into different workstreams. Use `teamwork-harness` when the task needs decomposition and ongoing workstream coordination.

## Contract

- Honor the user's accepted task scope and this repository's `AGENTS.md`. An inquiry, review, or planning request stays read-only; invoking Arena does not authorize implementation. Start code, test, or configuration edits only after the user's explicit affirmative implementation instruction. Preserve `User Intent.md` and other applicable task sources when present.
- Use Codex collaboration agents for candidates and an independent judge. Do not depend on Cursor rules, the Cursor Task tool, hard-coded model slugs, or unavailable agent settings. Use the current model by default. Choose a different available model only when the user explicitly requests one or an applicable instruction requires it. Independence comes from separate agents, inputs, and output locations; never claim model-family diversity unless it actually occurred.
- The parent owns framing, all candidate reads, the final pick, integration, and verification. Candidate and judge advice does not grant scope or completion authority.
- Produce one final artifact and one short synthesis note alongside it. Do not create provenance ledgers, hash manifests, or other persistent verification machinery for Arena.

## Workflow

### 1. Frame

Before launch, show a six-phase checklist: Frame, Fan out, Cross-judge, Pick, Graft, Verify. State the artifact and the accepted source of truth. Derive 3–6 concrete criteria from this task's goal and constraints, including the intended outcome and any hard invariants. The parent retains the rubric; candidates receive the same task contract and grounding, without each other's work or the rubric's preferred solution. Choose a bounded candidate count: three by default, or a user-specified N. Increase N only for materially distinct design directions.

### 2. Isolate and fan out

Give every candidate the same task, grounding path, output contract, and verification expectations. Require an artifact plus a short rationale naming considered and rejected alternatives. Vary only the candidate label and output path.

For code-writing candidates, provision a separate Git worktree for each using the Codex worktree tools when available. Inspect attached worktrees first; reuse only a suitable free checkout. Give each agent its exact workspace path and ownership, and instruct it that other agents are working concurrently and that it must not revert their changes. For non-repository artifacts, use separate temporary directories or distinct files. Never let candidates write the same path or share mutable state. Keep candidate output out of the final workspace until selection.

Spawn the candidate agents through `collaboration.spawn_agent` without a model override by default. Dispatch all candidates before waiting. Track agent identities and wait for completion. If one fails, continue with the produced candidates and record the dropout; if none succeeds, report the failure rather than inventing a result.

### 3. Cross-judge

After candidate writes finish, ask one separate read-only judge agent (`Reviewer` role when available) to inspect every candidate by labeled path and score each rubric criterion with reasons. The judge recommends a base and identifies specific ideas worth transferring. It must not edit artifacts. Run this judgment while the parent independently reads the candidates. If an independent judge is unavailable, disclose that limitation and perform the parent comparison without calling it a cross-judge result.

### 4. Pick

Read every candidate's artifact and rationale end to end. Score each criterion and choose the base that best satisfies the accepted outcome and is easiest to extend without breaking invariants. Compare with the judge's verdict. If they disagree, inspect the competing rationales and evidence before deciding. Record the base, scores, and decision in the synthesis note.

### 5. Graft

Revisit each losing candidate. Transfer only ideas that materially improve the base, integrating them under one design and within accepted scope. Record each graft's source and why significant alternatives were rejected. If the candidates converge, note that and keep the consensus without a forced graft. If they diverge because the task contract is underspecified, reframe and rerun only after resolving the material ambiguity; ask the user when the decision is reserved for them.

### 6. Verify

Verify the synthesized artifact against the original task contract, not merely against the candidate scores. For repository changes, run focused checks and the applicable `AGENTS.md` verification commands. For non-mechanical meaning or quality, directly inspect the final artifact and use independent review where the accepted contract requires it. Fix a failed graft or reframe a faulty prompt rather than weakening the criterion. Report actual execution and any unverified boundary.

## Outputs

Place the final artifact and a concise synthesis note together. The note names the candidates, base, rubric-based reason for the pick, grafts with source candidates, meaningful rejections, dropouts, judge verdict or its absence, and verification result. Temporary candidate workspaces are working material; preserve user-owned or in-progress work and use Codex worktree lifecycle tools for later cleanup.

## Anti-Patterns

- Treating parallel decomposition as independent candidate generation.
- Letting candidates see or edit one another's outputs before judgment.
- Picking by overall impression without reading and scoring every complete candidate.
- Mechanically pasting losing outputs into the base or averaging incompatible designs.
- Treating an agent's claims, file presence, or an old test run as current verification.
- Starting implementation during a read-only discussion or expanding scope through a judge's suggestion.
