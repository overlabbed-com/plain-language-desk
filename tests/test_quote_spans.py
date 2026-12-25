"""Shared quotation-span extraction and the scoring mask contract."""

from plain_language_desk.scoring_engine import mask_quotes, parse_document, quote_spans


def _spans(text: str):
    return quote_spans(parse_document(text))


def test_straight_quotation_offsets_and_delimiters():
    text = 'The officer said, "The fire started in the kitchen." The team met on Monday.'
    spans = _spans(text)
    assert len(spans) == 1
    span = spans[0]
    assert text[span.start:span.end] == '"The fire started in the kitchen."'
    assert span.inner == "The fire started in the kitchen."
    assert (span.opening, span.closing) == ('"', '"')


def test_curly_quotation_offsets_and_delimiters():
    text = "The note said, “The valve is closed.” The operator left."
    spans = _spans(text)
    assert len(spans) == 1
    span = spans[0]
    assert text[span.start:span.end] == "“The valve is closed.”"
    assert span.inner == "The valve is closed."
    assert (span.opening, span.closing) == ("“", "”")


def test_apostrophes_and_single_quotes_are_not_quotations():
    assert _spans("The operator doesn't touch the valve.") == []
    assert _spans("She said 'hello' and left.") == []


def test_unmatched_quote_is_not_a_quotation():
    assert _spans('The label says "open.') == []
    assert _spans('The label says "open') == []


def test_quotation_containing_a_full_stop_is_one_span():
    text = 'The officer said, "The fire started. Then it spread." She left.'
    spans = _spans(text)
    assert len(spans) == 1
    assert spans[0].inner == "The fire started. Then it spread."


def test_quotation_marks_in_code_are_excluded():
    text = (
        'The prose has "this quote".\n\n'
        'Inline `"not this"` stays code.\n\n'
        '```text\n"nor this"\n```\n'
    )
    spans = _spans(text)
    assert [span.inner for span in spans] == ["this quote"]


def test_span_offsets_survive_unicode_text():
    text = "Préface: “Café déjà vu.” The note stays on one line."
    spans = _spans(text)
    assert len(spans) == 1
    assert text[spans[0].start:spans[0].end] == "“Café déjà vu.”"


def test_multiple_quotes_are_sorted_by_source_offset():
    text = 'First "alpha" then "beta" and "gamma".'
    spans = _spans(text)
    assert [span.inner for span in spans] == ["alpha", "beta", "gamma"]
    assert [span.start for span in spans] == sorted(span.start for span in spans)


def test_mask_quotes_blanks_straight_and_curly_spans_without_moving_text():
    text = 'She said "the valve is closed" and “stop the pump” before leaving.'
    masked = mask_quotes(text)
    assert len(masked) == len(text)
    assert "the valve is closed" not in masked
    assert "stop the pump" not in masked
    assert masked.startswith("She said ")
    assert masked.endswith(" before leaving.")


def test_mask_quotes_leaves_apostrophes_alone():
    assert mask_quotes("The operator doesn't touch the valve.") == "The operator doesn't touch the valve."


def test_mask_quotes_keeps_the_current_unmatched_quote_fallback():
    text = 'Open "quote'
    masked = mask_quotes(text)
    assert masked == "Open " + " " * (len(text) - 5)

    trailing = 'Open "'
    assert mask_quotes(trailing) == " " * len(trailing)
