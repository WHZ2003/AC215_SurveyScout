import math

import numpy as np
import pytest

from surveyscout_common.evaluation import metrics, paired_bootstrap
from surveyscout_common.qwen import DualVector
from surveyscout_common.retrieval import PROFILES, ExactRetriever, Filter, normalized


@pytest.fixture
def engine():
    papers = [
        {
            "arxiv_id": p,
            "title": p,
            "abstract": "text",
            "published": "2020-01-01",
            "updated": "2020-02-01",
            "primary_category": "cs.CL",
        }
        for p in ["a", "b", "future", "survey"]
    ]
    papers[2]["updated"] = "2024-01-01"
    chunks = [
        {"id": f"{p}#{i}", "arxiv_id": p, "text": t}
        for p, i, t in [
            ("a", 0, "retrieval neural"),
            ("a", 1, "retrieval retrieval"),
            ("b", 0, "graph models"),
            ("future", 0, "retrieval"),
            ("survey", 0, "retrieval"),
        ]
    ]
    dense = [[1, 0], [0.8, 0.2], [0, 1], [1, 0], [1, 0]]
    return ExactRetriever(papers, chunks, dense, dense, [{2: 2}, {2: 1}, {10: 2}, {2: 10}, {2: 10}])


def test_all_profiles_filter_before_topk_deduplicate_and_share_rankings(engine):
    filters = Filter("2023-01-01", frozenset({"survey"}))
    query = DualVector([1, 0], {2: 1})
    rankings = engine.routes(
        "retrieval", [1, 0], query, filters, 100, ("bm25", "minilm", "qwen_sparse", "qwen_dense")
    )
    for profile in PROFILES:
        hits = engine.search("retrieval", profile, filters, [1, 0], query, k=2)
        assert hits == engine.combine(rankings, profile, 2)
        ids = [h["arxiv_id"] for h in hits]
        assert ids[0] == "a" and len(set(ids)) == len(ids)
        assert not {"future", "survey"} & set(ids)
    assert rankings["qwen_sparse"][0]["score"] == 2
    assert engine.search("graph", "S1", filters, k=1)[0]["arxiv_id"] == "b"


def test_sparse_empty_and_oov_do_not_return_arbitrary_zero_matches(engine):
    query = DualVector([1, 0], {999999: 1})
    assert engine.search("unknown", "S3", Filter(), qwen_query=query) == []
    assert engine.search("unknown", "S1", Filter()) == []


def test_ablation_replacements_actually_change_the_two_signals(engine):
    filters = Filter("2023-01-01", frozenset({"survey"}))
    qwen = DualVector([0, 1], {10: 1})
    results = {
        profile: engine.search("retrieval", profile, filters, [1, 0], qwen, k=2)
        for profile in PROFILES
    }
    assert results["H1"][0]["arxiv_id"] == "a"
    assert results["H4"][0]["arxiv_id"] == "b"
    assert results["S2"][0]["arxiv_id"] == "a" and results["S4"][0]["arxiv_id"] == "b"
    assert set(results["H2"][0]["route_scores"]) <= {"bm25", "qwen_dense"}
    assert set(results["H3"][0]["route_scores"]) <= {"qwen_sparse", "minilm"}
    assert results["H4"][0]["score"] == pytest.approx(2 / 61)


def test_date_filter_is_strict_and_categories_years_are_combined(engine):
    paper = engine.papers["a"]
    assert not Filter("2020-02-01").accepts(paper)
    assert Filter("2020-02-02").accepts(paper)
    assert not Filter(year_min=2021).accepts(paper)
    assert not Filter(year_max=2019).accepts(paper)
    assert not Filter(categories=("cs.AI",)).accepts(paper)
    assert not Filter("2025-01-01").accepts({**paper, "updated": None})
    assert not Filter(year_max=2024).accepts({**paper, "published": None})


def test_invalid_routes_vectors_parameters(engine):
    for profile, depth in [("bad", 100), ("H1", 1)]:
        with pytest.raises(ValueError):
            engine.search("q", profile, Filter(), k=2, depth=depth)
    with pytest.raises(ValueError):
        engine.routes("", None, None, Filter())
    for route in ["minilm", "qwen_dense", "qwen_sparse"]:
        with pytest.raises(ValueError, match="Missing"):
            engine.routes("q", None, None, Filter(), routes=(route,))
    with pytest.raises(ValueError, match="dimension"):
        engine.routes("q", [1, 2, 3], None, Filter(), routes=("minilm",))
    with pytest.raises(ValueError):
        engine.combine({}, "bad")
    assert engine.search("q", "S2", Filter(categories=("none",)), [1, 0]) == []


@pytest.mark.parametrize("values", [[[0, 0]], [[float("nan"), 1]], [1, 2], [[]]])
def test_normalization_rejects_invalid(values):
    with pytest.raises(ValueError):
        normalized(values)


def test_metrics_hand_calculated_and_paired_statistics():
    result = metrics(["a", "x", "b"], {"a", "b", "c"}, (1, 3))
    assert result["recall@1"] == 1 / 3
    assert result["recall@3"] == 2 / 3
    assert result["ndcg@3"] == pytest.approx(1.5 / (1 + 1 / math.log2(3) + 0.5))
    assert metrics([], {"a"}, (20,))["zero_hit@20"] == 1
    paired = paired_bootstrap([0, 0.5], [0.25, 0.75], 100)
    assert paired["mean_delta"] == 0.25 and paired["ci95"] == [0.25, 0.25]
    assert paired == paired_bootstrap([0, 0.5], [0.25, 0.75], 100)
    for ids, gold in [(["a", "a"], {"a"}), ([], set())]:
        with pytest.raises(ValueError):
            metrics(ids, gold, (10,))
    for a, b in [([], []), ([0], [0, 1]), ([np.nan], [0])]:
        with pytest.raises(ValueError):
            paired_bootstrap(a, b)


def test_matrix_validation_and_ties(engine):
    p, c = list(engine.papers.values()), engine.chunks
    dense = [[1, 0]] * len(c)
    for papers, chunks, mini, sparse in [
        (p + [p[0]], c, dense, [{}] * len(c)),
        (p, c + [c[0]], dense, [{}] * len(c)),
        (p, c[:-1], dense, [{}] * len(c)),
        (p, c, dense[:-1], [{}] * len(c)),
        (p, c, dense, [{-1: 1}] * len(c)),
    ]:
        with pytest.raises(ValueError):
            ExactRetriever(papers, chunks, mini, dense, sparse)
    tied = ExactRetriever(p, c, dense, dense, [{}] * len(c))
    hits = tied.search("q", "S2", Filter(), [1, 0], k=4)
    assert [h["arxiv_id"] for h in hits] == sorted(engine.papers)
