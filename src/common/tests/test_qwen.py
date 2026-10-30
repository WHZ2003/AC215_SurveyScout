"""No real credentials or requests: transport and HTTP paths are entirely simulated."""

import http.client
import io
import json
import urllib.error
from dataclasses import asdict

import pytest

from surveyscout_common.qwen import DualVector, QwenEmbedder, _NoRedirect


def reply(payload):
    return {
        "request_id": "fake",
        "usage": {"total_tokens": 5},
        "output": {
            "embeddings": [
                {
                    "text_index": i,
                    "embedding": [1.0] * payload["parameters"]["dimension"],
                    "sparse_embedding": [{"index": 2, "value": 0.2}, {"index": 10, "value": 0.7}],
                }
                for i, _ in reversed(list(enumerate(payload["input"]["texts"])))
            ]
        },
    }


def test_batch_order_dedup_cache_and_query_document_separation(tmp_path):
    calls = []

    def transport(payload):
        calls.append(payload)
        return reply(payload)

    encoder = QwenEmbedder(tmp_path, dimension=64, transport=transport)
    texts = [f"text{i}" for i in range(23)]
    assert len(encoder.embed(texts + [texts[0]], "document")) == 24
    assert [len(c["input"]["texts"]) for c in calls] == [10, 10, 3]
    offline = QwenEmbedder(tmp_path, dimension=64)
    assert offline.embed_documents(texts) == [[1.0] * 64] * 23
    with pytest.raises(RuntimeError, match="disabled"):
        offline.embed_query(texts[0])
    assert encoder.embed_query(texts[0]) == [1.0] * 64
    assert calls[-1]["parameters"]["text_type"] == "query"
    assert offline.embed_query(texts[0]) == [1.0] * 64
    assert not offline.embed([], "document")


def test_instruction_dimension_endpoint_change_invalidate_cache(tmp_path):
    encoder = QwenEmbedder(tmp_path, 64, transport=reply, instruct="Retrieve papers")
    encoder.embed(["same"], "query")
    for kw in (
        {"dimension": 128, "instruct": "Retrieve papers"},
        {"dimension": 64},
        {"dimension": 64, "instruct": "Retrieve papers", "endpoint": "https://example.org/api"},
    ):
        with pytest.raises(RuntimeError, match="disabled"):
            QwenEmbedder(tmp_path, **kw).embed(["same"], "query")
    captured = []

    def fake(payload):
        captured.append(payload)
        return reply(payload)

    encoder.transport = fake
    encoder.embed(["document"], "document")
    encoder.embed(["new query"], "query")
    assert "instruct" not in captured[0]["parameters"]
    assert captured[1]["parameters"]["instruct"] == "Retrieve papers"


def test_corrupt_cache_rejected(tmp_path):
    encoder = QwenEmbedder(tmp_path, 64, transport=reply)
    encoder.embed(["test"], "document")
    path = next(tmp_path.glob("*.json"))
    record = json.loads(path.read_text())
    record["vector"]["dense"][0] = 0.5
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="checksum"):
        encoder.embed_documents(["test"])


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r["output"].update(embeddings=[]),
        lambda r: r["output"]["embeddings"][0].update(text_index=7),
        lambda r: r["output"]["embeddings"][0].update(embedding=[1.0]),
        lambda r: r["output"]["embeddings"][0].update(
            sparse_embedding=[{"index": 2, "value": 1}] * 2
        ),
    ],
)
def test_bad_batch_never_published(tmp_path, mutate):
    def fake(payload):
        result = reply(payload)
        mutate(result)
        return result

    with pytest.raises(ValueError):
        QwenEmbedder(tmp_path, 64, transport=fake).embed(["text"], "document")
    assert list(tmp_path.glob("*.json")) == []


def test_index_alias_and_interruption_resume(tmp_path):
    calls = []

    def fake(payload):
        calls.append(payload)
        if len(calls) == 2:
            raise RuntimeError("interrupted")
        result = reply(payload)
        for row in result["output"]["embeddings"]:
            row["index"] = row.pop("text_index")
        return result

    encoder = QwenEmbedder(tmp_path, 64, transport=fake)
    texts = [str(i) for i in range(11)]
    with pytest.raises(RuntimeError, match="interrupted"):
        encoder.embed_documents(texts)
    assert len(list(tmp_path.glob("*.json"))) == 10
    assert len(encoder.embed_documents(texts)) == 11
    assert len(calls[-1]["input"]["texts"]) == 1


@pytest.mark.parametrize(
    "dense,sparse",
    [
        ([0.0] * 64, {}),
        ([float("nan")] * 64, {}),
        ([True] * 64, {}),
        ([1] * 64, {-1: 1}),
        ([1] * 64, {1: -1}),
        ([1] * 64, {1: float("inf")}),
        ([1] * 64, {1: "x"}),
        ([1] * 64, {1.5: 1}),
    ],
)
def test_vector_validation(dense, sparse):
    with pytest.raises(ValueError):
        DualVector.parse(dense, sparse, 64)


def test_configuration_and_empty_input(tmp_path, monkeypatch):
    with pytest.raises(ValueError):
        QwenEmbedder(tmp_path, 384)
    for endpoint in ("http://example.org", "https://user:pass@example.org", "file:///a"):
        with pytest.raises(ValueError):
            QwenEmbedder(tmp_path, endpoint=endpoint)
    with pytest.raises(ValueError):
        QwenEmbedder(tmp_path).embed([" "], "query")
    monkeypatch.setenv("QWEN_DIMENSION", "64")
    monkeypatch.setenv("QWEN_EMBEDDING_ENDPOINT", "https://example.org/api")
    encoder = QwenEmbedder.from_env(tmp_path, allow_network=False)
    assert encoder.dimension == 64 and not encoder.allow_network
    assert asdict(DualVector.parse([1] * 64, {3: 0}, 64))["sparse"] == {}


def test_http_opt_in_and_retry(monkeypatch, tmp_path):
    encoder = QwenEmbedder(tmp_path, 64, allow_network=True)
    with pytest.raises(RuntimeError, match="KEY"):
        encoder.embed_query("q")
    encoder.api_key = "test-only"
    calls = []
    sleeps = []

    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    "https://example.org", 429, "rate", {"Retry-After": "0"}, None
                )
            return io.BytesIO(json.dumps(reply(json.loads(request.data))).encode())

    monkeypatch.setattr("urllib.request.build_opener", lambda *_: Opener())
    monkeypatch.setattr("time.sleep", sleeps.append)
    assert len(encoder.embed_query("q")) == 64
    assert len(calls) == 2 and sleeps == [0]
    assert _NoRedirect().redirect_request(None, None, 302, "", None, "https://elsewhere") is None


@pytest.mark.parametrize("code,retry", [(401, "0"), (429, "80"), (503, "bad")])
def test_http_errors_are_bounded_and_do_not_disclose_body(monkeypatch, tmp_path, code, retry):
    class Opener:
        def open(self, *args, **kwargs):
            raise urllib.error.HTTPError(
                "https://example.org", code, "secret", {"Retry-After": retry}, None
            )

    monkeypatch.setattr("urllib.request.build_opener", lambda *_: Opener())
    monkeypatch.setattr("time.sleep", lambda _: None)
    with pytest.raises(RuntimeError) as error:
        QwenEmbedder(tmp_path, 64, api_key="test", allow_network=True).embed_query("q")
    assert "secret" not in str(error.value)


def test_network_retries_are_bounded(monkeypatch, tmp_path):
    calls = []

    class Opener:
        def open(self, *args, **kwargs):
            calls.append(1)
            raise urllib.error.URLError("offline")

    monkeypatch.setattr("urllib.request.build_opener", lambda *_: Opener())
    monkeypatch.setattr("time.sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="network"):
        QwenEmbedder(tmp_path, 64, api_key="test", allow_network=True).embed_query("q")
    assert len(calls) == 4


@pytest.mark.parametrize(
    "failure",
    [
        http.client.IncompleteRead(b"partial"),
        TimeoutError(),
        ConnectionResetError(),
        json.JSONDecodeError("truncated", "{", 1),
    ],
)
def test_interrupted_response_retries_without_publishing_partial_cache(
    monkeypatch, tmp_path, failure
):
    calls = []

    class Opener:
        def open(self, request, timeout):
            calls.append(request)
            if len(calls) == 1:
                assert not list(tmp_path.glob("*.json"))
                raise failure
            return io.BytesIO(json.dumps(reply(json.loads(request.data))).encode())

    monkeypatch.setattr("urllib.request.build_opener", lambda *_: Opener())
    monkeypatch.setattr("time.sleep", lambda _: None)
    encoder = QwenEmbedder(tmp_path, 64, api_key="test", allow_network=True)
    assert len(encoder.embed_query("q")) == 64
    assert len(calls) == 2 and len(list(tmp_path.glob("*.json"))) == 1
