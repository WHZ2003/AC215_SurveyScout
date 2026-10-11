"""The library's tables: papers, their authors and categories, citation edges, and paper cards.

These tables are the "graph table" of the design (docs/architecture.md): nodes are papers,
authors and categories; edges are authorship, membership and citations. They allow metadata
pre-filtering and graph lookups before or instead of vector search. They are written with
SQLAlchemy Core, so the same definitions run on PostgreSQL (compose) and SQLite (tests).
"""

from sqlalchemy import (
    JSON,
    Column,
    Date,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)

metadata = MetaData()

papers = Table(
    "papers",
    metadata,
    Column("arxiv_id", String(32), primary_key=True),
    Column("title", Text, nullable=False),
    Column("abstract", Text, nullable=False),
    Column("year", Integer, index=True),
    Column("published", Date),
    Column("primary_category", String(32), index=True),
    Column("doi", String(128)),
    Column("journal_ref", Text),
    Column("file_name", String(64), nullable=False),
    Column("source_version", String(64), nullable=False),
)

authors = Table(
    "authors",
    metadata,
    Column("author_id", Integer, primary_key=True),
    Column("name", String(256), nullable=False, unique=True),
)

paper_authors = Table(
    "paper_authors",
    metadata,
    Column("arxiv_id", String(32), ForeignKey("papers.arxiv_id"), primary_key=True),
    Column("author_id", Integer, ForeignKey("authors.author_id"), primary_key=True),
    Column("position", Integer, nullable=False),
)

paper_categories = Table(
    "paper_categories",
    metadata,
    Column("arxiv_id", String(32), ForeignKey("papers.arxiv_id"), primary_key=True),
    Column("category", String(32), primary_key=True),
    Index("ix_paper_categories_category", "category"),
)

citations = Table(
    "citations",
    metadata,
    Column("citation_id", Integer, primary_key=True, autoincrement=True),
    Column("citing_arxiv_id", String(32), ForeignKey("papers.arxiv_id"), nullable=False),
    Column("cited_arxiv_id", String(32), index=True),
    Column("cited_s2_id", String(64)),
    Column("cited_title", Text),
    Index("ix_citations_citing", "citing_arxiv_id"),
)

cards = Table(
    "cards",
    metadata,
    Column("arxiv_id", String(32), ForeignKey("papers.arxiv_id"), primary_key=True),
    Column("card", JSON, nullable=False),
    Column("generated_by", String(64), nullable=False),
)

ALL_TABLES = [cards, citations, paper_categories, paper_authors, authors, papers]
