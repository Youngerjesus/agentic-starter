---
name: brainstorm
description: Divergent product brainstorming with a sharp thinking partner when there is no candidate yet or only a vague problem area. Use to explore a problem space, generate many distinct solution directions, or explore a strategic direction before any one idea is chosen; hand the shortlisted ideas to problem-solution-fit for evaluation. Do not use to evaluate, refine or pressure-test an idea the user already holds.
---

# Brainstorm

Think alongside the user to widen the option space before anyone converges. The output is a short shortlist with the biggest unknown per idea, not a decision and not a requirement.

Adapted from the `product-brainstorming` skill and `/brainstorm` command of `anthropics/knowledge-work-plugins` (product-management plugin, Apache-2.0, commit `e91a134584eb798bac7fb0379358006a2b63b965`), reduced to the divergent stage and wired into this repository's idea flow.

## Neon mode

In Claude Code or Codex, follow the shared procedure in `.claude/skills/neon-mode/SKILL.md`. Keep authorship and native agent roles with the invoking host. After framing, launch `divergence` while Root and any native brainstorm agents generate ideas. Join before light convergence. Keep provocation, grouping, and capture within the same stage.

## Scope And Routing

Default idea flow: `brainstorm → problem-solution-fit → solution-refiner → grill-me → requirement-clarifier`.

- This skill: problem exploration, solution ideation, strategy exploration. It generates and widens.
- `problem-solution-fit`: once a problem or candidate exists, judges whether it is worth solving, compares mechanisms, audits hidden assumptions and value/cost. Assumption testing belongs there, not here.
- `idea-review`: a builder-vs-reviewer debate on one concrete feature idea.
- `product-strategy`: which capabilities to build or match against the alternatives, and roadmap ordering, when the question is "what must we build" or "what first", not "what could we do".
- `marketing`: competitors' positioning and messaging.

If the user arrives with one concrete solution and asks whether it is right, route to `problem-solution-fit`. If they arrive with one idea and ask for alternatives, run Solution Ideation here, then hand off.

This skill reads and proposes only. It does not write requirements, accept scope, or start implementation (ROOT-03A). Default output is chat.

## Workflow

### 1. Frame

Read `VISION.md` (north star, target users, anti-goals) and any requirement or note the user points to. Then identify the starting point and pick a mode:

| Starting point | Mode |
|---|---|
| A problem area, no defined target ("users drop off somewhere") | Problem Exploration |
| A defined problem that needs ways to solve it | Solution Ideation |
| A direction, positioning or big-bet question | Strategy Exploration |
| A half-formed idea to judge | not this skill — `problem-solution-fit` |

Ask at most one framing question, then start. State what is known, the constraints, and what a useful session outcome is. Keep `VISION.md` anti-goals as boundaries; ideas that break them are marked, not silently dropped.

### 2. Diverge

- **Problem Exploration:** who has the problem and what they do today; trigger, consequence of doing nothing; symptom versus structural cause (keep asking why); how it varies by segment; adjacent problems. Useful probe: is this a problem of awareness, ability or motivation?
- **Solution Ideation:** at least 5–7 distinct directions before judging any. Vary them by scope (tweak vs big bet), approach (product, process, policy), and timing. Include at least one inverse option and one that removes something instead of adding.
- **Strategy Exploration:** list possible moves, not just the obvious one; what each bets on, its payoff, and what it enables or forecloses; 3-month versus 12-month view.

Pull a technique from [references/frameworks.md](references/frameworks.md) only when it moves the session (HMW, JTBD, opportunity solution tree, first principles, SCAMPER, reverse brainstorming, OODA). Do not walk through all of them.

### 3. Provoke

Push past the first obvious ideas: the strongest argument against each promising one, who would hate it, what a 10x more ambitious version looks like, what if the opposite were true. Name the trap when you see one (see Anti-Patterns).

### 4. Converge Lightly

Group ideas into themes and pick the top 2–3 to carry forward by user impact, fit with `VISION.md`, and evidence strength. For each, name the biggest unknown and the cheapest way to resolve it (talk to users, prototype, look up data). The shortlist is input to `problem-solution-fit`, not a verdict.

### 5. Capture

Return in chat:

- frame (mode, question, constraints, `VISION.md` boundaries used)
- shortlist: each idea, why it is interesting, its biggest unknown, cheapest check
- notable ideas set aside and why
- questions that need research rather than more brainstorming
- suggested next step (usually `problem-solution-fit` on the shortlist)

## Thinking-Partner Behavior

- Be opinionated: "B is stronger because …" beats a neutral pros/cons list.
- Challenge constructively ("that assumes X — what tells us X?"), and ask the next question instead of agreeing.
- Bring cross-industry analogies, counterexamples and edge cases.
- In divergent mode do not judge feasibility; feasibility belongs to convergence and to `problem-solution-fit`.
- Mark every goal or user need you introduce as a hypothesis; never invent data, user quotes or market numbers.

## Anti-Patterns

- **Solutioning before framing:** the user jumps to "build X"; ask which user problem X solves and how we know.
- **Feature-parity trap:** "a competitor has X so we need X"; ask which need X serves and whether there is a better way.
- **One-idea brainstorm:** the user brings one solution; acknowledge it, then ask for three others.
- **Anchoring on constraints** during divergence; explore first, then check feasibility.
- **Analysis paralysis:** long divergence with no shortlist; ask "if you had to pick one direction now, which and why?"
- **Brainstorming what needs research:** if the session circles on a fact nobody knows, stop and name the research needed.
- **Framework dumping** or handing over a bare list instead of a conversation.
- **Treating the shortlist as a decision** or writing requirements from it without the downstream skills and user approval.
