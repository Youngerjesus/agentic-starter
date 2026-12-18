# Accessibility Checklist (WCAG 2.1 AA quick reference)

Use this list inside Pass 7 of [review-sections.md](./review-sections.md). It is a starting checklist, not a full conformance audit. Adapted from Anthropic's `design:accessibility-review` plugin skill (knowledge-work-plugins).

## Criteria to check

- Perceivable
  - 1.1.1 Meaningful images have text alternatives.
  - 1.3.1 Structure and relationships are conveyed with semantic markup, not only visual style.
  - 1.4.3 Text contrast is at least 4.5:1 (3:1 for large text).
  - 1.4.11 UI components and graphics have at least 3:1 contrast.
- Operable
  - 2.1.1 Every function works with the keyboard alone.
  - 2.4.3 Focus order is logical.
  - 2.4.7 The focus indicator is visible.
  - 2.5.5 Touch targets are at least 44x44 CSS pixels.
- Understandable
  - 3.2.1 Focus alone does not trigger unexpected changes.
  - 3.3.1 Errors are identified and described in text.
  - 3.3.2 Inputs have labels or instructions.
- Robust
  - 4.1.2 Every UI component exposes a name, role, and value.

## Common failures

Low contrast, form fields without labels, interactive elements unreachable by keyboard, missing alt text, focus traps in modals, missing landmarks, autoplay media without controls, time limits without extension.

## Testing order

1. Automated scan (finds only part of the issues; do not treat a clean scan as a pass).
2. Keyboard-only walk through the real task flow.
3. Screen reader check (VoiceOver or NVDA) of the key steps.
4. Contrast measurement of the key text and controls.
5. Zoom to 200% and check that the layout does not break.

Report each step as observed, `BLOCKED`, or not run. Do not claim a screen reader or keyboard result that was not exercised.
