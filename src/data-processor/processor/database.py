"""Load the library into PostgreSQL: papers, authors, categories, citation edges, cards, and the
graph index.

The tables come from surveyscout_common.library_schema, the contract the mcp-service reads. A
load replaces the previous content in one transaction, so readers see either the old library or
the new one, never half of each. Loading the library also empties the graph tables, whose rows
point at papers; the `graph` step that follows refills them.
"""

import logging
from collections.abc import Iterable, Iterator
from typing import Any

from sqlalchemy import Engine, create_engine, func, insert, select

from surveyscout_common.library_schema import (
    ALL_TABLES,
    GRAPH_TABLES,
    authors,
    cards,
    citations,
    metadata,
    paper_authors,
    paper_categories,
    papers,
)
from surveyscout_common.records import CitationEdge, PaperCard, PaperRecord, paper_file_name

log = logging.getLogger(__name__)


def _batches(rows: list[dict], size: int = 1000) -> Iterator[list[dict]]:
    """Insert in batches, so one statement never carries tens of thousands of rows."""
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


def make_engine(url: str) -> Engine:
    """Connect to the database; pool_pre_ping survives a database restart."""
    return create_engine(url, pool_pre_ping=True)


def load_library(
    engine: Engine,
    records: list[PaperRecord],
    edges: Iterable[CitationEdge],
    paper_cards: dict[str, PaperCard],
    source_version: str,  # the library version the rows come from
) -> dict[str, int]:  # rows written per table
    """Replace the tables' content with this library."""
    metadata.create_all(engine)
    ids = {r.arxiv_id for r in records}
    author_ids: dict[str, int] = {}
    paper_rows, author_rows, link_rows, category_rows = [], [], [], []
    for record in records:
        paper_rows.append(
            {
                "arxiv_id": record.arxiv_id,
                "title": record.title,
                "abstract": record.abstract,
                "year": record.year,
                "published": record.published,
                "primary_category": record.primary_category,
                "doi": record.doi,
                "journal_ref": record.journal_ref,
                "file_name": paper_file_name(record.arxiv_id),
                "source_version": source_version,
            }
        )
        for position, name in enumerate(dict.fromkeys(record.authors)):
            if name not in author_ids:
                author_ids[name] = len(author_ids) + 1
                author_rows.append({"author_id": author_ids[name], "name": name})
            link_rows.append(
                {"arxiv_id": record.arxiv_id, "author_id": author_ids[name], "position": position}
            )
        category_rows += [
            {"arxiv_id": record.arxiv_id, "category": c} for c in set(record.categories)
        ]
    citation_rows = [
        {
            "citing_arxiv_id": e.citing_arxiv_id,
            "cited_arxiv_id": e.cited_arxiv_id,
            "cited_s2_id": e.cited_s2_id,
            "cited_title": e.cited_title,
        }
        for e in edges
        if e.citing_arxiv_id in ids
    ]
    card_rows = [
        {"arxiv_id": key, "card": card.model_dump(), "generated_by": card.generated_by}
        for key, card in paper_cards.items()
        if key in ids
    ]
    plan = [
        (papers, paper_rows),
        (authors, author_rows),
        (paper_authors, link_rows),
        (paper_categories, category_rows),
        (citations, citation_rows),
        (cards, card_rows),
    ]
    with engine.begin() as connection:
        for table in ALL_TABLES:  # dependents first, so foreign keys never dangle
            connection.execute(table.delete())
        for table, rows in plan:
            for batch in _batches(rows):
                connection.execute(insert(table), batch)
    counts = {table.name: len(rows) for table, rows in plan}
    log.info("Database loaded: %s", counts)
    return counts


def load_graph(
    engine: Engine,
    rows: dict[str, list[dict[str, Any]]],  # table name -> rows, from processor.graph.Graph
) -> dict[str, int]:  # rows written per table
    """Replace the graph tables' content with this graph."""
    metadata.create_all(engine)
    with engine.begin() as connection:
        for table in GRAPH_TABLES:  # dependents first, so foreign keys never dangle
            connection.execute(table.delete())
        for table in reversed(GRAPH_TABLES):  # then the referenced tables first
            for batch in _batches(rows.get(table.name, [])):
                connection.execute(insert(table), batch)
    counts = {table.name: len(rows.get(table.name, [])) for table in reversed(GRAPH_TABLES)}
    log.info("Graph loaded: %s", counts)
    return counts


def graph_counts(engine: Engine) -> dict[str, int]:
    """Rows per graph table, so the graph step can tell whether the database holds its graph."""
    metadata.create_all(engine)
    with engine.connect() as connection:
        return {
            table.name: connection.execute(select(func.count()).select_from(table)).scalar_one()
            for table in reversed(GRAPH_TABLES)
        }
