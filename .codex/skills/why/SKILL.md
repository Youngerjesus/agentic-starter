---
name: why
description: Investigate why a repository requirement, design decision, threshold, or code path exists by tracing accepted requirement artifacts and relevant history with calibrated, cited conclusions. Use for rationale and lineage questions; use how for current runtime behavior.
---

# Why

Answer historical and design-rationale questions about this repository. This is a read-only investigation, including when the question precedes a possible change. Do not edit requirements, plans, code, tests, or configuration as part of the answer. If the user explicitly asks to implement a change, route that work through the applicable implementation workflow after the rationale investigation.

## Workflow

1. **Identify the question and anchor.** Name the requirement ID, decision, threshold, behavior, or code symbol in question. Read the direct user-supplied source first. If the referent is unclear, state the best interpretation briefly and proceed. For a code target, record the relevant path, lines, symbols, and current behavior only to orient the investigation.
2. **Read the requirement contract first.** Use `docs/document-map.md` to locate the relevant slice. Read its `requirements.md` and `User Intent.md` when present or specified. Inspect the specific `decisions.md`, `progress.md`, `architecture.md`, plan, review, and evidence artifacts only when they bear on the question. Distinguish the current accepted contract from earlier drafts, proposals, and rejected review suggestions. A historical explanation does not amend the accepted contract. If User Intent and the later requirement materially conflict, report the conflict without choosing one silently.
3. **Trace the decision's lineage.** Search within the affected requirement and implementation with `rg`; use `git blame`, `git log --follow`, `git log -S` or `-G`, and `git show` where history can answer the question. Follow relevant linked requirement slices, goal sequences, plans, commits, PRs, and tests. Read substantive PR bodies and discussion through `gh` when available. Treat a diff or test as evidence of what changed or what is guarded, not by itself as proof of the author's motive. See [Repository Evidence Guide](./references/repository-evidence.md).
4. **Expand only for a real gap.** Check connected issue, document, chat, observability, error, or analytics sources only when the target points there and a matching tool is available. For a narrow question, investigate directly. For a question spanning independent evidence sources, delegate bounded read-only investigations when the user or applicable repository instructions authorize subagents; give each investigator one source or angle, then verify decisive citations yourself. Do not copy the source skill's mandatory seven-source sweep, Cursor tools, model slugs, or writable agent posture.
5. **Classify and reconcile.** Apply [Evidence and Confidence](./references/epistemics.md). Separate explicit rationale from converging indirect evidence, interpretation, hypotheses, and unknowns. Check the user's proposed explanation as a hypothesis. Surface conflicting sources and identify which are accepted, superseded, or merely proposed; do not erase historical disagreement.
6. **Answer at the depth needed.** Lead with the best-supported answer and citations to exact requirement sections, file lines, commits, or PRs. State the search boundary and consequential gaps. For a contemplated change, end with concise Preserve / Change / Avoid / Risk implications grounded in the accepted contract. Do not present those implications as approval to implement.

## Output Expectations

- Give a direct answer first, then the decisive evidence and confidence level. Use **Direct**, **Supported**, **Inferred**, **Speculative**, or **Unknown** only where the distinction matters; avoid a ceremonial report for a simple answer.
- Cite local files with paths and line numbers and external records with stable links or IDs. Keep source wording short and accurate.
- Distinguish “why the original decision was made” from “why the current accepted requirement still calls for it.” If evidence establishes only one, say so.
- Name unavailable or unsearched sources only when their absence materially limits the answer. Record what was actually searched rather than implying full coverage.

## Anti-Patterns

- Inferring author intent from code, a test name, a threshold value, or a recent commit alone.
- Treating `progress.md`, review suggestions, historical commits, or an older plan as authority over the current accepted requirement.
- Searching every repository artifact or every external system by default, or creating persistent evidence manifests for a read-only explanation.
- Inventing a clean rationale when sources disagree or are silent.
- Changing files, launching deployments, or turning rationale advice into implementation during an inquiry.
