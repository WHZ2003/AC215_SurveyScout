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


def test_search_is_hybrid_unless_asked_otherwise(client):
    library = FakeLibrary()
    client.app.state.library_factory = lambda: library
    client.post("/api/v1/search", json={"query": "long context", "k": 2})
    client.post("/api/v1/search", json={"query": "long context", "mode": "keyword"})
    assert [a["mode"] for tool, a in library.calls if tool == "search_papers"] == [
        "hybrid",
        "keyword",
    ]


def test_search_validates_input(client):
    assert client.post("/api/v1/search", json={"query": "x"}).status_code == 422
    assert client.post("/api/v1/search", json={"query": "xy", "mode": "fuzzy"}).status_code == 422


def test_graph_and_legacy_alias_reach_unified_mcp_tool(client):
    library = FakeLibrary()
    client.app.state.library_factory = lambda: library
    for mode in ["graph", "vector"]:
        response = client.post(
            "/api/v1/search", json={"query": "long context", "mode": mode, "expand_graph": False}
        )
        assert response.status_code == 200
    calls = [args for name, args in library.calls if name == "search_papers"]
    assert [a["mode"] for a in calls] == ["graph", "semantic"]
    assert all(a["expand_graph"] is False for a in calls)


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


@pytest.mark.parametrize(
    "mode,revision", [("default", "v1"), ("minimal", "v2.1"), ("compact", "compact-v2.1")]
)
def test_new_planning_mode_is_explicit_and_cannot_disable_scope(client, mode, revision):
    started = client.post(
        "/api/v1/reviews",
        json={
            "question": "How is long-context retrieval evaluated?",
            "planning_mode": mode,
            "research_policy": "legacy",
            "output_policy": "legacy",
        },
    )
    assert started.status_code == 202
    state = client.get(f"/api/v1/reviews/{started.json()['run_id']}").json()
    assert state["research_policy"] != "legacy"
    assert state["scope_revision"] == "v1.3"
    assert state["planning_revision"] == revision
    assert state["output_policy"] == "bounded-v2"
    assert (
        client.post(
            "/api/v1/reviews",
            json={"question": "A valid research question", "planning_mode": "legacy"},
        ).status_code
        == 422
    )


def test_settings_resolve_providers_from_keys(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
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


def test_memory_management_api_preserves_history_and_project_boundary(client):
    body = {
        "project_id": "p",
        "memory_type": "constraint",
        "content": "abstract only",
        "scope": {"key": "evidence"},
        "source_kind": "user",
    }
    response = client.post("/api/v1/projects/p/memories", json=body)
    assert response.status_code == 201
    old = response.json()
    updated = client.patch(
        f"/api/v1/projects/p/memories/{old['memory_id']}",
        json={"content": "state missing evidence"},
    )
    assert updated.status_code == 200 and updated.json()["supersedes"] == old["memory_id"]
    assert client.get("/api/v1/projects/other/memories").json() == []
    assert (
        client.patch(
            f"/api/v1/projects/other/memories/{old['memory_id']}", json={"status": "revoked"}
        ).status_code
        == 404
    )
    assert client.post("/api/v1/projects/other/memories", json=body).status_code == 422
    new_id = updated.json()["memory_id"]
    assert (
        client.patch(f"/api/v1/projects/p/memories/{new_id}", json={"status": "revoked"}).json()[
            "status"
        ]
        == "revoked"
    )
    assert len(client.get("/api/v1/projects/p/memories").json()) == 2


def test_resume_unknown_or_done_runs_is_not_a_new_run(client):
    assert client.post("/api/v1/reviews/missing/resume", json={}).status_code == 404
    run_id = client.post(
        "/api/v1/reviews", json={"question": "How is retrieval evaluated?", "max_rounds": 1}
    ).json()["run_id"]
    for _ in range(100):
        if client.get(f"/api/v1/reviews/{run_id}").json()["status"] == "done":
            break
        time.sleep(0.02)
    assert client.post(f"/api/v1/reviews/{run_id}/resume", json={}).status_code == 409
    assert len(client.get("/api/v1/reviews").json()) == 1
