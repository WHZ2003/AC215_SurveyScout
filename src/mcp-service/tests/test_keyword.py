from mcp_server.keyword import BM25, reciprocal_rank_fusion, tokenize


def test_tokenize_drops_stopwords_and_single_characters():
    assert tokenize("How is LONG-context retrieval evaluated, e.g. in RULER?") == [
        "long",
        "context",
        "retrieval",
        "evaluated",
        "ruler",
    ]


DOCS = [
    ("a", "retrieval benchmarks for long context language models"),
    ("b", "retrieval augmented generation with retrieval of retrieval results"),
    ("c", "the RULER benchmark measures long context retrieval"),
]


def test_rare_words_weigh_more_than_common_ones():
    index = BM25.build(DOCS)
    # every document says retrieval; only one says ruler, so ruler decides
    assert index.search("ruler retrieval", k=3)[0][0] == "c"
    assert [doc for doc, _ in index.search("retrieval", k=3)][0] == "b"  # most occurrences
    assert index.search("diffusion", k=3) == []


def test_allowed_ids_filter_and_k_limit():
    index = BM25.build(DOCS)
    assert [d for d, _ in index.search("long context", k=5, allowed={"a"})] == ["a"]
    assert len(index.search("retrieval", k=2)) == 2
    assert BM25.build([]).search("anything", k=3) == []


def test_reciprocal_rank_fusion_rewards_agreement():
    fused = reciprocal_rank_fusion(["x", "y", "z"], ["y", "w"])
    assert max(fused, key=fused.get) == "y"  # second and first beats first and absent
    assert fused["x"] == 1 / 61
    assert set(fused) == {"x", "y", "z", "w"}
