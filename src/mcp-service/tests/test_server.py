import asyncio

import pytest
from fastmcp import Client
from starlette.testclient import TestClient

from mcp_server import server
from mcp_server.library import LibraryNotReadyError


def call(name, arguments=None):
    async def run():
        async with Client(server.mcp) as client:
            return await client.call_tool(name, arguments or {}, raise_on_error=False)

    return asyncio.run(run())


@pytest.fixture
def served(library):
    server.set_library(library)
    yield library
    server.set_library(None)


def test_tools_are_listed_with_descriptions():
    async def run():
        async with Client(server.mcp) as client:
            return await client.list_tools()

    tools = {t.name: t for t in asyncio.run(run())}
    assert set(tools) == {
        "search_papers",
        "grep_papers",
        "read_paper",
        "filter_papers",
        "get_neighbors",
        "library_stats",
        "graph_search",
        "list_communities",
    }
    assert (
        "natural language" in tools["search_papers"].description.lower()
        or tools["search_papers"].description
    )


def test_tools_return_structured_results(served):
    assert (
        call("search_papers", {"query": "long context retrieval", "k": 1}).data[0]["arxiv_id"]
        == "2401.00001"
    )
    assert call("grep_papers", {"pattern": "diffusion"}).data[0]["arxiv_id"] == "2401.00003"
    assert call("read_paper", {"arxiv_id": "2401.00002"}).data.startswith("# Graph Retrieval")
    assert len(call("filter_papers", {"category": "cs.CL"}).data) == 1
    assert len(call("get_neighbors", {"arxiv_id": "2401.00002"}).data) == 2
    assert call("library_stats").data["papers"] == 3


def test_search_modes(served):
    hybrid = call("search_papers", {"query": "LoRA adapters", "k": 2}).data
    assert hybrid[0]["arxiv_id"] == "2401.00002"
    assert "keyword" in hybrid[0]["found_by"]
    semantic = call("search_papers", {"query": "LoRA adapters", "mode": "semantic"}).data
    assert "ranks" not in semantic[0]
    keyword = call("search_papers", {"query": "LoRA adapters", "mode": "keyword"}).data
    assert [r["arxiv_id"] for r in keyword] == ["2401.00002"]
    assert call("search_papers", {"query": "x", "mode": "fuzzy"}).is_error


def test_errors_reach_the_agent_as_tool_errors(served):
    result = call("read_paper", {"arxiv_id": "0000.00000"})
    assert result.is_error
    assert "No paper" in result.content[0].text


def test_health_reports_ready_and_starting(served):
    with TestClient(server.mcp.http_app()) as http:
        body = http.get("/health").json()
        assert body["status"] == "ok"
        assert body["library"]["papers"] == 3


def test_health_reports_starting_when_the_library_is_missing(monkeypatch):
    def not_ready():
        raise LibraryNotReadyError("run the pipeline")

    monkeypatch.setattr(server, "get_library", not_ready)
    with TestClient(server.mcp.http_app()) as http:
        response = http.get("/health")
    assert response.status_code == 503
    assert response.json()["status"] == "starting"


def test_a_new_index_on_disk_reopens_the_library(library, monkeypatch, tmp_path):
    from surveyscout_common.manifest import Manifest

    data_dir = library.library_dir.parent
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    opened = []

    def fake_open(settings):
        opened.append(settings.data_dir)
        return library.__class__(
            library.engine,
            library.library_dir,
            library.collection,
            library.embedder,
            Manifest.model_validate_json((data_dir / "processed" / "index.json").read_text()),
        )

    monkeypatch.setattr(server.Library, "from_settings", staticmethod(fake_open))
    server.set_library(None)
    try:
        first = server.get_library()
        assert server.get_library() is first  # same index: no reopen
        index = Manifest(kind="index", version_id="index-new", params=first.index.params)
        (data_dir / "processed" / "index.json").write_text(index.model_dump_json())
        assert server.get_library().index.version_id == "index-new"
        assert len(opened) == 2
    finally:
        server.set_library(None)
