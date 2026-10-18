"""Read access to the library: the one place that knows how the data is stored.

Several ways in, following the TF's advice that vector search alone is not enough:

    search          semantic: embed the query, nearest chunks in Chroma (trust the embedding)
    keyword_search  lexical: BM25 over titles and abstracts (trust the exact words)
    hybrid_search   both rankings fused (reciprocal rank fusion), the default for agents
    grep            keyword: regular expression over the paper files (trust the model's keywords)
    filter_papers   metadata: category, author, year, from PostgreSQL (pre-filtering)
    neighbors       graph: who cites whom, and co-authors, from PostgreSQL

Our review harness and the Codex baseline both reach the library only through these, via the
MCP server, so a comparison between them compares the workflows and not the data access.
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, and_, create_engine, func, select

from mcp_server.keyword import BM25, reciprocal_rank_fusion
from surveyscout_common.embeddings import Embedder, make_embedder
from surveyscout_common.library_schema import (
    authors,
    citations,
    paper_authors,
    paper_categories,
    papers,
)
from surveyscout_common.manifest import Manifest, read_manifest
from surveyscout_common.records import paper_file_name

INDEX_FILE = "index.json"
SNIPPET_CHARACTERS = 1000  # a keyword hit's snippet: about one chunk of title and abstract
MAX_PATTERN = 200
_ID_LINE = re.compile(r"^- arxiv_id: (\S+)$", re.MULTILINE)


class LibraryNotReadyError(RuntimeError):
    """Raised when the pipeline has not built the library or its index yet."""


def read_index(data_dir: Path) -> Manifest:
    """The index manifest the data-processor wrote: which collection, which embedder."""
    path = data_dir / "processed" / INDEX_FILE
    if not path.exists():
        raise LibraryNotReadyError(f"{path} is missing: run the data pipeline (make pipeline)")
    return Manifest.model_validate_json(path.read_text())


def _where(
    year_min: int | None, year_max: int | None, categories: list[str] | None
) -> dict[str, Any] | None:  # a Chroma where filter, or None for no filter
    """Turn optional metadata filters into one Chroma where clause."""
    clauses: list[dict[str, Any]] = []
    if year_min is not None:
        clauses.append({"year": {"$gte": year_min}})
    if year_max is not None:
        clauses.append({"year": {"$lte": year_max}})
    if categories:
        clauses.append({"primary_category": {"$in": categories}})
    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


@dataclass
class Library:
    """The library's files, its database and its vector collection, read-only."""

    engine: Engine
    library_dir: Path
    collection: Any  # a chromadb Collection
    embedder: Embedder
    index: Manifest
    _keywords: BM25 | None = field(default=None, repr=False)  # built on first use
    _papers: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)

    @classmethod
    def open(
        cls,
        data_dir: Path,
        engine: Engine,
        chroma_client: Any,  # noqa: ANN401 - chromadb's client classes have no common base
    ) -> "Library":  # ready to answer queries
        """Open the collection named in index.json, with the embedder that made it (L05)."""
        index = read_index(data_dir)
        embedder = make_embedder(index.params["embedder"])
        collection = chroma_client.get_collection(index.params["collection"])
        stored = (collection.metadata or {}).get("embedder")
        if stored != embedder.name:
            raise LibraryNotReadyError(
                f"Collection was embedded with {stored!r} but queries would use {embedder.name!r}"
            )
        return cls(engine, data_dir / "library", collection, embedder, index)

    @classmethod
    def from_settings(cls, settings: Any) -> "Library":  # noqa: ANN401 - settings dataclass
        """Connect to the services named in the settings."""
        import chromadb
        from chromadb.config import Settings as ChromaSettings

        client_settings = ChromaSettings(anonymized_telemetry=False)
        if settings.chroma_host:
            client = chromadb.HttpClient(
                host=settings.chroma_host, port=settings.chroma_port, settings=client_settings
            )
        else:
            client = chromadb.PersistentClient(
                path=str(settings.data_dir / "chromadb-local"), settings=client_settings
            )
        return cls.open(settings.data_dir, create_engine(settings.database_url), client)

    def search(
        self,
        query: str,
        k: int = 10,
        year_min: int | None = None,
        year_max: int | None = None,
        categories: list[str] | None = None,
    ) -> list[dict[str, Any]]:  # one entry per paper, most similar first
        """Embed the query with the library's embedder and return the k most similar papers."""
        vector = self.embedder.embed_query(query)
        return self._nearest(vector, k, _where(year_min, year_max, categories))

    def _nearest(
        self, vector: list[float], k: int, where: dict[str, Any] | None
    ) -> list[dict[str, Any]]:  # one entry per paper, most similar first
        """The k papers whose best chunk is closest to the vector."""
        result = self.collection.query(
            query_embeddings=[vector],
            n_results=max(k * 3, k),  # several chunks can belong to one paper
            where=where,
            include=["documents", "metadatas", "distances"],
        )
        best: dict[str, dict[str, Any]] = {}
        rows = zip(
            result["ids"][0],
            result["documents"][0],
            result["metadatas"][0],
            result["distances"][0],
            strict=True,
        )
        for chunk_id, document, meta, distance in rows:
            arxiv_id = meta["arxiv_id"]
            if arxiv_id in best:
                continue  # results come sorted, so the first chunk of a paper is its best
            best[arxiv_id] = {
                "arxiv_id": arxiv_id,
                "title": meta.get("title"),
                "year": meta.get("year") if meta.get("year", -1) >= 0 else None,
                "primary_category": meta.get("primary_category"),
                "similarity": round(1.0 - float(distance), 4),
                "chunk_id": chunk_id,
                "snippet": document,
            }
        return list(best.values())[:k]

    def _keyword_index(self) -> BM25:
        """Build the BM25 index and the paper metadata from the papers table, once."""
        if self._keywords is None:
            query = select(
                papers.c.arxiv_id,
                papers.c.title,
                papers.c.abstract,
                papers.c.year,
                papers.c.primary_category,
            )
            with self.engine.connect() as connection:
                rows = [dict(row._mapping) for row in connection.execute(query)]
            self._papers = {row["arxiv_id"]: row for row in rows}
            self._keywords = BM25.build(
                (r["arxiv_id"], f"{r['title']} {r['abstract']}") for r in rows
            )
        return self._keywords

    def keyword_search(
        self,
        query: str,
        k: int = 10,
        year_min: int | None = None,
        year_max: int | None = None,
        categories: list[str] | None = None,
    ) -> list[dict[str, Any]]:  # one entry per paper, best BM25 score first
        """Rank papers by the words they share with the query (BM25), with the same filters."""
        index = self._keyword_index()
        allowed = None
        if year_min is not None or year_max is not None or categories:
            allowed = {
                paper_id
                for paper_id in self._papers
                if self._passes(paper_id, year_min, year_max, categories)
            }
        results = []
        for paper_id, score in index.search(query, k, allowed):
            row = self._papers[paper_id]
            results.append(
                {
                    "arxiv_id": paper_id,
                    "title": row["title"],
                    "year": row["year"],
                    "primary_category": row["primary_category"],
                    "bm25": score,
                    "snippet": f"{row['title']}\n\n{row['abstract']}"[:SNIPPET_CHARACTERS],
                }
            )
        return results

    def hybrid_search(
        self,
        query: str,
        k: int = 10,
        year_min: int | None = None,
        year_max: int | None = None,
        categories: list[str] | None = None,
        expand_citations: bool = False,  # add in-library papers cited by or citing the top hits
    ) -> list[dict[str, Any]]:  # one entry per paper, best fused score first
        """Pre-filter, rank semantically and by keywords, fuse, de-duplicate, then score each hit.

        Both retrievers look deeper than k, so a paper ranked moderately by both can beat one
        ranked first by only one. Every returned paper gets its semantic similarity, including
        the papers only the keyword side found, so the caller can compare them on one scale.
        Citation neighbours, when asked for, come after the ranked hits and obey the same filters.
        """
        depth = max(2 * k, 20)
        where = _where(year_min, year_max, categories)
        vector = self.embedder.embed_query(query)
        semantic = self._nearest(vector, depth, where)
        lexical = self.keyword_search(query, depth, year_min, year_max, categories)
        fused = reciprocal_rank_fusion(
            [r["arxiv_id"] for r in semantic], [r["arxiv_id"] for r in lexical]
        )
        ranked = sorted(fused, key=lambda paper_id: (-fused[paper_id], paper_id))[:k]
        semantic_rank = {r["arxiv_id"]: i for i, r in enumerate(semantic, start=1)}
        keyword_rank = {r["arxiv_id"]: i for i, r in enumerate(lexical, start=1)}
        lexical_hits = {r["arxiv_id"]: r for r in lexical}
        neighbours: dict[str, str] = {}  # neighbour id -> the hit it was reached from
        if expand_citations:
            for paper_id in ranked[:3]:
                for relation in ("cites", "cited_by"):
                    for row in self.neighbors(paper_id, relation, k=10):
                        other = row["arxiv_id"]
                        if (
                            other not in ranked
                            and other not in neighbours
                            and self._passes(other, year_min, year_max, categories)
                        ):  # in the library and inside the filters: no leak past year_max
                            neighbours[other] = paper_id
        ordered = [*ranked, *neighbours]
        # the semantic hit of each paper: from the search, or scored now if only keywords found it
        semantic_hits = {r["arxiv_id"]: r for r in semantic}
        semantic_hits |= self._similarities(vector, [i for i in ordered if i not in semantic_hits])
        results = []
        for paper_id in ordered:
            semantic_hit = semantic_hits.get(paper_id, {})
            described = semantic_hit or lexical_hits.get(paper_id) or self._describe(paper_id)
            found_by = (
                ["citation"]
                if paper_id in neighbours
                else [
                    name
                    for name, ranks in (("semantic", semantic_rank), ("keyword", keyword_rank))
                    if paper_id in ranks
                ]
            )
            results.append(
                {
                    "arxiv_id": paper_id,
                    "title": described.get("title"),
                    "year": described.get("year"),
                    "primary_category": described.get("primary_category"),
                    "similarity": semantic_hit.get("similarity", 0.0),
                    "bm25": lexical_hits.get(paper_id, {}).get("bm25"),
                    "ranks": {
                        "semantic": semantic_rank.get(paper_id),
                        "keyword": keyword_rank.get(paper_id),
                    },
                    "score": round(fused.get(paper_id, 0.0), 5),
                    "found_by": found_by,
                    "via": neighbours.get(paper_id),
                    "snippet": semantic_hit.get("snippet")
                    or lexical_hits.get(paper_id, {}).get("snippet", ""),
                }
            )
        return results

    def _similarities(self, vector: list[float], paper_ids: list[str]) -> dict[str, dict[str, Any]]:
        """The best chunk of each given paper, scored against the query vector."""
        if not paper_ids:
            return {}
        found = self._nearest(vector, 3 * len(paper_ids), {"arxiv_id": {"$in": paper_ids}})
        return {r["arxiv_id"]: r for r in found}

    def _passes(
        self,
        paper_id: str,
        year_min: int | None,
        year_max: int | None,
        categories: list[str] | None,
    ) -> bool:
        """The metadata filters of search, applied to one paper of the papers table."""
        self._keyword_index()
        row = self._papers.get(paper_id)
        if row is None:
            return False
        year = row["year"] if row["year"] is not None else -1  # as the chunks store it
        return (
            (year_min is None or year >= year_min)
            and (year_max is None or year <= year_max)
            and (not categories or row["primary_category"] in categories)
        )

    def _describe(self, paper_id: str) -> dict[str, Any]:
        """Title, year and category of a paper from the papers table."""
        self._keyword_index()
        row = self._papers.get(paper_id, {})
        return {key: row.get(key) for key in ("title", "year", "primary_category")}

    def grep(
        self,
        pattern: str,
        k: int = 20,
        ignore_case: bool = True,
        max_lines_per_paper: int = 3,
    ) -> list[dict[str, Any]]:  # papers whose file matches, with the matching lines
        """Search the paper files with a regular expression, like grep over the library."""
        if len(pattern) > MAX_PATTERN:
            raise ValueError(f"Pattern longer than {MAX_PATTERN} characters")
        flags = re.IGNORECASE if ignore_case else 0
        try:
            regex = re.compile(pattern, flags)
        except re.error:
            regex = re.compile(re.escape(pattern), flags)  # a plain keyword, not a regex
        hits: list[dict[str, Any]] = []
        for path in sorted((self.library_dir / "papers").glob("*.md")):
            text = path.read_text()
            lines = [
                {"line_number": number, "line": line.strip()}
                for number, line in enumerate(text.splitlines(), start=1)
                if regex.search(line)
            ]
            if lines:
                found = _ID_LINE.search(text)
                arxiv_id = found.group(1) if found else path.stem
                title = text.splitlines()[0].removeprefix("# ")
                hits.append(
                    {
                        "arxiv_id": arxiv_id,
                        "title": title,
                        "matches": len(lines),
                        "lines": lines[:max_lines_per_paper],
                    }
                )
        hits.sort(key=lambda hit: -hit["matches"])
        return hits[:k]

    def read_paper(self, arxiv_id: str) -> str:  # the paper's whole library file
        """Return a paper's library file: metadata, abstract, card and in-library citations."""
        path = self.library_dir / "papers" / paper_file_name(arxiv_id)
        if not path.exists():
            raise KeyError(f"No paper {arxiv_id} in the library")
        return path.read_text()

    def filter_papers(
        self,
        category: str | None = None,
        author: str | None = None,
        year_min: int | None = None,
        year_max: int | None = None,
        k: int = 50,
    ) -> list[dict[str, Any]]:  # matching papers, newest first
        """Select papers by metadata: any category, an author name fragment, a year range."""
        query = select(papers.c.arxiv_id, papers.c.title, papers.c.year, papers.c.primary_category)
        conditions = []
        if category:
            in_category = select(paper_categories.c.arxiv_id).where(
                paper_categories.c.category == category
            )
            conditions.append(papers.c.arxiv_id.in_(in_category))
        if author:
            by_author = (
                select(paper_authors.c.arxiv_id)
                .join(authors, authors.c.author_id == paper_authors.c.author_id)
                .where(func.lower(authors.c.name).contains(author.lower()))
            )
            conditions.append(papers.c.arxiv_id.in_(by_author))
        if year_min is not None:
            conditions.append(papers.c.year >= year_min)
        if year_max is not None:
            conditions.append(papers.c.year <= year_max)
        if conditions:
            query = query.where(and_(*conditions))
        query = query.order_by(papers.c.year.desc(), papers.c.arxiv_id).limit(k)
        with self.engine.connect() as connection:
            return [dict(row._mapping) for row in connection.execute(query)]

    def neighbors(
        self,
        arxiv_id: str,
        relation: str = "cites",  # cites, cited_by, or coauthors
        k: int = 50,
    ) -> list[dict[str, Any]]:  # the neighbours, with whether each is in the library
        """Walk one step in the graph: references, citing papers, or papers sharing an author."""
        with self.engine.connect() as connection:
            if relation == "cites":
                query = (
                    select(
                        citations.c.cited_arxiv_id.label("arxiv_id"),
                        func.coalesce(papers.c.title, citations.c.cited_title).label("title"),
                        papers.c.year,
                        (papers.c.arxiv_id.is_not(None)).label("in_library"),
                    )
                    .select_from(citations)
                    .outerjoin(papers, papers.c.arxiv_id == citations.c.cited_arxiv_id)
                    .where(citations.c.citing_arxiv_id == arxiv_id)
                )
            elif relation == "cited_by":
                query = (
                    select(papers.c.arxiv_id, papers.c.title, papers.c.year)
                    .select_from(citations)
                    .join(papers, papers.c.arxiv_id == citations.c.citing_arxiv_id)
                    .where(citations.c.cited_arxiv_id == arxiv_id)
                )
            elif relation == "coauthors":
                shared = select(paper_authors.c.author_id).where(
                    paper_authors.c.arxiv_id == arxiv_id
                )
                query = (
                    select(papers.c.arxiv_id, papers.c.title, papers.c.year)
                    .distinct()
                    .join(paper_authors, paper_authors.c.arxiv_id == papers.c.arxiv_id)
                    .where(paper_authors.c.author_id.in_(shared), papers.c.arxiv_id != arxiv_id)
                )
            else:
                raise ValueError("relation must be cites, cited_by or coauthors")
            rows = [dict(row._mapping) for row in connection.execute(query.limit(k))]
        for row in rows:
            row.setdefault("in_library", True)
            row["in_library"] = bool(row["in_library"])
        return rows

    def stats(self) -> dict[str, Any]:  # sizes and versions, for the health check and agents
        """Describe the library: versions, counts, collection and embedder."""
        with self.engine.connect() as connection:
            counts = {
                "papers": connection.execute(select(func.count()).select_from(papers)).scalar_one(),
                "citations": connection.execute(
                    select(func.count()).select_from(citations)
                ).scalar_one(),
            }
        library = read_manifest(self.library_dir)
        return {
            "library_version": library.version_id,
            "index_version": self.index.version_id,
            "collection": self.index.params["collection"],
            "embedder": self.embedder.name,
            "chunks": self.collection.count(),
            **counts,
        }
