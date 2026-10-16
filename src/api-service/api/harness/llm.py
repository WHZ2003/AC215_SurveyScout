"""Gemini and OpenAI structured outputs behind one small interface.

Every LLM step asks for a Pydantic schema and gets a validated object back, so the harness never
parses free text (L07: structured output). When no model key is set the harness runs its
offline fallbacks instead, so the whole workflow can be demonstrated without a key.
"""

import asyncio
import os
import time
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class GeminiLLM:
    """Gemini Developer API with JSON Schema output and local Pydantic validation."""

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
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.name}:generateContent"

        async def generate(client: httpx.AsyncClient) -> T:
            for attempt in range(3):
                async with self._semaphore:
                    delay = self._interval - (time.monotonic() - self._last_request)
                    if delay > 0:
                        await asyncio.sleep(delay)
                    self._last_request = time.monotonic()
                    response = await client.post(
                        url, headers={"x-goog-api-key": self._key}, json=body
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

    async def parse(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """Ask the model and return the filled schema."""
        ...


class OpenAILLM:
    """OpenAI's Responses API with a Pydantic text format."""

    def __init__(self, model: str, client: object | None = None) -> None:
        """Use an injected client in tests, or one built from OPENAI_API_KEY."""
        if client is None:
            from openai import AsyncOpenAI

            client = AsyncOpenAI()
        self._client = client
        self.name = model

    async def parse(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """One structured call."""
        response = await self._client.responses.parse(  # type: ignore[attr-defined]
            model=self.name, instructions=instructions, input=prompt, text_format=schema
        )
        parsed = response.output_parsed
        if parsed is None:
            raise ValueError("The model returned no parsable output")
        return parsed
