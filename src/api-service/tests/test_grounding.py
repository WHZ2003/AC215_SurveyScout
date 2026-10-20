"""An LLM accepts a (paper, subtopic) pair only with the paper's own words, checked by code."""

import asyncio

from api.harness.contracts import Paper, RunConfig, RunState
from api.harness.relevance import BatchAdjudication, BatchScreen, LLMDecider, quotes
from api.harness.workflow import Harness
from api.storage import Storage
from tests.fakes import FakeLibrary, FakeLLM

PAPER = Paper(
    arxiv_id="2401.00001",
    title="Long-Context Retrieval Benchmarks",
    snippet="We introduce a benchmark for retrieval over long contexts, with twelve models.",
    found_by="q",
    subtopic_id="s1",
)


def test_a_quote_must_be_the_papers_own_words():
    assert quotes("a benchmark for retrieval over long contexts", PAPER)
    assert quotes("A Benchmark for Retrieval, over long-contexts!", PAPER)  # case, punctuation
    assert quotes("Long-Context Retrieval Benchmarks", PAPER)  # the title counts
    assert not quotes("a benchmark that evaluates RAG pipelines", PAPER)  # not in the paper
    assert not quotes("long contexts", PAPER)  # too short to show anything
    assert not quotes("benchmark for retrieval over long", PAPER.model_copy(update={"snippet": ""}))


class Ungrounded(FakeLLM):
    """Confident about every pair, but quotes words the papers never use."""

    def __init__(self, adjudicator_quotes):
        super().__init__()
        self.adjudicator_quotes = adjudicator_quotes

    async def parse(self, instructions, prompt, schema):
        result = await super().parse(instructions, prompt, schema)
        if schema is BatchScreen:
            for paper in result.papers:
                paper.evidence = dict.fromkeys(paper.evidence, "a sentence the paper never says")
        if schema is BatchAdjudication and not self.adjudicator_quotes:
            for decision in result.decisions:
                decision.evidence = ""
        return result


def run_with(model):
    state = RunState(
        run_id="grounding",
        coverage_version=2,
        config=RunConfig(question="How is long-context retrieval evaluated?", max_rounds=1),
    )
    asyncio.run(Harness(state, FakeLibrary(), model, LLMDecider(model), Storage()).run())
    assert state.status == "done", state.error
    return state


def test_a_confident_pair_without_a_quote_goes_to_the_adjudicator():
    state = run_with(Ungrounded(adjudicator_quotes=True))
    decisions = list(state.decisions.values())
    assert {d["verdict"]["route"] for d in decisions} == {"adjudicate"}  # 0.8 became uncertain
    assert all(d["include"] and d["evidence"] for d in decisions)  # the adjudicator quoted


def test_without_the_papers_own_words_nothing_is_included():
    state = run_with(Ungrounded(adjudicator_quotes=False))
    assert not any(d["include"] for d in state.decisions.values())
    assert not state.cards


def test_an_included_pair_keeps_its_quote_for_the_report():
    state = run_with(FakeLLM())
    included = [d for d in state.decisions.values() if d["include"]]
    assert included and all(d["evidence"] for d in included)  # "why included", per pair
