---
name: agy-review
description: Run a read-only Agy Gemini 4 Neon XHigh review of a frozen change for Codex or Claude. Use for ROOT-18V cross-review or an explicit Agy review request.
---

# Agy review

## Workflow

1. Root owns the review. For ROOT-18V, dispatch this once per round alongside internal review and the other host's reviewer. A standalone Agy request launches only the requested review. Never dispatch recursively from a reviewer.
2. Follow the access, cost and sandbox rules in `.claude/skills/neon-mode/SKILL.md`. Freeze the candidate. In a private untracked directory (`run_dir=$(mktemp -d)`), save the common brief as `brief.md`. Give the base and candidate, absolute paths and changed ranges, goals, exclusions, tests and round. Ask for concrete failures, severity, file and line, impact, reproduction and gaps. Request an explicit no-findings statement when appropriate. Exclude secrets and large excerpts.
3. From the candidate root, launch in the background with the same run directory across rounds. Export `PYTHON` pointing to the project interpreter with PyYAML as in the README. Set `round=1` initially. If the sandbox blocks the checkout (including under `~/.codex`), use an authorized, readable snapshot of the same candidate and point the brief there.

```bash
.claude/skills/neon-mode/scripts/neon companion \
  --skill external-review --stage "review-$round" \
  --run-dir "$run_dir" --brief "$run_dir/brief.md"
```

## Output

Read `$run_dir/external-review--review-$round/result.json`. Require `state=done`, check `model` against `companion.review_models.external-review` in `.claude/skills/neon-mode/config.yaml` and inspect `warnings` and `response_file`. Report coverage, findings, unresolved evidence, engine and report path. The model field records the request. If warnings flag the model or input, report XHigh coverage as unconfirmed and never count it as verified. On failure report the reason and continue other reviews under `docs/rules/verification.md`. Reuse the same round's result on resume.

## Anti-patterns

Never use Boost, teamwork, permission bypass, a substitute model, edits or commits. A finished response alone cannot establish approval. Root verifies findings against the candidate before deciding on repairs.
