"""The planner: split the question into subtopics with queries, and re-plan from coverage only.

The re-planner never sees a paper's text, only the coverage table (context.planner_view) with
the ids and titles of the papers each subtopic accepted, so it decides where to search next from
what is missing rather than from what it has already read.

Besides new queries, the re-planner may choose another library tool for a gap (a lead): grep for
an exact term, or follow the citations of an accepted paper. The model picks the tool; the
harness checks the lead (a known tool, a known paper, a sane argument) before it is queued, and
runs it under the same year and category limits as every search (L07: the action boundary).
"""

import re
from collections.abc import Awaitable, Callable
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from api.harness.context import planner_view
from api.harness.contracts import RunState, Subtopic
from api.harness.llm import ProviderError
from api.memory import canonical, digest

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

CONSTRAINED_INSTRUCTIONS = """Plan a literature search over arXiv abstracts.
Use 1 to 6 subtopics according to question complexity; a narrow question may need only one.
Identify specific necessary dimensions of the ORIGINAL question, each anchored by an exact
quote from that question or a frozen explicit constraint. Assign every subtopic to one
dimension using answers_aspect and explain its answer_goal. Keep 1-3 short queries each.
answers_aspect must be exactly ONE existing aspect id, never a concatenation such as A1+A2.
Every aspect must have at least one topic; use unique aspect ids and at least one core topic.
Preserve comparison sides and relationships; no domain, model, language or year restriction
unless the user actually specified it. Mark core versus supporting topics.
Historical papers provide candidate leads, search terms or method names ONLY. They cannot
introduce a new research object or scope. A plausible explanation does not make a new object
user-authorized. Do not pad topic count with unrelated applications. Interpretations are
advisory, never additional binding constraints. Search suggestions are not scientific facts.
"""

CONSTRAINED_INSTRUCTIONS_V2 = """Plan a literature search grounded in the ORIGINAL QUESTION.
Separate ANSWER DIMENSIONS (what the answer must establish), USER FILTERS (which evidence
is allowed), and SEARCH EXPRESSIONS (how to find it). Only answer dimensions become topics.
A year cutoff is a filter, not a topic, unless the question asks about temporal change.
Finding names, synonyms or search leads is an action, not an answer dimension.
Use the smallest sufficient set of 1-6 topics. A narrow metric-definition question normally
needs ONE topic, not separate definition, calculation and application topics. Do not omit
genuinely distinct requested comparisons, outcomes or relationships just to reduce count.
Prefer one topic per aspect. Split an aspect only for distinct answer goals. Reuse answer_goal
to state each topic's unique contribution; merge synonymous goals before returning.
Each aspect needs an exact quote from the original question or an explicit frozen constraint.
Each topic answers_aspect is exactly ONE existing id. Every aspect needs a topic; at least one
topic is core. Give each topic 1-3 short queries, not duplicate query collections elsewhere.
Do not create extra objects, domains or requirements from memory or model interpretations.
Historical papers can suggest search words and method names only. Preserve original question,
explicit constraints and their provenance; interpretations remain advisory. Output concise JSON.
"""


class QuestionAspect(BaseModel):
    """An answer dimension with a checkable anchor in user-owned text."""

    id: str = Field(min_length=1, max_length=30)
    dimension: str = Field(min_length=1, max_length=300)
    source: Literal["question", "constraint"]
    constraint_key: str = Field(default="", max_length=100)
    quote: str = Field(min_length=2, max_length=1000)


class ConstrainedSubtopic(SubtopicDraft):
    """A topic must explain the part of the original question it will answer."""

    answers_aspect: str = Field(
        min_length=1,
        max_length=30,
        description="Exactly one id from aspects; never concatenate ids",
    )
    answer_goal: str = Field(min_length=1, max_length=300)
    priority: Literal["core", "supporting"]


class ConstrainedPlanDraft(BaseModel):
    """Minimal constrained planning, separate from richer expansion for ablation."""

    aspects: list[QuestionAspect] = Field(min_length=1, max_length=6)
    subtopics: list[ConstrainedSubtopic] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def check_links(self) -> Self:
        """Reject orphan dimensions, invented IDs and blank/duplicate-only query lists."""
        ids = [a.id for a in self.aspects]
        if len(set(ids)) != len(ids) or {s.answers_aspect for s in self.subtopics} != set(ids):
            raise ValueError("Every unique question aspect needs a topic and every topic an aspect")
        if not any(s.priority == "core" for s in self.subtopics):
            raise ValueError("At least one core topic is required")
        for s in self.subtopics:
            s.queries = _dedupe(s.queries, [])
            if not s.queries or any(len(q) > 200 for q in s.queries):
                raise ValueError("Queries must contain nonblank short search expressions")
        return self


class QuestionExpansion(BaseModel):
    """Advisory interpretation, explicitly separate from frozen user constraints."""

    question_brief: str = Field(min_length=1, max_length=1200)
    research_object: str = Field(min_length=1, max_length=300)
    tasks: list[str] = Field(min_length=1, max_length=6)
    comparison_axes: list[str] = Field(max_length=6)
    expected_answer: str = Field(min_length=1, max_length=500)
    explicit_constraints: list[str] = Field(
        max_length=8, description="Exact quotes from user input only, not inferred restrictions"
    )
    interpretations: list[str] = Field(max_length=6)
    ambiguities: list[str] = Field(max_length=6)
    query_variants: list[str] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def bounded_text(self) -> Self:
        """Bound auxiliary text without truncating user constraints."""
        for items in (
            self.tasks,
            self.comparison_axes,
            self.interpretations,
            self.ambiguities,
            self.query_variants,
        ):
            if any(not s.strip() or len(s) > 300 for s in items):
                raise ValueError("Expansion items must be nonblank and at most 300 characters")
        self.query_variants = _dedupe(self.query_variants, [])
        return self


class ExpandedPlanDraft(ConstrainedPlanDraft):
    """The same single planner call returns interpretation and constrained topics."""

    expansion: QuestionExpansion


class CompactExpansion(BaseModel):
    """Only interpretation not already represented by aspects, constraints and queries."""

    question_brief: str = Field(min_length=1, max_length=450)
    interpretations: list[str] = Field(default_factory=list, max_length=2)
    ambiguities: list[str] = Field(default_factory=list, max_length=2)

    @model_validator(mode="after")
    def bounded_items(self) -> Self:
        """Keep optional interpretation concise without truncating user constraints."""
        if any(
            not item.strip() or len(item) > 180 for item in self.interpretations + self.ambiguities
        ):
            raise ValueError("Compact interpretation items must be nonblank and <=180 characters")
        return self


class CompactPlanDraft(ConstrainedPlanDraft):
    """Same planning call, with a minimal advisory interpretation."""

    expansion: CompactExpansion


class AnswerPlanDraft(ConstrainedPlanDraft):
    """Filters have an explicit home instead of becoming orphan answer dimensions."""

    aspects: list[QuestionAspect] = Field(
        min_length=1,
        max_length=6,
        description="Answer dimensions only. Exclude publication cutoffs and search actions.",
    )
    filter_quotes: list[str] = Field(
        default_factory=list,
        max_length=8,
        description="Exact quotes of user filters from original question or explicit constraints. "
        "Not answer dimensions. Advisory extraction only; never modifies user configuration.",
    )


class CompactAnswerPlanDraft(AnswerPlanDraft):
    """Concise expansion with separate user-filter provenance."""

    expansion: CompactExpansion


def merge_exact_topics(draft: ConstrainedPlanDraft) -> dict:
    """Merge only identical aspect/name/goal triples; preserve raw plan and query provenance."""
    original = draft.model_dump(mode="json")
    groups, topics, mapping = {}, [], {}
    for index, topic in enumerate(draft.subtopics):
        key = (
            topic.answers_aspect,
            " ".join(topic.name.casefold().split()),
            " ".join(topic.answer_goal.casefold().split()),
        )
        if key not in groups:
            groups[key] = len(topics)
            topics.append(topic.model_copy(deep=True))
        else:
            target = topics[groups[key]]
            target.queries = _dedupe(target.queries + topic.queries, [])[:3]
            if topic.priority == "core":
                target.priority = "core"
        mapping[str(index)] = groups[key]
    draft.subtopics = topics
    return {"raw_plan": original, "topic_mapping": mapping}


def explicit_constraints(state: RunState) -> dict:
    """The frozen user constraints; model output never writes here."""
    return {
        **state.config.constraints,
        "year_max": state.config.year_max,
        "categories": state.config.categories,
    }


ELLIPSIS = re.compile(r"\s*(?:\.\.\.|…)\s*")


def quoted_in(quote: str, source: str) -> bool:
    """An exact quote, or one shortened with an ellipsis whose pieces appear verbatim in order."""
    if not quote.strip():
        return False
    if quote in source:
        return True
    if not ELLIPSIS.search(quote):
        return False
    pieces = [p for p in ELLIPSIS.split(quote) if p.strip()]
    if not pieces:
        return False
    position = 0
    for piece in pieces:
        found = source.find(piece, position)
        if found < 0:
            return False
        position = found + len(piece)
    return True


def validate_anchors(draft: ConstrainedPlanDraft, state: RunState) -> None:
    """An exact anchor establishes provenance, not semantic correctness."""
    constraints = explicit_constraints(state)
    for a in draft.aspects:
        original = (
            state.config.question
            if a.source == "question"
            else str(constraints.get(a.constraint_key) or "")
        )
        if not quoted_in(a.quote, original):
            raise ProviderError(
                "Planner aspect quote is not present in original question/explicit constraint"
            )


async def plan_state(state: RunState, ask: Ask | None) -> list[Subtopic]:
    """Versioned planning; historical tasks preserve their original schema and prompt."""
    if state.research_policy in {"legacy", "scope-v1"}:
        return await plan(state.config.question, ask)
    if ask is None:
        state.plan_result = {
            "mode": "offline",
            "expansion_performed": False,
            "original_question": state.config.question,
        }
        subs = offline_plan(state.config.question)
        for s in subs:
            s.answers_aspect, s.answer_goal = "original", state.config.question
        return subs
    newer = state.planning_revision != "v1"
    separated = state.planning_revision in {"v2.1", "compact-v2.1"}
    instructions = CONSTRAINED_INSTRUCTIONS_V2 if newer else CONSTRAINED_INSTRUCTIONS
    schema = AnswerPlanDraft if separated else ConstrainedPlanDraft
    if separated:
        instructions += "\nPut explicit filter quotes in filter_quotes, NEVER in aspects. "
        instructions += "aspects contains only answer dimensions that need evidence."
    if state.research_policy == "expansion-v1":
        from api.harness.skills.registry import pin_skill

        snapshot = pin_skill(state)
        instructions += "\n" + snapshot["content"]
        schema = (
            CompactAnswerPlanDraft
            if snapshot["output_schema_version"] == "3"
            else CompactPlanDraft
            if snapshot["output_schema_version"] == "2"
            else ExpandedPlanDraft
        )
    if newer:
        if not state.planning_snapshot:
            state.planning_snapshot = {
                "instructions": instructions,
                "schema": schema.__name__,
                "schema_hash": digest(canonical(schema.model_json_schema())),
                "revision": state.planning_revision,
                "content_hash": digest(instructions),
            }
        frozen = state.planning_snapshot
        schemas = {
            s.__name__: s
            for s in [
                ConstrainedPlanDraft,
                ExpandedPlanDraft,
                CompactPlanDraft,
                AnswerPlanDraft,
                CompactAnswerPlanDraft,
            ]
        }
        schema = schemas.get(frozen.get("schema"))
        if (
            schema is None
            or frozen.get("content_hash") != digest(frozen.get("instructions", ""))
            or frozen.get("schema_hash") != digest(canonical(schema.model_json_schema()))
        ):
            raise ProviderError("Saved planning snapshot is corrupt or unsupported")
        instructions = frozen["instructions"]
    draft = await ask(
        instructions,
        canonical(
            {
                "original_question": state.config.question,
                "explicit_constraints": explicit_constraints(state),
            }
        ),
        schema,
    )
    validate_anchors(draft, state)
    if isinstance(draft, AnswerPlanDraft):
        sources = [
            state.config.question,
            *(str(v) for v in explicit_constraints(state).values() if v is not None),
        ]
        if any(not any(quoted_in(q, src) for src in sources) for q in draft.filter_quotes):
            raise ProviderError("Filter extraction is not an exact quote of user input")
    normalized = merge_exact_topics(draft) if newer else {}
    if isinstance(draft, ExpandedPlanDraft):
        sources = [
            state.config.question,
            *(str(v) for v in explicit_constraints(state).values() if v is not None),
        ]
        if any(
            not any(quoted_in(q, src) for src in sources)
            for q in draft.expansion.explicit_constraints
        ):
            raise ProviderError("Expansion explicit constraint is not an exact quote of user input")
        state.question_expansion = draft.expansion.model_dump()
    elif isinstance(draft, (CompactPlanDraft, CompactAnswerPlanDraft)):
        state.question_expansion = draft.expansion.model_dump()
    state.plan_result = {
        "mode": "constrained",
        "original_question": state.config.question,
        "explicit_constraints": explicit_constraints(state),
        **draft.model_dump(),
        **normalized,
        "skill": {k: v for k, v in state.skill_snapshot.items() if k != "content"},
    }
    if state.research_policy == "expansion-v1":
        state.plan_result["mode"] = "single_call_expansion"
    return [Subtopic(id=f"s{i}", **s.model_dump()) for i, s in enumerate(draft.subtopics, 1)]


class SubtopicUpdate(BaseModel):
    """What to do next for one subtopic."""

    subtopic_id: str
    new_queries: list[str] = Field(default_factory=list, max_length=2)
    done: bool = Field(default=False, description="Covered well enough: search it no more")


LeadTool = Literal["grep", "cites", "cited_by"]
LEAD_TOOLS: dict[str, str] = {  # lead tool -> the MCP tool that runs it
    "grep": "grep_papers",
    "cites": "get_neighbors",
    "cited_by": "get_neighbors",
}
MAX_TERM = 80


class Lead(BaseModel):
    """Another library tool for one subtopic, chosen by the re-planner."""

    subtopic_id: str
    tool: LeadTool = Field(
        description="grep: papers whose library entry contains an exact term; cites: the papers "
        "an accepted paper cites; cited_by: the papers that cite an accepted paper"
    )
    argument: str = Field(
        description="for grep, the exact term (an acronym, a benchmark or method name); for "
        "cites and cited_by, the arXiv id of a paper the table lists as accepted"
    )


class ReplanDraft(BaseModel):
    """The model's next step, decided from the coverage table alone."""

    updates: list[SubtopicUpdate] = Field(default_factory=list)
    leads: list[Lead] = Field(default_factory=list, max_length=4)
    stop: bool = Field(description="True when every subtopic is covered or exhausted")


REPLAN_INSTRUCTIONS = (
    "You steer a literature search. You see only a coverage table. For each subtopic that is "
    "still under-covered, propose up to two new queries that differ from the ones tried. Where a "
    "query is unlikely to find what is missing, you may add a lead instead: grep for an exact "
    "term, or follow the citations (cites, cited_by) of a paper the table lists as accepted. Mark "
    "a subtopic done when its last round found little that is new. Set stop when all are done."
)


def lead_query(tool: str, argument: str) -> str:
    """How a lead waits in a subtopic's queue and shows in its tried list: 'tool: argument'."""
    return f"{tool}: {argument}"


def parse_lead(query: str) -> tuple[str, str] | None:
    """The (tool, argument) of a queued lead, or None for a plain search query."""
    tool, separator, argument = query.partition(": ")
    return (tool, argument) if separator and tool in LEAD_TOOLS else None


def checked_leads(state: RunState, leads: list[Lead]) -> list[tuple[Subtopic, str]]:
    """Keep the leads the harness can run: a known subtopic, a sane term, an accepted paper."""
    by_id = {s.id: s for s in state.subtopics}
    accepted = {c.arxiv_id for c in state.cards}
    kept = []
    for lead in leads:
        sub, argument = by_id.get(lead.subtopic_id), lead.argument.strip()
        if sub is None or sub.sparse:
            continue
        if lead.tool == "grep" and not 2 <= len(argument) <= MAX_TERM:
            continue
        if lead.tool != "grep" and argument not in accepted:
            continue  # only the citations of papers the review already accepted
        query = lead_query(lead.tool, argument)
        if query not in sub.tried and query not in sub.queries:
            kept.append((sub, query))
    return kept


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
            plain = [q for q in update.new_queries if parse_lead(q) is None]
            sub.queries.extend(_dedupe(plain, sub.tried + sub.queries))
    for sub, query in checked_leads(state, draft.leads):
        sub.queries.append(query)
    return not draft.stop and any(s.queries for s in state.subtopics)
