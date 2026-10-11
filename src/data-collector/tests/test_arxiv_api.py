from datetime import date
from pathlib import Path

import httpx
import pytest

from collector.arxiv_api import ArxivClient, build_query, parse_feed

FEED = (Path(__file__).parent / "fixtures" / "arxiv_feed.xml").read_text()
EMPTY = FEED.split("<entry>")[0] + "</feed>"


def test_build_query_joins_categories_and_dates():
    query = build_query(["cs.CL", "cs.LG"], date(2024, 1, 1), date(2024, 12, 31))
    assert query == "(cat:cs.CL OR cat:cs.LG) AND submittedDate:[202401010000 TO 202412312359]"


def test_build_query_single_category_without_dates():
    assert build_query(["cs.CL"]) == "cat:cs.CL"


def test_build_query_needs_a_category():
    with pytest.raises(ValueError, match="category"):
        build_query([])


def test_parse_feed_reads_records_and_total():
    records, total = parse_feed(FEED)
    assert total == 3
    first, second = records
    assert first.arxiv_id == "2412.01234"
    assert first.title == "Evaluating Long-Context Retrieval in Large Language Models"
    assert first.abstract == "We study how language models retrieve facts from long contexts."
    assert first.authors == ["Ada Lovelace", "Alan Turing"]
    assert (first.primary_category, first.categories) == ("cs.CL", ["cs.CL", "cs.LG"])
    assert (first.published, first.updated) == (date(2024, 12, 2), date(2024, 12, 20))
    assert (first.doi, first.comment) == ("10.1234/example", "12 pages")
    assert second.primary_category is None
    assert second.journal_ref == "Proc. Example 2025"


def test_parse_feed_skips_error_entries():
    error = FEED.replace("http://arxiv.org/abs/2412.05678v1", "http://arxiv.org/api/errors#bad")
    assert [r.arxiv_id for r in parse_feed(error)[0]] == ["2412.01234"]


def client_answering(*pages, statuses=None):
    calls = []
    statuses = list(statuses or [])

    def handler(request):
        calls.append(dict(request.url.params))
        status = statuses.pop(0) if statuses else 200
        if status != 200:
            return httpx.Response(status)
        return httpx.Response(200, text=pages[min(len(calls) - 1, len(pages) - 1)])

    http = httpx.Client(transport=httpx.MockTransport(handler))
    return ArxivClient(client=http, delay_seconds=0), calls


def test_search_stops_at_max_results():
    client, calls = client_answering(FEED)
    records = list(client.search("cat:cs.CL", max_results=1, page_size=2))
    assert [r.arxiv_id for r in records] == ["2412.01234"]
    assert calls[0]["max_results"] == "1"


def test_search_pages_until_total_is_reached():
    client, calls = client_answering(FEED, FEED)
    records = list(client.search("cat:cs.CL", max_results=10, page_size=2))
    assert len(records) == 4
    assert [c["start"] for c in calls] == ["0", "2"]


def test_search_retries_an_empty_page_then_stops():
    client, calls = client_answering(EMPTY)
    assert list(client.search("cat:cs.CL", max_results=5)) == []
    # the header says 3 results but the page is empty: ask twice more, then stop
    assert len(calls) == 3


def test_get_retries_server_errors(monkeypatch):
    monkeypatch.setattr("collector.arxiv_api.time.sleep", lambda _: None)
    client, calls = client_answering(FEED, statuses=[503])
    assert len(list(client.search("cat:cs.CL", max_results=2, page_size=2))) == 2
    assert len(calls) == 2


def test_get_gives_up_after_retries(monkeypatch):
    monkeypatch.setattr("collector.arxiv_api.time.sleep", lambda _: None)
    client, _ = client_answering(FEED, statuses=[500, 500, 500])
    with pytest.raises(httpx.HTTPStatusError):
        list(client.search("cat:cs.CL", max_results=2))
