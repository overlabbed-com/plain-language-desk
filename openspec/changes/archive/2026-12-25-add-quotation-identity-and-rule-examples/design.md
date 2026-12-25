# Design

## Context

- Before this change, `check_preservation` ran twelve checks and returned
  `checks`, `found`, `retained`, `dropped`, `changed`, and `warnings`. It had
  no quotation identity category. Quoted numbers and modal verbs already
  reached the literal and modality checks, but the quoted words themselves
  had no comparison.
- Sentence scoring calls `mask_quotes(text)` to blank double-quoted spans.
  That function is local to one sentence and has a conservative fallback for
  an unmatched quote. No extractor exposes the spans to preservation, and its
  scoring behavior must not change.
- `rule_catalog()` in `scoring_engine.py` is the single source for the four
  shipped rule catalogs: 35 rule entries in total. None has an `examples`
  field, although R-03 requires examples of violation and fix.
- The four ruleset prompt files are covered by the signed manifests. Editing
  them would require the release signing key, a manifest refresh, and a
  version decision. The runtime already appends a global guard to every
  rewrite instruction in `improve.py`. The reported `prompt_hash` hashes only
  the ruleset prompt before that guard is added.

## Goals / Non-Goals

**Goals:**

- Reject a candidate that changes the words of a clearly matched quotation.
- Require review when a source quotation is removed or only its delimiters
  change.
- Return a violation and fix example for every rule in every shipped catalog.
- Keep the score, deductions, and scoring inputs unchanged.
- Make prompt provenance cover the runtime guard, without adding an
  unevaluated prompt instruction or touching signed ruleset files.

**Non-Goals:**

- Proving semantic equivalence, or detecting every restatement of a quote.
- Single-quoted dialogue, nested quotations, or a new warning for a quotation
  that was added without a source match. These need a separate design and
  more evidence about false positives.
- Changing the ruleset prompt files, ruleset versions, or signatures.
- The opt-in AI-tell advisory discussed during exploration. It is a separate
  decision and no part of this change.

## Decisions

### 1. Compare quotation identity as a multiset of normalised inner text

Extract quotation spans from the parsed prose blocks, not from the raw
document. The existing parser has already excluded front matter, fenced code,
tables, headings' syntax, and other non-prose regions. Each span records its
inner text and its opening and closing delimiter.

Normalise the inner text by collapsing runs of whitespace to one space and
stripping the ends. Do not change case, punctuation, word order, or the quote
characters inside the text. Compare source and candidate as multisets, so a
repeated quotation must remain present the same number of times.

Classify an unmatched source quotation as follows:

- If the candidate has an unmatched quotation span left after exact matches,
  treat the source quotation as changed. Add a `quotations` drop record.
- If not, treat the quotation as removed. Add a `quotations` warning and
  change record, which produces `needs_review` unless a hard check rejects.
- A matched span whose opening or closing delimiter differs from the source
  is a delimiter-only change: warning and `needs_review`.

Unmatched candidate quotations do not create a new check when every source
quotation is still present. This keeps the change about quotation identity,
not a new rule about invented quotations.

### 2. One span extractor; scoring output stays byte-identical

Add one quote-span helper for fully matched straight and curly double-quoted
text. Preservation uses the spans and their source offsets. The scoring mask
uses the same fully matched spans, but keeps its current fallback for an
unmatched quote exactly as it is today. A characterisation test covers
straight quotes, curly quotes, an unmatched quote, and an apostrophe so a
refactor cannot silently change a score.

Using the parsed blocks rather than the sentence list keeps a quotation that
contains a full stop in one span. Single quotation marks are not extracted:
they are ambiguous with apostrophes and with dialogue.

### 3. Extend the existing preservation report shape

Add `quotations` to `checks` when the check runs, and add matching
`found`/`retained` counts. Record a hard difference in `dropped` and a
reviewable difference in `changed`, both with a category of `quotations`.
The status rules stay unchanged: one drop means `rejected`; otherwise a
warning means `needs_review`; no difference leaves `verified` alone. A text
with no matching quotation runs cheaply and does not change its status.

No new status, field family, or contract version is needed. The extra check
name and counts are additive. Keep `verification.contract_version` at `1.0`,
because the meaning of the existing fields has not changed. Name the new
check in the API documentation and changelog.

### 4. Do not add a prompt instruction; use the runtime guard for provenance

R-35 requires a recorded live evaluation before a prompt change becomes a
default. This environment has no live evaluator or blinded human acceptance
pairs: `plain-language-desk eval --mode live` fails closed with
`live_mode_unavailable`. The design's fallback therefore applies. Do not add
a quotation sentence to the prompt; the deterministic preservation check is
the quotation guarantee.

The guard is still part of the instruction actually sent. Build the complete
instruction through one helper, and use that helper both to send it and to
compute the reported `prompt_hash`. This fixes the present hash gap without
changing prompt text: the hash covers the existing data-boundary guard and
keeps its field name and format. Document that meaning in the changelog. Do
not edit the four signed prompt files or their manifests.

A later change may add a quotation prompt instruction only after recording
the R-35 live evaluation on the frozen slice with matching model and prompt
hashes.

### 5. Keep examples in the existing rule catalog source

Add an `examples` object to each entry returned by `rule_catalog()`:

- `violation`: a short sentence that shows the fault.
- `fix`: the corrected sentence for the same content.
- `keep` (optional): a legitimate use that the rule must not flag.

Write examples in the catalog's language (German for DIN) and make each one
illustrate the rule's requirement and its stated deduction. They are
documentation, not scored fixtures. A catalog-validation helper runs when a
shipped ruleset loads and fails, naming the rule, when a required example is
missing, empty, or the wrong type. Existing catalog consumers see only one
new object on each rule.

Do not store the examples in the signed bundle files. They are rule
descriptions attached to identifiers that the shared scorer emits, and
putting them in the catalog keeps one source of truth without another signing
step.

## Risks / Trade-offs

- [A valid edit may need to change a quotation] → That is now an explicit
  rejection, not a silent rewrite. Editing quoted text needs a separate
  explicit path, which this change does not add.
- [Quotation matches produce false rejects] → Match only clear, complete
  straight or curly double-quote pairs; normalise whitespace only; keep the
  existing exclusion rules; add benign apostrophe, unmatched-quote and code
  controls.
- [Whitespace normalisation hides a meaningful change] → Word changes,
  punctuation, case and order still differ. A whitespace-only change is
  treated as no change.
- [A prompt instruction would change model behavior without qualification] →
  Do not add one. R-35 needs a recorded live evaluation, and no live
  evaluator or blinded acceptance pairs are available here. The
  deterministic gate works without it.
- [The prompt hash changes for every improve response] → Announce the new
  input coverage in the changelog and add a test that the hash follows the
  complete instruction.
- [Examples drift from scorer behavior] → Validate their required shape for
  every emitted rule and review all 35 against the rule requirement in the
  same change. Leave `keep` out where no clear false-positive case exists.

## Migration Plan

No store, schema, or dataset migration. Existing API fields keep their names
and meaning; the new check, counts and examples are additive. A candidate
that changes a quotation may now be rejected where it previously passed.
That is the intended behavior change.

Deploy the code without changing any signed bundle. Roll back by reverting
the deployment; no migration or data repair is needed. Update the changelog
and API documentation to name the `quotations` check, the `examples` field,
and the wider meaning of `prompt_hash`.
