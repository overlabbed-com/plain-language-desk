"""R-35: bounded candidate generation, advisory ranking, and hard gates."""

from plain_language_desk.improve import improve_text
from plain_language_desk.ruleset import current as current_ruleset

RS = current_ruleset()
NOISY_SENTENCE = "The operator " + "very " * 18 + "checks the valve before the team starts the pump."
NOISY = " ".join([NOISY_SENTENCE] * 4)
CLEAN = " ".join(["The operator checks the valve and the pump before the team starts work in the morning."] * 4)
CLEAN2 = CLEAN.replace("checks", "inspects")
FACTUAL = (
    "It shall be noted that the utilization of the aforementioned system is required "
    "to be initiated prior to the commencement of the undertaking of the verification "
    "of the aforementioned provisions, and it is essential that this be accomplished "
    "in a timely manner by the addressees without any exception whatsoever. "
    "The operator must check the value 42 before the meeting starts. You may review the report."
)


class FakeWriter:
    def __init__(self, outputs, model="writer-a", cost=None):
        self.outputs = list(outputs)
        self.prompts = []
        self.model = model
        self.cost = cost
        self.usage = {"calls": 0, "estimated_cost_usd": None}

    async def complete(self, system, user):
        self.prompts.append((system, user))
        self.usage["calls"] += 1
        if self.cost is not None:
            self.usage["estimated_cost_usd"] = self.cost
        return self.outputs.pop(0)


class FakeRanker:
    def __init__(self, answer='{"best": 2}', model="ranker-b"):
        self.answer = answer
        self.model = model
        self.calls = 0

    async def complete(self, system, user):
        self.calls += 1
        return self.answer


async def _run(text, writer, *, candidates=1, rank=False, ranker=None, **kwargs):
    return await improve_text(
        text, "", 1, "full", writer, RS.prompt("full"), RS.bar, RS.ref, RS.scorer_path,
        candidates=candidates, rank=rank, ranking_client=ranker, **kwargs,
    )


async def test_multiple_candidates_are_generated_and_ranker_selects_only_eligible():
    writer = FakeWriter([CLEAN, CLEAN2])
    ranker = FakeRanker('{"best": 2}')
    result = await _run(NOISY, writer, candidates=2, rank=True, ranker=ranker)
    assert result["text"] == CLEAN
    assert result["final_score"] == 100
    assert result["candidates_generated"] == 2
    assert result["provenance"]["model_calls"] == 3
    assert result["provenance"]["ranking"]["used"] is True
    assert result["provenance"]["ranking"]["applied"] is False
    assert result["provenance"]["ranking"]["reason"] == "advisory_only_unqualified"
    assert result["provenance"]["ranking"]["recommended_candidate"] == 2
    assert result["provenance"]["ranking"]["advisory"] is True
    assert result["provenance"]["ranking"]["prompt_hash"]
    outcomes = [item["outcome"] for item in result["round_trace"]]
    assert outcomes == ["accepted", "eligible_not_selected"]
    assert ranker.calls == 1


async def test_ranker_cannot_rescue_a_fact_dropping_candidate():
    writer = FakeWriter(["Use it.", CLEAN])
    ranker = FakeRanker('{"best": 1}')
    result = await _run(FACTUAL, writer, candidates=2, rank=True, ranker=ranker)
    assert result["final_score"] is None or result["text"] == FACTUAL
    assert result["passed"] is False
    assert result["round_trace"][0]["outcome"] == "rejected"
    assert result["round_trace"][0]["reason"] == "preservation_rejected"
    assert result["provenance"]["ranking"]["used"] is False


async def test_invalid_ranker_answer_falls_back_without_changing_gates():
    writer = FakeWriter([CLEAN, CLEAN2])
    ranker = FakeRanker("not json")
    result = await _run(NOISY, writer, candidates=2, rank=True, ranker=ranker)
    assert result["text"] == CLEAN
    assert result["provenance"]["ranking"]["used"] is False
    assert result["provenance"]["ranking"]["reason"] == "ranking_unavailable"


async def test_ranking_without_configured_client_is_advisory_fallback():
    writer = FakeWriter([CLEAN, CLEAN2])
    result = await _run(NOISY, writer, candidates=2, rank=True, ranker=None)
    assert result["text"] == CLEAN
    assert result["provenance"]["ranking"]["used"] is False
    assert result["provenance"]["ranking"]["reason"] == "not_configured"


async def test_same_family_ranker_is_marked_self_critique():
    writer = FakeWriter([CLEAN, CLEAN2], model="same-model")
    ranker = FakeRanker('{"best": 2}', model="same-model")
    result = await _run(NOISY, writer, candidates=2, rank=True, ranker=ranker)
    assert result["text"] == CLEAN
    assert result["provenance"]["ranking"]["self_critique"] is True
    assert result["provenance"]["ranking"]["applied"] is False


async def test_model_call_cap_stops_remaining_candidates(monkeypatch):
    monkeypatch.setenv("IMPROVE_MAX_MODEL_CALLS", "1")
    writer = FakeWriter([CLEAN, CLEAN2])
    result = await _run(NOISY, writer, candidates=2)
    assert result["candidates_generated"] == 1
    assert len(writer.prompts) == 1
    assert "candidate_cap_reached" in result["warnings"]
    assert result["complete"] is False


async def test_cost_ceiling_stops_remaining_candidates(monkeypatch):
    monkeypatch.setenv("IMPROVE_COST_CEILING_USD", "0.5")
    writer = FakeWriter([CLEAN, CLEAN2], cost=1.0)
    result = await _run(NOISY, writer, candidates=2)
    assert result["candidates_generated"] == 1
    assert "cost_ceiling_reached" in result["warnings"]
    assert result["complete"] is False


async def test_unverified_form_candidate_is_not_accepted():
    unverified = CLEAN + " The team added 999 newtons."
    writer = FakeWriter([unverified])
    result = await _run(NOISY, writer, candidates=1)
    assert result["round_trace"]
    assert result["round_trace"][0]["outcome"] == "rejected"
    assert result["round_trace"][0]["reason"] in ("preservation_rejected", "preservation_needs_review")
    assert result["text"] == NOISY
    assert result["passed"] is False


async def test_chunked_path_respects_the_shared_model_call_cap():
    long_text = ("# Part One\n\n" + (CLEAN + "\n\n") * 35
                 + "# Part Two\n\n" + (CLEAN + "\n\n") * 35)
    assert len(long_text) > 12000
    writer = FakeWriter([CLEAN] * 10)
    result = await improve_text(
        long_text, "", 1, "full", writer, RS.prompt("full"), RS.bar, RS.ref, RS.scorer_path,
        max_model_calls=1,
    )
    assert len(writer.prompts) == 1
    assert result["provenance"]["model_calls"] == 1
    assert result["complete"] is False
    assert "candidate_cap_reached" in result["warnings"]
