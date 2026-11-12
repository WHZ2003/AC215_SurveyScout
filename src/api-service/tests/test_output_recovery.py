"""Finite format recovery and durable attempts across workflow restarts."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from api.harness.contracts import RunConfig, RunState
from api.harness.llm import DeepSeekLLM, ProviderError
from api.harness.relevance import LLMDecider
from api.harness.workflow import Harness
from api.storage import Storage
from tests.fakes import FakeLibrary


class Answer(BaseModel):
    value: bool


def harness(monkeypatch, outputs, storage=None, state=None):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    requests = []

    def transport(request):
        requests.append(json.loads(request.content))
        item = outputs.pop(0)
        if isinstance(item, BaseException):
            raise item
        content, finish = item if isinstance(item, tuple) else (item, "stop")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": content}, "finish_reason": finish}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            },
        )

    llm = DeepSeekLLM(
        "fake",
        client=httpx.AsyncClient(transport=httpx.MockTransport(transport)),
        max_attempts=2,
        backoff=0,
    )
    state = state or RunState(
        run_id="recovery",
        config=RunConfig(question="A test research question"),
        output_policy="bounded-v2",
    )
    h = Harness(state, FakeLibrary(), llm, LLMDecider(llm), storage or Storage())
    return h, requests


@pytest.mark.parametrize(
    "bad,category",
    [
        ("{broken", "json_syntax"),
        ('{"value":"not-bool"}', "schema_validation"),
        ('{"value":true,"value":false}', "json_syntax"),
    ],
)
def test_finite_correction_and_completed_reuse(monkeypatch, bad, category):
    h, sent = harness(monkeypatch, [bad, '{"value":true}'])
    assert asyncio.run(h.ask_for("planner", "test")("instructions", "prompt", Answer)).value
    assert len(sent) == 2 and category in sent[1]["messages"][-1]["content"]
    state = h.storage.get("recovery")
    resumed, again = harness(monkeypatch, [], h.storage, state)
    assert asyncio.run(resumed.ask_for("planner", "test")("instructions", "prompt", Answer)).value
    assert not again
    assert state.budget.api_attempts == 2
    assert state.budget.llm_calls == 1
    assert len(next(iter(state.operation_attempts.values()))["artifacts"]) == 4


def test_exhaustion_cannot_be_reset_by_restart(monkeypatch):
    h, sent = harness(monkeypatch, ["broken", "broken"])
    with pytest.raises(ProviderError):
        asyncio.run(h.ask_for("planner", "test")("i", "p", Answer))
    for _ in range(3):
        h, sent = harness(monkeypatch, [], h.storage, h.storage.get("recovery"))
        with pytest.raises(ProviderError, match="across restarts"):
            asyncio.run(h.ask_for("planner", "test")("i", "p", Answer))
        assert not sent and h.state.budget.api_attempts == 2


def test_interruption_consumes_one_reservation(monkeypatch):
    h, _ = harness(monkeypatch, [KeyboardInterrupt()])
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(h.ask_for("planner", "test")("i", "p", Answer))
    h, sent = harness(monkeypatch, ['{"value":false}'], h.storage, h.storage.get("recovery"))
    assert not asyncio.run(h.ask_for("planner", "test")("i", "p", Answer)).value
    assert len(sent) == 1 and h.state.budget.api_attempts == 2
    assert h.state.budget.llm_calls == 1


def test_only_whole_fence_is_normalized(monkeypatch):
    h, sent = harness(monkeypatch, ['```json\n{"value":true}\n```'])
    assert asyncio.run(h.ask_for("planner", "test")("i", "p", Answer)).value
    assert len(sent) == 1
    ids = next(iter(h.state.operation_attempts.values()))["artifacts"]
    assert h.storage.artifact(ids[-1])["transformation"] == "removed_enclosing_fence"


def test_truncated_json_is_never_accepted(monkeypatch):
    h, _ = harness(monkeypatch, [('{"value":true}', "length"), ("broken", "length")])
    with pytest.raises(ProviderError, match="output_limit"):
        asyncio.run(h.ask_for("planner", "test")("i", "p", Answer))
    assert h.state.budget.api_attempts == 2


def test_changed_unfinished_schema_prompt_rejected(monkeypatch):
    h, _ = harness(monkeypatch, [KeyboardInterrupt()])
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(h.ask_for("planner", "test")("i", "p", Answer))
    h, sent = harness(monkeypatch, [], h.storage, h.storage.get("recovery"))
    with pytest.raises(ProviderError, match="identity changed"):
        asyncio.run(h.ask_for("planner", "test")("different", "p", Answer))
    assert not sent


def test_saved_real_malformed_outputs_exhaust_and_resume_without_request(monkeypatch):
    from api.harness.scope import ScopedBatchAdjudication

    responses = json.loads(
        (Path(__file__).parent / "fixtures/scope-malformed-responses.json").read_text(
            encoding="utf-8"
        )
    )
    h, _ = harness(monkeypatch, [r["content"] for r in responses])
    with pytest.raises(ProviderError, match="json_syntax"):
        asyncio.run(h.ask_for("relevance", "real-fixture")("i", "p", ScopedBatchAdjudication))
    h, sent = harness(monkeypatch, [], h.storage, h.storage.get("recovery"))
    with pytest.raises(ProviderError, match="across restarts"):
        asyncio.run(h.ask_for("relevance", "real-fixture")("i", "p", ScopedBatchAdjudication))
    assert not sent
