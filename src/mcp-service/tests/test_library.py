import pytest

from mcp_server.library import Library, LibraryNotReadyError, _where, fuse, read_index
from surveyscout_common.library_schema import GRAPH_TABLES


def test_search_finds_the_closest_paper_and_reports_similarity(library):
    results = library.search("retrieval over long contexts", k=2)
    assert results[0]["arxiv_id"] == "2401.00001"
    assert 0 < results[0]["similarity"] <= 1
    assert {"title", "year", "snippet", "chunk_id"} <= results[0].keys()


def test_search_applies_metadata_filters(library):
    results = library.search("retrieval", k=5, year_min=2023, categories=["cs.AI"])
    assert [r["arxiv_id"] for r in results] == ["2401.00002"]


def test_graph_search_fuses_vector_and_concept_hits_and_follows_the_graph(library):
    results = library.graph_search("long context benchmarks", k=3)
    first = results[0]
    assert first["arxiv_id"] == "2401.00001"
    assert {"vector", "concept"} <= set(first["signals"])
    assert first["concepts"] == ["long context"]
    linked = next(r for r in results if r["arxiv_id"] == "2401.00002")
    assert "graph" in linked["signals"]
    assert linked["related_to"][0] == "2401.00001"
    assert all(-1 <= r["similarity"] <= 1 and r["snippet"] and r["chunk_id"] for r in results)
    scores = [r["score"] for r in results]
    assert scores == sorted(scores, reverse=True)


def test_graph_search_applies_the_filters_to_every_signal(library):
    results = library.graph_search("long context retrieval", k=5, year_min=2024)
    assert [r["arxiv_id"] for r in results] == ["2401.00001"]  # 2401.00002 is linked but 2023


def test_graph_search_without_the_graph_step_or_without_a_graph(library):
    unexpanded = library.graph_search("long context benchmarks", k=3, expand=False)
    assert all("graph" not in r["signals"] for r in unexpanded)
    with library.engine.begin() as connection:
        for table in GRAPH_TABLES:
            connection.execute(table.delete())
    results = library.graph_search("long context benchmarks", k=3)
    vector = library.search("long context benchmarks", k=3)
    assert [r["arxiv_id"] for r in results] == [r["arxiv_id"] for r in vector]
    assert all(r["signals"] == ["vector"] for r in results)


def test_papers_found_outside_chroma_get_their_best_chunk(library):
    vector = library.embedder.embed_query("protein folding")
    best = library._best_chunks(vector, ["2401.00003", "2401.00001"])
    assert set(best) == {"2401.00003", "2401.00001"}
    assert best["2401.00003"]["similarity"] > best["2401.00001"]["similarity"]
    assert best["2401.00003"]["snippet"].startswith("Protein Folding")
    nearest = library.search("protein folding", k=1)[0]
    assert best["2401.00003"]["similarity"] == pytest.approx(nearest["similarity"], abs=1e-3)
    assert library._best_chunks(vector, []) == {}


def test_concept_hits_need_specific_evidence(library):
    assert library._concept_hits("long context", 10, []) == [("2401.00001", ["long context"])]
    assert library._concept_hits("retrieval", 10, []) == []  # one shared word is not enough
    assert library._concept_hits("the of and", 10, []) == []


def test_fuse_rewards_papers_that_several_signals_find():
    fused = fuse({"vector": ["a", "b"], "concept": ["b", "c"]})
    assert [arxiv_id for arxiv_id, _, _ in fused] == ["b", "a", "c"]
    assert fused[0][2] == ["vector", "concept"]


def test_where_clause():
    assert _where(None, None, None) is None
    assert _where(2020, None, None) == {"year": {"$gte": 2020}}
    assert _where(2020, 2024, ["cs.CL"]) == {
        "$and": [
            {"year": {"$gte": 2020}},
            {"year": {"$lte": 2024}},
            {"primary_category": {"$in": ["cs.CL"]}},
        ]
    }


def test_grep_matches_lines_and_ranks_by_matches(library):
    hits = library.grep("lovelace")
    assert {h["arxiv_id"] for h in hits} == {"2401.00001", "2401.00002"}
    assert hits[0]["lines"][0]["line"].startswith("- authors:")
    assert library.grep("LoRA", ignore_case=False)[0]["arxiv_id"] == "2401.00002"


def test_grep_treats_a_broken_regex_as_a_keyword(library):
    assert library.grep("(unclosed") == []


def test_grep_refuses_very_long_patterns(library):
    with pytest.raises(ValueError, match="longer"):
        library.grep("x" * 500)


def test_read_paper(library):
    assert library.read_paper("2401.00003v2").startswith("# Protein Folding")
    with pytest.raises(KeyError):
        library.read_paper("9999.99999")


def test_filter_papers_by_category_author_and_year(library):
    assert [p["arxiv_id"] for p in library.filter_papers(category="cs.LG")] == ["2401.00001"]
    by_author = library.filter_papers(author="lovelace")
    assert [p["arxiv_id"] for p in by_author] == ["2401.00001", "2401.00002"]
    assert library.filter_papers(year_min=2023, year_max=2023)[0]["arxiv_id"] == "2401.00002"
    assert len(library.filter_papers()) == 3


def test_neighbors_in_both_directions_and_coauthors(library):
    cites = library.neighbors("2401.00002", "cites")
    assert {(n["arxiv_id"], n["in_library"]) for n in cites} == {
        ("2401.00001", True),
        ("1706.03762", False),
    }
    assert [n["arxiv_id"] for n in library.neighbors("2401.00001", "cited_by")] == ["2401.00002"]
    assert [n["arxiv_id"] for n in library.neighbors("2401.00001", "coauthors")] == ["2401.00002"]
    related = library.neighbors("2401.00001", "related")
    assert [(n["arxiv_id"], n["shared"], n["in_library"]) for n in related] == [
        ("2401.00002", ["retrieval"], True)
    ]
    with pytest.raises(ValueError, match="relation"):
        library.neighbors("2401.00001", "friends")


def test_communities_and_their_members(library):
    assert library.list_communities() == [
        {"community_id": 1, "size": 2, "label": "retrieval", "concepts": ["retrieval"]}
    ]
    members = library.filter_papers(community=1)
    assert {p["arxiv_id"] for p in members} == {"2401.00001", "2401.00002"}
    assert library.filter_papers(community=1, year_min=2024)[0]["arxiv_id"] == "2401.00001"


def test_stats(library):
    stats = library.stats()
    assert stats["papers"] == 3
    assert stats["citations"] == 2
    assert stats["embedder"] == "hashing-256"
    assert stats["library_version"] == "library-test"
    assert stats["graph_version"] == "graph-test"
    assert (stats["concepts"], stats["graph_links"], stats["communities"]) == (4, 2, 1)
    (library.library_dir.parent / "processed" / "graph.json").unlink()
    assert library.stats()["graph_version"] is None


def test_missing_index_says_what_to_run(tmp_path):
    with pytest.raises(LibraryNotReadyError, match="make pipeline"):
        read_index(tmp_path)


def test_collection_from_another_embedder_is_refused(library):
    import chromadb
    from chromadb.config import Settings as ChromaSettings

    from surveyscout_common.manifest import Manifest

    data_dir = library.library_dir.parent
    client = chromadb.PersistentClient(
        path=str(data_dir / "chroma"), settings=ChromaSettings(anonymized_telemetry=False)
    )
    client.create_collection(
        "made-with-minilm", metadata={"hnsw:space": "cosine", "embedder": "minilm"}
    )
    index = Manifest(
        kind="index",
        version_id="index-other",
        params={"collection": "made-with-minilm", "embedder": "hashing-256"},
    )
    (data_dir / "processed" / "index.json").write_text(index.model_dump_json())
    with pytest.raises(LibraryNotReadyError, match="embedded with 'minilm'"):
        Library.open(data_dir, library.engine, client)
