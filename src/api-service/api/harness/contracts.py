"""The state of one review run, and the shapes every step exchanges."""

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class RunConfig(BaseModel):
    """What the user asks for, and the limits the harness enforces."""

    question: str = Field(min_length=10, max_length=1000, description="The research question")
    max_rounds: int = Field(default=4, ge=1, le=8, description="Search rounds at most")
    k_per_query: int = Field(default=12, ge=3, le=50, description="Papers retrieved per query")
    accept_threshold: float = Field(default=0.7, ge=0, le=1, description="Accept at or above")
    reject_threshold: float = Field(default=0.3, ge=0, le=1, description="Reject at or below")
    novelty_stop: float = Field(default=0.1, ge=0, le=1, description="Stop below this novelty")
    max_llm_calls: int = Field(default=80, ge=5, le=400, description="LLM calls at most")
    max_cards: int = Field(default=60, ge=5, le=300, description="Papers in the review at most")
    year_max: int | None = Field(default=None, description="Ignore papers after this year")
    categories: list[str] | None = Field(default=None, description="Primary arXiv categories")
    retrieval: Literal["graph", "vector"] = Field(
        default="graph",
        description="graph: graph_search (vector, concepts, graph); vector: search_papers only",
    )


class Subtopic(BaseModel):
    """One part of the question, with its queries and how well it is covered."""

    id: str
    name: str
    description: str = ""
    queries: list[str] = Field(default_factory=list, description="Queries not run yet")
    tried: list[str] = Field(default_factory=list, description="Queries already run")
    retrieved: int = Field(default=0, description="New papers retrieved for it")
    accepted: int = Field(default=0, description="Papers accepted for it")
    novelty: list[float] = Field(default_factory=list, description="Accepted / new, per round")
    sparse: bool = Field(default=False, description="Queries keep returning nothing new")


class Paper(BaseModel):
    """A search result: what the library returned for a query."""

    arxiv_id: str
    title: str
    year: int | None = None
    snippet: str = ""
    similarity: float = 0.0
    found_by: str = Field(description="The query that retrieved it")
    signals: list[str] = Field(default_factory=list, description="vector, concept, graph")
    subtopic_id: str


class Verdict(BaseModel):
    """The relevance decision for one paper."""

    arxiv_id: str
    probability: float = Field(ge=0, le=1)
    route: Literal["accept", "reject", "adjudicate"]
    decided_by: str


class Card(BaseModel):
    """What the review keeps about an accepted paper: short, fixed fields, never the abstract."""

    arxiv_id: str
    title: str
    year: int | None = None
    subtopic_id: str
    relevance: float
    decided_by: str
    found_by: str
    signals: list[str] = Field(
        default_factory=list, description="The retrieval signals that found it"
    )
    contribution: str
    method: str
    key_result: str
    limitation: str
    card_source: str = Field(description="library card, a model, or the snippet")


class Section(BaseModel):
    """One part of the report, written from the cards of one subtopic."""

    subtopic_id: str
    heading: str
    text: str
    citations: list[str] = Field(default_factory=list)


class Report(BaseModel):
    """The literature map: one section per subtopic, every citation checked against the ledger."""

    question: str
    sections: list[Section]
    coverage: dict[str, int] = Field(description="Accepted papers per subtopic")
    removed_citations: list[str] = Field(
        default_factory=list, description="Ids the verifier dropped"
    )
    partial: bool = Field(default=False, description="The run stopped early on a limit")
    written_by: str


class Budget(BaseModel):
    """What the run has spent so far."""

    llm_calls: int = 0
    relevance_calls: int = 0
    tool_calls: int = 0
    rounds: int = 0


class Event(BaseModel):
    """One line of the run's log, for the live view and for evaluation traces."""

    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    kind: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class RunState(BaseModel):
    """Everything about one run; the API returns it as is."""

    run_id: str
    status: Literal["queued", "running", "done", "failed"] = "queued"
    config: RunConfig
    providers: dict[str, str] = Field(default_factory=dict)
    subtopics: list[Subtopic] = Field(default_factory=list)
    cards: list[Card] = Field(default_factory=list)
    rejected: list[str] = Field(default_factory=list)
    seen: list[str] = Field(default_factory=list)
    budget: Budget = Field(default_factory=Budget)
    events: list[Event] = Field(default_factory=list)
    report: Report | None = None
    error: str | None = None

    def log(self, kind: str, message: str, **data: Any) -> None:  # noqa: ANN401
        """Append an event."""
        self.events.append(Event(kind=kind, message=message, data=data))
