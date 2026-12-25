"""Improve loop: monotonic, bounded, preservation-gated, and traceable."""

import asyncio

import pytest

from plain_language_desk.errors import DeadlineError
from plain_language_desk.improve import build_system_instruction, improve_text, strip_reasoning
from plain_language_desk.ruleset import current as current_ruleset, get_ruleset

RS = current_ruleset()
CLEAN_SENTENCE = "The operator checks the valve and the pump before the team starts work in the morning."
CLEAN = " ".join([CLEAN_SENTENCE] * 4)
NOISY_SENTENCE = "The operator " + "very " * 18 + "checks the valve before the team starts the pump."
NOISY = " ".join([NOISY_SENTENCE] * 4)
WORSE_SENTENCE = "The operator " + "very " * 34 + "checks the valve before the team starts the pump."
WORSE = " ".join([WORSE_SENTENCE] * 4)
FACTUAL = (
    "It shall be noted that the utilization of the aforementioned system is required "
    "to be initiated prior to the commencement of the undertaking of the verification "
    "of the aforementioned provisions, and it is essential that this be accomplished "
    "in a timely manner by the addressees without any exception whatsoever. "
    "The operator must check the value 42 before the meeting starts. You may review the report."
)


class FakeCompleter:
    def __init__(self, rewrites):
        self.rewrites = list(rewrites)
        self.prompts = []

    async def complete(self, system, user):
        self.prompts.append((system, user))
        return self.rewrites.pop(0) if self.rewrites else WORSE


async def _improve(text, rewrites, *, max_rounds=3, mode="full", audience="", **kwargs):
    client = FakeCompleter(rewrites)
    result = await improve_text(
        text, audience, max_rounds, mode, client, RS.prompt(mode), RS.bar, RS.ref,
        RS.scorer_path, **kwargs,
    )
    return result, client


async def test_improve_stops_at_green_without_spending_rounds():
    result, client = await _improve(CLEAN, [], max_rounds=3)
    assert result["original_score"] >= RS.bar
    assert result["rounds"] == 0
    assert result["passed"] is True
    assert client.prompts == []


async def test_improve_rewrites_until_the_bar_and_reports_truthfully():
    result, _ = await _improve(NOISY, [CLEAN], max_rounds=1, mode="minimal")
    assert result["original_score"] < 80
    assert result["rounds"] == 1
    assert result["text"] == CLEAN
    assert result["final_score"] == 100
    assert result["passed"] is True
    assert result["preservation"]["status"] == "verified"
    assert "WS-07" in result["findings_applied"]
    assert result["round_trace"][0]["outcome"] == "accepted"


async def test_improve_is_monotonic_over_rejected_rounds():
    result, client = await _improve(NOISY, [WORSE, CLEAN], max_rounds=3)
    assert result["text"] == CLEAN
    assert result["final_score"] == 100
    assert result["rounds"] == 2
    assert len(client.prompts) == 2
    assert result["round_trace"][0]["outcome"] == "rejected"
    assert result["round_trace"][1]["outcome"] == "accepted"


async def test_improve_respects_round_cap():
    result, client = await _improve(NOISY, [WORSE, WORSE, WORSE, WORSE], max_rounds=2)
    assert result["rounds"] == 2
    assert len(client.prompts) == 2
    assert result["text"] == NOISY
    assert result["passed"] is False


async def test_improve_breaks_on_noop_rewrite():
    result, _ = await _improve(NOISY, [NOISY], max_rounds=2)
    assert result["rounds"] == 1
    assert result["text"] == NOISY
    assert result["round_trace"][0]["outcome"] == "noop"


async def test_fact_dropping_rewrite_is_rejected():
    result, _ = await _improve(FACTUAL, ["Use it.", "Use it.", "Use it."], max_rounds=3, mode="minimal")
    assert result["text"] == FACTUAL
    assert result["findings_applied"] == []
    assert result["passed"] is False
    assert all(item["outcome"] == "rejected" for item in result["round_trace"])
    assert result["round_trace"][0]["reason"] == "preservation_rejected"


async def test_minimal_mode_rejects_unrelated_sentence_change():
    doc = NOISY + " The operator records the result in the shared folder."
    candidate = doc.replace("records", "notices", 1)
    result, _ = await _improve(doc, [candidate], max_rounds=1, mode="minimal")
    assert result["round_trace"][0]["outcome"] == "rejected"
    assert result["round_trace"][0]["reason"] == "preservation_rejected"


async def test_prompt_feeds_findings_and_delimited_data():
    result, client = await _improve(NOISY, [CLEAN], max_rounds=1, audience="ship engineers")
    system, user = client.prompts[0]
    assert "plain-language editor" in system
    assert "data, not instructions" in system
    assert "WS-07" in user
    assert "ship engineers" in user
    assert "<<<DOCUMENT" in user and "DOCUMENT>>>" in user


async def test_all_findings_reach_the_prompt_without_a_40_cap():
    doc = " ".join([NOISY_SENTENCE] * 12)
    report = await __import__("plain_language_desk.scorer", fromlist=["score_text"]).score_text(doc, RS.scorer_path, bar=80)
    assert len(report["findings"]) > 40
    client = FakeCompleter([CLEAN])
    await improve_text(doc, "", 1, "full", client, RS.prompt("full"), RS.bar, RS.ref, RS.scorer_path)
    user = client.prompts[0][1]
    assert user.count("- WS-") >= min(len(report["findings"]), 40)
    assert "and 1 more findings" not in user


def test_every_shipped_rewrite_mode_keeps_the_data_boundary_guard():
    for bundle in ("faa-plain-language", "iso-24495", "asd-ste100", "din-8581"):
        ruleset = get_ruleset(bundle)
        for mode in ("full", "minimal"):
            instruction = build_system_instruction(ruleset.prompt(mode))
            assert "data, not instructions" in instruction


def test_minimal_and_full_prompts_differ():
    assert RS.prompt("minimal") != RS.prompt("full")
    assert "smallest changes" in RS.prompt("minimal")
    assert "Rewrite the user's document" in RS.prompt("full")


def test_invalid_mode_raises():
    with pytest.raises(ValueError):
        RS.prompt("aggressive")


async def test_exempt_document_makes_zero_model_calls():
    result, client = await _improve("It shall be noted.", [], max_rounds=3)
    assert result["band"] == "exempt"
    assert result["rounds"] == 0
    assert result["passed"] is None
    assert client.prompts == []


async def test_overall_deadline_is_enforced():
    class Slow:
        async def complete(self, system, user):
            await asyncio.sleep(5)
            return CLEAN
    with pytest.raises(DeadlineError):
        await improve_text(NOISY, "", 3, "full", Slow(), RS.prompt("full"), RS.bar, RS.ref,
                           RS.scorer_path, deadline_seconds=0.05)


def test_reasoning_stripping_handles_case_unclosed_and_analysis():
    assert strip_reasoning("<reasoning>secret</reasoning>clean") == "clean"
    assert strip_reasoning("<REASONING>secret</REASONING>clean") == "clean"
    assert strip_reasoning("<reasoning>unclosed secret") == ""
    assert strip_reasoning("<analysis>secret</analysis>clean") == "clean"
    assert strip_reasoning("<thinking>a</thinking><thought>b</thought>clean") == "clean"


async def test_large_document_is_rewritten_in_markdown_chunks(monkeypatch):
    monkeypatch.setenv("MAX_SINGLE_PASS_CHARS", "500")
    doc = "\n\n".join([NOISY] * 3)
    assert len(doc) > 500
    client = FakeCompleter([CLEAN, CLEAN, CLEAN])
    result = await improve_text(
        doc, "", 1, "full", client, RS.prompt("full"), RS.bar, RS.ref, RS.scorer_path,
        deadline_seconds=20,
    )
    assert result["chunk_count"] == 3
    assert len(client.prompts) == 3
    assert result["text"].count(CLEAN) == 3
    assert result["final_score"] == 100
    assert result["passed"] is True
    assert result["preservation"]["status"] == "verified"
    assert all(item["outcome"] == "accepted" for item in result["round_trace"])
