"""Meaning-preservation checks reject fact and structure loss."""

from plain_language_desk.preservation import check_preservation

NOISY_SENTENCE = "The operator " + "very " * 18 + "checks the valve before the team starts the pump."
CLEAN_SENTENCE = "The operator checks the valve before the team starts the pump."
NOISY = " ".join([NOISY_SENTENCE] * 6)
CLEAN = " ".join([CLEAN_SENTENCE] * 6)
FACTUAL = (
    "The operator must check the value 42 before the meeting starts. "
    "You may review the report at https://example.com/report before 14:30 UTC. "
    "The team checks the valve and the pump every morning before work starts. " * 1
)
LONG_FACTUAL = (FACTUAL + " ".join([CLEAN_SENTENCE] * 3)).strip()


def test_unchanged_document_is_verified():
    result = check_preservation(NOISY, NOISY, mode="minimal")
    assert result["status"] == "verified"
    assert result["dropped"] == []


def test_fact_dropping_is_rejected():
    result = check_preservation(LONG_FACTUAL, CLEAN, mode="full")
    assert result["status"] == "rejected"
    categories = {item["category"] for item in result["dropped"]}
    assert {"numbers_units", "urls_links", "modality_negation"} <= categories


def test_modal_strength_change_is_rejected():
    original = "The operator must check the value 42 before the meeting starts. " + CLEAN
    candidate = original.replace("must", "may", 1)
    result = check_preservation(original, candidate, mode="full")
    assert result["status"] == "rejected"
    assert any(item["category"] == "modality_negation" for item in result["dropped"])


def test_negation_drop_is_rejected():
    original = "The operator must not skip the valve check before the team starts work. " + CLEAN
    candidate = original.replace("must not", "must", 1)
    result = check_preservation(original, candidate, mode="full")
    assert result["status"] == "rejected"
    assert any(item["category"] == "modality_negation" for item in result["dropped"])


def test_code_table_and_link_changes_are_rejected():
    original = (
        CLEAN + "\n\nRead [the guide](https://example.com/guide) and `config.yaml`.\n\n"
        "```python\nprint(1)\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |\n"
    )
    candidate = CLEAN + "\n\nRead the guide and config.yaml.\n"
    result = check_preservation(original, candidate, mode="full")
    assert result["status"] == "rejected"
    categories = {item["category"] for item in result["dropped"]}
    assert {"urls_links", "code_spans", "code_blocks", "tables"} <= categories


def test_heading_rename_needs_review_not_rejected():
    original = "# Overview\n\n" + CLEAN
    candidate = "# Summary\n\n" + CLEAN
    result = check_preservation(original, candidate, mode="full")
    assert result["status"] == "needs_review"
    assert result["dropped"] == []
    assert any(item["category"] == "headings" for item in result["changed"])


def test_minimal_mode_rejects_unrelated_sentence_edit():
    original = NOISY + " The operator records the result in the shared folder."
    candidate = original.replace("records", "notices", 1)
    # Provide a finding span only for the first noisy sentence to leave the last one untargeted.
    findings = [{"rule": "WS-07", "deduction": 1, "start": 0, "end": 20}]
    result = check_preservation(original, candidate, mode="minimal", findings=findings)
    assert result["status"] == "rejected"
    assert any(item["category"] == "minimal_edits" for item in result["dropped"])


def test_protected_terms_are_enforced():
    missing = check_preservation(CLEAN, CLEAN.replace("operator", "worker"), mode="full",
                                 protected_terms=["operator"])
    assert missing["status"] == "rejected"
    kept = check_preservation(CLEAN, CLEAN, mode="full", protected_terms=["operator"])
    assert kept["status"] == "verified"


def test_unverified_status_never_claims_verified(monkeypatch):
    import plain_language_desk.improve as improve_module
    monkeypatch.setattr(improve_module, "check_preservation",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    result = improve_module._preservation_safe("a " * 60, "a " * 60, mode="full")
    assert result["status"] == "unverified"
