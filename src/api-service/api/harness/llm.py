"""The model behind the LLM steps, behind one small interface: OpenAI or DeepSeek.

Every LLM step asks for a Pydantic schema and gets a validated object back, so the harness never
parses free text (L07: structured output). OpenAI enforces the schema itself (Responses API);
DeepSeek only promises valid JSON, so its adapter shows the schema and validates the answer. When
no model key is set the harness runs its offline fallbacks instead, so the whole workflow can be
demonstrated without a key.
"""

import json
import logging
import os
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

log = logging.getLogger(__name__)

DEEPSEEK_URL = "https://api.deepseek.com"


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


def example(node: dict[str, Any], defs: dict[str, Any]) -> Any:  # noqa: ANN401 - any JSON value
    """A placeholder value for a JSON schema node, so the model sees the shape to answer in.

    Strings show the field's description, so the example also says what each field is for.
    """
    if "$ref" in node:
        return example(defs[node["$ref"].split("/")[-1]], defs)
    options = node.get("anyOf") or node.get("oneOf")
    if options:
        return example(next((o for o in options if o.get("type") != "null"), options[0]), defs)
    if "enum" in node:
        return node["enum"][0]
    if "const" in node:
        return node["const"]
    kind = node.get("type")
    if kind == "object":
        return {name: example(child, defs) for name, child in node.get("properties", {}).items()}
    if kind == "array":
        return [example(node.get("items", {}), defs)]
    scalars = {"integer": 1, "number": 0.5, "boolean": True}
    return scalars.get(kind, node.get("description", "..."))


def json_instructions(instructions: str, schema: type[BaseModel]) -> str:
    """The step's instructions, then the JSON schema and an example the answer must follow."""
    shape = schema.model_json_schema()
    return (
        f"{instructions}\n\n"
        "Answer with a single JSON object and nothing else. It must follow this JSON schema:\n"
        f"{json.dumps(shape)}\n\n"
        "For example (the values only show the shape):\n"
        f"{json.dumps(example(shape, shape.get('$defs', {})))}"
    )


def _problems(invalid: ValidationError) -> str:
    """The first few validation errors, short enough to send back to the model."""
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc']) or 'answer'}: {error['msg']}"
        for error in invalid.errors()[:3]
    )


def _unfence(content: str) -> str:
    """The JSON inside a reply, should the model wrap it in a Markdown code fence."""
    text = content.strip()
    if text.startswith("```"):
        text = text.removeprefix("```json").removeprefix("```").removesuffix("```")
    return text.strip()


class DeepSeekLLM:
    """DeepSeek through its OpenAI-compatible Chat Completions API, in JSON mode.

    DeepSeek has no Responses API and no schema-enforced output: JSON mode promises valid JSON
    only, and now and then answers with nothing. So the system message carries the schema and an
    example, the answer is validated with Pydantic, and an invalid answer is asked for again with
    the validation error. Each retry is a paid call that the harness budget does not count; it is
    logged as a warning.
    """

    def __init__(
        self,
        model: str = "deepseek-chat",
        api_key: str | None = None,  # DEEPSEEK_API_KEY when not given
        base_url: str = DEEPSEEK_URL,
        client: object | None = None,  # injected in tests
        attempts: int = 2,  # calls per step before the step fails
        max_tokens: int = 4096,  # room for a report section, so the JSON is never cut off
    ) -> None:
        """Use an injected client in tests, or an OpenAI client pointed at DeepSeek."""
        if client is None:
            key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
            if not key:
                raise RuntimeError("The deepseek provider needs DEEPSEEK_API_KEY")
            from openai import AsyncOpenAI

            client = AsyncOpenAI(api_key=key, base_url=base_url)
        self._client = client
        self._attempts = attempts
        self._max_tokens = max_tokens
        self.name = model

    async def parse(self, instructions: str, prompt: str, schema: type[T]) -> T:
        """One structured step: ask in JSON mode, validate, ask again once if invalid."""
        messages = [
            {"role": "system", "content": json_instructions(instructions, schema)},
            {"role": "user", "content": prompt},
        ]
        error = ""
        for attempt in range(1, self._attempts + 1):
            response = await self._client.chat.completions.create(  # type: ignore[attr-defined]
                model=self.name,
                messages=messages,
                response_format={"type": "json_object"},
                max_tokens=self._max_tokens,
            )
            content = response.choices[0].message.content or ""
            try:
                return schema.model_validate_json(_unfence(content))
            except ValidationError as invalid:
                error = _problems(invalid) if content.strip() else "an empty answer"
                log.warning(
                    "%s gave no valid %s (try %d): %s", self.name, schema.__name__, attempt, error
                )
                messages += [
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": f"That was not a valid {schema.__name__} ({error}). "
                        "Answer again with the JSON object only.",
                    },
                ]
        raise ValueError(
            f"{self.name} gave no valid {schema.__name__} in {self._attempts} tries: {error}"
        )
