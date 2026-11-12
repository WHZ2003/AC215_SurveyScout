"""DeepSeek, Gemini and OpenAI behind one Pydantic-validated interface.

Provider failures remain explicit. Offline behavior is selected by configuration and is not
a fallback for failed cloud requests. DeepSeek records bounded attempts and returned usage.
"""

import asyncio
import json
import os
import re
import time
from contextvars import ContextVar
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

# Per-call observer, isolated across concurrent runs. Never stores response bodies or CoT.
attempt_observer: ContextVar = ContextVar("attempt_observer", default=None)
output_token_limit: ContextVar = ContextVar("output_token_limit", default=None)
provider_output_policy: ContextVar = ContextVar("provider_output_policy", default=None)


def normalized_json(text: str) -> tuple[str, str]:
    """Remove only an entire enclosing fence; never synthesize missing JSON fields."""
    match = re.fullmatch(r"\s*```(?:json)?\s*\n(.*?)\n```\s*", text, flags=re.DOTALL)
    return (match.group(1), "removed_enclosing_fence") if match else (text, "none")


def unique_object(pairs: list) -> dict:
    """Reject duplicate JSON keys rather than silently choosing the last decision."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def schema_instructions(schema: type[BaseModel]) -> str:
    """JSON mode constrains syntax; Pydantic enforces this schema locally."""
    return (
        "\nReturn only a JSON object matching this JSON schema: "
        + json.dumps(schema.model_json_schema(), sort_keys=True)
        + '\nJSON format example: {"field": "value"}; use the schema fields.'
    )


OPENROUTER = "https://openrouter.ai/api/v1"
# DeepSeek's own API, or OpenRouter's OpenAI-compatible endpoint serving the same DeepSeek models
# (model ids such as deepseek/deepseek-v4.1-flash); nothing else receives the key.
DEEPSEEK_ENDPOINTS = {"https://api.deepseek.com", "https://api.deepseek.com/v1", OPENROUTER}


class ProviderError(RuntimeError):
    """A safe provider error containing no response body or credential."""


class DeepSeekLLM:
    """Official Chat Completions JSON mode, bounded retries and attempt telemetry."""

    provider = "deepseek"

    def __init__(
        self,
        model: str,
        client: httpx.AsyncClient | None = None,
        max_attempts: int = 3,
        backoff: float = 1.0,
    ) -> None:
        """Use the existing key without copying it to another variable or file."""
        self.name = model
        self._key = os.environ.get("DEEPSEEK_API_KEY", "")
        if not self._key:
            raise ValueError("DEEPSEEK_API_KEY is required")
        self._client = client
        self.max_attempts = min(3, max(1, max_attempts))
        self.backoff = backoff
        self.base_url = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
        if self.base_url not in DEEPSEEK_ENDPOINTS:
            raise ValueError("DeepSeek base URL must be the official endpoint or OpenRouter")
        self.output_tokens = int(os.environ.get("DEEPSEEK_MAX_OUTPUT_TOKENS", "2048"))
        self.context_window = int(os.environ.get("DEEPSEEK_CONTEXT_WINDOW", "1048576"))
        if not 256 <= self.output_tokens <= 8192 or self.context_window < self.output_tokens + 1024:
            raise ValueError("Invalid DeepSeek application token limits")

    async def parse(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """Count all HTTP attempts, including invalid JSON and transient failures."""
        suffix = schema_instructions(schema)
        if not instructions.endswith(suffix):
            instructions += suffix
        body = {
            "model": self.name,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": min(self.output_tokens, output_token_limit.get() or self.output_tokens),
            "stream": False,
        }
        if self.base_url == OPENROUTER:  # OpenRouter's unified switch for reasoning models
            body["reasoning"] = {"enabled": False}
        else:
            body["thinking"] = {"type": "disabled"}
        policy = provider_output_policy.get()
        limit = min(self.max_attempts, policy["remaining"], 2) if policy else self.max_attempts
        correction = policy.get("last_error", "") if policy else ""
        if limit <= 0:
            raise ProviderError("Operation attempt budget exhausted across restarts")

        async def generate(client: httpx.AsyncClient) -> T:
            nonlocal correction
            observer = attempt_observer.get()
            for attempt in range(1, limit + 1):
                request_body = dict(body)
                if policy and correction:
                    request_body["messages"] = [
                        *body["messages"],
                        {
                            "role": "user",
                            "content": "Previous output failed validation: "
                            + correction[:800]
                            + ". Return one complete JSON object matching the schema. "
                            "Do not invent evidence or change unknown judgments to pass. "
                            "No Markdown.",
                        },
                    ]
                if observer:
                    observer(
                        {
                            "event": "started",
                            "attempt": attempt,
                            "provider": "deepseek",
                            "model": self.name,
                        }
                    )
                category, status, usage, model = "invalid_output", None, {}, self.name
                retryable = True
                try:
                    if policy and policy.get("record"):
                        policy["record"](
                            {
                                "kind": "request",
                                "messages": request_body["messages"],
                                "max_tokens": request_body["max_tokens"],
                            }
                        )
                    response = await client.post(
                        self.base_url + "/chat/completions",
                        headers={"Authorization": f"Bearer {self._key}"},
                        json=request_body,
                        timeout=httpx.Timeout(90, connect=15),
                    )
                    status = response.status_code
                    if status >= 400:
                        category = {
                            401: "authentication",
                            403: "authentication",
                            402: "insufficient_balance",
                            400: "invalid_parameters",
                            422: "invalid_parameters",
                            429: "rate_limit",
                        }.get(status, "temporary_service" if status >= 500 else "http_error")
                        retryable = status == 429 or status in {500, 502, 503, 504}
                    else:
                        data = response.json()
                        usage = {
                            k: v
                            for k, v in data.get("usage", {}).items()
                            if k
                            in {
                                "prompt_tokens",
                                "completion_tokens",
                                "total_tokens",
                                "prompt_cache_hit_tokens",
                                "prompt_cache_miss_tokens",
                            }
                            and isinstance(v, int)
                        }
                        model = data.get("model", self.name)
                        choice = data["choices"][0]
                        raw = choice["message"]["content"]
                        if policy and policy.get("record"):
                            clean, transformation = normalized_json(raw)
                            policy["record"](
                                {
                                    "kind": "response",
                                    "raw_output": raw,
                                    "normalized_output": clean,
                                    "transformation": transformation,
                                    "finish_reason": choice.get("finish_reason"),
                                }
                            )
                        if choice.get("finish_reason") == "length":
                            category = "output_limit"
                            correction = (
                                "output_limit: previous object was truncated; "
                                "keep explanations concise"
                            )
                        else:
                            if policy:
                                clean, _ = normalized_json(raw)
                                try:
                                    decoded = json.loads(clean, object_pairs_hook=unique_object)
                                except (ValueError, TypeError):
                                    category = "json_syntax"
                                    correction = "json_syntax: malformed JSON or duplicate keys"
                                    raise ValueError(correction) from None
                                try:
                                    parsed = schema.model_validate(decoded)
                                except ValidationError as error:
                                    category = "schema_validation"
                                    correction = "schema_validation: " + "; ".join(
                                        str(e["loc"]) + " " + e["type"] for e in error.errors()[:6]
                                    )
                                    raise ValueError(correction) from None
                            else:
                                parsed = schema.model_validate_json(raw)
                            if observer:
                                observer(
                                    {
                                        "event": "finished",
                                        "attempt": attempt,
                                        "status": "ok",
                                        "http_status": status,
                                        "usage": usage,
                                        "model": model,
                                    }
                                )
                            return parsed
                except httpx.TimeoutException:
                    category = "timeout_uncertain"
                except httpx.RequestError:
                    category = "transport_uncertain"
                except (ValueError, KeyError, IndexError, TypeError):
                    if category not in {"json_syntax", "schema_validation"}:
                        category = "invalid_output"
                        correction = "invalid_output: missing or invalid response structure"
                if observer:
                    observer(
                        {
                            "event": "finished",
                            "attempt": attempt,
                            "status": category,
                            "http_status": status,
                            "usage": usage,
                            "model": model,
                            **({"validation_error": correction} if policy else {}),
                        }
                    )
                if not retryable or attempt == limit:
                    raise ProviderError(
                        f"DeepSeek {category}; HTTP {status}; attempts {attempt}"
                    ) from None
                await asyncio.sleep(min(8.0, self.backoff * 2 ** (attempt - 1)))
            raise ProviderError("DeepSeek request exhausted")

        if self._client is not None:
            return await generate(self._client)
        async with httpx.AsyncClient() as client:
            return await generate(client)


class GeminiLLM:
    """Gemini Developer API with JSON Schema output and local Pydantic validation."""

    provider = "gemini"

    def __init__(self, model: str, client: httpx.AsyncClient | None = None) -> None:
        """Read the key from the environment; tests may inject an HTTP client."""
        self.name = model
        self._client = client
        self._semaphore = asyncio.Semaphore(1)
        self._interval = max(0.0, float(os.environ.get("GEMINI_MIN_INTERVAL_SECONDS", "12")))
        self._last_request = 0.0
        self._key = os.environ.get("GEMINI_API_KEY", "")
        if not self._key:
            raise ValueError("GEMINI_API_KEY is required for the gemini provider")

    async def parse(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """Generate schema-constrained JSON; never put credentials in the request URL."""
        body = {
            "systemInstruction": {"parts": [{"text": instructions}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": schema.model_json_schema(),
            },
        }
        if output_token_limit.get():
            body["generationConfig"]["maxOutputTokens"] = output_token_limit.get()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.name}:generateContent"

        async def generate(client: httpx.AsyncClient) -> T:
            observer = attempt_observer.get()
            for attempt in range(3):
                if observer:
                    observer(
                        {
                            "event": "started",
                            "attempt": attempt + 1,
                            "provider": self.provider,
                            "model": self.name,
                        }
                    )
                async with self._semaphore:
                    delay = self._interval - (time.monotonic() - self._last_request)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    self._last_request = time.monotonic()
                    response = await client.post(
                        url, headers={"x-goog-api-key": self._key}, json=body
                    )
                if observer:
                    try:
                        usage = response.json().get("usageMetadata", {})
                    except ValueError:
                        usage = {}
                    observer(
                        {
                            "event": "finished",
                            "attempt": attempt + 1,
                            "provider": self.provider,
                            "model": self.name,
                            "status": response.status_code,
                            "usage": {
                                "prompt_tokens": usage.get("promptTokenCount", 0),
                                "completion_tokens": usage.get("candidatesTokenCount", 0)
                                + usage.get("thoughtsTokenCount", 0),
                            },
                        }
                    )
                if response.status_code not in {429, 500, 502, 503, 504} or attempt == 2:
                    break
                delay = 30.0 if response.status_code == 429 else 2 ** (attempt + 1)
                try:
                    details = response.json().get("error", {}).get("details", [])
                    for detail in details:
                        if "retryDelay" in detail:
                            delay = max(delay, float(detail["retryDelay"].rstrip("s")))
                    if response.headers.get("Retry-After", "").isdigit():
                        delay = max(delay, float(response.headers["Retry-After"]))
                except (ValueError, TypeError):
                    pass  # Some temporary errors return HTML instead of JSON.
                await asyncio.sleep(min(delay, 60.0))
            response.raise_for_status()
            candidates = response.json().get("candidates", [])
            if not candidates:
                raise ValueError("Gemini returned no candidates")
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            if not text:
                raise ValueError("Gemini returned no text")
            return schema.model_validate_json(text)

        if self._client is not None:
            return await generate(self._client)
        async with httpx.AsyncClient(timeout=120) as client:
            return await generate(client)


class StructuredLLM(Protocol):
    """A model that fills a schema."""

    name: str
    provider: str

    async def parse(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """Ask the model and return the filled schema."""
        ...


class OpenAILLM:
    """OpenAI's Responses API with a Pydantic text format."""

    provider = "openai"

    def __init__(self, model: str, client: object | None = None) -> None:
        """Use an injected client in tests, or one built from OPENAI_API_KEY."""
        if client is None:
            from openai import AsyncOpenAI

            client = AsyncOpenAI()
        self._client = client
        self.name = model

    async def parse(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """One structured call."""
        observer = attempt_observer.get()
        client = self._client
        if observer and hasattr(client, "with_options"):
            client = client.with_options(max_retries=0)
        options = (
            {"max_output_tokens": output_token_limit.get()} if output_token_limit.get() else {}
        )
        if observer:
            observer(
                {"event": "started", "attempt": 1, "provider": self.provider, "model": self.name}
            )
        response = await client.responses.parse(  # type: ignore[attr-defined]
            model=self.name, instructions=instructions, input=prompt, text_format=schema, **options
        )
        if observer:
            usage = getattr(response, "usage", None)
            observer(
                {
                    "event": "finished",
                    "attempt": 1,
                    "provider": self.provider,
                    "model": self.name,
                    "usage": {
                        "prompt_tokens": getattr(usage, "input_tokens", 0),
                        "completion_tokens": getattr(usage, "output_tokens", 0),
                    },
                }
            )
        parsed = response.output_parsed
        if parsed is None:
            raise ValueError("The model returned no parsable output")
        return parsed
