"""The model behind the LLM steps: OpenAI structured outputs, behind one small interface.

Every LLM step asks for a Pydantic schema and gets a validated object back, so the harness never
parses free text (L07: structured output). When no OPENAI_API_KEY is set the harness runs its
offline fallbacks instead, so the whole workflow can be demonstrated without a key.
"""

from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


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
