# Prioritization Frames

Reference for `product-strategy` Prioritization mode. Adapted from `anthropics/knowledge-work-plugins` product-management `roadmap-update` (Apache-2.0, commit `e91a134584eb798bac7fb0379358006a2b63b965`). Changed here: RICE effort is counted in person-weeks or agent-sessions instead of person-months. Pick one frame before scoring and keep it for the whole list.

## RICE

`RICE = (Reach × Impact × Confidence) / Effort`

- Reach: users affected per period, as a concrete number with its source.
- Impact per user: 3 massive, 2 high, 1 medium, 0.5 low, 0.25 minimal, judged against an accepted `VISION.md` metric.
- Confidence: 100% data-backed, 80% some evidence, 50% gut.
- Effort: person-weeks (or agent-sessions) including design, build, review and verification.

Use when reach and effort can be estimated and the list is long. Weak for strategic bets whose impact is unknowable.

## ICE

`ICE = Impact × Confidence × Ease`, each 1–10. Simpler than RICE; suits early products without usage data.

## MoSCoW

Must (the release fails without it), Should (important, release still viable), Could (only if capacity allows), Won't (explicitly out for this period). Use to scope one release; always list the Won'ts.

## Value vs Effort

| | Low effort | High effort |
|---|---|---|
| High value | quick win — do first | big bet — scope carefully |
| Low value | fill-in — when idle | money pit — drop |

## Now / Next / Later

- Now: committed, unblocked, in progress or next to start.
- Next: likely after Now; one input or dependency missing.
- Later: interesting direction, no commitment.

Prefer this over dated timelines when dates are uncertain; add dates only for real external deadlines.

## Dependencies

Note blocking items, shared files or infrastructure (these cannot run in parallel worktrees), and items whose value can only be measured after another ships. Reducing a dependency is often worth more than reordering.

## Roadmap Changes

When the order changes, state what moved, why (new evidence, a slipped dependency, a metric review finding), and what it displaces. Avoid reshuffling on every new idea; batch re-prioritization to a cadence unless evidence is strong.
