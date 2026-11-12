"""Versioned original-question admission, shared by every new screening route."""

import re
import unicodedata
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from api.harness.contracts import Paper, RunState, Subtopic, Verdict
from api.harness.llm import ProviderError
from api.harness.relevance import (
    BATCH_RELEVANCE_INSTRUCTIONS,
    PaperScreen,
    batch_view,
    quotes,
    route,
)
from api.memory import canonical, digest

if TYPE_CHECKING:
    from api.harness.workflow import Harness

POLICY = "original-question-v1.2"
INSTRUCTIONS = (
    BATCH_RELEVANCE_INSTRUCTIONS
    + """
Independently judge ORIGINAL QUESTION scope for each paper: pass, fail, or uncertain.
A generated subtopic is NOT authority to enlarge the original research object or task.
Pass when evidence supports at least ONE necessary aspect of the original question;
the paper need not answer the entire question by itself. State that aspect explicitly.
Treat necessary aspects disjunctively, not as a checklist every paper must complete.
For a question relating evaluation accuracy to context length, evidence defining relevant
retrieval tasks, validating their accuracy metrics, OR specifying length protocols can
each pass independently. Absence of a length sweep alone does not invalidate a retrieval
metric paper. Likewise, comparisons can use papers supporting either comparison arm.
Partial direct support also counts toward a relevant subtopic; do not require every clause
of its description. Distinguish partial evidence from wholly unrelated object/task overlap.
Fail for a different research object/task even if it matches a generated subtopic.
Use uncertain for insufficient evidence or material ambiguity; do not invent evidence.
Do not ban image/video/medical papers by keywords: multimodal questions and papers
with actual relevant text or multimodal retrieval evidence must be judged on that evidence.
Respect only original question and explicit user constraints as binding. Model explanations
and historical papers are advisory. Quote 5-25 consecutive source words for scope as well
as topic support. Explain scope separately from subtopic fit. Keep all answers concise.
"""
)
ADJUDICATE = (
    INSTRUCTIONS
    + """
This is the ONE final adjudication, with the full available snippet. Reconsider uncertain
scope and topic support using evidence, not earlier topic acceptance. Return pass only
with clear evidence for an original-question aspect; unresolved cases remain uncertain.
Decide include true/false separately for each requested subtopic, as a final evidence-based
decision rather than another screening probability. Partial direct support is sufficient.
"""
)

INSTRUCTIONS_V2 = """Screen each paper against the ORIGINAL QUESTION and explicit user constraints.
The original question defines a collection of necessary answer aspects, not requirements
that every individual paper must jointly satisfy. Identify the specific contribution FIRST:
a relevant task/benchmark, its accuracy metric, or its context-length protocol can each
support a question about retrieval accuracy versus context length. A paper may support one
comparison arm. Missing other aspects is a collection-level evidence gap, not scope failure.
Set scope pass for a grounded contribution, fail for a clearly different object/task or
explicit constraint conflict, uncertain for insufficient evidence or material ambiguity.
Use reason_code to identify that reason; name the contribution in aspect and quote evidence.
A generic classification metric for a different object is not a retrieval contribution.
Judge scope independently of topic names: generated topics cannot expand or narrow it.
Then score support for each listed topic, allowing partial direct support of its answer goal.
Scope pass without a matching topic is permitted as an output, but is not admission.
Return all requested paper/topic IDs exactly once. Probabilities are 0..1. Ground positive
scope and topic judgments in short consecutive SOURCE quotes (5-25 words, or 8-80 CJK
characters). Never translate quotes. Do not manufacture missing evidence. No image, video,
medical or domain keyword bans: relevant multimodal evidence can pass. Interpretations and
historical papers are advisory, never additional binding constraints. Keep reasons concise.
"""
ADJUDICATE_V2 = (
    INSTRUCTIONS_V2
    + """
This is the final bounded adjudication. Resolve uncertainty using the available snippet.
Return boolean include decisions per topic, not probabilities. Unresolved scope remains
uncertain. A partial contribution is sufficient; do not require the paper to answer all axes.
"""
)
INSTRUCTIONS_V3 = (
    INSTRUCTIONS_V2
    + """
Partiality applies to ANSWER DIMENSIONS, never permission to change the research object/task.
Explicitly set object_task_match FIRST: pass only when evidence concerns the original task
and its object, fail when a different task/object is clear, uncertain when unspecified.
Quote a short exact question_anchor from the ORIGINAL QUESTION naming the supported task.
For language-model retrieval evaluation, relevant retrieval metric definitions can pass
without length sweeps. But evaluating only efficient transformer runtime or image
segmentation/classification as input size grows is NOT support for retrieval evaluation:
same architecture or length variable alone cannot bridge different tasks. This distinction
is about the task, not modality: actual image/text retrieval by multimodal language models
can match. A generic topic such as efficient transformers is never scope authority.
Set scope pass only if object_task_match is pass AND one necessary aspect is evidenced.
"""
)
ADJUDICATE_V3 = (
    INSTRUCTIONS_V3
    + """
Final bounded adjudication: resolve uncertainties with source evidence and return boolean
include decisions for topics. Missing other answer dimensions does not invalidate a relevant
partial contribution. Missing task applicability does. Never rescue scope by topic fit.
"""
)


class ScopeJudgement(BaseModel):
    """Evidence and reason for original-question scope, independent of topic fit."""

    status: Literal["pass", "fail", "uncertain"]
    reason: str = Field(min_length=1, max_length=600)
    aspect: str = Field(default="", max_length=300)
    evidence: str = Field(default="", max_length=600)


class ScopedPaperScreen(PaperScreen):
    """Existing topic probabilities plus the mandatory original-question gate."""

    scope: ScopeJudgement | None = None  # Missing is uncertain, never a pass.


class ScopedBatchScreen(BaseModel):
    """One or several papers share the same admission schema."""

    papers: list[ScopedPaperScreen]


class ScopedPaperAdjudication(BaseModel):
    """Scope plus final topic decisions; no second probability threshold at adjudication."""

    paper_id: str
    scope: ScopeJudgement | None = None
    include: dict[str, bool] = Field(description="Final inclusion per listed subtopic id")
    reason: str = Field(max_length=600)
    evidence: dict[str, str] = Field(default_factory=dict)


class ScopedBatchAdjudication(BaseModel):
    """Final scope and topic resolution for uncertain papers."""

    papers: list[ScopedPaperAdjudication]


class ScopeJudgementV2(ScopeJudgement):
    """A compact diagnostic; the existing aspect and evidence carry the contribution."""

    reason_code: Literal[
        "supported_aspect",
        "wrong_object",
        "wrong_task",
        "explicit_constraint_conflict",
        "insufficient_evidence",
        "material_ambiguity",
    ]


class ScopedPaperScreenV2(ScopedPaperScreen):
    """Versioned scope schema; old operations keep their original schema."""

    scope: ScopeJudgementV2 | None = None


class ScopedBatchScreenV2(BaseModel):
    """Version two screening response."""

    papers: list[ScopedPaperScreenV2]


class ScopedPaperAdjudicationV2(ScopedPaperAdjudication):
    """Version two final decision."""

    scope: ScopeJudgementV2 | None = None


class ScopedBatchAdjudicationV2(BaseModel):
    """Version two adjudication response."""

    papers: list[ScopedPaperAdjudicationV2]


class ScopeJudgementV3(ScopeJudgementV2):
    """Task applicability is independent of how many answer dimensions a paper supports."""

    object_task_match: Literal["pass", "fail", "uncertain"]
    question_anchor: str = Field(max_length=300)


class ScopedPaperScreenV3(ScopedPaperScreen):
    """Revision three response with explicit original-task applicability."""

    scope: ScopeJudgementV3 | None = None


class ScopedBatchScreenV3(BaseModel):
    """Revision three screen."""

    papers: list[ScopedPaperScreenV3]


class ScopedPaperAdjudicationV3(ScopedPaperAdjudication):
    """Revision three adjudication."""

    scope: ScopeJudgementV3 | None = None


class ScopedBatchAdjudicationV3(BaseModel):
    """Revision three final response."""

    papers: list[ScopedPaperAdjudicationV3]


def evidence_matches(harness: "Harness", evidence: str, paper: Paper) -> bool:
    """Preserve legacy quotes; v2 also accepts literal CJK spans without deleting CJK."""
    saved = pin_policy(harness.state)
    if saved["schema_version"] == "2" and saved.get("evidence_policy") != "unicode-v1":
        return quotes(evidence, paper)

    def normal(s: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", s).casefold().split())

    quote, source = normal(evidence), normal(paper.title + " " + paper.snippet)
    if re.search(r"[\u3400-\u9fff]", quote):
        return len(re.findall(r"[\u3400-\u9fff]", quote)) >= 8 and quote in source
    return quotes(evidence, paper)


def pin_policy(state: RunState) -> dict:
    """Freeze prompts before screening, so an installed prompt update cannot alter a retry."""
    if not state.scope_policy_snapshot:
        newer = state.scope_revision in {"v2", "v3"}
        third = state.scope_revision == "v3"
        instructions = INSTRUCTIONS_V3 if third else INSTRUCTIONS_V2 if newer else INSTRUCTIONS
        adjudicate = ADJUDICATE_V3 if third else ADJUDICATE_V2 if newer else ADJUDICATE
        state.scope_policy_snapshot = {
            "policy": "original-question-v2.1"
            if third
            else "original-question-v2"
            if newer
            else POLICY,
            "instructions": instructions,
            "adjudicate": adjudicate,
            "schema_version": "4" if third else "3" if newer else "2",
            "content_hash": digest(canonical([instructions, adjudicate])),
        }
        if state.scope_revision == "v1.3":
            state.scope_policy_snapshot.update(
                policy="original-question-v1.3", evidence_policy="unicode-v1"
            )
    saved = state.scope_policy_snapshot
    if (saved.get("policy") == "original-question-v1.3") != (
        saved.get("evidence_policy") == "unicode-v1"
    ):
        raise ProviderError("Saved evidence policy is corrupt or unsupported")
    if saved.get("schema_version") not in {"2", "3", "4"} or saved.get("content_hash") != digest(
        canonical([saved.get("instructions"), saved.get("adjudicate")])
    ):
        raise ProviderError("Saved scope policy snapshot is corrupt or unsupported")
    return saved


def unique_screens(result: ScopedBatchScreen | ScopedBatchAdjudication) -> dict:
    """Duplicate IDs are ambiguous; neither first nor last wins."""
    ids = [s.paper_id for s in result.papers]
    return {s.paper_id: s for s in result.papers if ids.count(s.paper_id) == 1}


def checked_scope(
    screen: ScopedPaperScreen | None,
    paper: Paper,
    matcher: Callable[[str, Paper], bool] = quotes,
    question: str = "",
) -> ScopeJudgement:
    """Missing, ambiguous and ungrounded scope passes become uncertain."""
    value = screen.scope if screen else None
    if value is None:
        return ScopeJudgement(status="uncertain", reason="Missing or duplicate scope result")
    if isinstance(value, ScopeJudgementV3) and value.status == "pass":
        if value.object_task_match != "pass":
            return value.model_copy(
                update={
                    "status": value.object_task_match,
                    "reason": "Original object/task applicability is not established",
                }
            )
        if not value.question_anchor.strip() or value.question_anchor not in question:
            return value.model_copy(
                update={"status": "uncertain", "reason": "Missing original-question anchor"}
            )
    if value.status == "pass" and (not value.aspect.strip() or not matcher(value.evidence, paper)):
        return value.model_copy(
            update={
                "status": "uncertain",
                "reason": "Scope pass lacks a source quote or original-question aspect",
            }
        )
    return value


def binding(harness: "Harness", paper: Paper) -> dict:
    """Bind acceptance to the original question, explicit constraints, evidence and policy."""
    return {
        "policy": pin_policy(harness.state)["policy"],
        "question_hash": digest(harness.config.question),
        "constraints_hash": digest(
            canonical(
                [harness.config.constraints, harness.config.year_max, harness.config.categories]
            )
        ),
        "paper_hash": digest(canonical([paper.title, paper.year, paper.snippet])),
        "source_version": harness.state.source_version,
    }


def scope_passes(harness: "Harness", paper: Paper) -> bool:
    """Validate a stored pass against current frozen task and evidence identity."""
    value = harness.state.scope_results.get(paper.arxiv_id, {})
    return (
        all(value.get(k) == v for k, v in binding(harness, paper).items())
        and value.get("status") == "pass"
        and bool(value.get("aspect", "").strip())
        and evidence_matches(harness, value.get("evidence", ""), paper)
        and (
            pin_policy(harness.state)["schema_version"] != "4"
            or (
                value.get("object_task_match") == "pass"
                and bool(value.get("question_anchor", "").strip())
                and value["question_anchor"] in harness.config.question
            )
        )
    )


async def screen(harness: "Harness", items: list[tuple[Paper, list[Subtopic]]]) -> None:
    """One screen and at most one adjudication per batch, under ordinary operation budgets."""
    state = harness.state
    if not items:
        return
    policy = pin_policy(state)
    newer = policy["schema_version"] != "2"
    third = policy["schema_version"] == "4"
    paper_schema = (
        ScopedPaperScreenV3 if third else ScopedPaperScreenV2 if newer else ScopedPaperScreen
    )
    screen_schema = (
        ScopedBatchScreenV3 if third else ScopedBatchScreenV2 if newer else ScopedBatchScreen
    )
    adjudication_schema = (
        ScopedBatchAdjudicationV3
        if third
        else ScopedBatchAdjudicationV2
        if newer
        else ScopedBatchAdjudication
    )

    def matches(quote: str, paper: Paper) -> bool:
        return evidence_matches(harness, quote, paper)

    harness.save()
    topics = list({t.id: t for _, ts in items for t in ts}.values())
    papers = [p for p, _ in items]
    refs = [harness.snippet_ref(p) for p in papers]
    operation = canonical(
        [[p.arxiv_id, binding(harness, p), [t.id for t in ts]] for p, ts in items]
    )
    given = {}
    if harness.llm:
        result = await harness.ask_for("relevance", "scope_screen:" + operation, refs=refs)(
            policy["instructions"],
            batch_view(harness.config.question, topics, papers),
            screen_schema,
        )
        given = unique_screens(result)
    pending = []
    for paper, ts in items:
        found = given.get(paper.arxiv_id)
        scope = checked_scope(found, paper, matches, harness.config.question)
        if scope.status == "uncertain" or (
            scope.status == "pass"
            and found
            and any(
                (
                    route(found.probabilities.get(t.id, 0), harness.config) == "adjudicate"
                    or (
                        found.probabilities.get(t.id, 0) >= harness.config.accept_threshold
                        and not matches(found.evidence.get(t.id, ""), paper)
                    )
                )
                for t in ts
            )
        ):
            pending.append(paper)
    adjudicated = set()
    resolution_key = harness.key("scope_resolution:" + operation)
    if (
        pending
        and harness.llm
        and (
            resolution_key in state.scope_adjudication_steps
            or state.scope_adjudications < harness.config.max_scope_adjudications
        )
    ):

        async def adjudicate() -> dict:
            # Count once at the durable operation boundary, including failed attempts.
            if resolution_key not in state.scope_adjudication_steps:
                state.scope_adjudications += 1
                state.scope_adjudication_steps.append(resolution_key)
                harness.save()
            full = batch_view(harness.config.question, topics, pending)
            full += "\nFull available snippets:\n" + canonical(
                {p.arxiv_id: p.snippet for p in pending}
            )
            full += f"\nAcceptance threshold: {harness.config.accept_threshold}"
            result = await harness.ask_for("relevance", "scope_adjudicate:" + operation, refs=refs)(
                policy["adjudicate"], full, adjudication_schema
            )
            return result.model_dump(mode="json")

        result = await harness.operation("scope_resolution:" + operation, adjudicate)
        resolved = unique_screens(adjudication_schema.model_validate(result))
        for p in pending:
            final = resolved.get(p.arxiv_id)
            first = given.get(p.arxiv_id)
            if final:
                probabilities = {tid: float(include) for tid, include in final.include.items()}
                evidence = dict(final.evidence)
                # A topic already resolved by the first screen need not be re-decided.
                # Scope remains independently checked for every final acceptance.
                if first:
                    for tid, probability in first.probabilities.items():
                        if route(probability, harness.config) != "adjudicate" and (
                            probability < harness.config.accept_threshold
                            or matches(first.evidence.get(tid, ""), p)
                        ):
                            probabilities[tid] = probability
                            evidence[tid] = first.evidence.get(tid, "")
                given[p.arxiv_id] = paper_schema(
                    paper_id=p.arxiv_id,
                    scope=final.scope,
                    probabilities=probabilities,
                    evidence=evidence,
                    reason=final.reason,
                )
            else:
                given[p.arxiv_id] = None
            adjudicated.add(p.arxiv_id)
    for paper, ts in items:
        found = given.get(paper.arxiv_id)
        scope = checked_scope(found, paper, matches, harness.config.question)
        state.scope_results[paper.arxiv_id] = {
            **scope.model_dump(),
            **binding(harness, paper),
            "adjudicated": paper.arxiv_id in adjudicated,
            "resolution": "offline_no_scope_model"
            if not harness.llm
            else "unresolved_budget_or_evidence"
            if scope.status == "uncertain"
            else "resolved",
        }
        for topic in ts:
            probability = min(1.0, max(0.0, found.probabilities.get(topic.id, 0))) if found else 0.0
            evidence = found.evidence.get(topic.id, "") if found else ""
            include = (
                scope.status == "pass"
                and probability >= harness.config.accept_threshold
                and matches(evidence, paper)
            )
            verdict = Verdict(
                arxiv_id=paper.arxiv_id,
                probability=probability,
                route="accept" if include else "reject",
                decided_by=policy["policy"],
            )
            reason = found.reason if found else "No unique paper result"
            harness.record(topic, paper, verdict, include, reason, evidence)
            seen = state.seen_by_subtopic.setdefault(topic.id, [])
            if paper.arxiv_id not in seen:
                seen.append(paper.arxiv_id)
                topic.retrieved += 1
        admitted = any(
            state.decisions.get(canonical([t.id, paper.arxiv_id]), {}).get("include") for t in ts
        )
        high_score = found and any(
            found.probabilities.get(t.id, 0) >= harness.config.accept_threshold for t in ts
        )
        state.screening_diagnostics[paper.arxiv_id] = {
            "scope_status": scope.status,
            "reason_code": getattr(scope, "reason_code", "not_supplied_by_v1_schema"),
            "scope_pass_without_topic": scope.status == "pass" and not admitted,
            "nonadmission_cause": "admitted"
            if admitted
            else "scope_" + scope.status
            if scope.status != "pass"
            else "ungrounded_topic_evidence"
            if high_score
            else "no_supported_topic",
            "admitted": admitted,
            "topic_ids": [t.id for t in ts],
            "resolution": state.scope_results[paper.arxiv_id]["resolution"],
        }
    harness.save()
