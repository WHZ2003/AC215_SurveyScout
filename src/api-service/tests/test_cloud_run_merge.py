"""The MS3 relevance adapter keeps the harness ordering and batch contract."""

import json

import httpx
import pytest

from api.harness.contracts import Paper, Subtopic
from api.harness.relevance import CloudRunDecider


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_cloud_run_chunks_and_topic_order():
    requests = []

    def respond(request):
        instances = json.loads(request.content)["instances"]
        requests.append(instances)
        return httpx.Response(
            200,
            json={
                "predictions": [
                    {"probability": int(i["paper"]["arxiv_id"]) / 100} for i in instances
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        decider = CloudRunDecider("https://model.test/", client=client)
        papers = [
            Paper(
                arxiv_id=str(i),
                title="Memory paper",
                snippet="Evidence",
                found_by="query",
                subtopic_id="s1",
            )
            for i in range(65)
        ]
        assert await decider.probabilities("Memory?", papers) == [i / 100 for i in range(65)]
        assert [len(batch) for batch in requests] == [64, 1]
        topics = [Subtopic(id=str(i), name=f"Topic {i}", description="Evidence") for i in range(2)]
        assert await decider.topic_probabilities("Memory?", topics, papers[1]) == [0.01, 0.01]
        assert [i["subtopic"] for i in requests[-1]] == ["Topic 0: Evidence", "Topic 1: Evidence"]
        assert await decider.probabilities("Memory?", []) == []


@pytest.mark.anyio
async def test_cloud_run_rejects_partial_responses():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"predictions": []}))
    ) as client:
        with pytest.raises(ValueError, match="wrong number"):
            await CloudRunDecider("https://model.test", client=client).probabilities(
                "Memory?",
                [
                    Paper(
                        arxiv_id="1",
                        title="Paper",
                        snippet="Evidence",
                        found_by="query",
                        subtopic_id="s1",
                    )
                ],
            )
