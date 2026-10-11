from sqlalchemy import create_engine, insert, select

from surveyscout_common.library_schema import ALL_TABLES, metadata, papers


def test_schema_creates_on_sqlite_and_round_trips_a_paper():
    engine = create_engine("sqlite://")
    metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            insert(papers).values(
                arxiv_id="2401.01234",
                title="t",
                abstract="a",
                year=2024,
                file_name="2401.01234.md",
                source_version="arxiv-20261011-deadbeef",
            )
        )
        assert conn.execute(select(papers.c.title)).scalar_one() == "t"
    assert {t.name for t in ALL_TABLES} == set(metadata.tables)
