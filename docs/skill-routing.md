# Skill Routing: Repository Skills vs Plugin Skills

Claude Code loads this repository's skills from `.claude/skills/` and the user-level plugin skills synced from claude.ai (`engineering:*`, `design:*`, `animatedwebs:*`). Several of them cover the same ground. This table says which one to use.

## Principle

- Work inside this repository's workflow (requirements, plans, implementation, review, verification, the real rendered product, `DESIGN.md`) uses the **repository skill**. Repository skills carry this repo's gates, ownership rules, and evidence standards; plugin skills do not.
- Generic, external, operational, or standalone-document work (production incidents, third-party PRs, Figma or external mockups, user-research synthesis, one-off docs) uses the **plugin skill**.
- When both seem to apply, prefer the repository skill and use the plugin skill only for what the repository skill does not cover.

## Engineering

| Plugin skill | Overlapping repository skills | Use the repository skill when | Use the plugin skill when |
|---|---|---|---|
| `engineering:debug` | `systematic-debugging` | A bug, test failure, flaky test, or unexpected behavior in this repo (root cause must be proven before any fix) | Quick triage of production logs, error rates, or a bad deploy with monitoring/source-control connectors |
| `engineering:code-review` | `implementation-brake`, `review-guidelines`, `codex-review`, `agy-review`, `claude-review`, `task-orchestration` review stage | Reviewing a candidate inside the requirement/plan workflow, or external review under ROOT-18V (the opposite host plus read-only Agy) | A one-off review of an outside PR URL or diff not tied to a requirement |
| `engineering:architecture`, `engineering:system-design` | `ai-agent-system-design`, `architecture`, `system-design`, `data-system-designer`, `data-system-reviewer`, `root-cause-solution` | AI 에이전트 시스템 전체 설계/검토는 `ai-agent-system-design`; 집중 동학·다른 복합 시스템도 `ai-agent-system-design`의 심화 workflow; 서비스/API blueprint는 `system-design`, 특정 ADR은 `architecture`, 데이터 정합성은 `data-system-*`, 근거 있는 원인의 해결안은 `root-cause-solution`. `ai-agent-system-design`, `system-design`, `architecture`는 호출한 호스트가 주도하고 기본으로 Neon XHigh가 병렬 자문한다. 독립 역할은 조건부로 선택하며 3모델 고급 모드는 명시 요청 때만 사용한다. | 저장소 워크플로 밖의 일반 설계 문서. |
| `engineering:testing-strategy` | `tdd-workflow`, `scenario-brake` | Writing tests while implementing (`tdd-workflow`) or pressure-testing a plan's scenarios (`scenario-brake`) | A standalone test plan or strategy document |
| `engineering:tech-debt` | `code-gardening`, `reset-rebuild` | Measured complexity/dependency diagnosis or approved structural improvement (`code-gardening`); Bounded delete-and-rebuild (`reset-rebuild`) | A prioritized tech-debt backlog or audit write-up |
| `engineering:documentation` | `context-sync` | Re-aligning CLAUDE.md, docs, and `.claude` guidance after a requirement or policy change | A new README, runbook, or onboarding guide |
| `engineering:deploy-checklist` | `closeout` | Final hygiene and local commit after review/evaluation evidence passes (`closeout`) | Pre-release checks before shipping to production |
| `engineering:incident-response`, `engineering:standup` | none | — | Always |

## Design

| Plugin skill | Overlapping repository skills | Use the repository skill when | Use the plugin skill when |
|---|---|---|---|
| `design:design-critique` | `visual-qa-hardening`, `plan-design-review` | QA of this project's rendered UI (`visual-qa-hardening`), or critiquing a UI-bearing plan before implementation (`plan-design-review`) | Quick feedback on a Figma link, screenshot, or external mockup |
| `design:design-system` | `design-consultation` | Establishing or updating this project's visual system and `DESIGN.md` (ROOT-14) | Auditing an existing component library's naming, tokens, or variant docs |
| `design:accessibility-review` | `ux-review`, `plan-ux-review` | Accessibility as part of a live task-flow audit (`ux-review`) or a user-facing plan review (`plan-ux-review`); `visual-qa-hardening` checks contrast only | A focused WCAG 2.1 AA audit of a page or design |
| `design:user-research`, `design:research-synthesis` | `ux-review`, `plan-ux-review`, `problem-solution-fit`, `sales` | Reviewing a user-facing plan (`plan-ux-review`), auditing a live flow (`ux-review`), judging whether a problem is worth solving (`problem-solution-fit`), or pulling what customers said about this product into verbatim-quote themes (`sales`, customer voice) | Planning research (interview guides, surveys), or usability-study synthesis such as affinity maps and NPS reports |
| `design:design-handoff` | none | — | Always |
| `design:ux-copy` | `marketing` | Outward copy that sells or announces the product: landing page, launch post, announcement email, README pitch (`marketing`, copy check) | In-product microcopy: buttons, errors, empty states, onboarding UI text |
| `animatedwebs:*` | `design-consultation` | Anything governed by this project's `DESIGN.md` | A new animated landing/marketing site, or a cinematic hero, when `DESIGN.md` does not govern it |

## Go-to-Market

Go-to-market work has two repository skills, split by what the work is about, not by which Anthropic plugin a procedure came from. Each is one entry point with procedures in its `references/` folder, so the skill list stays short. Procedures adapted from the `small-business` plugin live under whichever of the two matches the job.

| The work | Repository skill (procedure) | Not this skill |
|---|---|---|
| Competitors, positioning, differentiation | `marketing` (competitive brief) | Whether the problem is worth solving: `problem-solution-fit`; which capabilities to build or match: `product-strategy` (capability mode) |
| Launch, announcement or campaign plan | `marketing` (launch plan) | Feature requirements the plan needs: `requirement-clarifier` |
| Outward copy sounds machine-written, off-voice or over-claimed | `marketing` (copy check) | Visual identity and `DESIGN.md`: `design-consultation` |
| Site not found in search or AI answers; robots.txt, llms.txt, schema.org | `marketing` (site visibility audit) | Page speed regressions: `benchmark` |
| Ideal customer profile, who to target first | `sales` (customer profile) | Persona and task-flow review of a plan: `plan-ux-review` |
| What customers said (verbatim quotes, themes) | `sales` (customer voice) | Live usability audit: `ux-review` |
| Answering a specific objection | `sales` (objection) | — |
| Price and plan structure | `sales` (pricing) | — |

If the `marketing:*`, `sales:*` or `small-business:*` plugins are installed later, use the repository skill for work on this repository's product, and the plugin skill for CRM, ad-account, accounting or other connector-driven operations the repository skills do not cover.

## Product Management

The repository skills `brainstorm`, `metrics-review` and `product-strategy` were adapted from the Anthropic `product-management` plugin (`anthropics/knowledge-work-plugins`). If that plugin is installed, route as follows.

| Plugin skill | Overlapping repository skills | Use the repository skill when | Use the plugin skill when |
|---|---|---|---|
| `product-management:product-brainstorming`, `/brainstorm` | `brainstorm`, `problem-solution-fit`, `idea-review` | Generating options for this product (`brainstorm`), then judging them (`problem-solution-fit`) | Brainstorming for something outside this repository |
| `product-management:write-spec` | `requirement-clarifier`, `requirement-stress-questioner`, `grill-me` | Any requirement or acceptance contract for this repository | A standalone PRD for another audience or tool |
| `product-management:metrics-review` | `metrics-review` | This product's metric tree and periodic reviews against `VISION.md` | Reviewing metrics pulled live through connected analytics tools for something outside this repository |
| `product-management:competitive-brief`, `product-management:roadmap-update` | `product-strategy`, `marketing` | Which capabilities to build or match against the alternatives, or ordering this product's candidates and requirements (`product-strategy`); competitors' positioning and messaging (`marketing`, competitive brief) | Sales battle cards, or roadmaps synced with a team tracker |
| `product-management:synthesize-research` | `problem-solution-fit`, `plan-ux-review`, `sales` | Judging whether a researched problem is worth solving (`problem-solution-fit`), or turning what this product's customers said into verbatim-quote themes (`sales`, customer voice) | Synthesizing interview notes, surveys or tickets into themes |
| `product-management:stakeholder-update`, `product-management:sprint-planning` | none | — | Always (team communication and sprint capacity) |

Product metrics and OAC are different layers: a requirement's OAC (and `oac-verifier`) judges whether one implementation produced its accepted observations in a test run, including, optionally, that a product metric's recording fires correctly; `metrics-review` judges the product metric values over time after launch.

## Shared Consultation

`multi-model-consultation` (both `.codex/skills/` and `.claude/skills/`) owns explicit multi-model opinions and synthesis for any question. It discovers available models and user selections, preserves participant/count/budget constraints, and compares actual expressed reasoning. `architecture` and `system-design` keep design authority with the invoking host and use a parallel Neon companion by default. Explicit multi-model requests use the shared protocol.

## Session Handoff

`handoff`는 작업을 다른 AI나 세션에 넘기거나 받은 작업을 이어갈 때 쓴다. 인계서, 핵심 대화 발췌, 핵심 문서 사본을 한 폴더에 담는 절차를 두 호스트가 공유한다. 같은 세션의 하위 작업 배정은 기존 위임 절차, 장기 기억 기록과 조회는 `agent-memory`를 따른다.

## 작업 재개와 실험

- 해결 방법이 열려 있거나 이전 작업의 실패·반례를 찾아야 하면 [operation-loop](../.claude/skills/operation-loop/SKILL.md)를 쓴다. 과거 경험 조회는 `context-loader`에 맡긴다.
- 여러 가설을 실험으로 비교하고 이어 갈 때는 [exploration-loop](../.claude/skills/exploration-loop/SKILL.md)를 쓴다. 속도와 자원 최적화는 `performance-engineering`에서 다룬다.
- [neon-mode](../.claude/skills/neon-mode/SKILL.md)는 참여 스킬이 호출하는 읽기 전용 자문 절차다. 외부 전송과 비용은 승인 범위를 지킨다. 호스트만 사용하도록 지정하면 자문을 호출하지 않는다.

## Maintenance

Update this table when a repository skill or a synced plugin is added, removed, or renamed. The short form of the principle lives in `CLAUDE.md`; this document holds the detailed table.
