"""The state of one review run, and the shapes every step exchanges."""

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

RetrievalMode = Literal["hybrid", "semantic", "keyword", "graph"]


def normalize_retrieval(value: str) -> str:
    """Accept Yuhui's vector spelling at the boundary; persist the canonical name."""
    return "semantic" if value == "vector" else value


class RunConfig(BaseModel):
    """What the user asks for, and the limits the harness enforces."""

    question: str = Field(min_length=10, max_length=1000, description="The research question")
    project_id: str | None = Field(default=None, min_length=1, max_length=128)
    constraints: dict[str, str] = Field(default_factory=dict)
    planning_mode: Literal["default", "minimal", "compact"] = Field(
        default="default",
        description="default retains current planning; "
        "minimal/compact are explicit experimental modes",
    )
    memory_mode: Literal["off", "legacy", "improved"] = "improved"
    memory_token_budget: int = Field(default=3000, ge=0, le=16000)
    memory_max_items: int = Field(default=6, ge=0, le=30)
    compaction_enabled: bool = True
    compaction_event_threshold: int = Field(default=30, ge=5, le=1000)
    distillation_enabled: bool = False
    maintenance_max_calls: int = Field(default=3, ge=0, le=20)
    maintenance_token_budget: int = Field(default=12000, ge=0, le=100000)
    input_token_budget: int = Field(default=24000, ge=256, le=100000)
    max_api_attempts: int = Field(default=120, ge=1, le=1200)
    max_rounds: int = Field(default=4, ge=1, le=8, description="Search rounds at most")
    k_per_query: int = Field(default=12, ge=3, le=50, description="Papers retrieved per query")
    accept_threshold: float = Field(default=0.7, ge=0, le=1, description="Accept at or above")
    reject_threshold: float = Field(default=0.3, ge=0, le=1, description="Reject at or below")
    novelty_stop: float = Field(default=0.1, ge=0, le=1, description="Stop below this novelty")
    max_llm_calls: int = Field(default=80, ge=5, le=400, description="LLM calls at most")
    max_cards: int = Field(default=60, ge=1, le=300, description="Papers in the review at most")
    year_max: int | None = Field(default=None, description="Ignore papers after this year")
    categories: list[str] | None = Field(default=None, description="Primary arXiv categories")
    retrieval: RetrievalMode = Field(
        default="hybrid", description="semantic, keyword, hybrid, or graph-enhanced hybrid"
    )
    screen_batch: int = Field(
        default=6, ge=1, le=20, description="Papers an LLM screens per call (1: one at a time)"
    )
    max_scope_adjudications: int = Field(default=8, ge=0, le=100)

    _retrieval_alias = field_validator("retrieval", mode="before")(normalize_retrieval)


class Subtopic(BaseModel):
    """One part of the question, with its queries and how well it is covered."""

    id: str
    name: str
    description: str = ""
    answers_aspect: str = ""  # Empty only for historical/offline plans.
    answer_goal: str = ""
    priority: Literal["core", "supporting"] = "core"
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
    subtopic_id: str
    retrieval_signals: list[str] = Field(default_factory=list)
    matched_concepts: list[str] = Field(default_factory=list)
    related_to: list[str] = Field(default_factory=list)


class Verdict(BaseModel):
    """The relevance decision for one paper."""

    arxiv_id: str
    probability: float = Field(ge=0, le=1)
    route: Literal["accept", "reject", "adjudicate"]
    decided_by: str


class EvidenceRef(BaseModel):
    """A content-addressed source, never a claim of factual support."""

    evidence_id: str
    paper_id: str
    source_type: Literal["abstract", "library_entry", "snippet"]
    content_hash: str
    locator: str
    source_kind: Literal["original", "mixed", "model_summary"] = "original"


class Card(BaseModel):
    """What the review keeps about an accepted paper: short, fixed fields, never the abstract."""

    arxiv_id: str
    title: str
    year: int | None = None
    subtopic_id: str
    subtopic_ids: list[str] = Field(default_factory=list, description="Accepted topic memberships")
    relevance: float
    decided_by: str
    found_by: str
    contribution: str
    method: str
    key_result: str
    limitation: str
    card_source: str = Field(description="library card, a model, or the snippet")
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    source_kind: str = "model_summary"
    verification_status: Literal["unverified", "unsupported", "verified"] = "unverified"
    retrieval_signals: list[str] = Field(default_factory=list)
    matched_concepts: list[str] = Field(default_factory=list)
    related_to: list[str] = Field(default_factory=list)

    def belongs_to(self, subtopic_id: str) -> bool:
        """Legacy cards retain their original topic; new cards can support several topics."""
        return subtopic_id in (self.subtopic_ids or [self.subtopic_id])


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
    api_attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class Event(BaseModel):
    """One line of the run's log, for the live view and for evaluation traces."""

    at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    kind: str
    message: str
    data: dict[str, Any] = Field(default_factory=dict)


class RunState(BaseModel):
    """Everything about one run; the API returns it as is."""

    run_id: str
    # partial: a budget ran out; the report so far is kept and the run can resume with a larger one
    status: Literal[
        "queued", "running", "interrupted", "needs_split", "partial", "done", "failed"
    ] = "queued"
    project_id: str = ""
    state_version: int = 0
    config_version: str = "memory-v1"
    memory_policy: Literal["legacy", "improved", "off"] = "legacy"
    coverage_version: int = 1  # Missing in historical records: legacy first-retrieval assignment.
    # Missing in historical checkpoints deliberately means the historical policy.
    research_policy: Literal["legacy", "scope-v1", "constrained-v1", "expansion-v1"] = "legacy"
    scope_results: dict[str, dict[str, Any]] = Field(default_factory=dict)
    scope_adjudications: int = 0
    scope_adjudication_steps: list[str] = Field(default_factory=list)
    scope_policy_snapshot: dict[str, Any] = Field(default_factory=dict)
    scope_revision: Literal["v1", "v1.3", "v2", "v3"] = "v1"
    planning_revision: Literal["v1", "v2", "compact-v2", "v2.1", "compact-v2.1"] = "v1"
    output_policy: Literal["legacy", "bounded-v2"] = "legacy"
    operation_attempts: dict[str, dict[str, Any]] = Field(default_factory=dict)
    screening_diagnostics: dict[str, dict[str, Any]] = Field(default_factory=dict)
    plan_result: dict[str, Any] = Field(default_factory=dict)
    planning_snapshot: dict[str, Any] = Field(default_factory=dict)
    question_expansion: dict[str, Any] = Field(default_factory=dict)
    skill_snapshot: dict[str, Any] = Field(default_factory=dict)
    source_version: str = "unknown"
    retrieval_version: str | None = None
    phase: str = "plan"
    round_number: int = 1
    quiet_rounds: int = 0
    round_baseline: dict[str, list[int]] = Field(default_factory=dict)
    pending: dict[str, Any] = Field(default_factory=dict)
    completed_steps: list[str] = Field(default_factory=list)
    active_step: str | None = None
    decisions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    sections: list[Section] = Field(default_factory=list)
    removed_citations: list[str] = Field(default_factory=list)
    context_ids: list[str] = Field(default_factory=list)
    memory_ids: list[str] = Field(default_factory=list)
    config: RunConfig
    providers: dict[str, str] = Field(default_factory=dict)
    subtopics: list[Subtopic] = Field(default_factory=list)
    cards: list[Card] = Field(default_factory=list)
    rejected: list[str] = Field(default_factory=list)
    seen: list[str] = Field(default_factory=list)
    seen_by_subtopic: dict[str, list[str]] = Field(default_factory=dict)
    budget: Budget = Field(default_factory=Budget)
    events: list[Event] = Field(default_factory=list)
    report: Report | None = None
    error: str | None = None

    def log(self, kind: str, message: str, **data: Any) -> None:  # noqa: ANN401
        """Append an event."""
        self.events.append(Event(kind=kind, message=message, data=data))
