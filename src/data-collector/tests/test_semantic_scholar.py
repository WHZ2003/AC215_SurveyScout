import json

import httpx

from collector.semantic_scholar import SemanticScholarClient

PAPER = {
    "paperId": "p1",
    "externalIds": {"ArXiv": "2412.01234"},
    "references": [
        {"paperId": "r1", "externalIds": {"ArXiv": "1706.03762"}, "title": "Attention"},
        {"paperId": "r2", "externalIds": {"DOI": "10.1/x"}, "title": "A journal paper"},
        {"paperId": "r3", "externalIds": None, "title": None},
    ],
}


def make_client(responses, batch_size=100):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content))
        status, body = responses.pop(0)
        return httpx.Response(status, json=body)

    http = httpx.Client(transport=httpx.MockTransport(handler))
    return SemanticScholarClient(client=http, batch_size=batch_size, delay_seconds=0), requests


def test_references_become_edges_and_unknown_papers_are_skipped():
    client, requests = make_client([(200, [PAPER, None])])
    edges = list(client.references(["2412.01234", "2412.99999"]))
    assert requests[0] == {"ids": ["ARXIV:2412.01234", "ARXIV:2412.99999"]}
    assert [(e.cited_arxiv_id, e.cited_s2_id) for e in edges] == [
        ("1706.03762", "r1"),
        (None, "r2"),
        (None, "r3"),
    ]


def test_batches_split_the_ids():
    client, requests = make_client([(200, [None]), (200, [None])], batch_size=1)
    assert list(client.references(["a", "b"])) == []
    assert len(requests) == 2


def test_rate_limit_is_retried(monkeypatch):
    monkeypatch.setattr("collector.semantic_scholar.time.sleep", lambda _: None)
    client, requests = make_client([(429, {}), (200, [PAPER])])
    assert len(list(client.references(["2412.01234"]))) == 3
    assert len(requests) == 2


def test_a_batch_that_keeps_failing_is_skipped_and_listed(monkeypatch):
    monkeypatch.setattr("collector.semantic_scholar.time.sleep", lambda _: None)
    client, requests = make_client([(503, {})] * 6 + [(200, [PAPER])], batch_size=1)
    edges = list(client.references(["2412.00000", "2412.01234"]))
    assert len(edges) == 3  # the second batch still counts
    assert client.failed_ids == ["2412.00000"]
    assert len(requests) == 7


def test_backoff_doubles_honours_retry_after_and_is_capped(monkeypatch):
    pauses = []
    monkeypatch.setattr("collector.semantic_scholar.time.sleep", pauses.append)
    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 2:
            return httpx.Response(429, headers={"Retry-After": "30"})
        return httpx.Response(429) if len(requests) < 5 else httpx.Response(200, json=[None])

    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = SemanticScholarClient(client=http, delay_seconds=1, max_pause=20)
    assert list(client.references(["2412.01234"])) == []
    assert pauses == [2, 20, 8, 16]  # 2^n, Retry-After 30 capped at 20, then 2^n again


def test_a_client_error_is_not_retried(monkeypatch):
    client, requests = make_client([(400, {})])
    assert list(client.references(["bad"])) == []
    assert client.failed_ids == ["bad"] and len(requests) == 1
