"""Read access to the library: the one place that knows how the data is stored.

Five ways in, following the TF's advice that vector search alone is not enough:

    search          semantic: embed the query, nearest chunks in Chroma (trust the embedding)
    graph_search    graph index: semantic and concept hits fused, then expanded along the graph
    grep            keyword: regular expression over the paper files (trust the model's keywords)
    filter_papers   metadata: category, author, year, community, from PostgreSQL (pre-filtering)
    neighbors       graph: who cites whom, co-authors, papers sharing concepts, from PostgreSQL

Our review harness and the Codex baseline both reach the library only through these, via the
MCP server, so a comparison between them compares the workflows and not the data access.
"""

import math
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import ColumnElement, Engine, Table, and_, create_engine, func, select

from surveyscout_common.concepts import is_specific, query_concepts
from surveyscout_common.embeddings import Embedder, make_embedder
from surveyscout_common.library_schema import (
    authors,
    citations,
    communities,
    concepts,
    paper_authors,
    paper_categories,
    paper_communities,
    paper_concepts,
    paper_edges,
    papers,
)
from surveyscout_common.manifest import Manifest, read_manifest
from surveyscout_common.records import paper_file_name

INDEX_FILE = "index.json"
GRAPH_FILE = "graph.json"
MAX_PATTERN = 200
RRF_K = 60  # the constant of reciprocal rank fusion; 60 is the usual choice
SEEDS = 5  # the best fused papers that the graph step starts from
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


def _paper_filters(
    year_min: int | None, year_max: int | None, categories: list[str] | None
) -> list[ColumnElement[bool]]:  # SQL conditions on papers, the same filters as _where
    """The metadata filters of a search, for the branches that read PostgreSQL."""
    conditions: list[ColumnElement[bool]] = []
    if year_min is not None:
        conditions.append(papers.c.year >= year_min)
    if year_max is not None:
        conditions.append(papers.c.year <= year_max)
    if categories:
        conditions.append(papers.c.primary_category.in_(categories))
    return conditions


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity, as Chroma's cosine space reports it (1 - distance)."""
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return float(dot / norm) if norm else 0.0


def _paper_hit(
    chunk_id: str, document: str, meta: dict[str, Any], similarity: float
) -> dict[str, Any]:  # one search result
    """A paper, with the chunk that matched the query best."""
    year = meta.get("year")
    return {
        "arxiv_id": meta["arxiv_id"],
        "title": meta.get("title"),
        "year": year if year is not None and year >= 0 else None,
        "primary_category": meta.get("primary_category"),
        "similarity": round(similarity, 4),
        "chunk_id": chunk_id,
        "snippet": document,
    }


def fuse(
    rankings: dict[str, list[str]],  # signal name -> arXiv ids, best first
) -> list[tuple[str, float, list[str]]]:  # (arxiv id, score, signals that found it), best first
    """Reciprocal rank fusion: every ranking adds 1 / (RRF_K + rank) to a paper's score.

    It uses ranks only, so a cosine similarity and a sum of idf never need to be put on one scale,
    and a paper that several signals find rises above one that a single signal ranks high.
    """
    score: dict[str, float] = defaultdict(float)
    signals: dict[str, list[str]] = defaultdict(list)
    for name, ranked in rankings.items():
        for rank, arxiv_id in enumerate(ranked, start=1):
            score[arxiv_id] += 1.0 / (RRF_K + rank)
            signals[arxiv_id].append(name)
    return sorted(((a, score[a], signals[a]) for a in score), key=lambda t: (-t[1], t[0]))


@dataclass
class Library:
    """The library's files, its database and its vector collection, read-only."""

    engine: Engine
    library_dir: Path
    collection: Any  # a chromadb Collection
    embedder: Embedder
    index: Manifest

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
        """The k papers whose chunks lie closest to a query vector in Chroma."""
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
            if meta["arxiv_id"] not in best:  # results come sorted: a paper's first chunk is best
                best[meta["arxiv_id"]] = _paper_hit(chunk_id, document, meta, 1.0 - float(distance))
        return list(best.values())[:k]

    def _best_chunks(
        self, vector: list[float], arxiv_ids: list[str]
    ) -> dict[str, dict[str, Any]]:  # arxiv id -> its result, for papers found outside Chroma
        """Each paper's chunk closest to the query vector, so every result has a similarity."""
        if not arxiv_ids:
            return {}
        stored = self.collection.get(
            where={"arxiv_id": {"$in": arxiv_ids}},
            include=["documents", "metadatas", "embeddings"],
        )
        best: dict[str, dict[str, Any]] = {}
        rows = zip(
            stored["ids"],
            stored["documents"],
            stored["metadatas"],
            stored["embeddings"],
            strict=True,
        )
        for chunk_id, document, meta, embedding in rows:
            hit = _paper_hit(chunk_id, document, meta, _cosine(vector, embedding))
            current = best.get(hit["arxiv_id"])
            if current is None or hit["similarity"] > current["similarity"]:
                best[hit["arxiv_id"]] = hit
        return best

    def _concept_hits(
        self, query: str, k: int, filters: list[ColumnElement[bool]]
    ) -> list[tuple[str, list[str]]]:  # (arxiv id, matched concepts), best first
        """Papers that mention the query's concepts specifically (is_specific), by summed idf."""
        names = query_concepts(query)
        if not names:
            return []
        statement = (
            select(paper_concepts.c.arxiv_id, concepts.c.name, concepts.c.idf)
            .join(concepts, concepts.c.concept_id == paper_concepts.c.concept_id)
            .join(papers, papers.c.arxiv_id == paper_concepts.c.arxiv_id)
            .where(concepts.c.name.in_(names), *filters)
        )
        score: dict[str, float] = defaultdict(float)
        matched: dict[str, list[tuple[float, str]]] = defaultdict(list)
        with self.engine.connect() as connection:
            for arxiv_id, name, idf in connection.execute(statement):
                score[arxiv_id] += idf
                matched[arxiv_id].append((idf, name))
        specific = [a for a in score if is_specific(name for _, name in matched[a])]
        ranked = sorted(specific, key=lambda a: (-score[a], a))[:k]
        return [
            (a, [name for _, name in sorted(matched[a], key=lambda m: (-m[0], m[1]))])
            for a in ranked
        ]

    def _graph_hits(
        self, seeds: list[str], k: int, filters: list[ColumnElement[bool]]
    ) -> list[tuple[str, list[str]]]:  # (arxiv id, seeds it is linked to), best first
        """Papers one step from the seeds along paper_edges; an earlier seed's links count more."""
        if not seeds:
            return []
        rank = {seed: i for i, seed in enumerate(seeds)}
        statement = (
            select(
                paper_edges.c.source_arxiv_id, paper_edges.c.target_arxiv_id, paper_edges.c.weight
            )
            .join(papers, papers.c.arxiv_id == paper_edges.c.target_arxiv_id)
            .where(paper_edges.c.source_arxiv_id.in_(seeds), *filters)
        )
        score: dict[str, float] = defaultdict(float)
        via: dict[str, set[str]] = defaultdict(set)
        with self.engine.connect() as connection:
            for source, target, weight in connection.execute(statement):
                score[target] += weight / (1 + rank[source])
                via[target].add(source)
        ranked = sorted(score, key=lambda a: (-score[a], a))[:k]
        return [(a, sorted(via[a], key=rank.__getitem__)) for a in ranked]

    def graph_search(
        self,
        query: str,
        k: int = 10,
        year_min: int | None = None,
        year_max: int | None = None,
        categories: list[str] | None = None,
        expand: bool = True,  # take the graph step; False fuses the first two signals only
    ) -> list[dict[str, Any]]:  # one entry per paper, best fused score first
        """Search both indexes and fuse them: the vector index, then the graph index.

        1. vector    the papers nearest the query in Chroma, as `search` finds them
        2. concept   the papers that mention the query's concepts, weighted by idf
        3. graph     the papers linked to the best of 1 and 2 by shared concepts or citations

        Every signal applies the same metadata filters. Each result says which signals found it,
        the query concepts it mentions, and the papers it is linked to.
        """
        pool = max(3 * k, 20)
        vector = self.embedder.embed_query(query)
        filters = _paper_filters(year_min, year_max, categories)
        nearest = self._nearest(vector, pool, _where(year_min, year_max, categories))
        concept_hits = self._concept_hits(query, pool, filters)
        rankings = {
            "vector": [hit["arxiv_id"] for hit in nearest],
            "concept": [arxiv_id for arxiv_id, _ in concept_hits],
        }
        graph_hits: list[tuple[str, list[str]]] = []
        if expand:
            seeds = [arxiv_id for arxiv_id, _, _ in fuse(rankings)[:SEEDS]]
            graph_hits = self._graph_hits(seeds, pool, filters)
            rankings["graph"] = [arxiv_id for arxiv_id, _ in graph_hits]
        fused = fuse(rankings)[:k]
        hits = {hit["arxiv_id"]: hit for hit in nearest}
        hits |= self._best_chunks(vector, [a for a, _, _ in fused if a not in hits])
        matched, linked = dict(concept_hits), dict(graph_hits)
        return [
            hits[arxiv_id]
            | {
                "score": round(score, 5),
                "signals": signals,
                "concepts": matched.get(arxiv_id, [])[:5],
                "related_to": linked.get(arxiv_id, [])[:3],
            }
            for arxiv_id, score, signals in fused
            if arxiv_id in hits  # a paper the graph knows but Chroma does not: an older index
        ]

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
        community: int | None = None,
    ) -> list[dict[str, Any]]:  # matching papers, newest first
        """Select papers by metadata: a category, an author fragment, years, a graph community."""
        query = select(papers.c.arxiv_id, papers.c.title, papers.c.year, papers.c.primary_category)
        conditions = []
        if community is not None:
            members = select(paper_communities.c.arxiv_id).where(
                paper_communities.c.community_id == community
            )
            conditions.append(papers.c.arxiv_id.in_(members))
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
        relation: str = "cites",  # cites, cited_by, coauthors, or related
        k: int = 50,
    ) -> list[dict[str, Any]]:  # the neighbours, with whether each is in the library
        """Walk one step in the graph: references, citing papers, co-authors' papers, or papers
        that share concepts (related, strongest link first, with the concepts they share)."""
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
            elif relation == "related":
                query = (
                    select(
                        papers.c.arxiv_id,
                        papers.c.title,
                        papers.c.year,
                        paper_edges.c.weight,
                        paper_edges.c.shared,
                    )
                    .join(paper_edges, paper_edges.c.target_arxiv_id == papers.c.arxiv_id)
                    .where(
                        paper_edges.c.source_arxiv_id == arxiv_id,
                        paper_edges.c.relation == "concepts",
                    )
                    .order_by(paper_edges.c.weight.desc(), papers.c.arxiv_id)
                )
            else:
                raise ValueError("relation must be cites, cited_by, coauthors or related")
            rows = [dict(row._mapping) for row in connection.execute(query.limit(k))]
        for row in rows:
            row.setdefault("in_library", True)
            row["in_library"] = bool(row["in_library"])
        return rows

    def list_communities(self, k: int = 20) -> list[dict[str, Any]]:  # largest first
        """The graph's communities: groups of linked papers, named by their typical concepts."""
        query = (
            select(communities)
            .order_by(communities.c.size.desc(), communities.c.community_id)
            .limit(k)
        )
        with self.engine.connect() as connection:
            return [dict(row._mapping) for row in connection.execute(query)]

    def stats(self) -> dict[str, Any]:  # sizes and versions, for the health check and agents
        """Describe the library: versions, counts, collection, embedder and graph index."""
        with self.engine.connect() as connection:

            def count(table: Table) -> int:
                """Rows in one table."""
                return connection.execute(select(func.count()).select_from(table)).scalar_one()

            counts = {
                "papers": count(papers),
                "citations": count(citations),
                "concepts": count(concepts),
                "graph_links": count(paper_edges) // 2,  # each link is stored both ways
                "communities": count(communities),
            }
        library = read_manifest(self.library_dir)
        graph_file = self.library_dir.parent / "processed" / GRAPH_FILE
        graph = (
            Manifest.model_validate_json(graph_file.read_text()) if graph_file.exists() else None
        )
        return {
            "library_version": library.version_id,
            "index_version": self.index.version_id,
            "graph_version": graph.version_id if graph else None,
            "collection": self.index.params["collection"],
            "embedder": self.embedder.name,
            "chunks": self.collection.count(),
            **counts,
        }
