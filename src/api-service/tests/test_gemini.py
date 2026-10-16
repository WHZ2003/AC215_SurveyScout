"""Gemini request contract, schema validation, and provider selection."""

import asyncio
import json

import httpx
import pytest
from pydantic import ValidationError

from api.harness.llm import GeminiLLM
from api.harness.relevance import RelevanceJudgement
from api.runs import make_llm
from api.settings import Settings


def test_gemini_schema_and_key_header(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def handler(request):
        assert request.headers["x-goog-api-key"] == "test-key"
        assert "test-key" not in str(request.url)
        body = json.loads(request.content)
        assert body["systemInstruction"]["parts"][0]["text"] == "instructions"
        assert body["generationConfig"]["responseJsonSchema"]["type"] == "object"
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": '{"probability": 0.8, "reason": "Relevant"}'}]}}
                ]
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await GeminiLLM("gemini-test", client).parse(
                "instructions", "paper", RelevanceJudgement
            )

    assert asyncio.run(run()).probability == 0.8


@pytest.mark.parametrize(
    "payload,error",
    [
        ({"candidates": []}, ValueError),
        ({"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}, ValidationError),
    ],
)
def test_gemini_rejects_missing_or_invalid_output(monkeypatch, payload, error):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    async def run():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json=payload))
        async with httpx.AsyncClient(transport=transport) as client:
            await GeminiLLM("gemini-test", client).parse("i", "p", RelevanceJudgement)

    with pytest.raises(error):
        asyncio.run(run())


def test_gemini_auto_selection(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.setenv("RELEVANCE_PROVIDER", "auto")
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    settings = Settings.from_env()
    assert settings.llm_provider == "gemini"
    assert settings.relevance_provider == "llm"
    assert isinstance(make_llm(settings), GeminiLLM)


def test_gemini_retries_temporary_failure(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    calls = []

    async def no_wait(seconds):
        pass

    monkeypatch.setattr("api.harness.llm.asyncio.sleep", no_wait)

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503, json={"error": {"message": "Unavailable"}})
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": '{"probability": 0.8, "reason": "Relevant"}'}]}}
                ]
            },
        )

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await GeminiLLM("gemini-test", client).parse("i", "p", RelevanceJudgement)

    assert asyncio.run(run()).probability == 0.8
    assert len(calls) == 2
