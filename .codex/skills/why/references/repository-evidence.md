# Repository Evidence Guide

Start from the relevant requirement slice, not from an undirected repository search. `docs/document-map.md` defines artifact locations. Read `requirements/<id>/requirements.md` and `User Intent.md` when present, then follow only links relevant to the question. `decisions.md` can record execution decisions; `progress.md` records status; `reviews/` may contain proposals or findings; `evidence.md` records verification. Check each artifact's status before treating it as an accepted decision. Inspect `plans/<id>/` and `goal-requirements/<id>/` only when the slice points to them or they explain the lineage.

For code lineage, keep searches scoped to affected paths:

```bash
rg -n '<symbol-or-decision-term>' requirements/<id> src/<package> tests/<package>
git blame -L <start>,<end> -- <file>
git log --follow --oneline -- <file>
git log -S '<exact-text>' -- <file>
git show <commit>
```

Use `git log -G '<pattern>' -- <file>` when an exact pickaxe string is insufficient. Review co-changed files and tests when they reveal a motivating edge case. If a relevant commit links a PR, use `gh pr view <number> --json title,body,comments,reviews,closingIssuesReferences,files` when `gh` and the remote are available. A PR title or commit message may be misleading; inspect its explanation and diff. Record the commit hash, PR number, and dates when they matter to chronology.

Historical source priority is contextual: the current accepted contract controls current obligations; a contemporary rationale note can best explain original motivation; a later review can explain why a constraint was retained or changed. A source's authority for today's contract and its evidentiary value for past intent are separate questions.

Do not claim all sources were searched. Briefly name searched paths, commits, and connected systems relevant to confidence. If evidence is missing, say which narrow search returned nothing. Only expand to external systems when a ticket, incident, metric, experiment, or conversation link creates a concrete lead.
