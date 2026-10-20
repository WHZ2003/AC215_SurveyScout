import pytest

from mcp_server.library import Library, LibraryNotReadyError, _where, read_index


def test_search_finds_the_closest_paper_and_reports_similarity(library):
    results = library.search("retrieval over long contexts", k=2)
    assert results[0]["arxiv_id"] == "2401.00001"
    assert 0 < results[0]["similarity"] <= 1
    assert {"title", "year", "snippet", "chunk_id"} <= results[0].keys()


def test_search_applies_metadata_filters(library):
    results = library.search("retrieval", k=5, year_min=2023, categories=["cs.AI"])
    assert [r["arxiv_id"] for r in results] == ["2401.00002"]


def test_keyword_search_finds_exact_terms_with_the_same_filters(library):
    assert [r["arxiv_id"] for r in library.keyword_search("LoRA adapters")] == ["2401.00002"]
    assert library.keyword_search("LoRA adapters", year_max=2022) == []
    hit = library.keyword_search("protein diffusion", categories=["q-bio.BM"])[0]
    assert hit["arxiv_id"] == "2401.00003"
    assert hit["bm25"] > 0
    assert hit["snippet"].startswith("Protein Folding with Diffusion")


def test_hybrid_search_fuses_both_rankings_and_scores_every_hit(library):
    results = library.hybrid_search("long context retrieval benchmark", k=3)
    top = results[0]
    assert top["arxiv_id"] == "2401.00001"
    assert top["found_by"] == ["semantic", "keyword"]
    assert top["ranks"] == {"semantic": 1, "keyword": 1}
    assert top["score"] == round(2 / 61, 5)
    assert all(0 <= r["similarity"] <= 1 for r in results)
    assert [r["score"] for r in results] == sorted((r["score"] for r in results), reverse=True)


def test_hybrid_search_filters_and_citation_expansion(library):
    within = library.hybrid_search("retrieval", k=5, year_min=2023, year_max=2023)
    assert [r["arxiv_id"] for r in within] == ["2401.00002"]
    # 2401.00002 cites 2401.00001; filtered out by year, the neighbour must not leak back in
    expanded = library.hybrid_search("citation graphs", k=1, expand_citations=True)
    assert [r["arxiv_id"] for r in expanded] == ["2401.00002", "2401.00001"]
    assert expanded[1]["found_by"] == ["citation"]
    assert expanded[1]["via"] == "2401.00002"
    assert isinstance(expanded[1]["similarity"], float)  # scored like every other hit
    capped = library.hybrid_search("citation graphs", k=1, year_max=2023, expand_citations=True)
    assert [r["arxiv_id"] for r in capped] == ["2401.00002"]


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
    with pytest.raises(ValueError, match="relation"):
        library.neighbors("2401.00001", "friends")


def test_stats(library):
    stats = library.stats()
    assert stats["papers"] == 3
    assert stats["citations"] == 2
    assert stats["embedder"] == "hashing-256"
    assert stats["library_version"] == "library-test"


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
