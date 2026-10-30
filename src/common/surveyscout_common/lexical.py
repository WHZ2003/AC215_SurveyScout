"""Keyword search: Okapi BM25 over each paper's title and abstract, the lexical half of hybrid RAG.

Embeddings match meaning but blur exact terms. A benchmark name, an acronym or a method (RULER,
LongBench, QLoRA) can sit far from the query in vector space while sharing the very word. BM25
scores the shared words instead: rare words count more (idf), repeated words count with
diminishing returns (k1), and long documents are discounted (b).

The index is built in memory from the papers table when the library is first searched. Five
hundred abstracts take milliseconds; a few hundred thousand still fit in memory, and beyond that
the same scoring is available as PostgreSQL full-text search.
"""

import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

_TOKEN = re.compile(r"[a-z0-9]+")

# Words that carry no topic; dropping them keeps "how is X evaluated" from matching every paper
STOPWORDS = frozenset(
    """a about after all also an and any are as at be been but by can could do does for from has
    have how however if in into is it its may more most not of on or our over such than that the
    their them then there these they this those through to under using via was we were what when
    where which while who why will with within without would""".split()  # noqa: SIM905
)


def tokenize(text: str) -> list[str]:
    """Lower-case words and numbers, without stopwords and one-character tokens."""
    return [t for t in _TOKEN.findall(text.lower()) if len(t) > 1 and t not in STOPWORDS]


@dataclass
class BM25:
    """An inverted index scored with Okapi BM25."""

    k1: float = 1.5  # how quickly repeated words stop adding to the score
    b: float = 0.75  # how much a long document is discounted
    ids: list[str] = field(default_factory=list)
    lengths: list[int] = field(default_factory=list)
    postings: dict[str, list[tuple[int, int]]] = field(default_factory=dict)  # term -> (doc, tf)

    @classmethod
    def build(cls, documents: Iterable[tuple[str, str]]) -> "BM25":
        """Index (id, text) pairs."""
        index = cls()
        postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for doc_id, text in documents:
            counts = Counter(tokenize(text))
            position = len(index.ids)
            index.ids.append(doc_id)
            index.lengths.append(sum(counts.values()))
            for term, frequency in counts.items():
                postings[term].append((position, frequency))
        index.postings = dict(postings)
        return index

    def search(
        self,
        query: str,
        k: int,
        allowed: set[str] | None = None,  # only these ids may be returned (metadata filters)
    ) -> list[tuple[str, float]]:  # (id, score), best first
        """Score every document that shares a word with the query."""
        count = len(self.ids)
        if count == 0:
            return []
        average = sum(self.lengths) / count or 1.0
        scores: dict[int, float] = defaultdict(float)
        for term in set(tokenize(query)):
            hits = self.postings.get(term, [])
            if not hits:
                continue
            idf = math.log(1 + (count - len(hits) + 0.5) / (len(hits) + 0.5))
            for doc, frequency in hits:
                length = 1 - self.b + self.b * self.lengths[doc] / average
                scores[doc] += idf * frequency * (self.k1 + 1) / (frequency + self.k1 * length)
        ranked = sorted(scores.items(), key=lambda item: (-item[1], self.ids[item[0]]))
        found = [(self.ids[doc], round(score, 4)) for doc, score in ranked]
        return [hit for hit in found if allowed is None or hit[0] in allowed][:k]


def reciprocal_rank_fusion(
    *rankings: list[str],  # ids, best first, from each retriever
    k: int = 60,  # the usual constant: damps the head so one list cannot dominate
) -> dict[str, float]:  # id -> fused score
    """Sum 1 / (k + rank) over the rankings an id appears in (Cormack, Clarke and Buettcher)."""
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] += 1.0 / (k + rank)
    return dict(scores)
