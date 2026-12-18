# Advanced Thinking Mode: Tri-Frontier Model Systems Consultation (Codex + Claude + Gemini)

This runbook governs **Advanced Thinking Mode (고급 사고 모드)** in `ai-agent-system-design`.
When the user requests Advanced Thinking Mode, 3-frontier-model synthesis (`codex` + `claude` + `gemini`), or cross-provider systems thinking, the invoking Root agent orchestrates all three frontier model families in blind first-pass analysis and synthesizes their system dynamics designs or evaluations.

It builds on the shared transport and safety boundaries in [cli-consultation.md](../../multi-model-consultation/references/cli-consultation.md).

---

## 1. Tri-Frontier Participant Topology

All three frontier AI provider families must contribute independent *Thinking in Systems* reasoning before Root synthesizes:

| Frontier Family | CLI / Execution Surface | Role in Tri-Model Consultation |
|---|---|---|
| **Codex (OpenAI GPT)** | Native when Root is Codex (or via `thinking-in-systems-architect` / `thinking-in-systems-reviewer` subagent); external `codex exec --model <model> --sandbox read-only --ephemeral --json -` when Root is Claude or when 3 external CLI runs are requested | Independent systems-thinking design or evaluation from the OpenAI frontier family |
| **Claude (Anthropic Claude)** | Native when Root is Claude (or via local systems-thinking subagent); external `claude -p --model <model> --permission-mode plan --tools '' ...` when Root is Codex or when 3 external CLI runs are requested | Independent systems-thinking design or evaluation from the Anthropic frontier family |
| **Gemini (Google Gemini)** | External `agy --new-project --model=<gemini-model> --mode=plan --sandbox --disable-slash-commands --output-format=stream-json ...` | Independent systems-thinking design or evaluation from the Google Gemini frontier family |

### Identity & Diversity Rules

1. **Three Distinct Provider Families**: Verify that the three participants resolve to **OpenAI (Codex)**, **Anthropic (Claude)**, and **Google (Gemini via AGY)**. Do not count AGY routed to a Claude model plus Claude CLI as two distinct families.
2. **Preflight Model Discovery**:
   - Inspect available selectors before calling (`agy models`, `claude --help`, and Codex `models_cache.json` identifier/freshness metadata without dumping full config or secrets).
   - Record **configured**, **observed**, **self-reported**, or **unresolved** identity for each of the 3 participants.
3. **Failure Honesty**:
   - If any of the 3 frontier models is unavailable, times out, or fails authentication, report that participant's failure immediately in the Tri-Model table. Never fabricate a missing model's opinion or silently replace Gemini/Claude/Codex with a duplicate family.

---

## 2. Blind Parallel Systems Thinking Brief

Send the **exact same unbiased brief** (bounded to `1..12,000` characters, analysis-only, no Root favored draft) to each frontier model participant.

### Standardized Brief Structure

```markdown
[ANALYSIS-ONLY SYSTEMS THINKING BRIEF — DO NOT MODIFY FILES, RUN IMPLEMENTATION, OR SPAWN SUB-CALLS]
Return plain Markdown directly in your response. Do not call Write or ExitPlanMode, do not write plan files, and do not run shell commands or read skill/repository files unless Relevant Source Paths below explicitly require direct file inspection.

Mode: DESIGN | REVIEW
System / Harness Target: <concise description of the system, harness, or inter-module architecture>
Relevant Source Paths / Bounded Excerpts: <accessible paths + line ranges, plus sanitized facts summary for no-tools advisors>
Constraints & Non-Goals: <accepted constraints, invariants, and non-goals>

Apply Donella Meadows' "Thinking in Systems" principles independently:
1. Elements, Interconnections, Purpose & Paradigm:
   - What is the foundational Paradigm vs. the concrete Goal?
   - What is the Global Objective vs. each module/agent's Local Objective? Where can local success cause global failure (e.g., 0% end-to-end pass rate despite working modules)?
2. Stocks, Inflows, Outflows & Buffers:
   - What are the critical Stocks, Inflows, Outflows, conservation laws, and buffer requirements?
3. Feedback Loops & Delays:
   - Identify key Reinforcing (R) and Balancing (B) loops.
   - Where do Observation, Decision, or Actuation Delays risk oscillation, overshoot, or acting on stale state?
4. Observability, Rejection-as-Information & Adaptive Control:
   - How should whole-system behavior be measured?
   - Where do rejections/drop-offs terminate as dead ends instead of returning as structured Information Flow?
   - Where is the system over-controlled vs. adaptively learning?
5. System Traps (Check all 6):
   - Seeking the Wrong Goal, Rule Beating, Drift to Low Performance, Success to the Successful, Shifting the Burden, Escalation.
6. Resilience, Self-Organization & Leverage Points:
   - Evaluate Resilience and Self-Organization (meta-optimization).
   - Rank your recommended design decisions or fixes by Leverage Point (Parameters -> Buffer & Stock / Feedback & Delays / Information Flow / Structure & Rule -> Self-Organization -> Goal -> Paradigm).
   - State your strongest alternative, key uncertainty, and what observation would reverse your recommendation.
```

### Live CLI Execution Guardrails (Verified against Live `codex`, `claude`, and `agy` Runs)

- **Claude (`claude -p ... --permission-mode plan --tools '' --output-format json`)**:
  - Because `--permission-mode plan` injects Claude Code's plan-file prompt while `--tools ''` disables tools, omitting the plain-Markdown instruction can cause Claude to emit raw `<invoke name="Write">` / `<invoke name="ExitPlanMode">` XML tags or stall. Always include the plain-Markdown / no-`Write`/`ExitPlanMode` line above and verify `subtype == "success"`, `is_error == false`, and observed model identity in `modelUsage`.
- **Codex (`codex exec --model <model> --sandbox read-only --ephemeral --json -`)**:
  - When invoked inside the repository root without an explicit instruction to avoid reading skill files on self-contained briefs, Codex may spend an extra turn running `cat .codex/skills/ai-agent-system-design/SKILL.md`. Keep the guard line above so self-contained briefs complete in a single turn, and verify `turn.completed` plus a non-empty `agent_message`.
- **Gemini (`agy --new-project --model=<gemini-model> --mode=plan --sandbox --disable-slash-commands --output-format=stream-json ...`)**:
  - Emits NDJSON starting with `{"event":"init","init":{"model":"..."}}` and ending with `{"event":"result","result":{"status":"SUCCESS","response":"..."}}`. The stderr line `warning: --mode plan has no effect while slash command expansion is disabled.` is expected when `--disable-slash-commands` is combined with `--mode=plan`.
- **Post-Run Verification**:
  - Use `python3` with [systems_audit.py](../scripts/systems_audit.py) `verify-tri-run <manifest.json>` to deterministically validate all three captured `stdout.txt` files and confirm 3-provider-family diversity (`openai`, `anthropic`, `google`).

---

## 3. Dialectical Systems Synthesis Across Codex, Claude, and Gemini

After collecting the independent outputs from **Codex**, **Claude**, and **Gemini**, the invoking Root agent synthesizes them without majority voting:

1. **Cross-Model Dynamics Comparison**:
   - Compare the Stocks, Flows, Reinforcing/Balancing Loops, and Delay bottlenecks identified by each of the 3 models.
   - Highlight emergent failure paths (such as zero-yield filter starvation or critic-generator escalation) caught by one model that others missed.
2. **System Trap Triangulation**:
   - Consolidate the 6 System Traps findings across all 3 models, verifying each claimed trap against the actual repository artifacts or design constraints.
3. **Leverage Point Arbitration**:
   - When one model proposes a low-leverage **Parameter** tweak (e.g., changing a threshold or retry count) and another proposes a higher-leverage **Information Flow**, **Feedback/Delay**, **Self-Organization**, or **Goal/Paradigm** intervention, evaluate whether the parameter tweak merely masks a structural flaw (*Shifting the Burden*).
   - Prefer the highest-leverage durable intervention that closes the dynamic mechanism within accepted scope.
4. **Required Tri-Model Synthesis Table**:

| Frontier Participant & Actual Model | Provider / Identity Evidence | Core Stock/Flow & Loop Diagnosis | System Traps Identified | Highest-Leverage Intervention Proposed | Status & Access Scope |
|---|---|---|---|---|---|
| **Codex** (`<model>`) | OpenAI (`configured/observed/...`) | ... | ... | ... | `complete/failed/partial` |
| **Claude** (`<model>`) | Anthropic (`configured/observed/...`) | ... | ... | ... | `complete/failed/partial` |
| **Gemini** (`<model>` via AGY) | Google (`configured/observed/...`) | ... | ... | ... | `complete/failed/partial` |

Follow the table with:
- **Convergent System Insights**: Structural dynamics confirmed across models and verified against the target.
- **Divergent Views & Root Arbitration**: Why Root accepted or rejected specific claims based on system dynamics and repo evidence, preserving material dissent.
- **Integrated Design or Review Verdict**: Unified blueprint or severity-ordered findings with Leverage Point rankings.
