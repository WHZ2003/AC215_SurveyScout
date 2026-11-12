"""Optional real PostgreSQL checks; use a dedicated disposable database."""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from api.memory import Memory
from api.memory_store import RevisionConflict
from api.storage import Storage

pytestmark = pytest.mark.skipif(
    not os.getenv("ISSUE4_POSTGRES_URL"), reason="Dedicated PostgreSQL URL not configured"
)


@pytest.fixture
def database():
    db = Storage(os.environ["ISSUE4_POSTGRES_URL"])
    yield db, "pg-" + uuid.uuid4().hex
    db.engine.dispose()


def test_concurrent_project_revisions_are_not_lost(database):
    db, project = database

    def write(number):
        return db.write_memory(
            Memory(
                project_id=project,
                memory_type="constraint",
                content=f"value-{number}",
                scope={"key": str(number)},
                source_kind="user",
            )
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        rows = list(pool.map(write, range(12)))
    assert len(rows) == db.memory_revision(project) == len(db.memory_events(project)) == 12
    assert sorted(e["project_revision"] for e in db.memory_events(project)) == list(range(1, 13))


def test_concurrent_duplicate_writes_are_idempotent(database):
    db, project = database

    def write(number):
        return db.write_memory(
            Memory(
                project_id=project,
                memory_type="constraint",
                content="same requirement",
                scope={"key": "style"},
                source_kind="user",
            )
        ).memory_id

    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(write, range(12)))
    assert len(set(ids)) == db.memory_revision(project) == 1


def test_concurrent_edit_compare_and_swap_has_one_winner(database):
    db, project = database
    m = db.write_memory(
        Memory(
            project_id=project,
            memory_type="constraint",
            content="original",
            scope={"key": "x"},
            source_kind="user",
        )
    )

    def edit(status):
        try:
            db.revoke(project, m.memory_id, status, expected_revision=1)
            return "success"
        except RevisionConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(edit, ["archived", "revoked"]))
    assert sorted(results) == ["conflict", "success"]
    assert len(db.memory_history(project, m.memory_id)) == 2


def test_transaction_failure_leaves_no_partial_audit(database):
    db, project = database
    with pytest.raises(RuntimeError), db.memory_transaction() as connection:
        db._write_memory(
            connection,
            Memory(
                project_id=project,
                memory_type="constraint",
                content="rollback",
                scope={"key": "x"},
                source_kind="user",
            ),
        )
        raise RuntimeError("injected crash")
    assert db.memory_revision(project) == 0
    assert db.list_memories(project) == db.memory_events(project) == []
