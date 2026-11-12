"""Transactional run checkpoints, leases, evidence, artifacts and scoped memory.

Separate tables deliberately do not belong to the processor's replaceable library tables.
SQLAlchemy Core supports SQLite locally and the existing PostgreSQL deployment.
"""

import time

from sqlalchemy import JSON, Column, Float, MetaData, String, Table, create_engine, select
from sqlalchemy.pool import StaticPool

from api.harness.contracts import RunState
from api.memory_store import MemoryStore
from api.memory_store import metadata as memory_metadata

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


class Storage(MemoryStore):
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
        memory_metadata.create_all(self.engine)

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
