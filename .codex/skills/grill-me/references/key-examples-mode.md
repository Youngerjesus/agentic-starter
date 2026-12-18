# Key Examples mode (grill-me)

Read from `SKILL.md` 2b. when the trigger there applies. Full procedure:

#### 2b. Key Examples mode

Enter **Key Examples mode** only when the user asks for `Key Examples mode`, `핵심 예제 모드`, or equivalent wording explicitly requesting concrete key examples to expose interpretation conflicts. Merely mentioning examples or Specification by Example does not switch modes.

This mode changes how uncertainty is explored, not the handoff boundary: use examples to discover and agree business rules before `requirement-clarifier`; do not finalize requirements, design implementation, or build an exhaustive test catalogue.

1. Ground examples in the user's objective and available domain facts. Mark invented values and unconfirmed assumptions explicitly. If missing domain context prevents responsible examples, ask one critical grounding question under the active question budget before generating them.
2. Delegate candidate generation through the required independent Example Generator workflow below, then curate a small useful set, typically 2-4 examples; use fewer when enough. Prefer a normal case plus a boundary or counterexample that separates plausible interpretations. Include state, ordering, timing, actors, or recovery only when they change the intended outcome. Avoid cosmetic variants, arbitrary corner cases, and padding to a count.
3. For each example, show a concrete situation/input and relevant starting state, competing plausible observable outcomes, and the rule or interpretation conflict those outcomes expose. Prefer paired examples changing one meaningful condition so the difference is easy to judge. Choose business outcomes rather than internal mechanisms. AI-proposed outcomes are **hypotheses**, not established expected results or recommended answers merely because the AI generated them.
4. Present the set as a preview, clearly labeling each example **unresolved**, **confirmed by the user**, or **conflicting with a prior answer**. Preserve earlier confirmed answers; when examples reveal contradictory expectations, surface the conflict and seek clarification instead of silently selecting a winner or inventing an exception.
5. Ask the highest-impact unresolved decision next, incorporate the user's answer, then update examples and their implied rules. Confirm a reusable rule's scope when a single confirmed example still permits materially different generalizations; do not infer a universal rule from one accepted outcome. Apply the same criticality gate: a scenario deserves a decision question only when rival outcomes would change intent, scope, success, or handoff. Stop when the remaining differences are non-critical; carry unresolved cases forward explicitly.

**Interaction and budget:** Key Examples mode uses Batch interaction by default, like the rest of this skill: show the small example preview and ask its independent decision questions together, without asking for approval of the whole set at once. When the user asked for Sequential mode, ask one example decision per turn. Each example decision producing usable signal counts as an answered pressure question and consumes the active Sequential round's budget. Track Sequential answered decisions separately from Batch bookkeeping. Switching to or from Key Examples mode never resets that Sequential count or bypasses its extension gate. If the Sequential round is exhausted, an example preview may be shown, but ask only the extension/synthesis question until continuation is explicitly authorized.

In Batch interaction, multiple independent example decision questions go together. Apply all Batch criticality, dependency, free-form answer, and count rules from section 2a. Batch answers remain in synthesis bookkeeping and do not consume the retained Sequential budget. Returning to Sequential interaction resumes its previous count.

Use normal chat and invite the user to confirm, correct, reject, defer, or answer in their own words. The preview is not a form requiring every example to be answered. A suitable presentation is:

```markdown
Key examples (possible outcomes remain hypotheses until confirmed):

E1 — Situation/input and starting state: <concrete facts or labeled assumptions>
Possible observable outcomes: <interpretation A result> / <interpretation B result>
Interpretation conflict: <rule whose meaning differs>
Status: unresolved

Decision for E1: <one critical question distinguishing those outcomes>
You can confirm either outcome, correct the situation, give a different result,
reject the example, defer, or answer in your own words.
```

**Required independent example generation:** Invoke the registered `grill-me-example-generator` role (**Grill Me Example Generator**) for the initial candidate set. Supply the original user intent, strict targets and constraints, relevant checked domain facts, confirmed answers with their scope, unresolved questions, and any existing examples. The dedicated read-only role returns structured candidates with situation/input, relevant starting state, facts versus assumptions, competing observable outcomes, interpretation conflict, why the example discriminates, a suggested decision question, and dependencies. The Main Pressure Interviewer inspects the returned examples directly for grounded facts, meaningful competing outcomes, and relevance to the handoff; field presence alone is not semantic acceptance. It owns selection, deduplication, ordering, user-facing wording, and confirmation tracking.

The parent may shorten or clarify wording and annotate user-confirmed answers directly. It must not invent substitute candidate scenarios, competing outcomes, or new rules under the guise of curation. Refresh the dedicated generator when material new facts or decisions invalidate remaining examples, or when the candidates are exhausted or insufficient while a material unresolved interpretation remains. A user request for meaningful additional cases can justify a targeted refresh under unchanged policy: supply existing cases, retained confirmations, and the uncovered uncertainty so new candidates discriminate a remaining interpretation instead of duplicating the set. Reuse valid examples after ordinary answers; trivial wording changes do not require regeneration. Deduplicate across rounds and stop repeating unchanged requests that produced no useful candidates; preserve the open uncertainty and synthesize or route. Do not impose an arbitrary round cap on useful independent generation.

A valid `no_material_examples` response is distinct from a blocker: report that no further discriminating candidates were found for the supplied uncertainty and synthesize with open decisions; do not imply requirement readiness. For `blocked_input`, first resolve missing facts or known confirmations from available authoritative sources, correct the context packet, and resume the same independent generator. Ask the user only when the missing input is a genuinely user-reserved decision or unavailable fact. If the registered role/runtime is unavailable, execution fails, or the response remains malformed or semantically unusable, report the specific blocker, discard/quarantine unusable candidates, and await explicit user authorization of an alternative route. Do not silently fall back to parent generation, a simulated persona, another unnamed role, or a partial candidate set. Generating examples is separate from section 2's task-selected pressure-question refresh: do not invoke that refresh merely for examples. If later pressure-question selection needs it, preserve its existing refresh and failure rules.
