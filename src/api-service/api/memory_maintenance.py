"""Bounded, durable post-run distillation and conservative consolidation proposals."""

import logging
import time
import uuid
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Connection, select

from api.harness.context import BOUNDARY, estimate_tokens
from api.harness.contracts import RunState
from api.harness.llm import StructuredLLM, attempt_observer, output_token_limit, schema_instructions
from api.memory import Memory, canonical, digest
from api.memory_store import jobs, memories, sources

if TYPE_CHECKING:
    from api.storage import Storage

log = logging.getLogger(__name__)


class Proposal(BaseModel):
    """A suggestion, never authority to verify facts or change user constraints."""

    model_config = ConfigDict(extra="forbid")
    action: Literal["add", "update", "archive", "no-op", "relate"]
    kind: Literal["finding", "question", "procedure"] = "finding"
    content: str = Field(default="", max_length=1500)
    evidence_id: str = ""
    quote: str = ""
    event_id: str = ""
    target_id: str = ""
    other_id: str = ""
    relation: Literal["duplicate", "paraphrase", "complementary", "contradiction", "uncertain"] = (
        "uncertain"
    )


class Proposals(BaseModel):
    """Strictly bounded maintenance output."""

    model_config = ConfigDict(extra="forbid")
    proposals: list[Proposal] = Field(default_factory=list, max_length=8)


INSTRUCTIONS = (
    BOUNDARY
    + """
Propose reusable project knowledge from the supplied ORIGINAL abstracts and observed events.
Every finding needs an evidence_id from sources and an exact supporting quote.
Open questions need an event_id from events OR an evidence_id and exact quote from sources.
Claims remain unverified. Never invent IDs or use IDs missing from the input.
Extract atomic, question-independent paper descriptions; never generalize screening decisions.
Open questions must be labeled question. Procedures require a real observed event_id and
must retain their conditions; a failed query is not a permanent exclusion. No user constraints.
Compare existing claims before adding: distinguish duplicate, paraphrase, complementary,
contradiction and uncertain. Different datasets/settings/metrics do not establish contradiction.
Do not revive archived, revoked, unsupported or stale claims. Maximum eight proposals.
Prefer no-op when support or a relation is uncertain. Do not request archive merely for low use.
"""
)


def _save_job(db: Connection, key: str, value: dict) -> None:
    db.execute(jobs.update().where(jobs.c.id == key).values(value=value))


def inspect_jobs(storage: "Storage", project: str) -> list[dict]:
    """Return only this project's maintenance jobs."""
    with storage.engine.connect() as db:
        return list(db.scalars(select(jobs.c.value).where(jobs.c.project == project)))


def _maintenance_input(state: RunState, db: Connection, llm: StructuredLLM | None) -> dict:
    """Prefer original sources over optional prior-memory inventory within the budget."""
    originals = {
        r.evidence_id: db.scalar(select(sources.c.value).where(sources.c.id == r.evidence_id))
        for c in state.cards
        for r in c.evidence_refs
        if r.source_type == "abstract"
    }
    observed = [
        {
            "event_id": digest(canonical(e.model_dump(mode="json"))),
            "event": e.model_dump(mode="json"),
        }
        for e in state.events
        if e.kind in {"search", "round", "stop", "lead"}
    ]
    existing = list(
        db.scalars(select(memories.c.value).where(memories.c.project == state.project_id))
    )
    blocked = {
        r["evidence_id"]
        for value in existing
        if value.get("status") in {"revoked", "archived", "stale"}
        or value.get("verification_status") == "unsupported"
        for r in value.get("dependency_refs") or value.get("evidence_refs", [])
    }
    payload = {
        "sources": [v for k, v in originals.items() if k not in blocked and v is not None][:8],
        "events": observed[-10:],
        "existing": [
            {
                key: value.get(key)
                for key in (
                    "memory_id",
                    "memory_type",
                    "content",
                    "scope",
                    "status",
                    "verification_status",
                    "quote",
                )
            }
            for value in existing[:40]
        ],
    }
    # Remove whole maintenance sources to fit; research evidence stays intact.
    limit = max(
        0,
        min(
            16000,
            state.config.maintenance_token_budget - getattr(llm, "output_tokens", 2048) - 128,
        ),
    )
    for field in ("existing", "sources", "events"):
        while (
            payload[field]
            and estimate_tokens(INSTRUCTIONS + schema_instructions(Proposals) + canonical(payload))
            > limit
        ):
            payload[field].pop()
    return payload


async def maintain(state: RunState, storage: "Storage", llm: StructuredLLM | None) -> dict:
    """A separately budgeted leased job; failure cannot change a completed research run."""
    key = "distill:" + state.run_id + ":v1"
    owner = uuid.uuid4().hex
    with storage.memory_transaction() as db:
        job = db.scalar(select(jobs.c.value).where(jobs.c.id == key))
        if job and (job["status"] == "done" or job.get("lease", 0) > time.time()):
            return job
        if job is None:
            payload = _maintenance_input(state, db, llm)
            job = {
                "id": key,
                "project_id": state.project_id,
                "run_id": state.run_id,
                "status": "pending",
                "input": payload,
                "input_hash": digest(canonical(payload)),
                "prompt_version": "distill-v2",
                "model": llm.name if llm else None,
                "base_revision": storage._revision(db, state.project_id),
                "attempts": 0,
                "estimated_tokens_reserved": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "max_calls": state.config.maintenance_max_calls,
                "token_budget": state.config.maintenance_token_budget,
                "error": None,
            }
            db.execute(jobs.insert().values(id=key, project=state.project_id, value=job))
        if job.get("needs_regeneration"):
            job.setdefault("proposal_history", []).append(
                {
                    "input_hash": job["input_hash"],
                    "proposals": job.pop("proposals", None),
                    "error": job.get("error"),
                    "base_revision": job["base_revision"],
                }
            )
            job["input"] = _maintenance_input(state, db, llm)
            job["input_hash"] = digest(canonical(job["input"]))
            job["base_revision"] = storage._revision(db, state.project_id)
            job["needs_regeneration"] = False
        job.update(status="running", owner=owner, lease=time.time() + 300)
        _save_job(db, key, job)

    def save() -> None:
        with storage.memory_transaction() as db:
            current = db.scalar(select(jobs.c.value).where(jobs.c.id == key))
            if current.get("owner") != owner or current.get("lease", 0) < time.time():
                raise ValueError("Maintenance lease lost")
            _save_job(db, key, job)

    def observe(event: dict) -> None:
        if event["event"] == "started":
            reserve = estimate_tokens(
                INSTRUCTIONS + schema_instructions(Proposals) + canonical(job["input"])
            ) + getattr(llm, "output_tokens", 2048)
            if (
                job["attempts"] >= job["max_calls"]
                or job["estimated_tokens_reserved"] + reserve > job["token_budget"]
            ):
                raise ValueError("Maintenance budget exhausted")
            job["attempts"] += 1
            job["estimated_tokens_reserved"] += reserve
            job["lease"] = time.time() + 300
            save()
        else:
            usage = event.get("usage", {})
            job["input_tokens"] += usage.get("prompt_tokens", 0)
            job["output_tokens"] += usage.get("completion_tokens", 0)
            save()

    try:
        if not llm:
            job.update(status="skipped", error="No model configured", lease=0)
            save()
            return job
        if "proposals" not in job:
            if job["attempts"] >= job["max_calls"]:
                raise ValueError("Maintenance call budget exhausted")
            # Provider adapters count each actual attempt, including retries, via the observer.
            token = attempt_observer.set(observe)
            output_limit = output_token_limit.set(getattr(llm, "output_tokens", 2048))
            try:
                draft = await llm.parse(INSTRUCTIONS, canonical(job["input"]), Proposals)
            finally:
                attempt_observer.reset(token)
                output_token_limit.reset(output_limit)
            job["proposals"] = draft.model_dump(mode="json")
            save()  # Proposal generation survives a crash before transactional application.
        proposals = Proposals.model_validate(job["proposals"])
        with storage.memory_transaction() as db:
            current = db.scalar(select(jobs.c.value).where(jobs.c.id == key))
            if current.get("owner") != owner or current.get("lease", 0) < time.time():
                raise ValueError("Maintenance lease lost")
            if storage._revision(db, state.project_id) != job["base_revision"]:
                raise ValueError(
                    "Project changed during proposal generation; proposals need review"
                )
            applied = []
            available = {s["ref"]["evidence_id"]: s for s in job["input"]["sources"]}
            event_ids = {e["event_id"] for e in job["input"]["events"]}
            for proposal in proposals.proposals:
                if proposal.action == "no-op":
                    continue
                old_values = list(
                    db.scalars(
                        select(memories.c.value).where(memories.c.project == state.project_id)
                    )
                )
                by_id = {v["memory_id"]: Memory.model_validate(v) for v in old_values}
                target = by_id.get(proposal.target_id)
                if proposal.action in {"archive", "relate"}:
                    other = by_id.get(proposal.other_id)
                    if (
                        not target
                        or not other
                        or target.memory_type != "finding"
                        or other.memory_type != "finding"
                        or target.status != "active"
                        or other.status != "active"
                        or target.memory_id == other.memory_id
                        or target.verification_status == "unsupported"
                        or other.verification_status == "unsupported"
                    ):
                        raise ValueError(
                            "Consolidation requires two active findings in this project"
                        )
                    if not storage._valid(db, target) or not storage._valid(db, other):
                        raise ValueError("Consolidation evidence changed")
                    storage._event(
                        db,
                        state.project_id,
                        "relation_proposed",
                        {
                            "run_id": state.run_id,
                            "job_id": key,
                            "left": target.memory_id,
                            "right": other.memory_id,
                            "relation": proposal.relation,
                            "evidence_ids": sorted(
                                {r.evidence_id for m in (target, other) for r in m.evidence_refs}
                            ),
                            "verification_status": "unverified",
                        },
                    )
                    if proposal.relation == "contradiction":
                        for left, right in ((target, other), (other, target)):
                            storage._persist(
                                db,
                                left.model_copy(
                                    update={
                                        "verification_status": "unresolved",
                                        "conflict_ids": sorted(
                                            set(left.conflict_ids + [right.memory_id])
                                        ),
                                    }
                                ),
                                "disagreement",
                                left,
                            )
                    elif proposal.action == "archive":
                        # Model wording alone cannot authorize destructive semantic merging.
                        if (
                            target.scope != other.scope
                            or target.dependency_refs != other.dependency_refs
                            or not (
                                target.content == other.content
                                or proposal.relation == "paraphrase"
                                and target.quote
                                and target.quote == other.quote
                            )
                        ):
                            raise ValueError(
                                "Automatic archive requires duplicate content "
                                "or identical quoted support and scope"
                            )
                        merged_refs = list(
                            {
                                r.evidence_id: r for r in other.evidence_refs + target.evidence_refs
                            }.values()
                        )
                        storage._persist(
                            db,
                            other.model_copy(update={"evidence_refs": merged_refs}),
                            "consolidated",
                            other,
                        )
                        storage._persist(
                            db,
                            target.model_copy(update={"status": "archived"}),
                            "duplicate_archived",
                            target,
                        )
                    applied.append({"action": proposal.action, "relation": proposal.relation})
                    continue
                if proposal.action == "update" and (
                    not target
                    or target.source_kind == "user"
                    or target.status != "active"
                    or target.verification_status == "unsupported"
                ):
                    raise ValueError("Cannot update this target")
                source = available.get(proposal.evidence_id)
                if proposal.kind == "finding":
                    if not source or not proposal.quote or proposal.quote not in source["text"]:
                        raise ValueError("Finding requires original supporting quote")
                    from api.harness.contracts import EvidenceRef

                    ref = EvidenceRef.model_validate(source["ref"])
                    scope = {"paper_id": ref.paper_id}
                    if target:
                        scope = target.scope
                    memory = Memory(
                        project_id=state.project_id,
                        origin_run_id=state.run_id,
                        origin_step_id=key,
                        schema_version=2,
                        memory_type="finding",
                        scope_kind="paper",
                        scope=scope,
                        content=proposal.content,
                        quote=proposal.quote,
                        evidence_refs=[ref],
                        dependency_refs=[ref],
                        source_kind="model_summary",
                        year=next(
                            (c.year for c in state.cards if c.arxiv_id == ref.paper_id), None
                        ),
                        claim_key=digest(
                            canonical([ref.paper_id, ref.content_hash, proposal.quote])
                        ),
                        source_version=state.source_version,
                    )
                else:
                    question_source = (
                        proposal.kind == "question"
                        and source
                        and proposal.quote
                        and proposal.quote in source["text"]
                    )
                    if proposal.event_id not in event_ids and not question_source:
                        raise ValueError("Question/procedure requires observed evidence or event")
                    memory = Memory(
                        project_id=state.project_id,
                        origin_run_id=state.run_id,
                        origin_step_id=key,
                        schema_version=2,
                        memory_type=proposal.kind,
                        scope_kind="question",
                        scope={
                            "question_hash": digest(state.config.question),
                            "event_id": proposal.event_id,
                        },
                        content=proposal.content,
                        evidence_refs=[source["ref"]] if question_source else [],
                        dependency_refs=[source["ref"]] if question_source else [],
                        source_kind="model_inference",
                        source_version=state.source_version,
                        claim_key=digest(
                            canonical([proposal.kind, proposal.event_id, proposal.content])
                        ),
                    )
                if proposal.action == "add" and target:
                    raise ValueError("Add must not replace an existing target")
                if target:
                    memory.supersedes = target.memory_id
                result = storage._write_memory(
                    db, memory, expected_revision=target.revision if target else None
                )
                applied.append(
                    {
                        "action": proposal.action,
                        "memory_id": result.memory_id,
                        "status": result.status,
                    }
                )
            storage._invalidate_children(db)
            job.update(status="done", applied=applied, lease=0, error=None)
            _save_job(db, key, job)
    except Exception as error:
        job.update(
            status="failed",
            error=f"{type(error).__name__}: {error}",
            lease=0,
            needs_regeneration=isinstance(error, ValueError) and "proposals" in job,
        )
        try:
            save()
        except Exception:
            log.warning("Could not persist maintenance failure after lease/storage loss")
    return job
