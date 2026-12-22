# Browser desk accessibility checklist

The browser desk is a review surface. Form checks never prove meaning is
unchanged, and the interface must say so at every decision point.

## Automated checks

`tests/test_verification_ui.py` verifies the static page contract:

- Every control has a label or an accessible name.
- Score and review status regions use `role="status"` and `aria-live="polite"`.
- Accept, Copy, and Download require the review confirmation and stay blocked
  for rejected, unverified, or not-applicable form checks.
- The diff renders `<del>` and `<ins>` elements with visually hidden
  "Removed:" and "Added:" prefixes. Color is never the only marker.
- The page uses `textContent` and DOM creation for all user data and imported
  packs. It does not use `innerHTML`.
- Keyboard activation works for every button, select, checkbox, and file input.
  The page traps no focus and uses native controls.
- All dynamic text uses DOM nodes or `textContent`; no code path uses
  `innerHTML`. A pinned Playwright keyboard and XSS browser test is still
  required before claiming full browser E2E coverage.

## Manual keyboard checklist

1. Tab from the top of the page. Each control shows a visible 3-pixel focus ring.
2. Paste or open a document. Tab to Score and press Enter. Focus returns with a
   status announcement and the findings list is readable.
3. Open Improve and let it finish. Tab through the acceptance confirmation.
   Confirm Accept, Copy, and Download stay disabled until the box is checked.
4. Open the diff summary and confirm the page states how many spans were
   removed and added. Screen readers announce "Removed:" and "Added:" labels.
5. Activate "Show in source" on a finding. Focus moves to the highlighted
   source span. After a rewrite, the live region says whether the finding
   appears in the draft or is not present.
6. Import a pack. Confirm its name and controls read as text, and Clear saved
   packs removes it.
7. Confirm the verification bar reads "Form checks passed; meaning not
   checked" when no semantic check ran, or "no contradiction found by this
   model" only when an advisory check covered enough sentences.

## Tooling

The static contract tests run in Python without a browser download. A pinned
Playwright keyboard and accessibility-audit job is not yet wired into this
repository; that remains an explicit acceptance gap and must fail rather than
skip once added.
