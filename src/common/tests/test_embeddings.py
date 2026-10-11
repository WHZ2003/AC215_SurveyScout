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
