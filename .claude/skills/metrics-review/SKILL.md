---
name: metrics-review
description: Design the product metric tree behind VISION.md success metrics (north star, L1 health, L2 diagnostic, leading vs lagging, targets, counter-metrics) and run periodic post-launch reviews of real product metrics against those targets with trends, anomalies and recommended actions. Use when defining or revising how the product's success is measured, or when asked for a weekly, monthly or quarterly metrics review, a spike or drop investigation, or a scorecard. Not for judging whether one requirement's implementation ran correctly; that is the requirement's OAC and oac-verifier.
---

# Metrics Review

Answer "is the product moving toward its goal?" with real usage data over time. This is a product-level, recurring review. It does not decide whether a single requirement is complete.

Adapted from the `metrics-review` skill of `anthropics/knowledge-work-plugins` (product-management plugin, Apache-2.0, commit `e91a134584eb798bac7fb0379358006a2b63b965`), reduced to a solo builder without assumed analytics connectors and bound to this repository's evidence rules. Counter-metrics and the OAC recording link were added here.

## Scope And Routing

| Question | Owner |
|---|---|
| Which metrics define success for this product, and at what targets? | this skill, Design mode |
| How did the product's metrics move this week / month / quarter, and why? | this skill, Review mode |
| Did requirement X's implementation produce its accepted observations in its test run? | the requirement's OAC (`requirement-clarifier`) and `oac-verifier` |
| Is this problem worth solving, and what outcome metric candidates fit it? | `problem-solution-fit` |
| A metric drop that looks like a code defect | `systematic-debugging` |

The one link to OAC: when a requirement creates or changes the recording a product metric depends on (an event, a counter, a stored state), its OAC may include an observation that the recording is produced correctly in the test run (see `requirement-clarifier/references/operational-acceptance-contract.md`, "Product metric recording"). This skill relies on that recording later; it never turns a product metric's value into a requirement's completion gate.

This skill reads and proposes. It does not edit `VISION.md` without the user's approval (PRODUCT-01), write to any database or analytics tool, or change tracking in production. Data access is read-only and limited to what the user provides or explicitly points to; which records go to a third-party tool is the user's decision (ROOT-18J).

## Workflow

### Design mode (metric tree)

1. Read `VISION.md` (north star, core hypothesis, target users, success metrics, anti-goals) and any requirement whose success metrics reference product metrics.
2. Propose one **north star**: moves when users get more of the core value, predicts long-term success, can be influenced by the product, and is easy to explain. Give the qualifying action and time window ("weekly users who complete the core workflow"), not a vague "active users".
3. Propose 3–6 **L1 health metrics** across the lifecycle stages that matter now (acquisition, activation, engagement, retention, monetization, satisfaction) and the **L2 diagnostics** used to explain L1 changes (funnel steps, feature adoption, segment splits, performance and error rates). See [references/metric-hierarchy.md](references/metric-hierarchy.md).
4. For each metric define: exact definition and qualifying event, unit, numerator and denominator, population, time window, data source and the recording that produces it, leading or lagging, baseline (or `unknown` and what data would establish it), proposed target with reason (commit and stretch), and one **counter-metric** that would expose gaming.
5. Mark which recordings do not exist yet. Each is a future requirement or an OAC "Product metric recording" observation, not an assumption.
6. Present the tree as a proposal. Only the user decides which entries become `VISION.md` success metrics or targets; until then they are candidates.

### Review mode (periodic)

1. **Fix the frame before looking at numbers:** period, comparison (previous period, target, same period last cohort), metrics in scope (default: every accepted `VISION.md` success metric and its L1 set), and the targets already accepted. Do not change targets or the metric set after seeing the values (ROOT-18C 1).
2. **Gather data:** use the numbers the user pastes or the read-only source they name. Record source, extraction time, and known data issues. If data for an in-scope metric is missing, report it as missing, not as zero.
3. **Check measurement before meaning:** recompute rates from raw counts where possible; check denominators (0/0 is undefined, not 0%), population and window changes, recording outages, duplicate or missing events, and timezone or cohort-boundary effects. A zero or a sudden step change first prompts a check that the recording still runs on the real path (ROOT-18C 3).
4. **Analyze each metric:** current value, previous, change, versus target, rate of change, and anomalies. Look for correlated moves, leading indicators that explain lagging ones, and whether a segment drives the aggregate. Attribute changes to known events (releases, outages, campaigns, seasonality) only with stated evidence; otherwise say the cause is unknown.
5. **Triage anomalies:** classify each as measurement error, expected behavior (release effect, seasonality, legitimate inactivity), external effect, or suspected product defect. Hand a suspected defect to `systematic-debugging` with the metric, window, raw evidence and affected path. Do not fix code from this skill.
6. **Report** in the format below. Report every in-scope metric, including the unfavorable ones (ROOT-18C 2).

### Review output

```
Summary: 2–3 sentences on product health and the main change.
Scorecard:
| Metric | Current | Previous | Change | Target | Status (on track / at risk / miss / no data) |
Trends: what changed, how much, likely cause with evidence or "unknown", one-off vs sustained.
Anomalies: classification, evidence, hand-off (if any).
Bright spots / concerns.
Recommended actions: investigations, experiments, recording gaps to fix, targets to revisit (as proposals for the user).
Caveats: data source, extraction time, data-quality issues, comparability breaks, metrics not yet recorded.
```

Cadence guide: weekly for the north star, key L1 and anomalies; monthly for the full scorecard, cohort retention and recent-release adoption; quarterly for target revision proposals.

## Anti-Patterns

- Treating an OAC or test-run result as product success, or a product metric value as a requirement's completion gate.
- Vanity metrics (total signups, page views) as the north star, or output metrics (features shipped) as key results.
- An undefined "active" or a rate without its denominator and population.
- Changing targets, the comparison period or the metric set after seeing the numbers; reporting only the metrics that look good.
- Reading a zero or a cliff as user behavior before checking the recording and the data path.
- Causal claims from a single correlation or from a release that coincided in time.
- Writing to `VISION.md`, a database or an analytics tool, or widening data sent to a third party, without the user's approval.
