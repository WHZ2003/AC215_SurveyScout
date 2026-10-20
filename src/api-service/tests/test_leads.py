"""The re-planner chooses library tools beyond search; the harness checks and runs them."""

import asyncio

from api.harness import context, planner
from api.harness.contracts import Card, RunConfig, RunState, Subtopic
from api.harness.planner import Lead, ReplanDraft
from api.harness.relevance import LLMDecider
from api.harness.workflow import Harness, entry_fields
from api.storage import Storage
from tests.fakes import FakeLibrary, FakeLLM, entry


class LeadModel(FakeLLM):
    """Plans like FakeLLM, then asks for leads, some of them invalid."""

    def __init__(self, leads):
        super().__init__()
        self.leads = leads
        self.replan_prompts = []

    async def parse(self, instructions, prompt, schema):
        if schema is ReplanDraft:
            self.replan_prompts.append(prompt)
            leads, self.leads = self.leads, []  # once: the next round has nothing new
            return ReplanDraft(leads=leads, stop=False)
        return await super().parse(instructions, prompt, schema)


def lead_run(leads, **config):
    state = RunState(
        run_id="leads",
        coverage_version=2,
        config=RunConfig(
            question="How is long-context retrieval evaluated?", max_rounds=2, **config
        ),
    )
    model, library = LeadModel(leads), FakeLibrary()
    asyncio.run(Harness(state, library, model, LLMDecider(model), Storage()).run())
    assert state.status == "done", state.error
    return state, library, model


def test_checked_leads_keep_only_runnable_ones():
    state = RunState(run_id="t", config=RunConfig(question="How is retrieval evaluated?"))
    state.subtopics = [Subtopic(id="s1", name="a"), Subtopic(id="s2", name="b", sparse=True)]
    state.cards = [
        Card(
            arxiv_id="2401.00001",
            title="T",
            subtopic_id="s1",
            relevance=0.9,
            decided_by="x",
            found_by="q",
            contribution="c",
            method="m",
            key_result="r",
            limitation="l",
            card_source="test",
        )
    ]
    leads = [
        Lead(subtopic_id="s1", tool="grep", argument=" KV cache "),
        Lead(subtopic_id="s1", tool="cites", argument="2401.00001"),
        Lead(subtopic_id="s1", tool="cited_by", argument="2401.99999"),  # not accepted
        Lead(subtopic_id="s1", tool="grep", argument="x"),  # too short to mean anything
        Lead(subtopic_id="s2", tool="grep", argument="RULER"),  # the subtopic is done
        Lead(subtopic_id="s9", tool="grep", argument="RULER"),  # no such subtopic
    ]
    kept = planner.checked_leads(state, leads)
    assert [(sub.id, query) for sub, query in kept] == [
        ("s1", "grep: KV cache"),
        ("s1", "cites: 2401.00001"),
    ]
    assert planner.parse_lead("cites: 2401.00001") == ("cites", "2401.00001")
    assert planner.parse_lead("kv cache: compression") is None  # a query with a colon


def test_leads_run_through_the_mcp_tools_they_name():
    leads = [
        Lead(subtopic_id="s1", tool="grep", argument="KV Cache"),
        Lead(subtopic_id="s2", tool="cites", argument="2401.00001"),
        Lead(subtopic_id="s2", tool="cites", argument="9999.99999"),
    ]
    state, library, model = lead_run(leads)
    calls = [(tool, args) for tool, args in library.calls if tool != "read_paper"]
    assert ("grep_papers", {"pattern": "KV\\ Cache", "k": 12}) in calls
    assert ("get_neighbors", {"arxiv_id": "2401.00001", "relation": "cites", "k": 12}) in calls
    assert not any(a.get("arxiv_id") == "9999.99999" for _, a in calls)
    tried = {s.id: s.tried for s in state.subtopics}
    assert "grep: KV Cache" in tried["s1"] and "cites: 2401.00001" in tried["s2"]
    assert [e.message for e in state.events if e.kind == "lead"] == [
        "Benchmarks: grep: KV Cache -> 1 papers",
        "Position effects: cites: 2401.00001 -> 1 papers",  # the outside paper is dropped
    ]
    assert "Accepted papers" in model.replan_prompts[0]  # ids and titles to choose from


def test_a_paper_only_a_lead_reaches_is_screened_and_carded():
    # three papers per query: the search never returns 2401.00004, but 2401.00001 cites it
    state, _, _ = lead_run(
        [Lead(subtopic_id="s2", tool="cites", argument="2401.00001")], k_per_query=3
    )
    reached = next(c for c in state.cards if c.arxiv_id == "2401.00004")
    assert reached.found_by == "cites: 2401.00001"
    assert "s2" in reached.subtopic_ids


def test_a_lead_cannot_reach_past_the_year_limit():
    leads = [Lead(subtopic_id="s1", tool="grep", argument="Long-Context")]
    state, _, _ = lead_run(leads, year_max=2023)
    assert [e.message for e in state.events if e.kind == "lead"] == [
        "Benchmarks: grep: Long-Context -> 0 papers"  # both matches are from 2024
    ]
    assert all((c.year or 0) <= 2023 for c in state.cards)


def test_entry_fields_read_a_library_entry():
    fields = entry_fields(entry("2401.00004"))
    assert fields == {
        "title": "Protein Folding with Diffusion",
        "year": 2022,
        "primary_category": None,
        "snippet": "Protein Folding with Diffusion\n\nA diffusion model for proteins.",
    }


def test_the_planner_view_names_accepted_papers_but_shows_no_text():
    state, _, _ = lead_run([])
    view = context.planner_view(state)
    assert "Accepted papers" in view and "2401.00001 Long-Context Retrieval Benchmarks" in view
    assert "A benchmark for long contexts" not in view  # the snippet never reaches the planner
