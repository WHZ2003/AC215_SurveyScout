"""The library's tables: papers, their authors and categories, citation edges, paper cards, and
the graph index built from the chunks.

These tables are the "graph table" of the design (docs/architecture.md): nodes are papers,
authors, categories and concepts; edges are authorship, membership, citations, concept mentions
and paper-paper links. They allow metadata pre-filtering and graph lookups before, beside or
instead of vector search. They are written with SQLAlchemy Core, so the same definitions run on
PostgreSQL (compose) and SQLite (tests).
"""

from sqlalchemy import (
    JSON,
    Column,
    Date,
    Float,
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

# The graph index (processor/graph.py), rebuilt from the chunks by the `graph` step

concepts = Table(
    "concepts",
    metadata,
    Column("concept_id", Integer, primary_key=True),
    Column("name", String(128), nullable=False, unique=True),
    Column("document_frequency", Integer, nullable=False),  # papers that mention it
    Column("idf", Float, nullable=False),  # log(papers / document_frequency)
)

paper_concepts = Table(
    "paper_concepts",
    metadata,
    Column("arxiv_id", String(32), ForeignKey("papers.arxiv_id"), primary_key=True),
    Column("concept_id", Integer, ForeignKey("concepts.concept_id"), primary_key=True),
    Column("weight", Integer, nullable=False),  # chunks of the paper that mention it
    Index("ix_paper_concepts_concept", "concept_id"),
)

paper_edges = Table(
    "paper_edges",
    metadata,
    Column("source_arxiv_id", String(32), ForeignKey("papers.arxiv_id"), primary_key=True),
    Column("target_arxiv_id", String(32), ForeignKey("papers.arxiv_id"), primary_key=True),
    Column("relation", String(16), primary_key=True),  # concepts or citation
    Column("weight", Float, nullable=False),
    Column("shared", JSON, nullable=False),  # the strongest shared concepts, for explanations
)

communities = Table(
    "communities",
    metadata,
    Column("community_id", Integer, primary_key=True),
    Column("size", Integer, nullable=False),
    Column("label", Text, nullable=False),  # its three most typical concepts
    Column("concepts", JSON, nullable=False),
)

paper_communities = Table(
    "paper_communities",
    metadata,
    Column("arxiv_id", String(32), ForeignKey("papers.arxiv_id"), primary_key=True),
    Column(
        "community_id",
        Integer,
        ForeignKey("communities.community_id"),
        nullable=False,
        index=True,
    ),
)

GRAPH_TABLES = [paper_communities, communities, paper_edges, paper_concepts, concepts]
ALL_TABLES = [*GRAPH_TABLES, cards, citations, paper_categories, paper_authors, authors, papers]
