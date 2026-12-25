# Tasks

## 1. Verify the baseline before review

- [ ] 1.1 Confirm `git rev-parse HEAD` is `e563f5cc3696cd30395fc63bbe38557d3586897f` and that CI run `51805232306` shows success for all four jobs; record the result in the review.
- [ ] 1.2 Confirm the proposal lists eight capabilities and that `openspec/changes/document-repository-baseline/specs/` has exactly one `spec.md` for each, verified by `find` and the proposal text.
- [ ] 1.3 Run `openspec validate document-repository-baseline --strict --json`; expect exit 0, one passed item, and no issues or warnings.
- [ ] 1.4 Confirm the change touches only `openspec/changes/document-repository-baseline/`; `git status --porcelain` shows no application-file edits attributed to this change.

## 2. Reconcile review findings

- [ ] 2.1 For every requirement found to overstate current behavior, correct it and rerun the strict validation from 1.3; the command must again exit 0 with no issues.
- [ ] 2.2 Record any unresolved disagreement in the design's Risks section and confirm the reviewer accepts the stated limit before proceeding.

## Workflow follow-up

- After review and approval, archive the change and verify the eight capability specs appear under `openspec/specs/`.
- Commit the archived baseline through the repository's normal review path; do not begin implementation work as part of this documentation change.
