"""Read the Kaggle arXiv metadata snapshot (one JSON object per line) into paper records.

The snapshot (kaggle.com/datasets/Cornell-University/arxiv) covers every arXiv paper. It is the
source for building the full corpus at scale; the arXiv API source is enough for the MS2 sample.
"""

import json
from collections.abc import Iterator
from datetime import date
from email.utils import parsedate_to_datetime
from pathlib import Path

from surveyscout_common.records import PaperRecord


def _first_version_date(row: dict) -> date | None:
    """Date of version 1, from strings such as 'Mon, 2 Apr 2007 19:18:42 GMT'."""
    versions = row.get("versions") or []
    if not versions:
        return None
    return parsedate_to_datetime(versions[0]["created"]).date()


def _authors(row: dict) -> list[str]:
    """Author names, from the parsed [last, first, suffix] triples when present."""
    parsed = row.get("authors_parsed") or []
    names = [" ".join(p for p in (first, last, *rest) if p) for last, first, *rest in parsed]
    return names or [row.get("authors", "")]


def read_snapshot(
    path: Path,  # the downloaded arxiv-metadata-oai-snapshot.json
    categories: list[str],  # keep papers in any of these categories; empty keeps all
    date_from: date | None = None,  # keep papers first submitted on or after this day
    date_to: date | None = None,  # keep papers first submitted on or before this day
    max_results: int | None = None,  # stop after this many records
) -> Iterator[PaperRecord]:  # the matching papers, in file order
    """Stream the snapshot and yield the papers that match the filters."""
    wanted = set(categories)
    count = 0
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            row_categories = (row.get("categories") or "").split()
            if wanted and not wanted.intersection(row_categories):
                continue
            published = _first_version_date(row)
            if date_from and (published is None or published < date_from):
                continue
            if date_to and (published is None or published > date_to):
                continue
            updated = row.get("update_date")
            yield PaperRecord(
                arxiv_id=row["id"],
                title=row.get("title", ""),
                abstract=row.get("abstract", ""),
                authors=_authors(row),
                categories=row_categories,
                primary_category=row_categories[0] if row_categories else None,
                published=published,
                updated=date.fromisoformat(updated) if updated else None,
                doi=row.get("doi"),
                journal_ref=row.get("journal-ref"),
                comment=row.get("comments"),
                source="kaggle-snapshot",
            )
            count += 1
            if max_results is not None and count >= max_results:
                return
