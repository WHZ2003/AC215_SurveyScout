"""Topic membership is independent of retrieval order and unique-card storage."""

import asyncio
import json

from api.harness.context import ContextBuilder
from api.harness.contracts import RunConfig, RunState
from api.harness.planner import PlanDraft, SubtopicDraft
from api.harness.relevance import (
    BatchScreen,
    LLMDecider,
    PaperScreen,
    RelevanceJudgement,
    TopicJudgement,
    TopicJudgements,
)
from api.harness.synthesizer import SectionDraft
from api.harness.workflow import Harness
from api.memory import Memory, canonical, digest
from api.storage import Storage
from tests.fakes import FakeLibrary, FakeLLM, listed_papers, listed_topics, quote


def fits(topic, paper_id):
    """The ground truth of these tests: one paper fits both topics, one only Benchmarks."""
    return paper_id == "2401.00002" or (topic == "Benchmarks" and paper_id == "2401.00001")


class TopicModel(FakeLLM):
    def __init__(self, reverse=False):
        super().__init__()
        self.reverse = reverse
        self.screens = []  # every (topic, paper) pair judged
        self.screen_calls = 0  # model calls spent on judging

    async def parse(self, instructions, prompt, schema):
        material = json.loads(prompt)
        if schema is PlanDraft:
            topics = ["Architectures", "Benchmarks"]
            if self.reverse:
                topics.reverse()
            return PlanDraft(
                subtopics=[
                    SubtopicDraft(name=name, description=name, queries=[name, name + " evaluation"])
                    for name in topics
                ]
            )
        if schema is RelevanceJudgement:
            topic = (
                "Benchmarks"
                if "Subtopic: Benchmarks" in material["task_material"]
                else "Architectures"
            )
            paper_id = material["evidence"][0]["ref"]["paper_id"]
            self.screens.append((topic, paper_id))
            self.screen_calls += 1
            return RelevanceJudgement(
                probability=0.95 if fits(topic, paper_id) else 0.05,
                reason=f"fit for {topic}",
                evidence=quote(paper_id),
            )
        if schema is TopicJudgements:
            paper_id = material["evidence"][0]["ref"]["paper_id"]
            self.screen_calls += 1
            judgements = []
            for topic_id, topic in listed_topics(prompt):
                self.screens.append((topic, paper_id))
                judgements.append(
                    TopicJudgement(
                        subtopic_id=topic_id,
                        probability=0.95 if fits(topic, paper_id) else 0.05,
                        reason=f"fit for {topic}",
                        evidence=quote(paper_id),
                    )
                )
            return TopicJudgements(judgements=judgements)
        if schema is BatchScreen:
            self.screen_calls += 1
            topics = listed_topics(prompt)
            papers = []
            for paper_id in listed_papers(prompt):
                self.screens.extend((name, paper_id) for _, name in topics)
                papers.append(
                    PaperScreen(
                        paper_id=paper_id,
                        probabilities={
                            topic_id: 0.95 if fits(name, paper_id) else 0.05
                            for topic_id, name in topics
                        },
                        reason="fit by topic",
                        evidence={topic_id: quote(paper_id) for topic_id, _ in topics},
                    )
                )
            return BatchScreen(papers=papers)
        if schema is SectionDraft:
            ids = dict.fromkeys(e["ref"]["paper_id"] for e in material["evidence"])
            return SectionDraft(text=" ".join(f"Evidence [{pid}]." for pid in ids))
        return await super().parse(instructions, prompt, schema)


def topic_run(reverse=False, max_cards=60, multi_topic=True, screen_batch=6):
    state = RunState(
        run_id="topic-test",
        coverage_version=2,
        config=RunConfig(
            question="How is long-context retrieval evaluated?",
            max_rounds=1,
            max_cards=max_cards,
            screen_batch=screen_batch,
        ),
    )
    library, model, db = FakeLibrary(), TopicModel(reverse), Storage()
    decider = LLMDecider(model)
    decider.multi_topic = multi_topic  # False: one judgement per (topic, paper) pair, as found
    asyncio.run(Harness(state, library, model, decider, db).run())
    assert state.status == "done", state.error
    return state, library, model, db


def test_retrieval_order_does_not_assign_exclusive_topic_ownership():
    first, library, model, _ = topic_run()
    second, _, _, _ = topic_run(reverse=True)
    assert {s.name: s.accepted for s in first.subtopics} == {"Architectures": 1, "Benchmarks": 2}
    assert {s.name: s.accepted for s in second.subtopics} == {"Architectures": 1, "Benchmarks": 2}
    assert len(first.cards) == 2 and len({c.arxiv_id for c in first.cards}) == 2
    assert len(model.screens) == len(set(model.screens)) == 8  # every pair judged once
    assert model.screen_calls == 1  # one batch call judges four papers for both topics
    assert all(s.retrieved == 4 for s in first.subtopics)
    assert len(first.seen) == 4
    # Every candidate is screened from its original abstract; accepted cards reuse the read.
    assert len([tool for tool, _ in library.calls if tool == "read_paper"]) == 4
    assert first.report.coverage == {s.id: s.accepted for s in first.subtopics}
    shared = next(c for c in first.cards if c.arxiv_id == "2401.00002")
    assert len(shared.subtopic_ids) == 2
    assert all("2401.00002" in section.citations for section in first.sections)
    rejected_in_a = first.decisions[canonical(["s1", "2401.00001"])]
    accepted_in_b = first.decisions[canonical(["s2", "2401.00001"])]
    assert not rejected_in_a["include"] and accepted_in_b["include"]
    assert "2401.00001" not in first.rejected


def test_unique_card_cap_does_not_block_another_topic_matching_existing_card():
    state, _, _, _ = topic_run(max_cards=1, multi_topic=False)
    assert len(state.cards) == 1
    assert len(state.cards[0].subtopic_ids) == 2
    assert all(s.accepted == 1 for s in state.subtopics)


def test_pair_paper_and_batch_screening_reach_the_same_coverage():
    runs = [
        topic_run(multi_topic=False),  # one call per (topic, paper) pair
        topic_run(screen_batch=1),  # one call per paper, every topic
        topic_run(),  # one call per batch of papers, every topic
    ]
    coverage = [{s.name: s.accepted for s in state.subtopics} for state, _, _, _ in runs]
    memberships = [{c.arxiv_id: len(c.subtopic_ids) for c in state.cards} for state, *_ in runs]
    assert coverage[0] == coverage[1] == coverage[2]
    assert memberships[0] == memberships[1] == memberships[2]
    assert [model.screen_calls for _, _, model, _ in runs] == [8, 4, 1]


class TopicJev:
    """A stand-in for Jev: one call per paper answers every subtopic's question."""

    name = "jev:fake"
    multi_topic = True

    def __init__(self):
        self.calls = []

    async def probabilities(self, question, papers):
        topic = "Benchmarks" if "Target subtopic: Benchmarks" in question else "Architectures"
        self.calls.append(("one", papers[0].arxiv_id))
        return [0.95 if fits(topic, p.arxiv_id) else 0.05 for p in papers]

    async def topic_probabilities(self, question, subtopics, paper):
        self.calls.append(("all", paper.arxiv_id))
        return [0.95 if fits(s.name, paper.arxiv_id) else 0.05 for s in subtopics]


def test_jev_screens_each_paper_once_for_every_topic():
    state = RunState(
        run_id="jev-topics",
        coverage_version=2,
        config=RunConfig(question="How is long-context retrieval evaluated?", max_rounds=1),
    )
    jev = TopicJev()
    asyncio.run(Harness(state, FakeLibrary(), TopicModel(), jev, Storage()).run())
    assert state.status == "done", state.error
    assert {s.name: s.accepted for s in state.subtopics} == {"Architectures": 1, "Benchmarks": 2}
    assert sorted(jev.calls) == [("all", f"2401.0000{i}") for i in (1, 2, 3, 4)]
    assert all(d["verdict"]["decided_by"] == "jev:fake" for d in state.decisions.values())


def test_a_topic_the_model_forgets_counts_as_not_supported():
    class Forgetful(TopicModel):
        async def parse(self, instructions, prompt, schema):
            result = await super().parse(instructions, prompt, schema)
            if schema is TopicJudgements:
                result.judgements = result.judgements[:1]  # drops the second topic
            if schema is BatchScreen:
                for paper in result.papers:  # drops each paper's second topic
                    paper.probabilities = dict(list(paper.probabilities.items())[:1])
            return result

    state = RunState(
        run_id="forgetful",
        coverage_version=2,
        config=RunConfig(question="How is long-context retrieval evaluated?", max_rounds=1),
    )
    model = Forgetful()
    asyncio.run(Harness(state, FakeLibrary(), model, LLMDecider(model), Storage()).run())
    assert state.status == "done", state.error
    gaps = [e for e in state.events if e.kind == "screen_gap"]
    assert gaps and all(len(e.data["subtopics"]) == 1 for e in gaps)
    forgotten = [d for d in state.decisions.values() if d["reason"].startswith("No judgement")]
    assert forgotten and not any(d["include"] for d in forgotten)


def test_an_uncertain_pair_goes_to_the_adjudicator_alone():
    class Unsure(TopicModel):
        async def parse(self, instructions, prompt, schema):
            result = await super().parse(instructions, prompt, schema)
            if schema is TopicJudgements:
                for judgement in result.judgements:
                    if judgement.probability < 0.5:
                        judgement.probability = 0.5  # every misfit becomes uncertain
            if schema is BatchScreen:
                for paper in result.papers:
                    paper.probabilities = {k: max(v, 0.5) for k, v in paper.probabilities.items()}
            return result

    for batch, call in [(1, "Adjudication"), (6, "BatchAdjudication")]:
        state = RunState(
            run_id=f"unsure-{batch}",
            coverage_version=2,
            config=RunConfig(
                question="How is long-context retrieval evaluated?",
                max_rounds=1,
                screen_batch=batch,
            ),
        )
        model = Unsure()
        asyncio.run(Harness(state, FakeLibrary(), model, LLMDecider(model), Storage()).run())
        assert state.status == "done", state.error
        decisions = state.decisions.values()
        adjudicated = [d for d in decisions if d["verdict"]["route"] == "adjudicate"]
        sure = [d for d in decisions if d["verdict"]["route"] == "accept"]
        assert adjudicated and sure  # only the uncertain pairs were adjudicated
        assert all(d["reason"] == "close enough" and d["include"] for d in adjudicated)
        calls = [name for name, _ in model.prompts]
        expected = len(adjudicated) if batch == 1 else 1  # one call per pair, or per batch
        assert calls.count(call) == expected


def test_a_carded_paper_joins_every_topic_it_fits_at_once():
    state, _, _, _ = topic_run(max_cards=1)
    (card,) = state.cards
    names = {s.id: s.name for s in state.subtopics}
    assert {names[i] for i in card.subtopic_ids} == {
        name for name in names.values() if fits(name, card.arxiv_id)
    }
    assert {s.id: s.accepted for s in state.subtopics} == {
        i: int(i in card.subtopic_ids) for i in names
    }


def test_pair_decision_and_membership_are_idempotent_after_store_restart(tmp_path):
    state, _, _, _ = topic_run()
    db = Storage(f"sqlite:///{tmp_path / 'topics.sqlite'}")
    db.create(state)
    restored = Storage(f"sqlite:///{tmp_path / 'topics.sqlite'}").get(state.run_id)
    assert restored.decisions == state.decisions
    assert restored.seen_by_subtopic == state.seen_by_subtopic
    assert restored.cards == state.cards
    harness = Harness(restored, FakeLibrary(), None, LLMDecider(TopicModel()), db)
    harness.refresh_coverage()
    harness.refresh_coverage()
    assert [s.accepted for s in restored.subtopics] == [1, 2]


def test_other_topic_or_run_decisions_do_not_enter_relevance_context():
    state = RunState(
        run_id="current", project_id="p", config=RunConfig(question="How is retrieval evaluated?")
    )
    memories = [
        Memory(
            memory_id=f"{run}-{topic}",
            origin_run_id=run,
            project_id="p",
            memory_type="decision",
            content="reject",
            source_kind="event",
            source_version=state.source_version,
            scope={
                "question_hash": digest(state.config.question),
                "paper_id": "paper",
                "subtopic": topic,
            },
        )
        for run, topic in [("current", "s1"), ("current", "s2"), ("past", "s1")]
    ]
    bundle = ContextBuilder(memories).build_context(
        "relevance",
        state,
        {
            "goal": "screen",
            "instructions": "Screen",
            "prompt": "paper",
            "paper_id": "paper",
            "subtopic_id": "s1",
        },
        8000,
    )
    assert bundle.memory_ids == ["current-s1"]
    assert {m["reason"] for m in bundle.omitted} == {"different_subtopic_or_run"}


def test_contexts_do_not_repeat_what_the_task_material_already_shows():
    state, _, _, db = topic_run()
    bundles = [db.artifact(key) for key in state.context_ids]
    screens = [b for b in bundles if b["role"] == "relevance"]
    for bundle in screens:
        material = json.loads(bundle["messages"][1]["content"])
        snippet = material["evidence"][0]
        assert snippet["ref"]["source_type"] == "snippet"
        assert snippet["text"] == "(quoted in task_material)"  # the prompt shows the snippet
    synthesis = [b for b in bundles if b["role"] == "synthesizer"]
    assert synthesis
    for bundle in synthesis:
        material = json.loads(bundle["messages"][1]["content"])
        assert {e["ref"]["source_type"] for e in material["evidence"]} == {"abstract"}
