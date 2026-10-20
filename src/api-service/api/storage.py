"""Transactional run checkpoints, leases, evidence, artifacts and scoped memory.

Separate tables deliberately do not belong to the processor's replaceable library tables.
SQLAlchemy Core supports SQLite locally and the existing PostgreSQL deployment.
"""

import time
from datetime import UTC, datetime

from sqlalchemy import JSON, Column, Float, MetaData, String, Table, create_engine, select
from sqlalchemy.pool import StaticPool

from api.harness.contracts import EvidenceRef, RunState
from api.memory import Memory, canonical, digest

metadata = MetaData()
runs = Table(
    "review_runs",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("state", JSON, nullable=False),
    Column("owner", String(64)),
    Column("lease", Float, default=0),
    Column("created", Float, nullable=False),
)
artifacts = Table(
    "review_artifacts",
    metadata,
    Column("id", String(256), primary_key=True),
    Column("value", JSON, nullable=False),
)
memories = Table(
    "project_memories",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("project", String(128), index=True),
    Column("value", JSON, nullable=False),
)
sources = Table(
    "review_sources",
    metadata,
    Column("id", String(64), primary_key=True),
    Column("paper", String(64), index=True),
    Column("value", JSON, nullable=False),
)


class Storage:
    """Small synchronous transactions; never hold a transaction across an API await."""

    def __init__(self, url: str = "sqlite://") -> None:
        """Create only additive tables, without touching the paper corpus."""
        options = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            options["connect_args"] = {"check_same_thread": False, "timeout": 30}
            if url in {"sqlite://", "sqlite:///:memory:"}:
                options["poolclass"] = StaticPool
        self.engine = create_engine(url, **options)
        metadata.create_all(self.engine)

    def create(self, state: RunState) -> None:
        """Insert a new run; a duplicate identity is an error."""
        with self.engine.begin() as db:
            db.execute(
                runs.insert().values(
                    id=state.run_id,
                    state=state.model_dump(mode="json"),
                    owner=None,
                    lease=0,
                    created=time.time(),
                )
            )

    def get(self, run_id: str) -> RunState | None:
        """Load a checkpoint independent of process memory."""
        with self.engine.connect() as db:
            value = db.scalar(select(runs.c.state).where(runs.c.id == run_id))
        return RunState.model_validate(value) if value else None

    def all(self) -> list[RunState]:
        """Newest run first, preserving historical runs."""
        with self.engine.connect() as db:
            return [
                RunState.model_validate(v)
                for v in db.scalars(select(runs.c.state).order_by(runs.c.created.desc()))
            ]

    def acquire(self, run_id: str, owner: str, expected_version: int | None = None) -> bool:
        """Atomic lease acquisition prevents concurrent resume across processes."""
        with self.engine.begin() as db:
            query = runs.update().where(
                runs.c.id == run_id, (runs.c.owner.is_(None)) | (runs.c.lease < time.time())
            )
            if expected_version is not None:
                query = query.where(runs.c.state["state_version"].as_integer() == expected_version)
            return db.execute(query.values(owner=owner, lease=time.time() + 90)).rowcount == 1

    def heartbeat(self, run_id: str, owner: str) -> bool:
        """Renew only a lease still owned by this worker."""
        with self.engine.begin() as db:
            return (
                db.execute(
                    runs.update()
                    .where(runs.c.id == run_id, runs.c.owner == owner, runs.c.lease >= time.time())
                    .values(lease=time.time() + 90)
                ).rowcount
                == 1
            )

    def save(
        self, state: RunState, owner: str | None = None, result: tuple[str, object] | None = None
    ) -> None:
        """Checkpoint and optional completed-step result commit in one transaction."""
        next_version = state.state_version + 1
        checkpoint = state.model_dump(mode="json")
        checkpoint["state_version"] = next_version
        with self.engine.begin() as db:
            query = runs.update().where(runs.c.id == state.run_id)
            if owner:
                query = query.where(runs.c.owner == owner, runs.c.lease >= time.time())
            if db.execute(query.values(state=checkpoint)).rowcount != 1:
                raise RuntimeError("Run lease lost; refusing stale checkpoint")
            if result:
                key, value = result
                if db.scalar(select(artifacts.c.id).where(artifacts.c.id == key)) is None:
                    db.execute(artifacts.insert().values(id=key, value=value))
        state.state_version = next_version

    def release(self, run_id: str, owner: str) -> None:
        """Release only the worker's own lease."""
        with self.engine.begin() as db:
            db.execute(
                runs.update()
                .where(runs.c.id == run_id, runs.c.owner == owner)
                .values(owner=None, lease=0)
            )

    def recover_expired(self) -> None:
        """Expose abandoned work after the lease expires; never steal a live worker."""
        for state in self.all():
            if state.status not in {"running", "queued"}:
                continue
            owner = "recovery-" + state.run_id
            if not self.acquire(state.run_id, owner, state.state_version):
                continue
            state.status = "interrupted"
            state.error = "Worker stopped. Saved steps are reused; unfinished requests may repeat."
            self.save(state, owner)
            self.release(state.run_id, owner)

    def put_artifact(self, key: str, value: object) -> str:
        """Store bulky material once, referenced by event/context IDs."""
        with self.engine.begin() as db:
            if db.scalar(select(artifacts.c.id).where(artifacts.c.id == key)) is None:
                db.execute(artifacts.insert().values(id=key, value=value))
        return key

    def artifact(self, key: str) -> object:
        """Read a stored tool result, context bundle or completed operation."""
        with self.engine.connect() as db:
            return db.scalar(select(artifacts.c.value).where(artifacts.c.id == key))

    def put_source(self, ref: EvidenceRef, text: str) -> None:
        """Retain source versions; only canonical sources can supersede earlier evidence.

        Retrieved snippets are parallel query-dependent views, not revisions of a paper.
        Comparing their hashes would incorrectly stale another project's memory merely
        because graph/keyword retrieval selected a different chunk of the same paper.
        """
        if digest(text) != ref.content_hash:
            raise ValueError("Evidence hash mismatch")
        with self.engine.begin() as db:
            if db.scalar(select(sources.c.id).where(sources.c.id == ref.evidence_id)) is None:
                db.execute(
                    sources.insert().values(
                        id=ref.evidence_id,
                        paper=ref.paper_id,
                        value={"ref": ref.model_dump(), "text": text},
                    )
                )
            if ref.source_type not in {"abstract", "library_entry"}:
                return
            for row in db.execute(select(memories)).mappings():
                m = Memory.model_validate(row["value"])
                if m.status == "active" and any(
                    r.paper_id == ref.paper_id
                    and r.source_type == ref.source_type
                    and r.content_hash != ref.content_hash
                    for r in m.evidence_refs
                ):
                    m.status = "stale"
                    m.updated_at = datetime.now(UTC)
                    db.execute(
                        memories.update()
                        .where(memories.c.id == m.memory_id)
                        .values(value=m.model_dump(mode="json"))
                    )

    def source(self, evidence_id: str) -> dict | None:
        """Load original text and its provenance."""
        with self.engine.connect() as db:
            return db.scalar(select(sources.c.value).where(sources.c.id == evidence_id))

    def list_memories(self, project: str) -> list[Memory]:
        """Project boundary is enforced before context selection."""
        with self.engine.connect() as db:
            return [
                Memory.model_validate(v)
                for v in db.scalars(
                    select(memories.c.value)
                    .where(memories.c.project == project)
                    .order_by(memories.c.id)
                )
            ]

    def write_memory(self, candidate: Memory) -> Memory:
        """Validate, scope, deduplicate, supersede constraints and retain conflicts."""
        candidate = Memory.model_validate(candidate.model_dump())
        for ref in candidate.evidence_refs:
            source = self.source(ref.evidence_id)
            if not source or source["ref"] != ref.model_dump():
                raise ValueError("Evidence reference is missing or does not match stored source")
        if candidate.origin_run_id:
            run = self.get(candidate.origin_run_id)
            if not run or run.project_id != candidate.project_id:
                raise ValueError("Origin run belongs to another project or is missing")
        if candidate.memory_type == "procedure":
            run = self.get(candidate.origin_run_id) if candidate.origin_run_id else None
            if not run or candidate.scope["event_id"] not in {
                digest(canonical(e.model_dump(mode="json"))) for e in run.events
            }:
                raise ValueError("Procedure must reference a real event in its origin run")
        with self.engine.begin() as db:
            if self.engine.dialect.name == "sqlite":
                db.exec_driver_sql("BEGIN IMMEDIATE")
            # Serialize writers within a project using its run rows on PostgreSQL.
            if self.engine.dialect.name == "postgresql":
                db.exec_driver_sql(
                    "SELECT pg_advisory_xact_lock(%s)",
                    (int(digest(candidate.project_id)[:15], 16),),
                )
            old = [
                Memory.model_validate(v)
                for v in db.scalars(
                    select(memories.c.value).where(memories.c.project == candidate.project_id)
                )
            ]
            if candidate.supersedes and not any(
                m.memory_id == candidate.supersedes
                and m.scope == candidate.scope
                and m.memory_type == candidate.memory_type
                for m in old
            ):
                raise ValueError(
                    "Superseded memory must belong to the same project, type and scope"
                )
            for m in old:
                if m.memory_type != candidate.memory_type:
                    continue
                same_scope = m.scope == candidate.scope
                if (
                    same_scope
                    and m.content == candidate.content
                    and m.evidence_refs == candidate.evidence_refs
                    and m.source_version == candidate.source_version
                    and m.status != "superseded"
                    and not candidate.supersedes
                ):
                    # Automatic re-extraction must not resurrect an explicitly revoked item.
                    return m
                if m.status != "active":
                    continue
                if same_scope and (
                    candidate.memory_type == "constraint"
                    or (candidate.memory_type != "finding" and candidate.supersedes == m.memory_id)
                ):
                    m.status = "superseded"
                    candidate.supersedes = m.memory_id
                elif (
                    candidate.memory_type == "finding"
                    and same_scope
                    and m.content != candidate.content
                ):
                    m.verification_status = candidate.verification_status = "unresolved"
                else:
                    continue
                m.updated_at = datetime.now(UTC)
                db.execute(
                    memories.update()
                    .where(memories.c.id == m.memory_id)
                    .values(value=m.model_dump(mode="json"))
                )
            db.execute(
                memories.insert().values(
                    id=candidate.memory_id,
                    project=candidate.project_id,
                    value=candidate.model_dump(mode="json"),
                )
            )
        return candidate

    def revoke(self, project: str, memory_id: str, status: str = "revoked") -> Memory:
        """Explicit invalidation, preserving history."""
        if status not in {"revoked", "stale"}:
            raise ValueError("Only revoked/stale are accepted")
        m = next((m for m in self.list_memories(project) if m.memory_id == memory_id), None)
        if m is None:
            raise KeyError(memory_id)
        m.status = status
        m.updated_at = datetime.now(UTC)
        with self.engine.begin() as db:
            db.execute(
                memories.update()
                .where(memories.c.id == memory_id)
                .values(value=m.model_dump(mode="json"))
            )
        return m
