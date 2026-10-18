import asyncio
import json

import httpx

from api.harness.contracts import Paper, RunConfig
from api.harness.relevance import JevDecider, LLMDecider, OfflineDecider, route, verdicts
from tests.fakes import FakeLLM

CONFIG = RunConfig(question="How is long-context retrieval evaluated?")
PAPER = Paper(
    arxiv_id="2401.00001",
    title="T",
    year=2024,
    snippet="S",
    similarity=0.9,
    found_by="q",
    subtopic_id="s1",
)


def test_route_bands():
    assert route(0.7, CONFIG) == "accept"
    assert route(0.3, CONFIG) == "reject"
    assert route(0.5, CONFIG) == "adjudicate"


def test_verdicts_pair_papers_with_routes():
    (verdict,) = verdicts([PAPER], [0.91234], CONFIG, "x")
    assert (verdict.probability, verdict.route, verdict.decided_by) == (0.9123, "accept", "x")


def test_offline_decider_clamps_similarity():
    low = PAPER.model_copy(update={"similarity": -0.2})
    assert asyncio.run(OfflineDecider().probabilities("q", [PAPER, low])) == [0.9, 0.0]


def test_jev_request_follows_the_systemone_contract():
    seen = []

    def handler(request):
        seen.append((request.headers["Authorization"], json.loads(request.content)))
        return httpx.Response(
            200,
            json={"model": "jev-1.13.0", "answers": {"relevant": {"type": "noul", "noul": 0.83}}},
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    decider = JevDecider(api_key="test-key", client=client)
    assert asyncio.run(decider.probabilities("Q?", [PAPER, PAPER])) == [0.83, 0.83]
    auth, body = seen[0]
    assert auth == "Bearer test-key"
    assert body["model"] == "jev-latest"
    assert body["questions"]["relevant"]["type"] == "noul"
    assert "Research question: Q?" in body["state"]
    assert decider.name == "jev:jev-latest"


def test_jev_judges_every_subtopic_in_one_request():
    from api.harness.contracts import Subtopic

    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        values = iter([0.1, 0.2, 0.3])
        answers = {name: {"type": "noul", "noul": next(values)} for name in body["questions"]}
        return httpx.Response(200, json={"answers": answers})

    topics = [Subtopic(id=f"s{i}", name=f"Topic {i}", description="d") for i in (1, 2, 3)]
    decider = JevDecider(
        api_key="k", client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    assert asyncio.run(decider.topic_probabilities("Q?", topics, PAPER)) == [0.1, 0.2, 0.3]
    (body,) = seen  # one request for three subtopics
    assert list(body["questions"]) == ["topic_0", "topic_1", "topic_2"]
    assert all(q["type"] == "noul" for q in body["questions"].values())
    assert "Topic 2: d" in body["questions"]["topic_1"]["instructions"]
    assert decider.multi_topic and not OfflineDecider().multi_topic


def test_llm_decider_reads_the_probability():
    decider = LLMDecider(FakeLLM())
    assert asyncio.run(decider.probabilities("q", [PAPER])) == [0.8]
    assert decider.name == "llm:fake-llm"


def test_openai_llm_uses_the_responses_api_with_a_schema():
    from types import SimpleNamespace

    import pytest

    from api.harness.llm import OpenAILLM
    from api.harness.relevance import RelevanceJudgement

    class Responses:
        def __init__(self, parsed):
            self.parsed = parsed
            self.kwargs = None

        async def parse(self, **kwargs):
            self.kwargs = kwargs
            return SimpleNamespace(output_parsed=self.parsed)

    responses = Responses(RelevanceJudgement(probability=0.4, reason="r"))
    llm = OpenAILLM("gpt-test", client=SimpleNamespace(responses=responses))
    result = asyncio.run(llm.parse("instr", "prompt", RelevanceJudgement))
    assert result.probability == 0.4
    assert responses.kwargs == {
        "model": "gpt-test",
        "instructions": "instr",
        "input": "prompt",
        "text_format": RelevanceJudgement,
    }
    empty = OpenAILLM("gpt-test", client=SimpleNamespace(responses=Responses(None)))
    with pytest.raises(ValueError, match="no parsable output"):
        asyncio.run(empty.parse("i", "p", RelevanceJudgement))
