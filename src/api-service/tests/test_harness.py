import asyncio

import pytest

from api.harness import context, planner, synthesizer
from api.harness.carder import library_card
from api.harness.contracts import Card, RunConfig, RunState, Subtopic
from api.harness.llm import ProviderError
from api.harness.loop import Harness
from api.harness.relevance import LLMDecider, OfflineDecider
from api.storage import Storage
from tests.fakes import FakeLibrary, FakeLLM, entry


def run(config=None, llm=None, decider=None, library=None):
    state = RunState(
        run_id="t", config=config or RunConfig(question="How is long-context retrieval evaluated?")
    )
    library = library or FakeLibrary()
    harness = Harness(state, library, llm, decider or OfflineDecider())
    return asyncio.run(harness.run()), library


def test_offline_run_completes_with_a_verified_report():
    state, library = run()
    assert state.status == "done", state.error
    accepted = {c.arxiv_id for c in state.cards}
    assert "2401.00001" in accepted
    assert "2401.00004" not in accepted  # similarity 0.12 is rejected
    assert state.report.written_by == "offline"
    cited = {i for s in state.report.sections for i in s.citations}
    assert cited <= accepted
    assert all(c.card_source == "library:heuristic" for c in state.cards)
    assert all(c.source_kind == "derived_summary" for c in state.cards)
    assert ("read_paper", {"arxiv_id": "2401.00001"}) in library.calls
    assert state.budget.tool_calls == len(library.calls)
    assert [e.kind for e in state.events][0] == "plan"
    assert state.events[-1].kind == "done"


def test_global_paper_inventory_is_unique():
    state, _ = run()
    assert len(state.seen) == len(set(state.seen))


def test_year_limit_reaches_the_library():
    state, library = run(
        config=RunConfig(question="How is long-context retrieval evaluated?", year_max=2023)
    )
    searches = [a for tool, a in library.calls if tool == "search_papers"]
    assert all(a["year_max"] == 2023 for a in searches)
    assert all((c.year or 0) <= 2023 for c in state.cards)


def test_retrieval_mode_reaches_the_library():
    _, library = run()
    assert {a["mode"] for tool, a in library.calls if tool == "search_papers"} == {"hybrid"}
    config = RunConfig(question="How is long-context retrieval evaluated?", retrieval="semantic")
    _, library = run(config=config)
    assert {a["mode"] for tool, a in library.calls if tool == "search_papers"} == {"semantic"}


def test_graph_provenance_survives_review_cards_and_persistence(tmp_path):
    class GraphLibrary(FakeLibrary):
        async def call(self, tool, arguments):
            result = await super().call(tool, arguments)
            if tool == "library_stats":
                result.update(graph_available=True, graph_version="graph-test")
            if tool == "search_papers":
                for hit in result:
                    hit.update(
                        signals=["semantic", "keyword", "concept", "graph"],
                        concepts=["long context"],
                        related_to=["2401.00002"],
                    )
            return result

    config = RunConfig(question="How is long-context retrieval evaluated?", retrieval="graph")
    state, library = run(config=config, library=GraphLibrary())
    assert state.status == "done", state.error
    assert {a["mode"] for name, a in library.calls if name == "search_papers"} == {"graph"}
    assert state.cards and all(c.matched_concepts == ["long context"] for c in state.cards)
    assert all("graph" in c.retrieval_signals for c in state.cards)
    store = Storage(f"sqlite:///{tmp_path / 'review.sqlite'}")
    store.create(state)
    restored = Storage(f"sqlite:///{tmp_path / 'review.sqlite'}").get(state.run_id)
    assert restored.cards == state.cards
    assert RunConfig(question=config.question, retrieval="vector").retrieval == "semantic"


def test_graph_metadata_does_not_invalidate_old_hybrid_checkpoints():
    class GraphStats(FakeLibrary):
        graph_version = "graph-a"

        async def call(self, tool, arguments):
            result = await super().call(tool, arguments)
            if tool == "library_stats":
                result.update(
                    graph_version=self.graph_version,
                    graph_available=True,
                    concepts=10,
                    graph_links=4,
                    communities=2,
                )
            return result

    source_versions = []
    for mode in ["hybrid", "graph"]:
        library = GraphStats()
        state = RunState(run_id=mode, config=RunConfig(question="Long context?", retrieval=mode))
        harness = Harness(state, library, None, OfflineDecider())
        asyncio.run(harness.prepare_memory())
        source_versions.append(state.source_version)
        library.graph_version = "graph-b"
        if mode == "graph":
            with pytest.raises(ProviderError, match="snapshot|version|changed"):
                asyncio.run(harness.prepare_memory())
        else:
            asyncio.run(harness.prepare_memory())
    assert source_versions[0] == source_versions[1]


def test_model_run_uses_the_model_and_drops_invented_citations():
    llm = FakeLLM()
    state, _ = run(llm=llm, decider=LLMDecider(llm))
    assert state.status == "done", state.error
    schemas = [name for name, _ in llm.prompts]
    assert schemas[0] == "PlanDraft"
    assert "ReplanDraft" in schemas
    assert "9999.99999" in state.report.removed_citations
    assert all("9999.99999" not in s.text for s in state.report.sections)
    assert state.report.written_by == "model"
    assert state.budget.llm_calls >= len(llm.prompts)


def test_cards_come_from_the_model_when_the_library_has_none():
    llm = FakeLLM()
    state, _ = run(llm=llm, decider=LLMDecider(llm), library=FakeLibrary(cards=False))
    assert {c.card_source for c in state.cards} == {"model"}
    assert state.cards[0].contribution == "model card"


def test_a_spent_budget_leaves_a_partial_run_that_resumes_with_more_calls():
    llm, db = FakeLLM(), Storage()
    config = RunConfig(question="How is long-context retrieval evaluated?", max_llm_calls=5)
    state = RunState(run_id="budget", coverage_version=2, config=config)
    asyncio.run(Harness(state, FakeLibrary(), llm, LLMDecider(llm), db).run())
    assert state.status == "partial" and state.phase != "done"  # not done: resumable
    assert state.report.partial and "resume with a larger budget" in state.error
    assert state.budget.llm_calls <= 5 and state.active_step is None
    assert any(e.kind == "stop" and "budget" in e.message for e in state.events)
    state.config.max_llm_calls = 40  # what RunStore.resume does with a larger budget
    asyncio.run(Harness(state, FakeLibrary(), llm, LLMDecider(llm), db).run())
    assert state.status == "done" and state.phase == "done"
    assert state.report.written_by == "model" and not state.report.partial


def test_resume_only_grows_a_budget(tmp_path):
    from api.runs import RunStore

    store = RunStore(f"sqlite:///{tmp_path / 'runs.sqlite'}")
    partial = RunState(
        run_id="p",
        status="partial",
        config=RunConfig(question="How is long-context retrieval evaluated?", max_llm_calls=80),
        providers={"llm": "offline", "relevance": "offline"},
    )
    store.storage.create(partial)
    with pytest.raises(ValueError, match="only increase max_llm_calls"):
        store.resume("p", FakeLibrary, None, OfflineDecider(), max_llm_calls=40)
    with pytest.raises(ValueError, match="only increase max_api_attempts"):
        store.resume("p", FakeLibrary, None, OfflineDecider(), max_api_attempts=2000)


def test_failures_are_reported_in_the_run():
    class Broken(FakeLibrary):
        async def call(self, tool, arguments):
            raise RuntimeError("library down")

    state, _ = run(library=Broken())
    assert state.status == "failed"
    assert "RuntimeError" in state.error
    assert "library down" not in state.error  # third-party messages may contain secrets


def test_offline_plan_splits_clauses():
    subtopics = planner.offline_plan(
        "How do retrieval benchmarks, position bias and KV cache compression interact?"
    )
    assert subtopics[0].name == "Overview"
    assert len(subtopics) == 4
    assert planner.keywords("How is the model evaluated?") == "model evaluated"


def test_planner_view_never_contains_paper_text():
    state, _ = run()
    view = context.planner_view(state)
    assert "Coverage table" in view
    assert "A benchmark for long contexts" not in view


def test_library_card_parsing():
    assert library_card(entry("2401.00001"))["contribution"] == "A library card contribution."
    assert library_card(entry("2401.00001", with_card=False)) is None


def test_verify_removes_unknown_ids():
    text, kept, removed = synthesizer.verify(
        "A [2401.00001] B [1234.56789] C [2401.00001]", {"2401.00001"}
    )
    assert kept == ["2401.00001"]
    assert removed == ["1234.56789"]
    assert "1234.56789" not in text


def test_replan_marks_done_subtopics_sparse():
    state = RunState(
        run_id="t", config=RunConfig(question="How is long-context retrieval evaluated?")
    )
    state.subtopics = [Subtopic(id="s1", name="a"), Subtopic(id="s2", name="b", queries=["x"])]

    async def ask(instructions, prompt, schema):
        return await FakeLLM().parse(instructions, prompt, schema)

    assert asyncio.run(planner.replan(state, ask)) is True
    assert state.subtopics[1].sparse
    assert state.subtopics[0].queries == ["kv cache"]


def test_synthesizer_view_lists_only_cards():
    card = Card(
        arxiv_id="1",
        title="T",
        subtopic_id="s1",
        relevance=0.9,
        decided_by="x",
        found_by="q",
        contribution="c",
        method="m",
        key_result="r",
        limitation="l",
        card_source="model",
    )
    view = context.synthesizer_view("Q", Subtopic(id="s1", name="S"), [card])
    assert "[1] T (n.d.)" in view


def test_searching_stops_in_time_for_a_written_report():
    state = RunState(
        run_id="reserve",
        coverage_version=2,
        config=RunConfig(
            question="How is long-context retrieval evaluated?", max_rounds=3, max_llm_calls=5
        ),
    )
    llm = FakeLLM(section_text="Benchmarks exist [2401.00001].")
    asyncio.run(Harness(state, FakeLibrary(), llm, LLMDecider(llm), Storage()).run())
    assert state.status == "done", state.error
    assert state.report.written_by == "model" and not state.report.partial
    assert any(e.kind == "stop" and "reserved for the report" in e.message for e in state.events)
    assert state.budget.llm_calls <= 5
