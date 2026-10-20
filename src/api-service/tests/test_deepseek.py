import asyncio
import json

import httpx
import pytest

from api.harness.llm import DeepSeekLLM, ProviderError, attempt_observer
from api.harness.relevance import RelevanceJudgement


def response(content='{"probability":0.8,"reason":"matches"}', model="deepseek-flash"):
    return {
        "model": model,
        "choices": [
            {
                "finish_reason": "stop",
                "message": {"content": content, "reasoning_content": "NEVER_STORE_THIS"},
            }
        ],
        "usage": {"prompt_tokens": 123, "completion_tokens": 17, "total_tokens": 140},
    }


def invoke(monkeypatch, handler, attempts=3):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret-test-token")
    events = []

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            llm = DeepSeekLLM("deepseek-flash", client, max_attempts=attempts, backoff=0)
            token = attempt_observer.set(events.append)
            try:
                return await llm.parse("screen", "a paper", RelevanceJudgement)
            finally:
                attempt_observer.reset(token)

    return call, events


def test_json_mode_validates_and_records_usage_without_reasoning(monkeypatch):
    def handler(request):
        payload = json.loads(request.content)
        assert payload["response_format"] == {"type": "json_object"}
        assert payload["thinking"] == {"type": "disabled"}
        assert "json" in payload["messages"][0]["content"].lower()
        assert "responseJsonSchema" not in payload and "text_format" not in payload
        return httpx.Response(200, json=response())

    call, events = invoke(monkeypatch, handler)
    assert asyncio.run(call()).probability == 0.8
    assert events[-1]["usage"]["prompt_tokens"] == 123
    assert "NEVER_STORE_THIS" not in str(events) and "secret-test-token" not in str(events)


@pytest.mark.parametrize(
    "status,expected",
    [
        (401, "authentication"),
        (400, "invalid_parameters"),
        (402, "insufficient_balance"),
        (429, "rate_limit"),
        (503, "temporary_service"),
    ],
)
def test_http_errors_are_bounded_and_sanitized(monkeypatch, status, expected):
    call, events = invoke(monkeypatch, lambda r: httpx.Response(status, text="secret-test-token"))
    with pytest.raises(ProviderError, match=expected) as error:
        asyncio.run(call())
    assert "secret-test-token" not in str(error.value)
    assert len([e for e in events if e["event"] == "started"]) == (3 if status in {429, 503} else 1)


@pytest.mark.parametrize("text", ["", "not-json", '{"probability":2,"reason":"invalid"}'])
def test_bad_json_or_schema_never_loops_indefinitely(monkeypatch, text):
    call, events = invoke(monkeypatch, lambda r: httpx.Response(200, json=response(text)))
    with pytest.raises(ProviderError, match="invalid_output"):
        asyncio.run(call())
    assert sum(e["event"] == "started" for e in events) == 3
    assert sum(e.get("usage", {}).get("prompt_tokens", 0) for e in events) == 369


def test_timeout_then_success_counts_both_attempts(monkeypatch):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("secret-test-token", request=request)
        return httpx.Response(200, json=response())

    call, events = invoke(monkeypatch, handler)
    assert asyncio.run(call()).reason == "matches"
    assert calls == 2 and events[1]["status"] == "timeout_uncertain"
    assert "secret-test-token" not in str(events)


def test_deepseek_sends_exact_context_bundle_messages(monkeypatch):
    from api.harness.context import ContextBuilder
    from api.harness.contracts import RunConfig, RunState
    from api.harness.llm import schema_instructions

    state = RunState(run_id="t", config=RunConfig(question="How is retrieval evaluated?"))
    bundle = ContextBuilder().build_context(
        "relevance",
        state,
        {
            "instructions": "screen",
            "prompt": "paper",
            "goal": "screen paper",
            "schema_instructions": schema_instructions(RelevanceJudgement),
        },
        8000,
    )
    monkeypatch.setenv("DEEPSEEK_API_KEY", "fake")

    def handler(request):
        assert json.loads(request.content)["messages"] == bundle.messages
        return httpx.Response(200, json=response())

    async def call():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await DeepSeekLLM("deepseek-flash", client).parse(
                bundle.messages[0]["content"], bundle.messages[1]["content"], RelevanceJudgement
            )

    assert asyncio.run(call()).reason == "matches"


def test_openrouter_serves_the_same_models_with_its_own_reasoning_switch(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://openrouter.ai/api/v1/")
    seen = []

    def handler(request):
        seen.append((str(request.url), json.loads(request.content)))
        return httpx.Response(200, json=response(model="deepseek/deepseek-v4.1-flash"))

    call, events = invoke(monkeypatch, handler)
    assert asyncio.run(call()).probability == 0.8
    url, payload = seen[0]
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    assert payload["reasoning"] == {"enabled": False} and "thinking" not in payload
    assert payload["response_format"] == {"type": "json_object"}


def test_any_other_endpoint_is_refused(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "secret-test-token")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://example.com/v1")
    with pytest.raises(ValueError, match="official endpoint or OpenRouter"):
        DeepSeekLLM("deepseek-flash")
