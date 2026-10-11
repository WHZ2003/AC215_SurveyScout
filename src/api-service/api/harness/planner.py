"""The planner: split the question into subtopics with queries, and re-plan from coverage only.

The re-planner never sees a paper, only the coverage table (context.planner_view), so it decides
where to search next from what is missing rather than from what it has already read.
"""

import re
from collections.abc import Awaitable, Callable

from pydantic import BaseModel, Field

from api.harness.context import planner_view
from api.harness.contracts import RunState, Subtopic

Ask = Callable[[str, str, type[BaseModel]], Awaitable[BaseModel]]

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "does",
        "do",
        "for",
        "from",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "what",
        "when",
        "which",
        "who",
        "why",
        "with",
        "about",
        "between",
        "into",
        "using",
        "over",
        "can",
    }
)
_CLAUSE = re.compile(r"\s*(?:,|;|\band\b|\bversus\b|\bvs\.?)\s*", re.IGNORECASE)


class SubtopicDraft(BaseModel):
    """One subtopic as the model proposes it."""

    name: str = Field(description="A short name, like a section heading")
    description: str = Field(description="What papers in it are about, one sentence")
    queries: list[str] = Field(min_length=1, max_length=3, description="Search queries")


class PlanDraft(BaseModel):
    """The model's first plan."""

    subtopics: list[SubtopicDraft] = Field(min_length=2, max_length=6)


PLAN_INSTRUCTIONS = (
    "You plan a literature search over arXiv abstracts. Split the research question into 3 to 6 "
    "distinct subtopics that together cover it. For each, write 1 to 3 short queries phrased the "
    "way titles and abstracts of relevant papers are phrased."
)


class SubtopicUpdate(BaseModel):
    """What to do next for one subtopic."""

    subtopic_id: str
    new_queries: list[str] = Field(default_factory=list, max_length=2)
    done: bool = Field(default=False, description="Covered well enough: search it no more")


class ReplanDraft(BaseModel):
    """The model's next step, decided from the coverage table alone."""

    updates: list[SubtopicUpdate] = Field(default_factory=list)
    stop: bool = Field(description="True when every subtopic is covered or exhausted")


REPLAN_INSTRUCTIONS = (
    "You steer a literature search. You see only a coverage table. For each subtopic that is "
    "still under-covered, propose up to two new queries that differ from the ones tried. Mark a "
    "subtopic done when its last round found little that is new. Set stop when all are done."
)


def keywords(text: str) -> str:
    """The question without filler words: a crude query for the offline planner."""
    words = re.findall(r"[A-Za-z0-9\-]+", text)
    return " ".join(w for w in words if w.lower() not in _STOPWORDS)


def offline_plan(question: str) -> list[Subtopic]:
    """Without a model: one subtopic per clause of the question, plus the whole question."""
    clauses = [c for c in _CLAUSE.split(question.rstrip("?. ")) if len(c.split()) >= 2]
    subtopics = [Subtopic(id="s1", name="Overview", queries=[question, keywords(question)])]
    for i, clause in enumerate(clauses[:4] if len(clauses) > 1 else [], start=2):
        subtopics.append(Subtopic(id=f"s{i}", name=clause, queries=[keywords(clause)]))
    return subtopics


def _dedupe(queries: list[str], tried: list[str]) -> list[str]:
    """Drop empty queries and those already run."""
    seen = {q.lower() for q in tried}
    result = []
    for query in queries:
        if query.strip() and query.lower() not in seen:
            seen.add(query.lower())
            result.append(query.strip())
    return result


async def plan(question: str, ask: Ask | None) -> list[Subtopic]:
    """The first plan: from the model when there is one, else by splitting the question."""
    if ask is None:
        return offline_plan(question)
    draft = await ask(PLAN_INSTRUCTIONS, f"Research question: {question}", PlanDraft)
    assert isinstance(draft, PlanDraft)  # noqa: S101 - narrows the type for the checker
    return [
        Subtopic(id=f"s{i}", name=s.name, description=s.description, queries=_dedupe(s.queries, []))
        for i, s in enumerate(draft.subtopics, start=1)
    ]


def offline_replan(state: RunState) -> bool:
    """Without a model: give thin subtopics one variant query each, until none is left."""
    added = False
    for sub in state.subtopics:
        if sub.sparse or sub.accepted >= 5:
            continue
        variants = _dedupe(
            [f"{keywords(sub.name)} {suffix}" for suffix in ("methods", "evaluation")], sub.tried
        )
        if variants:
            sub.queries.append(variants[0])
            added = True
    return added


async def replan(state: RunState, ask: Ask | None) -> bool:  # True: search another round
    """Add queries where coverage is thin; return whether there is anything left to search."""
    if ask is None:
        return offline_replan(state)
    draft = await ask(REPLAN_INSTRUCTIONS, planner_view(state), ReplanDraft)
    assert isinstance(draft, ReplanDraft)  # noqa: S101
    by_id = {s.id: s for s in state.subtopics}
    for update in draft.updates:
        sub = by_id.get(update.subtopic_id)
        if sub is None:
            continue
        if update.done:
            sub.sparse = True
            sub.queries.clear()
        else:
            sub.queries.extend(_dedupe(update.new_queries, sub.tried + sub.queries))
    return not draft.stop and any(s.queries for s in state.subtopics)
