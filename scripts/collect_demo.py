"""Collect a documented small real-paper corpus from public arXiv abstract pages.

This explicit-id demo is separate from the main API collector, useful when search is limited.
No synthetic records or inferred citation edges are added.
"""

import os
import time
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path

import httpx

IDS = [
    "2005.11401",
    "2004.04906",
    "2002.08909",
    "2310.11511",
    "2307.03172",
    "2308.14508",
    "2404.06654",
    "2407.16833",
    "2312.10997",
    "2309.15217",
    "2305.06983",
    "2212.10554",
    "2203.02155",
    "1706.03762",
    "1810.04805",
]


class Metadata(HTMLParser):
    """Read arXiv's citation metadata without scraping article body text."""

    def __init__(self) -> None:
        """Initialize metadata lists."""
        super().__init__()
        self.values: dict[str, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Collect metadata tags."""
        if tag == "meta":
            row = dict(attrs)
            key = row.get("name") or row.get("property")
            if key and row.get("content"):
                self.values.setdefault(key, []).append(row["content"])


def main() -> None:
    """Fetch and snapshot the fixed paper list; cache source HTML locally."""
    if os.environ.get("SURVEYSCOUT_CONTAINER") != "1":
        raise SystemExit(
            "Run this script inside the data-collector container; see docs/local_run.md"
        )
    from collector.snapshots import write_papers
    from surveyscout_common.records import PaperRecord

    data = Path(os.environ.get("DATA_DIR", "/data"))
    cache = data / "arxiv-html"
    cache.mkdir(parents=True, exist_ok=True)
    records = []
    with httpx.Client(timeout=45, follow_redirects=True) as client:
        for arxiv_id in IDS:
            path = cache / f"{arxiv_id}.html"
            if not path.exists():
                response = client.get(f"https://arxiv.org/abs/{arxiv_id}")
                response.raise_for_status()
                path.write_text(response.text, encoding="utf-8")
                time.sleep(3)
            parser = Metadata()
            parser.feed(path.read_text(encoding="utf-8"))
            values = parser.values
            abstract = values.get("citation_abstract", values.get("og:description", [""]))[0]
            if not abstract:
                raise ValueError(f"No abstract for {arxiv_id}")
            records.append(
                PaperRecord(
                    arxiv_id=arxiv_id,
                    title=values["citation_title"][0],
                    abstract=abstract,
                    authors=values.get("citation_author", []),
                    published=datetime.strptime(values["citation_date"][0], "%Y/%m/%d").date(),
                    source="arxiv-abstract-html",
                )
            )
            print(f"Collected {arxiv_id}: {records[-1].title}", flush=True)
    manifest = write_papers(
        data / "raw/arxiv",
        records,
        {
            "source": "arxiv-abstract-html",
            "ids": IDS,
            "purpose": "local RAG/MCP smoke test; categories unavailable in metadata tags",
        },
    )
    print(manifest.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
