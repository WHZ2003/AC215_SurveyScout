"""Search chunks must not hide answer evidence at the end of an original abstract."""

import asyncio

import pytest

from api.harness import scope
from api.harness.contracts import RunConfig, RunState, Subtopic
from api.harness.relevance import LLMDecider, adjudication_view, batch_view
from api.harness.workflow import Harness, entry_fields
from api.memory import canonical
from api.storage import Storage
from tests.fakes import FakeLibrary

TAIL = "We measure needle-in-haystack retrieval accuracy beyond two million context tokens"
ABSTRACT = "We introduce an efficient neural memory architecture. " * 35 + TAIL + "."
ENTRY = (
    "# Memory architecture\n\n- year: 2024\n\n## Abstract\n\n"
    + ABSTRACT
    + "\n\n## Card\n\nGENERATED_CARD_MUST_NOT_BE_SCREENED\n"
)


class Library(FakeLibrary):
    async def call(self, tool, arguments):
        self.calls.append((tool, arguments))
        if tool == "read_paper":
            return ENTRY
        if tool in {"search_papers", "grep_papers"}:
            return [{"arxiv_id": "p1", "title": "Memory architecture", "snippet": ABSTRACT[:800]}]
        raise AssertionError(tool)


class EvidenceModel:
    name, provider = "tail-evidence", "fake"

    async def parse(self, instructions, prompt, schema):
        assert TAIL in prompt
        assert "GENERATED_CARD_MUST_NOT_BE_SCREENED" not in prompt
        return schema.model_validate(
            {
                "papers": [
                    {
                        "paper_id": "p1",
                        "probabilities": {"s1": 0.95},
                        "reason": "Context-length retrieval evaluation",
                        "evidence": {"s1": TAIL},
                        "scope": {
                            "status": "pass",
                            "reason": "Retrieval evaluation",
                            "aspect": "Retrieval accuracy across context lengths",
                            "evidence": TAIL,
                        },
                    }
                ]
            }
        )


@pytest.mark.parametrize("mode", ["off", "improved"])
@pytest.mark.parametrize("query", ["context retrieval", "grep: needle"])
def test_complete_abstract_reaches_screen_and_exact_quote_validation(mode, query):
    library, model = Library(), EvidenceModel()
    topic = Subtopic(id="s1", name="Retrieval evaluation")
    state = RunState(
        run_id="tail-" + mode,
        memory_policy=mode,
        research_policy="scope-v1",
        config=RunConfig(question="Which benchmarks measure retrieval accuracy as context grows?"),
        subtopics=[topic],
    )
    harness = Harness(state, library, model, LLMDecider(model), Storage())

    async def work():
        papers = await harness.search(topic, query)
        assert len(papers) == 1
        paper = papers[0]
        assert ABSTRACT in paper.snippet
        assert TAIL in batch_view(state.config.question, [topic], papers)
        assert TAIL in adjudication_view(state.config.question, [(topic, paper)])
        await scope.screen(harness, [(paper, [topic])])
        assert state.decisions[canonical(["s1", "p1"])]["include"]
        # Reading the same source for carding must use the already checkpointed entry.
        await harness.tool("read_paper", arxiv_id="p1")
        assert sum(tool == "read_paper" for tool, _ in library.calls) == 1

    asyncio.run(work())


def test_entry_fields_preserves_tail_and_excludes_derived_sections():
    fields = entry_fields(ENTRY)
    assert fields["snippet"] == "Memory architecture\n\n" + ABSTRACT
    assert "GENERATED_CARD" not in fields["snippet"]
