# Editorial advisory

`editorial_advisory` is an optional, deterministic review of formulaic wording.
It does not add or subtract score points. It does not say who wrote the text,
and a finding is not proof of AI authorship.

## How to use it

Set `editorial_advisory: true` on a single `/v1/score` request or an
`/v1/improve` request. The MCP tools `score_prose` and `improve_prose` accept
the same boolean. The default is false: no block is returned and the response
is unchanged.

On `/v1/score` the block describes the submitted text. On `/v1/improve` it
describes the final `text` returned by the request.

For English text the top-level block has this shape:

```json
{
  "status": "checked",
  "advisory": true,
  "rule_pack": "editorial-register",
  "rule_pack_version": "1.0.0",
  "notice": "These findings point to possible formulaic wording. They do not show who or what wrote the text.",
  "findings": [
    {
      "rule": "staged-opener",
      "title": "Staged opener",
      "message": "This announces the next point rather than making it. Start with the point.",
      "start": 64,
      "end": 77,
      "line": 1,
      "column": 65,
      "evidence": "Let's dive in"
    }
  ]
}
```

`start` and `end` are Unicode code-point offsets into the text that the block
describes. `text[start:end]` equals `evidence`; line and column are one-based.
Findings are sorted by start and then rule. A finding has no severity, score,
or confidence value because none is calibrated.

For a supported language other than English, `status` is `not_applicable`,
`reason_code` is `language_unsupported`, and `findings` is empty. The block
still has the advisory flag, rule-pack id, version, and notice. For English,
`status` is `checked`.

## Rules in pack editorial-register 1.0.0

| Rule | Title | What to check |
|---|---|---|
| `assistant-residue` | Assistant-style social wrapper | This looks like a conversational wrapper. State the point without the greeting or offer. |
| `knowledge-limit-disclaimer` | Knowledge-limit disclaimer | This describes a model limit, not the document's subject. Remove it, or state the evidence gap plainly. |
| `stock-ai-phrasing` | Stock AI phrasing | This is a stock phrase that adds little. Say what happened in plain words. |
| `staged-opener` | Staged opener | This announces the next point rather than making it. Start with the point. |
| `dramatic-closer` | Dramatic closer | This repeats the point for emphasis. Let the result stand on its own. |
| `borrowed-authority` | Borrowed authority | This appeals to unnamed experts. Name the source and what it said, or remove the claim. |
| `inflated-significance` | Inflated significance | This claims more weight than the event may deserve. State the change plainly. |
| `sales-language` | Sales language | This promotional word can be replaced with a concrete description. |
| `arguing-with-no-one` | Arguing with no one | This answers an objection no one raised. State the point directly. |
| `fake-candid-opener` | Fake-candid opener | This sounds candid without adding information. State the point. |
| `not-x-not-y-fragment` | Not-X-not-Y fragment | This fragment sequence repeats a contrast. Write one direct sentence. |
| `drama-question` | Drama question | This question announces a reveal. State the answer. |
| `worth-noting-filler` | Worth-noting filler | This phrase delays the point. Remove it and state the point. |
| `kicker-suspense` | Kicker suspense | This delays the point for effect. State it directly. |
| `imagine-a-world` | Imagine-a-world framing | This hypothetical framing adds no fact. Describe the real situation. |
| `truth-is-simple-assertion` | Truth-is-simple assertion | This says the answer is simple without giving it. State the claim. |

The check matches parsed prose only. It ignores direct quotations, inline
code, fenced code, tables, and front matter. It does not flag curly quotes,
dashes, bold text, hyphenation, or passive voice. Those are either score
rules or weak signals.

## Limits and evidence

The 2026-12-25 investigation (15:22 UTC, 7:22 AM Pacific) screened this set
against 245,977 words of negative controls in 144 source documents:

- 88 PLD pre-test source documents: 113,169 words.
- 32 PLD held-out test source documents: 25,759 words. The rule list was
  frozen before this scan and was not changed after it.
- 24 Humanist public human-prose documents: 107,049 words.

The frozen 16-rule set returned no findings in those controls. A first
20-rule draft returned 3 hits in the pre-test set and 2 in the Humanist
corpus; the sayings, shallow -ing, and stacked-qualifier families and a
duplicate rule were removed before the frozen scan.

On Humanizer's 26 illustrative "before" examples the set fired on 8; it fired
on none of the 26 "after" examples. Those are teaching examples, not a
benchmark. This investigation had no labelled set of AI-generated positive
examples, so recall is unknown. A zero-hit control is not proof that a rule is
generally clean, and the absence of a finding is not evidence that a person
wrote the text.

The check is deterministic and local. It makes no model call, no network call,
and adds no data store. It never changes `score`, `passed`, `band`,
`findings`, `mechanics_passed`, `result_hash`, `preservation`, or
`verification`. It is not added to those lists, and no gate reads it.

## Attribution and versioning

The rule patterns draw on Humanizer and Humanist; see
[ATTRIBUTION.md](ATTRIBUTION.md). Change the pack version whenever the rule set
changes. A rule change needs a fresh negative-control screen.
