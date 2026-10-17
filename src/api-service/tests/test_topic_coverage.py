"""Topic membership is independent of retrieval order and unique-card storage."""

import asyncio
import json

from api.harness.context import ContextBuilder
from api.harness.contracts import RunConfig, RunState
from api.harness.planner import PlanDraft, SubtopicDraft
from api.harness.relevance import LLMDecider, RelevanceJudgement
from api.harness.synthesizer import SectionDraft
from api.harness.workflow import Harness
from api.memory import Memory, canonical, digest
from api.storage import Storage
from tests.fakes import FakeLibrary, FakeLLM


class TopicModel(FakeLLM):
    def __init__(self, reverse=False):
        super().__init__()
        self.reverse = reverse
        self.screens = []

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
            include = paper_id == "2401.00002" or (
                topic == "Benchmarks" and paper_id == "2401.00001"
            )
            return RelevanceJudgement(
                probability=0.95 if include else 0.05, reason=f"fit for {topic}"
            )
        if schema is SectionDraft:
            ids = dict.fromkeys(e["ref"]["paper_id"] for e in material["evidence"])
            return SectionDraft(text=" ".join(f"Evidence [{pid}]." for pid in ids))
        return await super().parse(instructions, prompt, schema)


def topic_run(reverse=False, max_cards=60):
    state = RunState(
        run_id="topic-test",
        coverage_version=2,
        config=RunConfig(
            question="How is long-context retrieval evaluated?", max_rounds=1, max_cards=max_cards
        ),
    )
    library, model, db = FakeLibrary(), TopicModel(reverse), Storage()
    asyncio.run(Harness(state, library, model, LLMDecider(model), db).run())
    assert state.status == "done", state.error
    return state, library, model, db


def test_retrieval_order_does_not_assign_exclusive_topic_ownership():
    first, library, model, _ = topic_run()
    second, _, _, _ = topic_run(reverse=True)
    assert {s.name: s.accepted for s in first.subtopics} == {"Architectures": 1, "Benchmarks": 2}
    assert {s.name: s.accepted for s in second.subtopics} == {"Architectures": 1, "Benchmarks": 2}
    assert len(first.cards) == 2 and len({c.arxiv_id for c in first.cards}) == 2
    assert len(model.screens) == len(set(model.screens)) == 8
    assert all(s.retrieved == 4 for s in first.subtopics)
    assert len(first.seen) == 4
    assert len([tool for tool, _ in library.calls if tool == "read_paper"]) == 2
    assert first.report.coverage == {s.id: s.accepted for s in first.subtopics}
    shared = next(c for c in first.cards if c.arxiv_id == "2401.00002")
    assert len(shared.subtopic_ids) == 2
    assert all("2401.00002" in section.citations for section in first.sections)
    rejected_in_a = first.decisions[canonical(["s1", "2401.00001"])]
    accepted_in_b = first.decisions[canonical(["s2", "2401.00001"])]
    assert not rejected_in_a["include"] and accepted_in_b["include"]
    assert "2401.00001" not in first.rejected


def test_unique_card_cap_does_not_block_another_topic_matching_existing_card():
    state, _, _, _ = topic_run(max_cards=1)
    assert len(state.cards) == 1
    assert len(state.cards[0].subtopic_ids) == 2
    assert all(s.accepted == 1 for s in state.subtopics)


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
