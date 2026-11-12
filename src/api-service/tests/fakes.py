"""In-memory stand-ins for the library and the model, so every test is hermetic (L09)."""

import re

from api.harness.carder import CardDraft
from api.harness.planner import PlanDraft, ReplanDraft, SubtopicDraft, SubtopicUpdate
from api.harness.relevance import (
    Adjudication,
    BatchAdjudication,
    BatchScreen,
    PairDecision,
    PaperScreen,
    RelevanceJudgement,
    TopicJudgement,
    TopicJudgements,
)
from api.harness.synthesizer import SectionDraft
from api.library_client import LibraryError

PAPERS = {
    "2401.00001": (
        "Long-Context Retrieval Benchmarks",
        2024,
        0.82,
        "A benchmark for long contexts.",
    ),
    "2401.00002": (
        "Position Bias in Long Contexts",
        2024,
        0.74,
        "Models miss facts in the middle.",
    ),
    "2401.00003": ("KV Cache Compression", 2023, 0.55, "Compressing the cache for long inputs."),
    "2401.00004": ("Protein Folding with Diffusion", 2022, 0.12, "A diffusion model for proteins."),
}


def entry(arxiv_id, with_card=True):
    title, year, _, snippet = PAPERS[arxiv_id]
    card = (
        "- contribution: A library card contribution.\n- method: m\n- key_result: r\n"
        "- limitation: l\n- generated_by: heuristic\n"
        if with_card
        else "_No card yet._\n"
    )
    header = f"# {title}\n\n- arxiv_id: {arxiv_id}\n- year: {year}\n\n"
    return header + f"## Abstract\n\n{snippet}\n\n## Card\n\n{card}"


class FakeLibrary:
    """Answers the MCP tool names with canned papers and records every call."""

    def __init__(self, cards=True):
        self.calls = []
        self.cards = cards

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def call(self, tool, arguments):
        self.calls.append((tool, arguments))
        if tool == "search_papers":
            ranked = sorted(PAPERS.items(), key=lambda item: -item[1][2])
            if arguments.get("year_max") is not None:
                ranked = [r for r in ranked if r[1][1] <= arguments["year_max"]]
            return [
                {
                    "arxiv_id": i,
                    "title": t,
                    "year": y,
                    "similarity": s,
                    "snippet": snip,
                    "chunk_id": f"{i}#0",
                }
                for i, (t, y, s, snip) in ranked[: arguments.get("k", 10)]
            ]
        if tool == "read_paper":
            if arguments["arxiv_id"] not in PAPERS:
                raise LibraryError(f"No paper {arguments['arxiv_id']} in the library")
            return entry(arguments["arxiv_id"], self.cards)
        if tool == "library_stats":
            return {"papers": len(PAPERS), "embedder": "hashing-256"}
        if tool == "grep_papers":
            pattern = re.compile(arguments["pattern"], re.IGNORECASE)
            return [
                {"arxiv_id": i, "title": t, "matches": 1, "lines": []}
                for i, (t, _, _, snip) in PAPERS.items()
                if pattern.search(f"{t} {snip}")
            ][: arguments.get("k", 20)]
        if tool == "get_neighbors":
            cited = CITES.get(arguments["arxiv_id"], [])
            if arguments.get("relation") == "cited_by":
                cited = [i for i, refs in CITES.items() if arguments["arxiv_id"] in refs]
            return [
                {
                    "arxiv_id": i,
                    "title": PAPERS[i][0] if i in PAPERS else "Outside the library",
                    "in_library": i in PAPERS,
                }
                for i in cited
            ]
        raise LibraryError(f"Unknown tool {tool}")


CITES = {"2401.00001": ["2401.00004", "1706.03762"]}  # who cites whom, for get_neighbors


class FakeLLM:
    """Fills each schema with a fixed, plausible answer and records the prompts."""

    name = "fake-llm"
    provider = "fake"

    def __init__(self, section_text="Benchmarks exist [2401.00001] and so does [9999.99999]."):
        self.prompts = []
        self.section_text = section_text

    async def parse(self, instructions, prompt, schema):
        self.prompts.append((schema.__name__, prompt))
        from api.harness.planner import ExpandedPlanDraft
        from api.harness.scope import ScopedBatchScreen, ScopedPaperScreen, ScopeJudgement

        if schema is ExpandedPlanDraft:
            import json

            material = json.loads(prompt)
            question = material["question"]
            return ExpandedPlanDraft(
                aspects=[dict(id="a1", dimension="evaluation", source="question", quote=question)],
                subtopics=[
                    dict(
                        name="Benchmarks",
                        description="evaluation",
                        queries=["long context benchmark"],
                        answers_aspect="a1",
                        answer_goal="Evaluate retrieval",
                        priority="core",
                    )
                ],
                expansion=dict(
                    question_brief=question,
                    research_object="long-context retrieval",
                    tasks=["evaluate"],
                    comparison_axes=[],
                    expected_answer="benchmarks",
                    explicit_constraints=[],
                    interpretations=[],
                    ambiguities=[],
                    query_variants=["long context benchmark"],
                ),
            )
        if schema is ScopedBatchScreen:
            topics = [topic for topic, _ in listed_topics(prompt)]
            return ScopedBatchScreen(
                papers=[
                    ScopedPaperScreen(
                        paper_id=i,
                        probabilities=dict.fromkeys(topics, 0.8),
                        reason="support",
                        evidence=dict.fromkeys(topics, quote(i)),
                        scope=ScopeJudgement(
                            status="pass", reason="support", aspect="evaluation", evidence=quote(i)
                        ),
                    )
                    for i in listed_papers(prompt)
                ]
            )
        if schema is PlanDraft:
            return PlanDraft(
                subtopics=[
                    SubtopicDraft(
                        name="Benchmarks", description="d", queries=["long context benchmark"]
                    ),
                    SubtopicDraft(
                        name="Position effects", description="d", queries=["lost in the middle"]
                    ),
                ]
            )
        if schema is ReplanDraft:
            return ReplanDraft(
                updates=[
                    SubtopicUpdate(subtopic_id="s1", new_queries=["kv cache"]),
                    SubtopicUpdate(subtopic_id="s2", done=True),
                ],
                stop=False,
            )
        if schema is CardDraft:
            return CardDraft(contribution="model card", method="m", key_result="r", limitation="l")
        if schema is SectionDraft:
            return SectionDraft(text=self.section_text)
        if schema is Adjudication:
            return Adjudication(include=True, reason="close enough", evidence=quote_in(prompt))
        if schema is RelevanceJudgement:
            return RelevanceJudgement(probability=0.8, reason="r", evidence=quote_in(prompt))
        if schema is TopicJudgements:
            return TopicJudgements(
                judgements=[
                    TopicJudgement(
                        subtopic_id=topic, probability=0.8, reason="r", evidence=quote_in(prompt)
                    )
                    for topic, _ in listed_topics(prompt)
                ]
            )
        if schema is BatchScreen:
            topics = [topic for topic, _ in listed_topics(prompt)]
            return BatchScreen(
                papers=[
                    PaperScreen(
                        paper_id=i,
                        probabilities=dict.fromkeys(topics, 0.8),
                        reason="r",
                        evidence=dict.fromkeys(topics, quote(i)),
                    )
                    for i in listed_papers(prompt)
                ]
            )
        if schema is BatchAdjudication:
            return BatchAdjudication(
                decisions=[
                    PairDecision(
                        paper_id=i,
                        subtopic_id=t,
                        include=True,
                        reason="close enough",
                        evidence=quote(i),
                    )
                    for i, t in listed_pairs(prompt)
                ]
            )
        raise AssertionError(f"unexpected schema {schema}")


def quote(arxiv_id):
    """Words a careful model would quote as evidence: the paper's snippet itself."""
    return PAPERS[arxiv_id][3]


def quote_in(prompt):
    """The snippet of the one paper a single-paper prompt shows."""
    return next((snip for title, _, _, snip in PAPERS.values() if title in prompt), "")


def task_material(prompt):
    """The task text inside the context builder's message (or the prompt itself)."""
    import json

    try:
        return json.loads(prompt)["task_material"]
    except (ValueError, KeyError):
        return prompt


def listed_topics(prompt):
    """The (id, name) pairs a multi-topic screen lists, from the context builder's message."""
    return re.findall(r"^- (s\d+): ([^:]+):", task_material(prompt), re.MULTILINE)


def listed_papers(prompt):
    """The paper ids a batch screen lists."""
    return re.findall(r"^\[(\S+)\] ", task_material(prompt), re.MULTILINE)


def listed_pairs(prompt):
    """The (paper id, subtopic id) pairs a batch adjudication lists."""
    return re.findall(
        r"^- paper \[(\S+)\] for subtopic (s\d+):", task_material(prompt), re.MULTILINE
    )
