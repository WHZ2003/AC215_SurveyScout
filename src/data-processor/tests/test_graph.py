import math
from dataclasses import replace

import pytest
from sqlalchemy import create_engine, func, select, text

from processor import cli, database, graph, indexing
from surveyscout_common.library_schema import concepts, paper_edges, papers


def rows(mentions):
    """One chunk per paper, from {paper: [concepts]}."""
    return [{"id": f"{p}#0", "arxiv_id": p, "concepts": c} for p, c in mentions.items()]


TWO_TOPICS = {
    "a": ["kv cache", "cache", "language model"],
    "b": ["kv cache", "cache", "language model", "eviction"],
    "c": ["protein folding", "diffusion", "language model"],
    "d": ["protein folding", "diffusion", "language model"],
}


def test_shared_specific_concepts_link_papers_with_idf_weights():
    built = graph.build_graph(rows(TWO_TOPICS), [], max_df_ratio=0.5, neighbors=10)
    names = {c["name"]: c for c in built.concepts}
    assert "language model" not in names  # in every paper: too common to link anything
    assert names["kv cache"]["document_frequency"] == 2
    assert names["kv cache"]["idf"] == round(math.log(4 / 2), 4)
    links = {(e["source_arxiv_id"], e["target_arxiv_id"]): e for e in built.paper_edges}
    assert set(links) == {("a", "b"), ("b", "a"), ("c", "d"), ("d", "c")}
    assert links[("a", "b")]["weight"] == round(2 * math.log(2), 4)
    assert links[("a", "b")]["shared"] == ["cache", "kv cache"]
    mentions = {(r["arxiv_id"], r["concept_id"]) for r in built.paper_concepts}
    assert ("b", names["eviction"]["concept_id"]) in mentions  # kept, though it links nothing


def test_one_shared_word_does_not_link_papers():
    built = graph.build_graph(
        rows({"a": ["window", "x"], "b": ["window", "y"], "c": ["z"]}), [], 1.0, 10
    )
    assert built.paper_edges == []
    assert built.communities == []


def test_communities_follow_the_links_and_are_named_by_their_concepts():
    built = graph.build_graph(rows(TWO_TOPICS), [], max_df_ratio=0.5, neighbors=10)
    members = {}
    for row in built.paper_communities:
        members.setdefault(row["community_id"], set()).add(row["arxiv_id"])
    assert sorted(members.values(), key=min) == [{"a", "b"}, {"c", "d"}]
    labels = {c["label"] for c in built.communities}
    assert any("kv cache" in label for label in labels)
    assert any("protein folding" in label for label in labels)
    assert all(c["size"] == 2 for c in built.communities)


def test_citations_inside_the_library_become_links():
    built = graph.build_graph(
        rows({"a": ["x"], "b": ["y"]}), [("a", "b"), ("a", "outside"), ("a", "a")], 0.5, 10
    )
    citation_links = [e for e in built.paper_edges if e["relation"] == "citation"]
    assert {(e["source_arxiv_id"], e["target_arxiv_id"]) for e in citation_links} == {
        ("a", "b"),
        ("b", "a"),
    }
    assert citation_links[0]["weight"] == round(math.log(2), 4)
    assert len(built.communities) == 1


def test_each_paper_keeps_only_its_strongest_links():
    hub = ["p q", "r s", "t u"]
    mentions = {"hub": hub, "strong": hub, "weak": ["p q"], "other": ["v w"]}
    built = graph.build_graph(rows(mentions), [], max_df_ratio=1.0, neighbors=1)
    pairs = {(e["source_arxiv_id"], e["target_arxiv_id"]) for e in built.paper_edges}
    assert ("hub", "strong") in pairs
    assert ("weak", "hub") in pairs  # kept because it is weak's strongest link
    assert ("weak", "strong") not in pairs


def test_louvain_splits_two_dense_groups_joined_by_a_weak_link():
    adjacency = {}
    edges = [("a", "b", 1), ("b", "c", 1), ("a", "c", 1), ("d", "e", 1), ("e", "f", 1)]
    edges += [("d", "f", 1), ("c", "d", 0.1)]
    for first, second, weight in edges:
        adjacency.setdefault(first, {})[second] = weight
        adjacency.setdefault(second, {})[first] = weight
    labels = graph.louvain(adjacency)
    assert labels == graph.louvain(adjacency)  # the same on every run
    assert labels["a"] == labels["b"] == labels["c"]
    assert labels["d"] == labels["e"] == labels["f"]
    assert labels["a"] != labels["d"]


def test_louvain_on_a_graph_without_links():
    assert graph.louvain({"a": {}, "b": {}}) == {"a": 0, "b": 1}


def test_empty_input_gives_an_empty_graph():
    assert graph.build_graph([], [], 0.1, 10).rows() == {
        "concepts": [],
        "paper_concepts": [],
        "paper_edges": [],
        "communities": [],
        "paper_communities": [],
    }


class FakeResponses:
    def __init__(self, fail_on=None):
        self.calls = 0
        self.fail_on = fail_on

    def parse(self, model, instructions, input, text_format):
        self.calls += 1
        if self.fail_on and self.fail_on in input:
            raise RuntimeError("rate limited")

        class Response:
            output_parsed = text_format(
                concepts=["Retrieval-Augmented Generation", "a novel framework", "Hallucination"]
            )

        return Response()


class FakeClient:
    def __init__(self, fail_on=None):
        self.responses = FakeResponses(fail_on)


def test_openai_extractor_normalizes_the_model_output():
    extractor = graph.OpenAIExtractor("gpt-test", client=FakeClient())
    assert extractor.name == "openai-gpt-test"
    assert extractor.concepts("any text") == ["retrieval augmented generation", "hallucination"]
    assert extractor.version != graph.HeuristicExtractor.version


def test_make_extractor():
    assert graph.make_extractor("none", "m") is None
    assert graph.make_extractor("heuristic", "m").name == "heuristic"
    with pytest.raises(ValueError, match="Unknown"):
        graph.make_extractor("magic", "m")


def chunked(settings):
    assert cli.main(["build-library"], settings=settings) == 0
    assert cli.main(["index-db"], settings=settings) == 0
    indexing.chunk_stage(settings)


def test_extraction_is_cached_and_a_failed_chunk_falls_back(settings):
    chunked(settings)
    client = FakeClient(fail_on="Protein")
    extractor = graph.OpenAIExtractor("gpt-test", client=client)
    manifest, extracted = graph.extract_stage(settings, extractor)
    calls = client.responses.calls
    assert calls == manifest.counts["chunks"]
    by_paper = {row["arxiv_id"]: row["concepts"] for row in extracted}
    assert by_paper["2401.00001"] == ["retrieval augmented generation", "hallucination"]
    assert "protein folding" in by_paper["2401.00003"]  # the heuristic stood in
    again, _ = graph.extract_stage(settings, extractor)
    assert client.responses.calls == calls
    assert again.version_id == manifest.version_id


def test_graph_stage_loads_the_database_and_skips_when_unchanged(settings):
    chunked(settings)
    engine = create_engine(settings.database_url)
    first = graph.graph_stage(settings, engine, graph.HeuristicExtractor())
    assert first.counts == database.graph_counts(engine)
    assert first.counts["concepts"] > 0
    assert first.params["citations"] == "s2-test"
    with engine.connect() as connection:
        citation = select(func.count()).select_from(paper_edges)
        citation = citation.where(paper_edges.c.relation == "citation")
        assert connection.execute(citation).scalar_one() == 2  # 2401.00002 cites 2401.00001
    assert graph.graph_stage(settings, engine, graph.HeuristicExtractor()) == first
    # loading the library empties the graph; the next graph step notices and rebuilds it
    assert cli.main(["index-db"], settings=settings) == 0
    assert database.graph_counts(engine)["concepts"] == 0
    rebuilt = graph.graph_stage(settings, engine, graph.HeuristicExtractor())
    assert database.graph_counts(engine) == rebuilt.counts == first.counts


def test_graph_only_build_preserves_papers_and_unrelated_memory_tables(settings):
    chunked(settings)
    engine = create_engine(settings.database_url)
    with engine.begin() as connection:
        before = list(connection.execute(select(papers)))
        connection.execute(text("CREATE TABLE project_memories (id TEXT, content TEXT)"))
        connection.execute(text("INSERT INTO project_memories VALUES ('m1', 'keep history')"))
    first = graph.graph_stage(settings, engine, graph.HeuristicExtractor())
    assert graph.graph_stage(settings, engine, graph.HeuristicExtractor()) == first
    with engine.connect() as connection:
        assert list(connection.execute(select(papers))) == before
        assert list(connection.execute(text("SELECT * FROM project_memories"))) == [
            ("m1", "keep history")
        ]


def test_graph_command_respects_none_and_needs_chunks(settings):
    assert cli.main(["build-library"], settings=settings) == 0
    with pytest.raises(FileNotFoundError, match="chunk"):
        graph.extract_stage(settings, graph.HeuristicExtractor())
    assert cli.main(["graph", "--extractor", "none"], settings=settings) == 0
    off = replace(settings, graph_extractor="none")
    assert cli.main(["graph"], settings=off) == 0
    assert not (settings.processed_dir / graph.GRAPH_FILE).exists()


def test_the_graph_only_names_papers_of_the_library(settings):
    assert cli.main(["all"], settings=settings) == 0
    engine = create_engine(settings.database_url)
    with engine.connect() as connection:
        known = set(connection.execute(select(papers.c.arxiv_id)).scalars())
        linked = set(connection.execute(select(paper_edges.c.target_arxiv_id)).scalars())
        assert connection.execute(select(func.count()).select_from(concepts)).scalar_one() > 0
    assert linked <= known
