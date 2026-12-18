# Customer Voice

Show what customers actually said about a topic, in their own words, grouped into themes.

## Inputs

- **Topic:** a feature, problem, objection, competitor, price, or open-ended ("what comes up most").
- **Period:** default the last 90 days; a short window on a small product produces an empty report.
- **Sources:** interview notes or transcripts, support or feedback email, in-app feedback, public reviews (app stores, review sites, Product Hunt, community threads), survey answers. Pasted text, exported files, or public pages fetched from the web.

## Steps

1. **List the sources** and check each one opened. A source that failed, was rate-limited or came back empty is recorded by name and the work continues. Remove duplicates of the same message captured twice.
2. **Separate customer speech from the team's.** Only what the customer said counts.
3. **Extract quotes, strictly:** on-topic, verbatim, 1-3 sentences, with speaker (name or anonymized label, role if known), date, source, and one line of context. A summary written by someone else is context, never a quote.
4. **Group into 3-5 themes** for an open-ended topic. Each theme has a one-line label, a count of independent mentions, and the 2-3 clearest quotes. Rank by count, not by how loud one complaint was.
5. **Read behavior too, when the user provides it:** refunds, cancellations, drop-off points, repeat contacts on the same issue often show up before the complaints do. Report what the data shows; when a reason is not recorded, say "not recorded" instead of guessing.

## Output

- Themes with quote blocks and counts.
- Sources used, and how many customers each theme covers.
- **Gaps:** sources not reached, and where the topic never came up (stated as "no mention in these sources", never "customers don't care").
- Optional: one line per theme on what it may mean for the product, marked as interpretation. Product changes go to `requirement-clarifier`.

Quotes are for the user's own analysis; ask before putting any customer's words in public copy.
