import math

import pytest

from surveyscout_common.embeddings import HashingEmbedder, available_embedders, make_embedder


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def test_hashing_vectors_have_unit_length_and_fixed_dimension():
    embedder = HashingEmbedder(dimension=64)
    vectors = embedder.embed_documents(["retrieval augmented generation", "graph neural networks"])
    assert all(len(v) == 64 for v in vectors)
    assert all(math.isclose(sum(x * x for x in v), 1.0) for v in vectors)


def test_hashing_is_deterministic_and_query_matches_document_space():
    embedder = HashingEmbedder()
    text = "long context retrieval benchmarks"
    assert embedder.embed_query(text) == embedder.embed_documents([text])[0]


def test_hashing_scores_shared_words_higher():
    embedder = HashingEmbedder()
    query = embedder.embed_query("long context retrieval")
    near = embedder.embed_query("retrieval over long context windows")
    far = embedder.embed_query("protein folding with diffusion")
    assert cosine(query, near) > cosine(query, far)


def test_empty_text_gives_zero_vector():
    assert set(HashingEmbedder(dimension=8).embed_query("")) == {0.0}


def test_factory_knows_every_embedder_and_rejects_others():
    assert available_embedders() == ["hashing", "minilm", "openai", "vertex"]
    assert make_embedder("hashing-256").name == "hashing-256"
    with pytest.raises(ValueError, match="Unknown embedder"):
        make_embedder("word2vec")


# The model-backed embedders, with their client libraries replaced by fakes: no network, no keys,
# and no optional dependency needed (they are in the `embeddings` extra, not in this test env).
def fake_module(monkeypatch, name, **attributes):
    """Install a stand-in module under `name`, and stand-in parents where none is imported."""
    import sys
    from types import ModuleType

    module = ModuleType(name)
    for key, value in attributes.items():
        setattr(module, key, value)
    monkeypatch.setitem(sys.modules, name, module)
    parent, _, child = name.rpartition(".")
    if parent:
        if parent not in sys.modules:
            fake_module(monkeypatch, parent)
        monkeypatch.setattr(sys.modules[parent], child, module, raising=False)


def test_minilm_batches_documents_through_the_onnx_model(monkeypatch):
    calls = []

    class Onnx:
        def __call__(self, texts):
            calls.append(len(texts))
            return [[1, 0, 0] for _ in texts]

    fake_module(monkeypatch, "chromadb.utils.embedding_functions", ONNXMiniLM_L6_V2=Onnx)
    embedder = make_embedder("minilm")
    assert embedder.embed_documents(["t"] * 130) == [[1.0, 0.0, 0.0]] * 130
    assert calls == [64, 64, 2]
    assert embedder.embed_query("q") == [1.0, 0.0, 0.0]
    assert (embedder.name, embedder.dimension) == ("minilm", 384)


def test_openai_embedder_sends_256_texts_per_request(monkeypatch):
    from types import SimpleNamespace

    requests = []

    class Embeddings:
        def create(self, model, input):  # noqa: A002 - the OpenAI client's own parameter name
            requests.append((model, len(input)))
            return SimpleNamespace(data=[SimpleNamespace(embedding=[0.5]) for _ in input])

    class OpenAI:
        embeddings = Embeddings()

    fake_module(monkeypatch, "openai", OpenAI=OpenAI)
    embedder = make_embedder("openai")
    assert len(embedder.embed_documents(["t"] * 300)) == 300
    assert requests == [("text-embedding-3-small", 256), ("text-embedding-3-small", 44)]
    assert embedder.embed_query("q") == [0.5]


def test_vertex_embedder_asks_for_256_dimensions(monkeypatch):
    from types import SimpleNamespace

    seen = {}

    class Models:
        def embed_content(self, model, contents, config):
            seen.update(model=model, size=len(contents), config=config)
            return SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1]) for _ in contents])

    class Client:
        def __init__(self, vertexai, project, location):
            seen.update(vertexai=vertexai, project=project, location=location)
            self.models = Models()

    class EmbedContentConfig:
        def __init__(self, output_dimensionality):
            self.output_dimensionality = output_dimensionality

    fake_module(monkeypatch, "google.genai", Client=Client)
    fake_module(monkeypatch, "google.genai.types", EmbedContentConfig=EmbedContentConfig)
    monkeypatch.setenv("GCP_PROJECT", "ac215-test")
    embedder = make_embedder("vertex")
    assert embedder.embed_query("q") == [0.1]
    assert seen["model"] == "gemini-embedding-001" and seen["config"].output_dimensionality == 256
    assert (seen["vertexai"], seen["project"], seen["location"]) == (
        True,
        "ac215-test",
        "us-central1",
    )
