# Data Claim Review

Apply this reference when the review target makes a claim that rests on numbers: an analysis or report, query results, a metric or KPI change, benchmark or performance figures, eval pass rates or scores, a dashboard or chart, or a count used as completion evidence. Skip it for targets with no numeric claim.

It adds review questions only. It does not add verdicts, agents, or mutation authority; results still use `PASS / CHANGES_REQUIRED / NEEDS_CONTEXT`.

Adapted from the `validate-data` and `statistical-analysis` skills in `anthropics/knowledge-work-plugins` (`data/`, Apache-2.0).

## 1. Question and definitions

- Does the number answer the question the objective actually asks, or a nearby easier one?
- Is the population right? Look for unintended exclusions (test rows, deleted or churned entities, filtered errors).
- Are metric, numerator, and denominator defined, and defined the same way in every compared period or variant?
- Is the comparison fair: same period length, complete periods, comparable cohort sizes and conditions?

## 2. Recompute before trusting

- Recompute at least one headline number independently from raw rows or the original output (ROOT-18C 4).
- Subtotals sum to totals; shares sum to about 100%; period-over-period uses the right base period.
- Filters apply the same way to every metric in the comparison.
- A zero, empty, or perfect result is checked against the real input and the real execution path before it is accepted (ROOT-18C 3).
- Orders of magnitude are plausible against a known reference point.

## 3. Pitfall catalog

| Pitfall | What goes wrong | How to check |
|---|---|---|
| Join explosion | A one-to-many or many-to-many join multiplies rows and inflates counts and sums | Row count before and after the join; count distinct entity ids |
| Survivorship | Only entities that still exist are analyzed | Ask who is missing and whether including them changes the conclusion |
| Incomplete period | A partial period is compared to a full one | Compare complete periods or equal day counts |
| Denominator shift | The eligible set or a definition changed between periods | Diff the definitions; note any change |
| Average of averages | Group averages are averaged without weights | Aggregate from raw rows or weight by group size |
| Timezone mismatch | Sources cut days at different times | Confirm one timezone and one cutoff |
| Outcome-defined segment | Segments are chosen by the outcome being measured | Segment on characteristics fixed before the outcome |
| Simpson's paradox | The aggregate trend reverses inside every segment because the mix shifted | Check the conclusion holds within key segments |
| Cherry-picking | A favorable window, segment, run, or metric is shown alone | Ask how many windows, segments, runs, or metrics were looked at (ROOT-18C 2) |

## 4. Statistical claims

- Correlation stated as causation needs a causal argument or an experiment; otherwise reword the claim, do not accept it.
- Many comparisons produce false positives by chance; ask how many were run.
- Small samples, a single run, or high variance make a difference unreliable; ask for sample size, run count, and spread, not only a mean.
- Statistical significance is not practical significance; ask whether the effect size matters for the objective.
- An outlier can move a mean; check whether the median tells the same story.
- Moving a proxy score is not reaching the goal (ROOT-18A); check the number is causally tied to the stated outcome.

## 5. Charts and presentation

- Bar axes start at zero; scales match across compared panels; units and periods are labeled.
- The title and text claim no more than the data shows; uncertainty and known limits are stated.
- Someone else could reproduce the number from the stated source, query, and filters.

## Verdict mapping

- `PASS`: method sound, a headline number recomputed, no material pitfall. Required caveats go in residual risk; a "share with caveats" outcome is still `PASS` when the caveats are stated in the target.
- `CHANGES_REQUIRED`: a recomputed number disagrees, a pitfall changes the conclusion, or the claim overstates the evidence.
- `NEEDS_CONTEXT`: raw data, the query, the denominator definition, or the run count is missing and could change the conclusion.
