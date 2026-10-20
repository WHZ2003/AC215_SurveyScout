"""Collect citation edges from the Semantic Scholar Graph API.

For each paper in a snapshot, the batch endpoint returns the papers it references, with their
external ids. A reference with an arXiv id becomes an edge of the citation graph; the others keep
their Semantic Scholar id and title. The same edges later give the gold sets of the evaluation:
a survey paper's references are the papers a good literature review should find.
"""

import logging
import time
from collections.abc import Iterator, Sequence

import httpx

from surveyscout_common.records import CitationEdge

log = logging.getLogger(__name__)

BATCH_URL = "https://api.semanticscholar.org/graph/v1/paper/batch"
FIELDS = "externalIds,references.externalIds,references.title"
RETRY_STATUSES = {429, 500, 502, 503, 504}


class SemanticScholarClient:
    """Fetch references in batches, with a pause between batches and retries when rate-limited.

    Without an API key every caller shares one rate limit, so 429 answers are routine. A batch is
    retried with exponential backoff (or the server's Retry-After); a batch that still fails is
    skipped and its papers are listed in `failed_ids`, so one bad minute costs those papers'
    references and not the whole snapshot.
    """

    def __init__(
        self,
        client: httpx.Client | None = None,  # injected in tests; a new client otherwise
        api_key: str | None = None,  # optional; raises the rate limit (S2_API_KEY)
        batch_size: int = 100,  # papers per request; the API accepts up to 500
        delay_seconds: float = 1.1,  # pause between batches
        retries: int = 6,  # attempts per batch before skipping it
        max_pause: float = 60.0,  # longest wait between two attempts, in seconds
    ) -> None:
        """Create the client."""
        headers = {"x-api-key": api_key} if api_key else {}
        self._client = client or httpx.Client(timeout=60, headers=headers)
        self.batch_size = batch_size
        self.delay_seconds = delay_seconds
        self.retries = retries
        self.max_pause = max_pause
        self.failed_ids: list[str] = []

    def _post(self, ids: list[str]) -> list[dict | None]:  # one entry per id, None if unknown
        """Request one batch, waiting and retrying when the API is rate-limited or failing."""
        for attempt in range(1, self.retries + 1):
            response = self._client.post(BATCH_URL, params={"fields": FIELDS}, json={"ids": ids})
            if response.status_code not in RETRY_STATUSES:
                response.raise_for_status()
                return response.json()
            if attempt == self.retries:
                response.raise_for_status()
            pause = max(self.delay_seconds, 1.0) * 2**attempt
            retry_after = response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                pause = max(pause, float(retry_after))
            pause = min(pause, self.max_pause)
            log.warning("Semantic Scholar answered %d; retry in %.0fs", response.status_code, pause)
            time.sleep(pause)
        raise AssertionError("unreachable")  # pragma: no cover

    def references(
        self,
        arxiv_ids: Sequence[str],  # papers whose references we want
    ) -> Iterator[CitationEdge]:  # one edge per reference
        """Yield one citation edge per reference of each paper."""
        for start in range(0, len(arxiv_ids), self.batch_size):
            batch = list(arxiv_ids[start : start + self.batch_size])
            try:
                papers = self._post([f"ARXIV:{arxiv_id}" for arxiv_id in batch])
            except httpx.HTTPError as error:
                log.error("Semantic Scholar batch %d skipped after retries: %s", start, error)
                self.failed_ids.extend(batch)
                continue
            found = 0
            for arxiv_id, paper in zip(batch, papers, strict=True):
                if not paper:
                    continue
                found += 1
                for reference in paper.get("references") or []:
                    external = reference.get("externalIds") or {}
                    yield CitationEdge(
                        citing_arxiv_id=arxiv_id,
                        cited_arxiv_id=external.get("ArXiv"),
                        cited_s2_id=reference.get("paperId"),
                        cited_title=reference.get("title"),
                    )
            log.info("Semantic Scholar batch %d: %d of %d papers found", start, found, len(batch))
            if start + self.batch_size < len(arxiv_ids):
                time.sleep(self.delay_seconds)
