# Product Metric Hierarchy

Reference for `metrics-review`. Adapted from `anthropics/knowledge-work-plugins` product-management `metrics-review` (Apache-2.0, commit `e91a134584eb798bac7fb0379358006a2b63b965`); the Counter-Metrics section and the leading/lagging gate rule were added here. Examples are illustrations, not default targets.

## Levels

- **North star:** one metric for the core value delivered. Example shapes: weekly users completing the core workflow; weekly completed transactions; weekly teams with 3+ contributing members.
- **L1 health (3–6):** lifecycle stages that matter now.
- **L2 diagnostic:** used to explain L1 movement; not reported as goals.

## L1 Stages And Typical Metrics

| Stage | Question | Typical metrics |
|---|---|---|
| Acquisition | Are new users finding the product? | new signups, visitor→signup conversion, channel mix, cost per acquisition (paid only) |
| Activation | Do new users reach the value moment? | activation rate, time to activate, setup completion |
| Engagement | Do active users get value? | DAU/WAU/MAU, stickiness (DAU/MAU), core-action frequency, feature adoption |
| Retention | Do users come back? | D1/D7/D30 retention by cohort, churn, resurrection |
| Monetization | Does value turn into revenue? | free→paid conversion, MRR, ARPU, net revenue retention |
| Satisfaction | How do users feel? | NPS/CSAT, support volume and resolution time, review sentiment |

Monetization metrics touch real money. Reading and reporting them is fine; any change to pricing, billing or refunds is a user decision (ROOT-18J).

## Defining Activation

Compare retained and churned users: which early action did retained users take that churned users did not? The activation event should predict retention, be reachable in the first session or days, and be a real action (created first project, invited a teammate), not a page view.

## Retention Reading

Plot cohort curves. An early steep drop points to activation; a steady decline to engagement; a flattening curve is a stable retained base. Newer cohorts retaining better than older ones is evidence that product changes work.

## Leading And Lagging

- Leading indicators move fast and predict (activation rate, core-action frequency). They are what a short window can show.
- Lagging indicators confirm over weeks (D30 retention, churn, revenue).
- Neither kind is a requirement's completion gate. Review both on cadence; at requirement level only the recording's correctness is checked (OAC "Product metric recording").

## Setting Targets

Need a reliable baseline first. Then consider benchmark, current trajectory (an already-rising metric needs a target above its trend), effort invested, and confidence. Give a commit target and a stretch target. Key results measure outcomes (user behavior), not outputs (features shipped); 2–3 objectives with 2–4 key results each is plenty.

## Counter-Metrics

Pair each target with a metric that worsens if the target is gamed: activation rate with D7 retention; signups with activation rate; notifications sent with unsubscribe rate; support resolution time with reopen rate.

## Dashboard Principles

North star and L1 at the top, trends over time rather than single numbers, the target line visible, and a definition next to each metric. Avoid vanity totals, unlabeled denominators and too many charts to read in one minute.
