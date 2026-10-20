import time

import pytest
from fastapi.testclient import TestClient

from api.service import create_app
from api.settings import Settings
from tests.fakes import FakeLibrary

SETTINGS = Settings(
    mcp_url="http://unused/mcp",
    llm_provider="offline",
    relevance_provider="offline",
    openai_model="gpt-test",
    jev_model="jev-latest",
    allowed_origins=["http://localhost:3000"],
)


@pytest.fixture
def client():
    app = create_app(SETTINGS)
    app.state.library_factory = FakeLibrary
    with TestClient(app) as test_client:
        yield test_client


def test_health(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["providers"] == {"llm": "offline", "relevance": "offline"}


def test_status_reads_the_library(client):
    assert client.get("/api/v1/status").json()["library"]["papers"] == 4


def test_search_returns_results_and_rag_context(client):
    body = client.post("/api/v1/search", json={"query": "long context", "k": 2}).json()
    assert [r["arxiv_id"] for r in body["results"]] == ["2401.00001", "2401.00002"]
    assert body["context"].startswith("[2401.00001] Long-Context Retrieval Benchmarks (2024)")
    assert "found by vector+concept" in body["context"]  # the graph index is the default


def test_search_can_use_the_vector_index_alone(client):
    body = client.post(
        "/api/v1/search", json={"query": "long context", "k": 2, "mode": "vector"}
    ).json()
    assert [r["arxiv_id"] for r in body["results"]] == ["2401.00001", "2401.00002"]
    assert "found by" not in body["context"]
    assert client.post("/api/v1/search", json={"query": "xx", "mode": "bm25"}).status_code == 422


def test_search_validates_input(client):
    assert client.post("/api/v1/search", json={"query": "x"}).status_code == 422


def test_paper_entry_and_missing_paper(client):
    assert client.get("/api/v1/papers/2401.00002").json()["markdown"].startswith("# Position Bias")
    assert client.get("/api/v1/papers/0000.00000").status_code == 404


def test_review_runs_in_the_background_and_reports(client):
    started = client.post(
        "/api/v1/reviews", json={"question": "How is long-context retrieval evaluated?"}
    )
    assert started.status_code == 202
    run_id = started.json()["run_id"]
    for _ in range(50):
        state = client.get(f"/api/v1/reviews/{run_id}").json()
        if state["status"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert state["status"] == "done", state["error"]
    assert state["report"]["sections"]
    assert client.get("/api/v1/reviews").json()[0]["run_id"] == run_id
    assert client.get("/api/v1/reviews/nope").status_code == 404


def test_settings_resolve_providers_from_keys(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("RELEVANCE_PROVIDER", raising=False)
    assert (Settings.from_env().llm_provider, Settings.from_env().relevance_provider) == (
        "offline",
        "offline",
    )
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    assert (Settings.from_env().llm_provider, Settings.from_env().relevance_provider) == (
        "openai",
        "llm",
    )
    monkeypatch.setenv("TYPESAFE_API_KEY", "y")
    assert Settings.from_env().relevance_provider == "jev"
