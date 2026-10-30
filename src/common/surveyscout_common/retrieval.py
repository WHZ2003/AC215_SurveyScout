"""Exact, paper-level retrieval over a shared chunk set for controlled ablations."""

from dataclasses import dataclass
from datetime import date
from typing import Any

import numpy as np
from scipy.sparse import csr_matrix

from surveyscout_common.lexical import BM25, reciprocal_rank_fusion
from surveyscout_common.qwen import DualVector

PROFILES = {
    "S1": ("bm25",),
    "S2": ("minilm",),
    "S3": ("qwen_sparse",),
    "S4": ("qwen_dense",),
    "H1": ("bm25", "minilm"),
    "H2": ("bm25", "qwen_dense"),
    "H3": ("qwen_sparse", "minilm"),
    "H4": ("qwen_sparse", "qwen_dense"),
}


@dataclass(frozen=True)
class Filter:
    """Eligibility applied before ranking; dates use strict v1 historical cutoffs."""

    cutoff_date: str | None = None
    excluded: frozenset[str] = frozenset()
    year_min: int | None = None
    year_max: int | None = None
    categories: tuple[str, ...] = ()

    def accepts(self, paper: dict) -> bool:
        """Require published AND updated before cutoff; missing dates fail closed."""
        if paper["arxiv_id"] in self.excluded:
            return False
        if self.categories and paper.get("primary_category") not in self.categories:
            return False
        published = paper.get("published")
        year = int(published[:4]) if published else None
        if self.year_min is not None and (year is None or year < self.year_min):
            return False
        if self.year_max is not None and (year is None or year > self.year_max):
            return False
        if self.cutoff_date:
            cutoff = date.fromisoformat(self.cutoff_date)
            if any(
                not paper.get(k) or date.fromisoformat(paper[k]) >= cutoff
                for k in ("published", "updated")
            ):
                return False
        return True


def normalized(values: list | np.ndarray) -> np.ndarray:
    """Validate nonzero dense rows, then normalize for cosine inner products."""
    array = np.asarray(values, dtype=np.float32)
    if array.ndim != 2 or not array.shape[1] or not np.isfinite(array).all():
        raise ValueError("Dense matrix must have finite, fixed-dimensional rows")
    lengths = np.linalg.norm(array, axis=1, keepdims=True)
    if np.any(lengths == 0):
        raise ValueError("Zero dense vector")
    return array / lengths


class ExactRetriever:
    """Shared text, max-chunk paper aggregation and deterministic ties for all eight profiles."""

    def __init__(
        self,
        papers: list[dict],
        chunks: list[dict],
        minilm: list | np.ndarray,
        qwen_dense: list | np.ndarray,
        qwen_sparse: list[dict[int, float]],
    ) -> None:
        """Build independent dense matrices and a compressed-vocabulary sparse matrix."""
        self.papers = {p["arxiv_id"]: p for p in papers}
        self.chunks = chunks
        if len(self.papers) != len(papers) or not papers or not chunks:
            raise ValueError("Empty corpus or duplicate paper IDs")
        if len({c["id"] for c in chunks}) != len(chunks):
            raise ValueError("Duplicate chunk IDs")
        if {c["arxiv_id"] for c in chunks} != set(self.papers):
            raise ValueError("Chunks and corpus membership differ")
        self.matrices = {"minilm": normalized(minilm), "qwen_dense": normalized(qwen_dense)}
        if any(len(m) != len(chunks) for m in self.matrices.values()) or len(qwen_sparse) != len(
            chunks
        ):
            raise ValueError("Embedding rows and chunks differ")
        self.lexical = BM25.build((c["id"], c["text"]) for c in chunks)
        self.vocabulary = {
            term: i for i, term in enumerate(sorted({t for row in qwen_sparse for t in row}))
        }
        indices, data, indptr = [], [], [0]
        for row in qwen_sparse:
            for term, value in sorted(row.items()):
                if not isinstance(term, int) or term < 0 or not np.isfinite(value) or value < 0:
                    raise ValueError("Invalid sparse matrix entry")
                indices.append(self.vocabulary[term])
                data.append(value)
            indptr.append(len(data))
        self.sparse = csr_matrix(
            (data, indices, indptr), shape=(len(chunks), len(self.vocabulary)), dtype=np.float32
        )
        self.chunk_positions = {c["id"]: i for i, c in enumerate(chunks)}

    def _rank(
        self, scores: dict[int, float], allowed: set[str], depth: int, route: str
    ) -> list[dict]:
        best = {}
        for position, score in scores.items():
            chunk = self.chunks[position]
            pid = chunk["arxiv_id"]
            if pid not in allowed:
                continue
            candidate = (float(score), chunk["id"], chunk["text"])
            if pid not in best or (-candidate[0], candidate[1]) < (-best[pid][0], best[pid][1]):
                best[pid] = candidate
        ranked = sorted(best, key=lambda pid: (-best[pid][0], pid))[:depth]
        return [
            {
                "arxiv_id": pid,
                "score": best[pid][0],
                "chunk_id": best[pid][1],
                "snippet": best[pid][2],
                "route": route,
            }
            for pid in ranked
        ]

    def routes(
        self,
        query: str,
        mini_query: list[float] | None,
        qwen_query: DualVector | None,
        filters: Filter,
        depth: int = 100,
        routes: tuple[str, ...] = tuple(PROFILES["H1"]),
    ) -> dict[str, list[dict]]:
        """Score only requested routes; pure lexical queries never need a model request."""
        if (
            depth < 1
            or not query.strip()
            or not set(routes) <= {"bm25", "minilm", "qwen_dense", "qwen_sparse"}
        ):
            raise ValueError("Invalid routes, depth or query")
        allowed = {pid for pid, paper in self.papers.items() if filters.accepts(paper)}
        result = {}
        for route in routes:
            if route == "bm25":
                hits = self.lexical.search(query, len(self.chunks))
                scores = {self.chunk_positions[cid]: score for cid, score in hits}
            elif route == "qwen_sparse":
                if qwen_query is None:
                    raise ValueError("Missing Qwen query vector")
                vector = np.zeros(len(self.vocabulary), dtype=np.float32)
                for term, value in qwen_query.sparse.items():
                    if term in self.vocabulary:
                        vector[self.vocabulary[term]] = value
                values = self.sparse @ vector
                scores = {int(i): float(values[i]) for i in np.flatnonzero(values > 0)}
            else:
                query_vector = (
                    mini_query if route == "minilm" else qwen_query.dense if qwen_query else None
                )
                if query_vector is None:
                    raise ValueError(f"Missing {route} query vector")
                vector = normalized([query_vector])[0]
                matrix = self.matrices[route]
                if matrix.shape[1] != len(vector):
                    raise ValueError("Query/document dimension mismatch")
                positions = [i for i, c in enumerate(self.chunks) if c["arxiv_id"] in allowed]
                # Block matrix products avoid another full-size corpus copy for per-query filters.
                scores = {}
                for start in range(0, len(positions), 4096):
                    batch = positions[start : start + 4096]
                    scores.update(zip(batch, (matrix[batch] @ vector).tolist(), strict=True))
            result[route] = self._rank(scores, allowed, depth, route)
        return result

    def combine(
        self, rankings: dict[str, list[dict]], profile: str, k: int = 20, rrf_k: int = 60
    ) -> list[dict]:
        """Fuse paper ranks, preserving original scores and provenance separately."""
        if profile not in PROFILES or k < 1 or rrf_k < 1:
            raise ValueError("Invalid profile, k or RRF constant")
        routes = PROFILES[profile]
        lists = [rankings[r] for r in routes]
        fused = reciprocal_rank_fusion(*[[h["arxiv_id"] for h in hits] for hits in lists], k=rrf_k)
        if len(routes) == 1:
            fused = {h["arxiv_id"]: h["score"] for h in lists[0]}
        by_route = {
            r: {h["arxiv_id"]: (i, h) for i, h in enumerate(rankings[r], 1)} for r in routes
        }
        results = []
        for pid in sorted(fused, key=lambda pid: (-fused[pid], pid))[:k]:
            sources = {r: by_route[r][pid] for r in routes if pid in by_route[r]}
            hit = next(iter(sources.values()))[1]
            paper = self.papers[pid]
            results.append(
                {
                    "arxiv_id": pid,
                    "title": paper["title"],
                    "year": int(paper["published"][:4]) if paper.get("published") else None,
                    "primary_category": paper.get("primary_category"),
                    "snippet": hit["snippet"],
                    "chunk_id": hit["chunk_id"],
                    "score": fused[pid],
                    "profile": profile,
                    "found_by": list(sources),
                    "signals": list(sources),
                    "ranks": {r: v[0] for r, v in sources.items()},
                    "route_scores": {r: v[1]["score"] for r, v in sources.items()},
                }
            )
        return results

    def search(
        self,
        query: str,
        profile: str,
        filters: Filter,
        mini_query: list[float] | None = None,
        qwen_query: DualVector | None = None,
        k: int = 20,
        depth: int = 100,
        rrf_k: int = 60,
    ) -> list[dict[str, Any]]:
        """Return deterministic paper-level results from one explicit ablation profile."""
        if profile not in PROFILES or depth < k:
            raise ValueError("Unknown profile or depth smaller than k")
        rankings = self.routes(query, mini_query, qwen_query, filters, depth, PROFILES[profile])
        return self.combine(rankings, profile, k, rrf_k)
