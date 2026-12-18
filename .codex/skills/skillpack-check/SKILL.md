---
name: skillpack-check
description: Check the local Codex skillpack for structural health, missing sections, unsafe host-specific leaks, and verification alignment before a user or automation relies on it.
---

# Skillpack Check

Use this skill when the user asks whether the Codex skillpack is healthy, whether new skills conform, or whether a skill bundle needs maintenance.

## Contract

`skillpack-check` produces a structured health report with:

- `healthy`: true only when no required remediation remains.
- `summary`: one line safe to quote.
- `actions`: concrete remediation steps.
- `skills_checked`: count of inspected skills.
- `issues`: structured issue objects with skill, severity, code, and message.

Health here covers structural diagnostics; it does not establish semantic quality
or successful execution of each skill. Existing populated procedure headings such
as `Core Workflow`, `Process` and `CLI Execution Guide`, and explicit boundary
headings such as `Rules`, `Constraints` and `Non-Authorship Invariant`, are supported.
New skill templates can keep the canonical `Workflow` and `Anti-Patterns` titles.
Empty sections and heading examples inside code fences do not satisfy the check.
A reference into either host's skill tree may point to a checkout document, script,
or explicitly routed companion. Use paths from the checkout root in prose. Local
inline Markdown links resolve from the skill document and stay within the checkout,
including links through shared directories. Explicit host skill paths and their glob
matches stay within the named skill tree. Use explicit angle-bracket placeholders
in prose examples with caller-supplied names.
Personal paths and tool or configuration conventions from the other host are findings.

## Workflow

1. Run `.codex/skills/skillpack-check/scripts/skillpack_check.py` from the repo root.
2. Inspect every `.codex/skills/*/SKILL.md`.
3. Validate frontmatter and required body sections.
4. Check for host-specific leaks such as machine paths or non-Codex tool conventions.
5. Confirm `scripts/verify --codex-tooling` runs lifecycle verification when lifecycle skills are present.
6. Report actions before raw details.

Lifecycle inspection uses `scripts/verify`'s existing `VERIFY_CAPTURE_PATH` route
with a fake interpreter; it inspects dispatch without running the suites. Execute
the applicable suites separately when changing the skillpack. A resolved shell
variable is not a host-specific leak; binary availability still needs execution.

## Output Format

Return the one-line summary, action list, and JSON report path or inline JSON when requested.

## Anti-Patterns

- Treating warnings as successful health when they require action.
- Running this on every chat turn instead of on demand or as a bounded preflight.
- Using string matches as final semantic proof; use them only for leak detection and structural hints.
- Ignoring a missing verification hook.
