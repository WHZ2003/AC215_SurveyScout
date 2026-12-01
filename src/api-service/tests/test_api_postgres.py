"""Integration: the HTTP API, the review workflow and a real PostgreSQL database together.

Skipped unless ISSUE4_POSTGRES_URL names a disposable PostgreSQL database; CI provides one.
The library is the in-memory fake, so the test needs no network and no model keys.
"""

import os
import time
import urllib.parse
import uuid

import pytest
from fastapi.testclient import TestClient

from api.service import create_app
from api.settings import Settings
from tests.fakes import FakeLibrary

pytestmark = pytest.mark.skipif(
    not os.getenv("ISSUE4_POSTGRES_URL"), reason="Dedicated PostgreSQL URL not configured"
)

QUESTION = "How is long-context retrieval evaluated?"


def api() -> TestClient:
    """A fresh app process over the shared database, as after a container restart."""
    app = create_app(
        Settings(
            mcp_url="http://unused/mcp",
            llm_provider="offline",
            relevance_provider="offline",
            openai_model="gpt-test",
            jev_model="jev-latest",
            allowed_origins=["http://localhost:3000"],
            database_url=os.environ["ISSUE4_POSTGRES_URL"],
        )
    )
    app.state.library_factory = FakeLibrary
    return TestClient(app)


def finished(client: TestClient, run_id: str) -> dict:
    for _ in range(400):
        state = client.get(f"/api/v1/reviews/{run_id}").json()
        if state["status"] not in ("queued", "running"):
            return state
        time.sleep(0.05)
    raise AssertionError(f"review {run_id} did not finish")


def test_review_and_project_knowledge_survive_an_api_restart():
    project = f"ci:{uuid.uuid4().hex[:8]}"  # a colon, like the default run:<id> projects
    with api() as first:
        started = first.post("/api/v1/reviews", json={"question": QUESTION, "project_id": project})
        assert started.status_code == 202
        state = finished(first, started.json()["run_id"])
        assert state["status"] == "done", state["error"]
        assert state["report"]["sections"]
        before = first.get(f"/api/v1/projects/{urllib.parse.quote(project, safe='')}/memories")
        assert before.status_code == 200
        assert before.json(), "the review saved no project knowledge"

    with api() as second:
        again = second.get(f"/api/v1/reviews/{state['run_id']}").json()
        assert again["status"] == "done"
        assert again["report"] == state["report"]
        assert state["run_id"] in [r["run_id"] for r in second.get("/api/v1/reviews").json()]
        after = second.get(f"/api/v1/projects/{urllib.parse.quote(project, safe='')}/memories")
        assert after.status_code == 200
        assert after.json() == before.json()
        assert all(m["project_id"] == project for m in after.json())
