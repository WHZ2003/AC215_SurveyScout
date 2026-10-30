import pytest
from fastapi.testclient import TestClient

from api.service import create_app
from tests.fakes import FakeLibrary
from tests.test_api import SETTINGS


def test_profile_forwarding_and_context_score():
    class Library(FakeLibrary):
        async def call(self, name, arguments=None):
            self.calls.append((name, arguments))
            return [
                {
                    "arxiv_id": "a",
                    "title": "Test",
                    "year": 2020,
                    "snippet": "evidence",
                    "score": 2 / 61,
                    "profile": "H4",
                    "found_by": ["qwen_sparse", "qwen_dense"],
                }
            ]

    library = Library()
    app = create_app(SETTINGS)
    app.state.library_factory = lambda: library
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/search",
            json={
                "query": "retrieval",
                "profile": "H4",
                "cutoff_date": "2023-01-01",
                "excluded_ids": ["s"],
                "candidate_depth": 100,
            },
        )
    assert response.status_code == 200
    name, arguments = library.calls[-1]
    assert name == "search_papers" and arguments["profile"] == "H4"
    assert arguments["cutoff_date"] == "2023-01-01" and arguments["excluded_ids"] == ["s"]
    assert "(H4)" in response.json()["context"] and "BM25 None" not in response.json()["context"]


@pytest.mark.parametrize(
    "options",
    [
        {"profile": "invalid"},
        {"profile": "H4", "mode": "keyword"},
        {"profile": "H4", "expand_citations": True},
        {"profile": "H4", "k": 8, "candidate_depth": 2},
        {"profile": "H4", "cutoff_date": "2023-99-01"},
        {"cutoff_date": "2023-01-01"},
    ],
)
def test_invalid_combinations_are_client_errors(options):
    app = create_app(SETTINGS)
    app.state.library_factory = FakeLibrary
    with TestClient(app) as client:
        assert (
            client.post("/api/v1/search", json={"query": "retrieval", **options}).status_code == 422
        )
