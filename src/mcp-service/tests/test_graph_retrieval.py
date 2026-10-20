"""The graph augments the shared retrieval contract without replacing hybrid search."""

import pytest

from mcp_server.library import LibraryNotReadyError
from surveyscout_common.library_schema import GRAPH_TABLES
from tests.test_server import call, served  # noqa: F401


def test_graph_fuses_four_signals_with_explanations_and_stable_order(library):
    hits = library.retrieve("long context retrieval", k=3, mode="graph")
    assert hits == library.retrieve("long context retrieval", k=3, mode="graph")
    assert len({h["arxiv_id"] for h in hits}) == len(hits)
    first = hits[0]
    assert first["arxiv_id"] == "2401.00001"
    assert set(first["signals"]) == {"semantic", "keyword", "concept", "graph"}
    assert first["concepts"] == ["long context", "retrieval"]
    assert first["related_to"] == ["2401.00002"]
    assert first["retrieval_mode"] == "graph"
    assert first["found_by"] == first["signals"]
    assert first["bm25"] > 0
    assert first["snippet"] and first["similarity"] <= 1.00001


def test_graph_filters_apply_to_every_signal_and_expansion_can_be_disabled(library):
    hits = library.retrieve(
        "long context retrieval", mode="graph", categories=["cs.CL"], year_min=2024
    )
    assert [h["arxiv_id"] for h in hits] == ["2401.00001"]
    hits = library.retrieve("long context retrieval", mode="graph", expand_graph=False)
    assert all("graph" not in h["signals"] and not h["related_to"] for h in hits)
    assert library.retrieve("retrieval", mode="graph", year_max=1900) == []


@pytest.mark.usefixtures("served")
def test_legacy_vector_and_graph_tools_use_the_same_dispatch():
    args = {"query": "long context retrieval", "k": 3}
    assert call("graph_search", args).data == call("search_papers", {**args, "mode": "graph"}).data
    assert (
        call("search_papers", {**args, "mode": "vector"}).data
        == call("search_papers", {**args, "mode": "semantic"}).data
    )
    assert call("list_communities").data[0]["size"] == 2
    assert len(call("filter_papers", {"community": 1}).data) == 2
    related = call("get_neighbors", {"arxiv_id": "2401.00001", "relation": "related"}).data
    assert related[0]["arxiv_id"] == "2401.00002"


def test_missing_graph_does_not_break_existing_library_or_silently_fake_graph(library):
    for table in GRAPH_TABLES:
        table.drop(library.engine)
    assert library.stats()["graph_available"] is False
    assert library.list_communities() == []
    assert library.retrieve("retrieval", mode="hybrid")
    with pytest.raises(LibraryNotReadyError, match="Graph tables are missing"):
        library.retrieve("retrieval", mode="graph")
    with pytest.raises(ValueError, match="Unknown retrieval"):
        library.retrieve("retrieval", mode="unknown")


def test_best_chunks_for_graph_candidates_outside_semantic_pool(library, monkeypatch):
    monkeypatch.setattr(library, "_nearest", lambda *args: [])
    hits = library.retrieve("long context retrieval", mode="graph")
    assert hits and all(h["snippet"] and "semantic" not in h["signals"] for h in hits)
