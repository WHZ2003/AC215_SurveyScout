"""Collect paper metadata from the public arXiv API, one page at a time, politely.

The API answers Atom XML. arXiv asks clients to wait about three seconds between requests, so
the client sleeps between pages and retries a failed page with a growing pause.
"""

import logging
import time
from collections.abc import Iterator
from datetime import date, datetime

import httpx
from defusedxml import ElementTree

from surveyscout_common.records import PaperRecord

log = logging.getLogger(__name__)

API_URL = "https://export.arxiv.org/api/query"
USER_AGENT = "SurveyScout/0.1 (AC215 course project)"
ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"


def build_query(
    categories: list[str],  # arXiv categories such as cs.CL; a paper in any of them matches
    date_from: date | None = None,  # first submission day to include
    date_to: date | None = None,  # last submission day to include
) -> str:  # the search_query parameter of the API
    """Build an arXiv search query for papers in some categories, submitted in a date range."""
    if not categories:
        raise ValueError("At least one arXiv category is required")
    joined = " OR ".join(f"cat:{c}" for c in categories)
    query = f"({joined})" if len(categories) > 1 else joined
    if date_from or date_to:
        start = (date_from or date(1991, 1, 1)).strftime("%Y%m%d") + "0000"
        end = (date_to or date.today()).strftime("%Y%m%d") + "2359"
        query += f" AND submittedDate:[{start} TO {end}]"
    return query


def _to_date(text: str | None) -> date | None:
    """Read an Atom timestamp such as 2024-01-03T18:59:59Z as a date."""
    if not text:
        return None
    return datetime.fromisoformat(text.strip().replace("Z", "+00:00")).date()


def parse_feed(xml_text: str) -> tuple[list[PaperRecord], int]:
    """Turn one Atom page into paper records, and read how many results the query has in total."""
    root = ElementTree.fromstring(xml_text)
    total = int(root.findtext(f"{OPENSEARCH}totalResults") or 0)
    records: list[PaperRecord] = []
    for entry in root.findall(f"{ATOM}entry"):
        entry_id = entry.findtext(f"{ATOM}id") or ""
        if "/abs/" not in entry_id:
            continue  # the API reports query errors as an entry without a paper id
        categories = [c.get("term") or "" for c in entry.findall(f"{ATOM}category")]
        categories = [c for c in categories if c]
        primary = entry.find(f"{ARXIV}primary_category")
        records.append(
            PaperRecord(
                arxiv_id=entry_id.split("/abs/")[-1],
                title=entry.findtext(f"{ATOM}title") or "",
                abstract=entry.findtext(f"{ATOM}summary") or "",
                authors=[a.findtext(f"{ATOM}name") or "" for a in entry.findall(f"{ATOM}author")],
                categories=categories,
                primary_category=primary.get("term") if primary is not None else None,
                published=_to_date(entry.findtext(f"{ATOM}published")),
                updated=_to_date(entry.findtext(f"{ATOM}updated")),
                doi=entry.findtext(f"{ARXIV}doi"),
                journal_ref=entry.findtext(f"{ARXIV}journal_ref"),
                comment=entry.findtext(f"{ARXIV}comment"),
                source="arxiv-api",
            )
        )
    return records, total


class ArxivClient:
    """Page through arXiv search results with a pause between requests and retries on failure."""

    def __init__(
        self,
        client: httpx.Client | None = None,  # injected in tests; a new client otherwise
        delay_seconds: float = 3.0,  # pause between pages, as arXiv asks
        retries: int = 3,  # attempts per page before giving up
    ) -> None:
        """Create the client."""
        self._client = client or httpx.Client(
            timeout=60, headers={"User-Agent": USER_AGENT}, follow_redirects=True
        )
        self.delay_seconds = delay_seconds
        self.retries = retries

    def _get(self, params: dict[str, str | int]) -> str:  # one Atom page
        """Fetch one page, retrying network errors and server errors with a growing pause."""
        for attempt in range(1, self.retries + 1):
            try:
                response = self._client.get(API_URL, params=params)
                response.raise_for_status()
                return response.text
            except (httpx.TransportError, httpx.HTTPStatusError) as error:
                if attempt == self.retries:
                    raise
                pause = max(self.delay_seconds, 1.0) * 2 * attempt
                log.warning("arXiv request failed (%s); retry %d in %.0fs", error, attempt, pause)
                time.sleep(pause)
        raise AssertionError("unreachable")  # pragma: no cover

    def search(
        self,
        query: str,  # from build_query
        max_results: int,  # stop after this many records
        page_size: int = 200,  # records per request
    ) -> Iterator[PaperRecord]:  # newest submissions first
        """Yield records for a query, page by page, newest submissions first."""
        start, yielded, empty_pages = 0, 0, 0
        while yielded < max_results:
            size = min(page_size, max_results - yielded)
            params: dict[str, str | int] = {
                "search_query": query,
                "start": start,
                "max_results": size,
                "sortBy": "submittedDate",
                "sortOrder": "descending",
            }
            records, total = parse_feed(self._get(params))
            log.info("arXiv page start=%d: %d records of %d", start, len(records), total)
            if not records:
                # arXiv sometimes answers an empty page in the middle of a result set: ask again
                if start < total and empty_pages < 2:
                    empty_pages += 1
                    time.sleep(self.delay_seconds)
                    continue
                break
            for record in records:
                yield record
                yielded += 1
                if yielded >= max_results:
                    return
            start += len(records)
            if start >= total:
                return
            time.sleep(self.delay_seconds)
