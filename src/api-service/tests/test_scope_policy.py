"""Original question admission never follows generated topic acceptance alone."""

import asyncio

import pytest

from api.harness.contracts import Paper, RunConfig, RunState, Subtopic, Verdict
from api.harness.relevance import LLMDecider, OfflineDecider
from api.harness.scope import (
    ScopedBatchAdjudication,
    ScopedBatchScreen,
    ScopedPaperAdjudication,
    ScopedPaperScreen,
    ScopeJudgement,
)
from api.harness.workflow import BudgetExceededError, Harness, NeedsSplitError
from api.memory import canonical
from api.storage import Storage
from tests.fakes import FakeLibrary

QUOTE = "We measure retrieval accuracy across context lengths"


class Model:
    name, provider = "scope-test", "fake"

    def __init__(self, statuses=("pass",), missing=False, duplicate=False, topic=True):
        self.statuses, self.missing, self.duplicate, self.topic = (
            statuses,
            missing,
            duplicate,
            topic,
        )
        self.calls = 0

    async def parse(self, instructions, prompt, schema):
        status = self.statuses[min(self.calls, len(self.statuses) - 1)]
        self.calls += 1
        papers = [
            ScopedPaperScreen(
                paper_id=i,
                probabilities={"s1": 0.9, "s2": 0.9},
                reason="topic match",
                evidence={"s1": QUOTE, "s2": QUOTE} if self.topic else {},
                scope=None
                if self.missing
                else ScopeJudgement(
                    status=status,
                    reason="scope evidence",
                    aspect="retrieval accuracy",
                    evidence=QUOTE,
                ),
            )
            for i in ["p1", "p2"]
        ]
        papers = papers * (2 if self.duplicate else 1)
        if schema is ScopedBatchAdjudication:
            return ScopedBatchAdjudication(
                papers=[
                    ScopedPaperAdjudication(
                        paper_id=p.paper_id,
                        scope=p.scope,
                        include={k: True for k in p.probabilities},
                        reason=p.reason,
                        evidence=p.evidence,
                    )
                    for p in papers
                ]
            )
        return ScopedBatchScreen(papers=papers)


def setup(model, **config):
    state = RunState(
        run_id="scope",
        research_policy="scope-v1",
        coverage_version=2,
        config=RunConfig(
            question="Which benchmarks measure retrieval accuracy as context grows?", **config
        ),
        subtopics=[
            Subtopic(id="s1", name="Benchmarks"),
            Subtopic(id="s2", name="Domain evaluation"),
        ],
    )
    h = Harness(
        state, FakeLibrary(), model, LLMDecider(model) if model else OfflineDecider(), Storage()
    )
    papers = [
        Paper(
            arxiv_id=i,
            title="Retrieval benchmark",
            snippet=QUOTE,
            found_by="test",
            subtopic_id="s1",
        )
        for i in ["p1", "p2"]
    ]
    return h, papers


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize(
    "statuses,expected,calls",
    [
        (("pass",), True, 1),
        (("fail",), False, 1),
        (("uncertain", "pass"), True, 2),
        (("uncertain", "fail"), False, 2),
        (("uncertain",), False, 2),
    ],
)
def test_all_routes(batch, statuses, expected, calls):
    model = Model(statuses)
    h, papers = setup(model)

    # Exercise screen_one without requiring a library entry when admitted.
    async def work():
        if batch:
            await h.screen_batch(h.state.subtopics[0], papers)
        else:
            from api.harness.scope import screen

            await screen(h, [(papers[0], h.state.subtopics)])

    asyncio.run(work())
    assert all(d["include"] == expected for d in h.state.decisions.values())
    assert model.calls == calls
    before = model.calls
    asyncio.run(work())
    assert model.calls == before  # completed operations reused, including adjudication


@pytest.mark.parametrize("kwargs", [{"missing": True}, {"duplicate": True}, {"topic": False}])
def test_missing_duplicate_and_ungrounded_fail_closed(kwargs):
    h, papers = setup(Model(**kwargs))
    asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    assert not any(d["include"] for d in h.state.decisions.values())


def test_no_adjudication_budget_and_offline():
    for model in [None, Model(("uncertain",))]:
        h, papers = setup(model, max_scope_adjudications=0)
        asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
        assert not any(d["include"] for d in h.state.decisions.values())
        assert h.state.scope_adjudications == 0


def test_record_and_card_gate_do_not_trust_legacy_acceptance():
    h, papers = setup(Model())
    p = papers[0]
    verdict = Verdict(arxiv_id=p.arxiv_id, probability=0.99, route="accept", decided_by="test")
    for t in h.state.subtopics:
        h.record(t, p, verdict, True, "topic only", QUOTE)
        assert not h.state.decisions[canonical([t.id, p.arxiv_id])]["include"]
        h.state.decisions[canonical([t.id, p.arxiv_id])]["include"] = True
    asyncio.run(h.screen_one(h.state.subtopics[0], p))
    assert not h.state.cards


def test_call_budget_blocks_adjudication_and_resume_reuses_screen():
    model = Model(("uncertain", "pass"))
    h, papers = setup(model, max_llm_calls=5, max_scope_adjudications=1)
    h.state.budget.llm_calls = 4
    with pytest.raises(BudgetExceededError):
        asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    assert model.calls == 1
    state = h.storage.get(h.state.run_id)
    state.config.max_llm_calls = 6
    resumed = Harness(state, FakeLibrary(), model, LLMDecider(model), h.storage)
    asyncio.run(resumed.screen_batch(state.subtopics[0], papers))
    assert model.calls == 2
    assert all(d["include"] for d in state.decisions.values())
    assert state.scope_adjudications == 1


def test_old_checkpoint_keeps_old_policy():
    assert (
        RunState.model_validate(
            {"run_id": "old", "config": {"question": "Old research question"}}
        ).research_policy
        == "legacy"
    )


@pytest.mark.parametrize("multi", [False, True])
@pytest.mark.parametrize("status", ["pass", "fail", "uncertain"])
def test_actual_single_and_multitopic_card_paths(multi, status):
    model = Model((status,))
    h, papers = setup(model)
    h.decider.multi_topic = multi

    class Entries(FakeLibrary):
        async def call(self, tool, arguments):
            return (
                "# Retrieval\n\n## Abstract\n"
                + QUOTE
                + "\n\n## Card\n- contribution: benchmark\n- method: test\n- key_result: test\n"
                "- limitation: abstract\n- generated_by: heuristic\n"
            )

    h.library = Entries()
    asyncio.run(h.screen_one(h.state.subtopics[0], papers[0]))
    assert bool(h.state.cards) == (status == "pass")
    if h.state.cards:
        assert len(h.state.cards[0].subtopic_ids) == (2 if multi else 1)


def test_scope_prompt_is_frozen_across_update_and_retry(monkeypatch):
    from api.harness import scope

    h, papers = setup(Model(("uncertain", "pass")), max_llm_calls=5)
    h.state.budget.llm_calls = 4
    with pytest.raises(BudgetExceededError):
        asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    original = h.state.scope_policy_snapshot.copy()
    monkeypatch.setattr(scope, "POLICY", "next-version")
    monkeypatch.setattr(scope, "INSTRUCTIONS", "changed instructions")
    saved = h.storage.get(h.state.run_id)
    saved.config.max_llm_calls = 6
    resumed = Harness(saved, h.library, h.llm, h.decider, h.storage)
    asyncio.run(resumed.screen_batch(saved.subtopics[0], papers))
    assert saved.scope_policy_snapshot == original
    assert all(d["scope"]["policy"] == original["policy"] for d in saved.decisions.values())
    assert all(d["include"] for d in saved.decisions.values())


def test_actual_request_budget_prevents_unmetered_screening():
    from api.harness.llm import attempt_observer

    class Attempts(Model):
        async def parse(self, *args):
            for _ in range(2):
                attempt_observer.get()({"event": "started"})
            return await super().parse(*args)

    h, papers = setup(Attempts(), max_api_attempts=1)
    with pytest.raises(BudgetExceededError):
        asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    assert h.state.budget.api_attempts == 1
    assert not h.state.decisions


def test_scope_pass_is_bound_to_question_constraints_and_paper():
    from api.harness.scope import scope_passes

    h, papers = setup(Model())
    asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    p = papers[0]
    assert scope_passes(h, p)
    assert not scope_passes(h, p.model_copy(update={"snippet": "Different evidence"}))
    h.config.constraints["domain"] = "different"
    assert not scope_passes(h, p)


def test_boolean_adjudication_does_not_add_a_second_score_threshold():
    class Middle(Model):
        async def parse(self, *args):
            result = await super().parse(*args)
            if isinstance(result, ScopedBatchScreen):
                for p in result.papers:
                    p.probabilities = {k: 0.5 for k in p.probabilities}
            return result

    h, papers = setup(Middle())
    asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    assert h.llm.calls == 2
    assert all(d["include"] for d in h.state.decisions.values())


def long_papers(size=3000):
    """Two papers whose complete abstracts are long enough to make a screening call large."""
    filler = " ".join(["evaluation"] * (size // 11))
    return [
        Paper(
            arxiv_id=i,
            title="Retrieval benchmark",
            snippet=f"{QUOTE}. {filler}",
            found_by="test",
            subtopic_id="s1",
        )
        for i in ["p1", "p2"]
    ]


def screening_tokens(papers):
    """The estimated input of one screening call over these papers, under an ample budget."""
    h, _ = setup(Model(), input_token_budget=100000)
    asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    return h.storage.artifact(h.state.context_ids[0])["estimated_tokens"]


def test_oversized_screening_batch_splits_into_whole_papers():
    papers = long_papers()
    one, both = screening_tokens(papers[:1]), screening_tokens(papers)
    budget = (one + both) // 2  # one paper fits; the batch of two does not
    model = Model()
    h, _ = setup(model, input_token_budget=budget)
    asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    assert model.calls == 1  # the oversized request never reached the model
    assert h.state.config.input_token_budget == budget
    assert {canonical([t.id, "p1"]) for t in h.state.subtopics} <= set(h.state.decisions)
    assert not any(canonical([t.id, "p2"]) in h.state.decisions for t in h.state.subtopics)
    assert any(e.kind == "screen_split" for e in h.state.events)
    assert h.state.active_step is None


def test_single_oversized_screening_paper_still_stops_before_any_model_call():
    papers = long_papers()
    model = Model()
    h, _ = setup(model, input_token_budget=screening_tokens(papers[:1]) - 1)
    with pytest.raises(NeedsSplitError):
        asyncio.run(h.screen_batch(h.state.subtopics[0], papers))
    assert model.calls == 0 and h.state.budget.llm_calls == 0
