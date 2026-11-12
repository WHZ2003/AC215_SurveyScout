"""Additive memory tables and transactional, append-only audit history."""

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import JSON, Column, Connection, Integer, MetaData, String, Table, select

from api.harness.contracts import EvidenceRef
from api.memory import Memory, canonical, digest

metadata = MetaData()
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
projects = Table(
    "memory_projects",
    metadata,
    Column("id", String(128), primary_key=True),
    Column("revision", Integer, nullable=False),
)
versions = Table(
    "memory_revisions",
    metadata,
    Column("id", String(128), primary_key=True),
    Column("project", String(128), index=True),
    Column("memory", String(64), index=True),
    Column("value", JSON, nullable=False),
)
events = Table(
    "memory_events",
    metadata,
    Column("id", String(128), primary_key=True),
    Column("project", String(128), index=True),
    Column("value", JSON, nullable=False),
)
dependencies = Table(
    "memory_dependencies",
    metadata,
    Column("id", String(256), primary_key=True),
    Column("memory", String(64), index=True),
    Column("evidence", String(64), index=True),
)
heads = Table(
    "memory_source_heads",
    metadata,
    Column("id", String(256), primary_key=True),
    Column("value", JSON, nullable=False),
)
jobs = Table(
    "memory_jobs",
    metadata,
    Column("id", String(128), primary_key=True),
    Column("project", String(128), index=True),
    Column("value", JSON, nullable=False),
)


class RevisionConflict(ValueError):  # noqa: N818 - public API compatibility
    """The editable memory changed since the caller read it."""


class MemoryStore:
    """Mixin using Storage.engine; no transaction spans a network request."""

    @contextmanager
    def memory_transaction(self) -> Iterator[Connection]:
        """Serialize short memory mutations on SQLite and PostgreSQL."""
        with self.engine.begin() as db:
            if self.engine.dialect.name == "sqlite":
                db.exec_driver_sql("BEGIN IMMEDIATE")
            elif self.engine.dialect.name == "postgresql":
                db.exec_driver_sql("SELECT pg_advisory_xact_lock(215004)")
            yield db

    def _revision(self, db: Connection, project: str) -> int:
        return db.scalar(select(projects.c.revision).where(projects.c.id == project)) or 0

    def memory_revision(self, project: str) -> int:
        """Return the project invalidation counter; reads never increment it."""
        with self.engine.connect() as db:
            return self._revision(db, project)

    def _event(
        self, db: Connection, project: str, kind: str, payload: dict, key: str | None = None
    ) -> None:
        identity = key or uuid.uuid4().hex
        if db.scalar(select(events.c.id).where(events.c.id == identity)) is None:
            db.execute(
                events.insert().values(
                    id=identity,
                    project=project,
                    value={
                        "event_id": identity,
                        "schema_version": 1,
                        "at": datetime.now(UTC).isoformat(),
                        "kind": kind,
                        **payload,
                    },
                )
            )

    def _persist(
        self, db: Connection, memory: Memory, kind: str, old: Memory | None = None
    ) -> Memory:
        if old:
            old_key = f"{old.memory_id}:{old.revision}"
            if db.scalar(select(versions.c.id).where(versions.c.id == old_key)) is None:
                db.execute(
                    versions.insert().values(
                        id=old_key,
                        project=old.project_id,
                        memory=old.memory_id,
                        value=old.model_dump(mode="json"),
                    )
                )
            memory.revision = old.revision + 1
        memory.updated_at = datetime.now(UTC)
        value = memory.model_dump(mode="json")
        if old:
            db.execute(
                memories.update().where(memories.c.id == memory.memory_id).values(value=value)
            )
        else:
            db.execute(
                memories.insert().values(
                    id=memory.memory_id, project=memory.project_id, value=value
                )
            )
        db.execute(
            versions.insert().values(
                id=f"{memory.memory_id}:{memory.revision}",
                project=memory.project_id,
                memory=memory.memory_id,
                value=value,
            )
        )
        rev = self._revision(db, memory.project_id)
        if rev:
            db.execute(
                projects.update().where(projects.c.id == memory.project_id).values(revision=rev + 1)
            )
        else:
            db.execute(projects.insert().values(id=memory.project_id, revision=1))
        for ref in memory.dependency_refs or memory.evidence_refs:
            key = f"{memory.memory_id}:{ref.evidence_id}"
            if db.scalar(select(dependencies.c.id).where(dependencies.c.id == key)) is None:
                db.execute(
                    dependencies.insert().values(
                        id=key, memory=memory.memory_id, evidence=ref.evidence_id
                    )
                )
        self._event(
            db,
            memory.project_id,
            kind,
            {
                "memory_id": memory.memory_id,
                "memory_revision": memory.revision,
                "project_revision": rev + 1,
                "run_id": memory.origin_run_id,
                "step_id": memory.origin_step_id,
                "evidence_ids": [
                    r.evidence_id for r in memory.dependency_refs or memory.evidence_refs
                ],
            },
        )
        return memory

    def source(self, evidence_id: str) -> dict | None:
        """Read an immutable evidence version."""
        with self.engine.connect() as db:
            return db.scalar(select(sources.c.value).where(sources.c.id == evidence_id))

    def put_source(
        self,
        ref: EvidenceRef,
        text: str,
        *,
        observe: bool = True,
        run_id: str | None = None,
        owner: str | None = None,
    ) -> None:
        """Archive evidence; only explicit live observations advance canonical source heads."""
        if digest(text) != ref.content_hash:
            raise ValueError("Evidence hash mismatch")
        with self.memory_transaction() as db:
            if owner:
                from api.storage import runs

                row = db.execute(
                    select(runs.c.owner, runs.c.lease).where(runs.c.id == run_id)
                ).first()
                if not row or row.owner != owner or row.lease < time.time():
                    raise ValueError("Run lease lost; refusing source observation")
            existing = db.scalar(select(sources.c.value).where(sources.c.id == ref.evidence_id))
            value = {"ref": ref.model_dump(), "text": text}
            if existing and existing != value:
                raise ValueError("Evidence identity collision")
            if not existing:
                db.execute(
                    sources.insert().values(id=ref.evidence_id, paper=ref.paper_id, value=value)
                )
            if not observe or ref.source_type not in {"abstract", "library_entry"}:
                return
            key = f"{ref.paper_id}:{ref.source_type}"
            previous = db.scalar(select(heads.c.value).where(heads.c.id == key))
            if previous:
                db.execute(heads.update().where(heads.c.id == key).values(value=ref.model_dump()))
            else:
                db.execute(heads.insert().values(id=key, value=ref.model_dump()))
            for value in list(db.scalars(select(memories.c.value))):
                old = Memory.model_validate(value)
                if old.status == "active" and any(
                    r.paper_id == ref.paper_id
                    and r.source_type == ref.source_type
                    and r.content_hash != ref.content_hash
                    for r in old.dependency_refs or old.evidence_refs
                ):
                    self._persist(
                        db, old.model_copy(update={"status": "stale"}), "invalidated", old
                    )
            self._invalidate_children(db)

    def _invalidate_children(self, db: Connection) -> None:
        changed = True
        while changed:
            changed = False
            items = [Memory.model_validate(v) for v in db.scalars(select(memories.c.value))]
            invalid = {
                m.memory_id
                for m in items
                if m.status != "active" or m.verification_status == "unsupported"
            }
            for m in items:
                if m.status == "active" and invalid.intersection(m.parent_ids):
                    self._persist(
                        db, m.model_copy(update={"status": "stale"}), "parent_invalidated", m
                    )
                    changed = True

    def list_memories(self, project: str) -> list[Memory]:
        """Filter the project before returning any candidates."""
        with self.engine.connect() as db:
            return [
                Memory.model_validate(v)
                for v in db.scalars(
                    select(memories.c.value)
                    .where(memories.c.project == project)
                    .order_by(memories.c.id)
                )
            ]

    def memory_snapshot(self, project: str) -> tuple[int, list[Memory]]:
        """Return revision and candidates from one serialized read boundary."""
        with self.memory_transaction() as db:
            return self._revision(db, project), [
                Memory.model_validate(v)
                for v in db.scalars(select(memories.c.value).where(memories.c.project == project))
            ]

    def _valid(self, db: Connection, m: Memory) -> bool:
        for ref in m.dependency_refs or m.evidence_refs:
            source = db.scalar(select(sources.c.value).where(sources.c.id == ref.evidence_id))
            if not source or source["ref"] != ref.model_dump():
                return False
            head = db.scalar(
                select(heads.c.value).where(heads.c.id == f"{ref.paper_id}:{ref.source_type}")
            )
            if head and head["content_hash"] != ref.content_hash:
                return False
        for parent in m.parent_ids:
            value = db.scalar(
                select(memories.c.value).where(
                    memories.c.id == parent, memories.c.project == m.project_id
                )
            )
            if (
                not value
                or value["status"] != "active"
                or value["verification_status"] == "unsupported"
            ):
                return False
        return True

    def evidence_valid(self, m: Memory) -> bool:
        """Validate source identities and parent lifecycle, never semantic truth."""
        with self.engine.connect() as db:
            return self._valid(db, m)

    def write_memory(
        self, candidate: Memory, *, expected_revision: int | None = None, owner: str | None = None
    ) -> Memory:
        """Validate and atomically store memory, prior versions, dependencies and audit."""
        with self.memory_transaction() as db:
            return self._write_memory(
                db, candidate, expected_revision=expected_revision, owner=owner
            )

    def _write_memory(
        self,
        db: Connection,
        candidate: Memory,
        *,
        expected_revision: int | None = None,
        owner: str | None = None,
    ) -> Memory:
        from api.storage import runs

        candidate = Memory.model_validate(candidate.model_dump())
        if candidate.origin_run_id:
            row = (
                db.execute(select(runs).where(runs.c.id == candidate.origin_run_id))
                .mappings()
                .first()
            )
            if not row or row["state"]["project_id"] != candidate.project_id:
                raise ValueError("Origin run belongs to another project or is missing")
            if owner and (row["owner"] != owner or row["lease"] < time.time()):
                raise ValueError("Run lease lost; refusing memory mutation")
            if candidate.memory_type == "procedure" and candidate.scope["event_id"] not in {
                digest(canonical(e)) for e in row["state"]["events"]
            }:
                raise ValueError("Procedure must reference a real event in its origin run")
        elif candidate.memory_type == "procedure":
            raise ValueError("Procedure must reference a real event in its origin run")
        for ref in candidate.evidence_refs + candidate.dependency_refs:
            value = db.scalar(select(sources.c.value).where(sources.c.id == ref.evidence_id))
            if not value or value["ref"] != ref.model_dump():
                raise ValueError("Evidence reference is missing or does not match stored source")
        old = [
            Memory.model_validate(v)
            for v in db.scalars(
                select(memories.c.value).where(memories.c.project == candidate.project_id)
            )
        ]
        replaced = next((m for m in old if m.memory_id == candidate.supersedes), None)
        if candidate.supersedes and (
            not replaced
            or replaced.scope != candidate.scope
            or replaced.memory_type != candidate.memory_type
        ):
            raise ValueError("Superseded memory must belong to the same project, type and scope")
        if expected_revision is not None and (
            not replaced or replaced.revision != expected_revision
        ):
            raise RevisionConflict("Memory changed; reload before editing")
        if candidate.scope_kind == "paper":
            if any(
                r.paper_id != candidate.scope["paper_id"] or r.source_kind != "original"
                for r in candidate.dependency_refs
            ):
                raise ValueError("Reusable claims require original evidence from their paper")
            texts = [
                db.scalar(select(sources.c.value).where(sources.c.id == r.evidence_id))["text"]
                for r in candidate.dependency_refs
            ]
            if not any(candidate.quote in text for text in texts):
                raise ValueError("Claim quote is not present in the original evidence")
        for m in old:
            same_scope = m.scope == candidate.scope and m.memory_type == candidate.memory_type
            same_claim = bool(m.claim_key and m.claim_key == candidate.claim_key)
            if not candidate.supersedes and (
                same_claim
                or same_scope
                and m.content == candidate.content
                and m.evidence_refs == candidate.evidence_refs
                and (candidate.schema_version >= 2 or m.source_version == candidate.source_version)
            ):
                return m  # Includes tombstones: extraction cannot resurrect a revoked claim.
            if m.status != "active":
                continue
            if same_scope and (
                candidate.memory_type == "constraint" or candidate.supersedes == m.memory_id
            ):
                self._persist(db, m.model_copy(update={"status": "superseded"}), "replaced", m)
                candidate.supersedes = m.memory_id
            elif (
                same_scope
                and candidate.memory_type == "finding"
                and candidate.schema_version == 1
                and m.content != candidate.content
            ):
                # Preserve legacy records' interpretation; new schemas use explicit relations.
                self._persist(
                    db,
                    m.model_copy(update={"verification_status": "unresolved"}),
                    "legacy_conflict",
                    m,
                )
                candidate.verification_status = "unresolved"
        if candidate.memory_id in {m.memory_id for m in old}:
            raise ValueError("Memory identity already exists")
        if not self._valid(db, candidate):
            raise ValueError("Evidence or parent memory is no longer valid")
        result = self._persist(db, candidate, "created")
        self._invalidate_children(db)
        return result

    def revoke(
        self,
        project: str,
        memory_id: str,
        status: str = "revoked",
        *,
        expected_revision: int | None = None,
    ) -> Memory:
        """Change eligibility without deleting historical content."""
        if status not in {"revoked", "stale", "archived", "unsupported"}:
            raise ValueError("Only revoked/stale/archived/unsupported are accepted")
        with self.memory_transaction() as db:
            value = db.scalar(
                select(memories.c.value).where(
                    memories.c.id == memory_id, memories.c.project == project
                )
            )
            if not value:
                raise KeyError(memory_id)
            old = Memory.model_validate(value)
            if expected_revision is not None and old.revision != expected_revision:
                raise RevisionConflict("Memory changed; reload before editing")
            update = (
                {"verification_status": status} if status == "unsupported" else {"status": status}
            )
            result = self._persist(db, old.model_copy(update=update), status, old)
            self._invalidate_children(db)
            return result

    def memory_history(self, project: str, memory_id: str) -> list[dict]:
        """Read immutable versions within the project boundary."""
        with self.engine.connect() as db:
            return sorted(
                db.scalars(
                    select(versions.c.value).where(
                        versions.c.project == project, versions.c.memory == memory_id
                    )
                ),
                key=lambda v: v["revision"],
            )

    def memory_events(self, project: str) -> list[dict]:
        """Read project audit events in timestamp order."""
        with self.engine.connect() as db:
            return sorted(
                db.scalars(select(events.c.value).where(events.c.project == project)),
                key=lambda v: (v["at"], v["event_id"]),
            )

    def record_selection(
        self, project: str, run_id: str, step: str, context_id: str, bundle: dict
    ) -> None:
        """Audit the exact prompt artifact without changing candidate revision."""
        with self.memory_transaction() as db:
            self._event(
                db,
                project,
                "selected",
                {
                    "run_id": run_id,
                    "step": step,
                    "context_id": context_id,
                    "memory_revisions": bundle.get("memory_revisions", {}),
                    "policy": bundle.get("selection_policy"),
                    "project_revision": bundle.get("memory_revision"),
                },
                key=digest(context_id),
            )
