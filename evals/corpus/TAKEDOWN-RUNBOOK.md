# Corpus takedown and erratum runbook

This runbook is in force before the first snapshot lands. A public release is a
point of no return for copies already published, forked, mirrored, or absorbed
into third-party models: a takedown cleans this corpus only and cannot recall
those copies.

## Roles and contacts

- **Corpus owner role:** `corpus_owner` (named in `evals/thresholds.json` and
  `DATASHEET.md`). The owner decides scope, records the tombstone, and approves
  the corrective pull request.
- **Rights-holder intake route:** open an issue at
  <https://github.com/overlabbed-com/plain-language-desk/issues> titled
  `[corpus rights] <item id or URL>` (or use GitHub private vulnerability
  reporting when the report is sensitive). Include the item identifier, the
  claimed right, and the requested action.
- **Target response time:** acknowledgement within 5 business days of intake;
  immediate temporary removal from the active manifest when a credible rights
  claim identifies a specific item, pending verification.
- **Corrective pull request path:** branch from `main` as
  `corpus/takedown-<item-id>` (or `corpus/erratum-<item-id>`), apply the action
  to `evals/corpus/`, update `test_freeze.json`, run
  `python -m plain_language_desk.evals --mode replay` (or
  `plain-language-desk eval --mode replay`), and open a pull request to `main`
  that names the tombstone and affected baselines. Never rewrite old result
  reports.

## Takedown procedure

1. **Confirm and scope.** Identify the exact `manifest.json` item identifier,
   snapshot bytes hash, label hash, derived fixtures, and any near-duplicate
   cluster. Record the requester and claimed right. Do not debate ownership in
   public issue comments.
2. **Apply the takedown to a copy first.** Use
   `plain_language_desk.evals.apply_takedown(corpus_root, item_id, reason,
   dry_run=True, replacement=...)`. A test-split removal requires a same-genre
   replacement that was pre-registered with a recorded baseline before candidate
   scores were viewed; otherwise validation fails with
   `test_rotation_requires_replacement`. A pre-publication or dev/calibration
   removal needs no replacement.
3. **Leave a tombstone.** The action writes `evals/corpus/tombstones/<item-id>.json`
   with the removed item's hashes, reason, manifest version before/after, and
   replacement identifiers. Tombstones are append-only.
4. **Rotate exposed canaries.** Any test-split or canary takedown retires the
   active canary, writes an unseen replacement, records both SHA-256 hashes and
   the reason in `evals/corpus/rotations.json`, and leaves a canary tombstone.
5. **Bump the manifest and freeze.** The manifest `corpus_version` increments,
   `ATTRIBUTIONS.md` is regenerated from the manifest, and `test_freeze.json`
   gets a new `freeze_version`, refreshed test slice/label/rubric/config hashes,
   and the prior test manifest hash appended to `invalidated_baselines`.
6. **Invalidate baselines.** Baselines keyed to the prior manifest/test-freeze
   hashes are invalid. Gates resume only after the new baseline is recorded and
   reviewed in the corrective pull request.
7. **Verify.** Run the offline replay gate. It must either pass on the new
   manifest or report the expected pre-registered replacement state; a frozen
   hash mismatch is a failure. Confirm no removed snapshot bytes remain in the
   active manifest or `snapshots/` tree; keep only the tombstone record.

## Erratum procedure

For a factual correction (wrong quote, version, hash, or attribution) without a
rights removal, open `corpus/erratum-<item-id>`, create a new manifest version,
update the affected label/snapshot with a recorded reason, re-freeze the test
slice if it is a test item, and note that old results are kept unchanged and no
longer compare to the new freeze.

## Evidence that must be recorded

- tombstone path and content hashes;
- `rotations.json` entry with retired and replacement hashes plus reason;
- old and new `corpus_version` and `test_freeze.json` hashes;
- list of invalidated baselines;
- replay report paths and exit code, and the corrective pull request link.
