"""Oversized synthesis keeps complete evidence and resumes already completed batches."""

import asyncio
import json

import pytest

from api.harness.context import estimate_tokens
from api.harness.contracts import Card, RunConfig, RunState, Subtopic
from api.harness.relevance import OfflineDecider
from api.harness.workflow import Harness, NeedsSplitError
from api.memory import evidence
from api.storage import Storage
from tests.fakes import FakeLibrary


class RecordingModel:
    name = "recording-model"

    def __init__(self, fail_on=None):
        self.prompts = []
        self.fail_on = fail_on

    async def parse(self, instructions, prompt, schema):
        self.prompts.append((instructions, prompt))
        if len(self.prompts) == self.fail_on:
            raise RuntimeError("Simulated interruption between batches")
        material = json.loads(prompt)
        ids = [item["ref"]["paper_id"] for item in material["evidence"]]
        return schema(text=" ".join(f"Abstract evidence [{paper_id}]." for paper_id in ids))


def make_synthesis(tmp_path, count=2, size=2500):
    db = Storage(f"sqlite:///{tmp_path / 'split.sqlite'}")
    state = RunState(
        run_id="split-test",
        project_id="project",
        phase="synthesis",
        config=RunConfig(
            question="How is long-context retrieval evaluated?",
            constraints={"evidence": "Keep abstract-level limitations explicit."},
            input_token_budget=6000,
        ),
        subtopics=[Subtopic(id="s1", name="Benchmarks")],
    )
    for index in range(count):
        paper_id = f"2401.{index + 1:05d}"
        ref, text = evidence(paper_id, "## Abstract\n\n" + str(index) * size + "\n\n## Card\n")
        db.put_source(ref, text)
        state.cards.append(
            Card(
                arxiv_id=paper_id,
                title=f"Paper {index}",
                subtopic_id="s1",
                relevance=0.9,
                decided_by="test",
                found_by="query",
                contribution="c",
                method="m",
                key_result="r",
                limitation="l",
                card_source="test",
                evidence_refs=[ref],
            )
        )
    return db, state


def test_large_section_splits_without_truncating_or_raising_budget(tmp_path):
    db, state = make_synthesis(tmp_path)
    model = RecordingModel()
    harness = Harness(state, FakeLibrary(), model, OfflineDecider(), db)
    asyncio.run(harness.write_sections())
    assert len(model.prompts) == 2
    assert state.config.input_token_budget == 6000
    assert state.sections[0].citations == [c.arxiv_id for c in state.cards]
    sources = []
    for instructions, prompt in model.prompts:
        assert estimate_tokens(instructions) + estimate_tokens(prompt) <= 6000
        material = json.loads(prompt)
        assert material["constraints"]["evidence"] == state.config.constraints["evidence"]
        sources.extend(material["evidence"])
    assert sources == [db.source(c.evidence_refs[0].evidence_id) for c in state.cards]
    contexts = [db.artifact(key) for key in state.context_ids]
    assert any(b["status"] == "needs_split" for b in contexts)
    assert sum(b["status"] == "ready" for b in contexts) == 2
    assert not any(e.kind == "uncertain_request" for e in state.events)


def test_saved_partition_and_completed_batch_survive_restart_and_larger_budget(
    tmp_path,
):
    db, state = make_synthesis(tmp_path)
    first = RecordingModel(fail_on=2)
    with pytest.raises(RuntimeError, match="Simulated interruption"):
        asyncio.run(Harness(state, FakeLibrary(), first, OfflineDecider(), db).write_sections())
    reopened = Storage(f"sqlite:///{tmp_path / 'split.sqlite'}")
    recovered = reopened.get(state.run_id)
    assert not recovered.sections
    recovered.config.input_token_budget = 20000
    second = RecordingModel()
    asyncio.run(
        Harness(recovered, FakeLibrary(), second, OfflineDecider(), reopened).write_sections()
    )
    assert len(second.prompts) == 1  # Previously successful first batch is not charged again.
    material = json.loads(second.prompts[0][1])
    assert [e["ref"]["paper_id"] for e in material["evidence"]] == ["2401.00002"]
    assert recovered.sections[0].citations == [c.arxiv_id for c in recovered.cards]


def test_single_oversized_paper_stops_before_any_model_call(tmp_path):
    db, state = make_synthesis(tmp_path, count=1, size=8000)
    model = RecordingModel()
    with pytest.raises(NeedsSplitError):
        asyncio.run(Harness(state, FakeLibrary(), model, OfflineDecider(), db).write_sections())
    assert not model.prompts and state.budget.llm_calls == 0
    assert not state.sections and state.active_step is None
    assert db.artifact(state.context_ids[-1])["status"] == "needs_split"
