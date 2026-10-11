import json

import httpx
import pytest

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


def test_persistent_failure_raises(monkeypatch):
    monkeypatch.setattr("collector.semantic_scholar.time.sleep", lambda _: None)
    client, _ = make_client([(503, {})] * 4)
    with pytest.raises(httpx.HTTPStatusError):
        list(client.references(["2412.01234"]))
